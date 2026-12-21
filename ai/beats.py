"""BEATs iter3+ AS2M (AudioSet) — classificador de eventos acústicos local.

O checkpoint é baixado uma vez, validado por SHA-256 e usado em janelas curtas.
PyTorch/Torchaudio são opcionais e instalados separadamente com a build CUDA.
"""
from __future__ import annotations

import gc
import hashlib
import logging
import math
from pathlib import Path
from typing import Callable

import numpy as np

from analysis.signals_audio import BIN, SR, load_wav16k
from app import paths
from app.tasks import CancelToken

log = logging.getLogger("aae.beats")

CHECKPOINT_NAME = "BEATs_iter3_plus_AS2M_finetuned_on_AS2M_cpt2.pt"
CHECKPOINT_REPO = "WeiChihChen/BEATs_iter3_plus_AS2M_finetuned_on_AS2M_cpt2"
CHECKPOINT_SHA256 = "e5815275a04b6885e7b8af63d120b29bffae2cd2225cf4915e1ec6d819d3022c"

CLASS_TOKENS = {
    "gun": ("gunshot", "gunfire"),
    "explosion": ("explosion", "blast", "boom"),
    "speech": ("speech", "conversation", "narration", "monologue", "talking"),
    "music": ("music",),
    "laugh": ("laughter", "giggle", "chuckle"),
    "impact": ("crash", "smash", "collision", "impact"),
    "vehicle": ("vehicle", "car", "engine", "aircraft", "airplane", "helicopter", "motorcycle"),
}


def checkpoint_path() -> Path:
    folder = paths.models_dir() / "beats"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / CHECKPOINT_NAME


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download_checkpoint(progress: Callable[[float, str], None] | None = None) -> Path:
    target = checkpoint_path()
    if target.is_file() and _sha256(target) == CHECKPOINT_SHA256:
        if progress:
            progress(1.0, "BEATs já está instalado.")
        return target
    try:
        from huggingface_hub import hf_hub_download
    except ImportError as exc:
        raise RuntimeError("Instale huggingface_hub pelo instalador de IA GPU antes de baixar o BEATs.") from exc
    if progress:
        progress(0.02, "Baixando BEATs iter3+ AS2M (aprox. 363 MB)…")
    downloaded = Path(hf_hub_download(repo_id=CHECKPOINT_REPO, filename=CHECKPOINT_NAME,
                                      local_dir=str(target.parent)))
    if downloaded != target:
        import shutil
        shutil.copy2(downloaded, target)
    digest = _sha256(target)
    if digest != CHECKPOINT_SHA256:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 do checkpoint BEATs não confere: {digest}")
    if progress:
        progress(1.0, "BEATs instalado e verificado.")
    return target


def _labels_in_checkpoint(labels) -> list[str]:
    if isinstance(labels, dict):
        try:
            return [str(labels[k]) for k in sorted(labels, key=lambda x: int(x))]
        except (TypeError, ValueError):
            return [str(v) for _, v in sorted(labels.items(), key=lambda kv: str(kv[0]))]
    return [str(x) for x in labels]


def label_indices(labels: list[str]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for kind, tokens in CLASS_TOKENS.items():
        indices = []
        for i, raw_label in enumerate(labels):
            label = raw_label.casefold()
            if kind == "impact" and any(x in label for x in ("cymbal", "drum", "percussion", "music")):
                continue
            if any(t in label for t in tokens):
                indices.append(i)
        out[kind] = indices
    return out


class BEATsBackend:
    def __init__(self, path: str | Path | None = None, gate=None, device: str = "auto",
                 window_s: float = 2.0, hop_s: float = 1.0, batch_size: int = 12) -> None:
        self.path = Path(path) if path else checkpoint_path()
        self.gate = gate
        self.device_preference = device
        self.window_s = max(1.0, float(window_s))
        self.hop_s = max(0.25, float(hop_s))
        self.batch_size = max(1, int(batch_size))
        self._torch = None
        self._model = None
        self._device = None
        self._labels: list[str] = []
        self._indices: dict[str, list[int]] = {}
        if gate is not None:
            gate.register_unloader("beats", self.unload)

    def cache_identity(self) -> dict:
        """Identidade estável do classificador para invalidar previsões acústicas obsoletas.

        O cache não deve reutilizar probabilidades de outro checkpoint ou configuração
        de janela. O stat evita recalcular SHA-256 de centenas de MB a cada análise.
        """
        try:
            stat = self.path.stat()
            checkpoint = {
                "path": str(self.path.resolve()),
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
            }
        except OSError:
            checkpoint = {"path": str(self.path), "missing": True}
        return {
            "backend": f"{type(self).__module__}.{type(self).__qualname__}",
            "checkpoint": checkpoint,
            "window_s": self.window_s,
            "hop_s": self.hop_s,
        }

    def available(self) -> tuple[bool, str]:
        if not self.path.is_file():
            return False, f"Checkpoint BEATs não instalado: {self.path}"
        try:
            import torch  # noqa: F401
            import torchaudio  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return False, f"PyTorch/Torchaudio não estão instalados: {exc}"
        return True, "BEATs disponível."

    def _load(self) -> None:
        if self._model is not None:
            return
        import torch
        from ai.vendor.beats.BEATs import BEATs, BEATsConfig
        checkpoint = torch.load(self.path, map_location="cpu", weights_only=False)
        cfg = BEATsConfig(checkpoint["cfg"])
        model = BEATs(cfg)
        model.load_state_dict(checkpoint["model"], strict=True)
        model.eval()
        if self.device_preference == "cpu":
            device = torch.device("cpu")
        else:
            device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        try:
            model.to(device)
        except RuntimeError as exc:
            if device.type != "cuda" or "memory" not in str(exc).casefold():
                raise
            log.warning("VRAM insuficiente para BEATs; usando CPU nesta análise: %s", exc)
            torch.cuda.empty_cache()
            device = torch.device("cpu")
            model.to(device)
        self._labels = _labels_in_checkpoint(checkpoint["label_dict"])
        self._indices = label_indices(self._labels)
        self._torch, self._model, self._device = torch, model, device
        del checkpoint

    def unload(self) -> None:
        model, self._model = self._model, None
        if model is not None:
            del model
        if self._torch is not None and self._torch.cuda.is_available():
            try:
                self._torch.cuda.empty_cache()
            except Exception:
                pass
        self._device = None
        gc.collect()

    def classify(self, wav_path: Path, duration: float, token: CancelToken | None = None,
                 progress: Callable[[float], None] | None = None) -> dict[str, np.ndarray]:
        ok, reason = self.available()
        if not ok:
            raise RuntimeError(reason)
        gate_ctx = self.gate.use("beats") if self.gate else None
        if gate_ctx:
            gate_ctx.__enter__()
        try:
            self._load()
            audio = load_wav16k(Path(wav_path))
            n = max(1, int(math.ceil(duration / BIN)))
            out = {f"beats_{key}": np.zeros(n, dtype=np.float32) for key in CLASS_TOKENS}
            win = int(self.window_s * SR)
            hop = max(1, int(self.hop_s * SR))
            if audio.size < win:
                audio = np.pad(audio, (0, win - audio.size))
            starts = list(range(0, max(1, audio.size - win + 1), hop))
            final_start = max(0, audio.size - win)
            if not starts or starts[-1] != final_start:
                starts.append(final_start)
            windows = [audio[s:s + win] for s in starts]
            effective_batch = min(self.batch_size, 4)
            if self._device.type == "cuda":
                try:
                    free_vram, _ = self._torch.cuda.mem_get_info(self._device)
                    free_gb = free_vram / 2**30
                    effective_batch = 2 if free_gb < 1.5 else 4 if free_gb < 3.0 else 8 if free_gb < 5.0 else self.batch_size
                except Exception:
                    effective_batch = min(self.batch_size, 4)
            for offset in range(0, len(windows), effective_batch):
                if token:
                    token.check()
                batch_windows = windows[offset:offset + effective_batch]
                batch = self._torch.from_numpy(np.stack(batch_windows).astype(np.float32))
                with self._torch.inference_mode():
                    probs = self._model.extract_features(batch)[0].float().cpu().numpy()
                for row, start_sample in zip(probs, starts[offset:offset + self.batch_size]):
                    start_s = start_sample / SR
                    end_s = min(duration, start_s + self.window_s)
                    b0 = max(0, int(start_s / BIN))
                    b1 = min(n, max(b0 + 1, int(math.ceil(end_s / BIN))))
                    for kind, ids in self._indices.items():
                        score = float(row[ids].max()) if ids else 0.0
                        out[f"beats_{kind}"][b0:b1] = np.maximum(out[f"beats_{kind}"][b0:b1], score)
                if progress:
                    progress(min(1.0, (offset + len(batch_windows)) / max(1, len(windows))))
            return out
        finally:
            if gate_ctx:
                gate_ctx.__exit__(None, None, None)

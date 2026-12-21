from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path

from capivara_editor.analysis.event_scoring import Evidence, EvidenceTag


class BEATsError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class BEATsSettings:
    checkpoint: Path = Path("models/audio/BEATs_iter3_plus_AS2M_finetuned_on_AS2M_cpt1.pt")
    device: str = "auto"
    window_seconds: float = 2.0
    stride_seconds: float = 1.0
    confidence_threshold: float = 0.25
    top_k: int = 8
    minimum_free_vram_mb: int = 1800

    def __post_init__(self) -> None:
        if self.device not in {"auto", "cuda", "cpu"}:
            raise ValueError("device deve ser auto, cuda ou cpu")
        if self.window_seconds < 0.5 or self.stride_seconds <= 0:
            raise ValueError("janela/stride BEATs invalidos")
        if not 0 < self.confidence_threshold < 1:
            raise ValueError("confidence_threshold deve ficar entre 0 e 1")
        if self.top_k < 1 or self.minimum_free_vram_mb < 0:
            raise ValueError("top_k/VRAM invalidos")


@dataclass(frozen=True, slots=True)
class AudioEventPrediction:
    timestamp: float
    label: str
    confidence: float
    evidence_tag: EvidenceTag


class BEATsAudioClassifier:
    """AudioSet fine-tuned BEATs classifier; processes overlapping local WAV windows."""

    def __init__(self, settings: BEATsSettings | None = None) -> None:
        self.settings = settings or BEATsSettings()
        self._torch = None
        self._torchaudio = None
        self._model = None
        self._labels: dict[int, str] = {}
        self.device_used: str | None = None
        self.load_warning: str | None = None

    @staticmethod
    def _label_map(label_dict) -> dict[int, str]:
        result: dict[int, str] = {}
        if isinstance(label_dict, dict):
            for key, value in label_dict.items():
                if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
                    result[int(value)] = str(key)
                elif isinstance(key, int) or (isinstance(key, str) and key.isdigit()):
                    result[int(key)] = str(value)
        elif isinstance(label_dict, (list, tuple)):
            result = {index: str(value) for index, value in enumerate(label_dict)}
        if not result:
            raise BEATsError("checkpoint BEATs nao contem label_dict reconhecivel")
        return result

    @staticmethod
    def _evidence_tag(label: str) -> EvidenceTag | None:
        normalized = label.casefold().replace("_", " ").replace("-", " ")
        if any(token in normalized for token in ("gunshot", "gunfire", "machine gun", "firearm")):
            return EvidenceTag.GUNFIRE_AUDIO
        if any(token in normalized for token in ("explosion", "blast", "detonation")):
            return EvidenceTag.EXPLOSION_AUDIO
        if "crash" in normalized or "smash" in normalized:
            return EvidenceTag.CRASH_AUDIO
        if any(token in normalized for token in ("impact", "collision", "thump")):
            return EvidenceTag.IMPACT_AUDIO
        if any(token in normalized for token in ("laughter", "laugh", "chuckle", "giggle")):
            return EvidenceTag.LAUGHTER
        if any(token in normalized for token in ("speech", "conversation", "talking", "narration")):
            return EvidenceTag.SPEECH_ONLY
        if "music" in normalized or "musical" in normalized:
            return EvidenceTag.MUSIC_ONLY
        return None

    def load(self) -> None:
        if self._model is not None:
            return
        checkpoint_path = Path(self.settings.checkpoint).expanduser()
        if not checkpoint_path.is_file():
            raise BEATsError(
                f"checkpoint BEATs nao encontrado: {checkpoint_path}. "
                "Instale o modelo fine-tuned BEATs AudioSet na pasta models/audio."
            )
        try:
            import torch
            import torchaudio
            from capivara_editor.third_party.beats.BEATs import BEATs, BEATsConfig
        except ImportError as exc:
            raise BEATsError(
                "PyTorch e torchaudio sao necessarios. Instale com: pip install -e .[ai]"
            ) from exc

        cuda_available = bool(torch.cuda.is_available())
        if self.settings.device == "cuda" and not cuda_available:
            raise BEATsError("CUDA foi solicitada, mas PyTorch nao detectou GPU NVIDIA.")
        device = (
            "cuda:0" if self.settings.device == "cuda"
            or (self.settings.device == "auto" and cuda_available) else "cpu"
        )
        if device.startswith("cuda"):
            try:
                free_bytes, _ = torch.cuda.mem_get_info(0)
                free_mb = int(free_bytes / (1024 * 1024))
            except Exception as exc:
                if self.settings.device == "cuda":
                    raise BEATsError(f"nao foi possivel consultar VRAM: {exc}") from exc
                free_mb = 0
            if free_mb < self.settings.minimum_free_vram_mb:
                message = (
                    f"VRAM livre insuficiente para BEATs: {free_mb} MB; "
                    f"necessario {self.settings.minimum_free_vram_mb} MB."
                )
                if self.settings.device == "cuda":
                    raise BEATsError(message)
                self.load_warning = message + " Fallback para CPU."
                device = "cpu"

        try:
            checkpoint = torch.load(
                str(checkpoint_path), map_location="cpu", weights_only=False,
            )
            config = BEATsConfig(checkpoint["cfg"])
            if not bool(getattr(config, "finetuned_model", False)):
                raise BEATsError(
                    "checkpoint BEATs nao possui cabeca AudioSet fine-tuned; "
                    "use o checkpoint finetuned_on_AS2M_cpt1."
                )
            model = BEATs(config)
            model.load_state_dict(checkpoint["model"], strict=True)
            model.eval()
            model.to(device)
            labels = self._label_map(checkpoint.get("label_dict"))
        except BEATsError:
            raise
        except Exception as exc:
            raise BEATsError(f"falha ao carregar checkpoint BEATs: {exc}") from exc

        self._torch = torch
        self._torchaudio = torchaudio
        self._model = model
        self._labels = labels
        self.device_used = device

    def classify(self, audio_path: Path) -> tuple[AudioEventPrediction, ...]:
        path = Path(audio_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"audio nao encontrado: {path}")
        self.load()
        try:
            waveform, sample_rate = self._torchaudio.load(str(path))
            if waveform.ndim == 2 and waveform.shape[0] > 1:
                waveform = waveform.mean(dim=0, keepdim=True)
            if sample_rate != 16000:
                waveform = self._torchaudio.functional.resample(waveform, sample_rate, 16000)
            waveform = waveform.squeeze(0).float().clamp(-1, 1)
            total_samples = int(waveform.shape[0])
            window = max(8000, round(self.settings.window_seconds * 16000))
            stride = max(1, round(self.settings.stride_seconds * 16000))
            predictions: list[AudioEventPrediction] = []
            with self._torch.inference_mode():
                for start in range(0, max(1, total_samples), stride):
                    end = min(total_samples, start + window)
                    chunk = waveform[start:end]
                    if chunk.numel() < 8000:
                        continue
                    if chunk.numel() < window:
                        chunk = self._torch.nn.functional.pad(chunk, (0, window - chunk.numel()))
                    batch = chunk.unsqueeze(0).to(self.device_used)
                    probabilities, _ = self._model.extract_features(batch)
                    values, indices = probabilities[0].topk(
                        min(self.settings.top_k, probabilities.shape[-1])
                    )
                    center = (start + end) / (2 * 16000)
                    for confidence, index in zip(values.tolist(), indices.tolist(), strict=True):
                        confidence = float(confidence)
                        if confidence < self.settings.confidence_threshold:
                            continue
                        label = self._labels.get(int(index), str(index))
                        tag = self._evidence_tag(label)
                        if tag is not None:
                            predictions.append(AudioEventPrediction(
                                center, label, confidence, tag,
                            ))
            return tuple(predictions)
        except Exception as exc:
            if isinstance(exc, BEATsError):
                raise
            raise BEATsError(f"falha na classificacao BEATs: {exc}") from exc

    def to_evidence(self, audio_path: Path) -> tuple[Evidence, ...]:
        return tuple(
            Evidence(
                tag=item.evidence_tag, confidence=item.confidence,
                timestamp=item.timestamp, source=f"beats:{item.label}",
            )
            for item in self.classify(audio_path)
        )

    def unload(self) -> None:
        self._model = None
        self._labels.clear()
        if self._torch is not None:
            try:
                if self._torch.cuda.is_available():
                    self._torch.cuda.empty_cache()
            except Exception:
                pass
        self._torch = None
        self._torchaudio = None
        self.device_used = None
        gc.collect()

    @property
    def loaded(self) -> bool:
        return self._model is not None

"""Importação de arquivos e pastas: varre, valida, lê metadados em paralelo e junta duplicados pela impressão digital."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from app.errors import AppError
from app.tasks import CancelToken
from editor.model import MediaRef
from media.probe import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS, probe_media

SUPPORTED = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS


@dataclass
class ImportResult:
    added: list[MediaRef] = field(default_factory=list)
    existing: list[MediaRef] = field(default_factory=list)   # já estavam no projeto
    failed: list[tuple[str, str]] = field(default_factory=list)   # (arquivo, motivo)

    @property
    def all_usable(self) -> list[MediaRef]:
        return self.added + self.existing


def collect_files(items: Iterable[str | Path], recursive: bool = True, explicit_any: bool = True) -> list[Path]:
    """Expande pastas e filtra por extensão. Arquivos escolhidos explicitamente com extensão desconhecida entram
    (o FFmpeg pode saber lê-los) e a validação real é feita pelo ffprobe."""
    out: list[Path] = []
    seen: set[str] = set()
    for it in items:
        p = Path(str(it).replace("file:///", "") if str(it).startswith("file:///") else it)
        if p.is_dir():
            walker = os.walk(p) if recursive else [(str(p), [], [f.name for f in p.iterdir() if f.is_file()])]
            for root, dirs, files in walker:
                dirs.sort()
                for f in sorted(files):
                    fp = Path(root) / f
                    if fp.suffix.lower() in SUPPORTED and str(fp) not in seen:
                        seen.add(str(fp))
                        out.append(fp)
        elif p.is_file():
            if (p.suffix.lower() in SUPPORTED or explicit_any) and str(p) not in seen:
                seen.add(str(p))
                out.append(p)
    return out


def import_files(files: list[Path], find_existing: Callable[[str], MediaRef | None],
                 token: CancelToken | None = None, progress: Callable[[float, str], None] | None = None,
                 workers: int = 4) -> ImportResult:
    """Lê os metadados (em paralelo, sem travar a interface). Não altera o projeto: quem chamou adiciona `added`."""
    res = ImportResult()
    total = max(1, len(files))
    done = 0

    def one(p: Path):
        if token:
            token.check()
        return p, probe_media(p)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(one, p) for p in files]
        seen_fp: dict[str, MediaRef] = {}
        for f, p in zip(futs, files):
            try:
                _, ref = f.result()
            except AppError as exc:
                res.failed.append((str(p), exc.message))
            except Exception as exc:  # noqa: BLE001
                if type(exc).__name__ == "Cancelled":
                    raise
                res.failed.append((str(p), f"Erro inesperado: {exc}"))
            else:
                old = find_existing(ref.fingerprint) or seen_fp.get(ref.fingerprint)
                if old:
                    res.existing.append(old)
                else:
                    seen_fp[ref.fingerprint] = ref
                    res.added.append(ref)
            done += 1
            if progress:
                progress(done / total, f"Lendo {p.name}")
    return res

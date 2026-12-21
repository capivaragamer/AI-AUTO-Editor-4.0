"""Impressão digital rápida do CONTEÚDO de um arquivo (tamanho + 3 trechos de 1 MiB).
Identifica o mesmo vídeo mesmo depois de renomear/mover, e é barata mesmo para arquivos de dezenas de GB."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

SAMPLE = 1 << 20


def fingerprint(path: str | Path) -> str:
    size = os.path.getsize(path)
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        for off in (0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE)):
            f.seek(off)
            h.update(f.read(SAMPLE))
    return f"{size:x}-{h.hexdigest()[:20]}"

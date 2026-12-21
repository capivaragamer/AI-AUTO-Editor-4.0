"""Impressão digital amostrada de conteúdo para identificar mídias grandes sem ler dezenas de GB."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

SAMPLE = 1 << 20
SAMPLE_COUNT = 8


def fingerprint(path: str | Path) -> str:
    """SHA-256 de tamanho + até 8 MiB distribuídos pelo arquivo.

    É uma impressão digital rápida, não um hash integral: mantém o custo previsível
    em arquivos 4K muito grandes e reduz colisões em relação aos três blocos antigos.
    """
    size = os.path.getsize(path)
    h = hashlib.sha256()
    h.update(size.to_bytes(8, "big", signed=False))
    if size == 0:
        return f"{size:x}-{h.hexdigest()[:32]}"

    last = max(0, size - SAMPLE)
    offsets = sorted({min(last, (size * i) // (SAMPLE_COUNT - 1)) for i in range(SAMPLE_COUNT)})
    with open(path, "rb") as f:
        for off in offsets:
            f.seek(off)
            block = f.read(min(SAMPLE, size - off))
            h.update(off.to_bytes(8, "big", signed=False))
            h.update(len(block).to_bytes(4, "big", signed=False))
            h.update(block)
    return f"{size:x}-{h.hexdigest()[:32]}"

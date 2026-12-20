"""Trava de GPU: Whisper e Ollama nunca ocupam a VRAM ao mesmo tempo (na RTX 3070 de 8 GB isso evita falta de memória)."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable


class GpuGate:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._owner: str | None = None
        self._unloaders: dict[str, Callable[[], None]] = {}

    def register_unloader(self, owner: str, fn: Callable[[], None]) -> None:
        """`fn` descarrega o modelo de `owner` da VRAM (ex.: pedir ao Ollama keep_alive=0)."""
        self._unloaders[owner] = fn

    @property
    def owner(self) -> str | None:
        return self._owner

    @contextmanager
    def use(self, owner: str):
        with self._lock:
            for other, unload in self._unloaders.items():
                if other != owner:
                    try:
                        unload()
                    except Exception:
                        pass
            prev, self._owner = self._owner, owner
            try:
                yield
            finally:
                self._owner = prev

"""CACHE PCM do áudio original: o arquivo é decodificado UMA vez, de forma sequencial, para PCM 16-bit estéreo.

Por quê: decodificar um trecho do meio de um AAC/MP3 "a frio" (seek de entrada) pode diferir da decodificação
sequencial em trechos ruidosos (medido: ~-17 dB no tiroteio sintético). Fatiando este cache, a prévia e a
exportação usam EXATAMENTE as mesmas amostras e a remixagem após cada edição é instantânea (memmap, sem FFmpeg).
Erro de quantização do PCM de 16 bits: <= 1/32768 (-90 dBFS), abaixo do ruído do próprio codec do arquivo.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np

from app.tasks import CancelToken
from cache.manager import CacheManager
from editor.model import MediaRef
from media import ffmpeg_tools as ff

SCALE = np.float32(1.0 / 32768.0)


class PcmCache:
    def __init__(self, cache: CacheManager, sr: int = 48000) -> None:
        self.cache, self.sr = cache, sr
        self._maps: dict[str, np.memmap] = {}
        self._lock = threading.RLock()
        self._ensure_locks: dict[str, threading.RLock] = {}

    def _key_lock(self, key: str) -> threading.RLock:
        with self._lock:
            return self._ensure_locks.setdefault(key, threading.RLock())

    @staticmethod
    def _close_map(mm) -> None:
        mmap = getattr(mm, "_mmap", None)
        if mmap is None:
            mmap = getattr(getattr(mm, "base", None), "_mmap", None)
        if mmap is not None:
            try:
                mmap.close()
            except (BufferError, OSError, ValueError):
                pass

    def _key(self, media: MediaRef) -> str:
        return media.fingerprint or media.id

    def path(self, media: MediaRef) -> Path:
        return self.cache.pcm(self._key(media), self.sr)

    def ready(self, media: MediaRef) -> bool:
        p = self.path(media)
        try:
            meta = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
            return p.exists() and p.stat().st_size == meta["bytes"] and meta.get("sr") == self.sr
        except (OSError, ValueError, KeyError):
            return False

    def ensure(self, media: MediaRef, token: CancelToken | None = None, progress=None) -> Path:
        key = self._key(media)
        p = self.path(media)
        # Preparação da biblioteca e exportação podem pedir o mesmo PCM ao mesmo tempo.
        # Serializa por mídia para não disputar o mesmo arquivo .part nem substituir um memmap em uso.
        with self._key_lock(key):
            if token:
                token.check()
            if self.ready(media):
                return p
            with self._lock:
                old = self._maps.pop(key, None)
                if old is not None:
                    self._close_map(old)
            part = p.with_suffix(".part")
            try:
                ff.run_with_progress(["-v", "error", "-i", media.path, "-vn", "-sn", "-map", "0:a:0", "-ac", "2", "-ar", str(self.sr),
                                      "-f", "s16le", str(part)], max(media.duration, 0.1), token, progress, low_priority=True)
                part.replace(p)
                meta_tmp = p.with_suffix(".json.part")
                try:
                    meta_tmp.write_text(json.dumps({"bytes": p.stat().st_size, "sr": self.sr, "samples": p.stat().st_size // 4}), encoding="utf-8")
                    meta_tmp.replace(p.with_suffix(".json"))
                finally:
                    meta_tmp.unlink(missing_ok=True)
            finally:
                part.unlink(missing_ok=True)
            return p

    def _view(self, media: MediaRef) -> np.ndarray | None:
        k = self._key(media)
        with self._lock:
            mm = self._maps.get(k)
            if mm is None:
                if not self.ready(media):
                    return None
                raw = np.memmap(self.path(media), dtype="<i2", mode="r")
                mm = raw[: len(raw) // 2 * 2].reshape(-1, 2)
                self._maps[k] = mm
            return mm

    def slice(self, media: MediaRef, src_start: float, n: int) -> np.ndarray | None:
        """`n` amostras (float32 estéreo) a partir do tempo `src_start` do ARQUIVO (já considera o offset áudio/vídeo).
        None se o cache ainda não existe. Fora do arquivo = silêncio."""
        with self._key_lock(self._key(media)):
            mm = self._view(media)
            if mm is None:
                return None
            i0 = int(round((src_start - media.audio_offset) * self.sr))
            out = np.zeros((n, 2), np.float32)
            a, b = max(i0, 0), min(i0 + n, len(mm))
            if b > a:
                out[a - i0: b - i0] = mm[a:b].astype(np.float32) * SCALE
            return out

    def close(self) -> None:
        with self._lock:
            keys = list(self._maps)
        for key in keys:
            with self._key_lock(key):
                with self._lock:
                    mm = self._maps.pop(key, None)
                    if mm is not None:
                        self._close_map(mm)

"""Forma de onda REAL: picos mín/máx por fração de segundo, calculados do áudio decodificado e guardados em cache."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.tasks import CancelToken
from cache.manager import CacheManager
from editor.model import MediaRef
from media import ffmpeg_tools as ff

PEAKS_PER_SEC = 200
_SR = 8000                       # decodificamos em 8 kHz mono: suficiente para desenhar e rápido
_HOP = _SR // PEAKS_PER_SEC      # 40 amostras por pico


@dataclass
class Peaks:
    pmin: np.ndarray            # float32 [-1,0]
    pmax: np.ndarray            # float32 [0,1]
    per_sec: int = PEAKS_PER_SEC

    @property
    def duration(self) -> float:
        return len(self.pmax) / self.per_sec

    def slice(self, t0: float, t1: float, bins: int) -> tuple[np.ndarray, np.ndarray]:
        """Reduz o trecho [t0,t1] a `bins` colunas (mín/máx), pronto para desenhar."""
        a = max(0, int(t0 * self.per_sec))
        b = min(len(self.pmax), max(a + 1, int(np.ceil(t1 * self.per_sec))))
        seg_min, seg_max = self.pmin[a:b], self.pmax[a:b]
        n = len(seg_max)
        if n == 0 or bins <= 0:
            return np.zeros(max(bins, 0), np.float32), np.zeros(max(bins, 0), np.float32)
        if n <= bins:                                  # mais zoom que dados: repete
            idx = np.minimum((np.arange(bins) * n / bins).astype(int), n - 1)
            return seg_min[idx], seg_max[idx]
        edges = np.linspace(0, n, bins + 1).astype(int)
        edges[1:] = np.maximum(edges[1:], edges[:-1] + 1)
        edges = np.minimum(edges, n)
        mins = np.minimum.reduceat(seg_min, edges[:-1])
        maxs = np.maximum.reduceat(seg_max, edges[:-1])
        return mins.astype(np.float32), maxs.astype(np.float32)


def compute_peaks(media: MediaRef, token: CancelToken | None = None, progress=None) -> Peaks | None:
    if not media.has_audio:
        return None
    proc = ff.popen(["ffmpeg", "-v", "error", "-nostdin", "-i", media.path, "-vn", "-map", "0:a:0", "-ac", "1", "-ar", str(_SR),
                     "-f", "f32le", "pipe:1"], low_priority=True, bufsize=1 << 20)
    err = ff.drain_stderr(proc)
    if token:
        token.on_cancel(lambda: proc.kill())
    mins, maxs = [], []
    carry = np.zeros(0, np.float32)
    done = 0
    block = _SR * 20 * 4
    try:
        while True:
            if token:
                token.check()
            raw = proc.stdout.read(block)
            if not raw:
                break
            x = np.concatenate([carry, np.frombuffer(raw[: len(raw) // 4 * 4], np.float32)])
            n = len(x) // _HOP * _HOP
            carry = x[n:]
            if n:
                m = x[:n].reshape(-1, _HOP)
                mins.append(m.min(axis=1))
                maxs.append(m.max(axis=1))
            done += len(raw) // 4
            if progress and media.duration:
                progress(min(0.99, done / _SR / media.duration))
    finally:
        proc.stdout.close()
        proc.wait()
    if len(carry) > 0:
        mins.append(np.array([carry.min()], np.float32))
        maxs.append(np.array([carry.max()], np.float32))
    if not maxs:
        return None
    return Peaks(np.clip(np.concatenate(mins), -1, 0).astype(np.float32), np.clip(np.concatenate(maxs), 0, 1).astype(np.float32))


class WaveformStore:
    """Memória + disco. `get()` nunca bloqueia: devolve None se ainda não calculado."""

    def __init__(self, cache: CacheManager) -> None:
        self.cache = cache
        self._mem: dict[str, Peaks] = {}
        self._lock = threading.Lock()

    def get(self, media: MediaRef) -> Peaks | None:
        fp = media.fingerprint or media.id
        with self._lock:
            if fp in self._mem:
                return self._mem[fp]
        f = self.cache.peaks(fp)
        if f.exists():
            try:
                with np.load(f) as z:
                    pk = Peaks(z["pmin"], z["pmax"], int(z["per_sec"]))
                with self._lock:
                    self._mem[fp] = pk
                return pk
            except Exception:
                f.unlink(missing_ok=True)
        return None

    def ensure(self, media: MediaRef, token: CancelToken | None = None, progress=None) -> Peaks | None:
        pk = self.get(media)
        if pk is not None or not media.has_audio:
            return pk
        pk = compute_peaks(media, token, progress)
        if pk is not None:
            fp = media.fingerprint or media.id
            tmp = self.cache.peaks(fp).with_suffix(".tmp.npz")
            np.savez_compressed(tmp, pmin=pk.pmin.astype(np.float16), pmax=pk.pmax.astype(np.float16), per_sec=pk.per_sec)
            tmp.replace(self.cache.peaks(fp))
            with self._lock:
                self._mem[fp] = pk
        return pk

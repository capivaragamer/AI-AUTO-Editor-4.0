"""Leitura de quadros para a PRÉVIA (OpenCV). Usa o proxy leve quando existe; só abre o original se não houver proxy.
Mantém poucos arquivos abertos (LRU) e lê em sequência durante a reprodução (sem seek a cada quadro)."""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

from cache.manager import CacheManager
from editor.model import MediaRef
from media import ffmpeg_tools as ff
from media.proxy import proxy_for


class _Cap:
    def __init__(self, path: str, fallback_fps: float) -> None:
        self.cap = cv2.VideoCapture(path)
        fps = self.cap.get(cv2.CAP_PROP_FPS) or 0.0
        self.fps = fps if 1.0 < fps < 1000 else (fallback_fps or 30.0)
        self.n = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.pos = -1                      # índice do ÚLTIMO quadro lido
        self.last: np.ndarray | None = None
        self.lock = threading.Lock()

    def read_at(self, idx: int) -> np.ndarray | None:
        with self.lock:
            if idx == self.pos and self.last is not None:
                return self.last
            if 0 < idx - self.pos <= 12 and self.pos >= 0:        # avanço curto: lê e descarta (mais barato que seek)
                for _ in range(idx - self.pos):
                    ok, fr = self.cap.read()
                    if not ok:
                        return self.last
                    self.pos += 1
                    self.last = fr
                return self.last
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, idx))
            ok, fr = self.cap.read()
            if not ok:
                return self.last
            self.pos, self.last = max(0, idx), fr
            return fr

    def close(self) -> None:
        with self.lock:
            self.cap.release()


class FrameSource:
    def __init__(self, cache: CacheManager, proxy_height: int = 540, max_open: int = 6) -> None:
        self.cache, self.proxy_height, self.max_open = cache, proxy_height, max_open
        self._caps: OrderedDict[str, _Cap] = OrderedDict()
        self._images: dict[str, np.ndarray] = {}
        self._lock = threading.Lock()

    def source_path(self, media: MediaRef) -> str:
        p = proxy_for(media, self.cache, self.proxy_height)
        return str(p) if p else media.path

    def _cap(self, media: MediaRef) -> _Cap | None:
        path = self.source_path(media)
        with self._lock:
            cap = self._caps.get(path)
            if cap is None:
                cap = _Cap(path, media.fps)
                if not cap.cap.isOpened():
                    return None
                self._caps[path] = cap
                while len(self._caps) > self.max_open:
                    _, old = self._caps.popitem(last=False)
                    old.close()
            else:
                self._caps.move_to_end(path)
            return cap

    def video_frame(self, media: MediaRef, src_time: float) -> np.ndarray | None:
        """BGR uint8 no tamanho do arquivo lido (proxy ou original). Índice = quadro mais próximo (igual ao fps=round=near da exportação)."""
        cap = self._cap(media)
        if cap is None:
            return self._ffmpeg_frame(media, src_time)
        idx = int(round(max(0.0, src_time) * cap.fps))
        if cap.n and idx >= cap.n:
            idx = cap.n - 1
        fr = cap.read_at(idx)
        return fr if fr is not None else self._ffmpeg_frame(media, src_time)

    def _ffmpeg_frame(self, media: MediaRef, src_time: float) -> np.ndarray | None:
        """Plano B para formatos que o OpenCV não abre: 1 quadro via FFmpeg."""
        try:
            r = ff.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, src_time):.4f}", "-i", media.path, "-frames:v", "1",
                        "-vf", f"scale=-2:{self.proxy_height}", "-f", "image2pipe", "-vcodec", "png", "pipe:1"], binary=True, timeout=30)
            return cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
        except Exception:
            return None

    def image(self, path: str) -> np.ndarray | None:
        """BGRA (imagens/textos). Cacheada."""
        with self._lock:
            if path in self._images:
                return self._images[path]
        im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if im is None:
            return None
        if im.ndim == 2:
            im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
        elif im.shape[2] == 3:
            im = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
        with self._lock:
            if len(self._images) > 40:
                self._images.pop(next(iter(self._images)))
            self._images[path] = im
        return im

    def close(self) -> None:
        with self._lock:
            for c in self._caps.values():
                c.close()
            self._caps.clear()
            self._images.clear()

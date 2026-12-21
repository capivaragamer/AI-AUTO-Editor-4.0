"""Motor da PRÉVIA sem Qt: renderização assíncrona ("o último pedido vence": arrastar o playhead nunca acumula fila),
cache de quadros por revisão do modelo e áudio de prévia gerado pelo MESMO mixer da exportação."""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable

import numpy as np

from app.settings import AudioSettings
from app.tasks import CancelToken
from audio.mixer import AudioMixer
from cache.manager import CacheManager
from editor.model import Project
from media.pcm import PcmCache
from preview.compositor import Compositor

log = logging.getLogger("aae.preview")


class AsyncRenderer:
    """Thread de renderização. request(t) é instantâneo; só o pedido MAIS RECENTE é renderizado e entregue."""

    def __init__(self, compositor: Compositor, on_frame: Callable[[float, np.ndarray, int], None], cache_frames: int = 48) -> None:
        self.comp = compositor
        self.on_frame = on_frame
        self._cv = threading.Condition()
        self._cache_lock = threading.RLock()
        self._pending: tuple[float, int, int] | None = None
        self._stop = False
        self._rendering = False
        self._lru: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self._cap = cache_frames
        self.size = (960, 540)
        self.revision = 0
        self.rendered = 0
        self.last_ms = 0.0
        self._thread = threading.Thread(target=self._run, name="aae-preview", daemon=True)
        self._thread.start()

    def set_size(self, w: int, h: int) -> None:
        w, h = max(64, w - w % 2), max(36, h - h % 2)
        if (w, h) != self.size:
            self.size = (w, h)
            with self._cache_lock:
                self._lru.clear()

    def invalidate(self, revision: int) -> None:
        # Geração monotônica: dois projetos diferentes podem ter a mesma revision.
        # Isso impede que quadros enfileirados do projeto anterior sejam aceitos.
        with self._cv:
            self.revision = max(self.revision + 1, int(revision))
            self._pending = None
            with self._cache_lock:
                self._lru.clear()

    def request(self, t: float) -> None:
        with self._cv:
            self._pending = (t, self.size[0], self.size[1])
            self._cv.notify()

    def render_sync(self, t: float) -> np.ndarray:
        return self._render(t, *self.size)

    def _render(self, t: float, w: int, h: int) -> np.ndarray:
        comp = self.comp
        fps = comp.p.settings.fps
        revision = self.revision
        key = (revision, round(t * fps), w, h)
        with self._cache_lock:
            fr = self._lru.get(key)
            if fr is not None:
                self._lru.move_to_end(key)
                return fr
        t0 = time.perf_counter()
        fr = comp.render(t, w, h)
        self.last_ms = (time.perf_counter() - t0) * 1000
        with self._cache_lock:
            # Não publique no cache uma renderização iniciada antes da troca de projeto.
            if revision == self.revision:
                self._lru[key] = fr
                while len(self._lru) > self._cap:
                    self._lru.popitem(last=False)
        return fr

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._pending is None and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                t, w, h = self._pending
                self._pending = None
                rev = self.revision
                self._rendering = True
            try:
                fr = self._render(t, w, h)
                self.rendered += 1
                if rev == self.revision:
                    self.on_frame(t, fr, rev)
            except Exception:
                log.exception("falha ao renderizar o quadro da prévia")
            finally:
                with self._cv:
                    self._rendering = False
                    self._cv.notify_all()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._cv:
            while self._rendering or self._pending is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cv.wait(remaining)
            return True

    def stop(self) -> bool:
        with self._cv:
            self._stop = True
            self._pending = None
            self._cv.notify_all()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=10.0)
        return not self._thread.is_alive()


class PreviewAudio:
    """Gera (em segundo plano, com debounce) o WAV de prévia com o MESMO mixer da exportação. Nenhum filtro a mais."""

    def __init__(self, project: Project, cache: CacheManager, pcm: PcmCache, audio_cfg: AudioSettings,
                 on_ready: Callable[[Path, int], None] | None = None, debounce_s: float = 0.35) -> None:
        self.p, self.cache, self.pcm, self.cfg, self.on_ready = project, cache, pcm, audio_cfg, on_ready
        self.debounce = debounce_s
        self.ready_revision = -1
        self.path = cache.preview_audio(project.id)        # arquivo MAIS RECENTE (muda a cada revisão: no Windows o player trava o arquivo aberto)
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()
        self._busy = False
        self._again = False
        self._thread: threading.Thread | None = None
        self._closed = False
        self._token = CancelToken()
        self.last_error = ""

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy or bool(self._timer and self._timer.is_alive())

    def mark_dirty(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._timer:
                self._timer.cancel()
                self._timer = None
            if self._busy:
                # Cancela o áudio obsoleto; _build() agenda uma geração atual ao terminar.
                self._again = True
                self._token.cancel()
                return
            self._timer = threading.Timer(self.debounce, self._kick)
            self._timer.daemon = True
            self._timer.start()

    def cancel(self) -> None:
        """Impede novas gerações e encerra cooperativamente a geração em andamento."""
        with self._lock:
            self._closed = True
            self._again = False
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self._token.cancel()
            thread = self._thread
        if thread is not None and thread.ident is not None and thread is not threading.current_thread():
            # O worker usa PCM/cache compartilhado; não liberar esses recursos antes de terminar.
            thread.join()

    def _kick(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._busy:
                self._again = True
                self._token.cancel()
                return
            if self._token.cancelled:
                self._token = CancelToken()
            self._busy = True
            self._thread = threading.Thread(target=self._build, daemon=True, name="aae-preview-audio")
            thread = self._thread
        thread.start()

    def build_now(self) -> int:
        self._build_once()
        return self.ready_revision

    def _build_once(self) -> None:
        rev = self.p.revision
        token = self._token
        try:
            token.check()
            dur = self.p.video_end_time()
            if dur <= 0:
                return
            out = self.cache.dir("previews") / f"{self.p.id}_mix_{rev}.wav"
            AudioMixer(self.p, self.cfg, workers=3, pcm=self.pcm).render_to_file(out, "s16", 0.0, dur, token)
            token.check()
            with self._lock:
                if self._closed or self.p.revision != rev:
                    return
            self.path = out
            self.ready_revision, self.last_error = rev, ""
            if self.on_ready:
                self.on_ready(out, rev)
            for f in self.cache.dir("previews").glob(f"{self.p.id}_mix_*.wav"):      # limpa versões antigas (se o player ainda segura uma, tenta depois)
                if f != out:
                    try:
                        f.unlink()
                    except OSError:
                        pass
        except Exception as exc:  # noqa: BLE001
            if not token.cancelled:
                self.last_error = str(exc)
                log.warning("áudio de prévia falhou: %s", exc)

    def _build(self) -> None:
        try:
            self._build_once()
        finally:
            with self._lock:
                self._busy = False
                again, self._again = self._again, False
                closed = self._closed
            if again and not closed:
                self._kick()

"""Ponte entre as threads de trabalho e a interface: tudo que toca a tela volta para a thread principal."""
from __future__ import annotations

import logging
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from app.context import AppContext
from app.tasks import CancelToken, TaskInfo

log = logging.getLogger("aae.ui")


class Bridge(QObject):
    taskChanged = Signal(object)
    telemetry = Signal(object)
    call = Signal(object)
    toast = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self._closing = False
        self.call.connect(self._run)

    def begin_shutdown(self) -> None:
        self._closing = True

    @Slot(object)
    def _run(self, fn) -> None:
        if self._closing:
            return
        try:
            fn()
        except Exception:
            log.exception("erro numa chamada da interface")

    def in_main(self, fn: Callable[[], None]) -> None:
        if not self._closing:
            self.call.emit(fn)


class Services(QObject):
    """Tudo que os painéis compartilham: contexto, ponte, tarefas, avisos e notificações de mudança do projeto."""
    projectChanged = Signal(object)          # ChangeSet agregado (ou None quando o projeto foi substituído)
    mediaPrepared = Signal(str)
    momentsChanged = Signal()
    navigate = Signal(str)
    seekRequested = Signal(float)
    exportFinished = Signal(object)
    audioSettingsChanged = Signal()
    shortcutsChanged = Signal()

    def __init__(self, ctx: AppContext, bridge: Bridge) -> None:
        super().__init__()
        self.ctx, self.bridge = ctx, bridge
        self._unsub: Callable[[], None] | None = None
        self._pending = None
        self._scheduled = False
        self._prep_requested: set[tuple[int, str, str]] = set()
        self._closing = False
        ctx.tasks.add_listener(self._task_changed)
        ctx.on_project_replaced(self.attach_project)
        self.attach_project(ctx.project)

    def _task_changed(self, info: TaskInfo) -> None:
        if not self._closing:
            self.bridge.taskChanged.emit(info)

    def begin_shutdown(self) -> None:
        self._closing = True
        self.bridge.begin_shutdown()

    # ------------------------------------------------------------------ projeto
    def attach_project(self, p) -> None:
        # Workers tied to the old project must not apply results to the replacement.
        for group in ("analysis", "montage", "import", "prepare"):
            self.ctx.tasks.cancel_group(group)
        if self._unsub:
            self._unsub()
        self._unsub = p.subscribe(self._on_cs)
        self._pending = None
        self._prep_requested.clear()
        self.projectChanged.emit(None)

    def _on_cs(self, cs) -> None:
        if self._pending is None:
            self._pending = cs
        else:
            for f in ("clips", "tracks", "media", "moments"):
                getattr(self._pending, f).update(getattr(cs, f))
            self._pending.settings |= cs.settings
            self._pending.order |= cs.order
            self._pending.meta |= cs.meta
            self._pending.kind = cs.kind
        if not self._scheduled:
            self._scheduled = True
            QTimer.singleShot(0, self._flush)

    def _flush(self) -> None:
        self._scheduled = False
        cs, self._pending = self._pending, None
        if cs is not None:
            self.projectChanged.emit(cs)

    # ------------------------------------------------------------------ tarefas
    def run(self, name: str, worker: Callable[[CancelToken, Callable[[float, str], None]], object],
            on_done: Callable[[object], None] | None = None, on_error: Callable[[str], None] | None = None, group: str = "") -> TaskInfo:
        def finished(info: TaskInfo) -> None:
            if self._closing:
                return
            def ui() -> None:
                if self._closing:
                    return
                if info.state == "done":
                    if on_done:
                        on_done(info.result)
                elif info.state == "failed":
                    (on_error or (lambda m: self.toast("err", m)))(info.error or "Erro desconhecido")
            self.bridge.in_main(ui)
        return self.ctx.tasks.submit(name, worker, group, on_done=finished)

    def toast(self, level: str, message: str) -> None:
        self.bridge.toast.emit(level, message)

    # ------------------------------------------------------------------ preparação de mídia em segundo plano
    def ensure_prepared(self, media) -> None:
        """Miniatura/waveform/proxy/PCM de uma mídia (uma vez por sessão)."""
        target = self.ctx.project
        key = (id(target), target.id, media.id)
        if key in self._prep_requested:
            return
        self._prep_requested.add(key)
        ctx = self.ctx

        def worker(token, progress):
            return ctx.prepare_media_worker(media, token, progress)

        def done(info):
            if ctx.project is not target:
                self._prep_requested.discard(key)
                return
            try:
                ctx.apply_prepared(info, target)
                self.mediaPrepared.emit(media.id)
            except Exception:
                self._prep_requested.discard(key)
                log.exception("falha ao aplicar mídia preparada: %s", media.name)
                raise

        def failed(message):
            # Uma falha não pode bloquear novas tentativas durante toda a sessão.
            self._prep_requested.discard(key)
            self.toast("warn", f"Não consegui preparar {media.name}: {message}")

        self.run(f"Preparando {media.name}", worker, done, failed, group="prepare")

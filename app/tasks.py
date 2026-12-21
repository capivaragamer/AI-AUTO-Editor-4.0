"""Tarefas em segundo plano canceláveis, com progresso. Sem dependência do Qt (a interface faz a ponte)."""
from __future__ import annotations

import itertools
import logging
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("aae.tasks")


class Cancelled(Exception):
    """Lançada por CancelToken.check() quando o usuário cancela."""


class CancelToken:
    def __init__(self) -> None:
        self._ev = threading.Event()
        self._callbacks: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._ev.set()
        with self._lock:
            cbs, self._callbacks = self._callbacks, []
        for cb in cbs:
            try:
                cb()
            except Exception:
                log.exception("callback de cancelamento falhou")

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()

    def check(self) -> None:
        if self._ev.is_set():
            raise Cancelled()

    def on_cancel(self, cb: Callable[[], None]) -> None:
        """Registra uma função chamada ao cancelar (ex.: matar o processo FFmpeg). Chama já se já cancelado."""
        with self._lock:
            if not self._ev.is_set():
                self._callbacks.append(cb)
                return
        cb()

    def wait(self, seconds: float) -> bool:
        return self._ev.wait(seconds)


ProgressFn = Callable[[float, str], None]   # (0..1, mensagem)


@dataclass
class TaskInfo:
    id: int
    name: str
    state: str = "queued"          # queued | running | done | failed | cancelled
    progress: float = 0.0
    message: str = ""
    error: str = ""
    result: Any = None
    started: float = 0.0
    finished: float = 0.0
    token: CancelToken = field(default_factory=CancelToken)
    group: str = ""

    @property
    def active(self) -> bool:
        return self.state in ("queued", "running")


class TaskManager:
    """Executa funções `fn(token, progress)` em threads. Notifica ouvintes a cada mudança (de qualquer thread)."""

    def __init__(self, max_workers: int = 3) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="aae-task")
        self._ids = itertools.count(1)
        self._tasks: dict[int, TaskInfo] = {}
        self._listeners: list[Callable[[TaskInfo], None]] = []
        self._lock = threading.RLock()

    def add_listener(self, fn: Callable[[TaskInfo], None]) -> None:
        self._listeners.append(fn)

    def _notify(self, info: TaskInfo) -> None:
        for fn in list(self._listeners):
            try:
                fn(info)
            except Exception:
                log.exception("ouvinte de tarefa falhou")

    def submit(self, name: str, fn: Callable[[CancelToken, ProgressFn], Any], group: str = "",
               on_done: Callable[[TaskInfo], None] | None = None) -> TaskInfo:
        info = TaskInfo(id=next(self._ids), name=name, group=group)
        with self._lock:
            self._tasks[info.id] = info
        self._notify(info)

        def progress(frac: float, msg: str = "") -> None:
            with self._lock:
                # Progresso pode chegar de vários chunks em paralelo: nunca andar para trás.
                info.progress = max(info.progress, max(0.0, min(1.0, float(frac))))
                if msg:
                    info.message = msg
            self._notify(info)

        def run() -> None:
            info.state, info.started = "running", time.time()
            self._notify(info)
            try:
                info.token.check()
                info.result = fn(info.token, progress)
                info.state, info.progress = "done", 1.0
            except Cancelled:
                info.state, info.message = "cancelled", "Cancelado"
            except Exception as exc:  # noqa: BLE001 - registramos e informamos
                info.state = "failed"
                info.error = getattr(exc, "message", None) or str(exc)
                log.error("Tarefa '%s' falhou:\n%s", name, traceback.format_exc())
            finally:
                info.finished = time.time()
                self._notify(info)
                if on_done:
                    try:
                        on_done(info)
                    except Exception:
                        log.exception("on_done falhou")

        self._pool.submit(run)
        return info

    def cancel(self, task_id: int) -> None:
        info = self._tasks.get(task_id)
        if info:
            info.token.cancel()

    def cancel_group(self, group: str) -> None:
        for t in list(self._tasks.values()):
            if t.group == group and t.active:
                t.token.cancel()

    def cancel_all(self) -> None:
        for t in list(self._tasks.values()):
            if t.active:
                t.token.cancel()

    def active(self) -> list[TaskInfo]:
        return [t for t in self._tasks.values() if t.active]

    def get(self, task_id: int) -> TaskInfo | None:
        return self._tasks.get(task_id)

    def shutdown(self, wait: bool = False) -> None:
        self.cancel_all()
        self._pool.shutdown(wait=wait, cancel_futures=True)

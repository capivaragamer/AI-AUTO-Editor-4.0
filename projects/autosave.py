"""Autosave: a interface chama tick() num QTimer; se houver mudanças, grava em segundo plano."""
from __future__ import annotations

import time

from editor.model import Project
from projects.persistence import ProjectIO


class AutoSaver:
    def __init__(self, io: ProjectIO, interval_s: int = 45, backup_every_s: int = 300, enabled: bool = True) -> None:
        self.io = io
        self.interval = max(5, int(interval_s))
        self.backup_every = backup_every_s
        self.enabled = enabled
        self._last_tick_rev: dict[str, int] = {}
        self._last_backup = time.time()
        self.last_saved_at = 0.0
        self.last_error = ""
        self._last_attempt = 0.0

    def configure(self, interval_s: int, enabled: bool) -> None:
        self.interval, self.enabled = max(5, int(interval_s)), enabled

    def tick(self, project: Project | None) -> bool:
        """True se iniciou uma gravação."""
        if not (self.enabled and project and project.dirty):
            return False
        if time.time() - self._last_attempt < self.interval:          # respeita o intervalo configurado
            return False
        if self._last_tick_rev.get(project.id) == project.revision:
            return False
        self._last_attempt = time.time()
        rev = project.revision
        self._last_tick_rev[project.id] = rev
        backup = (time.time() - self._last_backup) >= self.backup_every
        if backup:
            self._last_backup = time.time()
        fut = self.io.save_async(project, backup=backup)

        def done(f):
            error = f.exception()
            if error:
                # Permite tentar novamente a mesma revisão no próximo intervalo.
                if self._last_tick_rev.get(project.id) == rev:
                    self._last_tick_rev.pop(project.id, None)
                self.last_error = str(error)
            else:
                self.last_saved_at, self.last_error = time.time(), ""

        fut.add_done_callback(done)
        return True

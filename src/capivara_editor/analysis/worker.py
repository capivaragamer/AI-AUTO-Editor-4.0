from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot

from capivara_editor.analysis.orchestrator import (
    AnalysisConfig, AnalysisOrchestrator, AnalysisReport,
)


class AnalysisWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(
        self, asset_id: str, source: Path, duration_seconds: float,
        history_database: Path, config: AnalysisConfig | None = None,
    ) -> None:
        super().__init__()
        self.asset_id = asset_id
        self.source = Path(source)
        self.duration_seconds = duration_seconds
        self.history_database = Path(history_database)
        self.config = config or AnalysisConfig()
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    @Slot()
    def run(self) -> None:
        orchestrator = AnalysisOrchestrator(
            self.history_database, self.config, cancel_event=self.cancel_event,
        )
        try:
            report = orchestrator.analyze(
                self.asset_id, self.source, self.duration_seconds,
                on_progress=self.progress.emit,
            )
            self.finished.emit(report)
        except Exception as exc:
            self.failed.emit(str(exc))

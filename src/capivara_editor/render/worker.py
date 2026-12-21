from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal, Slot

from capivara_editor.core.contracts import MediaAsset
from capivara_editor.core.project import Project
from capivara_editor.render.ffmpeg import ExportError, ExportResult, ExportSettings, FFmpegExporter


class ExportWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)
    log = Signal(str)

    def __init__(
        self, project: Project, assets: dict[str, MediaAsset],
        settings: ExportSettings, cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self.project = project
        self.assets = assets
        self.settings = settings
        self.cancel_event = cancel_event

    @Slot()
    def run(self) -> None:
        try:
            if self.project.duration <= 0:
                raise ExportError("projeto vazio: adicione clipes antes de exportar")
            if not any(
                track.kind.value in {"video", "overlay"} and not track.muted
                and any(not clip.muted for clip in track.clips)
                for track in self.project.tracks
            ):
                raise ExportError("nao ha clipes de video ativos na timeline")
            exporter = FFmpegExporter()
            result = exporter.export(
                self.project, self.assets, self.settings,
                cancel_event=self.cancel_event, on_log=self.log.emit,
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))

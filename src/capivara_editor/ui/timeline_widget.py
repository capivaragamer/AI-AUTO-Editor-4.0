from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from capivara_editor.core.project import Project, TrackKind


class TimelineWidget(QWidget):
    clip_selected = Signal(str, str)

    ROW_HEIGHT = 54
    HEADER_WIDTH = 150
    PIXELS_PER_SECOND = 80.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project = Project("Novo projeto")
        self._selected: tuple[str, str] | None = None
        self.setMinimumHeight(220)
        self.setMinimumWidth(600)
        self.setMouseTracking(True)

    def set_project(self, project: Project) -> None:
        self._project = project
        self.updateGeometry()
        self.update()

    @property
    def selected_clip(self) -> tuple[str, str] | None:
        return self._selected

    def sizeHint(self):
        rows = max(3, len(self._project.tracks))
        width = self.HEADER_WIDTH + max(900, int(self._project.duration * self.PIXELS_PER_SECOND) + 100)
        return self.minimumSizeHint().expandedTo(self.minimumSize()).__class__(width, rows * self.ROW_HEIGHT + 40)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0b1220"))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tracks = self._project.tracks
        ruler_y = 28
        painter.setPen(QPen(QColor("#64748b"), 1))
        painter.drawLine(self.HEADER_WIDTH, ruler_y, self.width(), ruler_y)
        visible_seconds = max(1, int((self.width() - self.HEADER_WIDTH) / self.PIXELS_PER_SECOND))
        for second in range(visible_seconds + 1):
            x = self.HEADER_WIDTH + int(second * self.PIXELS_PER_SECOND)
            painter.setPen(QPen(QColor("#334155"), 1))
            painter.drawLine(x, ruler_y, x, self.height())
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(x + 3, 18, f"{second}s")
        for index, track in enumerate(tracks):
            y = 36 + index * self.ROW_HEIGHT
            painter.fillRect(0, y, self.width(), self.ROW_HEIGHT - 2, QColor("#111c2e"))
            painter.setPen(QColor("#dbeafe"))
            painter.drawText(12, y + 30, track.name)
            for clip in track.clips:
                x = self.HEADER_WIDTH + int(clip.timeline_start * self.PIXELS_PER_SECOND)
                width = max(5, int(clip.duration * self.PIXELS_PER_SECOND))
                color = QColor("#2563eb") if track.kind is TrackKind.VIDEO else QColor("#0f766e")
                if self._selected == (track.track_id, clip.clip_id):
                    color = QColor("#f59e0b")
                painter.setPen(QPen(color.lighter(135), 1))
                painter.setBrush(color)
                painter.drawRoundedRect(x, y + 7, width, self.ROW_HEIGHT - 18, 5, 5)
                painter.setPen(QColor("#f8fafc"))
                painter.drawText(x + 7, y + 27, clip.asset_id[:10])
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or event.position().x() < self.HEADER_WIDTH:
            return
        row = int((event.position().y() - 36) // self.ROW_HEIGHT)
        if row < 0 or row >= len(self._project.tracks):
            self._selected = None
            self.update()
            return
        track = self._project.tracks[row]
        time = (event.position().x() - self.HEADER_WIDTH) / self.PIXELS_PER_SECOND
        selected = next((clip for clip in track.clips if clip.timeline_start <= time <= clip.timeline_end), None)
        self._selected = (track.track_id, selected.clip_id) if selected else None
        if selected:
            self.clip_selected.emit(track.track_id, selected.clip_id)
        self.update()
        super().mousePressEvent(event)

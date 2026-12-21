from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from capivara_editor.core.project import Clip, Project, TrackKind


class TimelineWidget(QWidget):
    clip_selected = Signal(str, str)
    clip_move_requested = Signal(str, str, float)
    clip_trim_requested = Signal(str, str, float, float, float)
    playhead_changed = Signal(float)

    ROW_HEIGHT = 54
    HEADER_WIDTH = 150
    PIXELS_PER_SECOND = 80.0
    EDGE_HIT_PIXELS = 9.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project = Project("Novo projeto")
        self._selected: tuple[str, str] | None = None
        self._playhead = 0.0
        self._press_x = 0.0
        self._drag_origin = 0.0
        self._drag_clip: Clip | None = None
        self._drag_track_id: str | None = None
        self._drag_mode: str | None = None
        self._drag_changed = False
        self.setMinimumHeight(220)
        self.setMinimumWidth(1100)
        self.setMouseTracking(True)

    def set_project(self, project: Project) -> None:
        self._project = project
        needed_width = self.HEADER_WIDTH + int(max(10.0, project.duration + 2) * self.PIXELS_PER_SECOND)
        self.setMinimumWidth(max(1100, needed_width))
        self.updateGeometry()
        self.update()

    @property
    def selected_clip(self) -> tuple[str, str] | None:
        return self._selected

    @property
    def playhead(self) -> float:
        return self._playhead

    def _hit_test(self, x: float, y: float) -> tuple[str, Clip, str] | None:
        row = int((y - 36) // self.ROW_HEIGHT)
        if row < 0 or row >= len(self._project.tracks):
            return None
        track = self._project.tracks[row]
        for clip in track.clips:
            left = self.HEADER_WIDTH + clip.timeline_start * self.PIXELS_PER_SECOND
            right = self.HEADER_WIDTH + clip.timeline_end * self.PIXELS_PER_SECOND
            if left <= x <= right:
                if x - left <= self.EDGE_HIT_PIXELS:
                    mode = "trim_left"
                elif right - x <= self.EDGE_HIT_PIXELS:
                    mode = "trim_right"
                else:
                    mode = "move"
                return track.track_id, clip, mode
        return None

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0b1220"))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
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
        for index, track in enumerate(self._project.tracks):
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
        playhead_x = self.HEADER_WIDTH + int(self._playhead * self.PIXELS_PER_SECOND)
        painter.setPen(QPen(QColor("#f43f5e"), 2))
        painter.drawLine(playhead_x, 20, playhead_x, self.height())
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x, y = event.position().x(), event.position().y()
        if x < self.HEADER_WIDTH:
            return
        hit = self._hit_test(x, y)
        if hit:
            track_id, clip, mode = hit
            self._selected = (track_id, clip.clip_id)
            self._drag_track_id = track_id
            self._drag_clip = clip
            self._drag_mode = mode
            self._press_x = x
            self._drag_origin = clip.timeline_start
            self._drag_changed = False
            self.clip_selected.emit(track_id, clip.clip_id)
            self._playhead = max(
                clip.timeline_start,
                min(clip.timeline_end, (x - self.HEADER_WIDTH) / self.PIXELS_PER_SECOND),
            )
            self.playhead_changed.emit(self._playhead)
        else:
            # Empty timeline/ruler click moves the playhead without losing clip selection.
            self._playhead = max(0.0, (x - self.HEADER_WIDTH) / self.PIXELS_PER_SECOND)
            self.playhead_changed.emit(self._playhead)
        self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_clip is not None:
            delta = abs(event.position().x() - self._press_x)
            self._drag_changed = self._drag_changed or delta >= 3.0
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_clip is not None:
            clip = self._drag_clip
            track_id = self._drag_track_id
            delta_seconds = (event.position().x() - self._press_x) / self.PIXELS_PER_SECOND
            if self._drag_changed and track_id is not None:
                if self._drag_mode == "move":
                    self.clip_move_requested.emit(track_id, clip.clip_id, max(0.0, self._drag_origin + delta_seconds))
                elif self._drag_mode == "trim_left":
                    new_in = clip.source_in + delta_seconds * clip.speed
                    new_start = clip.timeline_start + delta_seconds
                    self.clip_trim_requested.emit(track_id, clip.clip_id, new_in, clip.source_out, new_start)
                elif self._drag_mode == "trim_right":
                    new_out = clip.source_out + delta_seconds * clip.speed
                    self.clip_trim_requested.emit(track_id, clip.clip_id, clip.source_in, new_out, clip.timeline_start)
            self._drag_clip = None
            self._drag_track_id = None
            self._drag_mode = None
            self._drag_changed = False
        super().mouseReleaseEvent(event)

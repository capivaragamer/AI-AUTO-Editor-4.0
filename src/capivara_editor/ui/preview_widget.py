from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget


class PreviewWidget(QWidget):
    """Qt Multimedia preview surface with synchronized position and audio output."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._current_path: Path | None = None
        self._pending_seek_ms: int | None = None
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.video_output = QVideoWidget(self)
        self.player.setVideoOutput(self.video_output)

        self.play_button = QPushButton("▶")
        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.setRange(0, 0)
        self.time_label = QLabel("00:00 / 00:00")
        self.status_label = QLabel("Nenhuma mídia carregada")

        controls = QHBoxLayout()
        controls.addWidget(self.play_button)
        controls.addWidget(self.position_slider, 1)
        controls.addWidget(self.time_label)
        layout = QVBoxLayout(self)
        layout.addWidget(self.video_output, 1)
        layout.addLayout(controls)
        layout.addWidget(self.status_label)

        self.play_button.clicked.connect(self.toggle_playback)
        self.position_slider.sliderMoved.connect(self.player.setPosition)
        self.player.positionChanged.connect(self._position_changed)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.errorOccurred.connect(self._error_changed)
        self.audio_output.setVolume(1.0)

    def load_media(self, path: Path) -> None:
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"arquivo de preview nao encontrado: {resolved}")
        if self._current_path == resolved:
            return
        self.player.stop()
        self._pending_seek_ms = None
        self.player.setSource(QUrl.fromLocalFile(str(resolved)))
        self._current_path = resolved
        self.status_label.setText(resolved.name)
        self.position_slider.setValue(0)

    def clear_media(self) -> None:
        self.player.stop()
        self.player.setSource(QUrl())
        self._current_path = None
        self._pending_seek_ms = None
        self.position_slider.setValue(0)
        self.position_slider.setRange(0, 0)
        self.status_label.setText("Nenhuma mídia carregada")

    def seek(self, milliseconds: int) -> None:
        target = max(0, milliseconds)
        duration = self.player.duration()
        if duration <= 0:
            self._pending_seek_ms = target
            return
        self._pending_seek_ms = None
        self.player.setPosition(min(target, duration))

    def toggle_playback(self) -> None:
        if self.player.source().isEmpty():
            self.status_label.setText("Carregue uma mídia para reproduzir")
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _position_changed(self, position: int) -> None:
        if not self.position_slider.isSliderDown():
            self.position_slider.setValue(position)
        self._update_time_label(position, self.player.duration())

    def _duration_changed(self, duration: int) -> None:
        self.position_slider.setRange(0, max(0, duration))
        if duration > 0 and self._pending_seek_ms is not None:
            target = min(self._pending_seek_ms, duration)
            self._pending_seek_ms = None
            self.player.setPosition(target)
        self._update_time_label(self.player.position(), duration)

    def _state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self.play_button.setText("Ⅱ" if state == QMediaPlayer.PlaybackState.PlayingState else "▶")

    def _error_changed(self, error, message: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            self.status_label.setText(f"Falha no preview: {message}")

    def _update_time_label(self, position: int, duration: int) -> None:
        def stamp(value: int) -> str:
            seconds = max(0, value // 1000)
            return f"{seconds // 60:02d}:{seconds % 60:02d}"
        self.time_label.setText(f"{stamp(position)} / {stamp(duration)}")

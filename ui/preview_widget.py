"""Prévia: superfície de vídeo, controles de reprodução e o controlador de reprodução (relógio de parede corrigido pelo áudio)."""
from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl, Signal, QObject
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QSizePolicy, QSlider, QVBoxLayout, QWidget

from app import paths
from preview.compositor import Compositor, SourceMonitor
from preview.engine import AsyncRenderer, PreviewAudio
from preview.frame_source import FrameSource
from timeline.geometry import fmt_time
from ui.icons import icon
from ui.theme import P
from ui.widgets import make_button, make_tool

try:                                                  # áudio da prévia: se o Qt Multimedia faltar, a prévia continua (sem som)
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    HAVE_AUDIO = True
except Exception:                                     # noqa: BLE001
    HAVE_AUDIO = False

log = logging.getLogger("aae.preview.ui")


class PreviewController(QObject):
    positionChanged = Signal(float)
    playingChanged = Signal(bool)
    frameReady = Signal()
    audioStatus = Signal(str)
    sourceChanged = Signal(bool)

    def __init__(self, services) -> None:
        super().__init__()
        self.sv, self.ctx = services, services.ctx
        self.position = 0.0
        self.playing = False
        self._w0 = 0.0
        self._p0 = 0.0
        self._audio_rev = -1
        self._image: QImage | None = None
        self.frames = FrameSource(self.ctx.cache, self.ctx.settings.proxy.height)
        self.compositor = Compositor(self.ctx.project, self.frames, self.ctx.cache)
        self.renderer = AsyncRenderer(self.compositor, self._on_frame_thread)
        self.audio = PreviewAudio(self.ctx.project, self.ctx.cache, self.ctx.pcm, self.ctx.settings.audio, self._on_audio_thread)
        self.player = self.out = None
        if HAVE_AUDIO:
            try:
                self.player = QMediaPlayer()
                self.out = QAudioOutput()
                self.player.setAudioOutput(self.out)
                self.out.setVolume(0.9)
            except Exception:                                  # noqa: BLE001
                self.player = self.out = None
        self.source: tuple | None = None                      # (media_id, início, fim) quando está no monitor de fonte
        self._timeline_comp = self.compositor
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(15)
        self.timer.timeout.connect(self._tick)
        self.set_render_size(960, 540)

    # ------------------------------------------------------------------ projeto
    def rebind(self) -> None:
        self.pause()
        self.audio.cancel()
        was_source = self.source is not None
        self.source = None
        self.compositor = Compositor(self.ctx.project, self.frames, self.ctx.cache)
        self._timeline_comp = self.compositor
        self.renderer.comp = self.compositor
        self.audio = PreviewAudio(self.ctx.project, self.ctx.cache, self.ctx.pcm, self.ctx.settings.audio, self._on_audio_thread)
        self._audio_rev = -1
        self.position = 0.0
        if was_source:
            self.sourceChanged.emit(False)
        self.on_model_changed()

    def on_model_changed(self) -> None:
        """O modelo mudou: a prévia sempre lê o modelo, então invalida o cache de quadros e refaz o áudio de prévia."""
        if self.source:
            return
        was = self.playing
        if was:
            self.pause()
        self.renderer.invalidate(self.ctx.project.revision)
        self._audio_rev = -1
        self.audio.mark_dirty()
        self.position = min(self.position, max(self.ctx.project.video_end_time(), 0.0))
        self.request_frame()
        self.positionChanged.emit(self.position)

    def set_render_size(self, w: int, h: int) -> None:
        self.renderer.set_size(w, h)

    # ------------------------------------------------------------------ quadros
    def request_frame(self) -> None:
        self.renderer.request(self.position)

    def _on_frame_thread(self, t: float, frame: np.ndarray, rev: int) -> None:
        h, w = frame.shape[:2]
        img = QImage(frame.data, w, h, 3 * w, QImage.Format_BGR888).copy()
        self.sv.bridge.in_main(lambda: self._set_image(img, rev))

    def _set_image(self, img: QImage, rev: int) -> None:
        if rev != self.renderer.revision:
            return
        self._image = img
        self.frameReady.emit()

    @property
    def image(self) -> QImage | None:
        return self._image

    # ------------------------------------------------------------------ áudio
    def _on_audio_thread(self, path: Path, rev: int) -> None:
        self.sv.bridge.in_main(lambda: self._load_audio(path, rev))

    def _load_audio(self, path: Path, rev: int) -> None:
        if self.player is None:
            return
        if rev >= 0 and (rev != self.ctx.project.revision or self.audio.ready_revision != rev):
            return
        try:
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self._audio_rev = rev
            self.audioStatus.emit("")
            if self.playing:
                self.player.setPosition(int(self.position * 1000))
                self.player.play()
        except Exception:                                      # noqa: BLE001
            log.exception("falha ao carregar o áudio da prévia")

    # ------------------------------------------------------------------ monitor de fonte (pré-visualizar um momento do original)
    def preview_source(self, media_id: str, start: float, end: float) -> None:
        m = self.ctx.project.media.get(media_id)
        if not m or m.kind != "video":
            return
        self.pause()
        self.source = (media_id, start, end)
        self.compositor = SourceMonitor(self.ctx.project, self.frames, media_id, start)
        self.renderer.comp = self.compositor
        self.renderer.invalidate(-1)
        self.position = 0.0
        if self.player is not None:
            try:
                self.player.setSource(QUrl.fromLocalFile(m.path))
                self._audio_rev = -2                               # áudio do próprio arquivo (o QMediaPlayer toca o som de um vídeo)
            except Exception:                                      # noqa: BLE001
                pass
        self.audioStatus.emit(f"Monitor de fonte: {m.name} ({start:.1f}s – {end:.1f}s). Clique em “Voltar à montagem” para sair.")
        self.sourceChanged.emit(True)
        self.request_frame()
        self.positionChanged.emit(0.0)
        self.play()

    def exit_source(self) -> None:
        if self.source is None:
            return
        self.pause()
        self.source = None
        self.compositor = self._timeline_comp = Compositor(self.ctx.project, self.frames, self.ctx.cache)
        self.renderer.comp = self.compositor
        self.renderer.invalidate(self.ctx.project.revision)
        self._audio_rev = -1
        self.audio.mark_dirty()
        self.audioStatus.emit("")
        self.sourceChanged.emit(False)
        self.position = 0.0
        self.request_frame()
        self.positionChanged.emit(0.0)

    # ------------------------------------------------------------------ reprodução
    def total(self) -> float:
        if self.source:
            return max(0.1, self.source[2] - self.source[1])
        return max(self.ctx.project.video_end_time(), 0.0)

    def play(self) -> None:
        if self.playing or self.total() <= 0:
            return
        if self.position >= self.total() - 1e-3:
            self.position = 0.0
        self.playing = True
        self._w0, self._p0 = time.perf_counter(), self.position
        if self.player is not None and self.source and self._audio_rev == -2:
            self.player.setPosition(int((self.source[1] + self.position) * 1000))
            self.player.play()
        elif self.player is not None and self._audio_rev >= 0:
            self.player.setPosition(int(self.position * 1000))
            self.player.play()
        elif self.player is not None:
            self.audioStatus.emit("Preparando o áudio da prévia… (o vídeo já toca)")
        self.timer.start()
        self.playingChanged.emit(True)

    def pause(self) -> None:
        if not self.playing:
            return
        self.playing = False
        self.timer.stop()
        if self.player is not None:
            self.player.pause()
        self.playingChanged.emit(False)

    def toggle(self) -> None:
        self.pause() if self.playing else self.play()

    def seek(self, t: float, emit: bool = True) -> None:
        self.position = min(max(0.0, t), max(self.total(), 0.0))
        if self.playing:
            self._w0, self._p0 = time.perf_counter(), self.position
            if self.player is not None and self._audio_rev == -2 and self.source:
                self.player.setPosition(int((self.source[1] + self.position) * 1000))
            elif self.player is not None and self._audio_rev >= 0:
                self.player.setPosition(int(self.position * 1000))
        self.request_frame()
        if emit:
            self.positionChanged.emit(self.position)

    def _tick(self) -> None:
        pos = self._p0 + (time.perf_counter() - self._w0)
        if self.player is not None and self._audio_rev >= 0 and self.player.isPlaying():
            apos = self.player.position() / 1000.0
            if abs(apos - pos) > 0.09:                         # o áudio é a referência: corrige a deriva do relógio de parede
                self._w0, self._p0 = time.perf_counter(), apos
                pos = apos
        if pos >= self.total():
            self.position = self.total()
            self.pause()
            self.request_frame()
            self.positionChanged.emit(self.position)
            return
        self.position = pos
        self.request_frame()
        self.positionChanged.emit(pos)

    def set_volume(self, v: float) -> None:
        if self.out is not None:
            self.out.setVolume(max(0.0, min(1.0, v)))

    def snapshot(self, path: str) -> bool:
        fr = self.renderer.render_sync(self.position)
        h, w = fr.shape[:2]
        return QImage(fr.data, w, h, 3 * w, QImage.Format_BGR888).copy().save(path)

    def prepare_cache_clear(self) -> bool:
        """Quiesce os leitores antes de apagar arquivos que o Windows pode manter abertos."""
        self.pause()
        self.audio.cancel()
        if self.audio.busy:
            return False
        if not self.renderer.wait_idle(10.0):
            self.audio = PreviewAudio(self.ctx.project, self.ctx.cache, self.ctx.pcm, self.ctx.settings.audio, self._on_audio_thread)
            self.audio.mark_dirty()
            return False
        self.frames.close()
        self.ctx.pcm.close()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        return True

    def after_cache_clear(self) -> None:
        self.audio = PreviewAudio(self.ctx.project, self.ctx.cache, self.ctx.pcm, self.ctx.settings.audio, self._on_audio_thread)
        self._audio_rev = -1
        self.renderer.invalidate(self.ctx.project.revision)
        if self.source:
            media = self.ctx.project.media.get(self.source[0])
            if media is not None and self.player is not None:
                self.player.setSource(QUrl.fromLocalFile(media.path))
                self._audio_rev = -2
        else:
            self.audio.mark_dirty()
        self.request_frame()

    def shutdown(self) -> None:
        self.timer.stop()
        self.audio.cancel()
        stopped = self.renderer.stop()
        if stopped:
            self.frames.close()
        else:
            log.error("renderer da prévia ainda está ativo; mantendo o FrameSource vivo até o encerramento do processo")
        if self.player is not None:
            self.player.stop()


class PreviewSurface(QWidget):
    def __init__(self, ctrl: PreviewController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctrl = ctrl
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        hero = paths.resource_path("hero.png")
        self._hero = QPixmap(str(hero)) if hero.exists() else QPixmap()
        ctrl.frameReady.connect(self.update)

    def resizeEvent(self, e) -> None:  # noqa: N802
        dpr = self.devicePixelRatioF()
        w = min(1920, max(320, int(self.width() * dpr)))
        self.ctrl.set_render_size(w, int(w * 9 / 16) if self.ctrl.ctx.project.settings.width * 9 == self.ctrl.ctx.project.settings.height * 16 else
                                  int(w * self.ctrl.ctx.project.settings.height / max(1, self.ctrl.ctx.project.settings.width)))
        self.ctrl.request_frame()

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#000000"))
        ps = self.ctrl.ctx.project.settings
        aspect = ps.width / max(1, ps.height)
        W, H = self.width(), self.height()
        w, h = (W, W / aspect) if W / aspect <= H else (H * aspect, H)
        r = QRectF((W - w) / 2, (H - h) / 2, w, h)
        if self.ctrl.ctx.project.video_end_time() <= 0:
            if not self._hero.isNull():
                k = max(r.width() / self._hero.width(), r.height() / self._hero.height())
                sw, sh = r.width() / k, r.height() / k
                p.drawPixmap(r, self._hero, QRectF((self._hero.width() - sw) / 2, (self._hero.height() - sh) / 2, sw, sh))
            p.fillRect(r, QColor(2, 6, 26, 150))
            p.setPen(QColor(P["text"]))
            f = p.font()
            f.setPixelSize(15)
            f.setBold(True)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, "Importe um vídeo e gere a montagem\npara ver a prévia aqui")
        elif self.ctrl.image is not None:
            p.drawImage(r, self.ctrl.image)
        p.setPen(QPen(QColor(P["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r.adjusted(0, 0, -1, -1))


class PreviewPanel(QWidget):
    fullscreenToggled = Signal(bool)

    def __init__(self, services, ctrl: PreviewController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx, self.ctrl = services, services.ctx, ctrl
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)
        top = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icon("video", P["cyan"], 18).pixmap(18, 18))
        top.addWidget(ic)
        self.quality = QComboBox()
        self.quality.addItems(["Prévia em Alta Qualidade", "Prévia Rápida (menor resolução)"])
        self.quality.setToolTip("A prévia lê a montagem real. A rápida renderiza em resolução menor para editar mais fluido.")
        top.addWidget(self.quality)
        top.addStretch(1)
        self.res = QComboBox()
        self.res.addItems(["Auto", "1080p", "720p", "540p"])
        self.res.setCurrentIndex(0)
        top.addWidget(self.res)
        self.b_full = make_tool("fullscreen", "Maximizar a prévia", True, 18)
        top.addWidget(self.b_full)
        root.addLayout(top)
        self.surface = PreviewSurface(ctrl)
        root.addWidget(self.surface, 1)
        self.status = QLabel("")
        self.status.setProperty("role", "dim")
        self.b_back_src = make_button("Voltar à montagem", "film", "primary")
        self.b_back_src.hide()
        src_row = QHBoxLayout()
        src_row.addWidget(self.status, 1)
        src_row.addWidget(self.b_back_src)
        root.addLayout(src_row)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.b_prev = make_tool("prev", "Corte anterior (↑)", size=20)
        self.b_back = make_tool("back_frame", "Voltar 1 quadro (←)", size=20)
        self.b_play = make_button("", "play", "primary", "Reproduzir / pausar (Espaço)", icon_size=22)
        self.b_play.setFixedSize(46, 40)
        self.b_fwd = make_tool("fwd_frame", "Avançar 1 quadro (→)", size=20)
        self.b_next = make_tool("next", "Próximo corte (↓)", size=20)
        for b in (self.b_prev, self.b_back, self.b_play, self.b_fwd, self.b_next):
            row.addWidget(b)
        self.time = QLabel("00:00:00 / 00:00:00")
        self.time.setStyleSheet("font-weight:700; font-size:14px;")
        row.addSpacing(10)
        row.addWidget(self.time)
        row.addStretch(1)
        row.addWidget(make_tool("speaker", "Volume da prévia", size=18))
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(90)
        self.vol.setFixedWidth(90)
        row.addWidget(self.vol)
        self.b_snap = make_tool("camera", "Salvar o quadro atual como imagem", size=20)
        row.addWidget(self.b_snap)
        root.addLayout(row)
        # ----- ligações
        self.b_play.clicked.connect(ctrl.toggle)
        self.b_back.clicked.connect(lambda: ctrl.seek(ctrl.position - self.ctx.project.settings.frame_dur))
        self.b_fwd.clicked.connect(lambda: ctrl.seek(ctrl.position + self.ctx.project.settings.frame_dur))
        self.b_prev.clicked.connect(lambda: self._cut(-1))
        self.b_next.clicked.connect(lambda: self._cut(1))
        self.vol.valueChanged.connect(lambda v: ctrl.set_volume(v / 100.0))
        self.b_snap.clicked.connect(self._snapshot)
        self.b_full.toggled.connect(self.fullscreenToggled)
        self.quality.currentIndexChanged.connect(self._render_size)
        self.res.currentIndexChanged.connect(self._render_size)
        ctrl.positionChanged.connect(self._update_time)
        ctrl.playingChanged.connect(self._playing)
        ctrl.audioStatus.connect(self.status.setText)
        self.b_back_src.clicked.connect(ctrl.exit_source)
        ctrl.sourceChanged.connect(self.b_back_src.setVisible)

    def _render_size(self) -> None:
        h = {0: 0, 1: 1080, 2: 720, 3: 540}[self.res.currentIndex()]
        if self.quality.currentIndex() == 1:
            h = min(h or 540, 540)
        if h:
            ps = self.ctx.project.settings
            self.ctrl.set_render_size(int(h * ps.width / max(1, ps.height)), h)
        else:
            self.surface.resizeEvent(None)
        self.ctrl.request_frame()

    def _cut(self, d: int) -> None:
        pts = self.ctx.editor.cut_points()
        eps = self.ctx.project.settings.frame_dur / 2
        cand = [t for t in pts if (t > self.ctrl.position + eps if d > 0 else t < self.ctrl.position - eps)]
        if cand:
            self.sv.seekRequested.emit(cand[0] if d > 0 else cand[-1])

    def _snapshot(self) -> None:
        name, _ = QFileDialog.getSaveFileName(self, "Salvar quadro", str(paths.exports_dir() / "quadro.png"), "Imagem PNG (*.png)")
        if name:
            self.sv.toast("ok" if self.ctrl.snapshot(name) else "err", "Quadro salvo." if True else "")

    def _playing(self, on: bool) -> None:
        self.b_play.setIcon(icon("pause" if on else "play", "#FFFFFF", 22))

    def _update_time(self, t: float) -> None:
        fps = self.ctx.project.settings.fps
        self.time.setText(f"{fmt_time(t, fps, True)} / {fmt_time(self.ctrl.total(), fps, True)}")

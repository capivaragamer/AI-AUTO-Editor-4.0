"""Exportação: presets, resolução, FPS, codec, encoder (NVENC de verdade ou CPU), qualidade, destino, progresso REAL, cancelar e resultado."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from app.errors import AppError
from app.tasks import TaskInfo
from render.encoders import QUALITY_LABELS, RESOLUTIONS
from ui.theme import P
from ui.widgets import Card, Pill, label, make_button


class ExportPanel(QWidget):
    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        self._task: TaskInfo | None = None
        self._t0 = 0.0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        scroll.setWidget(host)
        outer.addWidget(scroll)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        c = Card("Formato", "export")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.preset = QComboBox()
        for k, t in (("720p", "720p (HD)"), ("1080p", "1080p (Full HD)"), ("1440p", "1440p (2K)"), ("2160p", "2160p (4K)"), ("project", "Igual ao projeto")):
            self.preset.addItem(t, k)
        self.fps = QComboBox()
        for v, t in ((0, "Igual ao projeto"), (24, "24"), (25, "25"), (30, "30"), (50, "50"), (60, "60")):
            self.fps.addItem(t, v)
        self.codec = QComboBox()
        self.codec.addItem("H.264 (compatível com tudo)", "h264")
        self.codec.addItem("H.265 / HEVC (menor, menos compatível)", "h265")
        self.encoder = QComboBox()
        self.encoder.addItem("Automático (NVENC se funcionar)", "auto")
        self.encoder.addItem("GPU NVIDIA (NVENC)", "nvenc")
        self.encoder.addItem("CPU (x264/x265)", "cpu")
        self.quality = QComboBox()
        for k, t in QUALITY_LABELS.items():
            self.quality.addItem(t, k)
        self.container = QComboBox()
        for k in ("mp4", "mkv", "mov"):
            self.container.addItem(k.upper(), k)
        self.bitrate = QSpinBox()
        self.bitrate.setRange(0, 200000)
        self.bitrate.setSingleStep(1000)
        self.bitrate.setSpecialValueText("Automático (qualidade constante)")
        self.bitrate.setSuffix(" kbps")
        self.abitrate = QComboBox()
        for k in (320, 256, 192, 128):
            self.abitrate.addItem(f"AAC {k} kbps", k)
        for t, w in (("Resolução", self.preset), ("FPS", self.fps), ("Codec", self.codec), ("Codificador", self.encoder), ("Qualidade", self.quality),
                     ("Contêiner", self.container), ("Bitrate", self.bitrate), ("Áudio", self.abitrate)):
            form.addRow(t, w)
        c.body.addLayout(form)
        self.enc_status = label("", "dim", wrap=True)
        c.body.addWidget(self.enc_status)
        self.estimate = label("", "muted")
        c.body.addWidget(self.estimate)
        lay.addWidget(c)
        d = Card("Destino", "folder")
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.b_browse = make_button("Escolher…", "folder")
        row.addWidget(self.path, 1)
        row.addWidget(self.b_browse)
        d.body.addLayout(row)
        lay.addWidget(d)
        self.b_export = make_button("EXPORTAR VÍDEO", "rocket", "primary", icon_size=20)
        self.b_export.setMinimumHeight(46)
        lay.addWidget(self.b_export)
        pr = Card("Progresso", "clock")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.msg = label("Pronto para exportar.", "muted", wrap=True)
        self.b_cancel = make_button("Cancelar exportação", "x")
        self.b_cancel.hide()
        pr.body.addWidget(self.bar)
        pr.body.addWidget(self.msg)
        pr.body.addWidget(self.b_cancel)
        self.result = Card("Resultado", "check")
        self.res_text = label("", wrap=True)
        rrow = QHBoxLayout()
        self.b_open = make_button("Abrir vídeo", "play")
        self.b_folder = make_button("Abrir pasta", "folder")
        rrow.addWidget(self.b_open)
        rrow.addWidget(self.b_folder)
        self.result.body.addWidget(self.res_text)
        self.result.body.addLayout(rrow)
        self.result.hide()
        lay.addWidget(pr)
        lay.addWidget(self.result)
        lay.addStretch(1)
        self.load()
        for w in (self.preset, self.fps, self.codec, self.encoder, self.quality, self.container, self.bitrate, self.abitrate):
            (w.currentIndexChanged if isinstance(w, QComboBox) else w.valueChanged).connect(self._changed)
        self.b_browse.clicked.connect(self._browse)
        self.b_export.clicked.connect(self.start)
        self.b_cancel.clicked.connect(self._cancel)
        self.b_open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self._last)))
        self.b_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._last).parent))))
        services.bridge.taskChanged.connect(self._task_changed)
        self._last = ""

    # ------------------------------------------------------------------ configurações
    def load(self) -> None:
        e = self.ctx.settings.export
        self._loading = True
        for combo, val in ((self.preset, e.preset), (self.codec, e.codec), (self.encoder, e.encoder), (self.quality, e.quality), (self.container, e.container),
                           (self.fps, int(e.fps)), (self.abitrate, self.ctx.settings.audio.export_audio_kbps)):
            combo.setCurrentIndex(max(0, combo.findData(val)))
        self._loading = False
        hw = self.ctx.hw
        self.enc_status.setText("NVENC (GPU) testado e funcionando ✔ — será usado no modo automático." if hw.nvenc_h264 else
                                "NVENC não está disponível neste computador (sem GPU NVIDIA compatível ou driver): a exportação usará a CPU.")
        self.path.setText(str(self.ctx.default_export_path()))
        self._estimate()

    def _changed(self) -> None:
        if self._loading:
            return
        e = self.ctx.settings.export
        e.preset, e.codec, e.encoder, e.quality, e.container = (self.preset.currentData(), self.codec.currentData(), self.encoder.currentData(),
                                                                 self.quality.currentData(), self.container.currentData())
        e.fps = float(self.fps.currentData())
        self.ctx.settings.audio.export_audio_kbps = int(self.abitrate.currentData())
        self.ctx.settings.save()
        p = Path(self.path.text())
        if p.suffix.lower().lstrip(".") != e.container:
            self.path.setText(str(p.with_suffix("." + e.container)))
        self._estimate()

    def _estimate(self) -> None:
        p = self.ctx.project
        dur = p.video_end_time()
        es = self.ctx.encode_settings()
        base = {"max": 28000, "high": 16000, "balanced": 9000, "small": 5000}[es.quality]
        k = (es.width * es.height) / (1920 * 1080) * (es.fps / 30.0) ** 0.7 * (0.6 if es.codec == "h265" else 1.0)
        kbps = es.bitrate_kbps or base * k
        mb = dur * (kbps + es.audio_kbps) / 8 / 1000
        self.estimate.setText(f"{es.width}×{es.height} · {es.fps:g} fps · duração {dur:.0f}s · tamanho estimado ≈ {mb:.0f} MB" if dur > 0 else "A timeline está vazia.")

    def _browse(self) -> None:
        name, _ = QFileDialog.getSaveFileName(self, "Salvar vídeo como", self.path.text(), "Vídeo (*.mp4 *.mkv *.mov)")
        if name:
            self.path.setText(name)

    # ------------------------------------------------------------------ exportar
    def start(self) -> None:
        ctx = self.ctx
        if self._task is not None:
            return
        if ctx.project.video_end_time() <= 0:
            QMessageBox.information(self, "Nada para exportar", "A timeline está vazia. Gere a montagem ou adicione clipes.")
            return
        self._changed()
        out = Path(self.path.text().strip())
        if not out.name:
            QMessageBox.warning(self, "Destino", "Escolha o arquivo de destino.")
            return
        if out.exists() and QMessageBox.question(self, "Substituir arquivo?", f"{out.name} já existe. Substituir?") != QMessageBox.Yes:
            return
        es = ctx.encode_settings(bitrate_kbps=int(self.bitrate.value()))
        self.result.hide()
        self._set_busy(True)
        self._t0 = time.time()
        self.msg.setText("Preparando a exportação…")
        self._task = self.sv.run(f"Exportando {out.name}", ctx.export_job(out, es), self._done, self._failed, group="export")

    def _set_busy(self, busy: bool) -> None:
        self.b_export.setEnabled(not busy)
        self.b_cancel.setVisible(busy)
        for w in (self.preset, self.fps, self.codec, self.encoder, self.quality, self.container, self.bitrate, self.abitrate, self.path, self.b_browse):
            w.setEnabled(not busy)

    def _task_changed(self, info: TaskInfo) -> None:
        if self._task is None or info.id != self._task.id:
            return
        if info.active:
            self.bar.setValue(int(info.progress * 1000))
            elapsed = time.time() - self._t0
            eta = f" · faltam ≈ {int(elapsed * (1 - info.progress) / info.progress)} s" if info.progress > 0.03 else ""
            self.msg.setText(f"{info.message} — {info.progress:.0%}{eta}")

    def _cancel(self) -> None:
        if self._task is not None:
            self.msg.setText("Cancelando…")
            self.ctx.tasks.cancel(self._task.id)
            self._finish("Exportação cancelada. Nenhum arquivo parcial foi deixado.")

    def _finish(self, text: str) -> None:
        self._task = None
        self._set_busy(False)
        self.msg.setText(text)

    def _failed(self, msg: str) -> None:
        self._finish("A exportação falhou.")
        self.bar.setValue(0)
        QMessageBox.critical(self, "A exportação falhou", msg)

    def _done(self, res) -> None:
        self._last = str(res.path)
        self._finish("Exportação concluída e verificada.")
        self.bar.setValue(1000)
        v = res.validation
        lines = [f"<b>{res.path.name}</b> — {res.size / 2**20:.0f} MB, {res.duration:.1f}s, {v.info.get('width')}×{v.info.get('height')}, {v.info.get('fps', 0):.2f} fps",
                 f"Codificador: {res.encoder}{' (GPU)' if res.gpu else ' (CPU)'} · tempo total {res.elapsed:.0f}s ({res.duration / max(res.elapsed, 0.1):.1f}× tempo real)",
                 f"Verificação: {res.frames} quadros, áudio {v.info.get('audio_codec', '—')}, decodifica início e fim sem erros ✔",
                 f"Partes reaproveitadas do cache: {res.chunks_reused}/{res.chunks}" if res.chunks_reused else ""]
        lines += [f"⚠ {w}" for w in res.warnings]
        if res.history_id:
            lines.append("As partes usadas foram registradas no histórico (evitadas nas próximas montagens “inéditas”).")
        self.res_text.setText("<br>".join(l for l in lines if l))
        if res.log_entry:
            with self.ctx.project.silent():
                self.ctx.project.export_log.append(res.log_entry)
        self.result.show()
        self.path.setText(str(self.ctx.default_export_path()))
        try:
            self.ctx.save_project()
        except AppError:
            pass
        self.sv.exportFinished.emit(res)
        self.sv.toast("ok", "Exportação concluída.")

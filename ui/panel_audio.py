"""Áudio (mixer por faixa, ducking, proteção de picos, medição) e Efeitos/Overlays (texto, imagem, vídeo extra, posições rápidas)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget)

from audio.mixer import AudioMixer
from editor.ops import EditError
from ui.panel_media import FILTER
from ui.panel_props import PRESETS
from ui.theme import P
from ui.widgets import Card, SliderRow, label, make_button, make_tool


def _scroll(widget: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setWidget(widget)
    return s


class AudioPanel(QWidget):
    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        host = QWidget()
        outer.addWidget(_scroll(host))
        lay = QVBoxLayout(host)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        self.tracks_card = Card("Faixas de áudio", "speaker")
        self.tracks_box = QVBoxLayout()
        self.tracks_card.body.addLayout(self.tracks_box)
        lay.addWidget(self.tracks_card)
        cfg = self.ctx.settings.audio
        d = Card("Ducking: música mais baixa quando há voz", "wave")
        self.duck = QCheckBox("Ativar ducking (opcional)")
        self.duck.setChecked(cfg.ducking_enabled)
        self.depth = SliderRow("Redução", -24, -3, cfg.ducking_db, 0.5, 1, " dB")
        self.attack = SliderRow("Ataque", 20, 500, cfg.ducking_attack_s * 1000, 10, 0, " ms")
        self.release = SliderRow("Soltura", 100, 2000, cfg.ducking_release_s * 1000, 50, 0, " ms")
        for w in (self.duck, self.depth, self.attack, self.release):
            d.body.addWidget(w)
        d.body.addWidget(label("Só atua em clipes de MÚSICA e é suave (sem degraus). A voz original nunca é processada.", "dim", wrap=True))
        lay.addWidget(d)
        q = Card("Qualidade e proteção", "check")
        self.protect = QCheckBox("Proteger contra clipping (só atua se a soma passar de 0 dBFS)")
        self.protect.setChecked(cfg.peak_protection)
        self.mdb = SliderRow("Música padrão", -40, 0, cfg.music_default_db, 0.5, 1, " dB")
        q.body.addWidget(self.protect)
        q.body.addWidget(self.mdb)
        q.body.addWidget(label("O áudio original passa SEM filtros: nada de redução de ruído, compressão, equalização ou mudança de tom.", "dim", wrap=True))
        lay.addWidget(q)
        m = Card("Medir a mixagem", "target")
        self.b_measure = make_button("Medir agora", "target")
        self.report = label("Mede pico, volume médio e se houve proteção de picos — com o mesmo motor da exportação.", "muted", wrap=True)
        m.body.addWidget(self.b_measure)
        m.body.addWidget(self.report)
        lay.addWidget(m)
        lay.addStretch(1)
        for w in (self.depth, self.attack, self.release, self.mdb):
            w.valueChanged.connect(self._save)
        for w in (self.duck, self.protect):
            w.toggled.connect(self._save)
        self.b_measure.clicked.connect(self._measure)
        self.refresh()

    def _save(self) -> None:
        c = self.ctx.settings.audio
        c.ducking_enabled, c.peak_protection = self.duck.isChecked(), self.protect.isChecked()
        c.ducking_db, c.ducking_attack_s, c.ducking_release_s = self.depth.value(), self.attack.value() / 1000, self.release.value() / 1000
        c.music_default_db = self.mdb.value()
        self.ctx.editor.music_default_db = c.music_default_db
        self.ctx.settings.save()
        self.sv.audioSettingsChanged.emit()

    def refresh(self) -> None:
        while self.tracks_box.count():
            it = self.tracks_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                while it.layout().count():
                    w = it.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
        for tr in self.ctx.project.ordered_tracks():
            row = QHBoxLayout()
            row.addWidget(label(f"{tr.name} — {tr.sub}"), 1)
            mute = make_tool("mute" if tr.muted else "speaker", "Silenciar a faixa", True, 16)
            mute.setChecked(tr.muted)
            solo = make_tool("solo", "Solo: só esta faixa (e as outras em solo) tocam", True, 16)
            solo.setChecked(tr.solo)
            mute.toggled.connect(lambda on, t=tr.id: self.ctx.editor.set_track(t, muted=on))
            solo.toggled.connect(lambda on, t=tr.id: self.ctx.editor.set_track(t, solo=on))
            row.addWidget(mute)
            row.addWidget(solo)
            w = QWidget()
            w.setLayout(row)
            self.tracks_box.addWidget(w)

    def _measure(self) -> None:
        ctx = self.ctx
        if ctx.project.video_end_time() <= 0:
            self.report.setText("A timeline está vazia.")
            return
        self.report.setText("Medindo…")
        self.b_measure.setEnabled(False)

        snap = ctx.snapshot()

        def worker(tok, pg):
            return AudioMixer(snap, ctx.settings.audio, workers=3, pcm=ctx.pcm).mix(0.0, None, tok, pg)[1]

        def done(rep):
            self.b_measure.setEnabled(True)
            self.report.setText(f"Pico: {rep.peak_db:.1f} dBFS · Volume médio (RMS): {rep.rms_db:.1f} dBFS · {rep.clips_mixed} trecho(s) · "
                                + ("proteção de picos aplicada (até -%.1f dB)" % rep.max_reduction_db if rep.protection_applied else "sem clipping: nada foi processado")
                                + (f" · ducking em {len(rep.voice_intervals)} trecho(s) de voz" if rep.ducking_applied else "")
                                + ("" if rep.exact else " · ⚠ usou decodificação por seek (o cache de áudio ainda não estava pronto)"))

        def failed(msg):
            self.b_measure.setEnabled(True)
            self.report.setText("Falhou: " + msg)

        self.sv.run("Medindo a mixagem", worker, done, failed, group="measure")


class OverlaysPanel(QWidget):
    def __init__(self, services, selection_fn, playhead_fn, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        self.selection, self.playhead = selection_fn, playhead_fn
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        host = QWidget()
        outer.addWidget(_scroll(host))
        lay = QVBoxLayout(host)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        c = Card("Adicionar", "plus")
        b1 = make_button("Texto", "text")
        b2 = make_button("Imagem (logo, marca d'água…)", "image")
        b3 = make_button("Vídeo extra (camada V2)", "video")
        b4 = make_button("Nova faixa de vídeo", "layers")
        for b in (b1, b2, b3, b4):
            c.body.addWidget(b)
        lay.addWidget(c)
        p = Card("Posição rápida do overlay selecionado", "target")
        grid = QGridLayout()
        for i, (t, x, y, s) in enumerate(PRESETS):
            b = make_button(t, "", "chip")
            b.clicked.connect(lambda _c=False, x=x, y=y, s=s: self._apply(x=x, y=y, scale=s))
            grid.addWidget(b, i // 2, i % 2)
        p.body.addLayout(grid)
        self.opa = SliderRow("Opacidade", 0, 100, 100, 1, 0, " %")
        self.fin = SliderRow("Fade-in", 0, 5, 0, 0.1, 1, " s")
        self.fout = SliderRow("Fade-out", 0, 5, 0, 0.1, 1, " s")
        p.body.addWidget(self.opa)
        p.body.addWidget(self.fin)
        p.body.addWidget(self.fout)
        p.body.addWidget(label("Para ajustes finos (rotação, recorte, cor do texto…) use a aba Editor Manual → Propriedades.", "dim", wrap=True))
        lay.addWidget(p)
        lay.addStretch(1)
        b1.clicked.connect(self.add_text)
        b2.clicked.connect(lambda: self.add_file("V3", "image"))
        b3.clicked.connect(lambda: self.add_file("V2", "video"))
        b4.clicked.connect(lambda: self.ctx.project.add_track("video", sub="Extra"))
        self.opa.valueChanged.connect(lambda v: self._apply(opacity=v / 100))
        self.fin.valueChanged.connect(lambda v: self._fade(fade_in=v))
        self.fout.valueChanged.connect(lambda v: self._fade(fade_out=v))

    def _apply(self, **kw) -> None:
        ids = [i for i in self.selection() if self.ctx.project.clips.get(i) and self.ctx.project.clips[i].kind != "audio"]
        if ids:
            self.ctx.editor.set_transform(ids, **kw)

    def _fade(self, **kw) -> None:
        ids = [i for i in self.selection() if i in self.ctx.project.clips]
        if ids:
            self.ctx.editor.set_props(ids, **kw)

    def add_text(self) -> None:
        try:
            c = self.ctx.editor.add_text_clip("V3", self.playhead(), "Seu texto aqui")
            self.sv.toast("ok", "Texto adicionado na faixa V3. Edite-o em Propriedades (duplo clique no clipe).")
        except EditError as exc:
            self.sv.toast("warn", str(exc))

    def add_file(self, track: str, kind: str) -> None:
        start = self.ctx.settings.last_open_dir or str(Path.home())
        name, _ = QFileDialog.getOpenFileName(self, "Escolher arquivo", start, FILTER)
        if not name:
            return
        ctx = self.ctx
        self.sv.run("Importando", lambda tok, pg: ctx.import_worker([name], tok, pg), lambda res: self._added(res, track), lambda m: self.sv.toast("err", m), group="import")

    def _added(self, res, track: str) -> None:
        media = self.ctx.apply_import(res)
        if not media:
            return
        m = media[0]
        try:
            self.ctx.editor.add_media_clip(m.id, track, self.playhead(), duration=None if m.kind == "video" else 5.0)
            self.sv.ensure_prepared(m)
        except EditError as exc:
            self.sv.toast("warn", str(exc))

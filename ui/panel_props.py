"""Propriedades do clipe selecionado. Cada controle atua sobre o MODELO (via Editor) e o painel sempre mostra o clipe que está selecionado."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from editor.ops import EditError
from ui.theme import P
from ui.widgets import Card, Pill, SliderRow, label, make_button

PRESETS = [("Tela cheia", 0, 0, 1.0), ("Canto sup. esq.", -0.3, -0.3, 0.35), ("Topo", 0, -0.3, 0.35), ("Canto sup. dir.", 0.3, -0.3, 0.35),
           ("Esquerda", -0.3, 0, 0.35), ("Centro", 0, 0, 0.5), ("Direita", 0.3, 0, 0.35),
           ("Canto inf. esq.", -0.3, 0.3, 0.35), ("Base", 0, 0.3, 0.35), ("Canto inf. dir.", 0.3, 0.3, 0.35)]


class PropertiesPanel(QWidget):
    def __init__(self, services, selection_fn, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        self.selection = selection_fn                      # () -> list[str] ids selecionados
        self._busy = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.empty = label("Selecione um clipe na timeline para ver e editar suas propriedades.", "muted", wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        outer.addWidget(self.empty, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        host = QWidget()
        self.scroll.setWidget(host)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        outer.addWidget(self.scroll, 1)
        # ---- cabeçalho
        self.head = Card()
        self.name = label("", name="Heading")
        self.kind = Pill("")
        r = QHBoxLayout()
        r.addWidget(self.name, 1)
        r.addWidget(self.kind)
        self.head.body.addLayout(r)
        self.info = label("", "dim", wrap=True)
        self.head.body.addWidget(self.info)
        lay.addWidget(self.head)
        # ---- tempo
        self.g_time = Card("Tempo", "clock")
        self.dur = SliderRow("Duração", 0.1, 120.0, 1.0, 0.1, 2, " s")
        self.speed = SliderRow("Velocidade", 0.25, 4.0, 1.0, 0.05, 2, "x")
        self.g_time.body.addWidget(self.dur)
        self.g_time.body.addWidget(self.speed)
        lay.addWidget(self.g_time)
        # ---- áudio
        self.g_audio = Card("Áudio", "speaker")
        self.vol = SliderRow("Volume", -60, 12, 0, 0.5, 1, " dB")
        self.fin = SliderRow("Fade-in", 0, 10, 0, 0.1, 1, " s")
        self.fout = SliderRow("Fade-out", 0, 10, 0, 0.1, 1, " s")
        self.mute = QCheckBox("Silenciar este clipe")
        self.role = QComboBox()
        for k, t in (("original", "Áudio original (voz do vídeo)"), ("voice", "Narração / voz"), ("music", "Música (recebe ducking)"), ("sfx", "Efeito sonoro")):
            self.role.addItem(t, k)
        for w in (self.vol, self.fin, self.fout, self.mute, self.role):
            self.g_audio.body.addWidget(w)
        lay.addWidget(self.g_audio)
        # ---- visual
        self.g_vis = Card("Imagem", "image")
        self.fit = QComboBox()
        for k, t in (("fit", "Ajustar (com barras)"), ("fill", "Preencher (corta)"), ("stretch", "Esticar")):
            self.fit.addItem(t, k)
        self.scale = SliderRow("Escala", 2, 800, 100, 1, 0, " %")
        self.px = SliderRow("Posição X", -100, 100, 0, 1, 0, " %")
        self.py = SliderRow("Posição Y", -100, 100, 0, 1, 0, " %")
        self.rot = SliderRow("Rotação", -180, 180, 0, 1, 0, "°")
        self.opa = SliderRow("Opacidade", 0, 100, 100, 1, 0, " %")
        self.vin = SliderRow("Fade-in", 0, 10, 0, 0.1, 1, " s")
        self.vout = SliderRow("Fade-out", 0, 10, 0, 0.1, 1, " s")
        self.crop = [SliderRow(t, 0, 90, 0, 1, 0, " %") for t in ("Recorte esq.", "Recorte topo", "Recorte dir.", "Recorte base")]
        for w in (self.fit, self.scale, self.px, self.py, self.rot, self.opa, self.vin, self.vout, *self.crop):
            self.g_vis.body.addWidget(w)
        grid = QGridLayout()
        grid.setSpacing(4)
        for i, (t, x, y, s) in enumerate(PRESETS):
            b = make_button(t, "", "chip")
            b.setToolTip("Posição rápida")
            b.clicked.connect(lambda _c=False, x=x, y=y, s=s: self._preset(x, y, s))
            grid.addWidget(b, i // 2, i % 2)
        self.g_vis.body.addLayout(grid)
        lay.addWidget(self.g_vis)
        # ---- texto
        self.g_text = Card("Texto", "text")
        self.txt = QPlainTextEdit()
        self.txt.setFixedHeight(70)
        self.tsize = SliderRow("Tamanho", 2, 30, 8, 0.5, 1, " %")
        self.tcolor = make_button("Cor do texto", "", "")
        self.tbg = make_button("Cor do fundo", "", "")
        self.tbg_off = make_button("Sem fundo", "", "flat")
        self.tbold = QCheckBox("Negrito com contorno")
        for w in (self.txt, self.tsize, self.tcolor, self.tbg, self.tbg_off, self.tbold):
            self.g_text.body.addWidget(w)
        lay.addWidget(self.g_text)
        # ---- ações
        self.g_act = Card("Ações", "layers")
        self.pin = QCheckBox("Fixar (a IA não troca este trecho)")
        b1 = make_button("Separar áudio", "speaker")
        b2 = make_button("Duplicar", "copy")
        b3 = make_button("Excluir", "trash")
        self.g_act.body.addWidget(self.pin)
        row = QHBoxLayout()
        for b in (b1, b2, b3):
            row.addWidget(b)
        self.g_act.body.addLayout(row)
        self.b_sep = b1
        lay.addWidget(self.g_act)
        lay.addStretch(1)
        # ---- ligações
        ed = lambda: self.ctx.editor
        sel = self.selection
        self.dur.valueChanged.connect(self._set_duration)
        self.speed.valueChanged.connect(lambda v: self._do(lambda: ed().set_props(sel(), speed=v)))
        self.vol.valueChanged.connect(lambda v: self._do(lambda: ed().set_props(sel(), volume_db=v)))
        self.fin.valueChanged.connect(lambda v: self._do(lambda: ed().set_props(sel(), fade_in=v)))
        self.fout.valueChanged.connect(lambda v: self._do(lambda: ed().set_props(sel(), fade_out=v)))
        self.vin.valueChanged.connect(lambda v: self._do(lambda: ed().set_props(sel(), fade_in=v)))
        self.vout.valueChanged.connect(lambda v: self._do(lambda: ed().set_props(sel(), fade_out=v)))
        self.mute.toggled.connect(lambda on: self._do(lambda: ed().set_props(sel(), muted=on)))
        self.role.currentIndexChanged.connect(lambda _i: self._do(lambda: ed().set_props(sel(), audio_role=self.role.currentData())))
        self.fit.currentIndexChanged.connect(lambda _i: self._do(lambda: ed().set_transform(sel(), fit=self.fit.currentData())))
        self.scale.valueChanged.connect(lambda v: self._do(lambda: ed().set_transform(sel(), scale=v / 100)))
        self.px.valueChanged.connect(lambda v: self._do(lambda: ed().set_transform(sel(), x=v / 100)))
        self.py.valueChanged.connect(lambda v: self._do(lambda: ed().set_transform(sel(), y=v / 100)))
        self.rot.valueChanged.connect(lambda v: self._do(lambda: ed().set_transform(sel(), rotation=v)))
        self.opa.valueChanged.connect(lambda v: self._do(lambda: ed().set_transform(sel(), opacity=v / 100)))
        for w, k in zip(self.crop, ("crop_l", "crop_t", "crop_r", "crop_b")):
            w.valueChanged.connect(lambda v, k=k: self._do(lambda: ed().set_transform(sel(), **{k: v / 100})))
        self.pin.toggled.connect(lambda on: self._do(lambda: ed().set_props(sel(), pinned=on)))
        self.txt.textChanged.connect(lambda: self._text(content=self.txt.toPlainText()))
        self.tsize.valueChanged.connect(lambda v: self._text(size=v / 100))
        self.tbold.toggled.connect(lambda on: self._text(bold=on, outline=on))
        self.tcolor.clicked.connect(lambda: self._pick("color"))
        self.tbg.clicked.connect(lambda: self._pick("bg"))
        self.tbg_off.clicked.connect(lambda: self._text(bg=""))
        b1.clicked.connect(lambda: self._do(lambda: ed().separate_audio(sel()[0])))
        b2.clicked.connect(lambda: self._do(lambda: ed().duplicate_clips(sel())))
        b3.clicked.connect(lambda: self._do(lambda: ed().delete_clips(sel())))
        self.refresh()

    # ------------------------------------------------------------------ ações
    def _do(self, fn) -> None:
        if self._busy or not self.selection():
            return
        try:
            fn()
        except (EditError, KeyError, IndexError) as exc:
            self.sv.toast("warn", str(exc))

    def _set_duration(self, v: float) -> None:
        def go():
            c = self.ctx.project.clips[self.selection()[0]]
            self.ctx.editor.trim_clip(c.id, "right", c.start + v, merge_key=f"dur:{c.id}")
        self._do(go)

    def _preset(self, x: float, y: float, s: float) -> None:
        self._do(lambda: self.ctx.editor.set_transform(self.selection(), x=x, y=y, scale=s))

    def _text(self, **kw) -> None:
        def go():
            p = self.ctx.project
            for cid in self.selection():
                c = p.clips[cid]
                if c.kind == "text" and c.text is not None:
                    spec = dict(c.text)
                    spec.update(kw)
                    with p.transaction("Alterar texto", f"text:{cid}:{','.join(kw)}"):
                        p.update_clip(cid, text=spec, label=str(spec.get("content", ""))[:24])
        self._do(go)

    def _pick(self, key: str) -> None:
        ids = self.selection()
        if not ids:
            return
        cur = (self.ctx.project.clips[ids[0]].text or {}).get(key) or "#FFFFFF"
        col = QColorDialog.getColor(QColor(cur if cur else "#FFFFFF"), self, "Escolher cor")
        if col.isValid():
            self._text(**{key: col.name()})

    # ------------------------------------------------------------------ mostrar o clipe selecionado
    def refresh(self) -> None:
        ids = [i for i in self.selection() if i in self.ctx.project.clips]
        self.empty.setVisible(not ids)
        self.scroll.setVisible(bool(ids))
        if not ids:
            return
        p = self.ctx.project
        c = p.clips[ids[0]]
        m = p.media.get(c.media_id or "")
        self._busy = True
        try:
            multi = f" (+{len(ids) - 1} selecionados: as mudanças valem para todos)" if len(ids) > 1 else ""
            self.name.setText((c.label or (m.name if m else "Texto"))[:40])
            self.kind.setText({"video": "Vídeo", "image": "Imagem", "audio": "Áudio", "text": "Texto"}[c.kind])
            self.info.setText(f"Faixa {c.track_id} · início {c.start:.2f}s · fim {c.end:.2f}s" +
                              (f" · original {c.src_in:.2f}s → {c.src_out:.2f}s" if c.kind in ("video", "audio") else "") + multi)
            has_av = c.kind in ("video", "audio")
            visual = c.kind in ("video", "image", "text")
            self.g_time.setVisible(True)
            self.dur.slider.setRange(1, int(max(self.ctx.editor.max_duration(c), c.duration, 1.0) * 100)) if has_av else self.dur.slider.setRange(1, 36000)
            self.dur.spin.setMaximum(max(self.ctx.editor.max_duration(c), c.duration, 1.0) if has_av else 3600.0)
            self.dur.set_value(c.duration)
            self.speed.setVisible(has_av)
            self.speed.set_value(c.speed)
            self.g_audio.setVisible(has_av)
            self.vol.set_value(c.volume_db)
            self.fin.set_value(c.fade_in)
            self.fout.set_value(c.fade_out)
            self.mute.setChecked(c.muted)
            self.role.setCurrentIndex(max(0, self.role.findData(c.audio_role)))
            self.role.setVisible(c.kind == "audio" or c.track_id.startswith("A"))
            self.g_vis.setVisible(visual)
            tf = c.transform
            self.fit.setCurrentIndex(max(0, self.fit.findData(tf.fit)))
            self.scale.set_value(tf.scale * 100)
            self.px.set_value(tf.x * 100)
            self.py.set_value(tf.y * 100)
            self.rot.set_value(tf.rotation if tf.rotation <= 180 else tf.rotation - 360)
            self.opa.set_value(tf.opacity * 100)
            self.vin.set_value(c.fade_in)
            self.vout.set_value(c.fade_out)
            for w, v in zip(self.crop, (tf.crop_l, tf.crop_t, tf.crop_r, tf.crop_b)):
                w.set_value(v * 100)
            self.g_text.setVisible(c.kind == "text")
            if c.kind == "text" and c.text:
                self.txt.setPlainText(str(c.text.get("content", "")))
                self.tsize.set_value(float(c.text.get("size", 0.085)) * 100)
                self.tbold.setChecked(bool(c.text.get("bold", True)))
                self.tcolor.setStyleSheet(f"border-left: 14px solid {c.text.get('color', '#FFFFFF')};")
            self.pin.setChecked(c.pinned)
            self.b_sep.setVisible(c.kind == "video")
        finally:
            self._busy = False

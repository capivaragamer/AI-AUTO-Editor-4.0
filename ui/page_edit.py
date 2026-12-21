"""Página 'Edição IA': biblioteca + prévia + timeline + painel contextual (muda com a aba de modo) + ferramentas rápidas."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel, QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from editor.ops import EditError
from ui.panel_audio import AudioPanel, OverlaysPanel
from ui.panel_export import ExportPanel
from ui.panel_media import FILTER, MediaPanel
from ui.panel_moments import MomentsPanel
from ui.panel_montage import MontagePanel
from ui.panel_props import PropertiesPanel
from ui.preview_widget import PreviewController, PreviewPanel
from ui.theme import P
from ui.timeline_widget import TimelinePanel
from ui.widgets import make_button

MODES = [("analysis", "Análise IA", "target"), ("montage", "Montagem Automática", "play"), ("manual", "Editor Manual", "scissors"),
         ("preview", "Prévia", "video"), ("audio", "Áudio", "music"), ("overlays", "Efeitos e Overlays", "star"), ("export", "Exportar", "rocket")]
AUDIO_FILTER = "Áudio (*.mp3 *.wav *.aac *.flac *.m4a *.ogg *.opus);;Todos os arquivos (*.*)"
IMAGE_FILTER = "Imagens (*.png *.jpg *.jpeg *.webp *.bmp);;Todos os arquivos (*.*)"
VIDEO_FILTER = "Vídeos (*.mp4 *.mkv *.mov *.avi *.webm);;Todos os arquivos (*.*)"


def panel(widget: QWidget) -> QFrame:
    f = QFrame()
    f.setObjectName("Panel")
    l = QVBoxLayout(f)
    l.setContentsMargins(0, 0, 0, 0)
    l.addWidget(widget)
    return f


class EditPage(QWidget):
    def __init__(self, services, preview: PreviewController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx, self.preview = services, services.ctx, preview
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 8)
        root.setSpacing(10)
        # ---------------- abas de modo
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.mgroup = QButtonGroup(self)
        self.mbtn: dict[str, object] = {}
        for key, text, ic in MODES:
            b = make_button(text, ic, "tab", checkable=True, icon_size=20)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.mgroup.addButton(b)
            self.mbtn[key] = b
            bar.addWidget(b)
        root.addLayout(bar)
        # ---------------- componentes
        self.timeline_panel = TimelinePanel(services)
        self.tl = self.timeline_panel.tl
        self.media = MediaPanel(services)
        self.preview_panel = PreviewPanel(services, preview)
        self.moments = MomentsPanel(services)
        self.props = PropertiesPanel(services, lambda: sorted(self.tl.ui.selection))
        self.montage = MontagePanel(services)
        self.audio = AudioPanel(services)
        self.overlays = OverlaysPanel(services, lambda: sorted(self.tl.ui.selection), lambda: self.tl.ui.playhead)
        self.export = ExportPanel(services)
        self.quick = self._build_quick_tools()
        # ---------------- coluna direita
        self.tabs = QTabWidget()
        self.tabs.addTab(self.moments, "Análise de Momentos")
        self.tabs.addTab(self.props, "Propriedades")
        self.right = QStackedWidget()
        for w in (self.tabs, self.montage, self.audio, self.overlays, self.export):
            self.right.addWidget(w)
        # ---------------- layout
        bottom = QSplitter(Qt.Horizontal)
        bottom.addWidget(panel(self.timeline_panel))
        bottom.addWidget(panel(self.quick))
        bottom.setStretchFactor(0, 1)
        bottom.setStretchFactor(1, 0)
        bottom.setChildrenCollapsible(False)
        bottom.widget(0).setMinimumWidth(330)
        bottom.widget(1).setMinimumWidth(145)
        bottom.setMinimumHeight(190)
        bottom.setSizes([900, 230])
        self.center = QSplitter(Qt.Vertical)
        self.center.addWidget(panel(self.preview_panel))
        self.center.addWidget(bottom)
        self.center.setChildrenCollapsible(False)
        self.center.setMinimumWidth(480)
        self.center.setSizes([420, 330])
        self.main = QSplitter(Qt.Horizontal)
        self.left_frame = panel(self.media)
        self.right_frame = panel(self.right)
        self.main.addWidget(self.left_frame)
        self.main.addWidget(self.center)
        self.main.addWidget(self.right_frame)
        self.left_frame.setMinimumWidth(190)
        self.right_frame.setMinimumWidth(250)
        self.main.setStretchFactor(1, 1)
        self.main.setSizes([260, 760, 320])
        self.main.setChildrenCollapsible(False)
        for index in range(self.main.count()):
            self.main.setCollapsible(index, False)
        root.addWidget(self.main, 1)
        self._connect()
        self._shortcuts()
        self.mbtn["analysis"].setChecked(True)

    # ------------------------------------------------------------------ ferramentas rápidas
    def _build_quick_tools(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(12, 10, 12, 10)
        l.setSpacing(6)
        head = QLabel("Ferramentas Rápidas")
        head.setObjectName("Heading")
        l.addWidget(head)
        items = [("Gerar Montagem com IA", "sparkles", lambda: self.montage.generate("initial")),
                 ("Gerar Novas Partes", "refresh", lambda: self.montage.generate("new_parts")),
                 ("Adicionar Música", "music", lambda: self.add_dialog("A2", AUDIO_FILTER, "music")),
                 ("Adicionar Imagens", "image", lambda: self.add_dialog("V3", IMAGE_FILTER)),
                 ("Adicionar Vídeo", "video", lambda: self.add_dialog("V2", VIDEO_FILTER)),
                 ("Adicionar Efeitos", "star", lambda: self.add_dialog("A3", AUDIO_FILTER, "sfx"))]
        for text, ic, fn in items:
            b = make_button(text, ic, "primary" if text.startswith("Gerar Montagem") else "", icon_size=18)
            b.setStyleSheet("text-align:left; padding:9px 12px;") if not text.startswith("Gerar Montagem") else None
            b.clicked.connect(fn)
            l.addWidget(b)
        l.addStretch(1)
        return w

    def add_dialog(self, track: str, flt: str, role: str | None = None) -> None:
        start = self.ctx.settings.last_open_dir or str(Path.home())
        names, _ = QFileDialog.getOpenFileNames(self, "Escolher arquivo(s)", start, flt)
        if not names:
            return
        self.ctx.settings.last_open_dir = str(Path(names[0]).parent)
        ctx = self.ctx

        def done(res):
            media = ctx.apply_import(res)
            t = self.tl.ui.playhead
            for m in media:
                if role and m.kind == "audio":
                    ctx.project.update_media(m.id, audio_role=role)
                try:
                    c = ctx.editor.add_media_clip(m.id, track, t, duration=None if m.kind in ("video", "audio") else 5.0, role=role)
                    t = c.end
                except EditError as exc:
                    self.sv.toast("warn", str(exc))
                self.sv.ensure_prepared(m)
            self.media.refresh()

        self.sv.run("Importando", lambda tok, pg: ctx.import_worker(names, tok, pg), done, lambda m: self.sv.toast("err", m), group="import")

    # ------------------------------------------------------------------ ligações
    def _connect(self) -> None:
        sv, tl, pv = self.sv, self.tl, self.preview
        self.mgroup.buttonClicked.connect(lambda b: self.set_mode(next(k for k, v in self.mbtn.items() if v is b)))
        sv.projectChanged.connect(self._project_changed)
        sv.seekRequested.connect(self.seek)
        sv.navigate.connect(self._navigate)
        sv.audioSettingsChanged.connect(lambda: pv.audio.mark_dirty())
        sv.shortcutsChanged.connect(self._shortcuts)
        tl.seekRequested.connect(self.seek)
        tl.selectionChanged.connect(lambda: (self.props.refresh(), self.timeline_panel.b_blade.setChecked(tl.ui.tool == "blade")))
        tl.statusMessage.connect(lambda m: sv.toast("warn", m))
        tl.clipActivated.connect(lambda _id: self.set_mode("manual"))
        tl.filesDropped.connect(self._files_dropped)
        pv.positionChanged.connect(lambda t: tl.set_playhead(t, pv.playing) if not pv.source else None)
        self.media.insertRequested.connect(lambda mid: tl.insert_media(mid, tl.ui.playhead))
        self.media.analyzeRequested.connect(lambda mid: self.moments.start_analysis(mid))
        self.moments.addMoments.connect(self._add_moments)
        self.moments.previewMoment.connect(self._preview_moment)
        self.montage.generated.connect(self._generated)
        self.preview_panel.fullscreenToggled.connect(self._maximize_preview)

    def _shortcuts(self) -> None:
        sc, tl, pv = self.ctx.settings.shortcuts, self.tl.controller, self.preview
        for old in getattr(self, "_sc", []):
            old.setEnabled(False)
            old.deleteLater()
        self._sc: list[QShortcut] = []
        acts = {"play_pause": pv.toggle, "undo": self.timeline_panel.undo, "redo": self.timeline_panel.redo,
                **{k: (lambda k=k: tl.action(k)) for k in ("split", "delete", "duplicate", "zoom_in", "zoom_out", "select_all", "frame_back", "frame_fwd",
                                                           "second_back", "second_fwd", "go_start", "go_end", "toggle_snap", "zoom_fit", "next_cut", "prev_cut")}}
        for name, fn in acts.items():
            keys = sc.get(name, "")
            if not keys:
                continue
            q = QShortcut(QKeySequence(keys), self)
            q.setContext(Qt.WidgetWithChildrenShortcut)
            q.activated.connect(fn)
            self._sc.append(q)
        b = QShortcut(QKeySequence("B"), self)
        b.setContext(Qt.WidgetWithChildrenShortcut)
        b.activated.connect(lambda: tl.action("blade"))
        self._sc.append(b)
        e = QShortcut(QKeySequence("Escape"), self)
        e.setContext(Qt.WidgetWithChildrenShortcut)
        e.activated.connect(lambda: tl.action("cancel"))
        self._sc.append(e)

    # ------------------------------------------------------------------ modos
    def set_mode(self, mode: str) -> None:
        self.mbtn[mode].setChecked(True)
        page, tab = {"analysis": (0, 0), "montage": (1, 0), "manual": (0, 1), "preview": (0, 0), "audio": (2, 0), "overlays": (3, 0), "export": (4, 0)}[mode]
        self.right.setCurrentIndex(page)
        if page == 0:
            self.tabs.setCurrentIndex(tab)
        if mode == "preview":
            self.center.setSizes([640, 180])
        elif mode == "manual":
            self.center.setSizes([250, 520])
        else:
            self.center.setSizes([420, 330])
        if mode == "montage":
            self.montage.refresh_inventory()

    def _maximize_preview(self, on: bool) -> None:
        self.left_frame.setVisible(not on)
        self.right_frame.setVisible(not on)
        self.center.setSizes([760, 120] if on else [420, 330])

    def _navigate(self, target: str) -> None:
        if target == "auto_generate":
            self.set_mode("montage")
            self.montage.generate("initial")

    # ------------------------------------------------------------------ eventos do projeto
    def _project_changed(self, cs) -> None:
        full = cs is None
        if full:
            self.tl.rebind()
            self.preview.rebind()
            self.media.refresh()
            self.moments.refresh_media()
            self.moments.refresh()
            self.audio.refresh()
            self.montage.load_settings()
            self.montage.refresh_inventory()
        else:
            if cs.media:
                self.media.refresh()
                self.moments.refresh_media()
            if cs.moments or cs.meta:
                self.moments.refresh()
            if cs.tracks or cs.order:
                self.audio.refresh()
        self.timeline_panel.refresh()
        self.props.refresh()
        self.export._estimate()
        if not full and (cs.clips or cs.tracks or cs.settings or cs.order or cs.media):
            self.preview.on_model_changed()

    def seek(self, t: float) -> None:
        if self.preview.source:
            self.preview.exit_source()
        self.preview.seek(t)
        self.tl.set_playhead(t, self.preview.playing)

    def _generated(self) -> None:
        self.tl.fit()
        self.timeline_panel.sync_bars()
        self.seek(0.0)

    def _add_moments(self, ids: list[str]) -> None:
        p = self.ctx.project
        t = self.tl.ui.playhead
        for mid in sorted(ids, key=lambda i: (p.moments[i].media_id, p.moments[i].start)):
            mo = p.moments.get(mid)
            if not mo:
                continue
            self.tl.insert_media(mo.media_id, t, "V1", mid)
            c = p.clips.get(self.tl.ui.primary)
            t = c.end if c else t
        self.sv.toast("ok", f"{len(ids)} momento(s) adicionado(s) à timeline (ficam fixados).")

    def _preview_moment(self, mid: str) -> None:
        mo = self.ctx.project.moments.get(mid)
        if mo:
            self.preview.preview_source(mo.media_id, mo.start, mo.end)

    def _files_dropped(self, files: list, t: float, track: str) -> None:
        ctx = self.ctx

        def done(res):
            for m in ctx.apply_import(res):
                tid = track if track and ctx.project.tracks.get(track) else None
                self.tl.insert_media(m.id, t, tid)
            self.media.refresh()
            if self.ctx.settings.ai.auto_analyze:
                for m in res.added:
                    if m.kind == "video":
                        self.moments.start_analysis(m.id)
                        break

        self.sv.run("Importando", lambda tok, pg: ctx.import_worker(files, tok, pg), done, lambda m: self.sv.toast("err", m), group="import")

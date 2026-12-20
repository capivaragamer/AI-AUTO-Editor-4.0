"""Widget da TIMELINE (Qt). Fino de propósito: traduz eventos do mouse/teclado para o TimelineController (timeline/controller.py,
testado sem Qt) e desenha a lista de primitivas de timeline/scene.py com QPainter. Nenhuma regra de edição mora aqui."""
from __future__ import annotations

import json
import math

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QMenu, QScrollBar, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from editor.ops import EditError
from media.thumbnails import strip_frame
from timeline import scene as S
from timeline.controller import TimelineController
from timeline.geometry import MAX_PPS, MIN_PPS, TimelineView
from timeline.state import BTN_LEFT, BTN_MIDDLE, BTN_RIGHT, MOD_ALT, MOD_CTRL, MOD_SHIFT, Hit, UIState
from ui.icons import draw_icon, icon
from ui.theme import FONT, P
from ui.widgets import ToggleSwitch, add_action, make_button, make_tool

MIME = "application/x-aae-media"
CURSORS = {"arrow": Qt.ArrowCursor, "size_hor": Qt.SizeHorCursor, "size_ver": Qt.SizeVerCursor, "move": Qt.SizeAllCursor,
           "hand": Qt.PointingHandCursor, "cut": Qt.CrossCursor, "pan": Qt.ClosedHandCursor}
KEYS = {Qt.Key_Escape: "Escape", Qt.Key_Delete: "Delete", Qt.Key_Backspace: "Backspace", Qt.Key_Left: "Left", Qt.Key_Right: "Right",
        Qt.Key_Up: "Up", Qt.Key_Down: "Down", Qt.Key_Home: "Home", Qt.Key_End: "End"}


def _mods(e) -> int:
    m = e.modifiers()
    return (MOD_SHIFT if m & Qt.ShiftModifier else 0) | (MOD_CTRL if m & Qt.ControlModifier else 0) | (MOD_ALT if m & Qt.AltModifier else 0)


def _btn(e) -> int:
    b = e.button()
    return BTN_LEFT if b == Qt.LeftButton else BTN_RIGHT if b == Qt.RightButton else BTN_MIDDLE if b == Qt.MiddleButton else 0


class ThumbProvider:
    """Fornece miniaturas e waveforms à cena SEM bloquear: o que ainda não existe é pedido em segundo plano."""

    def __init__(self, services) -> None:
        self.sv = services

    def thumb(self, media, src_time: float):
        ctx = self.sv.ctx
        p = strip_frame(media, ctx.cache, src_time) if media.kind == "video" else None
        if p is not None:
            return str(p)
        if media.thumb_path:
            return media.thumb_path
        self.sv.ensure_prepared(media)
        return None

    def peaks(self, media):
        pk = self.sv.ctx.waveforms.get(media)
        if pk is None:
            self.sv.ensure_prepared(media)
        return pk


class TimelineWidget(QWidget):
    seekRequested = Signal(float)
    selectionChanged = Signal()
    contextRequested = Signal(object, QPoint)
    clipActivated = Signal(str)
    statusMessage = Signal(str)
    viewChanged = Signal()
    filesDropped = Signal(list, float, str)

    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv = services
        self.ctx = services.ctx
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)
        self.setMinimumHeight(150)
        self.view = TimelineView()
        self.ui = UIState()
        self.providers = ThumbProvider(services)
        self.controller = TimelineController(self.ctx.project, self.ctx.editor, self, self.view, self.ui)
        self._pix: dict[str, QPixmap] = {}
        self._overlaps: dict = {}
        self.setCursor(Qt.ArrowCursor)

    # ------------------------------------------------------------------ ligação com o projeto
    def rebind(self) -> None:
        """Chamado quando o projeto foi trocado."""
        self.controller.p, self.controller.e = self.ctx.project, self.ctx.editor
        self.ui.selection.clear()
        self.ui.primary = ""
        self.ui.playhead = 0.0
        self.view.scroll_x = self.view.scroll_y = 0.0
        self.refresh()

    def refresh(self) -> None:
        self._overlaps = self.ctx.editor.source_overlaps()
        self.controller.on_project_changed()
        self.update()

    # ------------------------------------------------------------------ protocolo do host (chamado pelo controlador)
    def repaint(self) -> None:
        self.update()

    def set_cursor(self, name: str) -> None:
        self.setCursor(QCursor(CURSORS.get(name, Qt.ArrowCursor)))

    def seek(self, t: float) -> None:
        self.seekRequested.emit(t)

    def context_menu(self, hit: Hit, x: int, y: int) -> None:
        self.contextRequested.emit(hit, self.mapToGlobal(QPoint(x, y)))

    def clip_double_clicked(self, clip_id: str) -> None:
        self.clipActivated.emit(clip_id)

    def status(self, msg: str) -> None:
        self.statusMessage.emit(msg)

    def selection_changed(self) -> None:
        self.selectionChanged.emit()

    def view_changed(self) -> None:
        self.viewChanged.emit()

    # ------------------------------------------------------------------ API para os painéis
    def set_playhead(self, t: float, follow: bool = False) -> None:
        self.ui.playhead = t
        if follow and self.view.ensure_visible(t, self.ctx.project, 80):
            self.viewChanged.emit()
        self.update()

    def insert_media(self, media_id: str, t: float | None = None, track_id: str | None = None, moment_id: str | None = None) -> None:
        p, e = self.ctx.project, self.ctx.editor
        m = p.media.get(media_id)
        if not m:
            return
        t = self.ui.playhead if t is None else t
        mo = p.moments.get(moment_id or "")
        try:
            if track_id is None:
                track_id = "V1" if m.kind == "video" else "V3" if m.kind == "image" else ("A3" if m.audio_role == "sfx" else "A2")
            elif m.kind == "image" and p.tracks[track_id].kind != "video":
                track_id = "V3"
            elif m.kind == "audio" and p.tracks[track_id].kind != "audio":
                track_id = "A2"
            kw = {}
            if mo:
                kw = dict(src_in=mo.start, duration=mo.duration, moment_id=mo.id, label=f"{mo.category} · {mo.score:.0f}")
            c = e.add_media_clip(media_id, track_id, t, label_undo="Inserir na timeline", **kw)
            self.controller.select([c.id], primary=c.id)
            self.sv.ensure_prepared(m)
        except EditError as exc:
            self.statusMessage.emit(str(exc))
        self.update()

    def fit(self) -> None:
        self.controller.action("zoom_fit")

    # ------------------------------------------------------------------ pintura
    def resizeEvent(self, e) -> None:  # noqa: N802
        self.view.width, self.view.height = self.width(), self.height()
        self.view.clamp(self.ctx.project)
        self.viewChanged.emit()

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        prims = S.build_scene(self.ctx.project, self.view, self.ui, self.providers, self._overlaps, self.ctx.project.settings.fps)
        self._paint(p, prims)

    def _pixmap(self, path: str) -> QPixmap | None:
        pm = self._pix.get(path)
        if pm is None:
            pm = QPixmap(path)
            if len(self._pix) > 400:
                self._pix.clear()
            self._pix[path] = pm
        return None if pm.isNull() else pm

    @staticmethod
    def _col(hexs: str | None, alpha: float = 1.0) -> QColor:
        c = QColor(hexs or "#000000")
        c.setAlphaF(max(0.0, min(1.0, alpha)))
        return c

    def _paint(self, p: QPainter, prims: list) -> None:
        depth = 0
        for pr in prims:
            if isinstance(pr, S.Push):
                p.save()
                p.setClipRect(QRectF(pr.x, pr.y, pr.w, pr.h))
                depth += 1
            elif isinstance(pr, S.Pop):
                if depth:
                    p.restore()
                    depth -= 1
            elif isinstance(pr, S.Rect):
                pen = QPen(self._col(pr.stroke, pr.alpha), pr.sw) if pr.stroke else QPen(Qt.NoPen)
                if pr.dash:
                    pen.setStyle(Qt.DashLine)
                p.setPen(pen)
                p.setBrush(self._col(pr.fill, pr.alpha) if pr.fill else Qt.NoBrush)
                r = QRectF(pr.x, pr.y, pr.w, pr.h)
                if pr.stroke:
                    r.adjust(pr.sw / 2, pr.sw / 2, -pr.sw / 2, -pr.sw / 2)
                p.drawRoundedRect(r, pr.radius, pr.radius) if pr.radius else p.drawRect(r)
            elif isinstance(pr, S.Line):
                pen = QPen(self._col(pr.color, pr.alpha), pr.w)
                if pr.dash:
                    pen.setStyle(Qt.DashLine)
                p.setPen(pen)
                p.drawLine(QPointF(pr.x0, pr.y0), QPointF(pr.x1, pr.y1))
            elif isinstance(pr, S.Text):
                f = QFont(FONT)
                f.setPixelSize(int(round(pr.size * 1.08)))
                f.setBold(pr.bold)
                p.setFont(f)
                fm = QFontMetrics(f)
                txt = fm.elidedText(pr.text, Qt.ElideRight, int(pr.max_w)) if pr.max_w else pr.text
                w = fm.horizontalAdvance(txt)
                x = pr.x - (w / 2 if pr.anchor == "c" else w if pr.anchor == "r" else 0)
                p.setPen(self._col(pr.color, pr.alpha))
                p.drawText(QPointF(x, pr.y + fm.ascent()), txt)
            elif isinstance(pr, S.Wave):
                n = len(pr.maxs)
                if n:
                    p.setPen(QPen(self._col(pr.color, pr.alpha), max(1.0, pr.w / n)))
                    mid = pr.y + pr.h / 2
                    for i in range(n):
                        x = pr.x + (i + 0.5) * pr.w / n
                        p.drawLine(QPointF(x, mid - pr.maxs[i] * pr.h / 2), QPointF(x, mid - pr.mins[i] * pr.h / 2 + 1))
            elif isinstance(pr, S.Img):
                pm = self._pixmap(pr.path)
                if pm is not None and pr.w > 1 and pr.h > 1:
                    k = max(pr.w / pm.width(), pr.h / pm.height())
                    sw, sh = pr.w / k, pr.h / k
                    p.setOpacity(pr.alpha)
                    p.drawPixmap(QRectF(pr.x, pr.y, pr.w, pr.h), pm, QRectF((pm.width() - sw) / 2, (pm.height() - sh) / 2, sw, sh))
                    p.setOpacity(1.0)
            elif isinstance(pr, S.Poly):
                p.setPen(Qt.NoPen)
                p.setBrush(self._col(pr.fill, pr.alpha))
                p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pr.pts]))
            elif isinstance(pr, S.Icon):
                draw_icon(p, pr.name, QRectF(pr.x, pr.y, pr.size, pr.size), pr.color, 1.6, pr.alpha)
        while depth:
            p.restore()
            depth -= 1

    # ------------------------------------------------------------------ eventos -> controlador
    def mousePressEvent(self, e) -> None:  # noqa: N802
        self.setFocus()
        pos = e.position()
        self.controller.mouse_press(pos.x(), pos.y(), _btn(e), _mods(e))

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        pos = e.position()
        self.controller.mouse_move(pos.x(), pos.y(), int(e.buttons().value) if hasattr(e.buttons(), "value") else 0, _mods(e))

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        pos = e.position()
        self.controller.mouse_release(pos.x(), pos.y(), _btn(e), _mods(e))

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        pos = e.position()
        self.controller.mouse_double_click(pos.x(), pos.y())

    def wheelEvent(self, e) -> None:  # noqa: N802
        d = e.angleDelta()
        pos = e.position()
        self.controller.wheel(d.x() / 120.0, d.y() / 120.0, pos.x(), pos.y(), _mods(e))
        e.accept()

    def leaveEvent(self, e) -> None:  # noqa: N802
        self.controller.leave()

    def keyPressEvent(self, e) -> None:  # noqa: N802
        name = KEYS.get(e.key()) or (e.text().lower() if e.text() else "")
        if name and self.controller.key_press(name, _mods(e)):
            e.accept()
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------------ arrastar e soltar (biblioteca e arquivos)
    def dragEnterEvent(self, e) -> None:  # noqa: N802
        md = e.mimeData()
        if md.hasFormat(MIME) or md.hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        md = e.mimeData()
        pos = e.position()
        t = max(0.0, self.view.x_to_time(pos.x()))
        lane = self.view.track_at_y(self.ctx.project, pos.y())
        tid = lane[0].id if lane else None
        if md.hasFormat(MIME):
            try:
                data = json.loads(bytes(md.data(MIME)).decode("utf-8"))
            except ValueError:
                return
            ids = data.get("media_ids") or ([data["media_id"]] if data.get("media_id") else [])
            for mid in ids:
                self.insert_media(mid, t, tid, data.get("moment_id"))
                m = self.ctx.project.media.get(mid)
                t += (self.ctx.project.clips[self.ui.primary].duration if self.ui.primary in self.ctx.project.clips else 0)
            e.acceptProposedAction()
        elif md.hasUrls():
            self.filesDropped.emit([u.toLocalFile() for u in md.urls() if u.isLocalFile()], t, tid or "")
            e.acceptProposedAction()


class TimelinePanel(QWidget):
    """Barra de ferramentas + timeline + barras de rolagem (como na referência: Cortar, Dividir, Duplicar, Excluir, desfazer/refazer, Snap, zoom)."""

    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv = services
        self.ctx = services.ctx
        self.tl = TimelineWidget(services)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.b_blade = make_button("Cortar", "scissors", "flat", "Ferramenta de corte: clique num clipe para dividi-lo (B). Esc volta ao modo normal.", True)
        self.b_split = make_button("Dividir", "split", "flat", "Dividir no cursor (S)")
        self.b_dup = make_button("Duplicar", "copy", "flat", "Duplicar o clipe selecionado (Ctrl+D)")
        self.b_del = make_button("Excluir", "trash", "flat", "Excluir o clipe selecionado (Delete)")
        self.b_undo = make_tool("undo", "Desfazer (Ctrl+Z)")
        self.b_redo = make_tool("redo", "Refazer (Ctrl+Y)")
        for w in (self.b_blade, self.b_split, self.b_dup, self.b_del):
            bar.addWidget(w)
        bar.addSpacing(10)
        bar.addWidget(self.b_undo)
        bar.addWidget(self.b_redo)
        bar.addSpacing(10)
        bar.addWidget(make_tool("magnet", "Snap magnético (N)", size=18))
        self.snap = ToggleSwitch(True)
        self.snap.setToolTip("Snap magnético: encaixa nas bordas dos clipes, no cursor e no início (N). Segure Alt para desligar na hora.")
        bar.addWidget(self.snap)
        bar.addSpacing(12)
        bar.addWidget(make_tool("zoom_out", "Diminuir zoom (Ctrl+-)", size=16))
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(0, 100)
        self.zoom.setFixedWidth(150)
        self.zoom.setToolTip("Zoom da timeline (Ctrl + roda do mouse)")
        bar.addWidget(self.zoom)
        bar.addWidget(make_tool("zoom_in", "Aumentar zoom (Ctrl+=)", size=16))
        self.mode = QComboBox()
        self.mode.addItems(["Timeline Completa", "Ajustar à janela", "Zoom 1 s por 100 px"])
        bar.addStretch(1)
        bar.addWidget(self.mode)
        root.addLayout(bar)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        self.vbar = QScrollBar(Qt.Vertical)
        self.hbar = QScrollBar(Qt.Horizontal)
        grid.addWidget(self.tl, 0, 0)
        grid.addWidget(self.vbar, 0, 1)
        grid.addWidget(self.hbar, 1, 0)
        root.addLayout(grid, 1)
        # ----- ligações
        self.b_blade.clicked.connect(lambda: self.tl.controller.action("blade"))
        self.b_split.clicked.connect(lambda: self.tl.controller.action("split"))
        self.b_dup.clicked.connect(lambda: self.tl.controller.action("duplicate"))
        self.b_del.clicked.connect(lambda: self.tl.controller.action("delete"))
        self.b_undo.clicked.connect(self.undo)
        self.b_redo.clicked.connect(self.redo)
        self.snap.toggled.connect(lambda on: setattr(self.tl.ui, "snap", on))
        self.zoom.valueChanged.connect(self._zoom_slider)
        self.mode.currentIndexChanged.connect(self._mode)
        self.hbar.valueChanged.connect(self._hscroll)
        self.vbar.valueChanged.connect(self._vscroll)
        self.tl.viewChanged.connect(self.sync_bars)
        self.tl.selectionChanged.connect(self._sel_changed)
        self.tl.contextRequested.connect(self._context)
        self._syncing = False

    # ------------------------------------------------------------------ ações
    def undo(self) -> None:
        if self.ctx.project.undo():
            self.tl.controller.on_project_changed()

    def redo(self) -> None:
        if self.ctx.project.redo():
            self.tl.controller.on_project_changed()

    def refresh(self) -> None:
        p = self.ctx.project
        self.b_undo.setEnabled(p.can_undo)
        self.b_redo.setEnabled(p.can_redo)
        self.b_undo.setToolTip(f"Desfazer: {p.undo_label} (Ctrl+Z)" if p.can_undo else "Nada para desfazer")
        self.b_redo.setToolTip(f"Refazer: {p.redo_label} (Ctrl+Y)" if p.can_redo else "Nada para refazer")
        self.b_blade.setChecked(self.tl.ui.tool == "blade")
        self.tl.refresh()
        self.sync_bars()

    def _sel_changed(self) -> None:
        self.b_blade.setChecked(self.tl.ui.tool == "blade")

    def _zoom_slider(self, v: int) -> None:
        if self._syncing:
            return
        pps = MIN_PPS * (MAX_PPS / MIN_PPS) ** (v / 100.0)
        view = self.tl.view
        view.zoom_at(pps / view.px_per_sec, view.header_w + view.lane_area_w / 2, self.ctx.project)
        self.sync_bars()
        self.tl.update()

    def _mode(self, i: int) -> None:
        if i == 0 or i == 1:
            self.tl.fit()
        else:
            self.tl.view.set_zoom(100.0, self.tl.ui.playhead, self.ctx.project)
        self.sync_bars()
        self.tl.update()

    def _hscroll(self, v: int) -> None:
        if not self._syncing:
            self.tl.view.scroll_x = float(v)
            self.tl.update()

    def _vscroll(self, v: int) -> None:
        if not self._syncing:
            self.tl.view.scroll_y = float(v)
            self.tl.update()

    def sync_bars(self) -> None:
        v, p = self.tl.view, self.ctx.project
        self._syncing = True
        try:
            maxx = max(0, int(v.content_width(p) - v.lane_area_w))
            self.hbar.setRange(0, maxx)
            self.hbar.setPageStep(int(v.lane_area_w))
            self.hbar.setValue(int(v.scroll_x))
            maxy = max(0, int(v.content_height(p) - (v.height - v.ruler_h)))
            self.vbar.setRange(0, maxy)
            self.vbar.setPageStep(max(10, v.height - v.ruler_h))
            self.vbar.setValue(int(v.scroll_y))
            self.vbar.setVisible(maxy > 0)
            self.zoom.setValue(int(round(100 * math.log(v.px_per_sec / MIN_PPS) / math.log(MAX_PPS / MIN_PPS))))
        finally:
            self._syncing = False

    # ------------------------------------------------------------------ menu de contexto
    def _context(self, hit: Hit, pos: QPoint) -> None:
        p, e, c = self.ctx.project, self.ctx.editor, self.tl.controller
        m = QMenu(self)
        ic = lambda n: icon(n, "#EAF0FF", 16)
        if hit.clip_id and hit.clip_id in p.clips:
            clip = p.clips[hit.clip_id]
            add_action(m, "Dividir no cursor (S)", lambda: c.action("split"), ic("split"))
            add_action(m, "Duplicar (Ctrl+D)", lambda: c.action("duplicate"), ic("copy"))
            add_action(m, "Excluir (Delete)", lambda: c.action("delete"), ic("trash"))
            m.addSeparator()
            if clip.kind == "video":
                add_action(m, "Separar áudio", lambda: self._try(lambda: e.separate_audio(clip.id)))
            add_action(m, "Reativar o som" if clip.muted else "Silenciar", lambda: e.set_props([clip.id], muted=not clip.muted))
            add_action(m, "Desafixar" if clip.pinned else "Fixar (a IA não troca este trecho)", lambda: e.set_props([clip.id], pinned=not clip.pinned))
            m.addSeparator()
            add_action(m, "Reproduzir a partir daqui", lambda: self.sv.seekRequested.emit(clip.start))
            add_action(m, "Ir para o início do clipe", lambda: c.seek(clip.start, True))
        else:
            vt = hit.track_id if p.tracks.get(hit.track_id) and p.tracks[hit.track_id].kind == "video" else "V3"
            add_action(m, "Adicionar texto aqui", lambda: self._try(lambda: e.add_text_clip(vt, hit.t, "Seu texto")))
            add_action(m, "Ajustar zoom à janela", lambda: c.action("zoom_fit"))
            m.addSeparator()
            add_action(m, "Adicionar faixa de vídeo", lambda: p.add_track("video", sub="Extra"))
            add_action(m, "Adicionar faixa de áudio", lambda: p.add_track("audio", sub="Extra", role="sfx"))
            if hit.track_id and hit.track_id not in ("V1",):
                add_action(m, f"Remover faixa {hit.track_id}", lambda: self._try(lambda: p.remove_track(hit.track_id)))
        m.exec(pos)

    def _try(self, fn) -> None:
        try:
            with self.ctx.project.transaction("Alterar"):
                fn()
        except (EditError, ValueError) as exc:
            self.sv.toast("warn", str(exc))

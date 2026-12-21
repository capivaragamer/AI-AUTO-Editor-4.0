"""Biblioteca de mídia: abas, busca, miniaturas com duração, arrastar para a timeline, importar (botão, pasta, soltar arquivos)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QLineF, QMimeData, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from editor.model import MediaRef
from media.importer import SUPPORTED
from media.probe import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS
from timeline.geometry import fmt_time
from ui.icons import draw_icon, icon
from ui.theme import P
from ui.timeline_widget import MIME
from ui.widgets import Card, add_action, label, make_button, make_tool

TABS = [("videos", "Vídeos", "video"), ("images", "Imagens", "image"), ("music", "Músicas", "music"), ("voice", "Áudios", "wave"), ("sfx", "Efeitos", "star")]
FILTER = "Mídia (" + " ".join("*" + e for e in sorted(SUPPORTED)) + ");;Todos os arquivos (*.*)"
THUMB_W, THUMB_H = 150, 84


def tab_of(m: MediaRef) -> str:
    if m.kind == "video":
        return "videos"
    if m.kind == "image":
        return "images"
    return {"music": "music", "voice": "voice", "sfx": "sfx"}.get(m.audio_role, "music")


def media_pixmap(ctx, m: MediaRef, waves) -> QPixmap:
    pm = QPixmap(THUMB_W, THUMB_H)
    pm.fill(QColor("#07133F"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    src = QPixmap(m.thumb_path) if m.thumb_path and os.path.exists(m.thumb_path) else QPixmap()
    if not src.isNull():
        k = max(THUMB_W / src.width(), THUMB_H / src.height())
        sw, sh = THUMB_W / k, THUMB_H / k
        p.drawPixmap(QRectF(pm.rect()), src, QRectF((src.width() - sw) / 2, (src.height() - sh) / 2, sw, sh))
    elif m.kind == "audio":
        pk = waves.get(m)
        col = QColor(P["green"] if m.audio_role == "music" else P["purple"])
        if pk is not None:
            mins, maxs = pk.slice(0, m.duration, THUMB_W // 2)
            p.setPen(QPen(col, 1.6))
            for i in range(len(maxs)):
                x = 4 + i * (THUMB_W - 8) / len(maxs)
                p.drawLine(QLineF(x, THUMB_H / 2 - maxs[i] * 30, x, THUMB_H / 2 - mins[i] * 30 + 1))
        else:
            draw_icon(p, "music", QRectF(pm.rect().adjusted(48, 18, -48, -18)), col.name(), 1.6)
    else:
        draw_icon(p, "film", QRectF(pm.rect().adjusted(46, 14, -46, -14)), P["dim"], 1.4)
    if m.duration > 0:
        t = fmt_time(m.duration, m.fps or 30)
        f = QFont(p.font())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        w = p.fontMetrics().horizontalAdvance(t) + 10
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(THUMB_W - w - 4, THUMB_H - 20, w, 16, 4, 4)
        p.setPen(QColor("white"))
        p.drawText(THUMB_W - w - 4, THUMB_H - 20, w, 16, Qt.AlignCenter, t)
    p.end()
    return pm


class MediaList(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setIconSize(QSize(THUMB_W, THUMB_H))
        self.setGridSize(QSize(THUMB_W + 14, THUMB_H + 40))
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setWordWrap(True)
        self.setSpacing(4)

    def startDrag(self, supportedActions) -> None:  # noqa: N802
        """Arrasto só de CÓPIA: o QAbstractItemView, num arrasto 'Move', removeria os itens da lista."""
        items = self.selectedItems()
        if not items:
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData(items))
        drag.setPixmap(items[0].icon().pixmap(THUMB_W // 2, THUMB_H // 2))
        drag.exec(Qt.CopyAction)

    def mimeData(self, items) -> QMimeData:  # noqa: N802
        md = QMimeData()
        md.setData(MIME, json.dumps({"media_ids": [i.data(Qt.UserRole) for i in items]}).encode("utf-8"))
        return md


class MediaPanel(QWidget):
    insertRequested = Signal(str)
    analyzeRequested = Signal(str)

    def __init__(self, services, full: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        self.full = full
        self.setAcceptDrops(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)
        head = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icon("folder", P["cyan"], 20).pixmap(20, 20))
        head.addWidget(ic)
        head.addWidget(label("Biblioteca de Mídia", name="Heading"))
        head.addStretch(1)
        root.addLayout(head)
        srow = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Pesquisar arquivos…")
        self.search.setClearButtonEnabled(True)
        self.sort = make_tool("filter", "Ordenar e filtrar", size=18)
        srow.addWidget(self.search, 1)
        srow.addWidget(self.sort)
        root.addLayout(srow)
        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.group = QButtonGroup(self)
        self.tab_btn: dict[str, QPushButton] = {}
        for key, text, ic_name in TABS:
            b = make_button(text, ic_name, "chip", checkable=True, icon_size=14)
            self.group.addButton(b)
            self.tab_btn[key] = b
            tabs.addWidget(b)
        self.tab_btn["videos"].setChecked(True)
        root.addLayout(tabs)
        self.list = MediaList()
        root.addWidget(self.list, 1)
        self.imp = make_button("  Importar Mídia", "plus", "", "Escolher arquivos (ou arraste vídeos, imagens e músicas para cá)", icon_size=20)
        self.imp.setStyleSheet(f"QPushButton {{ border: 2px dashed {P['line']}; background: transparent; padding: 14px; border-radius: 12px; }}"
                               f"QPushButton:hover {{ border-color: {P['blue2']}; background: {P['bg2']}; }}")
        sub = label("ou arraste e solte aqui", "dim")
        sub.setAlignment(Qt.AlignCenter)
        root.addWidget(self.imp)
        root.addWidget(sub)
        self.sort_mode = "added"
        self.search.textChanged.connect(self.refresh)
        self.group.buttonClicked.connect(lambda _b: self.refresh())
        self.imp.clicked.connect(self.choose_files)
        self.sort.clicked.connect(self._sort_menu)
        self.list.itemDoubleClicked.connect(lambda it: self.insertRequested.emit(it.data(Qt.UserRole)))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        services.mediaPrepared.connect(lambda _id: self.refresh())

    # ------------------------------------------------------------------ lista
    def current_tab(self) -> str:
        return next((k for k, b in self.tab_btn.items() if b.isChecked()), "videos")

    def refresh(self) -> None:
        sel = {i.data(Qt.UserRole) for i in self.list.selectedItems()}
        self.list.clear()
        q = self.search.text().strip().lower()
        tab = self.current_tab()
        ms = [m for m in self.ctx.project.media.values() if tab_of(m) == tab and (not q or q in m.name.lower())]
        key = {"name": lambda m: m.name.lower(), "duration": lambda m: -m.duration, "added": lambda m: m.added, "size": lambda m: -m.size_bytes}[self.sort_mode]
        for m in sorted(ms, key=key):
            it = QListWidgetItem(QIcon(media_pixmap(self.ctx, m, self.ctx.waveforms)), m.name if len(m.name) < 22 else m.name[:19] + "…")
            it.setData(Qt.UserRole, m.id)
            miss = not Path(m.path).exists()
            it.setToolTip(f"{m.name}\n{m.path}\n" + (f"{m.width}x{m.height} · {m.fps:.0f} fps · {m.video_codec}\n" if m.kind == "video" else "")
                          + (f"{m.sample_rate} Hz · {m.channels} canais · {m.audio_codec}\n" if m.has_audio else "") + f"{m.size_bytes / 2**20:.1f} MB"
                          + ("\n⚠ ARQUIVO NÃO ENCONTRADO" if miss else ""))
            if miss:
                it.setForeground(QColor(P["red"]))
            self.list.addItem(it)
            if m.id in sel:
                it.setSelected(True)
            if m.kind in ("video", "audio", "image"):
                self.sv.ensure_prepared(m)
        counts = {k: sum(1 for m in self.ctx.project.media.values() if tab_of(m) == k) for k, _, _ in TABS}
        for k, t, _ in TABS:
            self.tab_btn[k].setText(f"{t} {counts[k]}" if counts[k] else t)

    def selected_ids(self) -> list[str]:
        return [i.data(Qt.UserRole) for i in self.list.selectedItems()]

    def _sort_menu(self) -> None:
        m = QMenu(self)
        for key, text in (("added", "Mais recentes"), ("name", "Nome"), ("duration", "Duração (maior primeiro)"), ("size", "Tamanho")):
            a = add_action(m, text, lambda k=key: (setattr(self, "sort_mode", k), self.refresh()))
            a.setCheckable(True)
            a.setChecked(self.sort_mode == key)
        m.exec(self.sort.mapToGlobal(self.sort.rect().bottomLeft()))

    def _menu(self, pos) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        p = self.ctx.project
        first = p.media[ids[0]]
        m = QMenu(self)
        add_action(m, "Inserir na timeline", lambda: [self.insertRequested.emit(i) for i in ids])
        if first.kind == "video":
            add_action(m, "Analisar com IA", lambda: [self.analyzeRequested.emit(i) for i in ids])
        if first.kind == "audio":
            sub = m.addMenu("Classificar como")
            for role, text in (("music", "Música"), ("voice", "Áudio / narração"), ("sfx", "Efeito sonoro")):
                add_action(sub, text, lambda r=role: [self._set_role(i, r) for i in ids])
        add_action(m, "Mostrar no explorador de arquivos", lambda: self._reveal(first.path))
        m.addSeparator()
        add_action(m, "Remover do projeto (não apaga o arquivo)", lambda: self._remove(ids))
        m.exec(self.list.mapToGlobal(pos))

    def _set_role(self, mid: str, role: str) -> None:
        self.ctx.project.update_media(mid, audio_role=role)
        self.refresh()

    def _remove(self, ids: list[str]) -> None:
        p = self.ctx.project
        used = sum(1 for c in p.clips.values() if c.media_id in ids)
        msg = "Remover do projeto? O arquivo original NÃO será apagado do computador."
        if used:
            msg += f"\n\nATENÇÃO: {used} clipe(s) da timeline usam esta mídia e também serão removidos (dá para desfazer com Ctrl+Z)."
        if QMessageBox.question(self, "Remover da biblioteca", msg) == QMessageBox.Yes:
            with p.transaction("Remover mídia"):
                for i in ids:
                    p.remove_media(i)
            self.refresh()

    @staticmethod
    def _reveal(path: str) -> None:
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", path])
            else:
                subprocess.Popen(["xdg-open", str(Path(path).parent)])
        except OSError:
            pass

    # ------------------------------------------------------------------ importar
    def choose_files(self) -> None:
        start = self.ctx.settings.last_open_dir or str(Path.home())
        names, _ = QFileDialog.getOpenFileNames(self, "Importar mídia", start, FILTER)
        if names:
            self.ctx.settings.last_open_dir = str(Path(names[0]).parent)
            self.import_paths(names)

    def choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Importar pasta", self.ctx.settings.last_open_dir or str(Path.home()))
        if d:
            self.import_paths([d])

    def import_paths(self, items: list[str]) -> None:
        ctx, target = self.ctx, self.ctx.project
        self.sv.run("Importando mídia", lambda tok, pg: ctx.import_worker(items, tok, pg, target),
                    lambda res: self._imported(res, target), lambda m: self.sv.toast("err", m), group="import")

    def _imported(self, res, target=None) -> None:
        if target is not None and self.ctx.project is not target:
            self.sv.toast("warn", "O projeto foi trocado durante a importação. A mídia não foi adicionada para evitar misturar projetos; importe novamente no projeto desejado.")
            return
        media = self.ctx.apply_import(res, target)
        self.refresh()
        if res.failed:
            QMessageBox.warning(self, "Alguns arquivos não foram importados", "\n".join(f"• {Path(p).name}: {why}" for p, why in res.failed[:12]))
        if res.added:
            self.sv.toast("ok", f"{len(res.added)} arquivo(s) importado(s)." + (f" {len(res.existing)} já estavam no projeto." if res.existing else ""))
            if self.ctx.settings.ai.auto_analyze:
                for m in res.added:
                    if m.kind == "video":
                        self.analyzeRequested.emit(m.id)
        elif res.existing:
            self.sv.toast("warn", "Esses arquivos já estão no projeto.")
        self.sv.projectChanged.emit(None)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.import_paths(paths)
            e.acceptProposedAction()

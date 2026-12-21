"""Páginas: Biblioteca de Mídia (detalhada), Projetos (recentes/backups), Modelos (IA), Exportação (painel + histórico) e Sobre."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from app import paths
from app.version import APP_NAME, __version__
from media import ffmpeg_tools as ff
from timeline.geometry import fmt_time
from ui.dialogs import HistoryDialog, SystemCheckDialog
from ui.panel_export import ExportPanel
from ui.panel_media import MediaPanel
from ui.theme import P
from ui.widgets import Card, Pill, label, make_button


class LibraryPage(QWidget):
    def __init__(self, services, edit_page, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        self.edit = edit_page
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 12)
        self.panel = MediaPanel(services, full=True)
        card = Card(object_name="Panel")
        card.body.addWidget(self.panel)
        root.addWidget(card, 3)
        self.detail = Card("Detalhes da mídia", "info")
        self.pic = QLabel()
        self.pic.setAlignment(Qt.AlignCenter)
        self.pic.setMinimumHeight(160)
        self.info = label("Selecione uma mídia para ver os metadados.", "muted", wrap=True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.body.addWidget(self.pic)
        self.detail.body.addWidget(self.info)
        b = make_button("Inserir na timeline", "plus", "primary")
        b.clicked.connect(lambda: [edit_page.tl.insert_media(i, edit_page.tl.ui.playhead) for i in self.panel.selected_ids()])
        self.detail.body.addWidget(b)
        self.detail.body.addStretch(1)
        root.addWidget(self.detail, 1)
        self.panel.list.itemSelectionChanged.connect(self._sel)
        self.panel.insertRequested.connect(lambda mid: edit_page.tl.insert_media(mid, edit_page.tl.ui.playhead))
        self.panel.analyzeRequested.connect(lambda mid: edit_page.moments.start_analysis(mid))

    def _sel(self) -> None:
        ids = self.panel.selected_ids()
        if not ids:
            return
        m = self.ctx.project.media[ids[0]]
        if m.thumb_path and Path(m.thumb_path).exists():
            self.pic.setPixmap(QPixmap(m.thumb_path).scaledToWidth(300, Qt.SmoothTransformation))
        else:
            self.pic.setText("sem miniatura")
        rows = [("Arquivo", m.name), ("Tipo", {"video": "Vídeo", "image": "Imagem", "audio": "Áudio"}[m.kind]), ("Duração", fmt_time(m.duration, m.fps or 30) if m.duration else "—"),
                ("Resolução", f"{m.width}×{m.height}" if m.width else "—"), ("FPS", f"{m.fps:.2f}" if m.fps else "—"),
                ("Codec de vídeo", m.video_codec or "—"), ("Áudio", f"{m.audio_codec} · {m.sample_rate} Hz · {m.channels} canais" if m.has_audio else "sem áudio"),
                ("Tamanho", f"{m.size_bytes / 2**20:.1f} MB"), ("Local", m.path), ("Impressão digital", m.fingerprint),
                ("Analisado", "sim" if m.id in self.ctx.project.analyses else "não")]
        self.info.setText("\n".join(f"<b>{k}:</b> {v}" for k, v in rows) + ("\n⚠ VFR (quadros variáveis): o proxy da prévia ajuda." if m.is_vfr else ""))


class ProjectsPage(QWidget):
    def __init__(self, services, actions, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx, self.act = services, services.ctx, actions
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 12)
        row = QHBoxLayout()
        for text, ic, fn, role in (("Novo projeto", "plus", actions.new, "primary"), ("Abrir…", "folder", actions.open, ""),
                                   ("Salvar", "save", actions.save, ""), ("Salvar como…", "save", actions.save_as, "")):
            b = make_button(text, ic, role)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        self.autosave = label("", "dim")
        row.addWidget(self.autosave)
        root.addLayout(row)
        cols = QHBoxLayout()
        c1 = Card("Projetos recentes", "clock")
        self.recent = QListWidget()
        c1.body.addWidget(self.recent)
        cols.addWidget(c1, 3)
        c2 = Card("Versões salvas (backup) do projeto aberto", "layers")
        self.backups = QListWidget()
        c2.body.addWidget(self.backups)
        b = make_button("Abrir a versão selecionada como cópia", "refresh")
        b.clicked.connect(self._open_backup)
        c2.body.addWidget(b)
        c2.body.addWidget(label("Backups automáticos a cada poucos minutos e a cada “Salvar”. Se o arquivo do projeto ficar danificado, o programa recupera sozinho.", "dim", wrap=True))
        cols.addWidget(c2, 2)
        root.addLayout(cols, 1)
        self.recent.itemDoubleClicked.connect(lambda it: it.data(Qt.UserRole) and actions.open_path(it.data(Qt.UserRole)))
        services.projectChanged.connect(lambda _cs: self.refresh())

    def refresh(self) -> None:
        self.recent.clear()
        for r in self.ctx.recents.items():
            it = QListWidgetItem(f"{r.get('name', 'Projeto')}\n{time.strftime('%d/%m/%Y %H:%M', time.localtime(r.get('opened', 0)))} · {r.get('clips', 0)} clipes · {r['path']}")
            it.setData(Qt.UserRole, r["path"])
            self.recent.addItem(it)
        if not self.recent.count():
            self.recent.addItem("Nenhum projeto recente.")
        self.backups.clear()
        for b in self.ctx.io.list_backups(self.ctx.project):
            it = QListWidgetItem(time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(b.stat().st_mtime)) + f"  ·  {b.stat().st_size / 1024:.0f} KB")
            it.setData(Qt.UserRole, str(b))
            self.backups.addItem(it)
        ac = self.ctx.autosaver
        if ac.enabled:
            txt = "Autosave ligado · " + (f"último às {time.strftime('%H:%M:%S', time.localtime(ac.last_saved_at))}" if ac.last_saved_at else "aguardando alterações")
        else:
            txt = "Autosave desligado"
        if ac.last_error:
            txt += f" · ERRO: {ac.last_error}"
        self.autosave.setText(txt)

    def _open_backup(self) -> None:
        it = self.backups.currentItem()
        if it and it.data(Qt.UserRole):
            self.act.open_backup(it.data(Qt.UserRole))


class ModelsPage(QWidget):
    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 12)
        head = QHBoxLayout()
        head.addWidget(label("Modelos de IA", name="Title"))
        head.addStretch(1)
        self.b_check = make_button("Verificar sistema", "check")
        self.b_unload = make_button("Descarregar modelos da GPU", "refresh")
        self.b_refresh = make_button("Atualizar", "refresh", "flat")
        for b in (self.b_check, self.b_unload, self.b_refresh):
            head.addWidget(b)
        root.addLayout(head)
        self.status = label("", "muted", wrap=True)
        root.addWidget(self.status)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Modelo", "Para quê", "Disco", "VRAM", "Velocidade", "Situação", "Ação"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setShowGrid(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        root.addWidget(self.table, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()
        root.addWidget(self.bar)
        self.note = label("Whisper e Ollama rodam 100% no seu computador. Baixar um modelo exige internet apenas uma vez. Whisper e Ollama nunca ocupam a VRAM ao mesmo tempo "
                          "(o aplicativo descarrega um antes de usar o outro).", "dim", wrap=True)
        root.addWidget(self.note)
        self.b_refresh.clicked.connect(self.refresh)
        self.b_check.clicked.connect(lambda: SystemCheckDialog(self.ctx.system_check(), self).exec())
        self.b_unload.clicked.connect(self._unload)
        services.bridge.telemetry.connect(self._tele)
        services.bridge.taskChanged.connect(self._dl_progress)
        self._vram = ""

    def _tele(self, t) -> None:
        self._vram = "" if t.vram_used_gb is None else f" · VRAM em uso agora: {t.vram_used_gb:.1f} / {t.vram_total_gb:.0f} GB"

    def _unload(self) -> None:
        self.ctx.ollama.unload()
        if self.ctx.ollama_vision is not None:
            self.ctx.ollama_vision.unload()
        if self.ctx.ollama_thinking is not None:
            self.ctx.ollama_thinking.unload()
        if getattr(self.ctx, "beats", None) is not None:
            self.ctx.beats.unload()
        if getattr(self.ctx, "yolo", None) is not None:
            self.ctx.yolo.unload()
        self.sv.toast("ok", "Pedi ao Ollama para liberar a GPU. O Whisper é descarregado ao fim de cada transcrição.")

    def refresh(self) -> None:
        ctx = self.ctx
        up = ctx.ollama.available()
        self.status.setText(f"GPU: {ctx.hw.gpu.name or 'não detectada'} ({ctx.hw.gpu.vram_total_gb:.0f} GB) · limite de VRAM para a IA: {ctx.profile.max_vram_gb:.1f} GB · "
                            f"Whisper atual: {ctx.profile.whisper_model} em {ctx.profile.whisper_device.upper()} ({ctx.profile.whisper_compute}) · "
                            f"Ollama: {'rodando' if up else 'não está rodando (opcional)'}{self._vram}")
        models = ctx.models()
        self.table.setRowCount(len(models))
        cur_w, cur_o, cur_v, cur_t = ctx.profile.whisper_model, ctx.settings.ai.ollama_model, ctx.settings.ai.ollama_vision_model, ctx.settings.ai.ollama_thinking_model
        for i, m in enumerate(models):
            using = (m.kind == "whisper" and m.key == cur_w) or (m.kind == "ollama" and m.key == cur_o) or (m.kind == "vision" and m.key == cur_v) or (m.kind == "thinking" and m.key == cur_t) or (m.kind == "beats" and ctx.settings.ai.beats_enabled and m.installed) or (m.kind == "yolo" and ctx.settings.ai.yolo_enabled and m.installed)
            state = ("✔ instalado" if m.installed else "não instalado") + (" · em uso" if using else "") + {"pesado": " · ⚠ pesado", "sem_gpu": " · CPU"}.get(m.compat, "")
            for c, v in enumerate((m.title, m.purpose, f"{m.size_gb:.1f} GB", f"~{m.vram_gb:.1f} GB", m.speed, state)):
                it = QTableWidgetItem(v)
                it.setToolTip(m.note)
                if c == 5:
                    it.setForeground(QColor(P['green'] if m.installed else P['dim']))
                self.table.setItem(i, c, it)
            if m.installed:
                b = make_button("Usar" if not using else "Em uso", "check", "")
                b.setEnabled(not using)
                b.clicked.connect(lambda _c=False, m=m: self._use(m))
            else:
                b = make_button("Baixar", "export", "primary")
                b.clicked.connect(lambda _c=False, m=m: self._download(m))
            self.table.setCellWidget(i, 6, b)
        self.table.resizeRowsToContents()

    def _use(self, m) -> None:
        if m.kind == "whisper":
            self.ctx.settings.ai.whisper_model = m.key
        elif m.kind == "vision":
            self.ctx.settings.ai.ollama_vision_model = m.key
        elif m.kind == "thinking":
            self.ctx.settings.ai.ollama_thinking_model = m.key
        elif m.kind == "beats":
            self.ctx.settings.ai.beats_enabled = True
        elif m.kind == "yolo":
            self.ctx.settings.ai.yolo_enabled = True
        else:
            self.ctx.settings.ai.ollama_model = m.key
        self.ctx.settings.save()
        self.ctx.refresh_profile()
        self.refresh()

    def _download(self, m) -> None:
        ctx = self.ctx
        if m.kind == "whisper":
            from ai.catalog import download_whisper
            worker = lambda tok, pg: download_whisper(m.key, tok, pg)
        elif m.kind == "beats":
            from ai.catalog import download_beats_checkpoint
            worker = lambda tok, pg: download_beats_checkpoint(lambda f, s: pg(f, s))
        elif m.kind == "yolo":
            from ai.catalog import download_yolo_checkpoint
            worker = lambda tok, pg: download_yolo_checkpoint(lambda f, s: pg(f, s))
        else:
            if not ctx.ollama.available():
                QMessageBox.information(self, "Ollama não está rodando", "Instale o Ollama (ollama.com) e deixe-o aberto; depois clique em Baixar de novo.")
                return
            worker = lambda tok, pg: ctx.ollama.pull(m.key, lambda f, s: pg(f, s), tok)
        self.bar.show()
        self.sv.run(f"Baixando {m.title}", worker, lambda _r: (self.bar.hide(), self.sv.toast("ok", f"{m.title} instalado."), self.refresh()),
                    lambda msg: (self.bar.hide(), QMessageBox.warning(self, "Não consegui baixar", msg)), group="download")

    def _dl_progress(self, info) -> None:
        if info.group == "download" and info.active:
            self.bar.setValue(int(info.progress * 1000))


class ExportPage(QWidget):
    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 12)
        self.panel = ExportPanel(services)
        card = Card("Exportar vídeo", "rocket", object_name="Panel")
        card.body.addWidget(self.panel)
        root.addWidget(card, 2)
        hc = Card("Histórico de exportações", "clock", object_name="Panel")
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Data", "Arquivo", "Duração", "Trechos"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setShowGrid(False)
        hc.body.addWidget(self.table, 1)
        b = make_button("Gerenciar partes usadas…", "target")
        b.clicked.connect(lambda: (HistoryDialog(self.ctx, self).exec(), self.refresh()))
        o = make_button("Abrir pasta de exportações", "folder", "flat")
        o.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.exports_dir()))))
        hc.body.addWidget(b)
        hc.body.addWidget(o)
        root.addWidget(hc, 2)
        self.table.cellDoubleClicked.connect(self._open_row)
        services.exportFinished.connect(lambda _r: self.refresh())
        self.rows = []

    def refresh(self) -> None:
        self.rows = self.ctx.history.list_exports(100)
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            for c, v in enumerate((time.strftime("%d/%m/%Y %H:%M", time.localtime(r.exported_at)), Path(r.output_path).name, fmt_time(r.duration), str(r.segments))):
                it = QTableWidgetItem(v)
                it.setToolTip(r.output_path)
                self.table.setItem(i, c, it)
        self.panel.load()

    def _open_row(self, row: int, _col: int) -> None:
        if 0 <= row < len(self.rows) and Path(self.rows[row].output_path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.rows[row].output_path))


class AboutPage(QWidget):
    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = services.ctx
        root = QHBoxLayout(self)
        root.setContentsMargins(30, 24, 30, 12)
        art = QLabel()
        pm = QPixmap(str(paths.resource_path("mascot", "mascot_bottom.png")))
        if not pm.isNull():
            art.setPixmap(pm.scaledToHeight(420, Qt.SmoothTransformation))
        root.addWidget(art, 0, Qt.AlignTop)
        col = QVBoxLayout()
        t = label(f"{APP_NAME} {__version__}", name="Title")
        t.setStyleSheet("font-size:26px; font-weight:800;")
        col.addWidget(t)
        col.addWidget(label("Corte. Edite. Publique.  ·  Capivara Sulista", "muted"))
        col.addSpacing(10)
        hw = self.ctx.hw
        self.info = label("", wrap=True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(self.info)
        col.addSpacing(8)
        col.addWidget(label("Editor de vídeo inteligente para gameplay: análise por áudio, imagem e fala; montagem automática com partes inéditas; "
                            "editor manual completo; exportação com NVENC. Tudo local, sem enviar seus vídeos para a internet.", "muted", wrap=True))
        col.addWidget(label("Fonte Inter (SIL Open Font License). FFmpeg (LGPL/GPL, conforme a build incluída). Faster-Whisper, Ollama e Qwen são projetos de terceiros com suas próprias licenças.", "dim", wrap=True))
        col.addStretch(1)
        root.addLayout(col, 1)
        self.refresh()

    def refresh(self) -> None:
        hw = self.ctx.hw
        self.info.setText("<br>".join([f"<b>CPU:</b> {hw.cpu_name} ({hw.cores}N/{hw.threads}T)", f"<b>RAM:</b> {hw.ram_total_gb:.0f} GB",
                                       f"<b>GPU:</b> {hw.gpu.name or 'não detectada'} {f'({hw.gpu.vram_total_gb:.0f} GB, driver {hw.gpu.driver})' if hw.gpu.present else ''}",
                                       f"<b>NVENC:</b> {'funcionando' if hw.nvenc_h264 else 'indisponível'}", f"<b>FFmpeg:</b> {ff.ffmpeg_version()}",
                                       f"<b>Dados do usuário:</b> {paths.data_home()}", f"<b>Sistema:</b> {hw.os_name}"]))

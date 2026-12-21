from __future__ import annotations

from pathlib import Path
import tempfile
import threading
from uuid import uuid4

from PySide6.QtCore import Qt, QThread
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QListWidget, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget,
)

from capivara_editor.analysis.orchestrator import AnalysisReport
from capivara_editor.analysis.worker import AnalysisWorker
from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.editing.commands import AddClip, Editor, MoveClip, SplitClip, TrimClip
from capivara_editor.media.library import MediaLibrary
from capivara_editor.persistence.sqlite_store import ProjectStore
from capivara_editor.render.ffmpeg import ExportResult, ExportSettings
from capivara_editor.render.worker import ExportWorker
from capivara_editor.ui.preview_widget import PreviewWidget
from capivara_editor.ui.timeline_widget import TimelineWidget


class MainWindow(QMainWindow):
    def __init__(self, database: Path | None = None, project: Project | None = None) -> None:
        super().__init__()
        self.setWindowTitle("AI Auto Editor — Capivara Sulista")
        self.resize(1440, 900)
        self.setMinimumSize(1000, 650)
        if database is None:
            database = Path.home() / "AppData" / "Local" / "CapivaraAIEditor" / "editor.sqlite3"
        self.store = ProjectStore(database)
        self.library = MediaLibrary()
        self._export_thread: QThread | None = None
        self._export_worker: ExportWorker | None = None
        self._export_cancel = threading.Event()
        self._analysis_thread: QThread | None = None
        self._analysis_worker: AnalysisWorker | None = None
        self._render_mode = "export"
        self._timeline_preview_active = False
        self._render_project_version = self.editor.project.version if hasattr(self, "editor") else 0
        restored = project or self.store.load_latest()
        self.editor = Editor(restored or Project(
            "Novo projeto",
            (
                Track("Video 1", TrackKind.VIDEO),
                Track("Video 2", TrackKind.VIDEO),
                Track("Audio 1", TrackKind.AUDIO),
            ),
        ))
        self._build_ui()
        for asset in self.store.list_assets():
            self.register_asset(asset)
        self._refresh_timeline()

    def _build_ui(self) -> None:
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #0b1220; color: #e5edf8; }
            QPushButton { background: #1e40af; color: white; border: 0; padding: 9px 14px; border-radius: 5px; }
            QPushButton:hover { background: #2563eb; }
            QListWidget { background: #111c2e; border: 1px solid #263449; }
            QLabel { color: #cbd5e1; }
        """)
        root = QWidget()
        layout = QVBoxLayout(root)
        toolbar = QHBoxLayout()
        self.import_button = QPushButton("Importar mídia")
        self.add_button = QPushButton("Adicionar à timeline")
        self.split_button = QPushButton("Dividir clipe")
        self.undo_button = QPushButton("Desfazer")
        self.redo_button = QPushButton("Refazer")
        self.save_button = QPushButton("Salvar projeto")
        self.preview_timeline_button = QPushButton("Pré-visualizar timeline")
        self.analyze_button = QPushButton("Analisar e montar com IA")
        self.cancel_analysis_button = QPushButton("Cancelar análise")
        self.cancel_analysis_button.setEnabled(False)
        self.export_button = QPushButton("Exportar MP4")
        self.cancel_export_button = QPushButton("Cancelar exportação")
        self.cancel_export_button.setEnabled(False)
        self.status_label = QLabel("Pronto")
        for button in (self.import_button, self.add_button, self.split_button,
                       self.undo_button, self.redo_button, self.save_button,
                       self.preview_timeline_button, self.analyze_button, self.cancel_analysis_button, self.export_button, self.cancel_export_button):
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        toolbar.addWidget(self.status_label)
        layout.addLayout(toolbar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        library_panel = QWidget()
        library_layout = QVBoxLayout(library_panel)
        library_layout.addWidget(QLabel("Biblioteca de mídia"))
        self.media_list = QListWidget()
        library_layout.addWidget(self.media_list)
        splitter.addWidget(library_panel)

        workspace = QWidget()
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.addWidget(QLabel("Preview"))
        self.preview = PreviewWidget()
        self.preview.setMinimumHeight(280)
        workspace_layout.addWidget(self.preview, 3)
        workspace_layout.addWidget(QLabel("Timeline — edição manual"))
        self.timeline = TimelineWidget()
        self.timeline_scroll = QScrollArea()
        self.timeline_scroll.setWidgetResizable(False)
        self.timeline_scroll.setWidget(self.timeline)
        workspace_layout.addWidget(self.timeline_scroll, 2)
        splitter.addWidget(workspace)
        splitter.setStretchFactor(1, 4)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(root)

        self.import_button.clicked.connect(self._choose_media)
        self.add_button.clicked.connect(self._add_selected_media)
        self.split_button.clicked.connect(self._split_selected_clip)
        self.undo_button.clicked.connect(self._undo)
        self.redo_button.clicked.connect(self._redo)
        self.save_button.clicked.connect(self._save_project)
        self.preview_timeline_button.clicked.connect(self._start_timeline_preview)
        self.analyze_button.clicked.connect(self._start_ai_analysis)
        self.cancel_analysis_button.clicked.connect(self._cancel_ai_analysis)
        self.export_button.clicked.connect(self._start_export)
        self.cancel_export_button.clicked.connect(self._cancel_export)
        self.media_list.itemDoubleClicked.connect(self._preview_selected_media)
        self.timeline.clip_selected.connect(self._preview_selected_clip)
        self.timeline.clip_move_requested.connect(self._move_clip)
        self.timeline.clip_trim_requested.connect(self._trim_clip)
        self.timeline.playhead_changed.connect(self._on_playhead_changed)
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self._undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, activated=self._redo)

    def _choose_media(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Importar mídia", "",
            "Mídia suportada (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.mp3 *.wav *.flac *.aac *.m4a *.ogg *.opus)",
        )
        for path in paths:
            try:
                asset, added = self.library.import_file(Path(path))
                self.register_asset(asset)
                self.status_label.setText("Mídia importada" if added else "Mídia já estava na biblioteca")
            except Exception as exc:
                QMessageBox.warning(self, "Falha ao importar mídia", str(exc))

    def register_asset(self, asset: MediaAsset) -> None:
        self.store.save_asset(asset)
        for index in range(self.media_list.count()):
            if self.media_list.item(index).data(Qt.ItemDataRole.UserRole) == asset.asset_id:
                return
        label = f"{asset.path.name}  ·  {asset.duration_seconds or 0:.1f}s"
        from PySide6.QtWidgets import QListWidgetItem
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, asset.asset_id)
        item.setToolTip(str(asset.path))
        self.media_list.addItem(item)

    def _preview_selected_media(self, item) -> None:
        self._timeline_preview_active = False
        try:
            asset_id = item.data(Qt.ItemDataRole.UserRole)
            asset = next(a for a in self.store.list_assets() if a.asset_id == asset_id)
            self.preview.load_media(asset.path)
        except Exception as exc:
            self.status_label.setText(f"Preview indisponível: {exc}")

    def _preview_selected_clip(self, track_id: str, clip_id: str) -> None:
        self._timeline_preview_active = False
        try:
            track = self.editor.project.track(track_id)
            clip = next(item for item in track.clips if item.clip_id == clip_id)
            asset = next(item for item in self.store.list_assets() if item.asset_id == clip.asset_id)
            self.preview.load_media(asset.path)
            self.preview.seek(round(clip.source_in * 1000))
        except Exception as exc:
            self.status_label.setText(f"Preview indisponível: {exc}")

    def _on_playhead_changed(self, position: float) -> None:
        self.status_label.setText(f"Playhead: {position:.2f}s")
        if self._timeline_preview_active:
            self.preview.seek(round(position * 1000))
            return
        selected = self.timeline.selected_clip
        candidates = []
        if selected is not None:
            try:
                track = self.editor.project.track(selected[0])
                candidates.extend(
                    (track, clip) for clip in track.clips
                    if clip.clip_id == selected[1]
                    and clip.timeline_start <= position < clip.timeline_end
                )
            except KeyError:
                pass
        if not candidates:
            candidates.extend(
                (track, clip)
                for track in self.editor.project.tracks
                if track.kind in {TrackKind.VIDEO, TrackKind.OVERLAY} and not track.muted
                for clip in track.clips
                if clip.timeline_start <= position < clip.timeline_end and not clip.muted
            )
        for track, clip in candidates:
            if clip.timeline_start <= position < clip.timeline_end:
                asset = next((item for item in self.store.list_assets() if item.asset_id == clip.asset_id), None)
                if asset is not None:
                    try:
                        self.preview.load_media(asset.path)
                        source_time = clip.source_in + (position - clip.timeline_start) * clip.speed
                        self.preview.seek(round(source_time * 1000))
                    except Exception as exc:
                        self.status_label.setText(f"Preview indisponível: {exc}")
                return

    def _start_timeline_preview(self) -> None:
        if self._export_thread is not None and self._export_thread.isRunning():
            return
        preview_dir = Path(tempfile.gettempdir()) / "CapivaraAIEditor" / "previews"
        output = preview_dir / f"timeline-{uuid4().hex}.mp4"
        settings = ExportSettings(
            output, width=960, height=540, fps=30,
            video_codec="auto", quality=30, preset="fast",
        )
        self._start_background_render(settings, mode="preview")

    def _start_export(self) -> None:
        if self._export_thread is not None and self._export_thread.isRunning():
            return
        output, _ = QFileDialog.getSaveFileName(
            self, "Exportar vídeo", str(Path.home() / "Videos" / "Capivara_Export.mp4"),
            "Vídeo MP4 (*.mp4)",
        )
        if not output:
            return
        if not output.lower().endswith(".mp4"):
            output += ".mp4"
        settings = ExportSettings(Path(output), width=1920, height=1080, fps=60)
        self._start_background_render(settings, mode="export")

    def _start_background_render(self, settings: ExportSettings, mode: str) -> None:
        assets = {asset.asset_id: asset for asset in self.store.list_assets()}
        self._export_cancel.clear()
        self._render_mode = mode
        self._render_project_version = self.editor.project.version
        thread = QThread(self)
        worker = ExportWorker(self.editor.project, assets, settings, self._export_cancel)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.log.connect(self.status_label.setText)
        worker.finished.connect(self._export_succeeded)
        worker.failed.connect(self._export_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._export_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._export_thread = thread
        self._export_worker = worker
        self.preview_timeline_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.cancel_export_button.setEnabled(True)
        self.status_label.setText(
            "Gerando prévia da timeline…" if mode == "preview" else "Preparando exportação…"
        )
        thread.start()

    def _cancel_export(self) -> None:
        if self._export_thread is not None and self._export_thread.isRunning():
            self._export_cancel.set()
            self.status_label.setText("Solicitando cancelamento da exportação…")

    def _export_succeeded(self, result: ExportResult) -> None:
        encoder = "NVENC" if result.used_nvenc else "CPU (libx264)"
        if self._render_mode == "preview":
            if self.editor.project.version != self._render_project_version:
                self.status_label.setText("A timeline mudou durante a prévia; gere outra prévia.")
                return
            try:
                self.preview.load_media(result.output)
                self._timeline_preview_active = True
                self.preview.seek(round(self.timeline.playhead * 1000))
                self.preview.player.play()
                self.status_label.setText(
                    f"Prévia pronta · {encoder} · {result.duration_seconds:.1f}s"
                )
            except Exception as exc:
                self._timeline_preview_active = False
                self.status_label.setText(f"Falha ao abrir prévia: {exc}")
            return
        self.status_label.setText(
            f"Exportado: {result.output.name} · {encoder} · {result.duration_seconds:.1f}s"
        )

    def _export_failed(self, message: str) -> None:
        self.status_label.setText(f"Exportação não concluída: {message}")

    def _export_thread_finished(self) -> None:
        self.preview_timeline_button.setEnabled(True)
        self.export_button.setEnabled(True)
        self.cancel_export_button.setEnabled(False)
        self._export_worker = None
        self._export_thread = None

    def closeEvent(self, event) -> None:
        if self._analysis_thread is not None and self._analysis_thread.isRunning():
            if self._analysis_worker is not None:
                self._analysis_worker.cancel()
            self.status_label.setText("Cancelando analise IA; aguarde o encerramento seguro.")
            if not self._analysis_thread.wait(6000):
                event.ignore()
                return
        if self._export_thread is not None and self._export_thread.isRunning():
            self._export_cancel.set()
            if not self._export_thread.wait(6000):
                self.status_label.setText("Aguarde o encerramento seguro da exportação.")
                event.ignore()
                return
        event.accept()

    def _add_selected_media(self) -> None:
        item = self.media_list.currentItem()
        if item is None:
            self.status_label.setText("Selecione uma mídia primeiro")
            return
        try:
            asset_id = item.data(Qt.ItemDataRole.UserRole)
            asset = next((a for a in self.store.list_assets() if a.asset_id == asset_id), None)
            if asset is None:
                raise KeyError("mídia não encontrada no banco local")
            track = next((t for t in self.editor.project.tracks
                          if t.kind is (TrackKind.AUDIO if asset.kind is MediaKind.AUDIO else TrackKind.VIDEO)
                          and not t.locked), None)
            if track is None:
                raise RuntimeError("não existe faixa compatível desbloqueada")
            duration = asset.duration_seconds or 0
            if duration <= 0:
                raise RuntimeError("duração da mídia inválida para inserir na timeline")
            clip = Clip(asset.asset_id, 0, duration, self.editor.project.duration)
            self.editor.execute(AddClip(track.track_id, clip))
            self._refresh_timeline()
            self.status_label.setText("Clipe adicionado à timeline")
        except Exception as exc:
            QMessageBox.warning(self, "Não foi possível adicionar", str(exc))

    def _move_clip(self, track_id: str, clip_id: str, new_start: float) -> None:
        try:
            self.editor.execute(MoveClip(track_id, clip_id, new_start))
            self._refresh_timeline()
            self.status_label.setText("Clipe movido")
        except Exception as exc:
            self.status_label.setText(f"Movimento cancelado: {exc}")
            self._refresh_timeline()

    def _trim_clip(self, track_id: str, clip_id: str, source_in: float,
                   source_out: float, timeline_start: float) -> None:
        try:
            self.editor.execute(TrimClip(track_id, clip_id, source_in, source_out, timeline_start))
            self._refresh_timeline()
            self.status_label.setText("Clipe aparado")
        except Exception as exc:
            self.status_label.setText(f"Recorte cancelado: {exc}")
            self._refresh_timeline()

    def _split_selected_clip(self) -> None:
        selected = self.timeline.selected_clip
        if selected is None:
            self.status_label.setText("Selecione um clipe na timeline")
            return
        try:
            self.editor.execute(SplitClip(selected[0], selected[1], self.timeline.playhead, str(uuid4())))
            self._refresh_timeline()
            self.status_label.setText("Clipe dividido")
        except Exception as exc:
            self.status_label.setText(f"Divisão cancelada: {exc}")

    def _undo(self) -> None:
        self.editor.undo()
        self._refresh_timeline()
        self.status_label.setText("Desfeito")

    def _redo(self) -> None:
        self.editor.redo()
        self._refresh_timeline()
        self.status_label.setText("Refeito")

    def _save_project(self) -> None:
        try:
            self.store.save(self.editor.project)
            self.status_label.setText("Projeto salvo")
        except Exception as exc:
            QMessageBox.critical(self, "Falha ao salvar projeto", str(exc))

    def _refresh_timeline(self) -> None:
        if self._timeline_preview_active:
            self.preview.clear_media()
            self._timeline_preview_active = False
        self.timeline.set_project(self.editor.project)
        self.timeline.update()

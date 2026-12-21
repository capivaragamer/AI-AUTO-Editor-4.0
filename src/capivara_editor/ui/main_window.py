from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QListWidget, QMainWindow, QMessageBox,
    QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.editing.commands import AddClip, Editor
from capivara_editor.media.library import MediaLibrary
from capivara_editor.persistence.sqlite_store import ProjectStore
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
        self.editor = Editor(project or Project(
            "Novo projeto",
            (
                Track("Video 1", TrackKind.VIDEO),
                Track("Video 2", TrackKind.VIDEO),
                Track("Audio 1", TrackKind.AUDIO),
            ),
        ))
        self._build_ui()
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
        self.save_button = QPushButton("Salvar projeto")
        self.status_label = QLabel("Pronto")
        toolbar.addWidget(self.import_button)
        toolbar.addWidget(self.add_button)
        toolbar.addWidget(self.save_button)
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

        timeline_panel = QWidget()
        timeline_layout = QVBoxLayout(timeline_panel)
        timeline_layout.addWidget(QLabel("Timeline — edição manual"))
        self.timeline = TimelineWidget()
        timeline_layout.addWidget(self.timeline)
        timeline_layout.addStretch(1)
        splitter.addWidget(timeline_panel)
        splitter.setStretchFactor(1, 4)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(root)

        self.import_button.clicked.connect(self._choose_media)
        self.add_button.clicked.connect(self._add_selected_media)
        self.save_button.clicked.connect(self._save_project)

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

    def _save_project(self) -> None:
        try:
            self.store.save(self.editor.project)
            self.status_label.setText("Projeto salvo")
        except Exception as exc:
            QMessageBox.critical(self, "Falha ao salvar projeto", str(exc))

    def _refresh_timeline(self) -> None:
        self.timeline.set_project(self.editor.project)

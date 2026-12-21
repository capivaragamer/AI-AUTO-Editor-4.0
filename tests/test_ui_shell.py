from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.ui.main_window import MainWindow
from capivara_editor.ui.timeline_widget import TimelineWidget


def test_main_window_registers_media_and_renders_timeline(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    project = Project("UI test", (Track("Video 1", TrackKind.VIDEO),))
    window = MainWindow(tmp_path / "ui.sqlite3", project)
    asset = MediaAsset("asset-hash", tmp_path / "gameplay.mp4", MediaKind.VIDEO, 8.0, 1920, 1080, 60.0)
    window.register_asset(asset)
    assert window.media_list.count() == 1
    assert window.store.list_assets() == (asset,)
    window.show()
    app.processEvents()
    assert window.timeline.width() > 0
    window.close()


def test_main_window_restores_saved_project_and_library(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    database = tmp_path / "restore.sqlite3"
    project = Project("Persistente", (Track("Video 1", TrackKind.VIDEO),))
    first = MainWindow(database, project)
    asset = MediaAsset("restore-asset", tmp_path / "restored.mp4", MediaKind.VIDEO, 5.0)
    first.register_asset(asset)
    first.store.save(project)
    first.close()
    reopened = MainWindow(database)
    assert reopened.editor.project == project
    assert reopened.media_list.count() == 1
    reopened.close()


def test_timeline_click_sets_playhead_without_losing_selection() -> None:
    app = QApplication.instance() or QApplication([])
    track = Track("Video 1", TrackKind.VIDEO, (Clip("asset", 0, 5, 0, clip_id="clip"),))
    widget = TimelineWidget()
    widget.set_project(Project("Test", (track,)))
    widget.resize(1200, 250)
    widget.show()
    app.processEvents()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(150 + 80 * 2, 36 + 25))
    assert widget.selected_clip == (track.track_id, "clip")
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(150 + 80 * 7, 15))
    assert widget.playhead == 7
    assert widget.selected_clip == (track.track_id, "clip")
    widget.close()

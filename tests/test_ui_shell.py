from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QSignalSpy, QTest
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


def _drag(widget, start: QPoint, end: QPoint) -> None:
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(widget, end, 20)
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=end)
    QApplication.processEvents()


def test_timeline_drag_emits_move_request() -> None:
    app = QApplication.instance() or QApplication([])
    track = Track("Video 1", TrackKind.VIDEO, (Clip("asset", 0, 5, 0, clip_id="clip"),))
    widget = TimelineWidget()
    widget.set_project(Project("Test", (track,)))
    widget.resize(1200, 250)
    widget.show()
    spy = QSignalSpy(widget.clip_move_requested)
    _drag(widget, QPoint(150 + 80 * 2, 61), QPoint(150 + 80 * 3, 61))
    assert spy.count() == 1
    assert spy.at(0)[0] == track.track_id
    assert spy.at(0)[1] == "clip"
    assert spy.at(0)[2] == 1.0
    widget.close()


def test_timeline_left_trim_emits_source_and_position_update() -> None:
    app = QApplication.instance() or QApplication([])
    track = Track("Video 1", TrackKind.VIDEO, (Clip("asset", 0, 5, 0, clip_id="clip"),))
    widget = TimelineWidget()
    widget.set_project(Project("Test", (track,)))
    widget.resize(1200, 250)
    widget.show()
    spy = QSignalSpy(widget.clip_trim_requested)
    _drag(widget, QPoint(153, 61), QPoint(169, 61))
    assert spy.count() == 1
    assert spy.at(0)[2] == 0.2
    assert spy.at(0)[3] == 5
    assert spy.at(0)[4] == 0.2
    widget.close()


def test_timeline_right_trim_emits_source_out_update() -> None:
    app = QApplication.instance() or QApplication([])
    track = Track("Video 1", TrackKind.VIDEO, (Clip("asset", 0, 5, 0, clip_id="clip"),))
    widget = TimelineWidget()
    widget.set_project(Project("Test", (track,)))
    widget.resize(1200, 250)
    widget.show()
    spy = QSignalSpy(widget.clip_trim_requested)
    _drag(widget, QPoint(547, 61), QPoint(563, 61))
    assert spy.count() == 1
    assert spy.at(0)[2] == 0
    assert spy.at(0)[3] == 5.2
    assert spy.at(0)[4] == 0
    widget.close()

def test_clicking_clip_positions_playhead_at_clicked_time() -> None:
    app = QApplication.instance() or QApplication([])
    track = Track("Video 1", TrackKind.VIDEO, (Clip("asset", 0, 5, 0, clip_id="clip"),))
    widget = TimelineWidget()
    widget.set_project(Project("Test", (track,)))
    widget.resize(1200, 250)
    widget.show()
    app.processEvents()
    spy = QSignalSpy(widget.playhead_changed)
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(150 + 80 * 2, 61))
    assert widget.selected_clip == (track.track_id, "clip")
    assert widget.playhead == 2.0
    assert spy.count() == 1
    widget.close()

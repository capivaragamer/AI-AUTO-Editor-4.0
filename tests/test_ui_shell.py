from pathlib import Path

from PySide6.QtWidgets import QApplication

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Project, Track, TrackKind
from capivara_editor.ui.main_window import MainWindow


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

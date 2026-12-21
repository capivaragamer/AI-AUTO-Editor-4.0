from pathlib import Path
import threading

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Project
from capivara_editor.render.ffmpeg import ExportSettings
from capivara_editor.render.worker import ExportWorker


def test_export_worker_reports_empty_project_error(tmp_path: Path) -> None:
    worker = ExportWorker(
        Project("empty"), {},
        ExportSettings(tmp_path / "out.mp4"), threading.Event(),
    )
    errors = []
    worker.failed.connect(errors.append)
    worker.run()
    assert len(errors) == 1
    assert "vazio" in errors[0]

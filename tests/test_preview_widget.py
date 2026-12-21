from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from capivara_editor.ui.preview_widget import PreviewWidget


def test_preview_widget_initializes_and_rejects_missing_source(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    preview = PreviewWidget()
    assert preview.player is not None
    assert preview.audio_output is not None
    with pytest.raises(FileNotFoundError, match="nao encontrado"):
        preview.load_media(tmp_path / "missing.mp4")
    preview.close()


def test_preview_seek_is_queued_until_media_duration_is_known() -> None:
    app = QApplication.instance() or QApplication([])
    preview = PreviewWidget()
    preview.seek(1250)
    assert preview._pending_seek_ms == 1250
    preview.clear_media()
    assert preview._pending_seek_ms is None
    assert preview.player.source().isEmpty()
    preview.close()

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

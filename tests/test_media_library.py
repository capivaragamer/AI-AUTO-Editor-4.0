from pathlib import Path

import pytest

from capivara_editor.core.contracts import MediaKind
from capivara_editor.media.library import MediaLibrary
from capivara_editor.media.probe import MediaInfo


class FakeProbe:
    def inspect(self, path):
        return MediaInfo(path, 9.5, 1920, 1080, 60.0, "h264", "aac", True, True)


def test_import_and_duplicate_detection(tmp_path) -> None:
    path = tmp_path / "capture.mp4"
    path.write_bytes(b"same content")
    library = MediaLibrary(FakeProbe())
    first, added = library.import_file(path)
    second, added_again = library.import_file(path)
    assert added is True
    assert added_again is False
    assert first == second
    assert first.kind is MediaKind.VIDEO
    assert first.duration_seconds == 9.5
    assert first.has_audio is True


def test_reject_unsupported_extension(tmp_path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("not media")
    with pytest.raises(ValueError, match="nao suportado"):
        MediaLibrary(FakeProbe()).import_file(path)


def test_reject_video_without_video_stream(tmp_path) -> None:
    class AudioOnlyProbe:
        def inspect(self, path):
            return MediaInfo(path, 4, None, None, None, None, "aac", False, True)

    path = tmp_path / "bad.mp4"
    path.write_bytes(b"data")
    with pytest.raises(ValueError, match="nao contem stream de video"):
        MediaLibrary(AudioOnlyProbe()).import_file(path)

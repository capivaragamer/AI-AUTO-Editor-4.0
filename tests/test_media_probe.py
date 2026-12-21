import json
from pathlib import Path

import pytest

from capivara_editor.media.probe import MediaProbe, ProbeError


def test_probe_parses_ffprobe_output(tmp_path, monkeypatch) -> None:
    media = tmp_path / "sample.mp4"
    media.write_bytes(b"test")

    class Result:
        returncode = 0
        stderr = ""
        stdout = json.dumps({
            "format": {"duration": "12.5"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 1920,
                 "height": 1080, "avg_frame_rate": "60000/1001"},
                {"codec_type": "audio", "codec_name": "aac"},
            ],
        })

    monkeypatch.setattr("capivara_editor.media.probe.shutil.which", lambda _: "ffprobe")
    monkeypatch.setattr("capivara_editor.media.probe.subprocess.run", lambda *a, **k: Result())
    info = MediaProbe().inspect(media)
    assert info.duration_seconds == 12.5
    assert info.width == 1920
    assert info.fps == pytest.approx(60000 / 1001)
    assert info.has_audio and info.has_video


def test_probe_rejects_missing_file(tmp_path) -> None:
    with pytest.raises(ProbeError, match="nao encontrado"):
        MediaProbe("ffprobe").inspect(tmp_path / "missing.mp4")

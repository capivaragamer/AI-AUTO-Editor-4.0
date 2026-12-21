from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.render.ffmpeg import ExportSettings, FFmpegExporter


@pytest.mark.integration
def test_real_ffmpeg_export_keeps_video_and_gameplay_audio(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg/ffprobe nao instalados neste ambiente")

    video_path = tmp_path / "gameplay.mp4"
    audio_path = tmp_path / "music.wav"
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
         str(video_path)],
        check=True, capture_output=True, timeout=60,
    )
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=1.5",
         str(audio_path)],
        check=True, capture_output=True, timeout=60,
    )

    video = MediaAsset("gameplay", video_path, MediaKind.VIDEO, 2.0, 320, 180, 24, True)
    music = MediaAsset("music", audio_path, MediaKind.AUDIO, 1.5, has_audio=True)
    project = Project("Integration", (
        Track("Video", TrackKind.VIDEO, (Clip("gameplay", 0, 2, 0),)),
        Track("Audio", TrackKind.AUDIO, (Clip("music", 0, 1.5, 0.25),)),
    ))
    output = tmp_path / "final.mp4"
    result = FFmpegExporter(ffmpeg, ffprobe).export(
        project, {"gameplay": video, "music": music},
        ExportSettings(output, width=320, height=180, fps=24, quality=28),
    )
    assert result.output == output
    assert result.file_size > 1024
    assert result.duration_seconds == pytest.approx(2.0)
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "stream=codec_type",
         "-of", "json", str(output)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    assert '"codec_type": "video"' in probe.stdout
    assert '"codec_type": "audio"' in probe.stdout

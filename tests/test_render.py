from pathlib import Path

import pytest

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.render.ffmpeg import ExportError, ExportSettings, FFmpegExporter


def test_export_settings_reject_odd_resolution(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="resolucao"):
        ExportSettings(tmp_path / "out.mp4", width=1919, height=1080)


def test_export_settings_validate_codec(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="codec"):
        ExportSettings(tmp_path / "out.mp4", video_codec="h265_magic")


def test_render_command_maps_video_and_uses_nvenc(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.touch()
    asset = MediaAsset("video", source, MediaKind.VIDEO, 10, 1920, 1080, 60)
    clip = Clip("video", 1, 6, 2)
    project = Project("Render", (Track("V1", TrackKind.VIDEO, (clip,)),))
    exporter = FFmpegExporter("ffmpeg", "ffprobe")
    settings = ExportSettings(tmp_path / "out.mp4")
    command = exporter.build_command(project, {"video": asset}, settings, "h264_nvenc")
    assert "-filter_complex" in command
    graph = command[command.index("-filter_complex") + 1]
    assert "trim=start=1.000000000:end=6.000000000" in graph
    assert "overlay=" in graph
    assert "h264_nvenc" in command


def test_render_command_places_audio_on_timeline(tmp_path: Path) -> None:
    video_path, audio_path = tmp_path / "v.mp4", tmp_path / "a.wav"
    video_path.touch()
    audio_path.touch()
    video = MediaAsset("v", video_path, MediaKind.VIDEO, 10)
    audio = MediaAsset("a", audio_path, MediaKind.AUDIO, 8)
    video_clip = Clip("v", 0, 5, 0)
    audio_clip = Clip("a", 1, 4, 2)
    project = Project("AV", (
        Track("Video", TrackKind.VIDEO, (video_clip,)),
        Track("Audio", TrackKind.AUDIO, (audio_clip,)),
    ))
    exporter = FFmpegExporter("ffmpeg", "ffprobe")
    command = exporter.build_command(
        project, {"v": video, "a": audio}, ExportSettings(tmp_path / "out.mp4"),
        "libx264",
    )
    graph = command[command.index("-filter_complex") + 1]
    assert "adelay=2000:all=1" in graph
    assert "amix=inputs=1" in graph
    assert "[aout]" in command


def test_render_rejects_empty_project(tmp_path: Path) -> None:
    exporter = FFmpegExporter("ffmpeg", "ffprobe")
    with pytest.raises(ExportError, match="vazio"):
        exporter.build_command(
            Project("Empty"), {}, ExportSettings(tmp_path / "out.mp4"), "libx264"
        )

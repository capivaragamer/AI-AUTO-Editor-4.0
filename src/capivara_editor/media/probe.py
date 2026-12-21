from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class ProbeError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class MediaInfo:
    path: Path
    duration_seconds: float
    width: int | None
    height: int | None
    fps: float | None
    video_codec: str | None
    audio_codec: str | None
    has_video: bool
    has_audio: bool


def _fraction(value: str | None) -> float | None:
    if not value or value in {"0/0", "N/A"}:
        return None
    try:
        numerator, denominator = value.split("/", 1)
        den = float(denominator)
        return float(numerator) / den if den else None
    except (ValueError, ZeroDivisionError):
        return None


class MediaProbe:
    def __init__(self, ffprobe: str = "ffprobe", timeout_seconds: float = 30.0) -> None:
        self.executable = shutil.which(ffprobe) or (ffprobe if Path(ffprobe).is_file() else None)
        self.timeout_seconds = timeout_seconds

    def inspect(self, path: Path) -> MediaInfo:
        path = Path(path).expanduser().resolve()
        if not path.is_file():
            raise ProbeError(f"arquivo nao encontrado: {path}")
        if not self.executable:
            raise ProbeError("ffprobe nao encontrado no PATH")
        command = [
            str(self.executable), "-v", "error", "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate",
            "-of", "json", str(path),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=self.timeout_seconds, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProbeError(f"ffprobe excedeu {self.timeout_seconds:g}s") from exc
        if result.returncode != 0:
            raise ProbeError(result.stderr.strip() or f"ffprobe saiu com codigo {result.returncode}")
        try:
            payload = json.loads(result.stdout)
            duration = float(payload.get("format", {}).get("duration", 0))
            streams = payload.get("streams", [])
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise ProbeError("resposta invalida do ffprobe") from exc
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        return MediaInfo(
            path=path, duration_seconds=max(0.0, duration),
            width=int(video["width"]) if video and video.get("width") else None,
            height=int(video["height"]) if video and video.get("height") else None,
            fps=_fraction(video.get("avg_frame_rate")) if video else None,
            video_codec=video.get("codec_name") if video else None,
            audio_codec=audio.get("codec_name") if audio else None,
            has_video=video is not None, has_audio=audio is not None,
        )

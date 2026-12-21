from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


class AudioExtractionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ExtractedAudio:
    path: Path
    temporary: bool

    def cleanup(self) -> None:
        if self.temporary:
            self.path.unlink(missing_ok=True)


class AudioExtractor:
    """Extracts a mono 16 kHz PCM WAV using FFmpeg, avoiding PyAV metadata decoding."""

    def __init__(self, ffmpeg: str | Path | None = None) -> None:
        self.ffmpeg = str(ffmpeg or shutil.which("ffmpeg") or "")
        if not self.ffmpeg:
            raise AudioExtractionError("FFmpeg nao encontrado no PATH")

    def extract(self, source: Path, output: Path | None = None) -> ExtractedAudio:
        source = Path(source).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"arquivo de audio/video nao encontrado: {source}")
        temporary = output is None
        if output is None:
            handle = tempfile.NamedTemporaryFile(prefix="capivara-audio-", suffix=".wav", delete=False)
            target = Path(handle.name)
            handle.close()
        else:
            target = Path(output).expanduser().resolve()
            target.parent.mkdir(parents=True, exist_ok=True)

        command = [
            self.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le", str(target),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=600, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            target.unlink(missing_ok=True)
            raise AudioExtractionError("extracao de audio excedeu 10 minutos") from exc
        if result.returncode != 0 or not target.is_file() or target.stat().st_size <= 44:
            target.unlink(missing_ok=True)
            message = result.stderr.strip() if result.stderr else "FFmpeg nao gerou WAV valido"
            raise AudioExtractionError(message[-2500:])
        return ExtractedAudio(target, temporary)

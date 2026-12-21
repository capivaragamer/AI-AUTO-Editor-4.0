from __future__ import annotations

from pathlib import Path

from capivara_editor.analysis.audio.extract import AudioExtractor
from capivara_editor.analysis.audio.whisper import (
    TranscriberSettings, TranscriptionResult, WhisperTranscriber,
)


class AudioAnalysisService:
    """End-to-end local audio path: FFmpeg PCM extraction, then Faster-Whisper."""

    def __init__(
        self,
        extractor: AudioExtractor | None = None,
        transcriber: WhisperTranscriber | None = None,
    ) -> None:
        self.extractor = extractor or AudioExtractor()
        self.transcriber = transcriber or WhisperTranscriber(TranscriberSettings())

    def analyze(self, media_path: Path, language: str | None = None) -> TranscriptionResult:
        extracted = self.extractor.extract(media_path)
        try:
            return self.transcriber.transcribe(extracted.path, language=language)
        finally:
            extracted.cleanup()

    def unload(self) -> None:
        self.transcriber.unload()

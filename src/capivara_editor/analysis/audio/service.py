from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from capivara_editor.analysis.audio.extract import AudioExtractor
from capivara_editor.analysis.audio.vad import SileroVAD, SpeechInterval
from capivara_editor.analysis.audio.whisper import (
    TranscriberSettings, TranscriptionResult, WhisperTranscriber,
)


@dataclass(frozen=True, slots=True)
class AudioAnalysisResult:
    transcription: TranscriptionResult
    speech_intervals: tuple[SpeechInterval, ...]


class AudioAnalysisService:
    """End-to-end local path: FFmpeg PCM extraction, Silero VAD, then Faster-Whisper."""

    def __init__(
        self,
        extractor: AudioExtractor | None = None,
        transcriber: WhisperTranscriber | None = None,
        vad: SileroVAD | None = None,
    ) -> None:
        self.extractor = extractor or AudioExtractor()
        self.transcriber = transcriber or WhisperTranscriber(TranscriberSettings())
        self.vad = vad or SileroVAD()

    def analyze(self, media_path: Path, language: str | None = None) -> AudioAnalysisResult:
        extracted = self.extractor.extract(media_path)
        try:
            speech_intervals = self.vad.detect(extracted.path)
            transcription = self.transcriber.transcribe(extracted.path, language=language)
            return AudioAnalysisResult(transcription, speech_intervals)
        finally:
            extracted.cleanup()

    def unload(self) -> None:
        self.transcriber.unload()
        self.vad.unload()

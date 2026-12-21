from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from capivara_editor.analysis.audio.beats import BEATsAudioClassifier
from capivara_editor.analysis.event_scoring import Evidence
from capivara_editor.analysis.audio.extract import AudioExtractor
from capivara_editor.analysis.audio.vad import SileroVAD, SpeechInterval
from capivara_editor.analysis.audio.whisper import (
    TranscriberSettings, TranscriptionResult, WhisperTranscriber,
)


@dataclass(frozen=True, slots=True)
class AudioAnalysisResult:
    transcription: TranscriptionResult
    speech_intervals: tuple[SpeechInterval, ...]
    event_evidence: tuple[Evidence, ...]


class AudioAnalysisService:
    """End-to-end local path: FFmpeg PCM extraction, Silero VAD, then Faster-Whisper."""

    def __init__(
        self,
        extractor: AudioExtractor | None = None,
        transcriber: WhisperTranscriber | None = None,
        vad: SileroVAD | None = None,
        beats: BEATsAudioClassifier | None = None,
    ) -> None:
        self.extractor = extractor or AudioExtractor()
        self.transcriber = transcriber or WhisperTranscriber(TranscriberSettings())
        self.vad = vad or SileroVAD()
        self.beats = beats

    def analyze(self, media_path: Path, language: str | None = None) -> AudioAnalysisResult:
        extracted = self.extractor.extract(media_path)
        try:
            speech_intervals = self.vad.detect(extracted.path)
            transcription = self.transcriber.transcribe(extracted.path, language=language)
            event_evidence = self.beats.to_evidence(extracted.path) if self.beats else ()
            return AudioAnalysisResult(transcription, speech_intervals, event_evidence)
        finally:
            extracted.cleanup()

    def unload(self) -> None:
        self.transcriber.unload()
        self.vad.unload()
        if self.beats is not None:
            self.beats.unload()

from pathlib import Path

import pytest

from capivara_editor.analysis.event_scoring import Evidence, EvidenceTag
from capivara_editor.analysis.orchestrator import AnalysisConfig, AnalysisOrchestrator


class FakeExtractor:
    def extract(self, source):
        from capivara_editor.analysis.audio.extract import ExtractedAudio
        path = source.with_suffix(".wav")
        path.write_bytes(b"RIFF" + b"x" * 100)
        return ExtractedAudio(path, True)


class FakeVAD:
    def detect(self, path):
        return ()

    def unload(self):
        pass


class FakeWhisper:
    def transcribe(self, path, language=None):
        return {"segments": ()}

    def unload(self):
        pass


class FakeBEATs:
    load_warning = None

    def to_evidence(self, path):
        return (Evidence(EvidenceTag.GUNFIRE_AUDIO, 0.99, 4.0, "beats:test"),)

    def unload(self):
        pass


def test_orchestrator_serializes_audio_adapters_and_builds_editable_draft(tmp_path, monkeypatch):
    source = tmp_path / "gameplay.mp4"
    source.write_bytes(b"video")
    checkpoint = tmp_path / "beats.pt"
    checkpoint.write_bytes(b"weights")
    config = AnalysisConfig(
        enable_audio=True, enable_vision=False, beats_checkpoint=checkpoint,
        target_duration_seconds=20, context_ratio=0,
    )
    orchestrator = AnalysisOrchestrator(
        tmp_path / "history.sqlite3", config=config,
        audio_extractor=FakeExtractor(), vad=FakeVAD(),
        transcriber=FakeWhisper(), beats=FakeBEATs(),
    )
    report = orchestrator.analyze("asset", source, 60)
    assert report.evidence[0].tag is EvidenceTag.GUNFIRE_AUDIO
    assert report.models_used == ("Silero VAD", "Faster-Whisper (medium)", "BEATs AudioSet")
    # A single acoustic class is deliberately insufficient to fabricate combat.
    assert report.events == ()
    assert report.draft.segments == ()


def test_orchestrator_reports_missing_optional_models_without_fake_events(tmp_path):
    source = tmp_path / "gameplay.mp4"
    source.write_bytes(b"video")
    orchestrator = AnalysisOrchestrator(
        tmp_path / "history.sqlite3",
        AnalysisConfig(enable_audio=False, enable_vision=True, yolo_weights=tmp_path / "missing.pt"),
    )
    report = orchestrator.analyze("asset", source, 30)
    assert any("YOLO nao instalado" in warning for warning in report.warnings)
    assert report.evidence == ()
    assert report.events == ()


def test_orchestrator_cancel_is_cooperative(tmp_path):
    source = tmp_path / "gameplay.mp4"
    source.write_bytes(b"video")
    orchestrator = AnalysisOrchestrator(
        tmp_path / "history.sqlite3",
        AnalysisConfig(enable_audio=False, enable_vision=False),
    )
    # Cancellation is checked before any model or media work starts.
    orchestrator.cancel()
    from capivara_editor.analysis.orchestrator import AnalysisCancelled
    with pytest.raises(AnalysisCancelled):
        orchestrator.analyze("asset", source, 30)

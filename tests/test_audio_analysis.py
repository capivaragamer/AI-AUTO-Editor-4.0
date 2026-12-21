from pathlib import Path
import sys
import types

import pytest

from capivara_editor.analysis.audio.extract import AudioExtractionError, AudioExtractor
from capivara_editor.analysis.audio.whisper import (
    TranscriberSettings, TranscriptionError, WhisperTranscriber,
)


def test_audio_extractor_uses_pcm_mono_16khz_command(tmp_path, monkeypatch) -> None:
    source = tmp_path / "gameplay.mp4"
    source.write_bytes(b"source")
    captured = {}

    class Result:
        returncode = 0
        stderr = ""

    def fake_run(command, **kwargs):
        captured["command"] = command
        Path(command[-1]).write_bytes(b"RIFF" + b"x" * 100)
        return Result()

    monkeypatch.setattr("capivara_editor.analysis.audio.extract.shutil.which", lambda _: "ffmpeg")
    monkeypatch.setattr("capivara_editor.analysis.audio.extract.subprocess.run", fake_run)
    extracted = AudioExtractor().extract(source)
    command = captured["command"]
    assert command[command.index("-ac") + 1] == "1"
    assert command[command.index("-ar") + 1] == "16000"
    assert command[command.index("-c:a") + 1] == "pcm_s16le"
    assert extracted.path.suffix == ".wav"
    extracted.cleanup()
    assert not extracted.path.exists()


def test_audio_extractor_rejects_missing_audio_stream(tmp_path, monkeypatch) -> None:
    source = tmp_path / "video.mp4"
    source.write_bytes(b"source")

    class Result:
        returncode = 1
        stderr = "Stream map matches no streams"

    monkeypatch.setattr("capivara_editor.analysis.audio.extract.shutil.which", lambda _: "ffmpeg")
    monkeypatch.setattr("capivara_editor.analysis.audio.extract.subprocess.run", lambda *a, **k: Result())
    with pytest.raises(AudioExtractionError, match="Stream map"):
        AudioExtractor().extract(source)


def test_whisper_transcriber_loads_lazily_and_returns_word_timestamps(tmp_path, monkeypatch) -> None:
    audio = tmp_path / "voice.wav"
    audio.write_bytes(b"audio")
    calls = {}

    class Word:
        start, end, word, probability = 0.1, 0.4, " hello", 0.98

    class Segment:
        start, end, text = 0.0, 0.8, "hello"
        avg_logprob, no_speech_prob = -0.1, 0.01
        words = [Word()]

    class Info:
        language = "en"
        language_probability = 0.99

    class FakeModel:
        def __init__(self, model_size, **kwargs):
            calls["model_size"] = model_size
            calls["kwargs"] = kwargs

        def transcribe(self, path, **kwargs):
            calls["transcribe"] = kwargs
            return iter([Segment()]), Info()

    fake_module = types.ModuleType("faster_whisper")
    fake_module.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_module)
    monkeypatch.setattr(WhisperTranscriber, "_cuda_available", staticmethod(lambda: False))
    transcriber = WhisperTranscriber(TranscriberSettings(download_root=tmp_path / "models"))
    assert not transcriber.loaded
    result = transcriber.transcribe(audio)
    assert result.language == "en"
    assert result.segments[0].words[0].text == " hello"
    assert result.device_used == "cpu"
    assert calls["kwargs"]["compute_type"] == "int8"
    assert calls["transcribe"]["vad_filter"] is True
    transcriber.unload()
    assert not transcriber.loaded


def test_whisper_rejects_missing_audio_file(tmp_path) -> None:
    transcriber = WhisperTranscriber(TranscriberSettings(download_root=tmp_path / "models"))
    with pytest.raises(FileNotFoundError, match="nao encontrado"):
        transcriber.transcribe(tmp_path / "missing.wav")

def test_audio_analysis_service_always_cleans_temporary_wav(tmp_path) -> None:
    from capivara_editor.analysis.audio.extract import ExtractedAudio
    from capivara_editor.analysis.audio.service import AudioAnalysisService

    wav = tmp_path / "temporary.wav"
    wav.write_bytes(b"audio")

    class FakeExtractor:
        def extract(self, media_path):
            return ExtractedAudio(wav, True)

    class FakeTranscriber:
        def __init__(self):
            self.path = None
        def transcribe(self, path, language=None):
            self.path = path
            return "transcribed"
        def unload(self):
            pass

    class FakeVAD:
        def detect(self, path):
            return ("speech-window",)
        def unload(self):
            pass

    class FakeBEATs:
        def to_evidence(self, path):
            return ("gunfire-evidence",)
        def unload(self):
            pass

    transcriber = FakeTranscriber()
    service = AudioAnalysisService(FakeExtractor(), transcriber, FakeVAD(), FakeBEATs())
    result = service.analyze(tmp_path / "input.mp4")
    assert result.transcription == "transcribed"
    assert result.speech_intervals == ("speech-window",)
    assert result.event_evidence == ("gunfire-evidence",)
    assert transcriber.path == wav
    assert not wav.exists()

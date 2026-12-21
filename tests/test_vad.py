from pathlib import Path
import sys
import types

import pytest

from capivara_editor.analysis.audio.vad import SileroVAD, VADError, VADSettings


def test_vad_settings_reject_invalid_threshold() -> None:
    with pytest.raises(ValueError, match="threshold"):
        VADSettings(threshold=0.99)


def test_silero_vad_loads_lazily_and_returns_speech_intervals(tmp_path, monkeypatch) -> None:
    audio = tmp_path / "speech.wav"
    audio.write_bytes(b"audio")
    calls = {}

    class FakeTensor:
        ndim = 1
        shape = (16000,)
        def float(self):
            return self
        def cpu(self):
            return self
        def squeeze(self, dim):
            return self
        def mean(self, dim, keepdim):
            return self

    class FakeAudio:
        functional = types.SimpleNamespace(resample=lambda waveform, old, new: waveform)
        @staticmethod
        def load(path):
            return FakeTensor(), 16000

    class FakeModel:
        def eval(self):
            return self

    def load_model(onnx=False):
        calls["onnx"] = onnx
        return FakeModel()

    def get_timestamps(waveform, model, **kwargs):
        calls["kwargs"] = kwargs
        return [{"start": 0.25, "end": 1.75}]

    fake_torch = types.ModuleType("torch")
    fake_silero = types.ModuleType("silero_vad")
    fake_silero.load_silero_vad = load_model
    fake_silero.get_speech_timestamps = get_timestamps
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "torchaudio", FakeAudio)
    monkeypatch.setitem(sys.modules, "silero_vad", fake_silero)

    vad = SileroVAD()
    assert not vad.loaded
    intervals = vad.detect(audio)
    assert intervals[0].start == 0.25
    assert intervals[0].end == 1.75
    assert calls["onnx"] is False
    assert calls["kwargs"]["sampling_rate"] == 16000
    vad.unload()
    assert not vad.loaded


def test_vad_rejects_missing_audio_file(tmp_path) -> None:
    vad = SileroVAD()
    with pytest.raises(FileNotFoundError, match="nao encontrado"):
        vad.detect(tmp_path / "missing.wav")

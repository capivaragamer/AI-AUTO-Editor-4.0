from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class VADError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SpeechInterval:
    start: float
    end: float

    def __post_init__(self) -> None:
        if self.start < 0 or self.end <= self.start:
            raise ValueError("intervalo de fala invalido")


@dataclass(frozen=True, slots=True)
class VADSettings:
    sample_rate: int = 16000
    threshold: float = 0.5
    min_speech_ms: int = 250
    min_silence_ms: int = 150
    speech_pad_ms: int = 80

    def __post_init__(self) -> None:
        if self.sample_rate != 16000:
            raise ValueError("Silero VAD deste pipeline usa 16000 Hz")
        if not 0.1 <= self.threshold <= 0.9:
            raise ValueError("threshold deve ficar entre 0.1 e 0.9")
        if self.min_speech_ms < 1 or self.min_silence_ms < 0 or self.speech_pad_ms < 0:
            raise ValueError("duracoes VAD invalidas")


class SileroVAD:
    """Local Silero voice-activity detection for separating speech from non-speech audio."""

    def __init__(self, settings: VADSettings | None = None) -> None:
        self.settings = settings or VADSettings()
        self._model: Any = None
        self._torch: Any = None
        self._torchaudio: Any = None
        self._get_speech_timestamps = None

    def load(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            import torchaudio
            from silero_vad import get_speech_timestamps, load_silero_vad
        except ImportError as exc:
            raise VADError(
                "Silero VAD nao instalado. Instale com: pip install -e .[ai]"
            ) from exc
        try:
            self._model = load_silero_vad(onnx=False)
            self._model.eval()
            self._torch = torch
            self._torchaudio = torchaudio
            self._get_speech_timestamps = get_speech_timestamps
        except Exception as exc:
            self._model = None
            raise VADError(f"falha ao carregar Silero VAD: {exc}") from exc

    def detect(self, audio_path: Path) -> tuple[SpeechInterval, ...]:
        path = Path(audio_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"audio nao encontrado: {path}")
        self.load()
        try:
            waveform, sample_rate = self._torchaudio.load(str(path))
            if waveform.ndim == 2 and waveform.shape[0] > 1:
                waveform = waveform.mean(dim=0, keepdim=True)
            if sample_rate != self.settings.sample_rate:
                waveform = self._torchaudio.functional.resample(
                    waveform, sample_rate, self.settings.sample_rate,
                )
            waveform = waveform.squeeze(0).float().cpu()
            timestamps = self._get_speech_timestamps(
                waveform, self._model, sampling_rate=self.settings.sample_rate,
                threshold=self.settings.threshold,
                min_speech_duration_ms=self.settings.min_speech_ms,
                min_silence_duration_ms=self.settings.min_silence_ms,
                speech_pad_ms=self.settings.speech_pad_ms,
                return_seconds=True,
            )
            return tuple(
                SpeechInterval(float(item["start"]), float(item["end"]))
                for item in timestamps
            )
        except Exception as exc:
            raise VADError(f"falha ao detectar fala: {exc}") from exc

    def unload(self) -> None:
        self._model = None
        self._torch = None
        self._torchaudio = None
        self._get_speech_timestamps = None
        gc.collect()

    @property
    def loaded(self) -> bool:
        return self._model is not None

"""Silero VAD local para segmentar fala quando Whisper não está disponível."""
from __future__ import annotations

import gc
import logging
from pathlib import Path

import numpy as np

from analysis.signals_audio import SR, load_wav16k
from analysis.speech import SpeechSegment
from app.tasks import CancelToken

log = logging.getLogger("aae.vad")


class SileroVADBackend:
    def __init__(self, device: str = "cpu", threshold: float = 0.5) -> None:
        self.device = device
        self.threshold = max(0.05, min(0.95, float(threshold)))
        self._torch = None
        self._model = None

    def available(self) -> tuple[bool, str]:
        try:
            import torch  # noqa: F401
            from silero_vad import get_speech_timestamps, load_silero_vad  # noqa: F401
            return True, "Silero VAD disponível."
        except Exception as exc:  # noqa: BLE001
            return False, f"Silero VAD não instalado: {exc}"

    def _load(self) -> None:
        if self._model is not None:
            return
        import torch
        from silero_vad import load_silero_vad
        self._torch = torch
        self._model = load_silero_vad(onnx=False).to(self.device).eval()

    def unload(self) -> None:
        model, self._model = self._model, None
        if model is not None:
            del model
        self._torch = None
        gc.collect()

    @staticmethod
    def to_segments(timestamps: list[dict], duration: float) -> list[SpeechSegment]:
        raw = []
        for item in timestamps:
            try:
                start = max(0.0, float(item["start"]))
                end = min(duration, float(item["end"]))
            except (KeyError, TypeError, ValueError):
                continue
            if end - start >= 0.12:
                raw.append((start, end))
        raw.sort()
        merged: list[list[float]] = []
        for start, end in raw:
            if merged and start - merged[-1][1] <= 0.12:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        return [SpeechSegment(start, end, "", [], 0.0, 0.0) for start, end in merged]

    def detect(self, wav_path: Path, duration: float, token: CancelToken | None = None) -> list[SpeechSegment]:
        ok, reason = self.available()
        if not ok:
            raise RuntimeError(reason)
        if token:
            token.check()
        self._load()
        from silero_vad import get_speech_timestamps
        audio = load_wav16k(Path(wav_path))
        tensor = self._torch.from_numpy(np.asarray(audio, dtype=np.float32))
        timestamps = get_speech_timestamps(
            tensor, self._model, threshold=self.threshold, sampling_rate=SR,
            min_speech_duration_ms=180, min_silence_duration_ms=180,
            speech_pad_ms=120, return_seconds=True,
        )
        if token:
            token.check()
        return self.to_segments(timestamps, duration)

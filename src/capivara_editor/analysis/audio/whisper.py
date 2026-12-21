from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class TranscriptionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TranscriberSettings:
    model_size: str = "medium"
    device: str = "auto"
    device_index: int = 0
    compute_type: str = "int8_float16"
    cpu_compute_type: str = "int8"
    download_root: Path = Path("models/whisper")
    beam_size: int = 5
    vad_filter: bool = True
    word_timestamps: bool = True

    def __post_init__(self) -> None:
        if self.model_size not in {"small", "medium", "large-v3", "large-v3-turbo"}:
            raise ValueError("modelo Whisper nao permitido nesta configuracao")
        if self.device not in {"auto", "cuda", "cpu"}:
            raise ValueError("device deve ser auto, cuda ou cpu")
        if self.device_index < 0 or self.beam_size < 1:
            raise ValueError("device_index e beam_size invalidos")


@dataclass(frozen=True, slots=True)
class TranscriptWord:
    start: float
    end: float
    text: str
    probability: float | None


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    start: float
    end: float
    text: str
    avg_logprob: float | None
    no_speech_probability: float | None
    words: tuple[TranscriptWord, ...]


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    language: str | None
    language_probability: float | None
    segments: tuple[TranscriptSegment, ...]
    device_used: str
    compute_type_used: str


class WhisperTranscriber:
    """Lazy Faster-Whisper adapter with CUDA-first loading and explicit CPU fallback."""

    def __init__(self, settings: TranscriberSettings | None = None) -> None:
        self.settings = settings or TranscriberSettings()
        self.settings.download_root.mkdir(parents=True, exist_ok=True)
        self._model = None
        self.device_used: str | None = None
        self.compute_type_used: str | None = None
        self.load_warning: str | None = None

    @staticmethod
    def _cuda_available() -> bool:
        try:
            import ctranslate2
            return ctranslate2.get_cuda_device_count() > 0
        except Exception:
            return False

    def load(self) -> None:
        if self._model is not None:
            return
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise TranscriptionError(
                "Faster-Whisper nao instalado. Instale com: pip install -e .[ai]"
            ) from exc

        if self.settings.device == "cuda":
            choices = [("cuda", self.settings.compute_type)]
        elif self.settings.device == "cpu":
            choices = [("cpu", self.settings.cpu_compute_type)]
        elif self._cuda_available():
            choices = [
                ("cuda", self.settings.compute_type),
                ("cpu", self.settings.cpu_compute_type),
            ]
        else:
            choices = [("cpu", self.settings.cpu_compute_type)]

        last_error: Exception | None = None
        for device, compute_type in choices:
            try:
                self._model = WhisperModel(
                    self.settings.model_size,
                    device=device,
                    device_index=self.settings.device_index if device == "cuda" else 0,
                    compute_type=compute_type,
                    download_root=str(self.settings.download_root),
                )
                self.device_used = device
                self.compute_type_used = compute_type
                if device == "cpu" and self.settings.device == "auto" and self._cuda_available():
                    self.load_warning = "CUDA indisponivel para este modelo; usando CPU int8."
                return
            except Exception as exc:
                last_error = exc
                self._model = None
                if device == "cuda":
                    self.load_warning = f"Falha ao carregar na GPU; fallback CPU: {exc}"
        raise TranscriptionError(f"nao foi possivel carregar Whisper: {last_error}") from last_error

    def transcribe(
        self, audio_path: Path, language: str | None = None,
    ) -> TranscriptionResult:
        path = Path(audio_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"audio nao encontrado: {path}")
        self.load()
        try:
            segments_iter, info = self._model.transcribe(
                str(path),
                language=language,
                beam_size=self.settings.beam_size,
                vad_filter=self.settings.vad_filter,
                word_timestamps=self.settings.word_timestamps,
                condition_on_previous_text=False,
            )
            segments: list[TranscriptSegment] = []
            for segment in segments_iter:
                words = tuple(
                    TranscriptWord(
                        start=float(word.start), end=float(word.end),
                        text=str(word.word),
                        probability=float(word.probability) if word.probability is not None else None,
                    )
                    for word in (segment.words or ())
                )
                segments.append(TranscriptSegment(
                    start=float(segment.start), end=float(segment.end),
                    text=str(segment.text).strip(),
                    avg_logprob=(
                        float(segment.avg_logprob)
                        if segment.avg_logprob is not None else None
                    ),
                    no_speech_probability=(
                        float(segment.no_speech_prob)
                        if segment.no_speech_prob is not None else None
                    ),
                    words=words,
                ))
            return TranscriptionResult(
                language=getattr(info, "language", None),
                language_probability=(
                    float(info.language_probability)
                    if getattr(info, "language_probability", None) is not None else None
                ),
                segments=tuple(segments),
                device_used=self.device_used or "unknown",
                compute_type_used=self.compute_type_used or "unknown",
            )
        except Exception as exc:
            raise TranscriptionError(f"falha na transcricao: {exc}") from exc

    def unload(self) -> None:
        self._model = None
        gc.collect()
        self.device_used = None
        self.compute_type_used = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

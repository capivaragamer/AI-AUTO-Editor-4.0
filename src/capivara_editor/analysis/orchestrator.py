from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from capivara_editor.analysis.audio.beats import BEATsAudioClassifier, BEATsSettings
from capivara_editor.analysis.audio.extract import AudioExtractionError, AudioExtractor
from capivara_editor.analysis.audio.vad import SileroVAD, VADSettings
from capivara_editor.analysis.audio.whisper import TranscriberSettings, WhisperTranscriber
from capivara_editor.analysis.event_scoring import Evidence, EvidenceTag, EventCandidate, EventScorer
from capivara_editor.analysis.montage import MontageDraft, MontageSettings
from capivara_editor.analysis.montage_service import MontageService
from capivara_editor.analysis.vision.yolo import YOLODetector, YOLOSettings


class AnalysisCancelled(RuntimeError):
    """Raised when the user cancels an analysis job."""


@dataclass(frozen=True, slots=True)
class AnalysisConfig:
    frame_interval_seconds: float = 1.5
    max_frames: int = 2400
    target_duration_seconds: float = 300.0
    context_ratio: float = 0.12
    language: str | None = None
    enable_audio: bool = True
    enable_vision: bool = True
    beats_checkpoint: Path = Path("models/audio/BEATs_iter3_plus_AS2M_finetuned_on_AS2M_cpt1.pt")
    whisper_model: str = "medium"
    yolo_weights: Path = Path("models/vision/yolo11s.pt")

    def __post_init__(self) -> None:
        if self.frame_interval_seconds <= 0 or self.max_frames < 1:
            raise ValueError("configuracao de amostragem invalida")
        if self.target_duration_seconds <= 0 or not 0 <= self.context_ratio < 0.5:
            raise ValueError("duracao/contexto da montagem invalido")


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    asset_id: str
    source_path: Path
    duration_seconds: float
    evidence: tuple[Evidence, ...]
    events: tuple[EventCandidate, ...]
    draft: MontageDraft
    transcript: object | None
    speech_intervals: tuple[object, ...]
    warnings: tuple[str, ...]
    models_used: tuple[str, ...]


class AnalysisOrchestrator:
    """Serial local multimodal pipeline with cancellation and conservative evidence fusion.

    Heavy GPU models are loaded and unloaded one at a time. Missing optional model weights
    are reported as warnings; they never trigger an implicit cloud call or fake evidence.
    """

    def __init__(
        self,
        history_database: Path,
        config: AnalysisConfig | None = None,
        audio_extractor: AudioExtractor | None = None,
        vad: SileroVAD | None = None,
        transcriber: WhisperTranscriber | None = None,
        beats: BEATsAudioClassifier | None = None,
        vision: YOLODetector | None = None,
        scorer: EventScorer | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.config = config or AnalysisConfig()
        self.audio_extractor = audio_extractor
        self.vad = vad
        self.transcriber = transcriber
        self.beats = beats
        self.vision = vision
        self.scorer = scorer or EventScorer()
        self.montage = MontageService(history_database)
        self._cancel = cancel_event or threading.Event()
        self._running = False

    def cancel(self) -> None:
        self._cancel.set()

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise AnalysisCancelled("analise cancelada pelo usuario")

    @staticmethod
    def _unload(component) -> None:
        if component is not None:
            unload = getattr(component, "unload", None)
            if callable(unload):
                unload()

    def _analyze_audio(
        self, source: Path, warnings: list[str], models: list[str],
        progress: Callable[[str], None],
    ) -> tuple[list[Evidence], object | None, tuple[object, ...]]:
        evidence: list[Evidence] = []
        transcript = None
        speech = ()
        try:
            extractor = self.audio_extractor or AudioExtractor()
            extracted = extractor.extract(source)
        except AudioExtractionError as exc:
            warnings.append(f"Audio ignorado: {exc}")
            return evidence, transcript, speech
        try:
            self._check_cancel()
            vad = self.vad or SileroVAD(VADSettings())
            try:
                progress("Detectando fala com Silero VAD…")
                speech = vad.detect(extracted.path)
                models.append("Silero VAD")
            except Exception as exc:
                warnings.append(f"Silero VAD indisponivel: {exc}")
            finally:
                self._unload(vad)

            self._check_cancel()
            transcriber = self.transcriber or WhisperTranscriber(
                TranscriberSettings(model_size=self.config.whisper_model)
            )
            try:
                progress("Transcrevendo audio com Faster-Whisper…")
                transcript = transcriber.transcribe(extracted.path, language=self.config.language)
                models.append(f"Faster-Whisper ({self.config.whisper_model})")
            except Exception as exc:
                warnings.append(f"Faster-Whisper indisponivel: {exc}")
            finally:
                self._unload(transcriber)

            self._check_cancel()
            beats_path = Path(self.config.beats_checkpoint)
            if beats_path.is_file():
                beats = self.beats or BEATsAudioClassifier(BEATsSettings(checkpoint=beats_path))
                try:
                    progress("Classificando eventos sonoros com BEATs…")
                    evidence.extend(beats.to_evidence(extracted.path))
                    models.append("BEATs AudioSet")
                    if beats.load_warning:
                        warnings.append(beats.load_warning)
                except Exception as exc:
                    warnings.append(f"BEATs indisponivel: {exc}")
                finally:
                    self._unload(beats)
            else:
                warnings.append(f"BEATs nao instalado: {beats_path}")
        finally:
            extracted.cleanup()
        return evidence, transcript, tuple(speech)

    def _analyze_video(
        self, source: Path, duration: float, warnings: list[str], models: list[str],
        progress: Callable[[str], None],
    ) -> list[Evidence]:
        weights = Path(self.config.yolo_weights)
        if not weights.is_file():
            warnings.append(f"YOLO nao instalado: {weights}")
            return []
        try:
            import cv2
        except ImportError as exc:
            warnings.append(f"OpenCV indisponivel para amostragem: {exc}")
            return []
        detector = self.vision or YOLODetector(YOLOSettings(weights=weights, image_size=640))
        capture = cv2.VideoCapture(str(source))
        if not capture.isOpened():
            warnings.append("OpenCV nao conseguiu abrir o video para analise visual.")
            return []
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0)
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if fps <= 0 or frame_count <= 0:
            capture.release()
            warnings.append("Video sem metadados de FPS/frames validos; analise visual ignorada.")
            return []
        duration = min(duration, frame_count / fps)
        interval = max(self.config.frame_interval_seconds, duration / self.config.max_frames)
        evidence: list[Evidence] = []
        aircraft_tracks: dict[int, tuple[float, float]] = {}
        sampled = 0
        try:
            progress("Analisando frames com YOLO…")
            detector.load()
            models.append("YOLO11")
            if detector.load_warning:
                warnings.append(detector.load_warning)
            timestamp = 0.0
            while timestamp < duration and sampled < self.config.max_frames:
                self._check_cancel()
                capture.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000)
                ok, frame = capture.read()
                if not ok:
                    break
                detections = detector.track(frame, timestamp)
                sampled += 1
                for item in detections:
                    name = item.class_name.casefold()
                    if name in {"airplane", "aircraft", "helicopter"}:
                        evidence.append(Evidence(
                            EvidenceTag.AIRCRAFT_VISUAL,
                            min(0.95, item.confidence), timestamp, "yolo11",
                        ))
                        if item.track_id is not None:
                            center_y = (item.y1 + item.y2) / 2
                            previous = aircraft_tracks.get(item.track_id)
                            if previous is not None:
                                old_time, old_y = previous
                                delta = timestamp - old_time
                                # Screen-space movement alone is weak evidence, never a crash/kill.
                                if 0.1 < delta <= 5 and center_y - old_y > 0.18 * frame.shape[0]:
                                    evidence.append(Evidence(
                                        EvidenceTag.RAPID_DESCENT,
                                        min(0.65, item.confidence * 0.65),
                                        timestamp, "yolo11-track",
                                    ))
                            aircraft_tracks[item.track_id] = (timestamp, center_y)
                    elif name in {"car", "truck", "bus", "motorcycle"}:
                        # Presence alone is not collision evidence; do not promote it to an event.
                        continue
                timestamp += interval
            if sampled == 0:
                warnings.append("Nenhum frame foi amostrado.")
        except Exception as exc:
            warnings.append(f"Analise visual interrompida: {exc}")
        finally:
            capture.release()
            self._unload(detector)
        return evidence

    def analyze(
        self, asset_id: str, source: Path, duration_seconds: float,
        on_progress: Callable[[str], None] | None = None,
        settings: MontageSettings | None = None,
    ) -> AnalysisReport:
        if self._running:
            raise RuntimeError("este orquestrador ja possui uma analise em andamento")
        if not asset_id.strip() or duration_seconds <= 0:
            raise ValueError("asset_id/duracao invalidos")
        source = Path(source).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        self._running = True
        progress = on_progress or (lambda _message: None)
        warnings: list[str] = []
        models: list[str] = []
        evidence: list[Evidence] = []
        transcript = None
        speech = ()
        try:
            if self.config.enable_audio:
                audio_evidence, transcript, speech = self._analyze_audio(
                    source, warnings, models, progress,
                )
                evidence.extend(audio_evidence)
            self._check_cancel()
            if self.config.enable_vision:
                evidence.extend(self._analyze_video(
                    source, duration_seconds, warnings, models, progress,
                ))
            self._check_cancel()
            events = self.scorer.score(evidence)
            progress("Criando montagem editavel e consultando historico anti-repeticao…")
            montage_settings = settings or MontageSettings(
                target_duration_seconds=self.config.target_duration_seconds,
                context_ratio=self.config.context_ratio,
            )
            draft = self.montage.create_draft(
                asset_id, duration_seconds, evidence, montage_settings,
            )
            return AnalysisReport(
                asset_id, source, duration_seconds, tuple(evidence), events, draft,
                transcript, tuple(speech), tuple(warnings), tuple(dict.fromkeys(models)),
            )
        finally:
            self._running = False
            for component in (self.vad, self.transcriber, self.beats, self.vision):
                self._unload(component)

from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class VisionModelError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class YOLOSettings:
    weights: Path = Path("models/vision/yolo11s.pt")
    device: str = "auto"
    confidence: float = 0.25
    image_size: int = 960
    max_detections: int = 300
    minimum_free_vram_mb: int = 1200
    tracker: str = "bytetrack.yaml"

    def __post_init__(self) -> None:
        if self.device not in {"auto", "cuda", "cpu"}:
            raise ValueError("device deve ser auto, cuda ou cpu")
        if not 0 < self.confidence < 1:
            raise ValueError("confidence deve ficar entre 0 e 1")
        if self.image_size < 320 or self.image_size > 1536:
            raise ValueError("image_size deve ficar entre 320 e 1536")
        if self.max_detections < 1 or self.minimum_free_vram_mb < 0:
            raise ValueError("limites de deteccao/VRAM invalidos")


@dataclass(frozen=True, slots=True)
class ObjectDetection:
    timestamp: float
    class_id: int
    class_name: str
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float
    track_id: int | None = None


class YOLODetector:
    """Lazy Ultralytics YOLO11 object detector with optional persistent ByteTrack."""

    def __init__(self, settings: YOLOSettings | None = None) -> None:
        self.settings = settings or YOLOSettings()
        self._model: Any = None
        self._torch: Any = None
        self.device_used: str | None = None
        self.load_warning: str | None = None

    def load(self) -> None:
        if self._model is not None:
            return
        weights = Path(self.settings.weights).expanduser()
        if not weights.is_file():
            raise VisionModelError(
                f"pesos YOLO nao encontrados: {weights}. Baixe yolo11s.pt para a pasta de modelos."
            )
        try:
            import torch
            from ultralytics import YOLO
        except ImportError as exc:
            raise VisionModelError(
                "Ultralytics/PyTorch nao instalados. Instale com: pip install -e .[ai]"
            ) from exc

        cuda_available = bool(torch.cuda.is_available())
        if self.settings.device == "cuda" and not cuda_available:
            raise VisionModelError("CUDA foi solicitada, mas PyTorch nao detectou GPU NVIDIA.")
        device = (
            "cuda:0" if self.settings.device == "cuda"
            or (self.settings.device == "auto" and cuda_available)
            else "cpu"
        )
        if device.startswith("cuda"):
            try:
                free_bytes, _ = torch.cuda.mem_get_info(0)
                free_mb = int(free_bytes / (1024 * 1024))
            except Exception as exc:
                if self.settings.device == "cuda":
                    raise VisionModelError(f"nao foi possivel consultar VRAM: {exc}") from exc
                free_mb = 0
                self.load_warning = f"VRAM indisponivel; usando CPU: {exc}"
            if free_mb < self.settings.minimum_free_vram_mb:
                message = (
                    f"VRAM livre insuficiente: {free_mb} MB; "
                    f"necessario pelo menos {self.settings.minimum_free_vram_mb} MB."
                )
                if self.settings.device == "cuda":
                    raise VisionModelError(message)
                self.load_warning = message + " Fallback para CPU."
                device = "cpu"
        try:
            model = YOLO(str(weights))
            model.to(device)
        except Exception as exc:
            if device.startswith("cuda") and self.settings.device == "auto":
                self.load_warning = f"Falha ao carregar na GPU; fallback CPU: {exc}"
                try:
                    model = YOLO(str(weights))
                    model.to("cpu")
                    device = "cpu"
                except Exception as cpu_exc:
                    raise VisionModelError(
                        f"falha ao carregar YOLO na GPU e CPU: {cpu_exc}"
                    ) from cpu_exc
            else:
                raise VisionModelError(f"falha ao carregar YOLO: {exc}") from exc
        self._torch = torch
        self._model = model
        self.device_used = device

    def _run(self, frame, timestamp: float, tracking: bool) -> tuple[ObjectDetection, ...]:
        if timestamp < 0:
            raise ValueError("timestamp nao pode ser negativo")
        if frame is None or not hasattr(frame, "shape") or len(frame.shape) < 2:
            raise ValueError("frame invalido")
        self.load()
        options = dict(
            source=frame, conf=self.settings.confidence,
            imgsz=self.settings.image_size, max_det=self.settings.max_detections,
            device=self.device_used, verbose=False,
        )
        if tracking:
            options.update(persist=True, tracker=self.settings.tracker)
            results = self._model.track(**options)
        else:
            results = self._model.predict(**options)
        if not results:
            return ()
        result = results[0]
        boxes = getattr(result, "boxes", None)
        if boxes is None or len(boxes) == 0:
            return ()
        coordinates = boxes.xyxy.cpu().tolist()
        confidences = boxes.conf.cpu().tolist()
        classes = boxes.cls.cpu().tolist()
        ids_tensor = getattr(boxes, "id", None)
        track_ids = ids_tensor.int().cpu().tolist() if ids_tensor is not None else [None] * len(coordinates)
        names = getattr(result, "names", {})
        detections = []
        for coords, confidence, class_value, track_id in zip(
            coordinates, confidences, classes, track_ids, strict=True,
        ):
            class_id = int(class_value)
            if isinstance(names, dict):
                class_name = str(names.get(class_id, class_id))
            else:
                class_name = str(names[class_id]) if class_id < len(names) else str(class_id)
            detections.append(ObjectDetection(
                timestamp=float(timestamp), class_id=class_id, class_name=class_name,
                confidence=float(confidence),
                x1=float(coords[0]), y1=float(coords[1]),
                x2=float(coords[2]), y2=float(coords[3]),
                track_id=int(track_id) if track_id is not None else None,
            ))
        return tuple(detections)

    def detect(self, frame, timestamp: float) -> tuple[ObjectDetection, ...]:
        return self._run(frame, timestamp, tracking=False)

    def track(self, frame, timestamp: float) -> tuple[ObjectDetection, ...]:
        return self._run(frame, timestamp, tracking=True)

    def unload(self) -> None:
        self._model = None
        if self._torch is not None:
            try:
                if self._torch.cuda.is_available():
                    self._torch.cuda.empty_cache()
            except Exception:
                pass
        self._torch = None
        self.device_used = None
        gc.collect()

    @property
    def loaded(self) -> bool:
        return self._model is not None

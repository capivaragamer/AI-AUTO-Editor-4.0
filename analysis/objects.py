"""YOLO11x + ByteTrack para evidência de objetos e movimento em gameplay."""
from __future__ import annotations

import gc
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.tasks import CancelToken
from editor.model import MediaRef, Moment
from ai.yolo import checkpoint_path

log = logging.getLogger("aae.objects")

TRACK_CLASSES = {"airplane", "car", "motorcycle", "bus", "train", "truck"}


@dataclass
class ObjectStats:
    asked: int = 0
    tracked: int = 0
    failed: int = 0
    skipped_reason: str = ""


def summarize_tracks(tracks: dict, frame_count: int) -> list[str]:
    evidence: list[str] = []
    for track_id, item in tracks.items():
        label = str(item.get("label", ""))
        centers = item.get("centers", [])
        seen = len(set(item.get("frames", [])))
        if label not in TRACK_CLASSES or seen < 2:
            continue
        movement = ""
        if len(centers) >= 2:
            dx = centers[-1][0] - centers[0][0]
            dy = centers[-1][1] - centers[0][1]
            if label == "airplane" and dy > 0.08:
                movement = "; deslocamento descendente"
            elif abs(dx) + abs(dy) > 0.16:
                movement = "; deslocamento visível"
        evidence.append(f"{label} (track {track_id}) em {seen}/{frame_count} quadros{movement}")
    # Proximidade de dois veículos no mesmo quadro é apenas evidência para revisão,
    # não uma afirmação automática de colisão.
    vehicle_tracks = [(tid, item) for tid, item in tracks.items()
                      if str(item.get("label", "")) in TRACK_CLASSES and item.get("centers")]
    for i, (id_a, a) in enumerate(vehicle_tracks):
        frames_a = dict(zip(a.get("frames", []), a.get("centers", [])))
        for id_b, b in vehicle_tracks[i + 1:]:
            frames_b = dict(zip(b.get("frames", []), b.get("centers", [])))
            common = set(frames_a) & set(frames_b)
            if any(((frames_a[k][0] - frames_b[k][0]) ** 2 +
                    (frames_a[k][1] - frames_b[k][1]) ** 2) ** 0.5 < 0.10 for k in common):
                evidence.append(f"veículos tracks {id_a} e {id_b} próximos/sobrepostos no mesmo quadro (verificar possível colisão)")
    return evidence


class YoloObjectRefiner:
    def __init__(self, weights: str | Path | None = None, gate=None, max_moments: int = 10,
                 frames_per_moment: int = 6) -> None:
        self.weights = Path(weights) if weights else checkpoint_path()
        self.gate = gate
        self.max_moments = max(1, int(max_moments))
        self.frames_per_moment = max(3, int(frames_per_moment))
        self._model = None
        self._torch = None
        self._device = "cpu"
        if gate is not None:
            gate.register_unloader("yolo", self.unload)

    def available(self) -> tuple[bool, str]:
        if not self.weights.is_file():
            return False, f"YOLO11x não instalado: {self.weights}"
        try:
            import torch  # noqa: F401
            from ultralytics import YOLO  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return False, f"Ultralytics/PyTorch não instalado: {exc}"
        return True, "YOLO11x + ByteTrack disponível."

    def _load(self) -> None:
        if self._model is not None:
            return
        import torch
        from ultralytics import YOLO
        self._torch = torch
        self._device = "0" if torch.cuda.is_available() else "cpu"
        self._model = YOLO(str(self.weights))

    def unload(self) -> None:
        model, self._model = self._model, None
        if model is not None:
            del model
        if self._torch is not None and self._torch.cuda.is_available():
            try:
                self._torch.cuda.empty_cache()
            except Exception:
                pass
        self._torch = None
        gc.collect()

    def refine(self, media: MediaRef, moments: list[Moment], cache, token: CancelToken | None = None,
               progress: Callable[[float], None] | None = None) -> ObjectStats:
        stats = ObjectStats()
        ok, reason = self.available()
        if not ok:
            stats.skipped_reason = reason
            return stats
        candidates = [m for m in moments if m.score >= 22 and m.user_status != "discarded"]
        candidates.sort(key=lambda m: abs(m.score - 52) if m.score <= 85 else 40 + (m.score - 85))
        candidates = candidates[:self.max_moments]
        if not candidates:
            stats.skipped_reason = "Nenhum momento ambíguo para rastreamento de objetos."
            return stats

        import cv2
        gate_ctx = self.gate.use("yolo") if self.gate else None
        if gate_ctx:
            gate_ctx.__enter__()
        capture = cv2.VideoCapture(media.path)
        try:
            if not capture.isOpened():
                stats.skipped_reason = "Não foi possível abrir o vídeo para YOLO."
                return stats
            self._load()
            offsets = [(i + 0.5) / self.frames_per_moment for i in range(self.frames_per_moment)]
            for index, moment in enumerate(candidates):
                if token:
                    token.check()
                stats.asked += 1
                frames = []
                for frac in offsets:
                    if token:
                        token.check()
                    stamp = min(max(0.0, media.duration - 0.05), moment.start + (moment.end - moment.start) * frac)
                    capture.set(cv2.CAP_PROP_POS_MSEC, stamp * 1000.0)
                    ret, frame = capture.read()
                    if not ret or frame is None:
                        continue
                    h, w = frame.shape[:2]
                    scale = min(640.0 / max(1, w), 640.0 / max(1, h), 1.0)
                    if scale < 1.0:
                        frame = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))),
                                           interpolation=cv2.INTER_AREA)
                    frames.append(frame)
                if len(frames) < 2:
                    stats.failed += 1
                    continue
                try:
                    try:
                        results = self._model.track(source=frames, tracker="bytetrack.yaml", persist=False,
                                                    conf=0.25, imgsz=640, device=self._device, half=self._device != "cpu",
                                                    verbose=False, stream=False)
                    except RuntimeError as exc:
                        if self._device == "cpu" or "memory" not in str(exc).casefold():
                            raise
                        log.warning("VRAM insuficiente para YOLO; repetindo este trecho na CPU: %s", exc)
                        self._torch.cuda.empty_cache()
                        self._device = "cpu"
                        results = self._model.track(source=frames, tracker="bytetrack.yaml", persist=False,
                                                    conf=0.25, imgsz=640, device="cpu", half=False,
                                                    verbose=False, stream=False)
                    tracks: dict = {}
                    for frame_index, result in enumerate(results):
                        boxes = getattr(result, "boxes", None)
                        if boxes is None or len(boxes) == 0:
                            continue
                        ids = getattr(boxes, "id", None)
                        classes = boxes.cls.detach().cpu().numpy().astype(int)
                        centers = boxes.xywhn.detach().cpu().numpy()
                        ids_np = ids.detach().cpu().numpy().astype(int) if ids is not None else None
                        names = result.names
                        for j, class_id in enumerate(classes):
                            label = str(names.get(int(class_id), class_id) if isinstance(names, dict) else names[int(class_id)]).casefold()
                            if label not in TRACK_CLASSES:
                                continue
                            if ids_np is None:
                                continue
                            track_id = int(ids_np[j])
                            rec = tracks.setdefault(track_id, {"label": label, "centers": [], "frames": []})
                            rec["centers"].append((float(centers[j][0]), float(centers[j][1])))
                            rec["frames"].append(frame_index)
                    found = summarize_tracks(tracks, len(frames))
                    if found:
                        for item in found:
                            note = "YOLO11x + ByteTrack: " + item
                            if note not in moment.visual_evidence:
                                moment.visual_evidence.append(note)
                        stats.tracked += 1
                except Exception as exc:  # noqa: BLE001
                    log.warning("YOLO falhou no momento %s: %s", moment.id, exc)
                    stats.failed += 1
                if progress:
                    progress((index + 1) / len(candidates))
        finally:
            capture.release()
            if gate_ctx:
                gate_ctx.__exit__(None, None, None)
        return stats

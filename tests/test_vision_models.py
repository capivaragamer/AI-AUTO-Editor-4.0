from pathlib import Path
import sys
import types

import numpy as np
import pytest

from capivara_editor.analysis.vision.yolo import VisionModelError, YOLODetector, YOLOSettings


def test_yolo_requires_local_weights_before_loading_backend(tmp_path) -> None:
    detector = YOLODetector(YOLOSettings(weights=tmp_path / "missing.pt"))
    with pytest.raises(VisionModelError, match="pesos YOLO"):
        detector.load()


def test_yolo_detector_loads_and_returns_typed_boxes(tmp_path, monkeypatch) -> None:
    weights = tmp_path / "yolo11s.pt"
    weights.write_bytes(b"weights")
    calls = {}

    class Tensor:
        def __init__(self, value):
            self.value = value
        def cpu(self):
            return self
        def tolist(self):
            return self.value
        def int(self):
            return self

    class Boxes:
        xyxy = Tensor([[1, 2, 30, 40]])
        conf = Tensor([0.91])
        cls = Tensor([4])
        id = Tensor([7])
        def __len__(self):
            return 1

    class Result:
        boxes = Boxes()
        names = {4: "airplane"}

    class FakeYOLO:
        def __init__(self, path):
            calls["weights"] = path
        def to(self, device):
            calls["device"] = device
        def predict(self, **kwargs):
            calls["predict"] = kwargs
            return [Result()]
        def track(self, **kwargs):
            calls["track"] = kwargs
            return [Result()]

    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: True,
        mem_get_info=lambda index: (4 * 1024**3, 8 * 1024**3),
        empty_cache=lambda: None,
    )
    fake_ultralytics = types.ModuleType("ultralytics")
    fake_ultralytics.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultralytics)

    detector = YOLODetector(YOLOSettings(weights=weights))
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    detections = detector.detect(frame, 3.5)
    assert detections[0].class_name == "airplane"
    assert detections[0].track_id == 7
    assert detections[0].timestamp == 3.5
    assert calls["device"] == "cuda:0"
    tracked = detector.track(frame, 4.0)
    assert tracked[0].track_id == 7
    assert calls["track"]["persist"] is True
    detector.unload()
    assert not detector.loaded


def test_yolo_refuses_gpu_when_free_vram_is_below_reserve(tmp_path, monkeypatch) -> None:
    weights = tmp_path / "model.pt"
    weights.write_bytes(b"weights")
    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: True,
        mem_get_info=lambda index: (256 * 1024**2, 8 * 1024**3),
        empty_cache=lambda: None,
    )
    fake_ultralytics = types.ModuleType("ultralytics")
    fake_ultralytics.YOLO = lambda path: None
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultralytics)
    detector = YOLODetector(YOLOSettings(weights=weights, device="cuda", minimum_free_vram_mb=1024))
    with pytest.raises(VisionModelError, match="VRAM livre insuficiente"):
        detector.load()


def test_yolo_rejects_invalid_frame(tmp_path) -> None:
    weights = tmp_path / "model.pt"
    weights.write_bytes(b"weights")
    detector = YOLODetector(YOLOSettings(weights=weights, device="cpu"))
    with pytest.raises(ValueError, match="frame invalido"):
        detector.detect(None, 0)

def test_yolo_auto_falls_back_to_cpu_when_vram_reserve_is_not_available(tmp_path, monkeypatch) -> None:
    weights = tmp_path / "model.pt"
    weights.write_bytes(b"weights")
    devices = []

    class FakeYOLO:
        def __init__(self, path):
            pass
        def to(self, device):
            devices.append(device)

    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: True,
        mem_get_info=lambda index: (128 * 1024**2, 8 * 1024**3),
        empty_cache=lambda: None,
    )
    fake_ultralytics = types.ModuleType("ultralytics")
    fake_ultralytics.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultralytics)
    detector = YOLODetector(YOLOSettings(weights=weights, device="auto"))
    detector.load()
    assert detector.device_used == "cpu"
    assert devices == ["cpu"]
    assert "Fallback para CPU" in detector.load_warning

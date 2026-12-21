"""Download e localização do checkpoint YOLO11x."""
from __future__ import annotations

import gc
import shutil
from pathlib import Path
from typing import Callable

from app import paths


def checkpoint_path() -> Path:
    folder = paths.models_dir() / "yolo"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "yolo11x.pt"


def download_checkpoint(progress: Callable[[float, str], None] | None = None) -> Path:
    target = checkpoint_path()
    if target.is_file() and target.stat().st_size > 100 * 1024 * 1024:
        if progress:
            progress(1.0, "YOLO11x já está instalado.")
        return target
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise RuntimeError("Ultralytics não está instalado. Execute INSTALAR_IA_GPU.bat.") from exc
    if progress:
        progress(0.02, "Baixando pesos oficiais YOLO11x…")
    model = YOLO("yolo11x.pt")  # Ultralytics baixa o asset oficial se ainda não existir.
    source = Path(getattr(model, "ckpt_path", None) or "yolo11x.pt")
    if not source.is_file():
        source = Path("yolo11x.pt")
    if not source.is_file():
        del model
        gc.collect()
        raise RuntimeError("Ultralytics não informou onde salvou yolo11x.pt.")
    if source.resolve() != target.resolve():
        shutil.copy2(source, target)
    del model
    gc.collect()
    if progress:
        progress(1.0, "YOLO11x instalado.")
    return target

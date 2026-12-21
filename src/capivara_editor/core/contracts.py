from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class MediaKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"


@dataclass(frozen=True, slots=True)
class MediaAsset:
    asset_id: str
    path: Path
    kind: MediaKind
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    has_audio: bool = False

    def __post_init__(self) -> None:
        if not self.asset_id.strip():
            raise ValueError("asset_id nao pode ser vazio")
        if self.duration_seconds is not None and self.duration_seconds < 0:
            raise ValueError("duration_seconds nao pode ser negativo")
        if self.fps is not None and self.fps <= 0:
            raise ValueError("fps deve ser positivo")

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from uuid import uuid4


class TrackKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    OVERLAY = "overlay"


@dataclass(frozen=True, slots=True)
class Clip:
    asset_id: str
    source_in: float
    source_out: float
    timeline_start: float
    clip_id: str = field(default_factory=lambda: str(uuid4()))
    speed: float = 1.0
    muted: bool = False

    def __post_init__(self) -> None:
        if not self.asset_id.strip():
            raise ValueError("asset_id nao pode ser vazio")
        if self.source_in < 0 or self.source_out <= self.source_in:
            raise ValueError("intervalo de origem invalido")
        if self.timeline_start < 0:
            raise ValueError("timeline_start nao pode ser negativo")
        if self.speed <= 0:
            raise ValueError("speed deve ser positivo")

    @property
    def source_duration(self) -> float:
        return self.source_out - self.source_in

    @property
    def duration(self) -> float:
        return self.source_duration / self.speed

    @property
    def timeline_end(self) -> float:
        return self.timeline_start + self.duration


@dataclass(frozen=True, slots=True)
class Track:
    name: str
    kind: TrackKind
    clips: tuple[Clip, ...] = ()
    track_id: str = field(default_factory=lambda: str(uuid4()))
    muted: bool = False
    locked: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("track name nao pode ser vazio")
        ids = [clip.clip_id for clip in self.clips]
        if len(ids) != len(set(ids)):
            raise ValueError("clip_id duplicado na faixa")
        ordered = sorted(self.clips, key=lambda clip: (clip.timeline_start, clip.clip_id))
        if tuple(ordered) != self.clips:
            raise ValueError("clips devem estar ordenados pelo tempo")
        for previous, current in zip(self.clips, self.clips[1:]):
            if previous.timeline_end > current.timeline_start + 1e-9:
                raise ValueError("clips sobrepostos na mesma faixa")


@dataclass(frozen=True, slots=True)
class Project:
    name: str
    tracks: tuple[Track, ...] = ()
    project_id: str = field(default_factory=lambda: str(uuid4()))
    version: int = 1
    frame_rate_num: int = 60
    frame_rate_den: int = 1

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("project name nao pode ser vazio")
        if self.frame_rate_num <= 0 or self.frame_rate_den <= 0:
            raise ValueError("frame rate invalido")
        ids = [track.track_id for track in self.tracks]
        if len(ids) != len(set(ids)):
            raise ValueError("track_id duplicado")

    @property
    def duration(self) -> float:
        return max((clip.timeline_end for track in self.tracks for clip in track.clips), default=0.0)

    def track(self, track_id: str) -> Track:
        for track in self.tracks:
            if track.track_id == track_id:
                return track
        raise KeyError(f"faixa nao encontrada: {track_id}")

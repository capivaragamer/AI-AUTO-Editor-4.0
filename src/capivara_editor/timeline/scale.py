from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True, slots=True)
class TimelineScale:
    """Converts timeline time and viewport pixels without accumulating float drift."""

    pixels_per_second: float
    origin_seconds: float = 0.0
    frame_rate_num: int = 60
    frame_rate_den: int = 1

    def __post_init__(self) -> None:
        if self.pixels_per_second <= 0:
            raise ValueError("pixels_per_second deve ser positivo")
        if self.origin_seconds < 0:
            raise ValueError("origin_seconds nao pode ser negativo")
        if self.frame_rate_num <= 0 or self.frame_rate_den <= 0:
            raise ValueError("frame rate invalido")

    @property
    def frame_duration(self) -> Fraction:
        return Fraction(self.frame_rate_den, self.frame_rate_num)

    def time_to_x(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError("tempo nao pode ser negativo")
        return (seconds - self.origin_seconds) * self.pixels_per_second

    def x_to_time(self, pixels: float) -> float:
        return max(0.0, self.origin_seconds + pixels / self.pixels_per_second)

    def snap_to_frame(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError("tempo nao pode ser negativo")
        frame = round(Fraction(str(seconds)) / self.frame_duration)
        return float(frame * self.frame_duration)

    def x_to_frame_time(self, pixels: float) -> float:
        return self.snap_to_frame(self.x_to_time(pixels))

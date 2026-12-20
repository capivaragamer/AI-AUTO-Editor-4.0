"""GEOMETRIA ÚNICA da timeline: tempo <-> pixel, faixas, retângulos de clipe, régua. A cena desenha e o hit-test clica
usando EXATAMENTE estas funções — por isso "o que está desenhado é o que é clicado"."""
from __future__ import annotations

import math
from dataclasses import dataclass

from editor.model import Clip, Project, Track

MIN_PPS, MAX_PPS = 2.0, 1200.0
EDGE_PX = 6                                            # zona de aparar nas bordas do clipe
LANE_PAD = 3


@dataclass
class TimelineView:
    px_per_sec: float = 60.0
    scroll_x: float = 0.0                              # pixels de conteúdo à esquerda da área visível
    scroll_y: float = 0.0
    width: int = 1000
    height: int = 300
    header_w: int = 124
    ruler_h: int = 28
    lane_gap: int = 3

    # ---- tempo <-> x
    def time_to_x(self, t: float) -> float:
        return self.header_w + t * self.px_per_sec - self.scroll_x

    def x_to_time(self, x: float) -> float:
        return (x - self.header_w + self.scroll_x) / self.px_per_sec

    def visible_range(self) -> tuple[float, float]:
        return self.x_to_time(self.header_w), self.x_to_time(self.width)

    @property
    def lane_area_w(self) -> int:
        return max(1, self.width - self.header_w)

    # ---- faixas
    def lanes(self, project: Project) -> list[tuple[Track, float, float]]:
        out, y = [], float(self.ruler_h) - self.scroll_y
        for tr in project.ordered_tracks():
            out.append((tr, y, float(tr.height)))
            y += tr.height + self.lane_gap
        return out

    def content_height(self, project: Project) -> float:
        return sum(t.height + self.lane_gap for t in project.ordered_tracks()) + 8

    def content_width(self, project: Project) -> float:
        end = max(project.end_time(), 10.0)
        return (end + max(8.0, self.lane_area_w / self.px_per_sec * 0.35)) * self.px_per_sec

    def track_at_y(self, project: Project, y: float) -> tuple[Track, float, float] | None:
        for tr, y0, h in self.lanes(project):
            if y0 <= y < y0 + h + self.lane_gap:
                return tr, y0, h
        return None

    # ---- zoom e rolagem
    def clamp(self, project: Project) -> None:
        max_x = max(0.0, self.content_width(project) - self.lane_area_w)
        self.scroll_x = min(max(self.scroll_x, 0.0), max_x)
        max_y = max(0.0, self.content_height(project) - (self.height - self.ruler_h))
        self.scroll_y = min(max(self.scroll_y, 0.0), max_y)

    def zoom_at(self, factor: float, anchor_x: float, project: Project) -> None:
        """Muda o zoom mantendo o instante sob `anchor_x` parado (o zoom nunca "perde a posição")."""
        anchor_x = min(max(anchor_x, self.header_w), self.width)
        t = self.x_to_time(anchor_x)
        self.px_per_sec = min(MAX_PPS, max(MIN_PPS, self.px_per_sec * factor))
        self.scroll_x = t * self.px_per_sec - (anchor_x - self.header_w)
        self.clamp(project)

    def set_zoom(self, pps: float, center_t: float, project: Project) -> None:
        self.px_per_sec = min(MAX_PPS, max(MIN_PPS, pps))
        self.scroll_x = center_t * self.px_per_sec - self.lane_area_w / 2
        self.clamp(project)

    def fit(self, project: Project) -> None:
        end = max(project.end_time(), 5.0)
        self.px_per_sec = min(MAX_PPS, max(MIN_PPS, (self.lane_area_w - 24) / end))
        self.scroll_x = 0.0
        self.clamp(project)

    def ensure_visible(self, t: float, project: Project, margin: float = 40.0) -> bool:
        x = self.time_to_x(t)
        if x < self.header_w + margin:
            self.scroll_x += x - (self.header_w + margin)
        elif x > self.width - margin:
            self.scroll_x += x - (self.width - margin)
        else:
            return False
        self.clamp(project)
        return True


def clip_rect(view: TimelineView, lane_y: float, lane_h: float, c: Clip, start: float | None = None, dur: float | None = None) -> tuple[float, float, float, float]:
    s = c.start if start is None else start
    d = c.duration if dur is None else dur
    x0, x1 = view.time_to_x(s), view.time_to_x(s + d)
    return x0, lane_y + LANE_PAD, max(1.0, x1 - x0), lane_h - 2 * LANE_PAD


# ------------------------------------------------------------------------------ régua
_STEPS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]


def fmt_time(t: float, fps: float = 30.0, frames: bool = False) -> str:
    t = max(0.0, t)
    if frames:
        total = int(round(t * fps))
        s, f = divmod(total, int(round(fps)) or 1)
        m, s = divmod(s, 60)
        return f"{m:02d}:{s:02d}:{f:02d}"
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def ruler_ticks(view: TimelineView, fps: float) -> tuple[list[tuple[float, str]], list[float]]:
    """([(x, rótulo)], [x_menores]) com espaçamento adaptado ao zoom (rótulos nunca se sobrepõem)."""
    t0, t1 = view.visible_range()
    target = 96.0 / view.px_per_sec
    step = next((s for s in _STEPS if s >= target), _STEPS[-1])
    sub = step / 5 if step >= 1 else step / 2
    use_frames = view.px_per_sec >= 240
    majors, minors = [], []
    k = max(0, int(math.floor(t0 / step)) - 1)
    t = k * step
    while t <= t1 + step:
        x = view.time_to_x(t)
        if x >= view.header_w - 1:
            majors.append((x, fmt_time(t, fps, use_frames)))
        t += step
    t = max(0.0, math.floor(t0 / sub) * sub)
    while t <= t1 + sub:
        x = view.time_to_x(t)
        if x >= view.header_w:
            minors.append(x)
        t += sub
    return majors, minors

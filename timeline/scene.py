"""CENA da timeline: transforma (modelo + vista + estado de interface) numa LISTA DE PRIMITIVAS de desenho.
O widget Qt desenha a lista com QPainter; os testes/diagnósticos desenham a MESMA lista com Pillow. Assim a aparência
é verificável sem Qt e a geometria desenhada é exatamente a que o hit-test usa (timeline/geometry.py)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from editor.model import Clip, Project
from timeline.colors import C, clip_color
from timeline.controller import header_buttons
from timeline.geometry import TimelineView, clip_rect, fmt_time, ruler_ticks
from timeline.state import UIState


@dataclass
class Rect:
    x: float; y: float; w: float; h: float
    fill: str | None = None
    stroke: str | None = None
    radius: float = 0.0
    alpha: float = 1.0
    sw: float = 1.0
    dash: bool = False


@dataclass
class Line:
    x0: float; y0: float; x1: float; y1: float
    color: str = "#FFFFFF"
    w: float = 1.0
    alpha: float = 1.0
    dash: bool = False


@dataclass
class Text:
    x: float; y: float; text: str
    color: str = "#FFFFFF"
    size: float = 11.0
    bold: bool = False
    anchor: str = "l"                 # l | c | r
    max_w: float = 0.0
    alpha: float = 1.0


@dataclass
class Wave:
    x: float; y: float; w: float; h: float
    mins: list = field(default_factory=list)
    maxs: list = field(default_factory=list)
    color: str = "#FFFFFF"
    alpha: float = 1.0


@dataclass
class Img:
    x: float; y: float; w: float; h: float
    path: str
    alpha: float = 1.0


@dataclass
class Poly:
    pts: list
    fill: str = "#FFFFFF"
    alpha: float = 1.0


@dataclass
class Icon:
    name: str; x: float; y: float; size: float
    color: str = "#FFFFFF"
    alpha: float = 1.0


@dataclass
class Push:                           # região de recorte (nada desenhado dentro dela passa das bordas)
    x: float; y: float; w: float; h: float


@dataclass
class Pop:
    pass


class Providers(Protocol):
    def thumb(self, media, src_time: float) -> str | None: ...
    def peaks(self, media): ...


class NullProviders:
    def thumb(self, media, src_time): return None
    def peaks(self, media): return None


def _view_of(c: Clip, ui: UIState) -> tuple[float, float, str]:
    d = ui.drag.sim.get(c.id) if ui.drag else None
    if d:
        return d["start"], d["duration"], d["track_id"]
    return c.start, c.duration, c.track_id


def _label(c: Clip, media_name: str) -> str:
    if c.kind == "text" and c.text:
        return "T  " + str(c.text.get("content", ""))[:28]
    return c.label or media_name


def build_scene(project: Project, view: TimelineView, ui: UIState, providers: Providers | None = None,
                overlaps: dict | None = None, fps: float | None = None) -> list:
    pv = providers or NullProviders()
    ov = overlaps or {}
    fps = fps or project.settings.fps
    W, H = view.width, view.height
    out: list = [Rect(0, 0, W, H, C["bg"])]
    lanes = view.lanes(project)
    sim_tracks = {}

    # ------------------------------------------------------------------ faixas e clipes
    for i, (tr, y0, h) in enumerate(lanes):
        if y0 + h < view.ruler_h or y0 > H:
            continue
        out.append(Rect(view.header_w, y0, W - view.header_w, h, C["lane_a"] if i % 2 == 0 else C["lane_b"]))
        out.append(Push(view.header_w, max(y0, view.ruler_h), W - view.header_w, h))
        items: list[tuple[Clip, float, float, str, bool]] = []
        for c in project.clips.values():
            s, d, tid = _view_of(c, ui)
            if tid == tr.id:
                items.append((c, s, d, tid, False))
        for c, s, d, tid, derived in sorted(items, key=lambda it: it[1]):
            _draw_clip(out, project, view, ui, pv, ov, c, s, d, tr, y0, h, derived=False)
        if tr.role == "original":                                       # áudio original ligado aos clipes da V1
            for c in project.clips_on("V1"):
                if c.kind == "video" and not c.muted:
                    s, d, tid = _view_of(c, ui)
                    if tid == "V1":
                        _draw_clip(out, project, view, ui, pv, ov, c, s, d, tr, y0, h, derived=True)
        out.append(Pop())
        out.append(Line(view.header_w, y0 + h + view.lane_gap / 2, W, y0 + h + view.lane_gap / 2, C["lane_line"], 1))

    # ------------------------------------------------------------------ efeitos do arraste
    d = ui.drag
    if d:
        for cid, (raw, tid) in d.floating.items():
            c = project.clips.get(cid)
            lane = next(((tr, y0, h) for tr, y0, h in lanes if tr.id == tid), None)
            if c and lane:
                rx, ry, rw, rh = clip_rect(view, lane[1], lane[2], c, start=raw)
                out.append(Push(view.header_w, view.ruler_h, W - view.header_w, H - view.ruler_h))
                out.append(Rect(rx, ry, rw, rh, C["ghost"], C["selected"], 5, 0.38 if d.valid else 0.25, 1.5))
                out.append(Pop())
        if d.insert_t is not None:
            lane = next(((tr, y0, h) for tr, y0, h in lanes if tr.id == d.insert_track), None)
            if lane:
                x = view.time_to_x(d.insert_t)
                out.append(Line(x, lane[1] - 1, x, lane[1] + lane[2] + 1, C["accent"], 3))
        if d.snap_t is not None:
            x = view.time_to_x(d.snap_t)
            out.append(Line(x, view.ruler_h, x, H, C["snap"], 1, 0.9, dash=True))
        if not d.valid and d.message:
            out.append(Text(view.header_w + 10, H - 16, d.message, C["invalid"], 12, True))

    # ------------------------------------------------------------------ cabeçalhos das faixas
    for tr, y0, h in lanes:
        if y0 + h < view.ruler_h or y0 > H:
            continue
        out.append(Push(0, view.ruler_h, view.header_w, H - view.ruler_h))
        out.append(Rect(0, y0, view.header_w, h + view.lane_gap, C["header_bg"]))
        out.append(Line(view.header_w - 0.5, y0, view.header_w - 0.5, y0 + h + view.lane_gap, C["header_line"], 1))
        out.append(Text(10, y0 + 5, tr.name, C["header_text"], 12, True, max_w=30))
        out.append(Text(10, y0 + 5 + 17, tr.sub, C["header_sub"], 9.5, False, max_w=view.header_w - 18))
        for name, bx, by, bs in header_buttons(view, tr, y0, h):
            on = {"lock": tr.locked, "eye": tr.hidden, "mute": tr.muted, "solo": tr.solo}[name]
            icon = {"eye": "eye_off" if tr.hidden else "eye", "lock": "lock" if tr.locked else "unlock",
                    "mute": "mute" if tr.muted else "speaker", "solo": "solo"}[name]
            col = C["warn"] if (on and name in ("lock", "solo")) else (C["muted"] if on else C["header_sub"])
            out.append(Icon(icon, bx, by, bs, col))
        out.append(Line(0, y0 + h + view.lane_gap / 2, view.header_w, y0 + h + view.lane_gap / 2, C["header_line"], 1))
        out.append(Pop())

    # ------------------------------------------------------------------ régua
    out.append(Rect(0, 0, W, view.ruler_h, C["ruler_bg"]))
    out.append(Line(0, view.ruler_h - 0.5, W, view.ruler_h - 0.5, C["header_line"], 1))
    out.append(Push(view.header_w, 0, W - view.header_w, view.ruler_h))
    majors, minors = ruler_ticks(view, fps)
    for x in minors:
        out.append(Line(x, view.ruler_h - 6, x, view.ruler_h - 1, C["tick_minor"], 1))
    for x, lab in majors:
        out.append(Line(x, view.ruler_h - 12, x, view.ruler_h - 1, C["tick"], 1))
        out.append(Text(x + 4, 4, lab, C["ruler_text"], 10.5))
    out.append(Pop())
    out.append(Rect(0, 0, view.header_w, view.ruler_h, C["header_bg"]))
    out.append(Text(10, 7, fmt_time(ui.playhead, fps, True), C["accent"], 11, True))

    # ------------------------------------------------------------------ playhead
    px = view.time_to_x(ui.playhead)
    if view.header_w - 1 <= px <= W:
        out.append(Line(px, 0, px, H, C["playhead"], 1.6))
        out.append(Poly([(px - 6, 2), (px + 6, 2), (px + 6, 11), (px, 18), (px - 6, 11)], C["playhead"]))

    if ui.marquee:
        x0, y0, x1, y1 = ui.marquee
        out.append(Rect(x0, y0, x1 - x0, y1 - y0, C["marquee"], C["marquee"], 0, 0.18, 1))

    if not project.clips:
        out.append(Text(view.header_w + (W - view.header_w) / 2, H / 2, "Importe mídias e clique em “Gerar Montagem com IA” — ou arraste clipes para cá",
                        C["header_sub"], 12.5, False, "c"))
    return out


def _draw_clip(out: list, project: Project, view: TimelineView, ui: UIState, pv, ov: dict, c: Clip, start: float, dur: float,
               tr, y0: float, h: float, derived: bool) -> None:
    x, y, w, ch = clip_rect(view, y0, h, c, start=start, dur=dur)
    if x + w < view.header_w or x > view.width:
        return
    media = project.media.get(c.media_id or "")
    sel = c.id in ui.selection
    hover = ui.hover.clip_id == c.id and not sel
    drag_src = bool(ui.drag and c.id in ui.drag.sim and ui.drag.valid and c.id in ui.drag.floating)
    role = "original" if derived else c.audio_role
    col = clip_color("audio" if derived else c.kind, role, "A1" if derived else tr.id)
    base_alpha = 0.55 if drag_src and not derived else 1.0
    out.append(Push(x, y, w, ch))
    if derived or c.kind == "audio":
        out.append(Rect(x, y, w, ch, C["wave_bg"], None, 5, base_alpha))
        out.append(Rect(x, y, w, ch, col, None, 5, 0.18 * base_alpha))
        pk = pv.peaks(media) if (media and ui.show_waveforms) else None
        if pk is not None and w > 3:
            bins = max(2, int(w / 2))
            src_a = c.src_in
            mins, maxs = pk.slice(src_a, src_a + dur * c.speed, bins)
            g = 10 ** (c.volume_db / 20.0)
            out.append(Wave(x, y + 2, w, ch - 4, [float(max(-1.0, m * g)) for m in mins], [float(min(1.0, m * g)) for m in maxs],
                            C["muted"] if (c.muted or tr.muted) else col, base_alpha))
    elif c.kind == "video":
        out.append(Rect(x, y, w, ch, col, None, 5, base_alpha))
        if media and ui.show_thumbs:
            fw = max(28.0, ch * 16 / 9)
            n = int(w // fw) + 1
            for k in range(n):
                tx = x + k * fw
                if tx > view.width or tx + fw < view.header_w:
                    continue
                path = pv.thumb(media, c.src_in + (((k + 0.5) * fw) / view.px_per_sec) * c.speed)
                if path:
                    out.append(Img(tx, y, min(fw, x + w - tx), ch, path, base_alpha))
        out.append(Rect(x, y, w, ch, None, col, 5, base_alpha, 1.2))
    elif c.kind == "image":
        out.append(Rect(x, y, w, ch, col, None, 5, base_alpha))
        if media:
            path = pv.thumb(media, 0.0)
            if path:
                out.append(Img(x, y, min(w, ch * 16 / 9), ch, path, base_alpha))
    else:                                                               # texto
        out.append(Rect(x, y, w, ch, col, None, 5, base_alpha))
    # fades (triângulos) e etiqueta
    if not derived:
        if c.fade_in > 0:
            fw_ = min(w, c.fade_in * view.px_per_sec)
            out.append(Poly([(x, y), (x + fw_, y), (x, y + ch)], "#000000", 0.35))
        if c.fade_out > 0:
            fw_ = min(w, c.fade_out * view.px_per_sec)
            out.append(Poly([(x + w, y), (x + w - fw_, y), (x + w, y + ch)], "#000000", 0.35))
    if w > 44:
        name = ("♪ " if derived else "") + _label(c, media.name if media else "")
        if c.kind == "video" and not derived:
            name += f"   {dur:0.1f}s"
        out.append(Rect(x + 3, y + 3, min(w - 6, 9 + 6.2 * len(name)), 15, "#000000", None, 4, 0.55))
        out.append(Text(x + 7, y + 4, name, C["clip_text"], 10, False, max_w=w - 12))
    # distintivos
    bx = x + w - 4
    badges = []
    if c.muted and not derived:
        badges.append(("mute", C["muted"]))
    if c.pinned and c.origin == "ai":
        badges.append(("pin", C["pin"]))
    if abs(c.speed - 1) > 1e-6 and not derived:
        out.append(Text(bx - 4, y + ch - 15, f"{c.speed:g}x", C["warn"], 10, True, "r"))
    if c.id in ov and not derived:
        badges.append(("warn", C["warn"]))
    for name, color in badges:
        bx -= 15
        if bx > x + 8:
            out.append(Icon(name, bx, y + 4, 12, color))
    # seleção / hover / bordas de aparar
    if sel:
        out.append(Rect(x, y, w, ch, None, C["selected"], 5, 1.0, 2.0))
        if not derived and w > 16:
            out.append(Rect(x + 1, y + ch / 2 - 9, 4, 18, C["selected"], None, 2))
            out.append(Rect(x + w - 5, y + ch / 2 - 9, 4, 18, C["selected"], None, 2))
    elif hover:
        out.append(Rect(x, y, w, ch, None, C["hover"], 5, 0.9, 1.5))
    out.append(Pop())

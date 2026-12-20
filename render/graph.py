"""GRAFO DE FILTROS DO FFMPEG gerado direto do MODELO DE EDIÇÃO (a mesma fonte da timeline e da prévia).

Cada camada (clipe de vídeo/imagem/texto) vira uma entrada do FFmpeg com `-ss`/`-t` (corte exato por quadro),
é posicionada pela MESMA geometria usada na prévia (render/layout.py) e composta sobre um fundo preto na ordem
das faixas (V1 embaixo, V3 em cima). O vídeo é renderizado em PARTES de ~20 s (cada uma abre só os arquivos de que
precisa — memória baixa mesmo com centenas de cortes), depois unidas sem recodificar.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from cache.manager import CacheManager
from editor.model import EPS, Clip, MediaRef, Project
from render.layout import compute_placement
from render.textimage import text_png


@dataclass
class InputSpec:
    pre: list[str]
    path: str
    kind: str


@dataclass
class ChunkPlan:
    index: int
    f0: int
    f1: int
    inputs: list[InputSpec] = field(default_factory=list)
    filter_text: str = ""
    out_label: str = "vout"
    layers: int = 0

    @property
    def n_frames(self) -> int:
        return self.f1 - self.f0


def _fmt(x: float) -> str:
    return f"{x:.6f}".rstrip("0").rstrip(".") or "0"


class GraphBuilder:
    def __init__(self, project: Project, cache: CacheManager, width: int, height: int, fps_num: int, fps_den: int,
                 quality: str = "max", hwaccel: bool = False, threads_per_input: int = 2, hd709: bool = False) -> None:
        self.p, self.cache = project, cache
        self.W, self.H = width - width % 2, height - height % 2
        self.fn, self.fd = fps_num, fps_den
        self.fps = fps_num / fps_den
        self.flags = "lanczos" if quality in ("max", "high") else "bicubic"
        self.hwaccel = hwaccel
        self.tpi = threads_per_input
        self.hd709 = hd709

    # ------------------------------------------------------------------ tempo/quadros
    def t_of(self, f: int) -> float:
        return f * self.fd / self.fn

    def total_frames(self) -> int:
        return int(math.ceil(self.p.video_end_time() * self.fps - 1e-6))

    def visible_layers(self, t0: float, t1: float) -> list[Clip]:
        """Clipes visuais que aparecem em [t0,t1), do fundo (V1) para cima, em ordem de início."""
        out: list[Clip] = []
        q = 0.25 / self.fps
        for tr in self.p.video_tracks_bottom_up():
            if tr.hidden:
                continue
            for c in self.p.clips_on(tr.id):
                if c.kind in ("video", "image", "text") and c.end > t0 + q and c.start < t1 - q and c.duration > 0:
                    out.append(c)
        return out

    def plan_chunks(self, max_seconds: float = 20.0, max_layers: int = 36) -> list[tuple[int, int]]:
        total = self.total_frames()
        if total <= 0:
            return []
        maxf = max(2, int(max_seconds * self.fps))
        cuts = sorted({int(round(v * self.fps)) for c in self.p.clips.values() if c.kind in ("video", "image", "text")
                       for v in (c.start, c.end)})
        out: list[tuple[int, int]] = []
        start = 0
        while start < total:
            end = min(total, start + maxf)
            if end < total:
                near = [x for x in cuts if start + int(maxf * 0.6) <= x <= end]
                if near:
                    end = max(near)                             # termina num corte natural (menos clipes atravessando a fronteira)
            while end - start > int(self.fps) and len(self.visible_layers(self.t_of(start), self.t_of(end))) > max_layers:
                end = start + (end - start) // 2
            out.append((start, max(end, start + 1)))
            start = out[-1][1]
        return out

    # ------------------------------------------------------------------ uma parte
    def chunk(self, index: int, f0: int, f1: int) -> ChunkPlan:
        t0, t1 = self.t_of(f0), self.t_of(f1)
        dur = (f1 - f0) * self.fd / self.fn
        plan = ChunkPlan(index, f0, f1)
        lines = [f"color=c=black:s={self.W}x{self.H}:r={self.fn}/{self.fd}:d={_fmt(dur)},format=yuv420p[base]"]
        prev = "base"
        vcount = sum(1 for c in self.visible_layers(t0, t1) if c.kind == "video")
        hw = self.hwaccel and vcount <= 4
        q = 0.25 / self.fps
        for n, c in enumerate(self.visible_layers(t0, t1)):
            a, b = max(c.start, t0), min(c.end, t1)
            vis = b - a
            if vis <= q:
                continue
            m = self.p.media.get(c.media_id or "") if c.media_id else None
            chain, spec, px, py = self._layer(len(plan.inputs), c, m, a, vis, t0, hw)
            if chain is None:
                continue
            plan.inputs.append(spec)
            lines.append(chain)
            lab = f"o{n}"
            lines.append(f"[{prev}][L{len(plan.inputs) - 1}]overlay=x={px}:y={py}:eof_action=pass:repeatlast=0:"
                         f"enable='gte(t,{_fmt(a - t0 - q)})*lt(t,{_fmt(b - t0 - q)})'[{lab}]")
            prev = lab
        lines.append(f"[{prev}]format=yuv420p,setsar=1[{plan.out_label}]")
        plan.filter_text = ";\n".join(lines)
        plan.layers = len(plan.inputs)
        return plan

    def _layer(self, idx: int, c: Clip, m: MediaRef | None, a: float, vis: float, t0: float, hw: bool):
        tf = c.transform
        pre: list[str]
        if c.kind == "video":
            if not m:
                return None, None, 0, 0
            src_a = c.src_in + (a - c.start) * c.speed
            src_len = vis * c.speed
            pre = (["-hwaccel", "auto"] if hw else []) + ["-threads", str(self.tpi), "-ss", _fmt(max(0.0, src_a)), "-t", _fmt(src_len + 0.25)]
            path, sw, sh, kind = m.path, m.width, m.height, "video"
            head = f"[{idx}:v]trim=end={_fmt(src_len)},setpts=(PTS-STARTPTS)/{_fmt(c.speed)},fps={self.fn}/{self.fd}:round=near"
        elif c.kind == "image":
            if not m:
                return None, None, 0, 0
            path, sw, sh, kind = m.path, m.width, m.height, "image"
            pre = ["-loop", "1", "-framerate", f"{self.fn}/{self.fd}", "-t", _fmt(vis + 0.25)]
            head = f"[{idx}:v]format=rgba,fps={self.fn}/{self.fd}"
        else:                                                         # texto -> PNG transparente (mesmo da prévia)
            png = text_png(c.text or {}, self.W, self.H, self.cache)
            from PIL import Image
            with Image.open(png) as im:
                sw, sh = im.size
            path, kind = str(png), "text"
            pre = ["-loop", "1", "-framerate", f"{self.fn}/{self.fd}", "-t", _fmt(vis + 0.25)]
            head = f"[{idx}:v]format=rgba,fps={self.fn}/{self.fd}"
        pl = compute_placement(sw, sh, self.W, self.H, tf)
        fi, fo = c.fade_in, c.fade_out
        alpha = pl.needs_alpha or fi > 0 or fo > 0 or kind == "text"
        f = [head]
        if (pl.crop_w, pl.crop_h) != (sw, sh):
            f.append(f"crop={pl.crop_w}:{pl.crop_h}:{pl.crop_x}:{pl.crop_y}")
        rgb_src = kind in ("image", "text")
        cm = ":out_color_matrix=bt709:out_range=tv" if (self.hd709 and rgb_src) else ""     # RGB -> YUV com a matriz certa (HD)
        if (pl.dest_w, pl.dest_h) != (pl.crop_w, pl.crop_h):
            f.append(f"scale={pl.dest_w}:{pl.dest_h}:flags={self.flags}{cm}")
        elif cm:
            f.append(f"scale=iw:ih:flags={self.flags}{cm}")
        f.append("setsar=1")
        f.append("format=yuva420p" if alpha else "format=yuv420p")
        if abs(pl.rotation) > 1e-6:
            f.append(f"rotate=a={math.radians(pl.rotation):.8f}:ow={pl.layer_w}:oh={pl.layer_h}:c=black@0")
        if pl.opacity < 0.999:
            f.append(f"colorchannelmixer=aa={pl.opacity:.4f}")
        rel0 = a - c.start                                            # quanto do clipe já passou quando esta parte começa
        if (fi > 0 and rel0 < fi) or fo > 0:
            # o filtro fade não aceita início negativo: damos à camada o tempo RELATIVO AO CLIPE (pts = rel0 no primeiro quadro),
            # assim a rampa cai no ponto certo mesmo quando o fade começou numa parte anterior
            f.append(f"setpts=PTS-STARTPTS+{_fmt(rel0)}/TB")
            if fi > 0 and rel0 < fi:
                f.append(f"fade=t=in:st=0:d={_fmt(fi)}:alpha=1")
            if fo > 0:
                f.append(f"fade=t=out:st={_fmt(c.duration - fo)}:d={_fmt(fo)}:alpha=1")
        f.append(f"setpts=PTS-STARTPTS+{_fmt(a - t0)}/TB")
        return ",".join(f) + f"[L{idx}]", InputSpec(pre, path, kind), pl.x, pl.y

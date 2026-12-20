"""GEOMETRIA ÚNICA dos clipes visuais — usada pela PRÉVIA (compositor) e pela EXPORTAÇÃO (filtros do FFmpeg).
Uma só fórmula para os dois garante que o que você vê na prévia é o que sai no arquivo."""
from __future__ import annotations

import math
from dataclasses import dataclass

from editor.model import Transform


@dataclass(frozen=True)
class Placement:
    crop_x: int
    crop_y: int
    crop_w: int
    crop_h: int
    dest_w: int            # tamanho do quadro já recortado e redimensionado (antes de girar)
    dest_h: int
    rotation: float        # graus, horário
    layer_w: int           # tamanho da camada depois de girar
    layer_h: int
    x: int                 # canto superior esquerdo da camada na tela (pode ser negativo)
    y: int
    opacity: float

    @property
    def needs_alpha(self) -> bool:
        return abs(self.rotation) > 1e-6 or self.opacity < 0.999


def _even(v: float, lo: int = 2) -> int:
    return max(lo, int(round(v / 2.0)) * 2)


def compute_placement(src_w: int, src_h: int, canvas_w: int, canvas_h: int, tf: Transform) -> Placement:
    cl, ct = int(round(tf.crop_l * src_w)), int(round(tf.crop_t * src_h))
    cr, cb = int(round(tf.crop_r * src_w)), int(round(tf.crop_b * src_h))
    cw, ch = max(2, src_w - cl - cr), max(2, src_h - ct - cb)
    sx, sy = canvas_w / cw, canvas_h / ch
    if tf.fit == "stretch":
        kx, ky = sx, sy
    elif tf.fit == "fill":
        kx = ky = max(sx, sy)
    else:
        kx = ky = min(sx, sy)
    dw, dh = _even(cw * kx * tf.scale), _even(ch * ky * tf.scale)
    rot = float(tf.rotation) % 360.0
    if abs(rot) > 1e-6:
        a = math.radians(rot)
        lw = _even(abs(dw * math.cos(a)) + abs(dh * math.sin(a)))
        lh = _even(abs(dw * math.sin(a)) + abs(dh * math.cos(a)))
    else:
        lw, lh = dw, dh
    cx = canvas_w / 2 + tf.x * canvas_w
    cy = canvas_h / 2 + tf.y * canvas_h
    return Placement(cl, ct, cw, ch, dw, dh, rot, lw, lh, int(round(cx - lw / 2)), int(round(cy - lh / 2)), float(tf.opacity))


def fade_factor(t_rel: float, duration: float, fade_in: float, fade_out: float) -> float:
    """Multiplicador (0..1) da opacidade/áudio no instante t_rel dentro do clipe."""
    f = 1.0
    if fade_in > 0 and t_rel < fade_in:
        f = min(f, max(0.0, t_rel / fade_in))
    if fade_out > 0 and t_rel > duration - fade_out:
        f = min(f, max(0.0, (duration - t_rel) / fade_out))
    return f

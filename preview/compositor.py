"""COMPOSITOR DA PRÉVIA: lê o MODELO e monta o quadro do instante t, camada por camada (V1 embaixo ... V3 em cima).
Usa a MESMA geometria da exportação (render/layout.py): posição, escala, giro, recorte, opacidade e fades."""
from __future__ import annotations

import cv2
import numpy as np

from cache.manager import CacheManager
from editor.model import Clip, Project
from preview.frame_source import FrameSource
from render.layout import compute_placement, fade_factor
from render.textimage import text_png


class Compositor:
    def __init__(self, project: Project, frames: FrameSource, cache: CacheManager) -> None:
        self.p, self.frames, self.cache = project, frames, cache

    def layers_at(self, t: float) -> list[Clip]:
        q = 0.25 * self.p.settings.frame_dur
        out = []
        for tr in self.p.video_tracks_bottom_up():
            if tr.hidden:
                continue
            for c in self.p.clips_on(tr.id):
                if c.kind in ("video", "image", "text") and c.start - q <= t < c.end - q:
                    out.append(c)
        return out

    def render(self, t: float, out_w: int, out_h: int) -> np.ndarray:
        """Quadro BGR uint8 (out_h, out_w, 3)."""
        canvas = np.zeros((out_h, out_w, 3), np.uint8)
        for c in self.layers_at(t):
            self._draw(canvas, c, t, out_w, out_h)
        return canvas

    # ------------------------------------------------------------------
    def _source(self, c: Clip, t: float, out_w: int):
        """(imagem BGR/BGRA, largura/altura de referência para a geometria)"""
        m = self.p.media.get(c.media_id or "") if c.media_id else None
        if c.kind == "video":
            if not m:
                return None, 0, 0
            fr = self.frames.video_frame(m, c.src_in + (t - c.start) * c.speed)
            return fr, m.width, m.height
        if c.kind == "image":
            if not m:
                return None, 0, 0
            im = self.frames.image(m.path)
            return im, (im.shape[1] if im is not None else 0), (im.shape[0] if im is not None else 0)
        png = text_png(c.text or {}, self.p.settings.width, self.p.settings.height, self.cache)
        im = self.frames.image(str(png))
        if im is None:
            return None, 0, 0
        # o PNG do texto foi gerado na resolução do PROJETO; a geometria trabalha em frações, então basta a razão
        return im, im.shape[1], im.shape[0]

    def _draw(self, canvas: np.ndarray, c: Clip, t: float, W: int, H: int) -> None:
        img, rw, rh = self._source(c, t, W)
        if img is None or rw <= 0:
            return
        tf = c.transform
        fh, fw = img.shape[:2]
        # texto: o tamanho em tela é proporcional à tela do PROJETO; escalamos para a tela da prévia
        if c.kind == "text":
            k = W / max(1, self.p.settings.width)
            rw, rh = int(rw * k), int(rh * k)
        pl = compute_placement(rw, rh, W, H, tf)
        sx, sy = fw / rw, fh / rh                                   # razão entre o arquivo lido (proxy) e a mídia de referência
        x0, y0 = int(round(pl.crop_x * sx)), int(round(pl.crop_y * sy))
        x1, y1 = int(round((pl.crop_x + pl.crop_w) * sx)), int(round((pl.crop_y + pl.crop_h) * sy))
        crop = img[max(0, y0):max(y0 + 1, y1), max(0, x0):max(x0 + 1, x1)]
        if crop.size == 0:
            return
        interp = cv2.INTER_AREA if pl.dest_w < crop.shape[1] else cv2.INTER_LINEAR
        layer = cv2.resize(crop, (pl.dest_w, pl.dest_h), interpolation=interp)
        alpha = None
        if layer.shape[2] == 4:
            alpha = layer[..., 3].astype(np.float32) / 255.0
            layer = layer[..., :3]
        op = pl.opacity * fade_factor(t - c.start, c.duration, c.fade_in, c.fade_out)
        if abs(pl.rotation) > 1e-6:
            a = np.ones(layer.shape[:2], np.float32) if alpha is None else alpha
            M = cv2.getRotationMatrix2D((pl.dest_w / 2, pl.dest_h / 2), -pl.rotation, 1.0)     # horário, como o filtro rotate
            M[0, 2] += (pl.layer_w - pl.dest_w) / 2
            M[1, 2] += (pl.layer_h - pl.dest_h) / 2
            layer = cv2.warpAffine(layer, M, (pl.layer_w, pl.layer_h), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0))
            alpha = cv2.warpAffine(a, M, (pl.layer_w, pl.layer_h), flags=cv2.INTER_LINEAR, borderValue=0)
        self._blend(canvas, layer, alpha, op, pl.x, pl.y)

    @staticmethod
    def _blend(canvas: np.ndarray, layer: np.ndarray, alpha: np.ndarray | None, op: float, x: int, y: int) -> None:
        H, W = canvas.shape[:2]
        lh, lw = layer.shape[:2]
        cx0, cy0, cx1, cy1 = max(x, 0), max(y, 0), min(x + lw, W), min(y + lh, H)
        if cx1 <= cx0 or cy1 <= cy0 or op <= 0:
            return
        roi = canvas[cy0:cy1, cx0:cx1]
        lay = layer[cy0 - y:cy1 - y, cx0 - x:cx1 - x]
        if alpha is None:
            if op >= 0.999:
                roi[:] = lay
            else:
                cv2.addWeighted(roi, 1.0 - op, lay, op, 0, dst=roi)
        else:
            a = (alpha[cy0 - y:cy1 - y, cx0 - x:cx1 - x] * op)[..., None]
            roi[:] = (roi.astype(np.float32) * (1.0 - a) + lay.astype(np.float32) * a + 0.5).astype(np.uint8)


class SourceMonitor:
    """Mostra um instante de UM arquivo de mídia (monitor de fonte), com a mesma API do Compositor (render(t, w, h)).
    Usado para pré-visualizar um momento da análise sem alterar a timeline."""

    def __init__(self, project: Project, frames: FrameSource, media_id: str = "", offset: float = 0.0) -> None:
        self.p, self.frames = project, frames
        self.media_id, self.offset = media_id, offset

    def render(self, t: float, out_w: int, out_h: int) -> np.ndarray:
        canvas = np.zeros((out_h, out_w, 3), np.uint8)
        m = self.p.media.get(self.media_id)
        if not m or m.kind != "video":
            return canvas
        fr = self.frames.video_frame(m, self.offset + t)
        if fr is None:
            return canvas
        from editor.model import Transform
        pl = compute_placement(m.width, m.height, out_w, out_h, Transform())
        layer = cv2.resize(fr, (pl.dest_w, pl.dest_h), interpolation=cv2.INTER_AREA if pl.dest_w < fr.shape[1] else cv2.INTER_LINEAR)
        Compositor._blend(canvas, layer, None, 1.0, pl.x, pl.y)
        return canvas

"""Desenha a lista de primitivas da cena com Pillow (SÓ para testes, capturas de documentação e diagnóstico — o aplicativo usa QPainter)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app import paths
from timeline import scene as S

_FONTS: dict = {}


def _font(size: float, bold: bool):
    key = (round(size), bold)
    if key not in _FONTS:
        cands = [paths.resource_path("fonts", "Inter-Bold.otf" if bold else "Inter-Regular.otf"),
                 Path("/usr/share/fonts/opentype/inter/Inter-Bold.otf" if bold else "/usr/share/fonts/opentype/inter/Inter-Regular.otf"),
                 Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
        for c in cands:
            if c.exists():
                _FONTS[key] = ImageFont.truetype(str(c), int(round(size * 1.12)))
                break
        else:
            _FONTS[key] = ImageFont.load_default()
    return _FONTS[key]


def _rgba(hexcol: str | None, alpha: float = 1.0):
    if not hexcol:
        return None
    h = hexcol.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(round(255 * alpha)))


def render(prims: list, width: int, height: int) -> Image.Image:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    clips: list[tuple[int, int, int, int]] = []

    def layer() -> tuple[Image.Image, ImageDraw.ImageDraw]:
        ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        return ov, ImageDraw.Draw(ov)

    def commit(ov: Image.Image) -> None:
        nonlocal img
        if clips:
            x, y, w, h = clips[-1]
            mask = Image.new("L", (width, height), 0)
            ImageDraw.Draw(mask).rectangle((x, y, x + w - 1, y + h - 1), fill=255)
            a = ov.getchannel("A")
            from PIL import ImageChops
            ov.putalpha(ImageChops.multiply(a, mask))
        img = Image.alpha_composite(img, ov)

    for p in prims:
        if isinstance(p, S.Push):
            clips.append((int(p.x), int(p.y), max(1, int(p.w)), max(1, int(p.h))))
        elif isinstance(p, S.Pop):
            clips.pop()
        elif isinstance(p, S.Rect):
            ov, d = layer()
            box = (p.x, p.y, p.x + p.w - 1, p.y + p.h - 1)
            fill, stroke = _rgba(p.fill, p.alpha), _rgba(p.stroke, p.alpha)
            if p.radius > 0:
                d.rounded_rectangle(box, radius=p.radius, fill=fill, outline=stroke, width=max(1, int(round(p.sw))))
            else:
                d.rectangle(box, fill=fill, outline=stroke, width=max(1, int(round(p.sw))))
            commit(ov)
        elif isinstance(p, S.Line):
            ov, d = layer()
            col = _rgba(p.color, p.alpha)
            if p.dash:
                n = max(1, int(max(abs(p.x1 - p.x0), abs(p.y1 - p.y0)) // 6))
                for i in range(0, n, 2):
                    t0, t1 = i / n, min(1, (i + 1) / n)
                    d.line((p.x0 + (p.x1 - p.x0) * t0, p.y0 + (p.y1 - p.y0) * t0, p.x0 + (p.x1 - p.x0) * t1, p.y0 + (p.y1 - p.y0) * t1), fill=col, width=int(max(1, p.w)))
            else:
                d.line((p.x0, p.y0, p.x1, p.y1), fill=col, width=int(max(1, round(p.w))))
            commit(ov)
        elif isinstance(p, S.Text):
            ov, d = layer()
            f = _font(p.size, p.bold)
            txt = p.text
            if p.max_w > 0 and d.textlength(txt, font=f) > p.max_w:
                while len(txt) > 1 and d.textlength(txt + "…", font=f) > p.max_w:
                    txt = txt[:-1]
                txt += "…"
            w = d.textlength(txt, font=f)
            x = p.x - (w / 2 if p.anchor == "c" else w if p.anchor == "r" else 0)
            d.text((x, p.y), txt, font=f, fill=_rgba(p.color, p.alpha))
            commit(ov)
        elif isinstance(p, S.Wave):
            ov, d = layer()
            n = len(p.maxs)
            mid = p.y + p.h / 2
            for i in range(n):
                x = p.x + i * p.w / max(n, 1)
                d.line((x, mid - p.maxs[i] * p.h / 2, x, mid - p.mins[i] * p.h / 2 + 1), fill=_rgba(p.color, p.alpha), width=max(1, int(p.w / max(n, 1))))
            commit(ov)
        elif isinstance(p, S.Img):
            ov, d = layer()
            try:
                with Image.open(p.path) as im:
                    im = im.convert("RGBA").resize((max(1, int(p.w)), max(1, int(p.h))))
                    if p.alpha < 1:
                        im.putalpha(im.getchannel("A").point(lambda v: int(v * p.alpha)))
                    ov.paste(im, (int(p.x), int(p.y)))
            except Exception:
                pass
            commit(ov)
        elif isinstance(p, S.Poly):
            ov, d = layer()
            d.polygon(p.pts, fill=_rgba(p.fill, p.alpha))
            commit(ov)
        elif isinstance(p, S.Icon):
            ov, d = layer()
            c = _rgba(p.color, p.alpha)
            r = (p.x, p.y, p.x + p.size, p.y + p.size)
            d.ellipse(r, outline=c, width=2) if p.name in ("speaker", "eye", "eye_off", "mute") else d.rectangle(r, outline=c, width=2)
            commit(ov)
    return img.convert("RGB")

"""Texto -> PNG transparente (Pillow). O mesmo PNG alimenta a prévia e a exportação (acentos e fontes iguais nos dois)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app import paths
from cache.manager import CacheManager

_FONT_CANDIDATES = {
    "Inter": ["Inter-Bold.otf", "Inter-SemiBold.otf", "Inter-Regular.otf"],
}
_SYSTEM = [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf",
           "/usr/share/fonts/opentype/inter/Inter-Bold.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def find_font(name: str, bold: bool) -> str | None:
    for fn in _FONT_CANDIDATES.get(name, []):
        p = paths.resource_path("fonts", fn)
        if p.exists():
            if bold and "Regular" in fn:
                continue
            return str(p)
    for s in _SYSTEM:
        if Path(s).exists():
            return s
    return None


def _hex(c: str, default=(255, 255, 255, 255)):
    c = (c or "").lstrip("#")
    try:
        if len(c) == 6:
            return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
        if len(c) == 8:
            return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4, 6))
    except ValueError:
        pass
    return default


def text_png(spec: dict, canvas_w: int, canvas_h: int, cache: CacheManager) -> Path:
    """Renderiza o texto na RESOLUÇÃO DA TELA (largura da tela) e devolve o caminho do PNG (cacheado por conteúdo)."""
    key = hashlib.sha1(json.dumps([spec, canvas_w, canvas_h], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    out = cache.text_image(key)
    if out.exists():
        return out
    size = max(10, int(spec.get("size", 0.085) * canvas_h))
    fpath = find_font(spec.get("font", "Inter"), bool(spec.get("bold", True)))
    font = ImageFont.truetype(fpath, size) if fpath else ImageFont.load_default()
    content = str(spec.get("content", "")) or " "
    max_w = int(canvas_w * 0.9)
    lines: list[str] = []
    probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    for para in content.split("\n"):
        cur = ""
        for word in para.split(" "):
            test = (cur + " " + word).strip()
            if probe.textlength(test, font=font) <= max_w or not cur:
                cur = test
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    line_h = int(size * 1.22)
    w = int(min(max_w, max(probe.textlength(l, font=font) for l in lines))) + size
    h = line_h * len(lines) + size // 2
    img = Image.new("RGBA", (max(w, 8), max(h, 8)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bg = spec.get("bg") or ""
    if bg:
        d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=size // 4, fill=_hex(bg, (0, 0, 0, 160)))
    color = _hex(spec.get("color", "#FFFFFF"))
    for i, line in enumerate(lines):
        lw = d.textlength(line, font=font)
        x = {"left": size // 2, "right": img.width - lw - size // 2}.get(spec.get("align", "center"), (img.width - lw) / 2)
        y = size // 4 + i * line_h
        if spec.get("outline", True):
            d.text((x, y), line, font=font, fill=(0, 0, 0, 255), stroke_width=max(2, size // 14), stroke_fill=(0, 0, 0, 255))
        d.text((x, y), line, font=font, fill=color)
    tmp = out.with_suffix(".tmp.png")
    img.save(tmp, "PNG")
    tmp.replace(out)
    return out

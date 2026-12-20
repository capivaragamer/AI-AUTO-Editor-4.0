"""Miniaturas (biblioteca) e faixas de quadros (timeline), geradas em segundo plano e guardadas em cache."""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageStat

from app.errors import MediaError
from app.tasks import CancelToken
from cache.manager import CacheManager
from editor.model import MediaRef
from media import ffmpeg_tools as ff


def _brightness(path: Path) -> float:
    try:
        with Image.open(path) as im:
            return ImageStat.Stat(im.convert("L")).mean[0]
    except Exception:
        return 0.0


def make_thumbnail(media: MediaRef, cache: CacheManager, width: int = 320, token: CancelToken | None = None) -> Path | None:
    """Miniatura da biblioteca. Para vídeo escolhe um quadro que não seja escuro."""
    out = cache.thumb(media.fingerprint or media.id)
    if out.exists() and out.stat().st_size > 0:
        return out
    if media.kind == "audio":
        return None                                    # a biblioteca desenha a waveform
    base = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    vf = f"scale={width}:-2:flags=bicubic"
    if media.kind == "image":
        ff.run(base + ["-i", media.path, "-vf", vf, "-frames:v", "1", "-q:v", "3", str(out)], timeout=60)
        return out if out.exists() else None
    best, best_b = None, -1.0
    tmp = out.with_suffix(".try.jpg")
    for frac in (0.12, 0.35, 0.6, 0.0):
        if token:
            token.check()
        t = max(0.0, min(media.duration * frac, max(0.0, media.duration - 0.2)))
        try:
            ff.run(base + ["-ss", f"{t:.3f}", "-i", media.path, "-vf", vf, "-frames:v", "1", "-q:v", "3", str(tmp)], timeout=60)
        except MediaError:
            continue
        b = _brightness(tmp)
        if b > best_b:
            best_b = b
            tmp.replace(out)
            best = out
        if b > 18:
            break
    tmp.unlink(missing_ok=True)
    return best


# ---------------------------------------------------------------- faixa de quadros para a timeline
STRIP_H = 90


def strip_step(duration: float) -> float:
    return 1.0 if duration <= 600 else (2.0 if duration <= 3600 else 4.0)


def strip_info(media: MediaRef, cache: CacheManager) -> dict | None:
    f = cache.strip_dir(media.fingerprint or media.id) / "strip.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def strip_frame(media: MediaRef, cache: CacheManager, src_time: float) -> Path | None:
    """Quadro da faixa mais próximo de `src_time` (None se a faixa ainda não existe)."""
    info = strip_info(media, cache)
    if not info:
        return None
    i = max(0, min(info["count"] - 1, int(round(src_time / info["step"]))))
    p = cache.strip_dir(media.fingerprint or media.id) / f"{i:06d}.jpg"
    return p if p.exists() else None


def make_strip(media: MediaRef, cache: CacheManager, token: CancelToken | None = None, progress=None) -> bool:
    """Uma passada do FFmpeg gera um quadro a cada `step` segundos (prioridade baixa: o PC continua utilizável)."""
    if media.kind != "video" or media.duration <= 0:
        return False
    if strip_info(media, cache):
        return True
    d = cache.strip_dir(media.fingerprint or media.id)
    d.mkdir(parents=True, exist_ok=True)
    step = strip_step(media.duration)
    for old in d.glob("*.jpg"):
        old.unlink(missing_ok=True)
    args = ["-v", "error", "-i", media.path, "-an", "-sn", "-vf", f"fps=1/{step},scale=-2:{STRIP_H}:flags=fast_bilinear",
            "-q:v", "6", "-start_number", "0", str(d / "%06d.jpg")]
    ff.run_with_progress(args, media.duration, token, (lambda f: progress(f)) if progress else None, low_priority=True)
    count = len(list(d.glob("*.jpg")))
    if count == 0:
        return False
    (d / "strip.json").write_text(json.dumps({"step": step, "count": count, "h": STRIP_H}), encoding="utf-8")
    return True

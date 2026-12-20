"""Proxies de prévia: cópia leve (540p, sem áudio, GOP curto) para a prévia ficar fluida. A exportação usa SEMPRE o original."""
from __future__ import annotations

from pathlib import Path

from app.settings import ProxySettings
from app.tasks import CancelToken
from cache.manager import CacheManager
from editor.model import MediaRef
from media import ffmpeg_tools as ff


def needs_proxy(media: MediaRef, cfg: ProxySettings) -> bool:
    if media.kind != "video" or not cfg.auto:
        return False
    heavy_codec = media.video_codec in ("hevc", "h265", "av1", "prores", "vp9", "mpeg2video")
    deep_color = "10" in (media.pix_fmt or "") or "12" in (media.pix_fmt or "")
    return (media.height > cfg.when_taller_than or heavy_codec or deep_color or media.is_vfr or media.hdr
            or media.fps > 61 or media.bitrate > 60_000_000)


def proxy_for(media: MediaRef, cache: CacheManager, height: int) -> Path | None:
    p = cache.proxy(media.fingerprint or media.id, height)
    return p if p.exists() and p.stat().st_size > 0 else None


def make_proxy(media: MediaRef, cache: CacheManager, height: int = 540, token: CancelToken | None = None,
               progress=None, use_nvenc: bool = False) -> Path:
    out = cache.proxy(media.fingerprint or media.id, height)
    if out.exists() and out.stat().st_size > 0:
        return out
    tmp = out.with_suffix(".part.mp4")
    fps = media.fps if media.fps > 0 else 30.0
    vf = f"fps={fps:.5f},scale=-2:{height}:flags=fast_bilinear,format=yuv420p"
    if use_nvenc and "h264_nvenc" in ff.list_encoders():
        enc = ["-c:v", "h264_nvenc", "-preset", "p1", "-rc", "vbr", "-cq", "30", "-b:v", "0", "-bf", "0", "-g", "12"]
    else:
        enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-bf", "0", "-g", "12", "-keyint_min", "12", "-sc_threshold", "0"]
    args = ["-v", "error", "-i", media.path, "-an", "-sn", "-vf", vf, *enc, "-movflags", "+faststart", "-f", "mp4", str(tmp)]
    try:
        ff.run_with_progress(args, media.duration, token, progress, low_priority=True)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return out

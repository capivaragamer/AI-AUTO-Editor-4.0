"""Leitura de metadados com ffprobe -> MediaRef."""
from __future__ import annotations

import json
import os
import time
from fractions import Fraction
from pathlib import Path

from app.errors import MediaError
from editor.model import MediaRef, new_id
from media import ffmpeg_tools as ff
from media.fingerprint import fingerprint

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".mts", ".m2ts", ".flv", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv", ".gif"}
AUDIO_EXTS = {".mp3", ".wav", ".aac", ".flac", ".m4a", ".ogg", ".opus", ".wma", ".aiff", ".aif", ".mka"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".jfif"}
IMAGE_FORMATS = {"image2", "png_pipe", "jpeg_pipe", "webp_pipe", "bmp_pipe", "tiff_pipe", "jpeg_2000_pipe", "pam_pipe", "ppm_pipe"}


def classify_ext(path: str | Path) -> str | None:
    e = Path(path).suffix.lower()
    if e in VIDEO_EXTS:
        return "video"
    if e in AUDIO_EXTS:
        return "audio"
    if e in IMAGE_EXTS:
        return "image"
    return None


def _frac(s: str | None) -> float:
    try:
        if not s or s == "0/0":
            return 0.0
        return float(Fraction(s))
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe_media(path: str | Path, with_fingerprint: bool = True) -> MediaRef:
    path = Path(path)
    if not path.exists():
        raise MediaError(f"O arquivo não existe:\n{path}")
    if path.is_dir():
        raise MediaError("Isto é uma pasta, não um arquivo de mídia.")
    try:
        r = ff.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], timeout=60)
        info = json.loads(r.stdout or "{}")
    except MediaError as exc:
        raise MediaError(f"Não consegui ler “{path.name}”. O arquivo pode estar corrompido ou não ser uma mídia.", exc.detail) from exc
    except ValueError as exc:
        raise MediaError(f"Resposta inválida do ffprobe para “{path.name}”.", str(exc)) from exc
    streams = info.get("streams", [])
    fmt = info.get("format", {})
    vs = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    aus = [s for s in streams if s.get("codec_type") == "audio"]
    if not vs and not aus:
        raise MediaError(f"“{path.name}” não tem vídeo, imagem nem áudio que eu consiga usar.")
    v = vs[0] if vs else None
    a = aus[0] if aus else None
    fmt_name = fmt.get("format_name", "")
    ext_kind = classify_ext(path)
    is_image = bool(v) and not a and (ext_kind == "image" or fmt_name in IMAGE_FORMATS or
                                      (v.get("codec_name") in ("png", "mjpeg", "bmp", "tiff") and float(fmt.get("duration") or 0) <= 0.05 and ext_kind != "video"))
    kind = "image" if is_image else ("video" if v else "audio")
    dur = 0.0
    for cand in (fmt.get("duration"), (v or {}).get("duration"), (a or {}).get("duration")):
        try:
            if cand and float(cand) > 0:
                dur = float(cand)
                break
        except ValueError:
            pass
    fps = 0.0
    vfr = False
    if v and kind == "video":
        avg, rfr = _frac(v.get("avg_frame_rate")), _frac(v.get("r_frame_rate"))
        fps = avg or rfr
        vfr = bool(avg and rfr and abs(avg - rfr) / max(avg, rfr) > 0.02)
        if dur <= 0 and v.get("nb_frames") and fps:
            dur = float(v["nb_frames"]) / fps
    rot = 0
    if v:
        try:
            rot = int(float((v.get("tags") or {}).get("rotate", 0)))
        except ValueError:
            rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(round(float(sd["rotation"])))
    rot = rot % 360
    w, h = (int(v.get("width", 0)), int(v.get("height", 0))) if v else (0, 0)
    if rot in (90, 270):
        w, h = h, w
    hdr = bool(v) and v.get("color_transfer") in ("smpte2084", "arib-std-b67")

    def _start(st):
        try:
            return float((st or {}).get("start_time", 0) or 0)
        except ValueError:
            return 0.0
    audio_offset = (_start(a) - _start(v)) if (a and v and kind == "video") else 0.0
    if abs(audio_offset) > 5.0:                       # valor absurdo: ignora
        audio_offset = 0.0
    ref = MediaRef(
        id=new_id("m"), path=str(path), name=path.name, kind=kind, duration=dur if kind != "image" else 0.0,
        width=w, height=h, fps=fps, video_codec=(v or {}).get("codec_name", ""), audio_codec=(a or {}).get("codec_name", ""),
        pix_fmt=(v or {}).get("pix_fmt", ""), has_video=bool(v), has_audio=bool(a),
        sample_rate=int((a or {}).get("sample_rate", 0) or 0), channels=int((a or {}).get("channels", 0) or 0),
        size_bytes=os.path.getsize(path), bitrate=int(float(fmt.get("bit_rate") or 0)), rotation=rot,
        added=time.time(), is_vfr=vfr, hdr=hdr, audio_offset=round(audio_offset, 4))
    if with_fingerprint:
        ref.fingerprint = fingerprint(path)
    if kind == "audio":
        ref.audio_role = "sfx" if 0 < dur <= 8 else "music"
    return ref

"""Presets de exportação e escolha do codificador (NVENC quando funciona de verdade; CPU como alternativa segura)."""
from __future__ import annotations

from dataclasses import dataclass

RESOLUTIONS = {"720p": (1280, 720), "1080p": (1920, 1080), "1440p": (2560, 1440), "2160p": (3840, 2160)}
QUALITY_LABELS = {"max": "Máxima (arquivo grande)", "high": "Alta", "balanced": "Equilibrada", "small": "Compacta"}
CRF = {"h264": {"max": 14, "high": 17, "balanced": 20, "small": 24}, "h265": {"max": 16, "high": 19, "balanced": 22, "small": 26}}
CQ = {"h264": {"max": 15, "high": 18, "balanced": 21, "small": 25}, "h265": {"max": 17, "high": 20, "balanced": 23, "small": 27}}
X264_PRESET = {"max": "slow", "high": "medium", "balanced": "medium", "small": "fast"}


@dataclass
class EncodeSettings:
    width: int = 1920
    height: int = 1080
    fps_num: int = 60
    fps_den: int = 1
    codec: str = "h264"               # h264 | h265
    encoder: str = "auto"             # auto | nvenc | cpu
    quality: str = "max"
    container: str = "mp4"            # mp4 | mkv | mov
    audio_kbps: int = 320
    bitrate_kbps: int = 0             # 0 = qualidade constante (CRF/CQ); >0 = VBR com este alvo
    chunk_seconds: float = 20.0

    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den

    @property
    def fps_str(self) -> str:
        return f"{self.fps_num}/{self.fps_den}" if self.fps_den != 1 else str(self.fps_num)


@dataclass
class ResolvedEncoder:
    name: str                         # libx264 | libx265 | h264_nvenc | hevc_nvenc
    gpu: bool
    note: str = ""


def resolve_encoder(s: EncodeSettings, nvenc_ok_h264: bool, nvenc_ok_hevc: bool, available: frozenset[str] | None = None) -> ResolvedEncoder:
    """NVENC só é usado se o teste real de codificação passou; caso contrário cai para a CPU e explica o motivo."""
    want_gpu = s.encoder in ("auto", "nvenc")
    gpu_name = "h264_nvenc" if s.codec == "h264" else "hevc_nvenc"
    cpu_name = "libx264" if s.codec == "h264" else "libx265"
    ok = nvenc_ok_h264 if s.codec == "h264" else nvenc_ok_hevc
    if want_gpu and ok and (available is None or gpu_name in available):
        return ResolvedEncoder(gpu_name, True)
    note = ""
    if s.encoder == "nvenc":
        note = "NVENC não está funcionando neste computador (driver/GPU); usei a CPU."
    if available is not None and cpu_name not in available:
        alt = "libx264" if "libx264" in available else None
        if alt:
            return ResolvedEncoder(alt, False, f"O codificador {cpu_name} não está neste FFmpeg; usei H.264 na CPU.")
    return ResolvedEncoder(cpu_name, False, note)


def video_args(enc: ResolvedEncoder, s: EncodeSettings, threads: int = 0, tag_709: bool = False) -> list[str]:
    gop = str(max(12, int(round(s.fps * 2))))
    codec = s.codec if enc.name in ("libx264", "h264_nvenc") and s.codec == "h264" else ("h265" if "265" in enc.name or "hevc" in enc.name else "h264")
    q = s.quality if s.quality in CRF["h264"] else "max"
    a: list[str]
    if enc.name == "libx264":
        a = ["-c:v", "libx264", "-preset", X264_PRESET[q], "-profile:v", "high", "-bf", "3"]
        a += ["-b:v", f"{s.bitrate_kbps}k", "-maxrate", f"{int(s.bitrate_kbps * 1.5)}k", "-bufsize", f"{s.bitrate_kbps * 2}k"] if s.bitrate_kbps else ["-crf", str(CRF["h264"][q])]
    elif enc.name == "libx265":
        a = ["-c:v", "libx265", "-preset", "slow" if q in ("max", "high") else "medium", "-tag:v", "hvc1", "-x265-params", "log-level=error"]
        a += ["-b:v", f"{s.bitrate_kbps}k"] if s.bitrate_kbps else ["-crf", str(CRF["h265"][q])]
    elif enc.name == "h264_nvenc":
        a = ["-c:v", "h264_nvenc", "-preset", "p7" if q in ("max", "high") else "p5", "-tune", "hq", "-profile:v", "high",
             "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "24", "-bf", "3"]
        a += ["-rc", "vbr", "-b:v", f"{s.bitrate_kbps}k", "-maxrate", f"{int(s.bitrate_kbps * 1.5)}k"] if s.bitrate_kbps else ["-rc", "vbr", "-cq", str(CQ["h264"][q]), "-b:v", "0"]
    else:  # hevc_nvenc
        a = ["-c:v", "hevc_nvenc", "-preset", "p7" if q in ("max", "high") else "p5", "-tune", "hq", "-tag:v", "hvc1",
             "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "24"]
        a += ["-rc", "vbr", "-b:v", f"{s.bitrate_kbps}k"] if s.bitrate_kbps else ["-rc", "vbr", "-cq", str(CQ["h265"][q]), "-b:v", "0"]
    a += ["-g", gop, "-pix_fmt", "yuv420p"]
    if tag_709:                       # só quando TUDO é HD (matriz 709): etiquetar errado desloca as cores
        a += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    if threads and not enc.gpu:
        a += ["-threads", str(threads)]
    return a

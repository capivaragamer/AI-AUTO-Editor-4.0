"""Detecção do hardware real: CPU, RAM, GPU NVIDIA/VRAM e se o NVENC FUNCIONA de verdade (mini-codificação de teste)."""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache

import psutil

from media import ffmpeg_tools as ff


@dataclass
class GpuInfo:
    name: str = ""
    vram_total_gb: float = 0.0
    driver: str = ""
    index: int = 0

    @property
    def present(self) -> bool:
        return bool(self.name)


@dataclass
class HardwareInfo:
    cpu_name: str = ""
    cores: int = 0
    threads: int = 0
    ram_total_gb: float = 0.0
    gpu: GpuInfo = field(default_factory=GpuInfo)
    nvenc_h264: bool = False
    nvenc_hevc: bool = False
    nvdec: bool = False
    ffmpeg_version: str = ""
    os_name: str = ""

    @property
    def short_cpu(self) -> str:
        n = re.sub(r"\(R\)|\(TM\)|CPU|Processor|\d+-Core|@.*$", "", self.cpu_name)
        return re.sub(r"\s+", " ", n).strip() or self.cpu_name

    @property
    def short_gpu(self) -> str:
        return re.sub(r"NVIDIA |GeForce ", "", self.gpu.name).strip() or "Sem GPU NVIDIA"


def cpu_name() -> str:
    try:
        if os.name == "nt":
            import winreg  # type: ignore
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or platform.machine()


def nvidia_smi_path() -> str | None:
    p = shutil.which("nvidia-smi")
    if p:
        return p
    for c in (r"C:\Windows\System32\nvidia-smi.exe", r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
        if os.path.exists(c):
            return c
    return None


def query_nvidia_smi(fields: str) -> list[list[str]] | None:
    exe = nvidia_smi_path()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, f"--query-gpu={fields}", "--format=csv,noheader,nounits"], capture_output=True, text=True,
                           timeout=6, creationflags=ff.NO_WINDOW)
        if r.returncode != 0 or not r.stdout.strip():
            return None
        return [[c.strip() for c in line.split(",")] for line in r.stdout.strip().splitlines()]
    except Exception:
        return None


def _nvml_gpu() -> GpuInfo | None:
    try:
        import pynvml  # type: ignore
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        name = pynvml.nvmlDeviceGetName(h)
        name = name.decode() if isinstance(name, bytes) else str(name)
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        drv = pynvml.nvmlSystemGetDriverVersion()
        drv = drv.decode() if isinstance(drv, bytes) else str(drv)
        return GpuInfo(name, mem.total / 2**30, drv, 0)
    except Exception:
        return None


def detect_gpu() -> GpuInfo:
    g = _nvml_gpu()
    if g:
        return g
    rows = query_nvidia_smi("name,memory.total,driver_version")
    if rows:
        try:
            return GpuInfo(rows[0][0], float(rows[0][1]) / 1024.0, rows[0][2], 0)
        except (ValueError, IndexError):
            pass
    return GpuInfo()


_probe_cache: dict[str, bool] = {}


def probe_encoder(encoder: str, force: bool = False) -> bool:
    """Testa de VERDADE: tenta codificar 0,3 s. Estar listado no FFmpeg não garante que a GPU/driver aceite."""
    if not force and encoder in _probe_cache:
        return _probe_cache[encoder]
    ok = False
    if encoder in ff.list_encoders():
        try:
            r = ff.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=black:s=320x240:r=30:d=0.3",
                        "-c:v", encoder, "-f", "null", "-"], timeout=25, check=False)
            ok = r.returncode == 0
        except Exception:
            ok = False
    _probe_cache[encoder] = ok
    return ok


def probe_nvdec() -> bool:
    try:
        r = ff.run(["ffmpeg", "-hide_banner", "-hwaccels"], timeout=15, check=False)
        return "cuda" in (r.stdout + r.stderr)
    except Exception:
        return False


@lru_cache(maxsize=1)
def detect_hardware() -> HardwareInfo:
    vm = psutil.virtual_memory()
    gpu = detect_gpu()
    info = HardwareInfo(
        cpu_name=cpu_name(), cores=psutil.cpu_count(logical=False) or (os.cpu_count() or 1),
        threads=psutil.cpu_count(logical=True) or (os.cpu_count() or 1), ram_total_gb=vm.total / 2**30, gpu=gpu,
        os_name=f"{platform.system()} {platform.release()}")
    try:
        info.ffmpeg_version = ff.ffmpeg_version()
        if gpu.present:                      # só vale testar NVENC se existe GPU NVIDIA
            info.nvenc_h264 = probe_encoder("h264_nvenc")
            info.nvenc_hevc = probe_encoder("hevc_nvenc")
            info.nvdec = probe_nvdec()
    except Exception:
        pass
    return info


def reset_detection() -> None:
    detect_hardware.cache_clear()
    _probe_cache.clear()

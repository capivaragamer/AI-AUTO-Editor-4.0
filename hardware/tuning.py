"""Perfil de desempenho (inclui o MODO TURBO) e governador que respeita os limites de CPU/RAM/VRAM."""
from __future__ import annotations

import time
from dataclasses import dataclass

from app.settings import Settings
from hardware.detect import HardwareInfo
from hardware.monitor import SystemMonitor


@dataclass
class Profile:
    turbo: bool
    ffmpeg_threads: int
    analysis_workers: int
    proxy_workers: int
    export_parallel_chunks: int
    whisper_device: str            # cuda | cpu
    whisper_compute: str           # float16 | int8_float16 | int8
    whisper_model: str
    use_nvenc: bool
    decode_hwaccel: bool
    low_priority: bool
    max_cpu_pct: int
    max_ram_gb: float
    max_vram_gb: float

    def describe(self) -> str:
        return (f"{'Turbo' if self.turbo else 'Normal'}: {self.ffmpeg_threads} threads FFmpeg, {self.analysis_workers} análises paralelas, "
                f"Whisper em {self.whisper_device.upper()} ({self.whisper_compute}), exportação {'NVENC' if self.use_nvenc else 'CPU'}")


def recommend_whisper(hw: HardwareInfo, vram_budget_gb: float, requested: str = "auto") -> tuple[str, str, str]:
    """(modelo, dispositivo, compute_type) conforme a VRAM disponível para a IA."""
    gpu_ok = hw.gpu.present and vram_budget_gb >= 2.0
    if gpu_ok:
        if requested != "auto":
            model = requested
        elif vram_budget_gb >= 5.5:
            model = "large-v3-turbo"        # rápido e preciso; ~3 GB em float16
        elif vram_budget_gb >= 3.0:
            model = "small"
        else:
            model = "base"
        compute = "float16" if vram_budget_gb >= 4.0 else "int8_float16"
        return model, "cuda", compute
    model = requested if requested != "auto" else ("small" if hw.threads >= 8 else "base")
    return model, "cpu", "int8"


def build_profile(hw: HardwareInfo, cfg: Settings) -> Profile:
    perf = cfg.performance
    threads = max(1, hw.threads)
    cap = max(1, int(threads * perf.max_cpu_percent / 100))
    ram_cap = min(perf.max_ram_gb, hw.ram_total_gb * 0.7) if hw.ram_total_gb else perf.max_ram_gb
    vram_cap = min(perf.max_vram_gb, max(0.0, hw.gpu.vram_total_gb - 1.0)) if hw.gpu.present else 0.0
    turbo = perf.turbo
    if perf.analysis_workers > 0:
        workers = perf.analysis_workers
    else:
        workers = 3 if turbo else 2
        workers = max(1, min(workers, int(ram_cap // 3) or 1, max(1, threads // 3)))
    ffthreads = max(2, cap if turbo else max(2, threads // 2))
    model, dev, comp = recommend_whisper(hw, vram_cap, cfg.ai.whisper_model)
    nvenc = hw.nvenc_h264 and cfg.export.encoder in ("auto", "nvenc")
    return Profile(turbo=turbo, ffmpeg_threads=min(ffthreads, threads), analysis_workers=workers,
                   proxy_workers=2 if turbo and threads >= 8 else 1,
                   export_parallel_chunks=2 if (turbo and nvenc) else 1,
                   whisper_device=dev, whisper_compute=comp, whisper_model=model, use_nvenc=nvenc,
                   decode_hwaccel=bool(perf.decode_hwaccel and hw.nvdec), low_priority=perf.background_priority and not turbo,
                   max_cpu_pct=perf.max_cpu_percent, max_ram_gb=ram_cap, max_vram_gb=vram_cap)


class Governor:
    """Controle cooperativo: tarefas longas chamam pace() entre blocos. Se o PC passou do limite configurado,
    a tarefa cede tempo (dorme um pouco) — assim o computador continua utilizável durante a análise/exportação."""

    def __init__(self, monitor: SystemMonitor | None, profile: Profile) -> None:
        self.monitor = monitor
        self.profile = profile
        self.throttled_seconds = 0.0

    def overloaded(self) -> str:
        if not self.monitor:
            return ""
        t = self.monitor.latest()
        p = self.profile
        if t.cpu_pct is not None and t.cpu_pct > p.max_cpu_pct + 5:
            return "cpu"
        if t.ram_used_gb is not None and t.ram_used_gb > p.max_ram_gb:
            return "ram"
        if t.vram_used_gb is not None and p.max_vram_gb and t.vram_used_gb > p.max_vram_gb + 1.2:
            return "vram"
        return ""

    def pace(self, token=None, max_sleep: float = 0.25) -> None:
        why = self.overloaded()
        if not why:
            return
        t0 = time.time()
        if token is not None:
            token.wait(max_sleep)
            token.check()
        else:
            time.sleep(max_sleep)
        self.throttled_seconds += time.time() - t0

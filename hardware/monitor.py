"""Telemetria REAL em segundo plano. Sensor indisponível = None (a interface mostra “—”): nada é inventado."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import psutil

from hardware.detect import query_nvidia_smi

log = logging.getLogger("aae.monitor")


@dataclass
class Telemetry:
    cpu_pct: float | None = None
    ram_pct: float | None = None
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    gpu_pct: float | None = None
    vram_used_gb: float | None = None
    vram_total_gb: float | None = None
    gpu_temp_c: float | None = None
    encoder_pct: float | None = None
    cpu_temp_c: float | None = None
    stamp: float = 0.0


class GpuSensor:
    """NVML se existir; senão nvidia-smi (mais lento, consultado com menos frequência)."""

    def __init__(self) -> None:
        self._nvml = None
        self._handle = None
        self._smi_last = 0.0
        self._smi_cache: dict = {}
        try:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            self._nvml = pynvml
        except Exception:
            self._nvml = None

    def read(self) -> dict:
        if self._nvml:
            n, h = self._nvml, self._handle
            out: dict = {}
            try:
                u = n.nvmlDeviceGetUtilizationRates(h)
                out["gpu_pct"] = float(u.gpu)
            except Exception:
                pass
            try:
                m = n.nvmlDeviceGetMemoryInfo(h)
                out["vram_used_gb"], out["vram_total_gb"] = m.used / 2**30, m.total / 2**30
            except Exception:
                pass
            try:
                out["gpu_temp_c"] = float(n.nvmlDeviceGetTemperature(h, n.NVML_TEMPERATURE_GPU))
            except Exception:
                pass
            try:
                out["encoder_pct"] = float(n.nvmlDeviceGetEncoderUtilization(h)[0])
            except Exception:
                pass
            return out
        now = time.time()
        if now - self._smi_last < 3.0:
            return self._smi_cache
        self._smi_last = now
        rows = query_nvidia_smi("utilization.gpu,memory.used,memory.total,temperature.gpu,utilization.encoder")
        out = {}
        if rows:
            try:
                r = rows[0]
                out = {"gpu_pct": float(r[0]), "vram_used_gb": float(r[1]) / 1024, "vram_total_gb": float(r[2]) / 1024,
                       "gpu_temp_c": float(r[3])}
                try:
                    out["encoder_pct"] = float(r[4])
                except (ValueError, IndexError):
                    pass
            except (ValueError, IndexError):
                out = {}
        self._smi_cache = out
        return out


class SystemMonitor:
    def __init__(self, interval: float = 1.5, gpu_sensor=None, enable_gpu: bool = True) -> None:
        self.interval = interval
        self._gpu = gpu_sensor if gpu_sensor is not None else (GpuSensor() if enable_gpu else None)
        self._latest = Telemetry()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._listeners: list = []

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        psutil.cpu_percent(interval=None)       # primeira leitura descartável
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="aae-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)
            if thread.is_alive():
                log.error("thread de telemetria não encerrou dentro de 5 segundos")

    def add_listener(self, fn) -> None:
        self._listeners.append(fn)

    def latest(self) -> Telemetry:
        return self._latest

    def sample(self) -> Telemetry:
        vm = psutil.virtual_memory()
        t = Telemetry(cpu_pct=psutil.cpu_percent(interval=None), ram_pct=vm.percent, ram_used_gb=(vm.total - vm.available) / 2**30,
                      ram_total_gb=vm.total / 2**30, stamp=time.time())
        try:
            temps = psutil.sensors_temperatures()           # só existe em alguns sistemas; no Windows costuma faltar
            for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
                if key in temps and temps[key]:
                    t.cpu_temp_c = float(temps[key][0].current)
                    break
        except (AttributeError, Exception):
            pass
        if self._gpu:
            try:
                for k, v in self._gpu.read().items():
                    setattr(t, k, v)
            except Exception:
                pass
        return t

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._latest = self.sample()
                for fn in list(self._listeners):
                    fn(self._latest)
            except Exception:
                log.exception("falha ao atualizar a telemetria")
            self._stop.wait(self.interval)

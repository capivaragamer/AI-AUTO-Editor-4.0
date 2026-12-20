import unittest

from tests.helpers import Base
from ai.catalog import VISION_MODELS, catalog
from app.settings import Settings
from app.context import AppContext
from hardware.detect import GpuInfo, HardwareInfo, detect_hardware, probe_encoder
from hardware.gpu_gate import GpuGate
from hardware.monitor import SystemMonitor, Telemetry
from hardware.tuning import Governor, build_profile, recommend_whisper


class FakeGpu:
    def read(self):
        return {"gpu_pct": 18.0, "vram_used_gb": 2.5, "vram_total_gb": 8.0, "gpu_temp_c": 63.0, "encoder_pct": 40.0}


class HwTests(Base):
    def rtx3070(self):
        return HardwareInfo(cpu_name="AMD Ryzen 5 5600X 6-Core Processor", cores=6, threads=12, ram_total_gb=32.0,
                            gpu=GpuInfo("NVIDIA GeForce RTX 3070", 8.0, "560.0"), nvenc_h264=True, nvenc_hevc=True, nvdec=True)

    def test_detect_runs_without_gpu_and_is_honest(self):
        hw = detect_hardware()
        self.assertGreaterEqual(hw.threads, 1)
        self.assertGreater(hw.ram_total_gb, 0.5)
        if not hw.gpu.present:                       # neste ambiente não há GPU: NVENC não pode ser anunciado
            self.assertFalse(hw.nvenc_h264)

    def test_nvenc_probe_is_a_real_encode(self):
        # No sandbox não há GPU NVIDIA: a sonda precisa FALHAR (listado no FFmpeg != funcional).
        hw = detect_hardware()
        if not hw.gpu.present:
            self.assertFalse(probe_encoder("h264_nvenc", force=True))
        self.assertTrue(probe_encoder("libx264", force=True))

    def test_monitor_never_invents_sensors(self):
        m = SystemMonitor(gpu_sensor=None, enable_gpu=False)
        t = m.sample()
        self.assertIsNotNone(t.cpu_pct)
        self.assertIsNone(t.gpu_pct)
        self.assertIsNone(t.vram_used_gb)
        self.assertIsNone(t.gpu_temp_c)
        m2 = SystemMonitor(gpu_sensor=FakeGpu())
        t2 = m2.sample()
        self.assertEqual((t2.gpu_pct, t2.gpu_temp_c, t2.encoder_pct), (18.0, 63.0, 40.0))

    def test_profile_turbo_differs_and_respects_limits(self):
        cfg = Settings()
        hw = self.rtx3070()
        normal = build_profile(hw, cfg)
        cfg.performance.turbo = True
        turbo = build_profile(hw, cfg)
        self.assertGreater(turbo.ffmpeg_threads, normal.ffmpeg_threads)
        self.assertLessEqual(turbo.ffmpeg_threads, int(12 * cfg.performance.max_cpu_percent / 100) + 1)
        self.assertLessEqual(turbo.max_vram_gb, 7.0)                 # reserva VRAM para o Windows
        self.assertTrue(turbo.use_nvenc)
        self.assertEqual(turbo.export_parallel_chunks, 2)
        self.assertEqual(normal.export_parallel_chunks, 1)
        self.assertEqual(turbo.whisper_device, "cuda")

    def test_whisper_recommendation(self):
        hw = self.rtx3070()
        self.assertEqual(recommend_whisper(hw, 6.5, "auto")[:2], ("large-v3-turbo", "cuda"))
        self.assertEqual(recommend_whisper(hw, 3.2, "auto")[0], "small")
        self.assertEqual(recommend_whisper(hw, 6.5, "medium")[0], "medium")
        cpu_hw = HardwareInfo(threads=12)
        self.assertEqual(recommend_whisper(cpu_hw, 0, "auto"), ("small", "cpu", "int8"))

    def test_governor_throttles_only_when_overloaded(self):
        class Mon:
            def __init__(self, cpu): self.t = Telemetry(cpu_pct=cpu, ram_used_gb=4)
            def latest(self): return self.t
        prof = build_profile(self.rtx3070(), Settings())
        calm = Governor(Mon(30), prof)
        calm.pace()
        self.assertEqual(calm.throttled_seconds, 0.0)
        busy = Governor(Mon(99), prof)
        busy.pace(max_sleep=0.02)
        self.assertGreater(busy.throttled_seconds, 0.0)
        self.assertEqual(busy.overloaded(), "cpu")

    def test_qwen3_vl_models_are_catalogued_and_flagged_for_vram(self):
        class FakeOllama:
            def installed_models(self):
                return [{"name": VISION_MODELS[0][1]}]
        entries = catalog(self.rtx3070(), 6.5, FakeOllama())
        vision = [m for m in entries if m.kind in ("vision", "thinking")]
        self.assertEqual(len(vision), 2)
        self.assertTrue(vision[0].installed)
        self.assertFalse(vision[1].installed)
        self.assertEqual(vision[1].kind, "thinking")
        self.assertEqual(vision[0].compat, "pesado")
        self.assertIn("projetor visual", vision[0].note)

    def test_yolo11x_is_available_in_model_catalog(self):
        class FakeOllama:
            def installed_models(self): return []
        entries = catalog(self.rtx3070(), 6.5, FakeOllama())
        yolo = next(m for m in entries if m.kind == "yolo")
        self.assertEqual(yolo.key, "yolo11x")
        self.assertEqual(yolo.vram_gb, 2.2)
        self.assertFalse(yolo.installed)

    def test_app_registers_ollama_unloaders_before_first_analysis(self):
        class FakeClient:
            def __init__(self, name, events):
                self.name, self.events = name, events
            def unload(self):
                self.events.append(self.name)
        events = []
        ctx = AppContext.__new__(AppContext)
        ctx.gate = GpuGate()
        ctx.ollama = FakeClient("contexto", events)
        ctx.ollama_vision = FakeClient("visao", events)
        ctx.ollama_thinking = FakeClient("thinking", events)
        ctx._register_ollama_unloaders()
        with ctx.gate.use("nvenc"):
            self.assertEqual(ctx.gate.owner, "nvenc")
        self.assertCountEqual(events, ["contexto", "visao", "thinking"])

    def test_gpu_gate_unloads_other_owner(self):
        g, log = GpuGate(), []
        g.register_unloader("ollama", lambda: log.append("ollama descarregado"))
        with g.use("whisper"):
            self.assertEqual(g.owner, "whisper")
        self.assertEqual(log, ["ollama descarregado"])


if __name__ == "__main__":
    unittest.main()

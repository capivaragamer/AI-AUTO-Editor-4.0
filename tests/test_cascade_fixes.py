from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from analysis.signals_visual import VisualFeatures, visual_events
from app.tasks import CancelToken
from cache.manager import CacheManager, KINDS
from editor.model import MediaRef, Project
from history.store import UsageHistory
from projects.autosave import AutoSaver
from render.exporter import Exporter


class _FailingIO:
    def save_async(self, project, backup=False):
        fut = Future()
        fut.set_exception(OSError("disco temporariamente indisponível"))
        return fut


class CascadeReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aae_cascade_"))

    def test_cache_clear_includes_all_derived_cache_types_but_not_history(self):
        cache = CacheManager(self.tmp / "cache")
        history_path = self.tmp / "history" / "usage.db"
        history = UsageHistory(history_path)
        try:
            for kind in KINDS:
                if kind == "tmp":
                    continue
                marker = cache.dir(kind) / "sentinel.bin"
                marker.write_bytes(b"cache")
            cache.clear()
            for kind in KINDS:
                if kind == "tmp":
                    continue
                self.assertFalse((cache.root / kind / "sentinel.bin").exists(), kind)
            self.assertTrue(history_path.exists(), "limpar cache nunca pode apagar o histórico de partes inéditas")
        finally:
            history.close()

    def test_cache_rejects_path_traversal(self):
        cache = CacheManager(self.tmp / "cache")
        with self.assertRaises(ValueError):
            cache.dir("../outside")
        with self.assertRaises(ValueError):
            cache.dir("..\\outside")

    def test_failed_autosave_can_retry_the_same_project_revision(self):
        project = Project("autosave")
        project.add_media(MediaRef(id="m1", path="video.mp4", fingerprint="fp1"))
        saver = AutoSaver(_FailingIO(), interval_s=5)
        saver._last_attempt = 0.0
        self.assertTrue(saver.tick(project))
        self.assertNotIn(project.id, saver._last_tick_rev)
        self.assertIn("disco", saver.last_error)

    def test_nvenc_chunk_failure_does_not_cancel_user_token_before_cpu_fallback(self):
        exporter = object.__new__(Exporter)
        exporter.profile = SimpleNamespace(export_parallel_chunks=2)

        def fake_render_chunk(plan, enc, es, work, token, on_progress):
            if plan.index == 0:
                raise RuntimeError("NVENC indisponível")
            on_progress(1.0)
            return self.tmp / f"chunk_{plan.index}.mkv", False

        exporter._render_chunk = fake_render_chunk
        plans = [SimpleNamespace(index=0, n_frames=10), SimpleNamespace(index=1, n_frames=10)]
        token = CancelToken()
        enc = SimpleNamespace(name="h264_nvenc", gpu=True)
        with self.assertRaisesRegex(RuntimeError, "NVENC"):
            exporter._render_all(plans, enc, None, self.tmp, token, lambda *_: None, 20)
        self.assertFalse(token.cancelled, "falha interna de NVENC não pode cancelar o token que será reutilizado pela CPU")

    def test_visual_motion_without_combat_evidence_is_not_action(self):
        n = 40
        zeros = np.zeros(n, dtype=np.float32)
        arrays = {
            "mad": np.full(n, 35.0, dtype=np.float32),
            "mad_rel": np.full(n, 14.0, dtype=np.float32),
            "flash": zeros.copy(),
            "fire_jump": zeros.copy(),
            "shake": zeros.copy(),
            "flow_std": np.full(n, 4.0, dtype=np.float32),
            "hud_burst": zeros.copy(),
        }
        result = visual_events(VisualFeatures(duration=5.0, n=n, arrays=arrays))
        self.assertLess(float(result["action"].max()), 0.05, "movimento/fluxo isolados não podem ser classificados como combate")

    def test_visual_motion_with_camera_shake_can_still_signal_action(self):
        n = 40
        zeros = np.zeros(n, dtype=np.float32)
        arrays = {
            "mad": np.full(n, 35.0, dtype=np.float32),
            "mad_rel": np.full(n, 14.0, dtype=np.float32),
            "flash": zeros.copy(),
            "fire_jump": zeros.copy(),
            "shake": np.full(n, 5.0, dtype=np.float32),
            "flow_std": zeros.copy(),
            "hud_burst": zeros.copy(),
        }
        result = visual_events(VisualFeatures(duration=5.0, n=n, arrays=arrays))
        self.assertGreater(float(result["action"].max()), 0.3)


if __name__ == "__main__":
    unittest.main()

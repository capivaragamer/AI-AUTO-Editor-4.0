from __future__ import annotations

import tempfile
import threading
import time
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from analysis.signals_visual import VisualFeatures, visual_events
from app.tasks import CancelToken, TaskManager
from cache.manager import CacheManager, KINDS
from ai.ollama import OllamaClient, OllamaError
import main as app_main
from editor.model import MediaRef, Project
from history.store import UsageHistory
from media.pcm import PcmCache
from projects.autosave import AutoSaver
from projects.persistence import _read_project_file
from app.version import APP_ID, PROJECT_SCHEMA
from render.exporter import Exporter


class _FailingIO:
    def save_async(self, project, backup=False):
        fut = Future()
        fut.set_exception(OSError("disco temporariamente indisponível"))
        return fut


class _SyncFailingIO:
    def save_async(self, project, backup=False):
        raise OSError("falha síncrona ao serializar projeto")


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

        sync_saver = AutoSaver(_SyncFailingIO(), interval_s=5)
        sync_saver._last_attempt = 0.0
        self.assertFalse(sync_saver.tick(project))
        self.assertNotIn(project.id, sync_saver._last_tick_rev)
        self.assertIn("síncrona", sync_saver.last_error)

    def test_version_flag_does_not_require_a_console(self):
        with patch("sys.stdout", None):
            self.assertEqual(app_main.main(["--version"]), 0)

    def test_project_loader_rejects_future_schema_without_overwriting_it(self):
        path = self.tmp / "future.aae"
        path.write_text(
            __import__("json").dumps({"app": APP_ID, "schema": PROJECT_SCHEMA + 1, "project": Project().to_dict()}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Atualize o AI AUTO EDITOR"):
            _read_project_file(path)

    def test_history_database_uses_busy_timeout_and_full_sync(self):
        history = UsageHistory(self.tmp / "history" / "usage.db")
        try:
            busy_timeout = history._db.execute("PRAGMA busy_timeout").fetchone()[0]
            synchronous = history._db.execute("PRAGMA synchronous").fetchone()[0]
            self.assertEqual(busy_timeout, 15000)
            self.assertEqual(synchronous, 2, "SQLite FULL sync deve estar ativo para proteger o histórico")
        finally:
            history.close()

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

    def test_pcm_generation_is_serialized_when_prepare_and_export_request_same_source(self):
        cache = CacheManager(self.tmp / "cache")
        pcm = PcmCache(cache)
        media = MediaRef(id="m1", path="same-source.mp4", duration=1.0, has_audio=True, fingerprint="same-fp")
        guard = threading.Lock()
        active = 0
        maximum = 0

        def fake_ffmpeg(args, total_seconds, token=None, progress=None, low_priority=False):
            nonlocal active, maximum
            with guard:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.05)
            Path(args[-1]).write_bytes(np.zeros(48000 * 4, dtype="<i2").tobytes())
            with guard:
                active -= 1

        with patch("media.pcm.ff.run_with_progress", side_effect=fake_ffmpeg):
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(lambda _: pcm.ensure(media), range(2)))
        self.assertEqual(maximum, 1, "biblioteca e exportação não podem sobrescrever o mesmo PCM em paralelo")
        self.assertTrue(pcm.ready(media))
        self.assertEqual(float(np.abs(pcm.slice(media, 0.0, 10)).max()), 0.0)
        pcm.close()

    def test_parallel_task_progress_never_moves_backwards(self):
        manager = TaskManager(max_workers=1)
        values = []
        manager.add_listener(lambda info: values.append(info.progress))

        def worker(token, progress):
            progress(0.8, "etapa avançada")
            progress(0.3, "callback atrasado")
            return True

        try:
            manager.submit("progresso", worker)
            deadline = time.time() + 5
            while manager.active() and time.time() < deadline:
                time.sleep(0.01)
            self.assertFalse(manager.active(), "tarefa de teste não terminou")
            self.assertTrue(all(b >= a for a, b in zip(values, values[1:])), values)
        finally:
            manager.shutdown(wait=True)

    def test_ollama_invalid_json_is_reported_as_ollama_error(self):
        class Response:
            def read(self):
                return b"not-json"
            def close(self):
                pass

        with patch("ai.ollama.urllib.request.urlopen", return_value=Response()):
            with self.assertRaises(OllamaError):
                OllamaClient()._req("/api/generate", {"prompt": "test"})

    def test_ollama_request_close_unblocks_cancelled_generation(self):
        token = CancelToken()

        class Response:
            def read(self):
                token.cancel()
                raise OSError("socket closed")
            def close(self):
                pass

        with patch("ai.ollama.urllib.request.urlopen", return_value=Response()):
            with self.assertRaises(Exception) as caught:
                OllamaClient()._req("/api/generate", {"prompt": "test"}, token=token)
        self.assertEqual(type(caught.exception).__name__, "Cancelled")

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

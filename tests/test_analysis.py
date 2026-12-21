import json
from dataclasses import replace
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

from tests.helpers import Base
from tests import synth
from ai.context import ContextRefiner
from ai.vision import VisionRefiner
from ai.beats import label_indices
from analysis.vad import SileroVADBackend
from analysis.scenes import detect_scene_cuts
from analysis.objects import ObjectStats, summarize_tracks
from ai.ollama import OllamaClient, extract_json
from analysis import signals_audio as sa, signals_visual as sv
from analysis.events import audio_events, speech_intervals
from analysis.moments import AnalysisOptions, PANEL_GROUPS
from analysis.pipeline import AnalysisPipeline
from analysis.speech import FasterWhisperBackend, SpeechResult, SpeechSegment, Word, is_hallucination, text_cues
from app.settings import Settings
from app.tasks import CancelToken, Cancelled
from cache.manager import CacheManager
from hardware.detect import HardwareInfo
from hardware.tuning import build_profile
from media.probe import probe_media


def inside(m, ev, pad=1.0):
    return m.start <= ev.t + pad and m.end >= ev.end - pad


class FakeSeg:
    def __init__(self, s, e, text, words=None, lp=-0.2, ns=0.01):
        self.start, self.end, self.text, self.words, self.avg_logprob, self.no_speech_prob = s, e, text, words or [], lp, ns


class FakeWhisper:
    calls = 0

    def __init__(self, *a, **k):
        pass

    def transcribe(self, audio, **kw):
        FakeWhisper.calls += 1
        assert isinstance(audio, np.ndarray) and audio.dtype == np.float32
        segs = [FakeSeg(4.0, 10.8, "então a gente chegou na base e eu vou explicar o plano agora com calma"),
                FakeSeg(16.3, 17.9, "meu deus, caramba! explodiu tudo!"),
                FakeSeg(36.2, 38.0, "kkkkkk não acredito"),
                FakeSeg(50.0, 55.8, "legendas pela comunidade amara.org", ns=0.9, lp=-1.5)]    # alucinação típica: deve ser descartada
        return iter(segs), object()


class AnalysisTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="aae_an_"))
        cls.video = cls.tmp / "ev.mp4"
        cls.events = synth.make_event_video(cls.video, duration=66, fps=15)
        cls.media = probe_media(cls.video)
        cls.cache = CacheManager(cls.tmp / "cache")
        cfg = Settings()
        hw = HardwareInfo(threads=4, ram_total_gb=8)
        cls.profile = build_profile(hw, cfg)
        cls.ai = cfg.ai
        cls.ai.use_ollama = False
        cls.ai.scene_detector_enabled = False

    def pipeline(self, backend=None, refiner=None):
        return AnalysisPipeline(self.cache, self.profile, self.ai, speech_backend=backend, refiner=refiner)

    # ------------------------------------------------------------------ sinais
    def test_audio_events_find_action_without_confusing_music_or_speech(self):
        wav = self.tmp / "a.wav"
        sa.decode_audio_16k(str(self.video), wav)
        a = sa.audio_features(wav)
        E = audio_events(a)
        t = np.arange(a.n) * sa.BIN
        def peak(name, ev): return E[name][(t >= ev.t - 0.3) & (t < ev.end + 0.3)].max()
        for ev in self.events:
            if ev.kind in ("explosion", "firefight", "crash"):
                self.assertGreater(peak("action", ev), 0.8, ev)
            if ev.kind == "speech":
                self.assertLess(peak("action", ev), 0.2, "conversa normal não pode virar ação")
                self.assertGreater(peak("speech", ev), 0.5)
        calm = (t > 0) & (t < 3.5)
        self.assertLess(E["action"][calm].max(), 0.05, "música constante não é ação")
        self.assertGreater(peak("gun", self.events[2]), 0.8)                        # rajada
        self.assertLess(peak("gun", self.events[1]), 0.3)                           # explosão não é rajada
        self.assertGreater(peak("scream", self.events[-1]), 0.7)
        self.assertGreater(peak("laugh", self.events[3]), 0.4)


    def test_yolo_bytetrack_summarizes_aircraft_and_vehicle_motion(self):
        tracks = {
            7: {"label": "airplane", "centers": [(0.3, 0.2), (0.32, 0.31), (0.35, 0.48)], "frames": [0, 2, 4]},
            8: {"label": "car", "centers": [(0.1, 0.5), (0.4, 0.5)], "frames": [1, 3]},
            9: {"label": "person", "centers": [(0.2, 0.2), (0.3, 0.3)], "frames": [0, 1]},
        }
        result = summarize_tracks(tracks, 6)
        self.assertEqual(len(result), 2)
        self.assertTrue(any("airplane" in item and "descendente" in item for item in result))
        self.assertTrue(any("car" in item for item in result))

    def test_silero_vad_merges_overlapping_speech_segments(self):
        segments = SileroVADBackend.to_segments([
            {"start": 1.0, "end": 2.0}, {"start": 2.08, "end": 3.0},
            {"start": 5.0, "end": 5.05}, {"start": 8.0, "end": 9.0}
        ], 8.5)
        self.assertEqual(len(segments), 2)
        self.assertAlmostEqual(segments[0].start, 1.0)
        self.assertAlmostEqual(segments[0].end, 3.0)
        self.assertAlmostEqual(segments[1].end, 8.5)

    def test_beats_label_mapping_finds_gameplay_audio_classes(self):
        labels = ["Gunshot, gunfire", "Explosion", "Speech", "Music", "Laughter",
                  "Vehicle", "Aircraft", "Car", "Dog", "Crash cymbal", "Vehicle crash"]
        idx = label_indices(labels)
        self.assertIn(0, idx["gun"])
        self.assertIn(1, idx["explosion"])
        self.assertIn(2, idx["speech"])
        self.assertIn(3, idx["music"])
        self.assertIn(4, idx["laugh"])
        self.assertIn(5, idx["vehicle"])
        self.assertIn(6, idx["vehicle"])
        self.assertNotIn(8, idx["vehicle"])
        self.assertNotIn(9, idx["impact"])  # crash cymbal não é colisão
        self.assertIn(10, idx["impact"])

    def test_beats_suppresses_music_and_speech_false_action_but_keeps_gunfire(self):
        n = 4
        keys = ("db_max", "calm_db", "flat", "low_db", "mid_db", "low_jump", "loud", "onset_rate",
                "crest", "period", "centroid", "mod_syl", "voice")
        arrays = {key: np.zeros(n, dtype=np.float32) for key in keys}
        arrays["db_max"][:] = 0
        arrays["calm_db"][:] = -30
        arrays["flat"][:] = 0.5
        arrays["loud"][:] = 20
        arrays["crest"][:] = 13
        arrays["period"][:] = 0.1
        arrays["centroid"][:] = 1000
        base = audio_events(sa.AudioFeatures(duration=n * sa.BIN, n=n, arrays=arrays))
        arrays.update({
            "beats_music": np.full(n, 0.95, dtype=np.float32),
            "beats_speech": np.full(n, 0.95, dtype=np.float32),
            "beats_gun": np.zeros(n, dtype=np.float32),
            "beats_explosion": np.zeros(n, dtype=np.float32),
            "beats_impact": np.zeros(n, dtype=np.float32),
            "beats_laugh": np.zeros(n, dtype=np.float32),
        })
        filtered = audio_events(sa.AudioFeatures(duration=n * sa.BIN, n=n, arrays=arrays))
        self.assertLess(filtered["action"].max(), base["action"].max())
        arrays["beats_gun"][:] = 0.95
        gunfire = audio_events(sa.AudioFeatures(duration=n * sa.BIN, n=n, arrays=arrays))
        self.assertGreater(gunfire["gun"].max(), 0.8)
        self.assertGreater(gunfire["action"].max(), 0.8)

    def test_audio_events_keep_array_lengths_for_very_short_clips(self):
        # np.convolve(mode="same") devolvia 5 valores para entradas menores que o kernel.
        # Isso desalinhava as curvas e podia quebrar a fusão de momentos em vídeos curtos.
        keys = ("db_max", "calm_db", "flat", "low_db", "mid_db", "low_jump", "loud", "onset_rate",
                "crest", "period", "centroid", "mod_syl", "voice")
        for n in (1, 2, 3, 4, 5):
            arrays = {key: np.full(n, 0.0, dtype=np.float32) for key in keys}
            arrays["db_max"][:] = -30
            arrays["calm_db"][:] = -30
            arrays["period"][:] = 0.1
            arrays["flat"][:] = 0.1
            result = audio_events(sa.AudioFeatures(duration=n * sa.BIN, n=n, arrays=arrays))
            for name, values in result.items():
                self.assertEqual(len(values), n, f"{name} deve manter {n} bins")
                self.assertTrue(np.isfinite(values).all(), name)

    def test_pyscenedetect_adaptive_detector_runs_on_gameplay_video(self):
        video = self.tmp / "scene_detector.mp4"
        synth.make_event_video(video, duration=8, fps=15, events=[synth.Event("explosion", 4, 1.0)])
        cuts = detect_scene_cuts(video, adaptive_threshold=3.0, min_scene_len=8, frame_skip=1)
        self.assertTrue(all(0.0 <= t <= 8.0 for t in cuts))

    def test_visual_events(self):
        v = sv.visual_features(str(self.video), 66.0)
        E = sv.visual_events(v)
        t = np.arange(v.n) * sa.BIN
        ex = self.events[1]
        self.assertGreater(E["explosion"][(t >= ex.t - 0.3) & (t < ex.end)].max(), 0.8)
        calm = (t > 6) & (t < 14)
        self.assertLess(E["action"][calm].max(), 0.3)
        self.assertEqual(len(v.cuts), 1)                                             # a explosão começa com corte brusco de brilho

    # ------------------------------------------------------------------ pipeline completo (fala por energia)
    def test_pipeline_end_to_end_without_whisper(self):
        self.ai.whisper_enabled = True
        class Missing:                       # Whisper "não instalado"
            model_name = "x"
            def available(self): return False, "O Faster-Whisper não está instalado nesta versão do aplicativo."
        rep = self.pipeline(Missing()).run(self.media, use_cache=False)
        self.assertTrue(any("Faster-Whisper" in w for w in rep.warnings), rep.warnings)   # avisa claramente
        self.assertEqual(rep.speech.source, "energy")
        ms = rep.moments
        for ev in self.events:
            hit = [m for m in ms if inside(m, ev)]
            self.assertTrue(hit, f"momento não encontrado para {ev}")
            best = max(hit, key=lambda m: m.score)
            if ev.kind in ("explosion", "firefight", "crash"):
                self.assertIn(PANEL_GROUPS[best.category], ("acao",), (ev, best.category))
                self.assertGreater(best.score, 70)
                self.assertTrue(best.reason and best.audio_evidence)
            if ev.kind == "laugh":
                self.assertEqual(PANEL_GROUPS[best.category], "humor")
            if ev.kind == "speech":
                self.assertEqual(best.category, "fala")
        for m in ms:                                  # todo momento tem tudo que a especificação pede
            self.assertLess(m.start, m.end)
            self.assertTrue(0 <= m.score <= 100 and 0 <= m.confidence <= 1)
            self.assertIn(m.relevance, ("alta", "media", "menor", "baixa", "descartavel"))
            self.assertTrue(m.reason)
            self.assertTrue(m.category and m.event_type)

    def test_progress_is_monotonic_and_finishes(self):
        seen = []
        self.pipeline().run(self.media, use_cache=False, progress=lambda f, m: seen.append((f, m)))
        fr = [f for f, _ in seen]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(fr, fr[1:])), "progresso nunca anda para trás")
        self.assertEqual(fr[-1], 1.0)
        self.assertTrue(any("áudio" in m.lower() or "imagens" in m.lower() for _, m in seen))

    def test_cache_makes_reanalysis_instant_and_other_options_refuse_only_fusion(self):
        p = self.pipeline()
        r1 = p.run(self.media, use_cache=True)
        self.assertFalse(r1.cached.get("features"))
        t0 = time.time()
        r2 = p.run(self.media, AnalysisOptions(sensitivity=85), use_cache=True)
        self.assertTrue(r2.cached["features"])
        self.assertLess(time.time() - t0, 1.5)
        self.assertGreaterEqual(len(r2.moments), len(r1.moments))                    # mais sensível => pelo menos tantos momentos

    def test_speech_cache_is_invalidated_when_whisper_model_changes(self):
        p = self.pipeline()
        media = replace(self.media, fingerprint=self.media.fingerprint + "_model_switch")
        speech = SpeechResult([SpeechSegment(1.0, 2.0, "transcrição de teste")], "whisper", "small")
        p._save_speech(media, speech)
        try:
            self.assertIsNotNone(p._load_speech(media, "small"))
            self.assertIsNone(p._load_speech(media, "large-v3"))
        finally:
            p._speech_file(media).unlink(missing_ok=True)

    def test_with_whisper_text_improves_context_and_hallucinations_dropped(self):
        FakeWhisper.calls = 0
        backend = FasterWhisperBackend("small", "cpu", "int8", "pt", model_factory=lambda *a: FakeWhisper())
        p = self.pipeline(backend)
        rep = p.run(self.media, use_cache=True)
        self.assertEqual(rep.speech.source, "whisper")
        self.assertEqual(FakeWhisper.calls, 1)
        texts = " ".join(s.text for s in rep.speech.segments)
        self.assertNotIn("amara", texts)                                              # alucinação descartada
        laugh_m = max([m for m in rep.moments if inside(m, self.events[3])], key=lambda m: m.score)
        self.assertEqual(PANEL_GROUPS[laugh_m.category], "humor")
        self.assertTrue(any("risada" in e for e in laugh_m.speech_evidence))
        expl = max([m for m in rep.moments if inside(m, self.events[1])], key=lambda m: m.score)
        self.assertIn("caramba", expl.transcript)
        rep2 = p.run(self.media, use_cache=True)                                      # transcrição veio do cache
        self.assertTrue(rep2.cached.get("speech"))
        self.assertEqual(FakeWhisper.calls, 1)

    def test_cancel_stops_and_cleans_temp(self):
        tok = CancelToken()

        def on_progress(frac, msg):                       # cancela no meio da análise, sem depender de relógio
            if frac >= 0.05:
                tok.cancel()

        with self.assertRaises(Cancelled):
            self.pipeline().run(self.media, use_cache=False, token=tok, progress=on_progress)
        leftovers = list(self.cache.dir("tmp").glob("aae_*/*"))
        self.assertEqual(leftovers, [])

    def test_all_moments_stay_accessible_even_in_calm_video(self):
        calm = self.tmp / "calm.mp4"
        synth.make_event_video(calm, duration=80, events=[synth.Event("explosion", 40, 2.0)], seed=3)
        m = probe_media(calm)
        rep = self.pipeline().run(m, use_cache=False)
        cover = np.zeros(int(80 / 0.25), bool)
        for mo in rep.moments:
            cover[int(mo.start / 0.25):int(mo.end / 0.25)] = True
        self.assertGreater(cover.mean(), 0.9, "nenhum trecho pode ficar inacessível")
        low = [mo for mo in rep.moments if mo.relevance in ("baixa", "descartavel")]
        self.assertGreaterEqual(len(low), 3)                                          # momentos fracos NÃO são escondidos
        self.assertTrue(any(mo.score > 70 for mo in rep.moments))

    def test_pyscenedetect_results_are_persisted_in_feature_cache(self):
        video = self.tmp / "scene_cache.mp4"
        synth.make_event_video(video, duration=8, fps=15, events=[synth.Event("explosion", 4, 1.0)])
        media = probe_media(video)
        cache = CacheManager(self.tmp / "scene_cache_store")
        cfg = Settings()
        cfg.ai.use_ollama = False
        cfg.ai.whisper_enabled = False
        cfg.ai.scene_detector_enabled = True
        profile = build_profile(HardwareInfo(threads=4, ram_total_gb=8), cfg)
        pipeline = AnalysisPipeline(cache, profile, cfg.ai)
        with patch("analysis.scenes.detect_scene_cuts", return_value=[4.0]) as detector:
            first = pipeline.run(media, use_cache=True)
            self.assertEqual(detector.call_count, 1)
            self.assertTrue(np.any(np.isclose(pipeline._load_features(media)[1].cuts, 4.0)))
            second = pipeline.run(media, use_cache=True)
            self.assertTrue(second.cached.get("features"))
            self.assertEqual(detector.call_count, 1)
            self.assertTrue(np.any(np.isclose(pipeline._load_features(media)[1].cuts, 4.0)))

    def test_beats_results_are_cached_and_not_recomputed(self):
        from math import ceil
        video = self.tmp / "beats_cache.mp4"
        synth.make_event_video(video, duration=8, fps=15, events=[synth.Event("explosion", 4, 1.0)])
        media = probe_media(video)
        cache = CacheManager(self.tmp / "beats_cache_store")
        cfg = Settings()
        cfg.ai.use_ollama = False
        cfg.ai.whisper_enabled = False
        cfg.ai.scene_detector_enabled = False
        hw = HardwareInfo(threads=4, ram_total_gb=8)
        profile = build_profile(hw, cfg)
        class FakeBEATs:
            calls = 0
            def available(self): return True, "disponível"
            def classify(self, wav_path, duration, token=None, progress=None):
                self.calls += 1
                if progress: progress(1.0)
                n = max(1, ceil(duration / sa.BIN))
                return {f"beats_{key}": np.zeros(n, dtype=np.float32)
                        for key in ("gun", "explosion", "speech", "music", "laugh", "impact", "vehicle")}
        class FakeVAD:
            calls = 0
            def available(self): return True, "disponível"
            def detect(self, wav_path, duration, token=None):
                self.calls += 1
                return [SpeechSegment(1.0, 2.0, "", [], 0.0, 0.0)]
        class FakeObjects:
            calls = 0
            def refine(self, media, moments, cache, token=None, progress=None):
                self.calls += 1
                if moments:
                    moments[0].visual_evidence.append("YOLO11x + ByteTrack: carro rastreado.")
                if progress: progress(1.0)
                return ObjectStats(asked=1, tracked=1)
        fake, fake_vad, fake_objects = FakeBEATs(), FakeVAD(), FakeObjects()
        pipeline = AnalysisPipeline(cache, profile, cfg.ai, beats_backend=fake, vad_backend=fake_vad,
                                    object_refiner=fake_objects)
        first = pipeline.run(media, use_cache=True)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(fake_vad.calls, 1)
        self.assertEqual(fake_objects.calls, 1)
        self.assertEqual(first.speech.source, "silero-vad")
        self.assertEqual(first.llm["objects"]["tracked"], 1)
        self.assertTrue(any(k.startswith("beats_") for k in pipeline._load_features(media)[0].arrays))
        second = pipeline.run(media, use_cache=True)
        self.assertTrue(second.cached.get("features"))
        self.assertEqual(fake.calls, 1)
        self.assertEqual(fake_vad.calls, 1)
        self.assertEqual(fake_objects.calls, 2)

    def test_video_without_audio_still_analyzed(self):
        silent = self.tmp / "mudo.mp4"
        synth.make_event_video(silent, duration=30, events=[synth.Event("explosion", 12, 2.0)], audio=False)
        rep = self.pipeline().run(probe_media(silent), use_cache=False)
        self.assertTrue(any("áudio" in w.lower() for w in rep.warnings))
        self.assertTrue(any(m.score > 55 and m.start <= 12 <= m.end for m in rep.moments), "ação visual sem som ainda é achada")

    # ------------------------------------------------------------------ texto / alucinação
    def test_text_cues_and_hallucination(self):
        c = text_cues("kkkkk meu deus, caramba! explodiu o tanque!")
        self.assertTrue(c["laugh"])
        self.assertGreaterEqual(c["react"], 2)
        self.assertGreaterEqual(c["action"], 2)
        self.assertEqual(c["exclaim"], 2)
        self.assertFalse(text_cues("vamos seguir pela esquerda")["laugh"])
        self.assertTrue(is_hallucination(SpeechSegment(0, 3, "e e e e e e e e", [], -0.3, 0.1)))
        self.assertFalse(is_hallucination(SpeechSegment(0, 3, "olha só aquele avião", [], -0.3, 0.1)))


class VisionRefinerTests(Base):
    def test_visual_candidate_selection_includes_strong_events_and_ambiguous_moments(self):
        from editor.model import Moment
        moments = [
            Moment(id="strong-error", media_id="m", start=1, end=4, score=96, category="erro",
                   confidence=0.9, reason="Veículo capota após colisão."),
            Moment(id="ambiguous", media_id="m", start=5, end=8, score=51, category="fala",
                   confidence=0.5),
            Moment(id="discarded", media_id="m", start=9, end=12, score=50, category="erro",
                   confidence=0.5, user_status="discarded"),
            Moment(id="strong-aircraft", media_id="m", start=13, end=16, score=91, category="cinematico",
                   confidence=0.8, visual_evidence=["Aeronave em queda durante a sequência."]),
            Moment(id="weak", media_id="m", start=17, end=19, score=12, category="baixa",
                   confidence=0.2),
        ]
        selected = VisionRefiner._select_candidates(moments, 3)
        ids = {m.id for m in selected}
        self.assertIn("strong-error", ids)
        self.assertIn("strong-aircraft", ids)
        self.assertIn("ambiguous", ids)
        self.assertNotIn("discarded", ids)
        self.assertEqual(len(selected), 3)

    def test_visual_refiner_can_classify_clear_gameplay_failure_as_error(self):
        from unittest.mock import patch
        from editor.model import MediaRef, Moment
        from analysis.moments import CATEGORY_LABELS, PANEL_GROUPS
        tmp = Path(tempfile.mkdtemp(prefix="aae_error_"))
        media = MediaRef(id="error-media", path=str(tmp / "game.mp4"), name="game.mp4", kind="video",
                         duration=20.0, width=1280, height=720, fps=30.0, has_video=True, has_audio=False,
                         fingerprint="error-fp")
        moment = Moment(id="error-moment", media_id=media.id, start=1.0, end=4.0, score=50,
                        category="inesperado", confidence=0.5)
        class FakeVisionClient:
            model = "qwen3-vl-test"
            def available(self): return True
            def has_model(self): return True
            def unload(self): pass
            def generate_json_with_images(self, *args, **kwargs):
                return {"id": moment.id, "categoria": "erro", "ajuste": 0, "confianca": 0.9,
                        "evidencia": "O veículo perde o controle e capota na sequência.",
                        "motivo": "A manobra termina em uma falha clara de condução."}
        def fake_ffmpeg(args, **kwargs):
            Path(args[-1]).write_bytes(b"jpeg-frame")
        with patch("ai.vision.ff.run", side_effect=fake_ffmpeg):
            stats = VisionRefiner(FakeVisionClient()).refine(media, [moment], CacheManager(tmp / "cache"))
        self.assertEqual(stats.failed, 0)
        self.assertEqual(moment.category, "erro")
        self.assertEqual(CATEGORY_LABELS[moment.category], "Erro / trapalhada")
        self.assertEqual(PANEL_GROUPS[moment.category], "erros")

    def test_visual_refiner_uses_three_frames_and_clamps_changes(self):
        from unittest.mock import patch
        from editor.model import MediaRef, Moment
        tmp = Path(tempfile.mkdtemp(prefix="aae_vision_"))
        media = MediaRef(id="vision-media", path=str(tmp / "game.mp4"), name="game.mp4", kind="video",
                         duration=20.0, width=1280, height=720, fps=30.0, has_video=True, has_audio=False,
                         fingerprint="vision-fp")
        moment = Moment(id="vision-moment", media_id=media.id, start=1.0, end=4.0, score=50,
                        category="fala", confidence=0.5)
        class FakeVisionClient:
            model = "qwen3-vl-test"
            def available(self): return True
            def has_model(self): return True
            def unload(self): pass
            def generate_json_with_images(self, prompt, image_paths, system, keep_alive, num_ctx):
                self.paths = list(image_paths)
                return {"id": moment.id, "categoria": "acao", "ajuste": 99, "confianca": 0.9,
                        "evidencia": "Explosão visível e clarão no centro da cena.",
                        "motivo": "A sequência visual confirma um evento explosivo."}
        client = FakeVisionClient()
        def fake_ffmpeg(args, **kwargs):
            Path(args[-1]).write_bytes(b"jpeg-frame")
        with patch("ai.vision.ff.run", side_effect=fake_ffmpeg):
            stats = VisionRefiner(client).refine(media, [moment], CacheManager(tmp / "cache"))
        self.assertEqual(stats.asked, 1)
        self.assertEqual(stats.failed, 0)
        self.assertEqual(stats.changed, 1)
        self.assertEqual(len(client.paths), 3)
        self.assertEqual(moment.category, "acao")
        self.assertEqual(moment.score, 60)
        self.assertTrue(any("Qwen3-VL" in e for e in moment.visual_evidence))
        self.assertGreater(moment.confidence, 0.5)

    def test_thinking_model_is_called_only_for_low_confidence_visual_result(self):
        from unittest.mock import patch
        from editor.model import MediaRef, Moment
        tmp = Path(tempfile.mkdtemp(prefix="aae_thinking_"))
        media = MediaRef(id="thinking-media", path=str(tmp / "game.mp4"), name="game.mp4", kind="video",
                         duration=20.0, width=1280, height=720, fps=30.0, has_video=True, has_audio=False,
                         fingerprint="thinking-fp")
        moment = Moment(id="thinking-moment", media_id=media.id, start=1.0, end=4.0, score=50, category="fala")
        class FakeClient:
            def __init__(self, result): self.result, self.calls = result, 0
            def available(self): return True
            def has_model(self): return True
            def unload(self): pass
            def generate_json_with_images(self, *args, **kwargs):
                self.calls += 1
                return self.result
        primary = FakeClient({"id": moment.id, "categoria": "fala", "ajuste": 0, "confianca": 0.4,
                              "evidencia": "Não há confirmação visual conclusiva."})
        thinking = FakeClient({"id": moment.id, "categoria": "combate", "ajuste": 8, "confianca": 0.92,
                               "evidencia": "Clarão e impacto visíveis nos quadros."})
        def fake_ffmpeg(args, **kwargs):
            Path(args[-1]).write_bytes(b"jpeg-frame")
        with patch("ai.vision.ff.run", side_effect=fake_ffmpeg):
            stats = VisionRefiner(primary, thinking_client=thinking).refine(media, [moment], CacheManager(tmp / "cache"))
        self.assertEqual(primary.calls, 1)
        self.assertEqual(thinking.calls, 1)
        self.assertEqual(stats.thinking_asked, 1)
        self.assertEqual(stats.thinking_used, 1)
        self.assertEqual(moment.category, "combate")

    def test_visual_refiner_skips_when_model_is_not_installed(self):
        from editor.model import MediaRef
        class MissingVisionClient:
            model = "qwen3-vl-test"
            def available(self): return True
            def has_model(self): return False
        media = MediaRef(id="m", path="missing.mp4", name="missing.mp4", kind="video", duration=10,
                         width=640, height=360, fps=30, has_video=True, has_audio=False)
        stats = VisionRefiner(MissingVisionClient()).refine(media, [], CacheManager(Path(tempfile.mkdtemp())))
        self.assertIn("não está instalado", stats.skipped_reason)


class _FakeOllama(BaseHTTPRequestHandler):
    prompts = []

    def log_message(self, *a): pass

    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(json.dumps({"models": [{"name": "qwen2.5:7b"}]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
        _FakeOllama.prompts.append(body)
        ids = re.findall(r"id=(\S+)", body.get("prompt", ""))
        items = [{"id": i, "categoria": "humor" if k == 0 else "categoria_inventada", "ajuste": 99 if k == 0 else -3,
                  "motivo": "Piada clara com preparação e reação logo em seguida."} for k, i in enumerate(ids)]
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(json.dumps({"response": "Claro! " + json.dumps({"itens": items})}).encode())


class OllamaTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllama)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def moments(self):
        from editor.model import Moment
        return [Moment(id=f"mo_{i}", media_id="m", start=i * 10, end=i * 10 + 8, score=60, category="fala", transcript="texto") for i in range(3)]

    def test_extract_json_tolerates_chatter(self):
        self.assertEqual(extract_json('Claro! {"a": 1} espero ter ajudado'), {"a": 1})
        self.assertIsNone(extract_json("sem json aqui"))

    def test_refiner_clamps_adjustments_and_validates_category(self):
        c = OllamaClient(self.url, "qwen2.5:7b")
        self.assertTrue(c.available() and c.has_model())
        ms = self.moments()
        st = ContextRefiner(c).refine(ms)
        self.assertEqual(st.asked, 3)
        self.assertEqual(ms[0].score, 75.0)                  # +99 foi limitado a +15
        self.assertEqual(ms[0].category, "humor")
        self.assertEqual(ms[1].category, "fala")             # categoria inventada ignorada
        self.assertEqual(ms[1].score, 57.0)
        self.assertIn("Piada", ms[0].reason)

    def test_ollama_client_sends_local_images_as_base64(self):
        import base64
        from pathlib import Path
        import tempfile
        image = Path(tempfile.mkdtemp()) / "frame.jpg"
        image.write_bytes(b"fake-jpeg-bytes")
        client = OllamaClient(self.url, "qwen3-vl-test")
        result = client.generate_json_with_images("Classifique este quadro.", [image])
        self.assertIsNotNone(result)
        self.assertEqual(_FakeOllama.prompts[-1]["images"], [base64.b64encode(image.read_bytes()).decode("ascii")])

    def test_refiner_without_server_is_harmless(self):
        c = OllamaClient("http://127.0.0.1:9", "qwen2.5:7b")
        ms = self.moments()
        st = ContextRefiner(c).refine(ms)
        self.assertIn("Ollama", st.skipped_reason)
        self.assertEqual([m.score for m in ms], [60, 60, 60])


if __name__ == "__main__":
    unittest.main()

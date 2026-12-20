"""FLUXO COMPLETO DO PRODUTO, sem Qt, com FFmpeg real e mídia sintética de eventos conhecidos."""
import tempfile
import time
import unittest
from pathlib import Path

import cv2
import numpy as np

from tests.helpers import Base
from tests import synth
from app.context import AppContext
from app.settings import Settings
from app.tasks import CancelToken
from history import intervals as iv
from media.probe import probe_media

EVENTS = [synth.Event("speech", 3, 5), synth.Event("explosion", 12, 2), synth.Event("firefight", 24, 3.5), synth.Event("crash", 38, 1.5),
          synth.Event("scream", 50, 1.5), synth.Event("laugh", 60, 2.5), synth.Event("explosion", 72, 2), synth.Event("speech", 80, 6),
          synth.Event("firefight", 92, 3.5), synth.Event("crash", 106, 1.5), synth.Event("scream", 116, 1.5), synth.Event("laugh", 126, 2.5),
          synth.Event("explosion", 138, 2), synth.Event("firefight", 148, 3.5)]


class E2E(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="aae_e2e_"))
        cls.game = cls.tmp / "gameplay.mp4"
        synth.make_event_video(cls.game, duration=160, fps=15, events=EVENTS, seed=21)
        cls.tone = cls.tmp / "musica.wav"
        t = np.arange(48000 * 30) / 48000
        synth.write_wav(cls.tone, np.stack([np.sin(2 * np.pi * 330 * t) * 0.3] * 2, axis=1))
        cls.logo = cls.tmp / "logo.png"
        from PIL import Image
        Image.new("RGBA", (120, 60), (255, 200, 0, 255)).save(cls.logo)
        s = Settings()
        s.ai.use_ollama = False
        s.ai.whisper_enabled = False                      # sem Whisper aqui: fala por energia (o aviso é esperado)
        cls.ctx = AppContext(s)

    @classmethod
    def tearDownClass(cls):
        cls.ctx.shutdown()

    def run_task(self, fn, *a, **k):
        tok = CancelToken()
        prog = []
        r = fn(*a, tok, lambda f, m: prog.append((f, m)), **k)
        return r, prog

    def test_01_full_product_flow(self):
        ctx = self.ctx
        p = ctx.new_project("E2E Teste")
        self.assertTrue(Path(p.path).exists(), "o projeto nasce no disco")

        # ---------------- importar + preparar
        res, prog = self.run_task(ctx.import_worker, [self.game, self.tone, self.logo])
        self.assertEqual(len(res.added), 3, res.failed)
        media = ctx.apply_import(res)
        game = next(m for m in media if m.kind == "video")
        self.assertEqual((p.settings.fps_num, p.settings.width), (30, 1920))              # fps 15 não é padrão -> 30
        for m in media:
            info, _ = self.run_task(ctx.prepare_media_worker, m)
            ctx.apply_prepared(info)
        self.assertTrue(game.thumb_path and Path(game.thumb_path).exists())
        self.assertTrue(ctx.pcm.ready(game))

        # ---------------- analisar
        rep, prog = self.run_task(ctx.analyze_worker, game, use_cache=True)
        ctx.apply_analysis(game.id, rep)
        ms = list(p.moments.values())
        self.assertGreaterEqual(len([m for m in ms if m.score >= 60]), 9, "os eventos de ação/humor/reação precisam ser achados")
        self.assertIn("E2E Teste", p.name)
        self.assertEqual(rep.speech.source, "energy")                                       # Whisper desligado de propósito aqui
        self.assertIn(game.id, p.analyses)

        # ---------------- gerar montagem (alvo 40 s)
        plan = ctx.plan_worker(ctx.montage_options("initial", target=40.0))
        self.assertAlmostEqual(plan.total_seconds, 40.0, delta=6.0)
        self.assertFalse(plan.needs_decision)
        ctx.apply_montage(plan)
        v1 = p.clips_on("V1")
        self.assertEqual(len(v1), len(plan.segments))
        self.assertEqual(p.validate(), [])
        gen1 = [(c.src_in, c.src_out) for c in v1]
        self.assertAlmostEqual(sum(c.duration for c in v1), plan.total_seconds, delta=1.5)

        # ---------------- edição manual por cima da montagem da IA
        e = ctx.editor
        first = v1[0]
        e.split_at(first.start + first.duration / 2, [first.id])
        e.set_props([v1[1].id], volume_db=-3, fade_in=0.3, fade_out=0.3)
        mus = e.add_media_clip(next(m.id for m in media if m.kind == "audio"), "A2", 0, duration=40)
        e.set_props([mus.id], fade_in=1.0, fade_out=2.0)
        logo = e.add_media_clip(next(m.id for m in media if m.kind == "image"), "V3", 2, duration=6)
        e.set_transform([logo.id], scale=0.2, x=0.38, y=-0.4, opacity=0.9)
        e.add_text_clip("V3", 10, "MELHORES MOMENTOS", duration=4)
        self.assertEqual(p.validate(), [])

        # ---------------- exportar
        out1 = self.tmp / "video1.mp4"
        es = ctx.encode_settings("project", encoder="cpu", quality="balanced", width=320, height=180)
        res1, prog = self.run_task(ctx.export_worker, out1, es)
        self.assertTrue(res1.validation.ok, res1.validation.problems)
        self.assertEqual(res1.frames, round(p.video_end_time() * 30))
        self.assertEqual([x[0] for x in prog], sorted(x[0] for x in prog), "progresso real, monótono")
        self.assertEqual(prog[-1][0], 1.0)
        exports = ctx.history.list_exports()
        self.assertEqual(len(exports), 1)
        used1 = ctx.history.used_intervals(game.fingerprint)
        self.assertGreaterEqual(sum(b - a for a, b in used1), sum(c.duration for c in p.clips_on("V1")) * 0.9)
        inv = ctx.inventory()[game.id]
        self.assertGreater(inv["used_seconds"], 20)

        # ---------------- gerar NOVAS PARTES (inéditas): nada pode repetir o que foi exportado
        plan2 = ctx.plan_worker(ctx.montage_options("new_parts", target=40.0))
        self.assertFalse(plan2.needs_decision, plan2.notes)
        for s in plan2.segments:
            self.assertFalse(iv.is_reused((s.src_start, s.src_end), used1, 1.0, 0.2), f"{s.src_start:.1f}-{s.src_end:.1f} repete algo exportado")
        self.assertTrue(plan2.dropped_clip_ids, "clipes fixados que já foram exportados são liberados (e o usuário é avisado)")
        self.assertTrue(any("fixado" in n for n in plan2.notes))
        ctx.apply_montage(plan2)
        gen2 = [(c.src_in, c.src_out) for c in p.clips_on("V1")]
        self.assertTrue(gen2)
        for a, b in gen2:                                                                   # NADA do que está na timeline repete o exportado
            self.assertFalse(iv.is_reused((a, b), used1, 1.0, 0.2), f"timeline ainda tem {a:.1f}-{b:.1f}")
        self.assertTrue(any(c.track_id == "V3" for c in p.clips.values()), "overlays/textos/música que você pôs continuam")
        self.assertEqual(p.validate(), [])
        for a, b in gen2:                                                                   # e é diferente da montagem anterior
            self.assertFalse(iv.is_reused((a, b), iv.merge(gen1), 0.5, 0.3))
        self.assertGreaterEqual(p.montage.generation, 2)
        self.assertGreater(len(p.montage.seen), 0)

        # ---------------- exportar de novo; o histórico acumula e nenhum trecho se repete entre os vídeos
        out2 = self.tmp / "video2.mp4"
        res2, _ = self.run_task(ctx.export_worker, out2, es)
        self.assertTrue(res2.validation.ok, res2.validation.problems)
        self.assertEqual(len(ctx.history.list_exports()), 2)
        seg_new = [(s["start"], s["end"]) for s in ctx.history.export_segments(res2.history_id)]
        ai_new = [(a, b) for a, b in seg_new if any(abs(a - x) < 0.2 for x, _ in gen2)]
        for a, b in ai_new:
            self.assertFalse(iv.is_reused((a, b), used1, 1.0, 0.2))

        # ---------------- terceira vez, pedindo MAIS do que existe de inédito: não reutiliza em silêncio
        plan3 = ctx.plan_worker(ctx.montage_options("new_parts", target=150.0))
        self.assertTrue(plan3.needs_decision)
        self.assertGreater(plan3.available_seconds, 0)
        self.assertLess(plan3.total_seconds, 150.0)
        used_now = ctx.history.used_intervals(game.fingerprint)
        for s in plan3.segments:
            self.assertFalse(iv.is_reused((s.src_start, s.src_end), used_now, 1.0, 0.2))
        plan4 = ctx.plan_worker(ctx.montage_options("new_parts", target=150.0, allow_reuse=True))
        self.assertGreater(plan4.total_seconds, plan3.total_seconds)
        self.assertTrue(any(s.reused for s in plan4.segments))

        # ---------------- salvar/fechar/reabrir mantém TUDO (projeto + histórico)
        ctx.save_project()
        path = p.path
        ctx.io.wait()
        q, warn = ctx.open_project(path)
        self.assertEqual(warn, "")
        self.assertEqual(q.validate(), [])
        self.assertEqual(len(q.clips), len(p.clips))
        self.assertEqual(q.montage.generation, p.montage.generation)
        self.assertEqual(len(ctx.history.list_exports()), 2)


if __name__ == "__main__":
    unittest.main()

import random
import unittest

from tests.helpers import Base, make_media, make_project
from ai.boundaries import BoundaryRefiner
from ai.montage import MontageOptions, PlannedSegment, plan_montage
from analysis.moments import PANEL_GROUPS
from analysis.speech import SpeechResult, SpeechSegment, Word
from editor.assemble import apply_plan, pinned_segments, used_segments_for_history
from editor.model import Moment
from editor.ops import Editor
from history import intervals as iv
from history.store import UsageHistory, UsedSegment
import tempfile
from pathlib import Path

HOUR = 3600.0


def make_moments(media_id="m1", n_action=40, n_humor=20, n_speech=20, seed=1, dur=HOUR):
    rnd = random.Random(seed)
    ms = []
    def add(cat, score, lo, hi, length):
        s = rnd.uniform(lo, hi - length)
        ms.append(Moment(id=f"mo{len(ms):04d}", media_id=media_id, start=round(s, 1), end=round(s + length, 1), score=score + rnd.uniform(-4, 4),
                         category=cat, reason=f"{cat} teste", scores={"peak_t": s + length * 0.4, "core_start": s + 1, "core_end": s + length - 2}))
    for _ in range(n_action):
        add("acao", 88, 0, 600, rnd.uniform(6, 12))              # TODA a ação concentrada nos primeiros 10 min
    for _ in range(n_humor):
        add("humor", 70, 600, dur, rnd.uniform(6, 12))
    for _ in range(n_speech):
        add("fala", 60, 0, dur, rnd.uniform(6, 14))
    ms.sort(key=lambda m: m.start)
    return ms


def nolookup(fp):
    return []


class MontageTests(Base):
    def setUp(self):
        self.media = {"m1": make_media("m1", "video", HOUR)}
        self.media["m1"].fingerprint = "fp-m1"
        self.ms = make_moments()

    def plan(self, **kw):
        used = kw.pop("used", nolookup)
        extra = {k: kw.pop(k) for k in list(kw) if k in ("session_seen", "pinned", "boundary_fn")}
        return plan_montage(self.ms, self.media, used, MontageOptions(**kw), **extra)

    def test_duration_is_respected(self):
        for target in (60, 180, 300, 600):
            p = self.plan(target_seconds=target)
            self.assertAlmostEqual(p.total_seconds, target, delta=target * 0.12, msg=f"alvo {target}")
            self.assertFalse(p.needs_decision)

    def test_not_just_top_scores_variety_and_spread(self):
        p = self.plan(target_seconds=300)
        groups = {}
        for s in p.segments:
            groups[PANEL_GROUPS[s.category]] = groups.get(PANEL_GROUPS[s.category], 0) + s.duration
        self.assertGreaterEqual(len(groups), 3, groups)
        self.assertLess(max(groups.values()) / p.total_seconds, 0.72, groups)
        zones = {int(s.src_start // 300) for s in p.segments}
        self.assertGreaterEqual(len(zones), 5, "precisa espalhar pelo vídeo, não só pelos primeiros minutos")

    def test_clip_lengths_follow_style(self):
        dyn = self.plan(target_seconds=300, style="dynamic")
        cin = self.plan(target_seconds=300, style="cinematic")
        avg = lambda p: p.total_seconds / len(p.segments)
        self.assertLess(avg(dyn), avg(cin))
        for s in dyn.segments:
            self.assertGreaterEqual(s.duration, 2.0)
            self.assertLessEqual(s.duration, 18.5)

    def test_no_overlap_inside_montage(self):
        p = self.plan(target_seconds=420)
        segs = sorted(p.segments, key=lambda s: s.src_start)
        for a, b in zip(segs, segs[1:]):
            self.assertLessEqual(a.src_end, b.src_start + 1e-6)

    def test_history_excludes_used_and_trims_to_free_parts(self):
        first = self.plan(target_seconds=300)
        used = [(s.src_start, s.src_end) for s in first.segments]
        second = self.plan(target_seconds=300, used=lambda fp: used)
        merged = iv.merge(used)
        for s in second.segments:
            self.assertFalse(iv.is_reused((s.src_start, s.src_end), merged, 1.0, 0.2), f"{s.src_start}-{s.src_end} repete algo já usado")
        self.assertFalse(second.needs_decision)
        self.assertGreater(second.history_blocked_seconds, 0)

    def test_partial_overlap_keeps_the_free_remainder(self):
        self.ms = [Moment(id="long", media_id="m1", start=100, end=120, score=90, category="acao",
                          scores={"peak_t": 114, "core_start": 112, "core_end": 117})]
        used = lambda fp: [(100.0, 108.0)]                     # os primeiros 8 s do momento já foram usados
        p = self.plan(target_seconds=60, used=used)
        self.assertEqual(len(p.segments), 1)
        s = p.segments[0]
        self.assertGreaterEqual(s.src_start, 109.0 - 1e-6)     # 108 + tolerância de 1 s
        self.assertLessEqual(s.src_end, 120.0 + 1e-6)

    def test_shift_trick_is_blocked(self):
        self.ms = [Moment(id="a", media_id="m1", start=200, end=210, score=95, category="acao", scores={"peak_t": 205}),
                   Moment(id="b", media_id="m1", start=203, end=213, score=95, category="acao", scores={"peak_t": 208}),
                   Moment(id="c", media_id="m1", start=900, end=910, score=60, category="fala", scores={"peak_t": 905})]
        p = self.plan(target_seconds=30, used=lambda fp: [(200.0, 210.0)])
        ids = {s.moment_id for s in p.segments}
        self.assertNotIn("a", ids)
        self.assertNotIn("b", ids)                              # "b" é o mesmo acontecimento deslocado 3 s
        self.assertIn("c", ids)

    def test_new_parts_differs_from_previous_and_from_history(self):
        first = self.plan(target_seconds=300, mode="initial", seed=0)
        used = [(s.src_start, s.src_end) for s in first.segments]
        second = self.plan(target_seconds=300, mode="new_parts", seed=1, used=lambda fp: used)
        for s in second.segments:
            self.assertFalse(iv.is_reused((s.src_start, s.src_end), iv.merge(used), 1.0, 0.2))
        ids1 = {s.moment_id for s in first.segments}
        ids2 = {s.moment_id for s in second.segments}
        self.assertLess(len(ids1 & ids2) / max(1, len(ids1)), 0.35)

    def test_new_parts_without_exporting_avoids_what_was_already_shown(self):
        first = self.plan(target_seconds=300, mode="initial", seed=0)
        seen = [["fp-m1", s.src_start, s.src_end] for s in first.segments]
        second = self.plan(target_seconds=300, mode="new_parts", seed=2, session_seen=seen, avoid_used=False)
        for s in second.segments:
            self.assertFalse(iv.is_reused((s.src_start, s.src_end), iv.merge([(a, b) for _, a, b in seen]), 0.5, 0.2))

    def test_shortfall_never_reuses_silently(self):
        self.ms = make_moments(n_action=5, n_humor=3, n_speech=2, seed=3)          # pouco material
        everything = self.plan(target_seconds=300, avoid_used=False)
        used = [(s.src_start, s.src_end) for s in everything.segments]
        p = self.plan(target_seconds=300, used=lambda fp: used)                    # tudo já foi usado
        self.assertTrue(p.needs_decision)
        self.assertLess(p.total_seconds, 300 * 0.5)
        for s in p.segments:
            self.assertFalse(iv.is_reused((s.src_start, s.src_end), iv.merge(used), 1.0, 0.2))
        self.assertGreater(p.reuse_extra_seconds, 0)
        self.assertTrue(any("Só há" in n for n in p.notes))
        # com a permissão explícita, completa e MARCA o que foi reutilizado
        p2 = self.plan(target_seconds=300, used=lambda fp: used, allow_reuse=True)
        self.assertGreater(p2.total_seconds, p.total_seconds)
        self.assertTrue(any(s.reused for s in p2.segments))
        self.assertFalse(p2.needs_decision)

    def test_discarded_never_and_pinned_always(self):
        self.ms[0].user_status = "discarded"
        self.ms[5].user_status = "pinned"
        self.ms[5].score = 5.0                                  # nota baixa, mas fixado
        p = self.plan(target_seconds=120)
        ids = {s.moment_id for s in p.segments}
        self.assertNotIn(self.ms[0].id, ids)
        self.assertIn(self.ms[5].id, ids)

    def test_rhythm_order_hook_and_finale_vs_chronological(self):
        chrono = self.plan(target_seconds=300, order="chronological")
        starts = [s.src_start for s in chrono.segments]
        self.assertEqual(starts, sorted(starts))
        rhythm = self.plan(target_seconds=300, order="rhythm")
        top2 = sorted(rhythm.segments, key=lambda s: -s.score)[:2]
        self.assertIs(rhythm.segments[0], top2[0])
        self.assertIs(rhythm.segments[-1], top2[1])

    def test_low_relevance_excluded_by_default_but_selectable_when_threshold_lowered(self):
        self.ms = [Moment(id="low", media_id="m1", start=50, end=62, score=12, category="baixa", scores={"peak_t": 55})]
        self.assertEqual(self.plan(target_seconds=30).segments, [])
        p = self.plan(target_seconds=30, min_score=0)
        self.assertEqual(len(p.segments), 1)

    def test_boundaries_do_not_cut_words(self):
        words = [Word(10.0 + i * 0.4, 10.3 + i * 0.4, f"p{i}") for i in range(30)]
        seg = SpeechSegment(10.0, 22.0, "x", words)
        ref = BoundaryRefiner({"m1": SpeechResult([seg], "whisper")}, durations={"m1": 100})
        s, e = ref("m1", 12.15, 18.05)                         # ambos caem no MEIO de palavras
        for w in words:
            self.assertFalse(w.start + 0.02 < s < w.end - 0.02, f"início corta a palavra {w.text}")
            self.assertFalse(w.start + 0.02 < e < w.end - 0.02, f"fim corta a palavra {w.text}")

    def test_boundaries_extend_over_ongoing_action(self):
        import numpy as np
        act = np.zeros(400, np.float32)
        act[100:140] = 0.9                                      # ação de 25 s a 35 s
        ref = BoundaryRefiner(act={"m1": act}, durations={"m1": 100})
        s, e = ref("m1", 30.0, 32.0)                            # corte começa e termina DENTRO da ação
        self.assertLess(s, 30.0)
        self.assertGreater(e, 32.0)
        self.assertLessEqual(30.0 - s, 2.1)


class AssembleTests(Base):
    def setUp(self):
        self.p = make_project()
        self.p.media["m1"].duration = HOUR
        self.p.media["m1"].fingerprint = "fp-m1"
        self.e = Editor(self.p)
        self.ms = make_moments(n_action=10, n_humor=6, n_speech=6, dur=1200)
        self.tmp = Path(tempfile.mkdtemp())
        self.hist = UsageHistory(self.tmp / "u.db")

    def gen(self, mode="initial", seed=0, **kw):
        pinned = pinned_segments(self.p)
        opts = MontageOptions(target_seconds=120, mode=mode, seed=seed, **kw)
        plan = plan_montage(self.ms, {"m1": self.p.media["m1"]}, self.hist.used_intervals, opts,
                            session_seen=self.p.montage.seen, pinned=pinned)
        apply_plan(self.p, self.e, plan, "Gerar montagem com IA")
        return plan

    def test_apply_replaces_ai_clips_keeps_pinned_and_is_one_undo(self):
        self.gen()
        v1 = self.p.clips_on("V1")
        self.assertTrue(v1 and all(c.origin == "ai" for c in v1))
        self.assertEqual(self.p.validate(), [])
        keep = v1[1]
        self.e.set_props([keep.id], volume_db=-3)
        self.e.trim_clip(keep.id, "right", keep.start + 3.0)       # editar/ajustar fixa o clipe
        self.assertTrue(self.p.clips[keep.id].pinned)
        before = {c.id for c in self.p.clips_on("V1")}
        self.gen(mode="new_parts", seed=1)
        after = self.p.clips_on("V1")
        self.assertIn(keep.id, {c.id for c in after}, "o clipe fixado sobrevive à nova geração")
        self.assertTrue(any(c.id not in before for c in after))
        self.assertEqual(self.p.validate(), [])
        self.assertGreaterEqual(len(self.p.montage.seen), 1)
        self.assertEqual(self.p.montage.generation, 2)
        self.p.undo()
        self.assertEqual({c.id for c in self.p.clips_on("V1")}, before)   # um Ctrl+Z volta a montagem inteira

    def test_history_recorded_from_timeline_and_next_generation_avoids_it(self):
        plan1 = self.gen()
        segs = used_segments_for_history(self.p)
        self.assertEqual(len(segs), len(self.p.clips_on("V1")))
        self.hist.record_export(self.p.id, self.p.name, self.p.montage.current_id, "/o.mp4", segs, duration=120)
        for c in self.p.clips_on("V1"):
            self.p.remove_clip(c.id)
        plan2 = self.gen(mode="new_parts", seed=5)
        used = iv.merge([(s.start, s.end) for s in segs])
        for s in plan2.segments:
            self.assertFalse(iv.is_reused((s.src_start, s.src_end), used, 1.0, 0.2))

    def test_timeline_clips_match_plan_source_ranges(self):
        plan = self.gen()
        v1 = self.p.clips_on("V1")
        self.assertEqual(len(v1), len(plan.segments))
        for c, s in zip(v1, plan.segments):
            self.assertAlmostEqual(c.src_in, s.src_start, delta=0.02)
            self.assertAlmostEqual(c.src_out, s.src_end, delta=0.1)


if __name__ == "__main__":
    unittest.main()

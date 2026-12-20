import random
import unittest

from tests.helpers import Base, make_project
from editor.model import Project
from editor.ops import Editor, EditError


def snap_state(p: Project) -> dict:
    d = p.to_dict()
    d.pop("modified", None)
    return d


class OpsTests(Base):
    def setUp(self):
        self.p = make_project()
        self.e = Editor(self.p)

    def add3(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=5)
        b = self.e.add_media_clip("m1", "V1", 5, src_in=30, duration=4)
        c = self.e.add_media_clip("m1", "V1", 9, src_in=50, duration=3)
        return a, b, c

    def test_insert_magnetic_and_order(self):
        a, b, c = self.add3()
        self.assertEqual([x.start for x in self.p.clips_on("V1")], [0, 5, 9])
        d = self.e.add_media_clip("m1", "V1", 6.0, src_in=70, duration=2)   # no meio do 2º clipe -> depois dele
        order = [x.id for x in self.p.clips_on("V1")]
        self.assertEqual(self.p.validate(), [])
        self.assertEqual(len(order), 4)
        self.assertEqual(sum(x.duration for x in self.p.clips_on("V1")), 14)

    def test_move_reorders_on_magnetic_track(self):
        a, b, c = self.add3()
        self.e.move_clips([c.id], 0.0)
        self.assertEqual([x.id for x in self.p.clips_on("V1")], [c.id, a.id, b.id])
        self.assertEqual(self.p.validate(), [])
        self.p.undo()
        self.assertEqual([x.id for x in self.p.clips_on("V1")], [a.id, b.id, c.id])

    def test_move_to_other_track_and_compact(self):
        a, b, c = self.add3()
        self.e.move_clips([b.id], 20.0, "V2")
        self.assertEqual(self.p.clips[b.id].track_id, "V2")
        self.assertAlmostEqual(self.p.clips[b.id].start, 20.0)
        self.assertEqual([x.start for x in self.p.clips_on("V1")], [0, 5])
        self.assertEqual(self.p.validate(), [])

    def test_free_track_never_overlaps(self):
        x = self.e.add_media_clip("img", "V3", 2.0, duration=3)
        y = self.e.add_media_clip("img", "V3", 3.0, duration=3)           # pede dentro do x
        self.assertGreaterEqual(self.p.clips[y.id].start, self.p.clips[x.id].end - 1e-6)
        self.assertEqual(self.p.validate(), [])

    def test_wrong_track_kind_rejected(self):
        with self.assertRaises(EditError):
            self.e.add_media_clip("mus", "V1", 0)
        m = self.e.add_media_clip("mus", "A2", 0, duration=10)
        self.assertEqual(m.kind, "audio")
        self.assertAlmostEqual(m.volume_db, -12.0)

    def test_trim_clamps_inside_source(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=5, duration=10)
        self.e.trim_clip(a.id, "left", -50)               # tenta estender antes do começo do arquivo
        c = self.p.clips[a.id]
        self.assertGreaterEqual(c.src_in, 0)
        self.assertAlmostEqual(c.src_in, 0, places=3)
        self.assertAlmostEqual(c.src_out, 15, places=3)    # saída do original não mudou
        self.e.trim_clip(a.id, "right", 5000)             # tenta passar do fim do arquivo (120 s)
        c = self.p.clips[a.id]
        self.assertLessEqual(c.src_out, 120 + 1e-6)
        self.assertEqual(self.p.validate(), [])

    def test_trim_min_duration(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=5, duration=10)
        self.e.trim_clip(a.id, "right", 0.0)
        self.assertGreaterEqual(self.p.clips[a.id].duration, self.e.min_dur() - 1e-9)
        self.e.trim_clip(a.id, "left", 99)
        self.assertGreaterEqual(self.p.clips[a.id].duration, self.e.min_dur() - 1e-9)
        self.assertEqual(self.p.validate(), [])

    def test_trim_left_free_track_respects_neighbor(self):
        x = self.e.add_media_clip("m2", "V2", 0, src_in=0, duration=4)
        y = self.e.add_media_clip("m2", "V2", 10, src_in=10, duration=5)
        self.e.trim_clip(y.id, "left", 1.0)
        self.assertGreaterEqual(self.p.clips[y.id].start, 4 - 1e-6)
        self.assertEqual(self.p.validate(), [])

    def test_split_preserves_source_continuity(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=8)
        self.e.set_props([a.id], fade_in=1.0, fade_out=2.0)
        new = self.e.split_at(3.0, [a.id])
        self.assertEqual(len(new), 1)
        l, r = self.p.clips[a.id], self.p.clips[new[0]]
        self.assertAlmostEqual(l.duration, 3.0, places=4)
        self.assertAlmostEqual(r.start, 3.0, places=4)
        self.assertAlmostEqual(r.src_in, 13.0, places=3)
        self.assertAlmostEqual(r.src_out, 18.0, places=3)
        self.assertEqual((l.fade_in, l.fade_out, r.fade_in, r.fade_out), (1.0, 0.0, 0.0, 2.0))
        self.assertEqual(self.p.validate(), [])
        self.p.undo()
        self.assertEqual(len(self.p.clips), 1)

    def test_split_too_close_to_edge_is_ignored(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=8)
        self.assertEqual(self.e.split_at(0.01, [a.id]), [])
        self.assertEqual(self.e.split_at(0.0, [a.id]), [])

    def test_delete_ripples_magnetic(self):
        a, b, c = self.add3()
        self.e.delete_clips([a.id])
        self.assertEqual([x.start for x in self.p.clips_on("V1")], [0, 4])
        self.assertEqual(self.p.validate(), [])

    def test_duplicate_goes_after_original(self):
        a, b, c = self.add3()
        n = self.e.duplicate_clips([a.id])[0]
        order = [x.id for x in self.p.clips_on("V1")]
        self.assertEqual(order[:3], [a.id, n, b.id])
        self.assertTrue(self.p.clips[n].pinned)
        self.assertEqual(self.p.validate(), [])

    def test_speed_changes_duration_not_source_range(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=8)
        self.e.set_props([a.id], speed=2.0)
        c = self.p.clips[a.id]
        self.assertAlmostEqual(c.duration, 4.0, places=3)
        self.assertAlmostEqual(c.src_out - c.src_in, 8.0, places=3)
        self.assertEqual(self.p.validate(), [])

    def test_props_clamped(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=4)
        self.e.set_props([a.id], volume_db=99, fade_in=10)
        c = self.p.clips[a.id]
        self.assertEqual(c.volume_db, 12.0)
        self.assertLessEqual(c.fade_in, c.duration)
        self.e.set_transform([a.id], opacity=5, scale=-3, crop_l=0.8, crop_r=0.8)
        t = self.p.clips[a.id].transform
        self.assertEqual(t.opacity, 1.0)
        self.assertGreaterEqual(t.scale, 0.02)
        self.assertLessEqual(t.crop_l + t.crop_r, 0.95 + 1e-9)

    def test_separate_audio(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=4)
        s = self.e.separate_audio(a.id)
        self.assertEqual(s.kind, "audio")
        self.assertTrue(self.p.clips[a.id].muted)
        self.assertAlmostEqual(s.start, 0.0)
        self.assertEqual(self.p.validate(), [])

    def test_locked_track_blocks_edits(self):
        a = self.e.add_media_clip("img", "V3", 0, duration=3)
        self.e.set_track("V3", locked=True)
        with self.assertRaises(EditError):
            self.e.move_clips([a.id], 5)
        with self.assertRaises(EditError):
            self.e.trim_clip(a.id, "right", 9)

    def test_source_overlap_warning(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=5)
        b = self.e.add_media_clip("m1", "V1", 5, src_in=12, duration=5)
        ov = self.e.source_overlaps()
        self.assertIn(a.id, ov)
        self.assertIn(b.id, ov)

    def test_media_removal_does_not_touch_file_and_removes_clips(self):
        a = self.e.add_media_clip("m1", "V1", 0, src_in=10, duration=5)
        removed = self.p.remove_media("m1")
        self.assertEqual(removed, [a.id])
        self.assertNotIn("m1", self.p.media)

    def test_fuzz_operations_keep_invariants_and_undo_is_exact(self):
        """500 operações aleatórias: o projeto sempre válido; desfazer tudo = estado inicial; refazer tudo = estado final."""
        rnd = random.Random(1234)
        p = make_project()
        e = Editor(p)
        e.add_media_clip("m1", "V1", 0, src_in=0, duration=6)
        initial = snap_state(p)
        p.clear_undo()
        applied = 0
        for step in range(500):
            ids = list(p.clips)
            op = rnd.choice(["add", "add", "move", "trim", "split", "delete", "dup", "props", "tf", "speed", "sep"])
            try:
                if op == "add":
                    kind = rnd.choice(["m1", "m2", "img", "mus"])
                    track = {"m1": rnd.choice(["V1", "V2"]), "m2": rnd.choice(["V1", "V2", "A1"]), "img": rnd.choice(["V3", "V2", "V1"]), "mus": rnd.choice(["A2", "A3"])}[kind]
                    e.add_media_clip(kind, track, rnd.uniform(0, 60), src_in=rnd.uniform(0, 40), duration=rnd.uniform(0.2, 12))
                elif not ids:
                    continue
                elif op == "move":
                    c = p.clips[rnd.choice(ids)]
                    pool = [t.id for t in p.tracks.values() if e.track_ok(c.kind, t.id)]
                    e.move_clips([c.id], rnd.uniform(-2, 80), rnd.choice(pool))
                elif op == "trim":
                    e.trim_clip(rnd.choice(ids), rnd.choice(["left", "right"]), rnd.uniform(-5, 90))
                elif op == "split":
                    e.split_at(rnd.uniform(0, 60), [rnd.choice(ids)])
                elif op == "delete":
                    e.delete_clips([rnd.choice(ids)])
                elif op == "dup":
                    e.duplicate_clips([rnd.choice(ids)])
                elif op == "props":
                    e.set_props([rnd.choice(ids)], volume_db=rnd.uniform(-80, 20), fade_in=rnd.uniform(0, 5), fade_out=rnd.uniform(0, 5))
                elif op == "tf":
                    e.set_transform([rnd.choice(ids)], opacity=rnd.uniform(-1, 2), scale=rnd.uniform(-1, 9), crop_l=rnd.uniform(0, 1), crop_r=rnd.uniform(0, 1))
                elif op == "speed":
                    e.set_props([rnd.choice(ids)], speed=rnd.uniform(0.1, 6))
                elif op == "sep":
                    c = p.clips[rnd.choice(ids)]
                    if c.kind == "video":
                        e.separate_audio(c.id)
            except EditError:
                pass
            applied += 1
            problems = p.validate()
            self.assertEqual(problems, [], f"passo {step} op={op}: {problems[:3]}")
        final = snap_state(p)
        n = 0
        while p.undo():
            n += 1
        self.assertGreater(n, 50)
        self.assertEqual(snap_state(p), initial)
        while p.redo():
            pass
        self.assertEqual(snap_state(p), final)


if __name__ == "__main__":
    unittest.main()

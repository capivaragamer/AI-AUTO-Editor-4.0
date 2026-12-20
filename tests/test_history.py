import tempfile
import unittest
from pathlib import Path

from tests.helpers import Base
from history import intervals as iv
from history.store import UsageHistory, UsedSegment


class IntervalTests(Base):
    def test_merge(self):
        self.assertEqual(iv.merge([(5, 8), (0, 3), (2, 4), (8, 9)]), [(0, 4), (5, 9)])
        self.assertEqual(iv.merge([(0, 1), (1.5, 2)], gap=1.0), [(0, 2)])

    def test_shifted_cut_is_still_reuse(self):
        used = [(100.0, 110.0)]
        # deslocar o corte alguns segundos NÃO engana a comparação (continua sendo o mesmo acontecimento)
        for shifted in [(102.0, 112.0), (103.0, 113.0), (106.0, 116.0), (97.0, 107.0), (98.0, 104.0)]:
            self.assertTrue(iv.is_reused(shifted, used), shifted)
        # já um trecho que só encosta no fim do usado e tem conteúdo novo de verdade, não
        self.assertFalse(iv.is_reused((109.5, 118.0), used))
        self.assertFalse(iv.is_reused((120.0, 130.0), used))
        self.assertFalse(iv.is_reused((80.0, 90.0), used))

    def test_tolerance_catches_neighbour_just_outside(self):
        used = [(100.0, 110.0)]
        self.assertTrue(iv.is_reused((110.5, 111.5), used, tolerance=1.0, ratio=0.2))     # colado no fim do usado
        self.assertFalse(iv.is_reused((112.0, 118.0), used, tolerance=1.0, ratio=0.2))

    def test_free_parts(self):
        free = iv.free_parts((0, 100), [(10, 20), (50, 60)], tolerance=1.0)
        self.assertEqual(free, [(0, 9), (21, 49), (61, 100)])


class HistoryTests(Base):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.h = UsageHistory(self.dir / "u.db")

    def seg(self, a, b, fp="fpA"):
        return UsedSegment(fp, a, b, moment_id=f"m{a}", timeline_start=0, name="jogo.mp4", path="/x/jogo.mp4", media_duration=600)

    def test_record_and_query(self):
        self.h.record_export("p1", "Proj", "mont1", "/out/a.mp4", [self.seg(10, 20), self.seg(100, 130)], duration=40)
        self.assertEqual(self.h.used_intervals("fpA"), [(10, 20), (100, 130)])
        self.assertTrue(self.h.is_used("fpA", 12, 18))
        self.assertFalse(self.h.is_used("fpA", 200, 210))
        self.assertEqual(self.h.used_intervals("outro"), [])

    def test_persists_after_reopen(self):
        self.h.record_export("p1", "Proj", "m", "/o.mp4", [self.seg(10, 20)])
        self.h.close()
        h2 = UsageHistory(self.dir / "u.db")
        self.assertEqual(h2.used_intervals("fpA"), [(10, 20)])
        self.assertEqual(len(h2.list_exports()), 1)

    def test_rename_does_not_lose_history(self):
        # a identidade é o conteúdo (fingerprint), não o caminho
        self.h.record_export("p1", "Proj", "m", "/o.mp4", [UsedSegment("fpA", 10, 20, path="/antigo/nome.mp4")])
        self.assertTrue(self.h.is_used("fpA", 11, 19))

    def test_availability(self):
        self.h.record_export("p1", "Proj", "m", "/o.mp4", [self.seg(0, 60)])
        av = self.h.availability("fpA", 600, tolerance=1.0)
        self.assertAlmostEqual(av["used_seconds"], 60)
        self.assertAlmostEqual(av["free_seconds"], 600 - 61, places=3)

    def test_delete_export_frees_parts(self):
        e1 = self.h.record_export("p1", "Proj", "m1", "/a.mp4", [self.seg(10, 20)])
        e2 = self.h.record_export("p1", "Proj", "m2", "/b.mp4", [self.seg(50, 60)])
        self.h.delete_export(e1)
        self.assertEqual(self.h.used_intervals("fpA"), [(50, 60)])
        self.h.clear()
        self.assertEqual(self.h.used_intervals("fpA"), [])
        self.assertEqual(self.h.list_exports(), [])

    def test_reuse_flag_recorded(self):
        self.h.record_export("p", "P", "m1", "/a.mp4", [self.seg(10, 20)])
        e = self.h.record_export("p", "P", "m2", "/b.mp4", [self.seg(12, 19)])
        self.assertTrue(self.h.export_segments(e)[0]["reused"])


if __name__ == "__main__":
    unittest.main()

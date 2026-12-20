import json
import time
import unittest
from pathlib import Path
import tempfile

from tests.helpers import Base, make_project
from editor.ops import Editor
from projects.persistence import ProjectIO, RecentProjects
from projects.autosave import AutoSaver


class PersistenceTests(Base):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.io = ProjectIO(self.tmp / "bk", keep_backups=3)
        self.p = make_project()
        e = Editor(self.p)
        e.add_media_clip("m1", "V1", 0, src_in=10, duration=5)
        e.add_media_clip("mus", "A2", 0, duration=20)
        e.add_text_clip("V3", 1.0, "Olá, mundo — ação!")
        self.path = self.tmp / "p.aae"

    def test_roundtrip_is_lossless(self):
        self.io.save(self.p, self.path)
        q, warn = self.io.load(self.path)
        self.assertEqual(warn, "")
        a, b = self.p.to_dict(), q.to_dict()
        for d in (a, b):
            d.pop("modified")
        self.assertEqual(a, b)
        self.assertEqual(q.validate(), [])

    def test_atomic_no_partial_file(self):
        self.io.save(self.p, self.path)
        self.assertFalse((self.tmp / "p.aae.tmp").exists())

    def test_backup_rotation_keeps_n(self):
        for i in range(6):
            self.p.update_settings(width=1920 + 2 * i)
            self.io._last_backup.clear()
            self.io.save(self.p, self.path)
            time.sleep(0.01)
        self.assertLessEqual(len(self.io.list_backups(self.p)), 3)
        self.assertGreaterEqual(len(self.io.list_backups(self.p)), 1)

    def test_corrupted_file_recovers_from_backup(self):
        self.io.save(self.p, self.path)
        self.p.update_settings(width=1280)
        self.io._last_backup.clear()
        self.io.save(self.p, self.path)                  # cria backup da versão anterior
        self.path.write_text("{ isto não é json", encoding="utf-8")
        q, warn = self.io.load(self.path)
        self.assertIn("danificado", warn)
        self.assertEqual(len(q.clips), len(self.p.clips))
        self.assertTrue((self.tmp / "p.corrompido.aae").exists())

    def test_autosave_writes_in_background_and_marks_clean(self):
        self.path = self.tmp / "auto.aae"
        self.p.path = str(self.path)
        a = AutoSaver(self.io, interval_s=5)
        self.assertTrue(self.p.dirty)
        self.assertTrue(a.tick(self.p))
        self.io.wait()
        self.assertTrue(self.path.exists())
        self.assertFalse(self.p.dirty)
        self.assertFalse(a.tick(self.p))                 # nada mudou: não regrava

    def test_missing_file_message(self):
        from app.errors import ProjectError
        with self.assertRaises(ProjectError):
            self.io.load(self.tmp / "nao_existe.aae")

    def test_recent_list(self):
        r = RecentProjects(self.tmp / "recent.json")
        self.io.save(self.p, self.path)
        r.touch(self.p)
        self.assertEqual(r.items()[0]["path"], str(self.path))
        self.path.unlink()
        self.assertEqual(r.items(), [])


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path

from cache.manager import CacheManager


class CacheManagerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()) / "cache"
        self.cache = CacheManager(self.root, max_gb=1)

    def test_artifact_paths_are_separated_and_created(self):
        paths = [
            self.cache.analysis("abc"),
            self.cache.peaks("abc"),
            self.cache.pcm("abc", 48000),
            self.cache.proxy("abc", 540),
            self.cache.thumb("abc"),
            self.cache.text_image("title"),
        ]
        self.assertEqual(len(set(paths)), len(paths))
        for path in paths:
            self.assertTrue(path.parent.is_dir())
            self.assertEqual(path.parent.parent, self.root)

    def test_strip_and_temp_directories_are_unique(self):
        self.assertEqual(self.cache.strip_dir("media-a"), self.cache.strip_dir("media-a"))
        a, b = self.cache.tmp_dir(), self.cache.tmp_dir()
        self.assertNotEqual(a, b)
        self.assertTrue(a.is_dir() and b.is_dir())
        self.assertTrue(a.name.startswith("aae_"))

    def test_cleanup_tmp_only_removes_old_temp_and_preserves_assets(self):
        asset = self.cache.thumb("keep")
        asset.write_bytes(b"keep")
        stale = self.cache.tmp_dir()
        (stale / "partial").write_bytes(b"partial")
        # Simula pasta temporária abandonada sem esperar um dia.
        import os
        os.utime(stale, (1, 1))
        removed = self.cache.cleanup_tmp(older_than_s=0)
        self.assertGreaterEqual(removed, 1)
        self.assertFalse(stale.exists())
        self.assertEqual(asset.read_bytes(), b"keep")

    def test_preview_audio_and_cache_management_api(self):
        preview = self.cache.preview_audio("project-1")
        self.assertTrue(preview.parent.is_dir())
        thumb = self.cache.thumb("media-1")
        thumb.write_bytes(b"thumbnail")
        sizes = self.cache.sizes()
        self.assertIn("thumbs", sizes)
        self.assertEqual(sizes["thumbs"], len(b"thumbnail"))
        freed = self.cache.clear("thumbs")
        self.assertEqual(freed, len(b"thumbnail"))
        self.assertFalse(thumb.exists())
        self.assertEqual(self.cache.sizes()["thumbs"], 0)

    def test_rejects_path_traversal_and_empty_keys(self):
        with self.assertRaises(ValueError):
            self.cache.dir("../outside")
        with self.assertRaises(ValueError):
            self.cache.analysis("")


if __name__ == "__main__":
    unittest.main()

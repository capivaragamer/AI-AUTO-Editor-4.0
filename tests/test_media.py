import shutil
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from tests.helpers import Base
from tests import synth
from app.errors import MediaError
from app.tasks import CancelToken, Cancelled
from cache.manager import CacheManager
from media import ffmpeg_tools as ff
from media.fingerprint import fingerprint
from media.importer import collect_files, import_files
from media.probe import probe_media
from media.proxy import make_proxy, needs_proxy
from media.thumbnails import make_strip, make_thumbnail, strip_frame, strip_info
from media.waveform import WaveformStore
from app.settings import ProxySettings


class MediaTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="aae_media_"))
        cls.video = cls.tmp / "marker.mp4"
        synth.make_marker_video(cls.video, duration=8.0, fps=30)
        cls.cache = CacheManager(cls.tmp / "cache")

    def test_probe_video(self):
        m = probe_media(self.video)
        self.assertEqual(m.kind, "video")
        self.assertEqual((m.width, m.height), (320, 180))
        self.assertAlmostEqual(m.fps, 30.0, places=2)
        self.assertAlmostEqual(m.duration, 8.0, delta=0.1)
        self.assertTrue(m.has_audio and m.has_video)
        self.assertEqual(m.sample_rate, 48000)
        self.assertTrue(m.fingerprint)

    def test_probe_image_and_audio(self):
        img = self.tmp / "a.png"
        Image.new("RGB", (64, 48), (200, 10, 10)).save(img)
        m = probe_media(img)
        self.assertEqual((m.kind, m.width, m.height), ("image", 64, 48))
        self.assertFalse(m.has_audio)
        wav = self.tmp / "a.wav"
        synth.write_wav(wav, synth.marker_audio(2.0))
        a = probe_media(wav)
        self.assertEqual(a.kind, "audio")
        self.assertAlmostEqual(a.duration, 2.0, delta=0.05)
        self.assertEqual(a.audio_role, "sfx")                    # curto -> efeito

    def test_invalid_file_gives_friendly_error(self):
        bad = self.tmp / "falso.mp4"
        bad.write_text("isto não é um vídeo")
        with self.assertRaises(MediaError) as cm:
            probe_media(bad)
        self.assertIn("falso.mp4", cm.exception.message)
        with self.assertRaises(MediaError):
            probe_media(self.tmp / "nao_existe.mp4")

    def test_fingerprint_survives_rename_and_copy(self):
        c = self.tmp / "outro_nome.mp4"
        shutil.copy2(self.video, c)
        self.assertEqual(fingerprint(self.video), fingerprint(c))
        other = self.tmp / "other.mp4"
        synth.make_marker_video(other, duration=3.0, seed=5)
        self.assertNotEqual(fingerprint(self.video), fingerprint(other))

    def test_collect_and_import(self):
        d = self.tmp / "pasta"
        (d / "sub").mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.video, d / "x.mp4")
        shutil.copy2(self.video, d / "sub" / "x_copia.mp4")     # mesmo conteúdo
        (d / "notas.txt").write_text("ignorar")
        (d / "falso.mkv").write_text("lixo")
        files = collect_files([d])
        names = sorted(f.name for f in files)
        self.assertEqual(names, ["falso.mkv", "x.mp4", "x_copia.mp4"])
        res = import_files(files, lambda fp: None)
        self.assertEqual(len(res.added), 1)                      # duplicado por conteúdo é unido
        self.assertEqual(len(res.existing), 1)
        self.assertEqual([Path(p).name for p, _ in res.failed], ["falso.mkv"])

    def test_thumbnail_not_black(self):
        m = probe_media(self.video)
        t = make_thumbnail(m, self.cache, 160)
        self.assertTrue(t and t.exists())
        with Image.open(t) as im:
            self.assertEqual(im.width, 160)
            self.assertGreater(np.asarray(im.convert("L")).mean(), 15)

    def test_waveform_real_peaks(self):
        m = probe_media(self.video)
        store = WaveformStore(self.cache)
        self.assertIsNone(store.get(m))                          # ainda não calculado: não bloqueia
        pk = store.ensure(m)
        self.assertAlmostEqual(pk.duration, m.duration, delta=0.2)
        self.assertGreater(float(pk.pmax.max()), 0.05)
        self.assertLessEqual(float(pk.pmax.max()), 1.0)
        mins, maxs = pk.slice(1.0, 3.0, 100)
        self.assertEqual((len(mins), len(maxs)), (100, 100))
        self.assertTrue(np.all(maxs >= mins))
        store2 = WaveformStore(self.cache)                       # veio do disco
        self.assertIsNotNone(store2.get(m))

    def test_strip_frames(self):
        m = probe_media(self.video)
        self.assertTrue(make_strip(m, self.cache))
        info = strip_info(m, self.cache)
        self.assertEqual(info["step"], 1.0)
        self.assertAlmostEqual(info["count"], 8, delta=1)
        self.assertTrue(strip_frame(m, self.cache, 3.4).exists())

    def test_proxy_is_cfr_small_and_silent(self):
        m = probe_media(self.video)
        p = make_proxy(m, self.cache, height=90)
        pm = probe_media(p, with_fingerprint=False)
        self.assertEqual(pm.height, 90)
        self.assertAlmostEqual(pm.fps, 30.0, places=2)
        self.assertFalse(pm.has_audio)
        self.assertFalse(pm.is_vfr)
        self.assertAlmostEqual(pm.duration, m.duration, delta=0.1)

    def test_needs_proxy_rules(self):
        m = probe_media(self.video)
        cfg = ProxySettings()
        self.assertFalse(needs_proxy(m, cfg))
        m.height, m.video_codec = 2160, "hevc"
        self.assertTrue(needs_proxy(m, cfg))

    def test_progress_is_real_and_cancel_kills_process(self):
        m = probe_media(self.video)
        seen = []
        ff.run_with_progress(["-i", str(self.video), "-vf", "scale=160:90", "-f", "null", "-"], m.duration, None, seen.append)
        self.assertGreaterEqual(len(seen), 2)
        self.assertEqual(seen[-1], 1.0)
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(seen, seen[1:])))
        tok = CancelToken()
        long_src = self.tmp / "long.mp4"
        synth.make_marker_video(long_src, duration=20.0, fps=30, audio=False)
        import threading
        threading.Timer(0.15, tok.cancel).start()
        t0 = time.time()
        with self.assertRaises(Cancelled):
            ff.run_with_progress(["-re", "-i", str(long_src), "-f", "null", "-"], 20.0, tok, None)
        self.assertLess(time.time() - t0, 5.0)

    def test_marker_frame_decode_roundtrip(self):
        import cv2
        cap = cv2.VideoCapture(str(self.video))
        for want in (0, 1, 29, 30, 100, 239):
            cap.set(cv2.CAP_PROP_POS_FRAMES, want)
            ok, fr = cap.read()
            self.assertTrue(ok)
            self.assertEqual(synth.decode_idx(fr), want)


if __name__ == "__main__":
    unittest.main()

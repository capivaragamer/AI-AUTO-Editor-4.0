import tempfile
import threading
import time
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tests.helpers import Base
from tests import synth
from app.settings import AudioSettings, Settings
from audio.mixer import AudioMixer
from cache.manager import CacheManager
from editor.model import Project, ProjectSettings
from editor.ops import Editor
from hardware.detect import HardwareInfo
from hardware.tuning import build_profile
from media import ffmpeg_tools as ff
from media.pcm import PcmCache
from media.probe import probe_media
from media.proxy import make_proxy
from preview.compositor import Compositor
from preview.engine import AsyncRenderer, PreviewAudio
from preview.frame_source import FrameSource
from render.encoders import EncodeSettings
from render.exporter import Exporter

FPS = 30


def read_frames(path):
    cap = cv2.VideoCapture(str(path))
    out = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        out.append(fr)
    cap.release()
    return out


def mad(a, b):
    return float(np.abs(a.astype(int) - b.astype(int)).mean())


class PreviewTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="aae_prev_"))
        cls.src = cls.tmp / "src.mp4"
        synth.make_marker_video(cls.src, duration=10.0, fps=FPS, seed=4)
        cls.white = cls.tmp / "white.mp4"
        ff.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=white:s=320x180:r={FPS}:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.white)])
        cls.img = cls.tmp / "g.png"
        arr = np.zeros((90, 160, 3), np.uint8)
        arr[...] = (30, 200, 60)
        arr[:, :20] = (255, 255, 255)
        Image.fromarray(arr).save(cls.img)
        cls.cache = CacheManager(cls.tmp / "cache")
        cls.pcm = PcmCache(cls.cache)
        cls.m_src, cls.m_white, cls.m_img = (probe_media(x) for x in (cls.src, cls.white, cls.img))
        cls.cfg = Settings()
        cls.hw = HardwareInfo(threads=2, ram_total_gb=4)
        cls.profile = build_profile(cls.hw, cls.cfg)

    def setUp(self):
        self.p = Project("prev", ProjectSettings(width=320, height=180, fps_num=FPS, fps_den=1))
        for m in (self.m_src, self.m_white, self.m_img):
            self.p.add_media(m)
        self.e = Editor(self.p)
        self.fs = FrameSource(self.cache)
        self.comp = Compositor(self.p, self.fs, self.cache)

    def tearDown(self):
        self.fs.close()

    # ------------------------------------------------------------------ fonte de quadros
    def test_frame_source_sequential_and_random_seek_are_exact(self):
        for want in (0, 1, 2, 3, 40, 41, 120, 5, 299, 150):                     # sequencial, salto curto, longo e para trás
            fr = self.fs.video_frame(self.m_src, want / FPS)
            self.assertEqual(synth.decode_idx(fr), want)

    def test_proxy_is_used_when_available_and_geometry_still_matches(self):
        proxy = make_proxy(self.m_src, self.cache, height=90)
        self.assertTrue(proxy.exists())
        self.fs = FrameSource(self.cache, proxy_height=90)
        self.comp = Compositor(self.p, self.fs, self.cache)
        fr = self.fs.video_frame(self.m_src, 2.0)
        self.assertEqual(fr.shape[:2], (90, 160))                                  # leu o proxy, não o original
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=2.0, duration=2.0)
        out = self.comp.render(0.5, 320, 180)                                      # compositor escala o proxy para a tela
        self.assertEqual(out.shape, (180, 320, 3))
        same_time = self.fs.video_frame(self.m_src, 2.5)                           # o compositor mostra o instante 0,5 s => original em 2,5 s
        self.assertLess(mad(out[40:], cv2.resize(same_time, (320, 180))[40:]), 6)

    # ------------------------------------------------------------------ compositor == exportação
    def build_scene(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=1.0, duration=2.0)
        self.e.add_media_clip(self.m_src.id, "V1", 2.0, src_in=5.0, duration=2.0)
        w = self.e.add_media_clip(self.m_white.id, "V2", 0.5, duration=2.0)
        self.e.set_transform([w.id], scale=0.45, x=0.22, y=-0.2, rotation=30)       # girado 30° (sentido horário)
        g = self.e.add_media_clip(self.m_img.id, "V3", 1.0, duration=2.5)
        self.e.set_transform([g.id], scale=0.6, x=-0.25, y=0.15, opacity=0.6, crop_l=0.125)
        self.e.set_props([g.id], fade_in=0.5, fade_out=0.5)
        extra = self.p.add_track("video", sub="Texto")                                # faixa nova no topo (V4)
        self.e.add_text_clip(extra.id, 0.2, "AÇÃO", duration=1.5, color="#FFFF00")

    def test_preview_matches_export_frame_by_frame(self):
        self.build_scene()
        out = self.tmp / "cmp.mp4"
        ex = Exporter(self.p, self.cache, self.cfg, self.hw, self.profile, self.pcm, None)
        res = ex.export(out, EncodeSettings(width=320, height=180, fps_num=FPS, fps_den=1, encoder="cpu", quality="max", chunk_seconds=20))
        self.assertTrue(res.validation.ok, res.validation.problems)
        frames = read_frames(out)
        self.assertEqual(len(frames), 120)
        worst, scores = 0.0, []
        for k in (0, 5, 14, 15, 20, 29, 30, 45, 60, 75, 89, 90, 105, 119):         # antes/depois de cada overlay, nos fades, nas junções
            pv = self.comp.render(k / FPS, 320, 180)
            d = mad(pv, frames[k])
            scores.append((k, round(d, 2)))
            worst = max(worst, d)
        self.assertLess(worst, 7.0, f"prévia diverge da exportação: {scores}")
        # máscara do retângulo branco girado: mesma posição/ângulo/tamanho (sinal da rotação!)
        k = 45
        pv, ex_f = self.comp.render(k / FPS, 320, 180), frames[k]
        mp = (pv.min(axis=2) > 235)[:, 160:]                                          # só a metade direita (onde está o overlay branco)
        me = (ex_f.min(axis=2) > 235)[:, 160:]
        iou = (mp & me).sum() / max(1, (mp | me).sum())
        self.assertGreater(int(mp.sum()), 500)
        self.assertGreater(iou, 0.85, f"geometria do overlay girado diverge (IoU {iou:.2f})")

    def test_preview_shows_the_right_clip_and_respects_cuts_order_and_hidden_tracks(self):
        a = self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=1.0, duration=1.0)
        b = self.e.add_media_clip(self.m_src.id, "V1", 1.0, src_in=6.0, duration=1.0)
        self.e.move_clips([b.id], 0.0)                                              # reordena
        order = [(c.src_in, c.duration) for c in self.p.clips_on("V1")]
        exp = []
        for s, d in order:
            exp += list(range(int(round(s * FPS)), int(round(s * FPS)) + int(round(d * FPS))))
        got = [synth.decode_idx(self.comp.render(k / FPS, 320, 180)) for k in range(60)]
        self.assertEqual(got, exp)
        self.assertEqual(float(self.comp.render(2.5, 320, 180).max()), 0.0)          # depois do fim: preto
        ov = self.e.add_media_clip(self.m_white.id, "V2", 0.0, duration=2.0)
        self.assertGreater(float(self.comp.render(0.5, 320, 180)[90, 160].min()), 240)
        self.e.set_track("V2", hidden=True)
        self.assertLess(float(self.comp.render(0.5, 320, 180)[90, 160].min()), 240)

    # ------------------------------------------------------------------ renderizador assíncrono
    def test_async_renderer_latest_request_wins_and_never_blocks_caller(self):
        class Slow:
            def __init__(self):
                self.p = Project("x")
                self.calls = []
            def render(self, t, w, h):
                time.sleep(0.05)
                self.calls.append(t)
                return np.full((h, w, 3), int(t) % 255, np.uint8)
        slow = Slow()
        got = []
        r = AsyncRenderer(slow, lambda t, fr, rev: got.append(t))
        r.set_size(64, 36)
        t0 = time.time()
        for i in range(60):
            r.request(float(i))                                                     # arrastar o playhead rapidamente
        self.assertLess(time.time() - t0, 0.05, "request() precisa ser instantâneo")
        deadline = time.time() + 3
        while (not got or got[-1] != 59.0) and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(got[-1], 59.0)                                             # o último pedido foi o entregue
        self.assertLess(len(slow.calls), 20, "pedidos antigos devem ser descartados, não enfileirados")
        r.stop()

    def test_async_renderer_cache_and_invalidation(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=2.0)
        got = []
        r = AsyncRenderer(self.comp, lambda t, fr, rev: got.append((t, rev)))
        r.set_size(320, 180)
        a = r.render_sync(0.5)
        b = r.render_sync(0.5)
        self.assertIs(a, b)                                                         # cache por (revisão, quadro, tamanho)
        r.invalidate(5)
        c = r.render_sync(0.5)
        self.assertIsNot(a, c)
        r.stop()

    # ------------------------------------------------------------------ áudio da prévia
    def test_preview_audio_is_built_by_the_same_mixer_and_debounced(self):
        self.pcm.ensure(self.m_src)
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=2.0, duration=2.0)
        ready = []
        pa = PreviewAudio(self.p, self.cache, self.pcm, AudioSettings(), lambda path, rev: ready.append(rev), debounce_s=0.1)
        for _ in range(5):                                                          # várias edições seguidas = UMA construção
            pa.mark_dirty()
            time.sleep(0.02)
        deadline = time.time() + 10
        while not ready and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(ready), 1)
        self.assertTrue(pa.path.exists())
        wav, _ = synth.read_wav(pa.path)
        ref, _ = AudioMixer(self.p, AudioSettings(), pcm=self.pcm).mix()
        n = min(len(wav), len(ref))
        self.assertLess(float(np.abs(wav[:n] - ref[:n]).max()), 1 / 32768 + 1e-6)   # idêntico ao mix da exportação (só a quantização de 16 bits)
        self.assertEqual(pa.ready_revision, self.p.revision)


if __name__ == "__main__":
    unittest.main()

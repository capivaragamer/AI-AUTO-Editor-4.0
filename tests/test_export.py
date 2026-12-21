import shutil
import tempfile
from contextlib import contextmanager
import threading
import time
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tests.helpers import Base
from tests import synth
from app.errors import ExportError
from app.settings import Settings
from app.tasks import CancelToken, Cancelled
from audio.mixer import AudioMixer
from cache.manager import CacheManager
from editor.model import Project, ProjectSettings
from editor.ops import Editor
from hardware.detect import GpuInfo, HardwareInfo
from hardware.tuning import build_profile
from history.store import UsageHistory
from media import ffmpeg_tools as ff
from media.pcm import PcmCache
from media.probe import probe_media
from render.encoders import EncodeSettings
from render.exporter import Exporter
from render.validate import timestamp_quality, validate_output

SR = 48000
FPS = 30


def read_frames(path) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    out = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        out.append(fr)
    cap.release()
    return out


def idx_seq(frames) -> list[int]:
    return [synth.decode_idx(f) for f in frames]


def decode_audio(path) -> np.ndarray:
    r = ff.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le", "pipe:1"], binary=True)
    return np.frombuffer(r.stdout, np.float32).reshape(-1, 2)


def lag_of(a, b) -> int:
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    c = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    k = int(np.argmax(c))
    return k if k < n // 2 else k - n


class ExportTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="aae_exp_"))
        cls.src = cls.tmp / "src.mp4"
        synth.make_marker_video(cls.src, duration=12.0, fps=FPS, seed=3)
        cls.white = cls.tmp / "white.mp4"
        ff.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=white:s=320x180:r={FPS}:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.white)])
        cls.red = cls.tmp / "red.png"
        Image.new("RGB", (64, 64), (255, 0, 0)).save(cls.red)
        cls.wide = cls.tmp / "narrow.mp4"
        synth.make_marker_video(cls.wide, duration=4.0, fps=FPS, w=240, h=180, seed=9, audio=False)
        cls.cache = CacheManager(cls.tmp / "cache")
        cls.pcm = PcmCache(cls.cache)
        cls.cfg = Settings()
        cls.hw = HardwareInfo(threads=2, ram_total_gb=4)
        cls.profile = build_profile(cls.hw, cls.cfg)
        cls.m_src, cls.m_white, cls.m_red, cls.m_narrow = (probe_media(x) for x in (cls.src, cls.white, cls.red, cls.wide))

    def setUp(self):
        self.p = Project("export", ProjectSettings(width=320, height=180, fps_num=FPS, fps_den=1))
        for m in (self.m_src, self.m_white, self.m_red, self.m_narrow):
            self.p.add_media(m)
        self.e = Editor(self.p)
        self.hist = UsageHistory(self.tmp / f"h_{id(self)}.db")
        self.out = self.tmp / f"out_{id(self)}.mp4"

    def es(self, **kw):
        base = dict(width=320, height=180, fps_num=FPS, fps_den=1, codec="h264", encoder="cpu", quality="balanced", container="mp4", chunk_seconds=20.0)
        base.update(kw)
        return EncodeSettings(**base)

    def exporter(self, hw=None):
        return Exporter(self.p, self.cache, self.cfg, hw or self.hw, self.profile, self.pcm, self.hist)

    def run_export(self, es=None, **kw):
        res = self.exporter(kw.pop("hw", None)).export(self.out, es or self.es(), **kw)
        return res

    # ------------------------------------------------------------------ cortes, ordem, quadros
    def test_export_enters_gpu_gate_before_render_and_releases_after(self):
        events = []
        class FakeGate:
            @contextmanager
            def use(self, owner):
                events.append(("enter", owner))
                yield
                events.append(("exit", owner))
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=1.0, duration=1.0)
        exporter = Exporter(self.p, self.cache, self.cfg, self.hw, self.profile, self.pcm, self.hist, gate=FakeGate())
        result = exporter.export(self.out, self.es())
        self.assertTrue(result.validation.ok, result.validation.problems)
        self.assertEqual(events, [("enter", "nvenc"), ("exit", "nvenc")])

    def test_cuts_order_and_every_frame_match_the_model(self):
        a = self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=1.0, duration=1.0)
        b = self.e.add_media_clip(self.m_src.id, "V1", 1.0, src_in=5.0, duration=1.5)
        c = self.e.add_media_clip(self.m_src.id, "V1", 2.5, src_in=2.0, duration=0.5)
        self.e.move_clips([c.id], 0.0)                                          # reordena: c, a, b
        self.e.trim_clip(b.id, "right", self.p.clips[b.id].start + 1.0)         # corta o fim de b para 1,0 s
        expected = []
        for clip in self.p.clips_on("V1"):
            f0 = int(round(clip.src_in * FPS))
            expected += list(range(f0, f0 + int(round(clip.duration * FPS))))
        res = self.run_export()
        self.assertTrue(res.validation.ok, res.validation.problems)
        frames = read_frames(self.out)
        self.assertEqual(len(frames), len(expected))
        self.assertEqual(idx_seq(frames), expected, "a exportação tem que ser quadro a quadro o que a timeline mostra")
        self.assertEqual(res.frames, len(expected))

    def test_audio_follows_the_cuts_and_stays_in_sync(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=4.0, duration=1.5)
        self.e.add_media_clip(self.m_src.id, "V1", 1.5, src_in=8.0, duration=1.5)
        res = self.run_export()
        self.assertIsNotNone(res.audio)
        got = decode_audio(self.out)
        exp, _ = AudioMixer(self.p, self.cfg.audio, workers=2, pcm=self.pcm).mix()
        n = min(len(got), len(exp))
        self.assertAlmostEqual(len(got) / SR, 3.0, delta=0.1)
        for lo, hi in ((0.05, 1.4), (1.6, 2.9)):                                # cada corte alinhado com o seu trecho do original
            a, b = int(lo * SR), int(hi * SR)
            self.assertLessEqual(abs(lag_of(got[a:b, 0], exp[a:b, 0])), 2, "áudio fora de sincronia")
            self.assertGreater(float(np.corrcoef(got[a:b, 0], exp[a:b, 0])[0, 1]), 0.95)
        self.assertLess(float(np.abs(got).max()), 1.0)                          # sem clipping
        self.assertEqual(res.validation.info["audio_codec"], "aac")

    # ------------------------------------------------------------------ overlays / imagens / texto
    def test_overlay_video_image_opacity_text_and_timing(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=3.0)
        ov = self.e.add_media_clip(self.m_white.id, "V2", 1.0, src_in=0.0, duration=1.0)
        self.e.set_transform([ov.id], scale=0.5, x=0.25, y=-0.25)               # canto superior direito, metade do tamanho
        im = self.e.add_media_clip(self.m_red.id, "V3", 0.5, duration=1.0)
        self.e.set_transform([im.id], scale=0.4, x=-0.3, y=0.2, opacity=0.5)
        tx = self.e.add_text_clip("V3", 2.0, "AÇÃO!", duration=0.8, color="#00FF00")
        res = self.run_export()
        self.assertTrue(res.validation.ok, res.validation.problems)
        fr = read_frames(self.out)
        self.assertEqual(len(fr), 90)
        # overlay de vídeo branco ocupa x∈[160,320], y∈[0,90] SOMENTE nos quadros 30..59
        probe = lambda f: float(fr[f][20:70, 180:300].mean())
        for f in (29, 60):
            self.assertLess(probe(f), 230, f"quadro {f}: overlay não deveria aparecer")
        for f in (30, 45, 59):
            self.assertGreater(probe(f), 245, f"quadro {f}: overlay deveria estar visível")
        # imagem vermelha com 50% de opacidade: centro em (0.5-0.3)*320=64, (0.5+0.2)*180=126 (quadros 15..44)
        cx, cy = 64, 126
        px = lambda f: fr[f][cy, cx].astype(float)                                        # B, G, R
        pal = lambda sec: np.array(synth.PALETTE[sec], float)
        self.assertLess(float(np.abs(px(10) - pal(0)).max()), 10, "antes de 0,5 s só o fundo")
        self.assertLess(float(np.abs(px(35) - (0.5 * np.array([0, 0, 255.0]) + 0.5 * pal(1))).max()), 14, "50% vermelho + 50% fundo")
        self.assertLess(float(np.abs(px(50) - pal(1)).max()), 10, "depois de 1,5 s só o fundo")
        # texto verde nos quadros 60..83 (2,0–2,8 s): há pixels bem verdes na parte de baixo
        txt = fr[70][int(180 * 0.7):, :]
        greenish = ((txt[..., 1] > 200) & (txt[..., 0] < 90) & (txt[..., 2] < 90)).sum()
        self.assertGreater(int(greenish), 60)
        none_after = fr[86][int(180 * 0.7):, :]
        self.assertLess(int(((none_after[..., 1] > 200) & (none_after[..., 0] < 90) & (none_after[..., 2] < 90)).sum()), 5)

    def test_fade_is_smooth_and_survives_chunk_boundaries(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=4.0)
        im = self.e.add_media_clip(self.m_red.id, "V3", 0.5, duration=3.0)
        self.e.set_transform([im.id], scale=1.0)
        self.e.set_props([im.id], fade_in=1.0, fade_out=1.0)
        single = self.tmp / "single.mp4"
        multi = self.tmp / "multi.mp4"
        r1 = self.exporter().export(single, self.es(chunk_seconds=20))
        r2 = self.exporter().export(multi, self.es(chunk_seconds=1.0))             # partes de 1 s: fronteiras no meio dos fades
        self.assertGreaterEqual(r2.chunks, 4)
        f1, f2 = read_frames(single), read_frames(multi)
        self.assertEqual(len(f1), len(f2))
        self.assertEqual(idx_seq(f1), idx_seq(f2))                                   # nenhum quadro repetido/perdido nas junções
        diffs = [float(np.abs(a.astype(int) - b.astype(int)).mean()) for a, b in zip(f1, f2)]
        self.assertLess(max(diffs), 2.5, "fade igual com e sem partes (só ruído de compressão)")
        # alfa REAL da imagem vermelha (fundo conhecido): sobre o pixel (90,160), G = (1-alfa) * G_do_fundo
        def alpha(fi_):
            base_g = float(synth.PALETTE[(fi_ // FPS) % len(synth.PALETTE)][1])
            return 1.0 - float(f1[fi_][90, 160][1]) / base_g
        def expected(fi_):                                                       # imagem em 0,5–3,5 s, fade-in 1 s, fade-out 1 s
            t = fi_ / FPS
            if t < 0.5 or t >= 3.5:
                return 0.0
            return min(1.0, (t - 0.5) / 1.0, (3.5 - t) / 1.0)
        worst = 0.0
        for fi_ in list(range(12, 48)) + list(range(72, 108)):                   # janelas dos dois fades (cruzam as fronteiras de 1 s)
            worst = max(worst, abs(alpha(fi_) - expected(fi_)))
        self.assertLess(worst, 0.15, f"curva do fade fora do esperado (pior erro de alfa {worst:.2f})")
        self.assertGreater(alpha(60), 0.85)                                        # no meio, opaca

    # ------------------------------------------------------------------ fps, resolução, buracos, velocidade
    def test_fps_and_resolution_conversion(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=1.0, duration=2.0)
        res = self.run_export(self.es(width=640, height=360, fps_num=60))
        self.assertTrue(res.validation.ok, res.validation.problems)
        info = res.validation.info
        self.assertEqual((info["width"], info["height"]), (640, 360))
        self.assertAlmostEqual(info["fps"], 60.0, delta=0.1)
        self.assertEqual(res.frames, 120)

    def test_aspect_ratio_is_kept_with_black_bars(self):
        self.e.add_media_clip(self.m_narrow.id, "V1", 0, src_in=0.0, duration=1.0)      # 4:3 dentro de 16:9
        self.run_export()
        f = read_frames(self.out)[10]
        self.assertLess(float(f[90, 4].mean()), 12)               # barra preta à esquerda
        self.assertLess(float(f[90, 315].mean()), 12)             # e à direita
        self.assertGreater(float(f[40:170, 100:220].mean()), 25)  # imagem no centro

    def test_gap_is_black_and_silent_and_speed_works(self):
        s = self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=2.0, duration=2.0)
        self.e.set_props([s.id], speed=2.0)                         # 2 s do original em 1 s
        self.assertAlmostEqual(self.p.clips[s.id].duration, 1.0, places=2)
        self.e.set_track("V1", magnetic=False)
        self.e.move_clips([s.id], 1.0)                              # deixa 1 s de buraco no começo
        res = self.run_export()
        self.assertTrue(res.validation.ok, res.validation.problems)
        fr = read_frames(self.out)
        self.assertEqual(len(fr), 60)
        self.assertLess(float(np.mean([f.mean() for f in fr[:25]])), 6, "buraco = preto")
        seq = idx_seq(fr[30:60])
        steps = np.diff(seq)
        self.assertTrue(np.all(steps == 2), f"velocidade 2x: passo de 2 quadros do original, obtido {sorted(set(steps.tolist()))}")
        self.assertEqual(seq[0], 60)
        a = decode_audio(self.out)
        self.assertLess(float(np.abs(a[: int(0.9 * SR)]).max()), 0.01)

    def test_hidden_and_muted_tracks_are_respected(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=2.0)
        ov = self.e.add_media_clip(self.m_white.id, "V2", 0.0, duration=2.0)
        self.e.set_track("V2", hidden=True)
        self.run_export()
        self.assertLess(float(read_frames(self.out)[10][20:70, 180:300].mean()), 240)
        self.e.set_track("V1", muted=True)
        res = self.run_export()
        self.assertTrue(any("sem trilha de áudio" in w for w in res.warnings), res.warnings)

    # ------------------------------------------------------------------ encoder, cache, cancelamento, validação, histórico
    def test_nvenc_requested_but_unavailable_falls_back_to_cpu_with_warning(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=2.0)
        res = self.run_export(self.es(encoder="nvenc"))
        self.assertEqual(res.encoder, "libx264")
        self.assertTrue(any("NVENC" in w for w in res.warnings), res.warnings)
        self.assertTrue(res.validation.ok)

    def test_nvenc_listed_but_failing_at_runtime_is_recovered(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=2.0)
        liar = HardwareInfo(threads=2, ram_total_gb=4, gpu=GpuInfo("NVIDIA GeForce RTX 3070", 8.0), nvenc_h264=True)
        prof = build_profile(liar, self.cfg)
        self.assertTrue(prof.use_nvenc)
        ex = Exporter(self.p, self.cache, self.cfg, liar, prof, self.pcm, self.hist)
        res = ex.export(self.out, self.es(encoder="auto"))
        self.assertEqual(res.encoder, "libx264")                          # sem GPU real aqui: o NVENC falha e a CPU assume
        self.assertTrue(any("GPU" in w for w in res.warnings), res.warnings)
        self.assertTrue(res.validation.ok, res.validation.problems)
        self.assertEqual(len(read_frames(self.out)), 60)

    def test_chunk_cache_reuse_after_small_edit(self):
        a = self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=2.0)
        b = self.e.add_media_clip(self.m_src.id, "V1", 2.0, src_in=5.0, duration=2.0)
        r1 = self.exporter().export(self.out, self.es(chunk_seconds=2.0), record_history=False)
        self.assertEqual(r1.chunks_reused, 0)
        r2 = self.exporter().export(self.out, self.es(chunk_seconds=2.0), record_history=False)
        self.assertEqual(r2.chunks_reused, r2.chunks)                      # nada mudou: reaproveita tudo
        self.e.trim_clip(b.id, "right", self.p.clips[b.id].start + 1.5)
        r3 = self.exporter().export(self.out, self.es(chunk_seconds=2.0), record_history=False)
        self.assertGreaterEqual(r3.chunks_reused, 1)                       # a parte que não mudou foi reaproveitada
        self.assertLess(r3.chunks_reused, r3.chunks)
        self.assertTrue(r3.validation.ok)

    def test_cancel_leaves_no_partial_files_and_no_history(self):
        for i in range(6):
            self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=float(i), duration=1.0)
        tok = CancelToken()

        def on_progress(frac, msg):                       # cancela assim que a renderização do vídeo realmente começou (sem depender de relógio)
            if frac >= 0.16:
                tok.cancel()

        before = len(self.hist.list_exports())
        with self.assertRaises(Cancelled):
            self.exporter().export(self.out, self.es(quality="max", chunk_seconds=2.0), tok, on_progress)
        self.assertFalse(self.out.exists())
        self.assertEqual([p.name for p in self.out.parent.glob(self.out.stem + ".part*")], [])
        self.assertEqual(list(self.cache.dir("tmp").glob("aae_*")), [])
        self.assertEqual(list((self.cache.dir("previews") / "chunks").glob("*.part")), [])
        self.assertEqual(len(self.hist.list_exports()), before)

    def test_timestamp_quality_detects_gaps_and_duplicate_frames(self):
        dt = 1.0 / 30.0
        q = timestamp_quality([0.0, dt, 2 * dt, 4 * dt, 4 * dt, 5 * dt], 30.0)
        self.assertEqual(q["gaps"], 1)
        self.assertEqual(q["duplicates"], 1)
        clean = timestamp_quality([0.0, dt, 2 * dt, 3 * dt], 30.0)
        self.assertEqual(clean["gaps"], 0)
        self.assertEqual(clean["duplicates"], 0)

    def test_validation_catches_truncated_and_wrong_files(self):
        self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=0.0, duration=3.0)
        res = self.run_export()
        bad = self.tmp / "truncated.mp4"
        data = self.out.read_bytes()
        bad.write_bytes(data[: int(len(data) * 0.5)])
        v = validate_output(bad, duration=res.duration, width=320, height=180, fps=30, frames=res.frames, has_audio=True)
        self.assertFalse(v.ok)
        v2 = validate_output(self.out, duration=res.duration, width=640, height=360, fps=30, frames=res.frames + 5, has_audio=True)
        self.assertFalse(v2.ok)
        self.assertTrue(any("Resolução" in p for p in v2.problems) and any("quadros" in p for p in v2.problems))

    def test_history_records_real_segments_only_after_success(self):
        a = self.e.add_media_clip(self.m_src.id, "V1", 0, src_in=1.0, duration=2.0)
        b = self.e.add_media_clip(self.m_src.id, "V1", 2.0, src_in=6.0, duration=1.0)
        res = self.run_export()
        self.assertIsNotNone(res.history_id)
        used = self.hist.used_intervals(self.m_src.fingerprint)
        self.assertEqual([(round(x, 1), round(y, 1)) for x, y in used], [(1.0, 3.0), (6.0, 7.0)])
        self.assertEqual(self.p.export_log[-1]["history_id"], res.history_id)
        before = len(self.hist.list_exports())
        Path(self.m_src.path).rename(self.tmp / "src_moved.mp4")
        try:
            with self.assertRaises(ExportError) as cm:
                self.run_export()
            self.assertIn("não foram encontrados", cm.exception.message)
        finally:
            (self.tmp / "src_moved.mp4").rename(self.m_src.path)
        self.assertEqual(len(self.hist.list_exports()), before)           # exportação que falhou NÃO conta como "usado"

    def test_preflight_empty_timeline(self):
        with self.assertRaises(ExportError) as cm:
            self.run_export()
        self.assertIn("vazia", cm.exception.message)


if __name__ == "__main__":
    unittest.main()

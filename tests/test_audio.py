import tempfile
import unittest
from pathlib import Path

import numpy as np

from tests.helpers import Base
from tests import synth
from app.settings import AudioSettings
from audio.mixer import AudioMixer, audible_clips, protect_peaks, duck_envelope, write_wav
from editor.model import Project, ProjectSettings
from editor.ops import Editor
from cache.manager import CacheManager
from media import ffmpeg_tools as ff
from media.pcm import PcmCache
from media.probe import probe_media

SR = 48000


def ref_audio(path) -> np.ndarray:
    r = ff.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le", "pipe:1"], binary=True)
    return np.frombuffer(r.stdout, np.float32).reshape(-1, 2)


def lag_of(a: np.ndarray, b: np.ndarray) -> int:
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    fa, fb = np.fft.rfft(a, n), np.fft.rfft(b, n)
    c = np.fft.irfft(fa * np.conj(fb), n)
    k = int(np.argmax(c))
    return k if k < n // 2 else k - n


class AudioTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="aae_audio_"))
        cls.v1 = cls.tmp / "v1.mp4"
        synth.make_marker_video(cls.v1, duration=12.0, fps=30, seed=11)
        cls.v2 = cls.tmp / "v2.mp4"
        synth.make_marker_video(cls.v2, duration=12.0, fps=30, seed=22)
        cls.ref1, cls.ref2 = ref_audio(cls.v1), ref_audio(cls.v2)
        cls.m1, cls.m2 = probe_media(cls.v1), probe_media(cls.v2)
        cls.cache = CacheManager(cls.tmp / "cache")
        cls.pcm = PcmCache(cls.cache)
        for m in (cls.m1, cls.m2):
            cls.pcm.ensure(m)
        tone = cls.tmp / "tone.wav"
        t = np.arange(SR * 6) / SR
        synth.write_wav(tone, np.stack([np.sin(2 * np.pi * 440 * t) * 0.5] * 2, axis=1))
        cls.tone = probe_media(tone)
        cls.pcm.ensure(cls.tone)

    def project(self, fps=30):
        p = Project("t", ProjectSettings(fps_num=fps, fps_den=1))
        p.add_media(self.m1)
        p.add_media(self.m2)
        p.add_media(self.tone)
        return p, Editor(p)

    def mix(self, p, pcm=True, **cfg):
        c = AudioSettings(**cfg)
        return AudioMixer(p, c, workers=2, pcm=self.pcm if pcm else None).mix()

    def test_original_voice_is_untouched_and_in_sync(self):
        p, e = self.project()
        c1 = e.add_media_clip(self.m1.id, "V1", 0, src_in=1.0, duration=2.0)
        c2 = e.add_media_clip(self.m1.id, "V1", 2.0, src_in=5.0, duration=2.0)
        x, rep = self.mix(p)
        self.assertEqual(rep.clips_mixed, 2)
        self.assertAlmostEqual(len(x) / SR, 4.0, places=2)
        for clip, start in ((c1, 0.0), (c2, 2.0)):
            a = int((start + 0.02) * SR); b = int((start + 1.98) * SR)
            src0 = int(clip.src_in * SR)
            expected = self.ref1[src0 + (a - int(start * SR)): src0 + (b - int(start * SR))]
            got = x[a:b]
            self.assertEqual(lag_of(got[:, 0], expected[:, 0]), 0, "sincronia exata (lag 0 amostras)")
            self.assertLess(float(np.abs(got - expected).max()), 5e-5, "áudio original não pode ser alterado (só a quantização de 16 bits do cache)")
        self.assertEqual(float(np.abs(x[0]).max()), 0.0)                                       # declick: o corte começa do zero
        first = int(0.001 * SR)
        self.assertLess(float(np.abs(x[:first]).max()), 0.3 * float(np.abs(self.ref1[SR: SR + first]).max()))
        self.assertFalse(rep.protection_applied)                                              # nada de processamento sem necessidade

    def test_split_same_source_is_seamless_no_declick(self):
        p, e = self.project()
        c = e.add_media_clip(self.m1.id, "V1", 0, src_in=2.0, duration=4.0)
        e.split_at(2.0, [c.id])
        x, _ = self.mix(p)
        a, b = int(1.9 * SR), int(2.1 * SR)
        expected = self.ref1[int(2.0 * SR) + a: int(2.0 * SR) + b]
        self.assertLess(float(np.abs(x[a:b] - expected).max()), 5e-5)                         # divisão não altera o som

    def test_volume_fade_and_additive_mix(self):
        p, e = self.project()
        c = e.add_media_clip(self.m1.id, "V1", 0, src_in=1.0, duration=3.0)
        e.set_props([c.id], volume_db=-6.0206, fade_in=1.0, fade_out=1.0)
        x, _ = self.mix(p)
        exp = self.ref1[int(1.0 * SR): int(4.0 * SR)]
        mid = slice(int(1.4 * SR), int(1.6 * SR))
        self.assertAlmostEqual(float(np.std(x[mid]) / np.std(exp[mid])), 0.5, delta=0.01)
        self.assertLess(float(np.abs(x[: int(0.02 * SR)]).max()), 0.02)                      # começa do silêncio
        self.assertLess(float(np.abs(x[-int(0.02 * SR):]).max()), 0.02)                      # termina no silêncio
        env = np.abs(x[:, 0]).reshape(-1, 480).max(axis=1)[: 100]                            # fade-in cresce
        self.assertGreater(env[90:100].mean(), env[0:10].mean() * 5)
        # música em outra faixa soma linearmente
        m = e.add_media_clip(self.m2.id, "A2", 0, src_in=0.0, duration=3.0)
        e.set_props([m.id], volume_db=-12.0)
        y, _ = self.mix(p)
        music = self.ref2[: int(3.0 * SR)] * 10 ** (-12 / 20)
        mid_s = int(1.5 * SR)
        diff = y[mid_s: mid_s + 4800] - x[mid_s: mid_s + 4800] - music[mid_s: mid_s + 4800]
        self.assertLess(float(np.abs(diff).max()), 5e-5)

    def test_ducking_lowers_music_under_voice_smoothly(self):
        p = Project("t", ProjectSettings(fps_num=15, fps_den=1))
        vid = self.tmp / "voice.mp4"
        synth.make_event_video(vid, duration=20, fps=15, events=[synth.Event("speech", 6.0, 6.0)], seed=5, music=False)
        mv = probe_media(vid)
        self.pcm.ensure(mv)
        p.add_media(mv); p.add_media(self.m2)
        e = Editor(p)
        e.add_media_clip(mv.id, "V1", 0, src_in=0.0, duration=20)
        mus = e.add_media_clip(self.m2.id, "A2", 0, src_in=0.0, duration=12.0)
        e.set_props([mus.id], volume_db=-6.0)
        mk = lambda **c: AudioMixer(p, AudioSettings(**c), workers=2, pcm=self.pcm)
        plain, _ = mk(ducking_enabled=False).mix()
        ducked, rep = mk(ducking_enabled=True, ducking_db=-12.0).mix()
        e.set_props([mus.id], muted=True)
        voice_only, _ = mk(ducking_enabled=False).mix()
        e.set_props([mus.id], muted=False)
        self.assertTrue(rep.ducking_applied and rep.voice_intervals)
        self.assertTrue(any(a <= 7.0 and b >= 11.0 for a, b in rep.voice_intervals), rep.voice_intervals)
        m_plain, m_duck = plain - voice_only, ducked - voice_only            # só a contribuição da música (a voz não é duckeada)
        self.assertLess(float(np.abs(voice_only[: int(3 * SR)]).max()), 0.06)
        rms = lambda x, a, b: float(np.sqrt(np.mean(x[int(a * SR):int(b * SR)] ** 2)))
        self.assertAlmostEqual(20 * np.log10(rms(m_duck, 0.5, 3.0) / rms(m_plain, 0.5, 3.0)), 0.0, delta=0.3)     # fora da voz: intacta
        self.assertAlmostEqual(20 * np.log10(rms(m_duck, 8.0, 10.5) / rms(m_plain, 8.0, 10.5)), -12.0, delta=1.5)  # sob a voz: -12 dB
        env = duck_envelope([(6.0, 12.0)], SR * 20, SR, -12.0, 0.12, 0.55)
        self.assertLess(float(np.abs(np.diff(env)).max()), 0.002)                                 # < 0,2% por amostra: sem degrau/estalo
        self.assertAlmostEqual(float(env[int(2 * SR)]), 1.0, places=3)
        self.assertAlmostEqual(float(20 * np.log10(env[int(9 * SR)])), -12.0, delta=0.3)

    def test_peak_protection_only_when_needed(self):
        quiet = np.random.default_rng(1).standard_normal((SR, 2)).astype(np.float32) * 0.1
        y, red, applied = protect_peaks(quiet, SR)
        self.assertFalse(applied)
        self.assertTrue(np.array_equal(y, quiet))                # bit-a-bit idêntico: não mexe no timbre
        t = np.arange(SR) / SR
        loud = np.stack([np.sin(2 * np.pi * 220 * t) * 1.8] * 2, axis=1).astype(np.float32)
        y, red, applied = protect_peaks(loud, SR)
        self.assertTrue(applied)
        self.assertLessEqual(float(np.abs(y).max()), 0.98 + 1e-6)
        self.assertGreater(red, 4.0)
        p, e = self.project()
        a = e.add_media_clip(self.tone.id, "A2", 0, src_in=0, duration=2.0)
        b = e.add_media_clip(self.tone.id, "A3", 0, src_in=0, duration=2.0)
        e.set_props([a.id, b.id], volume_db=6.0)                 # 0,5 * 2 (+6 dB) * 2 faixas = 2.0
        x, rep = self.mix(p)
        self.assertTrue(rep.protection_applied)
        self.assertLessEqual(float(np.abs(x).max()), 0.98 + 1e-6)
        x2, rep2 = self.mix(p, peak_protection=False)
        self.assertGreater(float(np.abs(x2).max()), 1.2)         # sem proteção passaria de 0 dBFS

    def test_mute_solo_and_track_flags(self):
        p, e = self.project()
        a = e.add_media_clip(self.m1.id, "V1", 0, src_in=0, duration=2.0)
        b = e.add_media_clip(self.m2.id, "A2", 0, src_in=0, duration=2.0)
        self.assertEqual(len(audible_clips(p)), 2)
        e.set_props([a.id], muted=True)
        self.assertEqual([c.id for c in audible_clips(p)], [b.id])
        e.set_props([a.id], muted=False)
        e.set_track("A2", solo=True)
        self.assertEqual([c.id for c in audible_clips(p)], [b.id])
        e.set_track("A2", solo=False, muted=True)
        self.assertEqual([c.id for c in audible_clips(p)], [a.id])

    def test_speed_changes_duration_but_not_pitch(self):
        p, e = self.project()
        c = e.add_media_clip(self.tone.id, "A2", 0, src_in=0, duration=4.0)
        e.set_props([c.id], speed=2.0, volume_db=0.0)
        x, _ = self.mix(p)
        self.assertAlmostEqual(len(x) / SR, 2.0, delta=0.05)
        seg = x[int(0.5 * SR): int(1.5 * SR), 0]
        freq = np.argmax(np.abs(np.fft.rfft(seg * np.hanning(len(seg))))) * SR / len(seg)
        self.assertAlmostEqual(float(freq), 440.0, delta=3.0)    # atempo preserva o tom

    def test_separate_audio_sounds_identical(self):
        p, e = self.project()
        c = e.add_media_clip(self.m1.id, "V1", 0, src_in=3.0, duration=3.0)
        before, _ = self.mix(p)
        e.separate_audio(c.id)
        after, _ = self.mix(p)
        self.assertLess(float(np.abs(before - after).max()), 2e-3)

    def test_fallback_without_pcm_is_flagged_and_still_in_sync(self):
        p, e = self.project()
        c = e.add_media_clip(self.m1.id, "V1", 0, src_in=1.0, duration=2.0)
        x, rep = self.mix(p, pcm=False)
        self.assertFalse(rep.exact)                                            # avisa que NÃO usou o cache exato
        a, b = int(0.1 * SR), int(1.9 * SR)
        expected = self.ref1[SR + a: SR + b]
        self.assertEqual(lag_of(x[a:b, 0], expected[:, 0]), 0)
        corr = float(np.corrcoef(x[a:b, 0], expected[:, 0])[0, 1])
        self.assertGreater(corr, 0.9)
        y, rep2 = self.mix(p, pcm=True)
        self.assertTrue(rep2.exact)

    def test_pcm_cache_exact_instant_and_offset(self):
        self.assertTrue(self.pcm.ready(self.m1))
        x = self.pcm.slice(self.m1, 3.0, SR)
        self.assertLess(float(np.abs(x - self.ref1[3 * SR: 4 * SR]).max()), 5e-5)
        tail = self.pcm.slice(self.m1, self.m1.duration - 0.1, SR)                  # além do fim: silêncio, sem erro
        self.assertEqual(float(np.abs(tail[-SR // 2:]).max()), 0.0)
        head = self.pcm.slice(self.m1, -0.5, SR)                                    # antes do começo: silêncio
        self.assertEqual(float(np.abs(head[: SR // 2 - 5]).max()), 0.0)
        shifted = self.m1
        old = shifted.audio_offset
        try:
            shifted.audio_offset = 0.1                                              # áudio começa 100 ms depois do vídeo
            y = self.pcm.slice(shifted, 3.0, SR)                                    # tempo 3.0 do arquivo = amostra de 2.9 s do PCM
            self.assertLess(float(np.abs(y - self.ref1[int(2.9 * SR): int(2.9 * SR) + SR]).max()), 5e-5)
        finally:
            shifted.audio_offset = old

    def test_wav_outputs_are_valid_and_float_is_lossless(self):
        p, e = self.project()
        e.add_media_clip(self.m1.id, "V1", 0, src_in=1.0, duration=2.0)
        out = self.tmp / "mix_f32.wav"
        rep = AudioMixer(p, AudioSettings(), workers=2, pcm=self.pcm).render_to_file(out, "f32")
        info = probe_media(out)
        self.assertEqual((info.kind, info.sample_rate, info.channels), ("audio", SR, 2))
        self.assertAlmostEqual(info.duration, 2.0, delta=0.02)
        back = ref_audio(out)
        x, _ = self.mix(p)
        self.assertLess(float(np.abs(back[: len(x)] - x[: len(back)]).max()), 1e-6)       # f32 sem perda
        out16 = self.tmp / "mix_s16.wav"
        AudioMixer(p, AudioSettings(), workers=2, pcm=self.pcm).render_to_file(out16, "s16")
        self.assertEqual(probe_media(out16).sample_rate, SR)


if __name__ == "__main__":
    unittest.main()

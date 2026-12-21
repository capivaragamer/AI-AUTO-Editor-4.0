"""MOTOR DE ÁUDIO — um só para a prévia e para a exportação (não há diferença de timbre entre os dois).

Princípios (o áudio da versão antiga ficou metálico por excesso de processamento):
  * O áudio original NÃO passa por filtro nenhum: nada de redução de ruído, compressão, EQ, mudança de pitch ou
    re-amostragem desnecessária. Só o ganho que VOCÊ definiu (volume/fade).
  * Mixagem em ponto flutuante de 32 bits, posições exatas em AMOSTRAS (sem arredondar para quadros de vídeo).
  * Micro-fade de 4 ms (declick) SOMENTE onde dois trechos de pontos diferentes do original se encontram — evita
    estalo sem alterar o resto.
  * Proteção contra clipping só age se a soma passar de 0 dBFS; abaixo disso a saída é idêntica à entrada.
  * Ducking da música sob a voz: opcional, suave (ataque/soltura), configurável.
"""
from __future__ import annotations

import logging
import struct
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from app.settings import AudioSettings
from app.tasks import CancelToken
from editor.model import Clip, Project
from media import ffmpeg_tools as ff
from media.pcm import PcmCache

log = logging.getLogger("aae.audio")
DECLICK_S = 0.004
PREROLL_S = 2.0
CEILING = 0.98


@dataclass
class MixReport:
    duration: float
    sample_rate: int
    clips_mixed: int = 0
    skipped: list[str] = field(default_factory=list)
    peak_db: float = -120.0
    rms_db: float = -120.0
    protection_applied: bool = False
    max_reduction_db: float = 0.0
    ducking_applied: bool = False
    voice_intervals: list = field(default_factory=list)
    exact: bool = True                       # False se algum clipe teve de ser decodificado por seek (sem cache PCM)


# ------------------------------------------------------------------------------ quais clipes são audíveis
def audible_clips(project: Project) -> list[Clip]:
    solo = any(t.solo for t in list(project.tracks.values()))
    out = []
    for c in list(project.clips.values()):
        if c.kind not in ("video", "audio") or c.muted:
            continue
        tr = project.tracks.get(c.track_id)
        m = project.media.get(c.media_id or "")
        if not tr or not m or not m.has_audio or tr.muted:
            continue
        if solo and not tr.solo:
            continue
        out.append(c)
    return sorted(out, key=lambda c: (c.start, c.id))


# ------------------------------------------------------------------------------ decodificação de um trecho
def _atempo_chain(speed: float) -> str:
    parts: list[str] = []
    s = speed
    while s > 2.0 + 1e-9:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5 - 1e-9:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.6f}")
    return ",".join(parts)


def decode_segment(path: str, src_start: float, src_len: float, speed: float, sr: int, n_out: int,
                   token: CancelToken | None = None) -> np.ndarray:
    """Decodifica [src_start, src_start+src_len) do original para float32 estéreo na taxa do projeto, com EXATAMENTE n_out amostras."""
    # SEEK HÍBRIDO: o seek de entrada puro (-ss antes do -i) faz o decodificador AAC/MP3 partir "a frio" e altera levemente
    # as amostras (medido: erro até ~0,1 e ganho 0,996). Saltamos rápido até PREROLL s antes e descartamos com precisão
    # depois do -i: o resultado fica IDÊNTICO, amostra por amostra, à decodificação completa do arquivo.
    if token:
        token.check()
    start = max(0.0, src_start)
    pre = min(PREROLL_S, start)
    args = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start - pre:.6f}", "-i", path,
            "-ss", f"{pre:.6f}", "-t", f"{src_len:.6f}", "-vn", "-sn", "-map", "0:a:0"]
    if abs(speed - 1.0) > 1e-6:
        args += ["-af", _atempo_chain(speed)]                  # só quando a velocidade muda; mantém o tom
    args += ["-ac", "2", "-ar", str(sr), "-f", "f32le", "pipe:1"]
    proc = ff.popen(args, bufsize=1 << 20)
    err = ff.drain_stderr(proc)
    if token:
        token.on_cancel(lambda: proc.kill())
    try:
        raw = proc.stdout.read()
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    if token:
        token.check()
    if proc.returncode != 0:
        raise RuntimeError("falha ao decodificar áudio: " + bytes(err).decode("utf-8", "replace")[-500:])
    x = np.frombuffer(raw[: len(raw) // 8 * 8], np.float32).reshape(-1, 2)
    if len(x) >= n_out:
        return x[:n_out]
    return np.concatenate([x, np.zeros((n_out - len(x), 2), np.float32)])


def stretch_array(x: np.ndarray, speed: float, sr: int, n_out: int, token: CancelToken | None = None) -> np.ndarray:
    """Muda a velocidade preservando o tom (atempo) a partir de amostras já decodificadas (pipe para o FFmpeg)."""
    import threading
    if token:
        token.check()
    proc = ff.popen(["ffmpeg", "-v", "error", "-nostdin", "-f", "f32le", "-ar", str(sr), "-ac", "2", "-i", "pipe:0",
                     "-af", _atempo_chain(speed), "-f", "f32le", "pipe:1"], stdin=True, bufsize=1 << 20)
    err = ff.drain_stderr(proc)
    if token:
        token.on_cancel(lambda: proc.kill() if proc.poll() is None else None)
    data = np.ascontiguousarray(x, np.float32).tobytes()

    def feed():
        try:
            proc.stdin.write(data)
        except (BrokenPipeError, OSError):
            log.debug("FFmpeg encerrou a entrada durante stretch_array", exc_info=True)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    writer = threading.Thread(target=feed, daemon=True, name="aae-audio-stretch-input")
    writer.start()
    try:
        raw = proc.stdout.read()
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        writer.join()
    if token:
        token.check()
    if proc.returncode != 0:
        raise RuntimeError("falha ao alterar velocidade do áudio: " + bytes(err).decode("utf-8", "replace")[-500:])
    y = np.frombuffer(raw[: len(raw) // 8 * 8], np.float32).reshape(-1, 2)
    if len(y) >= n_out:
        return y[:n_out]
    return np.concatenate([y, np.zeros((n_out - len(y), 2), np.float32)])


# ------------------------------------------------------------------------------ ganhos
def smooth_fade(x: np.ndarray) -> np.ndarray:
    """Curva de fade suave (potência constante): 0 -> 1 sem 'quinas'."""
    return np.sin(np.clip(x, 0.0, 1.0) * np.pi / 2).astype(np.float32)


def clip_gain(c: Clip, t_rel0: float, n: int, sr: int, declick_start: bool, declick_end: bool) -> np.ndarray:
    """Curva de ganho (n amostras) do trecho [t_rel0, t_rel0+n/sr) do clipe: volume + fades + declick."""
    g = np.full(n, 10 ** (c.volume_db / 20.0), np.float32)
    t = t_rel0 + np.arange(n, dtype=np.float64) / sr
    if c.fade_in > 0:
        g *= smooth_fade(t / c.fade_in)
    if c.fade_out > 0:
        g *= smooth_fade((c.duration - t) / c.fade_out)
    k = max(2, int(DECLICK_S * sr))
    if declick_start and t_rel0 < 1e-9:
        m = min(k, n)
        g[:m] *= np.linspace(0.0, 1.0, m, endpoint=False, dtype=np.float32)
    if declick_end and t_rel0 + n / sr >= c.duration - 1e-6:
        m = min(k, n)
        g[n - m:] *= np.linspace(1.0, 0.0, m, endpoint=False, dtype=np.float32)
    return g


# ------------------------------------------------------------------------------ proteção de picos e ducking
def protect_peaks(x: np.ndarray, sr: int, ceiling: float = CEILING) -> tuple[np.ndarray, float, bool]:
    """Só atua onde a soma passaria do teto. Devolve (áudio, redução máxima em dB, aplicou?). Sem picos: devolve x intacto."""
    peak = np.abs(x).max(axis=1)
    if len(peak) == 0 or peak.max() <= ceiling:
        return x, 0.0, False
    need = np.minimum(1.0, ceiling / np.maximum(peak, 1e-9)).astype(np.float32)
    w = max(8, int(0.005 * sr))                                  # antecipação de 5 ms
    nb = -(-len(need) // w)
    pad = np.ones(nb * w, np.float32)
    pad[: len(need)] = need
    bm = pad.reshape(nb, w).min(axis=1)
    look = np.minimum(bm, np.minimum(np.concatenate([[1.0], bm[:-1]]), np.concatenate([bm[1:], [1.0]])))
    alpha = float(np.exp(-w / (0.15 * sr)))                      # solta em ~150 ms
    g = np.empty_like(look)
    prev = 1.0
    for i, v in enumerate(look):
        prev = min(v, prev * alpha + (1.0 - alpha))
        g[i] = prev
    centers = (np.arange(nb) + 0.5) * w
    gs = np.interp(np.arange(len(need)), centers, g).astype(np.float32)
    gs = np.minimum(gs, need)                                    # garantia: nunca passa do teto
    y = x * gs[:, None]
    return y, float(-20 * np.log10(max(gs.min(), 1e-6))), True


def duck_envelope(voice: list[tuple[float, float]], n: int, sr: int, depth_db: float, attack_s: float, release_s: float,
                  t0: float = 0.0) -> np.ndarray:
    """Ganho (0..1) da música: cai para depth_db quando há voz, com ataque/soltura suaves (sem degraus)."""
    step = 0.01
    m = int(np.ceil(n / sr / step)) + 2
    target = np.zeros(m, np.float32)
    for a, b in voice:
        i0, i1 = max(0, int((a - t0) / step)), min(m, int(np.ceil((b - t0) / step)))
        if i1 > i0:
            target[i0:i1] = 1.0
    ka, kr = np.exp(-step / max(attack_s, 1e-3)), np.exp(-step / max(release_s, 1e-3))
    # antecipa o ataque: a música já começa a baixar um pouco ANTES da voz (não "pisa" na primeira sílaba)
    lead = int(attack_s / step)
    if lead:
        shifted = np.zeros_like(target)
        shifted[:-lead] = target[lead:]
        target = np.maximum(target, shifted)
    env = np.empty(m, np.float32)
    cur = 0.0
    for i, tv in enumerate(target):
        k = ka if tv > cur else kr
        cur = tv + (cur - tv) * k
        env[i] = cur
    gain_db = env * depth_db
    return np.interp(np.arange(n) / sr, np.arange(m) * step, 10 ** (gain_db / 20.0)).astype(np.float32)


def default_voice_detector(voice_mono_16k: np.ndarray) -> list[tuple[float, float]]:
    from analysis import signals_audio as sa
    from analysis.events import audio_events, speech_intervals
    if len(voice_mono_16k) < sa.WIN * 8 or float(np.abs(voice_mono_16k).max()) < 1e-4:
        return []
    f = sa.audio_features(voice_mono_16k)
    # ducking acompanha FRASES, não sílabas: pausas de até 1 s entre falas mantêm a música baixa
    return speech_intervals(audio_events(f)["speech"], sa.BIN, thr=0.3, min_len=0.5, max_gap=1.0)


# ------------------------------------------------------------------------------ gravação WAV
def write_wav(path: Path, x: np.ndarray, sr: int, fmt: str = "f32") -> None:
    x = np.ascontiguousarray(x, np.float32)
    if fmt == "s16":
        pcm = np.clip(np.rint(x * 32767.0), -32768, 32767).astype("<i2")
        with wave.open(str(path), "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr)
            w.writeframes(pcm.tobytes())
        return
    data = x.astype("<f4").tobytes()
    with open(path, "wb") as f:                                   # WAV de ponto flutuante (formato 3): sem quantização extra
        f.write(b"RIFF" + struct.pack("<I", 36 + 12 + len(data)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<IHHIIHH", 16, 3, 2, sr, sr * 8, 8, 32))
        f.write(b"fact" + struct.pack("<II", 4, len(x)))
        f.write(b"data" + struct.pack("<I", len(data)) + data)


# ------------------------------------------------------------------------------ mixer
class AudioMixer:
    def __init__(self, project: Project, cfg: AudioSettings | None = None, workers: int = 3,
                 voice_detector: Callable[[np.ndarray], list] | None = None, pcm: PcmCache | None = None) -> None:
        self.p = project
        self.pcm = pcm
        self.cfg = cfg or AudioSettings()
        self.sr = project.settings.sample_rate
        self.workers = max(1, workers)
        self.voice_detector = voice_detector or default_voice_detector

    def _is_contiguous(self, prev: Clip | None, c: Clip) -> bool:
        return bool(prev and prev.media_id == c.media_id and abs(prev.speed - c.speed) < 1e-9 and abs(prev.end - c.start) < 1e-6
                    and abs(prev.src_out - c.src_in) < 0.5 / self.sr + 1e-4 and prev.track_id == c.track_id)

    def mix(self, t0: float = 0.0, t1: float | None = None, token: CancelToken | None = None,
            progress: Callable[[float, str], None] | None = None) -> tuple[np.ndarray, MixReport]:
        sr = self.sr
        t1 = self.p.end_time() if t1 is None else t1
        n = max(0, int(round((t1 - t0) * sr)))
        rep = MixReport(duration=n / sr, sample_rate=sr)
        mix = np.zeros((n, 2), np.float32)
        duck = self.cfg.ducking_enabled
        music = np.zeros((n, 2), np.float32) if duck else None
        voice16 = np.zeros(n // 3 + 1, np.float32) if duck else None
        clips = [c for c in audible_clips(self.p) if c.end > t0 + 1e-9 and c.start < t1 - 1e-9]

        by_track: dict[str, Clip | None] = {}
        jobs = []
        for c in clips:
            a, b = max(c.start, t0), min(c.end, t1)
            if b - a < 1.0 / sr:
                continue
            m = self.p.media[c.media_id]
            n_clip = max(1, int(round((b - a) * sr)))
            src_a = c.src_in + (a - c.start) * c.speed
            prev = by_track.get(c.track_id)
            declick_s = not self._is_contiguous(prev, c)
            by_track[c.track_id] = c
            jobs.append((c, m, a, n_clip, src_a, (b - a) * c.speed, declick_s))
        nxt_start: dict[str, Clip] = {}
        decl_end: dict[str, bool] = {}
        for i, (c, *_rest) in enumerate(jobs):                       # o "fim" também só recebe declick se o próximo não continua
            nxt = next((j[0] for j in jobs[i + 1:] if j[0].track_id == c.track_id), None)
            decl_end[c.id] = not (nxt is not None and self._is_contiguous(c, nxt))

        done = 0

        def work(job):
            c, m, a, n_clip, src_a, src_len, dsk = job
            x = None
            if self.pcm is not None and self.pcm.sr == sr:                # caminho exato: fatia do cache PCM (mesmas amostras da exportação)
                if abs(c.speed - 1.0) < 1e-6:
                    x = self.pcm.slice(m, src_a, n_clip)
                else:
                    seg = self.pcm.slice(m, src_a, int(round(src_len * sr)))
                    x = None if seg is None else stretch_array(seg, c.speed, sr, n_clip, token)
            if x is None:
                rep.exact = False
                x = decode_segment(m.path, src_a, src_len, c.speed, sr, n_clip, token)
            g = clip_gain(c, a - c.start, n_clip, sr, dsk, decl_end[c.id])
            return job, x * g[:, None]

        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            futs = [ex.submit(work, j) for j in jobs]
            for f in futs:
                try:
                    (c, m, a, n_clip, *_), y = f.result()
                except Exception as exc:  # noqa: BLE001
                    if type(exc).__name__ == "Cancelled":
                        raise
                    rep.skipped.append(str(exc))
                    done += 1
                    continue
                i0 = int(round((a - t0) * sr))
                i1 = min(n, i0 + n_clip)
                y = y[: i1 - i0]
                if duck and c.audio_role == "music":
                    music[i0:i1] += y
                else:
                    mix[i0:i1] += y
                    if duck and c.audio_role in ("original", "voice"):
                        mono = y.mean(axis=1)
                        k = (len(mono) // 3) * 3
                        v = mono[:k].reshape(-1, 3).mean(axis=1)
                        j0 = i0 // 3
                        voice16[j0:j0 + len(v)] += v[: len(voice16) - j0]
                rep.clips_mixed += 1
                done += 1
                if progress:
                    progress(done / max(1, len(jobs)), "Mixando o áudio…")
        if duck:
            voice = self.voice_detector(voice16)
            rep.voice_intervals = voice
            if voice:
                env = duck_envelope(voice, n, sr, self.cfg.ducking_db, self.cfg.ducking_attack_s, self.cfg.ducking_release_s)
                music *= env[:, None]
                rep.ducking_applied = True
            mix += music
        if self.cfg.peak_protection:
            mix, red, applied = protect_peaks(mix, sr)
            rep.protection_applied, rep.max_reduction_db = applied, red
        if n:
            pk = float(np.abs(mix).max())
            rep.peak_db = 20 * np.log10(max(pk, 1e-9))
            rep.rms_db = 20 * np.log10(max(float(np.sqrt(np.mean(mix.astype(np.float64) ** 2))), 1e-9))
        return mix, rep

    def render_to_file(self, out: Path, fmt: str = "f32", t0: float = 0.0, t1: float | None = None,
                       token: CancelToken | None = None, progress=None) -> MixReport:
        x, rep = self.mix(t0, t1, token, progress)
        tmp = out.with_suffix(".part.wav")
        try:
            write_wav(tmp, x, self.sr, fmt)
            tmp.replace(out)
            return rep
        finally:
            tmp.unlink(missing_ok=True)

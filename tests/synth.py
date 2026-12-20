"""Mídia SINTÉTICA para testes.

1) Vídeo-marcador: cada quadro carrega o seu número em blocos 8x8 (decodificável mesmo após compressão) e o áudio é
   ruído com semente fixa (permite medir o deslocamento de sincronia por correlação cruzada).
2) Vídeo de eventos: fundo calmo + música constante + eventos de ação/fala/humor em instantes CONHECIDOS
   (explosão, tiroteio, colisão, fala, risada, grito). Serve para medir se os detectores acham o que deve e
   NÃO confundem música/conversa com ação.

Os sons são aproximações simples: provam que o algoritmo funciona em condições controladas, NÃO substituem a
calibração com gameplay real.
"""
from __future__ import annotations

import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from scipy import signal

SR = 48000


# ------------------------------------------------------------------------------ utilidades de áudio
def write_wav(path: Path, data: np.ndarray, sr: int = SR) -> None:
    """data: float32 [-1,1], shape (n,) ou (n,2)."""
    d = np.atleast_2d(data.T).T if data.ndim == 1 else data
    pcm = (np.clip(d, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(pcm.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        x = np.frombuffer(w.readframes(n), "<i2").astype(np.float32) / 32768.0
    return x.reshape(-1, ch), sr


def bandnoise(n: int, lo: float, hi: float, rng: np.random.Generator, sr: int = SR) -> np.ndarray:
    x = rng.standard_normal(n).astype(np.float32)
    sos = signal.butter(4, [lo, min(hi, sr / 2 - 100)], btype="band", fs=sr, output="sos")
    y = signal.sosfilt(sos, x).astype(np.float32)
    return y / (np.max(np.abs(y)) + 1e-9)


def db(x: float) -> float:
    return 10 ** (x / 20)


# ------------------------------------------------------------------------------ vídeo-marcador
BITS, BLK = 20, 8
PALETTE = [(40, 40, 200), (40, 160, 40), (200, 120, 30), (160, 40, 160), (30, 160, 170), (180, 180, 40)]


def encode_idx(frame: np.ndarray, idx: int) -> None:
    for b in range(BITS):
        v = 255 if (idx >> b) & 1 else 0
        frame[0:BLK, b * BLK:(b + 1) * BLK] = v


def decode_idx(frame: np.ndarray) -> int:
    g = frame if frame.ndim == 2 else frame.mean(axis=2)
    idx = 0
    for b in range(BITS):
        if g[1:BLK - 1, b * BLK + 1:(b + 1) * BLK - 1].mean() > 127:
            idx |= 1 << b
    return idx


def marker_audio(duration: float, seed: int = 1, sr: int = SR) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(duration * sr)
    left = bandnoise(n, 200, 6000, rng, sr) * 0.35
    right = bandnoise(n, 200, 6000, rng, sr) * 0.35
    return np.stack([left, right], axis=1)


def _pipe_video(path: Path, frames_iter, w: int, h: int, fps: float, wav: Path | None, crf: int = 14) -> None:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps}", "-i", "-"]
    if wav:
        cmd += ["-i", str(wav)]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", str(crf), "-pix_fmt", "yuv420p", "-g", "30"]
    if wav:
        cmd += ["-c:a", "aac", "-b:a", "192k", "-shortest"]
    cmd += [str(path)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for fr in frames_iter:
            p.stdin.write(np.ascontiguousarray(fr).tobytes())
    finally:
        p.stdin.close()
        err = p.stderr.read().decode("utf-8", "replace")
        p.stderr.close()
        p.wait()
    if p.returncode != 0:
        raise RuntimeError("ffmpeg falhou ao gerar mídia de teste: " + err[-400:])


def make_marker_video(path: Path, duration: float = 10.0, fps: float = 30, w: int = 320, h: int = 180, seed: int = 1,
                      audio: bool = True) -> Path:
    n = int(round(duration * fps))
    wav = None
    if audio:
        wav = path.with_suffix(".marker.wav")
        write_wav(wav, marker_audio(duration, seed))

    def gen():
        for i in range(n):
            fr = np.empty((h, w, 3), np.uint8)
            fr[:] = PALETTE[(int(i / fps)) % len(PALETTE)]
            x = int((i * 3) % (w - 20))
            fr[BLK + 4:h, x:x + 20] = (255, 255, 255)
            encode_idx(fr, i)
            yield fr

    _pipe_video(path, gen(), w, h, fps, wav)
    if wav:
        wav.unlink(missing_ok=True)
    return path


# ------------------------------------------------------------------------------ eventos sonoros sintéticos
def snd_explosion(rng, dur=1.8) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    rumble = bandnoise(n, 25, 160, rng) * np.exp(-t / 0.55)
    boom = np.sin(2 * np.pi * 48 * t) * np.exp(-t / 0.45)
    crack = bandnoise(n, 300, 9000, rng) * np.exp(-t / 0.05)
    x = 0.55 * rumble + 0.35 * boom + 0.55 * crack
    return x / np.max(np.abs(x)) * db(-2)


def snd_shot(rng) -> np.ndarray:
    n = int(0.09 * SR)
    t = np.arange(n) / SR
    x = bandnoise(n, 800, 10000, rng) * np.exp(-t / 0.018)
    return x / np.max(np.abs(x)) * db(-5)


def snd_thud(rng) -> np.ndarray:
    n = int(0.5 * SR)
    t = np.arange(n) / SR
    low = bandnoise(n, 40, 250, rng) * np.exp(-t / 0.10)
    metal = bandnoise(n, 900, 5000, rng) * np.exp(-t / 0.12) * 0.5
    x = low + metal
    return x / np.max(np.abs(x)) * db(-4)


def _voiced(n: int, f0: np.ndarray, formants=((500, 1.0), (1500, 0.6), (2500, 0.3)), harmonics=24) -> np.ndarray:
    phase = 2 * np.pi * np.cumsum(f0) / SR
    x = np.zeros(n, np.float32)
    for k in range(1, harmonics + 1):
        fk = f0 * k
        amp = sum(g * np.exp(-0.5 * ((fk - fc) / 280.0) ** 2) for fc, g in formants) / (k ** 0.3)
        x += (amp * np.sin(k * phase)).astype(np.float32)
    return x / (np.max(np.abs(x)) + 1e-9)


def snd_speech(dur: float, rng) -> np.ndarray:
    """Sílabas a ~4,5 Hz com pausas de respiração: parece fala para um detector de voz por energia/espectro."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    f0 = 125 + 25 * np.sin(2 * np.pi * 0.6 * t) + 8 * np.sin(2 * np.pi * 3.1 * t)
    x = _voiced(n, f0)
    syl = np.clip(np.sin(2 * np.pi * 4.5 * t) * 1.6, 0, 1) ** 0.8
    env = np.ones(n, np.float32)
    pos = 0.0
    while pos < dur:                                           # pausas
        a = pos + rng.uniform(1.2, 2.2)
        env[int(a * SR):int((a + rng.uniform(0.25, 0.5)) * SR)] = 0.0
        pos = a + 0.5
    k = int(0.02 * SR)
    env = np.convolve(env, np.ones(k) / k, mode="same")
    return (x * syl * env * db(-20)).astype(np.float32)


def snd_laugh(dur: float, rng) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f0 = 300 + 60 * np.sin(2 * np.pi * 1.5 * t)
    voiced = _voiced(n, f0, formants=((700, 1.0), (1800, 0.5)))
    pulses = np.clip(np.sin(2 * np.pi * 5.5 * t), 0, 1) ** 1.5
    breath = bandnoise(n, 2000, 7000, rng) * 0.25
    return ((voiced + breath) * pulses * np.exp(-t / (dur * 0.9)) * db(-12)).astype(np.float32)


def snd_scream(dur: float, rng) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f0 = 950 + 380 * (t / dur) + 40 * np.sin(2 * np.pi * 6 * t)
    x = _voiced(n, f0, formants=((1300, 1.0), (2800, 0.7), (3800, 0.4)), harmonics=10)
    env = np.minimum(1, t / 0.05) * np.minimum(1, (dur - t) / 0.12)
    return (x * env * db(-8)).astype(np.float32)


def music_bed(duration: float, level_db: float = -26) -> np.ndarray:
    t = np.arange(int(duration * SR)) / SR
    chord = sum(np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6, 440)) / 4
    chord *= 0.75 + 0.25 * np.sin(2 * np.pi * 0.25 * t)
    return (chord * db(level_db)).astype(np.float32)


# ------------------------------------------------------------------------------ vídeo de eventos
@dataclass
class Event:
    kind: str        # explosion | firefight | crash | speech | laugh | scream | cut
    t: float
    dur: float = 1.5

    @property
    def end(self) -> float:
        return self.t + self.dur


DEFAULT_EVENTS = [
    Event("speech", 4.0, 7.0),
    Event("explosion", 16.0, 2.0),
    Event("firefight", 26.0, 4.0),
    Event("laugh", 36.0, 2.5),
    Event("crash", 44.0, 1.5),
    Event("speech", 50.0, 6.0),
    Event("scream", 60.0, 1.5),
]


def make_event_audio(duration: float, events: list[Event], seed: int = 7, music: bool = True) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(duration * SR)
    mono = music_bed(duration) if music else np.zeros(n, np.float32)
    mono = mono + (rng.standard_normal(n).astype(np.float32) * db(-62))          # ruído de fundo leve
    for ev in events:
        i0 = int(ev.t * SR)
        if ev.kind == "explosion":
            s = snd_explosion(rng, ev.dur)
        elif ev.kind == "firefight":
            s = np.zeros(int(ev.dur * SR), np.float32)
            tt = 0.0
            while tt < ev.dur - 0.1:
                shot = snd_shot(rng)
                a = int(tt * SR)
                s[a:a + len(shot)] += shot[: len(s) - a]
                tt += rng.uniform(0.10, 0.17)
        elif ev.kind == "crash":
            s = np.zeros(int(ev.dur * SR), np.float32)
            for off in (0.0, 0.35, 0.7):
                th = snd_thud(rng) * (1.0 - off * 0.3)
                a = int(off * SR)
                s[a:a + len(th)] += th[: len(s) - a]
        elif ev.kind == "speech":
            s = snd_speech(ev.dur, rng)
        elif ev.kind == "laugh":
            s = snd_laugh(ev.dur, rng)
        elif ev.kind == "scream":
            s = snd_scream(ev.dur, rng)
        else:
            continue
        j = min(n, i0 + len(s))
        mono[i0:j] += s[: j - i0]
    return np.clip(mono, -1, 1)


def make_event_video(path: Path, duration: float = 66.0, fps: float = 15, w: int = 320, h: int = 180,
                     events: list[Event] | None = None, seed: int = 7, music: bool = True, audio: bool = True) -> list[Event]:
    events = DEFAULT_EVENTS if events is None else events
    rng = np.random.default_rng(seed)
    n = int(round(duration * fps))
    wav = None
    if audio:
        wav = path.with_suffix(".events.wav")
        mono = make_event_audio(duration, events, seed, music)
        write_wav(wav, np.stack([mono, mono], axis=1))
    yy, xx = np.mgrid[0:h, 0:w]

    def active(i: int, kinds: tuple[str, ...]):
        t = i / fps
        for ev in events:
            if ev.kind in kinds and ev.t <= t < ev.end:
                return ev, t - ev.t
        return None, 0.0

    def gen():
        for i in range(n):
            t = i / fps
            base = 40 + 30 * np.sin(xx / 60.0 + t * 0.2) + 15 * np.cos(yy / 40.0 - t * 0.15)
            fr = np.stack([base * 0.8 + 20, base * 0.9 + 30, base + 40], axis=2).clip(0, 255).astype(np.uint8)
            bx = int((w - 40) * (0.5 + 0.5 * np.sin(t * 0.35)))           # caixa calma
            cv2.rectangle(fr, (bx, 100), (bx + 30, 140), (60, 200, 90), -1)
            shake = (0, 0)
            ev, rel = active(i, ("explosion",))
            if ev:
                k = float(np.exp(-rel / 0.5))
                cx, cy = w // 2 + 20, h // 2
                rad = int(25 + 90 * min(1.0, rel / 0.4))
                ov = fr.copy()
                cv2.circle(ov, (cx, cy), rad, (30, 150, 255), -1)
                cv2.circle(ov, (cx, cy), max(5, rad // 2), (200, 240, 255), -1)
                fr = cv2.addWeighted(ov, 0.9 * k, fr, 1 - 0.9 * k, 0)
                fr = np.clip(fr.astype(np.int16) + int(70 * k), 0, 255).astype(np.uint8)
                shake = (int(rng.integers(-9, 10) * k), int(rng.integers(-9, 10) * k))
            ev, rel = active(i, ("firefight",))
            if ev:
                for _ in range(2):
                    if rng.random() < 0.6:
                        x0, y0 = int(rng.integers(w // 3, 2 * w // 3)), int(rng.integers(h // 3, 2 * h // 3))
                        cv2.rectangle(fr, (x0, y0), (x0 + 22, y0 + 14), (120, 230, 255), -1)
                fr = np.roll(fr, int(rel * 160) % w, axis=1) if i % 2 else fr
                shake = (int(rng.integers(-3, 4)), int(rng.integers(-3, 4)))
            ev, rel = active(i, ("crash",))
            if ev:
                x0 = int((rel / ev.dur) * (w - 80))
                cv2.rectangle(fr, (x0, 60), (x0 + 80, 120), (40, 40, 220), -1)
                k = float(np.exp(-rel / 0.6))
                shake = (int(rng.integers(-6, 7) * k), int(rng.integers(-6, 7) * k))
            ev, rel = active(i, ("scream",))
            if ev:
                shake = (int(rng.integers(-2, 3)), 0)
            if shake != (0, 0):
                fr = np.roll(np.roll(fr, shake[0], axis=1), shake[1], axis=0)
            yield fr

    _pipe_video(path, gen(), w, h, fps, wav, crf=18)
    if wav:
        wav.unlink(missing_ok=True)
    return events

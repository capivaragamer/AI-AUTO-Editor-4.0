"""Sinais de ÁUDIO para detectar acontecimentos mesmo sem fala.

Princípio: nenhuma medida isolada decide nada. Aqui só calculamos características por janela de 0,25 s
(energia, transientes, graves, "ruidosidade", periodicidade de voz, modulação silábica). A fusão e a
decisão ficam em analysis/events.py e analysis/moments.py, que combinam os sinais e usam o contexto no tempo
(som alto CONSTANTE — música, motor — não é "surpresa"; o que conta é a mudança em relação à vizinhança).

Tudo em streaming: o áudio nunca é carregado inteiro na memória.
"""
from __future__ import annotations

import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.tasks import CancelToken
from media import ffmpeg_tools as ff

SR = 16000
WIN, HOP = 512, 256
BIN = 0.25                           # resolução temporal de todos os sinais (segundos)
_HANN = np.hanning(WIN).astype(np.float32)
_FREQS = np.fft.rfftfreq(WIN, 1.0 / SR)


def _band(lo: float, hi: float) -> slice:
    idx = np.nonzero((_FREQS >= lo) & (_FREQS < hi))[0]
    return slice(int(idx[0]), int(idx[-1]) + 1)


# o estrondo (explosão) mora abaixo de ~100 Hz; a fundamental da voz humana começa perto disso, então a banda 'grave' para antes
B_LOW, B_LOWMID, B_MID, B_HIGH = _band(20, 100), _band(100, 500), _band(500, 2000), _band(2000, 8000)
B_VOICE, B_FLAT = _band(300, 3400), _band(300, 7000)
LAG_MIN, LAG_MAX = SR // 400, SR // 80       # pitch de 80 a 400 Hz


# ------------------------------------------------------------------------------ utilidades numéricas
def rolling_median(x: np.ndarray, k: int) -> np.ndarray:
    k = max(3, int(k) | 1)
    if len(x) < 3:
        return x.astype(np.float32).copy()
    pad = np.pad(x, k // 2, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(pad, k), axis=1).astype(np.float32)


def causal_median(x: np.ndarray, k: int) -> np.ndarray:
    """Mediana dos k valores ANTERIORES: som alto que dura deixa de ser 'surpresa' depois de poucos segundos."""
    if len(x) < 2:
        return x.astype(np.float32).copy()
    pad = np.pad(x, (k, 0), mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(pad[:-1], k), axis=1).astype(np.float32)


def clip01(x) -> np.ndarray:
    return np.clip(x, 0.0, 1.0).astype(np.float32)


def ramp(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """0 abaixo de lo, 1 acima de hi, linear no meio."""
    return clip01((np.asarray(x, np.float32) - lo) / max(hi - lo, 1e-9))


# ------------------------------------------------------------------------------ decodificação
def decode_audio_16k(media_path: str, out_wav: Path, token: CancelToken | None = None, stream: int = 0) -> bool:
    """Extrai o áudio em WAV 16 kHz mono (16 bits). Devolve False se o arquivo não tem áudio."""
    args = ["-v", "error", "-i", media_path, "-vn", "-map", f"0:a:{stream}", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(out_wav)]
    try:
        ff.run_with_progress(args, 0.0, token, None, low_priority=True)
    except Exception as exc:
        if type(exc).__name__ == "Cancelled":
            raise
        out_wav.unlink(missing_ok=True)
        return False
    return out_wav.exists() and out_wav.stat().st_size > 1000


def load_wav16k(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768.0


# ------------------------------------------------------------------------------ resultado
@dataclass
class AudioFeatures:
    duration: float
    n: int
    arrays: dict[str, np.ndarray] = field(default_factory=dict)

    def __getitem__(self, k: str) -> np.ndarray:
        return self.arrays[k]

    def get(self, k: str, default=None):
        return self.arrays.get(k, default)


def _frames_stream(wav: Path, token: CancelToken | None, report):
    """Gera blocos (frames[n,WIN], índice do primeiro frame) lendo o WAV em partes de 30 s."""
    with wave.open(str(wav), "rb") as w:
        total = w.getnframes()
        carry = np.zeros(0, np.float32)
        done, first = 0, 0
        while True:
            if token:
                token.check()
            raw = w.readframes(SR * 30)
            if not raw:
                break
            done += len(raw) // 2
            x = np.concatenate([carry, np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0])
            nfr = (len(x) - WIN) // HOP + 1
            if nfr <= 0:
                carry = x
                continue
            fr = np.lib.stride_tricks.sliding_window_view(x, WIN)[::HOP][:nfr]
            carry = x[nfr * HOP:]
            yield fr, first
            first += nfr
            if report and total:
                report(min(0.99, done / total))


def _frames_array(x: np.ndarray, token: CancelToken | None, report):
    """Mesma ideia de _frames_stream, mas a partir de um array float32 16 kHz mono já em memória."""
    nfr_total = (len(x) - WIN) // HOP + 1
    if nfr_total <= 0:
        return
    step = 1875 * 4
    for first in range(0, nfr_total, step):
        if token:
            token.check()
        last = min(nfr_total, first + step)
        seg = x[first * HOP:(last - 1) * HOP + WIN]
        yield np.lib.stride_tricks.sliding_window_view(seg, WIN)[::HOP][:last - first], first
        if report:
            report(min(0.99, last / nfr_total))


def audio_features(wav: "Path | np.ndarray", token: CancelToken | None = None, report=None) -> AudioFeatures:
    cols: dict[str, list[np.ndarray]] = {k: [] for k in ("rms_db", "peak_db", "low_db", "lowmid_db", "mid_db", "high_db",
                                                         "flux", "flat", "centroid", "voice", "period", "venv")}
    prev_log = None
    stream = _frames_array(np.asarray(wav, np.float32), token, report) if isinstance(wav, np.ndarray) else _frames_stream(wav, token, report)
    for fr, _ in stream:
        win = fr * _HANN
        spec = np.abs(np.fft.rfft(win, axis=1)).astype(np.float32)
        pw = spec * spec
        tot = pw.sum(axis=1) + 1e-12
        cols["rms_db"].append(20 * np.log10(np.sqrt(np.mean(fr * fr, axis=1)) + 1e-5))
        cols["peak_db"].append(20 * np.log10(np.abs(fr).max(axis=1) + 1e-5))
        for name, b in (("low_db", B_LOW), ("lowmid_db", B_LOWMID), ("mid_db", B_MID), ("high_db", B_HIGH)):
            cols[name].append(10 * np.log10(pw[:, b].mean(axis=1) / WIN + 1e-9))
        lg = np.log1p(spec * 30)
        d = np.diff(lg, axis=0, prepend=lg[:1] if prev_log is None else prev_log)
        cols["flux"].append(np.maximum(d, 0).sum(axis=1))
        prev_log = lg[-1:]
        pb = pw[:, B_FLAT] + 1e-12
        cols["flat"].append(np.exp(np.mean(np.log(pb), axis=1)) / pb.mean(axis=1))
        cols["centroid"].append((spec * _FREQS).sum(axis=1) / (spec.sum(axis=1) + 1e-9))
        vp = pw[:, B_VOICE].sum(axis=1)
        cols["voice"].append(vp / tot)
        cols["venv"].append(np.sqrt(vp / WIN))
        acf = np.fft.irfft(pw, n=WIN, axis=1)                      # Wiener–Khinchin: autocorrelação do quadro
        cols["period"].append(acf[:, LAG_MIN:LAG_MAX].max(axis=1) / (acf[:, 0] + 1e-12))
    if not cols["rms_db"]:
        raise RuntimeError("Áudio vazio ou curto demais para análise.")
    fa = {k: np.concatenate(v).astype(np.float32) for k, v in cols.items()}
    F = len(fa["rms_db"])
    duration = (F * HOP + WIN) / SR
    return _aggregate(fa, F, duration)


def _modulation_ratio(venv: np.ndarray, nb: int) -> np.ndarray:
    """Fração da energia de modulação do envelope da banda de voz que cai em 2,5–7 Hz (ritmo de sílabas)."""
    fps = SR / HOP                                         # 62,5 quadros/s
    W, STEP = 128, 16
    if len(venv) < W:
        return np.zeros(nb, np.float32)
    env = np.log(venv + 1e-4)
    starts = np.arange(0, len(env) - W + 1, STEP)
    wins = np.lib.stride_tricks.sliding_window_view(env, W)[starts]
    wins = wins - wins.mean(axis=1, keepdims=True)
    spec = np.abs(np.fft.rfft(wins * np.hanning(W), axis=1)) ** 2
    f = np.fft.rfftfreq(W, 1 / fps)
    band = spec[:, (f >= 2.5) & (f <= 7.0)].sum(axis=1)
    allm = spec[:, (f >= 0.4) & (f <= 20)].sum(axis=1) + 1e-9
    ratio = band / allm
    level = np.sqrt(allm)                                   # envelope quase constante => modulação irrelevante
    ratio = ratio * ramp(level, 0.6, 2.5)
    centers = (starts + W / 2) / fps
    t_bins = (np.arange(nb) + 0.5) * BIN
    return np.interp(t_bins, centers, ratio).astype(np.float32)


def _aggregate(fa: dict, F: int, duration: float) -> AudioFeatures:
    nb = max(1, int(np.ceil(duration / BIN)))
    bi = np.minimum((np.arange(F) * HOP / (SR * BIN)).astype(np.int64), nb - 1)
    cnt = np.maximum(np.bincount(bi, minlength=nb), 1).astype(np.float32)
    mean = lambda a: (np.bincount(bi, weights=a, minlength=nb) / cnt).astype(np.float32)
    starts = np.minimum(np.searchsorted(bi, np.arange(nb)), F - 1)
    mx = lambda a: np.maximum.reduceat(a, starts).astype(np.float32)

    db_mean, db_max, peak_max = mean(fa["rms_db"]), mx(fa["rms_db"]), mx(fa["peak_db"])
    flux_mean = mean(fa["flux"])
    thr = rolling_median(flux_mean, 121)[bi] * 4.0 + 1.5               # transiente = salto bem acima do "normal" local
    peak = np.zeros(F, bool)
    f = fa["flux"]
    peak[1:-1] = (f[1:-1] > f[:-2]) & (f[1:-1] >= f[2:]) & (f[1:-1] > thr[1:-1])
    onset_rate = (np.bincount(bi, weights=peak.astype(np.float32), minlength=nb) / BIN).astype(np.float32)
    low_db = mean(fa["low_db"])
    out = {
        "db_mean": db_mean, "db_max": db_max, "peak_db": peak_max,
        "loud": np.maximum(0, db_max - causal_median(db_max, 20)),                # salto de volume vs ~5 s anteriores
        "low_db": low_db, "low_jump": np.maximum(0, low_db - causal_median(low_db, 20)),
        "lowmid_db": mean(fa["lowmid_db"]), "mid_db": mean(fa["mid_db"]), "high_db": mean(fa["high_db"]),
        "crest": np.maximum(0, peak_max - db_mean), "onset_rate": onset_rate,
        "flat": mean(fa["flat"]), "centroid": mean(fa["centroid"]), "voice": mean(fa["voice"]),
        "period": mean(fa["period"]), "flux": flux_mean,
        "mod_syl": _modulation_ratio(fa["venv"], nb),
        "calm_db": rolling_median(db_mean, 41),                                    # nível "normal" de ~10 s (para contexto)
    }
    return AudioFeatures(duration=duration, n=nb, arrays=out)

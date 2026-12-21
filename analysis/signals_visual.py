"""Sinais VISUAIS em uma única passada do FFmpeg (8 quadros/s, 160x90), sem carregar o vídeo na memória.

Estratégia de amostragem: nada de analisar todos os quadros em resolução máxima. O FFmpeg já entrega os quadros
reduzidos (pode decodificar por hardware); o OpenCV mede, por quadro: diferença global (movimento), brilho
(flash), fração de pixels "fogo" (laranja/amarelo muito claros), tremor de câmera (correlação de fase), fluxo
óptico em baixa resolução, corte de cena (histograma) e atividade na periferia (HUD: avisos de abate, placar).
Na mesma passada guardamos 1 quadro a cada poucos segundos para a timeline (faixa de miniaturas).
"""
from __future__ import annotations

import json
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from analysis.signals_audio import BIN, causal_median, clip01, ramp, rolling_median
from app.tasks import CancelToken, Cancelled
from media import ffmpeg_tools as ff

FPS_A = 8
W, H = 160, 90


@dataclass
class VisualFeatures:
    duration: float
    n: int
    arrays: dict[str, np.ndarray] = field(default_factory=dict)
    cuts: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))

    def __getitem__(self, k: str) -> np.ndarray:
        return self.arrays[k]

    def get(self, k: str, default=None):
        return self.arrays.get(k, default)


def _pass(video: str, hw: bool, duration: float, token, report, strip_dir: Path | None, strip_step: float,
          start_at: float = 0.0):
    cmd = ["ffmpeg", "-v", "error", "-nostdin"] + (["-hwaccel", "auto"] if hw else []) + \
          ["-i", video, "-an", "-sn", "-vf", f"fps={FPS_A},scale={W}:{H}:flags=area", "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"]
    fsz = W * H * 3
    proc = ff.popen(cmd, low_priority=True, bufsize=fsz * 64)
    err = ff.drain_stderr(proc)
    if token:
        token.on_cancel(lambda: proc.kill())
    win = cv2.createHanningWindow((W, H), cv2.CV_32F)
    cols: dict[str, list[float]] = {k: [] for k in ("mad", "bright", "fire", "dx", "dy", "resp", "flow", "flow_std", "hud", "center", "cutscore")}
    prev_g = prev_small = prev_hist = None
    idx = 0
    expected = int(duration * FPS_A) + 1
    every = max(1, int(round(strip_step * FPS_A)))
    n_strip = 0
    try:
        while True:
            if token:
                token.check()
            buf = proc.stdout.read(fsz * 32)
            if not buf:
                break
            n = len(buf) // fsz
            frames = np.frombuffer(buf, np.uint8, count=n * fsz).reshape(n, H, W, 3)
            if len(buf) % fsz:                                     # sobra: completa no próximo ciclo
                rest = buf[n * fsz:]
                more = proc.stdout.read(fsz - len(rest))
                if len(more) == fsz - len(rest):
                    frames = np.concatenate([frames, np.frombuffer(rest + more, np.uint8).reshape(1, H, W, 3)])
                    n += 1
            for k in range(n):
                bgr = frames[k]
                g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                if strip_dir is not None and idx % every == 0:
                    ok, jpg = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 72])
                    if ok:
                        (strip_dir / f"{idx // every:06d}.jpg").write_bytes(jpg.tobytes())
                        n_strip += 1
                hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
                fire = float(np.mean((hsv[..., 0] <= 35) & (hsv[..., 1] > 110) & (hsv[..., 2] > 175)))
                small = cv2.resize(g, (W // 2, H // 2), interpolation=cv2.INTER_AREA)
                hist = cv2.calcHist([g], [0], None, [32], [0, 256])
                cv2.normalize(hist, hist)
                if prev_g is None:
                    mad = hud = center = 0.0
                    dx = dy = resp = flow = flow_std = cutscore = 0.0
                else:
                    d = cv2.absdiff(g, prev_g)
                    mad = float(d.mean())
                    hud = float((d[:14].mean() + d[-16:].mean() + d[:, :12].mean() + d[:, -12:].mean()) / 4.0)
                    center = float(d[20:70, 40:120].mean())
                    (dx, dy), resp = cv2.phaseCorrelate(prev_g.astype(np.float32), g.astype(np.float32), win)
                    dx, dy = float(dx), float(dy)
                    fl = cv2.calcOpticalFlowFarneback(prev_small, small, None, 0.5, 2, 9, 2, 5, 1.1, 0)
                    mag = np.hypot(fl[..., 0], fl[..., 1])
                    flow, flow_std = float(mag.mean()), float(mag.std())
                    cutscore = 1.0 - float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
                for key, val in (("mad", mad), ("bright", float(g.mean())), ("fire", fire), ("dx", dx), ("dy", dy), ("resp", float(resp)),
                                 ("flow", flow), ("flow_std", flow_std), ("hud", hud), ("center", center), ("cutscore", cutscore)):
                    cols[key].append(val)
                prev_g, prev_small, prev_hist = g, small, hist
                idx += 1
            if report:
                report(min(0.99, idx / max(expected, 1)))
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    if idx == 0:
        raise RuntimeError("O FFmpeg não entregou imagens para análise. " + bytes(err).decode("utf-8", "replace")[-300:])
    return {k: np.asarray(v, np.float32) for k, v in cols.items()}, n_strip


def visual_features(video: str, duration: float, token: CancelToken | None = None, report=None,
                    strip_dir: Path | None = None, strip_step: float = 2.0, hwaccel: bool = True) -> VisualFeatures:
    if strip_dir is not None:
        strip_dir.mkdir(parents=True, exist_ok=True)
        for old in strip_dir.glob("*.jpg"):
            old.unlink(missing_ok=True)
    last: Exception | None = None
    for hw in ([True, False] if hwaccel else [False]):
        try:
            fr, n_strip = _pass(video, hw, duration, token, report, strip_dir, strip_step)
            break
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001  (tenta de novo sem aceleração por hardware)
            last = exc
    else:
        raise RuntimeError(f"Análise de imagem falhou: {last}")
    if strip_dir is not None and n_strip:
        (strip_dir / "strip.json").write_text(json.dumps({"step": strip_step, "count": n_strip, "h": H}), encoding="utf-8")
    return _aggregate(fr, duration)


def _aggregate(fr: dict, duration: float) -> VisualFeatures:
    F = len(fr["mad"])
    nb = max(1, int(np.ceil(max(duration, F / FPS_A) / BIN)))
    bi = np.minimum((np.arange(F) / FPS_A / BIN).astype(np.int64), nb - 1)
    cnt = np.maximum(np.bincount(bi, minlength=nb), 1).astype(np.float32)
    mean = lambda a: (np.bincount(bi, weights=a, minlength=nb) / cnt).astype(np.float32)
    starts = np.minimum(np.searchsorted(bi, np.arange(nb)), F - 1)
    mx = lambda a: np.maximum.reduceat(a, starts).astype(np.float32)

    bright = fr["bright"]
    cs = np.concatenate([[0.0], np.cumsum(bright)])
    idxs = np.arange(F)
    lo = np.maximum(idxs - FPS_A, 0)
    prev_mean = np.where(idxs > 0, (cs[idxs] - cs[lo]) / np.maximum(idxs - lo, 1), bright)
    flash = np.maximum(0, bright - prev_mean)                 # brilho acima da média do último segundo
    mad_b = mean(fr["mad"])
    fire_b = mean(fr["fire"])
    cut_frames = np.nonzero((fr["cutscore"] > 0.55) & (fr["mad"] > 22))[0]
    cuts, last = [], -10
    for i in cut_frames:
        if i - last > FPS_A // 2:
            cuts.append(i / FPS_A)
            last = i
    # TREMOR = o deslocamento global MUDA de sentido de um quadro para o outro. Panorâmica suave de câmera (deslocamento
    # constante) não é tremor; por isso medimos a variação do vetor, e só quando a correlação de fase é confiável.
    jit = np.hypot(np.diff(fr["dx"], prepend=fr["dx"][:1]), np.diff(fr["dy"], prepend=fr["dy"][:1]))
    shake_w = np.where(fr["resp"] > 0.08, jit, 0.0)
    out = {
        "mad": mad_b, "flash": mx(flash), "fire": fire_b,
        "fire_jump": np.maximum(0, fire_b - causal_median(fire_b, 20)),
        "shake": mean(shake_w), "flow": mean(fr["flow"]), "flow_std": mean(fr["flow_std"]),
        "hud": mean(fr["hud"]), "center": mean(fr["center"]),
        "mad_rel": np.maximum(0, mad_b - rolling_median(mad_b, 41)),
        "hud_burst": np.maximum(0, mean(fr["hud"]) - causal_median(mean(fr["hud"]), 20)),
        "cutscore": mx(fr["cutscore"]),
    }
    return VisualFeatures(duration=duration, n=nb, arrays=out, cuts=np.asarray(cuts, np.float32))


def visual_events(v: VisualFeatures) -> dict[str, np.ndarray]:
    g = v.arrays
    motion = clip01(0.5 * ramp(g["mad"], 6, 28) + 0.5 * ramp(g["mad_rel"], 3, 14))
    flash = ramp(g["flash"], 10, 40)
    fire = ramp(g["fire_jump"], 0.03, 0.15)
    shake = ramp(g["shake"], 1.2, 5.0)
    explosion = clip01(np.maximum(flash * np.maximum(fire, shake), fire * 0.9 + 0.1 * flash * (fire > 0.2)))
    chaos = ramp(g["flow_std"], 1.0, 4.0)
    # Movimento isolado (ex.: tela de loading animada ou câmera panorâmica) não é
    # evidência suficiente de ação. Exigimos movimento acompanhado por outro sinal.
    action = clip01(np.maximum.reduce([
        explosion,
        0.7 * shake * np.maximum(fire, chaos),
        0.6 * chaos * np.maximum(fire, motion),
        0.45 * motion * np.maximum(fire, shake),
    ]))
    hud = ramp(g["hud_burst"], 2.5, 10.0) * (1 - 0.6 * motion)       # aviso na HUD com a cena relativamente parada
    return {"motion": motion, "flash": flash, "fire": fire, "shake": shake, "explosion": explosion,
            "chaos": chaos, "action": action, "hud": clip01(hud)}

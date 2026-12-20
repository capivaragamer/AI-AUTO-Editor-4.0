"""Do sinal ao EVENTO: converte as características de áudio em pontuações (0..1) por tipo de acontecimento.

Cada pontuação exige que VÁRIOS sinais concordem (ex.: tiro = muitos transientes E som ruidoso E acima do normal),
para música constante e conversa normal não virarem "ação".
"""
from __future__ import annotations

import numpy as np

from analysis.signals_audio import AudioFeatures, causal_median, clip01, ramp


def _same_length_mean(x: np.ndarray, width: int) -> np.ndarray:
    """Média móvel centrada com padding nas bordas; preserva o tamanho até para clipes curtíssimos."""
    if x.size == 0:
        return np.zeros(0, dtype=np.float32)
    width = max(1, int(width))
    kernel = np.ones(width, dtype=np.float32) / width
    left = (width - 1) // 2
    right = width - 1 - left
    padded = np.pad(x.astype(np.float32, copy=False), (left, right), mode="edge")
    return np.convolve(padded, kernel, mode="valid").astype(np.float32)


def audio_events(a: AudioFeatures) -> dict[str, np.ndarray]:
    g = a.arrays
    lift = np.maximum(0.0, g["db_max"] - g["calm_db"])                    # quanto acima do "normal" local (~10 s)
    flat_rel = np.maximum(0.0, g["flat"] - causal_median(g["flat"], 24))   # ficou mais "chiado" que o normal?
    bass_dom = ramp(g["low_db"] - g["mid_db"], 5, 14)                      # grave domina: estrondo, não voz

    boom = bass_dom * ramp(g["low_jump"], 8, 28)
    explosion = clip01(boom * ramp(g["loud"], 4, 14))
    gun_raw = clip01(ramp(g["onset_rate"], 3.0, 7.0) * ramp(flat_rel, 0.06, 0.22) * ramp(lift, 5, 14))
    # rajada = transientes que PERSISTEM por ~1 s; uma explosão/colisão tem 1–3 janelas de transiente e não é "tiroteio"
    persist = _same_length_mean((gun_raw > 0.5).astype(np.float32), 5)
    gun = clip01(gun_raw * ramp(persist, 0.55, 0.8))
    voiced = ramp(g["period"], 0.42, 0.6)                                   # som com altura definida (voz) não é "batida"
    impact = clip01(ramp(g["crest"], 11, 21) * ramp(lift, 7, 18) * (1 - 0.5 * explosion) * (1 - voiced))
    surprise = clip01(ramp(g["loud"], 8, 20))                              # pico súbito de volume, qualquer origem
    voiced_loud = ramp(g["period"], 0.6, 0.85) * ramp(lift, 10, 22)
    scream = clip01(voiced_loud * ramp(g["centroid"], 1200, 1800) * (1 - ramp(g["mod_syl"], 0.35, 0.7)) * (1 - gun))
    laugh = clip01(ramp(g["mod_syl"], 0.4, 0.7) * ramp(g["period"], 0.3, 0.5) * ramp(g["centroid"], 800, 1300)
                   * ramp(lift, 6, 14) * (1 - np.maximum(gun, impact)))
    speech = clip01(ramp(g["mod_syl"], 0.35, 0.7) * ramp(g["period"], 0.28, 0.42) * ramp(g["voice"], 0.45, 0.6)
                    * (1 - ramp(flat_rel, 0.05, 0.2)) * (1 - explosion))
    speech = clip01(_smooth(speech, 3))
    action = clip01(np.maximum.reduce([explosion, gun, impact, 0.8 * surprise * ramp(g["crest"], 9, 16) * (1 - voiced)]))

    # Segunda opinião acústica BEATs (AudioSet): reduz falso positivo de música/fala
    # e reforça tiros/explosões quando o classificador reconhece a classe sonora.
    beats_music = g.get("beats_music")
    beats_speech = g.get("beats_speech")
    beats_gun = g.get("beats_gun")
    beats_explosion = g.get("beats_explosion")
    beats_impact = g.get("beats_impact")
    beats_laugh = g.get("beats_laugh")
    if beats_music is not None:
        beats_music = clip01(beats_music)
        beats_speech = clip01(beats_speech) if beats_speech is not None else np.zeros_like(action)
        beats_gun = clip01(beats_gun) if beats_gun is not None else np.zeros_like(action)
        beats_explosion = clip01(beats_explosion) if beats_explosion is not None else np.zeros_like(action)
        beats_impact = clip01(beats_impact) if beats_impact is not None else np.zeros_like(action)
        beats_laugh = clip01(beats_laugh) if beats_laugh is not None else np.zeros_like(action)
        gun = clip01(np.maximum(gun, 0.95 * beats_gun))
        explosion = clip01(np.maximum(explosion, 0.95 * beats_explosion))
        impact = clip01(np.maximum(impact, 0.85 * beats_impact))
        laugh = clip01(np.maximum(laugh, 0.9 * beats_laugh))
        speech = clip01(np.maximum(speech, 0.9 * beats_speech))
        strong_event = np.maximum.reduce([gun, explosion, beats_impact])
        non_action = np.maximum(ramp(beats_music, 0.45, 0.75), ramp(beats_speech, 0.5, 0.78))
        suppress = non_action * (1.0 - ramp(strong_event, 0.25, 0.65))
        impact = clip01(impact * (1.0 - 0.85 * suppress))
        action = clip01(action * (1.0 - 0.85 * suppress))
        action = clip01(np.maximum.reduce([action, gun, explosion, impact]))

    return {"explosion": explosion, "gun": gun, "impact": impact, "surprise": surprise, "scream": scream,
            "laugh": laugh, "speech": speech, "action": action, "lift": lift}


def _smooth(x: np.ndarray, k: int) -> np.ndarray:
    if x.size == 0:
        return np.zeros(0, dtype=np.float32)
    k = max(1, int(k))
    left = (k - 1) // 2
    right = k - 1 - left
    padded = np.pad(x, (left, right), mode="edge")
    return np.convolve(padded, np.ones(k, dtype=np.float32) / k, mode="valid").astype(np.float32)


def speech_intervals(speech_prob: np.ndarray, bin_s: float, thr: float = 0.3, min_len: float = 0.8,
                     max_gap: float = 0.8) -> list[tuple[float, float]]:
    """Fala por energia (substituto quando o Whisper não está disponível): intervalos onde speech_prob >= thr."""
    on = speech_prob >= thr
    out: list[list[float]] = []
    i, n = 0, len(on)
    while i < n:
        if not on[i]:
            i += 1
            continue
        j = i
        while j < n and on[j]:
            j += 1
        a, b = i * bin_s, j * bin_s
        if out and a - out[-1][1] <= max_gap:
            out[-1][1] = b
        else:
            out.append([a, b])
        i = j
    return [(a, b) for a, b in out if b - a >= min_len]

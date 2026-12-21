"""FUSÃO DE SINAIS -> MOMENTOS.

Cada momento nasce de um ou mais detectores independentes (ação por áudio+imagem, fala, humor/reação, evento
visual) e carrega a EVIDÊNCIA que o justifica. A pontuação premia concordância entre fontes diferentes
(som de explosão + clarão na tela vale mais do que qualquer um sozinho) e nunca depende só de transcrição.

Nada é escondido: o que a IA considera pouco relevante continua na lista (categoria "baixa"/"exploração"),
com nota baixa. A nota é uma RECOMENDAÇÃO; quem decide é o usuário.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from analysis.events import audio_events
from analysis.signals_audio import BIN, AudioFeatures, clip01, ramp
from analysis.signals_visual import VisualFeatures, visual_events
from analysis.speech import SpeechResult, SpeechSegment, merge_speech, text_cues
from editor.model import Moment

CATEGORY_LABELS = {
    "acao": "Ação", "combate": "Combate", "humor": "Humor", "reacao": "Reação", "fala": "Fala",
    "erro": "Erro / trapalhada", "inesperado": "Evento inesperado", "cinematico": "Cinemático",
    "tensao": "Tensão", "exploracao": "Exploração", "baixa": "Baixa relevância",
}
PANEL_GROUPS = {"acao": "acao", "combate": "acao", "fala": "fala", "humor": "humor", "reacao": "humor",
                "erro": "erros", "inesperado": "eventos", "cinematico": "eventos", "tensao": "eventos",
                "exploracao": "outros", "baixa": "outros"}
PANEL_LABELS = {"acao": "Momentos de Ação", "fala": "Falas e Diálogos", "humor": "Momentos Engraçados",
                "erros": "Erros e Trapalhadas", "eventos": "Eventos Importantes", "outros": "Outros Momentos"}
RELEVANCE_LABELS = {"alta": "Relevante", "media": "Relevância média", "menor": "Menos relevante", "baixa": "Baixa relevância",
                    "descartavel": "Possivelmente descartável"}


def relevance_of(score: float) -> str:
    return "alta" if score >= 75 else "media" if score >= 60 else "menor" if score >= 45 else "baixa" if score >= 30 else "descartavel"


FOCUS_WEIGHTS = {
    "balanced": {"action": 1.00, "humor": 0.95, "speech": 0.85, "event": 0.90},
    "action":   {"action": 1.15, "humor": 0.85, "speech": 0.70, "event": 0.95},
    "speech":   {"action": 0.85, "humor": 0.95, "speech": 1.15, "event": 0.80},
    "humor":    {"action": 0.90, "humor": 1.15, "speech": 0.95, "event": 0.80},
}


@dataclass
class AnalysisOptions:
    sensitivity: int = 50          # 0..100: mais alto = mais momentos
    focus: str = "balanced"
    min_len: float = 2.0
    max_len: float = 24.0
    filler_len: float = 10.0


@dataclass
class Tracks:
    nb: int
    act: np.ndarray
    audio_act: np.ndarray
    vis_act: np.ndarray
    explosion: np.ndarray
    gun: np.ndarray
    impact: np.ndarray
    surprise: np.ndarray
    scream: np.ndarray
    laugh: np.ndarray
    speech: np.ndarray
    lift: np.ndarray
    motion: np.ndarray
    vis_expl: np.ndarray
    shake: np.ndarray
    flash: np.ndarray
    hud: np.ndarray
    low_jump: np.ndarray
    loud: np.ndarray
    onset: np.ndarray
    crest: np.ndarray
    cuts: np.ndarray


@dataclass
class Candidate:
    start: float
    end: float
    kind: str                       # action | speech | humor | visual | filler
    peak_t: float
    strengths: dict = field(default_factory=dict)
    seg_text: str = ""
    cues: dict = field(default_factory=dict)


@dataclass
class MomentsResult:
    moments: list[Moment]
    curves: dict[str, np.ndarray]
    stats: dict
    warnings: list[str] = field(default_factory=list)


def _fit(x: np.ndarray | None, nb: int) -> np.ndarray:
    if x is None:
        return np.zeros(nb, np.float32)
    x = np.asarray(x, np.float32)
    return x[:nb] if len(x) >= nb else np.concatenate([x, np.zeros(nb - len(x), np.float32)])


def build_tracks(a: AudioFeatures | None, v: VisualFeatures | None, duration: float) -> Tracks:
    nb = max(1, int(np.ceil(duration / BIN)))
    ae = audio_events(a) if a is not None else {}
    ve = visual_events(v) if v is not None else {}
    z = lambda d, k: _fit(d.get(k), nb)
    ga = (lambda k: _fit(a.arrays.get(k), nb)) if a is not None else (lambda k: np.zeros(nb, np.float32))
    audio_act, vis_act = z(ae, "action"), z(ve, "action")
    # "ou probabilístico": cada fonte sozinha já indica ação; as duas juntas valem mais (concordância)
    act = 1 - (1 - audio_act) * (1 - 0.85 * vis_act)
    act = clip01(act + 0.15 * np.minimum(audio_act, vis_act))
    cuts = np.zeros(nb, np.float32)
    if v is not None:
        for t in v.cuts:
            cuts[min(nb - 1, int(t / BIN))] = 1.0
    return Tracks(nb, act, audio_act, vis_act, z(ae, "explosion"), z(ae, "gun"), z(ae, "impact"), z(ae, "surprise"),
                  z(ae, "scream"), z(ae, "laugh"), z(ae, "speech"), z(ae, "lift"), z(ve, "motion"), z(ve, "explosion"),
                  z(ve, "shake"), z(ve, "flash"), z(ve, "hud"), ga("low_jump"), ga("loud"), ga("onset_rate"), ga("crest"), cuts)


# ------------------------------------------------------------------------------ regiões com histerese
def find_regions(x: np.ndarray, hi: float, lo: float, merge_gap_bins: int) -> list[tuple[int, int, int]]:
    """Regiões que contêm um pico >= hi e se estendem enquanto x >= lo. Une regiões próximas. (início, fim, pico)."""
    n = len(x)
    regions: list[list[int]] = []
    i = 0
    while i < n:
        if x[i] < hi:
            i += 1
            continue
        a = i
        while a > 0 and x[a - 1] >= lo:
            a -= 1
        b = i
        while b + 1 < n and x[b + 1] >= lo:
            b += 1
        pk = a + int(np.argmax(x[a:b + 1]))
        if regions and a - regions[-1][1] <= merge_gap_bins:
            regions[-1][1] = b
            if x[pk] > x[regions[-1][2]]:
                regions[-1][2] = pk
        else:
            regions.append([a, b, pk])
        i = b + 1
    return [(a, b + 1, p) for a, b, p in regions]


def _thresholds(sens: int) -> tuple[float, float]:
    s = max(0, min(100, sens)) / 100.0
    return 0.72 - 0.38 * s, 0.42 - 0.24 * s          # sens=50 -> (0.53, 0.30)


def _split_long(i0: int, i1: int, x: np.ndarray, max_bins: int) -> list[tuple[int, int, int]]:
    """Região longa demais: fatia em janelas centradas nos maiores picos (cada janela cabe em max_len)."""
    if i1 - i0 <= max_bins:
        return [(i0, i1, i0 + int(np.argmax(x[i0:i1])))]
    out, used = [], np.zeros(len(x), bool)
    seg = x[i0:i1].copy()
    while True:
        k = int(np.argmax(seg))
        if seg[k] < 0.2:
            break
        c = i0 + k
        a, b = max(i0, c - int(max_bins * 0.4)), min(i1, c + int(max_bins * 0.6))
        out.append((a, b, c))
        seg[max(0, a - i0 - 8):b - i0 + 8] = 0
        if len(out) > 40:
            break
    return sorted(out) or [(i0, min(i1, i0 + max_bins), i0)]


# ------------------------------------------------------------------------------ geradores de candidatos
def action_candidates(t: Tracks, o: AnalysisOptions) -> list[Candidate]:
    hi, lo = _thresholds(o.sensitivity)
    out = []
    for i0, i1, pk in find_regions(t.act, hi, lo, merge_gap_bins=6):
        for a, b, p in _split_long(i0, i1, t.act, int(o.max_len / BIN) - 16):
            expl = float(max(t.explosion[a:b].max(), t.vis_expl[a:b].max()))
            pre, post = 2.0, (3.2 if expl > 0.5 else 2.4)         # contexto antes + consequência depois
            out.append(Candidate(max(0.0, a * BIN - pre), b * BIN + post, "action", p * BIN, {"action": float(t.act[a:b].max())}))
    return out


def speech_candidates(sp: SpeechResult, t: Tracks, o: AnalysisOptions) -> list[Candidate]:
    out = []
    for seg in merge_speech(sp.segments, gap=1.0):
        a, b = seg.start, seg.end
        if b - a < 0.8:
            continue
        for s0, s1, txt in _split_speech(seg, o.max_len - 1.2):
            out.append(Candidate(max(0.0, s0 - 0.4), s1 + 0.6, "speech", (s0 + s1) / 2, {}, txt, text_cues(txt)))
    return out


def _split_speech(seg: SpeechSegment, max_len: float):
    if seg.end - seg.start <= max_len or not seg.words:
        yield seg.start, min(seg.end, seg.start + max_len), seg.text
        return
    start, buf = seg.words[0].start, []
    for i, w in enumerate(seg.words):
        buf.append(w.text)
        nxt_gap = (seg.words[i + 1].start - w.end) if i + 1 < len(seg.words) else 9
        if (w.end - start >= max_len * 0.55 and nxt_gap > 0.25) or w.end - start >= max_len:
            yield start, w.end, " ".join(buf)
            if i + 1 < len(seg.words):
                start, buf = seg.words[i + 1].start, []
            else:
                buf = []
    if buf:
        yield start, seg.words[-1].end, " ".join(buf)


def humor_candidates(t: Tracks, sp: SpeechResult, o: AnalysisOptions) -> list[Candidate]:
    out = []
    track = np.maximum(t.laugh, 0.8 * t.scream)
    for i0, i1, pk in find_regions(track, 0.35, 0.2, merge_gap_bins=4):
        if (i1 - i0) * BIN < 0.7:
            continue
        out.append(Candidate(max(0.0, i0 * BIN - 4.0), i1 * BIN + 1.5, "humor", pk * BIN,        # 4 s antes: a "preparação" da piada
                             {"humor": float(t.laugh[i0:i1].max()), "scream": float(t.scream[i0:i1].max())}))
    for seg in sp.segments:                                                                       # risada escrita (kkk, haha, [risos])
        c = text_cues(seg.text)
        if c["laugh"]:
            out.append(Candidate(max(0.0, seg.start - 4.0), seg.end + 1.0, "humor", seg.start, {"humor": 0.85, "text_laugh": 1.0}, seg.text, c))
    return out


def visual_candidates(t: Tracks, o: AnalysisOptions) -> list[Candidate]:
    out = []
    strong = np.maximum(t.vis_expl, 0.9 * t.shake * (t.motion > 0.3))
    for i0, i1, pk in find_regions(strong, 0.6, 0.35, merge_gap_bins=6):
        out.append(Candidate(max(0.0, i0 * BIN - 1.5), i1 * BIN + 2.5, "visual", pk * BIN, {"visual": float(strong[i0:i1].max())}))
    return out


def filler_candidates(covered: np.ndarray, t: Tracks, o: AnalysisOptions, duration: float) -> list[Candidate]:
    """Tudo o que nenhum detector pegou continua acessível: janelas de ~10 s (o usuário pode usar qualquer parte)."""
    out, step = [], o.filler_len
    pos = 0.0
    while pos < duration - 1.0:
        a, b = int(pos / BIN), min(t.nb, int((pos + step) / BIN))
        if b - a > 0 and covered[a:b].mean() < 0.35:
            out.append(Candidate(pos, min(duration, pos + step), "filler", pos + step / 2, {}))
        pos += step
    return out


# ------------------------------------------------------------------------------ mescla e pontuação
def _overlap(a: Candidate, b: Candidate) -> float:
    ov = min(a.end, b.end) - max(a.start, b.start)
    return ov / max(1e-6, min(a.end - a.start, b.end - b.start)) if ov > 0 else 0.0


def merge_candidates(cands: list[Candidate], max_len: float) -> list[list[Candidate]]:
    cands = sorted(cands, key=lambda c: c.start)
    groups: list[list[Candidate]] = []
    for c in cands:
        placed = False
        for g in groups[::-1][:4]:
            if any(_overlap(c, m) > 0.35 and (max(c.end, *(x.end for x in g)) - min(c.start, *(x.start for x in g))) <= max_len * 1.35 for m in g):
                g.append(c)
                placed = True
                break
        if not placed:
            groups.append([c])
    return groups


def _evidence(t: Tracks, a: int, b: int) -> tuple[list[str], list[str]]:
    au, vi = [], []
    sl = slice(a, max(b, a + 1))
    if t.explosion[sl].max() > 0.5:
        au.append(f"estrondo grave de explosão (+{t.low_jump[sl].max():.0f} dB nos graves) com pico de volume +{t.loud[sl].max():.0f} dB")
    if t.gun[sl].max() > 0.5:
        au.append(f"rajada de tiros: ~{t.onset[sl].max():.0f} transientes por segundo com som ruidoso")
    if t.impact[sl].max() > 0.5 and t.explosion[sl].max() <= 0.5:
        au.append(f"impacto/colisão seco (crista de {t.crest[sl].max():.0f} dB)")
    if t.scream[sl].max() > 0.5:
        au.append("grito ou voz aguda muito acima do volume normal")
    if t.laugh[sl].max() > 0.35:
        au.append("risada provável (pulsos rítmicos de voz)")
    if t.surprise[sl].max() > 0.6 and not au:
        au.append(f"salto súbito de volume (+{t.loud[sl].max():.0f} dB)")
    if t.vis_expl[sl].max() > 0.5:
        vi.append("clarão de tela com cores de fogo")
    if t.shake[sl].max() > 0.5:
        vi.append("tremor de câmera")
    if t.motion[sl].max() > 0.6:
        vi.append("movimento intenso na tela")
    if t.hud[sl].max() > 0.5:
        vi.append("atividade na HUD (aviso/placar)")
    if t.cuts[sl].max() > 0:
        vi.append("corte de cena brusco")
    return au, vi


def _speech_interest(text: str, cues: dict, dur: float, lift: float, has_text: bool) -> float:
    if not has_text:
        return 0.22 + 0.4 * float(ramp(np.array([lift]), 4, 14)[0])
    words = cues.get("words", 0)
    wps = words / max(dur, 0.5)
    s = 0.35 * float(ramp(np.array([wps]), 1.0, 3.0)[0]) + 0.25 * float(ramp(np.array([words]), 5, 25)[0])
    s += min(0.4, 0.2 * cues.get("react", 0)) + min(0.15, 0.05 * cues.get("exclaim", 0)) + min(0.25, 0.12 * cues.get("action", 0))
    s += 0.4 if cues.get("laugh") else 0.0
    s += 0.25 * float(ramp(np.array([lift]), 4, 14)[0])
    return float(min(1.0, s))


def score_group(group: list[Candidate], t: Tracks, sp: SpeechResult, o: AnalysisOptions, duration: float, media_id: str) -> Moment:
    start = max(0.0, min(c.start for c in group))
    end = min(duration, max(c.end for c in group))
    if end - start > o.max_len:                                         # recentra em torno do pico mais forte
        pk = max(group, key=lambda c: sum(c.strengths.values()) or 0.01).peak_t
        start = max(0.0, min(pk - o.max_len * 0.4, duration - o.max_len))
        end = min(duration, start + o.max_len)
    if end - start < o.min_len:
        end = min(duration, start + o.min_len)
        start = max(0.0, end - o.min_len)
    a, b = int(start / BIN), max(int(start / BIN) + 1, int(np.ceil(end / BIN)))
    b = min(b, t.nb)
    kinds = {c.kind for c in group}
    texts = " ".join(c.seg_text for c in group if c.seg_text).strip()
    inside = [s for s in sp.segments if s.end > start and s.start < end]
    if not texts and inside:
        texts = " ".join(s.text for s in inside).strip()
    cues = text_cues(texts) if texts else {}
    lift = float(t.lift[a:b].max()) if b > a else 0.0
    has_text = sp.has_text
    dur = end - start

    c_action = float(0.55 * t.act[a:b].max() + 0.25 * t.act[a:b].mean() * 1.6 + 0.20 * max(t.explosion[a:b].max(), t.gun[a:b].max(), t.vis_expl[a:b].max()))
    c_action = min(1.0, c_action) if t.act[a:b].max() > 0.3 else 0.5 * c_action
    humor_audio = float(t.laugh[a:b].max())
    c_humor = max(humor_audio, 0.85 if cues.get("laugh") else 0.0, 0.7 * float(t.scream[a:b].max()))
    if cues.get("laugh") or humor_audio > 0.35:
        c_humor = min(1.0, c_humor + 0.1 * min(cues.get("react", 0), 2))
    speech_present = bool(inside) or float(t.speech[a:b].mean()) > 0.3
    c_speech = _speech_interest(texts, cues, dur, lift, has_text) if speech_present else 0.0
    c_event = float(max(0.6 * t.surprise[a:b].max() * (1 if c_action < 0.5 else 0.6), 0.8 * float(t.cuts[a:b].max() > 0) * t.motion[a:b].max()))
    if "filler" in kinds and len(kinds) == 1:
        c_action *= 0.6
    w = FOCUS_WEIGHTS.get(o.focus, FOCUS_WEIGHTS["balanced"])
    comps = {"action": w["action"] * c_action, "humor": w["humor"] * c_humor, "speech": w["speech"] * c_speech, "event": w["event"] * c_event}
    ranked = sorted(comps.values(), reverse=True)
    au, vi = _evidence(t, a, b)
    n_src = (1 if au else 0) + (1 if vi else 0) + (1 if (inside and has_text) else 0)
    syn = 0.08 if (au and vi) else 0.0
    score = 100.0 * min(1.0, 0.82 * ranked[0] + 0.18 * ranked[1] + syn)
    score = float(np.clip(score, 1.0, 99.0))

    # ----- categoria dominante (a NOTA diz o quanto vale; a CATEGORIA diz o que é — fala/humor baixos continuam sendo fala/humor)
    top = max(comps, key=comps.get)
    gun_dom = t.gun[a:b].max() > 0.5 and t.gun[a:b].max() >= t.explosion[a:b].max() * 0.8
    if top == "humor" and comps["humor"] >= 0.12:
        category = "humor" if (humor_audio > 0.35 or cues.get("laugh")) else "reacao"
    elif top == "speech" and comps["speech"] >= 0.12:
        category = "reacao" if (cues.get("react", 0) > 0 or lift > 10) else "fala"
    elif score < 30:
        category = "exploracao" if t.motion[a:b].mean() > 0.15 else "baixa"
    elif top == "action":
        category = "combate" if gun_dom else "acao"
    else:
        category = "inesperado" if t.surprise[a:b].max() > 0.6 else "cinematico" if t.cuts[a:b].max() > 0 else "tensao"

    ev_types = []
    if t.explosion[a:b].max() > 0.5 or t.vis_expl[a:b].max() > 0.5:
        ev_types.append("explosão")
    if t.gun[a:b].max() > 0.5:
        ev_types.append("tiros")
    if t.impact[a:b].max() > 0.5 and "explosão" not in ev_types:
        ev_types.append("colisão/impacto")
    if c_humor > 0.35:
        ev_types.append("risada" if (humor_audio > 0.35 or cues.get("laugh")) else "grito")
    if c_speech > 0.3:
        ev_types.append("fala")
    if t.motion[a:b].max() > 0.6 and not ev_types:
        ev_types.append("movimento intenso")
    event_type = ", ".join(ev_types) or "sem evento marcante"
    conf = float(np.clip(0.30 + 0.22 * n_src + 0.35 * ranked[0], 0.05, 0.99))

    speech_ev = []
    if texts:
        speech_ev.append(f"“{texts[:160]}{'…' if len(texts) > 160 else ''}”")
        if cues.get("laugh"):
            speech_ev.append("risada no texto")
        if cues.get("react", 0):
            speech_ev.append("expressão de reação")
        if cues.get("action", 0):
            speech_ev.append("termos de ação")
    elif inside:
        speech_ev.append("fala detectada por energia (sem transcrição)")
    parts = []
    if au:
        parts.append(au[0])
    if vi:
        parts.append(vi[0])
    if speech_ev and speech_present:
        parts.append("fala: " + speech_ev[0])
    reason = ("; ".join(parts).capitalize() + ".") if parts else "Nenhum acontecimento forte detectado; trecho disponível para uso manual."
    pk_t = float(max(group, key=lambda c: sum(c.strengths.values()) or 0.01).peak_t)
    core = np.nonzero(t.act[a:b] >= 0.3)[0]
    cs = float(start + core[0] * BIN) if len(core) else start
    ce = float(start + (core[-1] + 1) * BIN) if len(core) else end
    return Moment(
        id=f"mo_{media_id[-6:]}_{int(round(start * 10)):06d}", media_id=media_id, start=round(start, 3), end=round(end, 3),
        score=round(score, 1), category=category, event_type=event_type, audio_evidence=au, visual_evidence=vi,
        speech_evidence=speech_ev, confidence=round(conf, 2), relevance=relevance_of(score),
        context=(texts[:240] if texts else ""), reason=reason, transcript=texts[:600],
        scores={"action": round(c_action, 3), "humor": round(c_humor, 3), "speech": round(c_speech, 3), "event": round(c_event, 3),
                "peak_t": round(pk_t, 2), "core_start": round(cs, 2), "core_end": round(ce, 2), "lift_db": round(lift, 1),
                "kinds": sorted(kinds)})


def analyze_moments(media_id: str, duration: float, a: AudioFeatures | None, v: VisualFeatures | None,
                    sp: SpeechResult | None, opts: AnalysisOptions | None = None) -> MomentsResult:
    o = opts or AnalysisOptions()
    sp = sp or SpeechResult([], "none")
    t = build_tracks(a, v, duration)
    warnings: list[str] = []
    if a is None:
        warnings.append("Este vídeo não tem áudio utilizável: a análise usou apenas imagem.")
    if v is None:
        warnings.append("Sem imagem para analisar: a análise usou apenas áudio.")
    cands = action_candidates(t, o) + speech_candidates(sp, t, o) + humor_candidates(t, sp, o) + visual_candidates(t, o)
    covered = np.zeros(t.nb, np.float32)
    for c in cands:
        covered[int(c.start / BIN):int(np.ceil(c.end / BIN))] = 1.0
    cands += filler_candidates(covered, t, o, duration)
    moments = [score_group(g, t, sp, o, duration, media_id) for g in merge_candidates(cands, o.max_len)]
    # remove duplicatas quase idênticas (mesmo trecho vindo de grupos diferentes)
    moments.sort(key=lambda m: (m.start, -m.score))
    uniq: list[Moment] = []
    for m in moments:
        if uniq and min(uniq[-1].end, m.end) - max(uniq[-1].start, m.start) > 0.6 * min(uniq[-1].duration, m.duration):
            if m.score > uniq[-1].score:
                uniq[-1] = m
            continue
        uniq.append(m)
    stats = {k: 0 for k in PANEL_LABELS}
    for m in uniq:
        stats[PANEL_GROUPS[m.category]] += 1
    curves = {"act": t.act, "speech": t.speech, "laugh": t.laugh, "lift": t.lift}
    return MomentsResult(uniq, curves, stats, warnings)

"""MONTAGEM AUTOMÁTICA + PARTES INÉDITAS.

Não é "os 30 maiores scores". O planejador:
  1. descarta o que o usuário recusou e o que a IA considera irrelevante (mas fixados entram sempre);
  2. consulta o HISTÓRICO de vídeos exportados e recorta de cada momento só as SOBRAS LIVRES (comparação de intervalos
     com tolerância e sobreposição — deslocar o corte alguns segundos não engana);
  3. escolhe por utilidade com DIVERSIDADE (variedade de categorias, cobertura do vídeo inteiro, sem acontecimentos
     repetidos) e um pouco de aleatoriedade com semente (cada geração "nova" é diferente);
  4. ajusta cada corte ao contexto (não corta palavra nem ação no meio — ai/boundaries.py);
  5. ordena (cronológico ou com ritmo: gancho no início, final forte) e respeita a duração pedida;
  6. se faltar material inédito NÃO reutiliza em silêncio: devolve `needs_decision` com as quantidades disponíveis.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np

from analysis.moments import CATEGORY_LABELS, PANEL_GROUPS
from editor.model import MediaRef, Moment
from history import intervals as iv

STYLES = {                       # (menor, ideal, maior) duração de cada corte, em segundos
    "dynamic": (2.5, 6.0, 10.0),
    "balanced": (3.0, 9.0, 15.0),
    "cinematic": (6.0, 13.0, 24.0),
}
GROUP_WEIGHTS = {
    "balanced": {"acao": 1.0, "humor": 0.95, "fala": 0.8, "eventos": 0.85, "outros": 0.35},
    "action":   {"acao": 1.2, "humor": 0.85, "fala": 0.6, "eventos": 0.9, "outros": 0.3},
    "speech":   {"acao": 0.85, "humor": 0.95, "fala": 1.2, "eventos": 0.8, "outros": 0.35},
    "humor":    {"acao": 0.9, "humor": 1.25, "fala": 0.9, "eventos": 0.8, "outros": 0.3},
}


@dataclass
class MontageOptions:
    target_seconds: float = 300.0
    style: str = "balanced"
    order: str = "chronological"          # chronological | rhythm
    focus: str = "balanced"
    avoid_used: bool = True
    allow_reuse: bool = False
    avoid_session_repeats: bool = True    # evita o que já apareceu em montagens geradas (não exportadas) desta sessão
    min_clip: float = 2.5
    max_clip: float = 18.0
    min_score: float = 28.0
    tolerance: float = 1.0
    overlap_ratio: float = 0.2
    seed: int = 0
    mode: str = "initial"                 # initial | new_parts


@dataclass
class Cand:
    media_id: str
    fp: str
    start: float
    end: float
    score: float
    category: str
    moment_id: str
    peak_t: float
    core_s: float
    core_e: float
    reason: str = ""
    transcript: str = ""
    pinned: bool = False
    reused: bool = False
    clip_id: str = ""                     # clipe fixado que já está na timeline
    media_dur: float = 0.0
    fresh_bonus: float = 0.0

    @property
    def dur(self) -> float:
        return self.end - self.start

    @property
    def group(self) -> str:
        return PANEL_GROUPS.get(self.category, "outros")


@dataclass
class PlannedSegment:
    media_id: str
    fingerprint: str
    src_start: float
    src_end: float
    moment_id: str
    score: float
    category: str
    reason: str = ""
    pinned_clip_id: str = ""
    reused: bool = False

    @property
    def duration(self) -> float:
        return self.src_end - self.src_start


@dataclass
class MontagePlan:
    segments: list[PlannedSegment] = field(default_factory=list)
    target_seconds: float = 0.0
    total_seconds: float = 0.0
    available_seconds: float = 0.0          # material inédito aproveitável (já recortado do que foi usado)
    history_blocked_seconds: float = 0.0    # quanto do material elegível foi barrado por já ter sido usado
    reuse_extra_seconds: float = 0.0        # quanto a mais haveria se permitisse reutilizar
    needs_decision: bool = False
    notes: list[str] = field(default_factory=list)
    dropped_clip_ids: list[str] = field(default_factory=list)   # clipes fixados liberados por já terem sido exportados
    seed: int = 0
    mode: str = "initial"
    options: dict = field(default_factory=dict)

    @property
    def shortfall(self) -> float:
        return max(0.0, self.target_seconds - self.total_seconds)

    def stats(self) -> dict:
        by: dict[str, int] = {}
        for s in self.segments:
            by[s.category] = by.get(s.category, 0) + 1
        n = len(self.segments)
        return {"count": n, "by_category": by, "avg_clip": (self.total_seconds / n) if n else 0.0,
                "reused": sum(1 for s in self.segments if s.reused)}


UsedLookup = Callable[[str], list]            # fingerprint -> [(ini, fim), ...] intervalos já usados em vídeos exportados


def _free_parts(c: Cand, blocked: list, tol: float, min_len: float) -> list[tuple[float, float]]:
    parts = iv.free_parts((c.start, c.end), blocked, tol) if blocked else [(c.start, c.end)]
    return [(a, b) for a, b in parts if b - a >= min_len]


def build_candidates(moments: Iterable[Moment], media: dict[str, MediaRef], opts: MontageOptions) -> list[Cand]:
    out: list[Cand] = []
    for m in moments:
        mr = media.get(m.media_id)
        if not mr or m.user_status == "discarded":
            continue
        if m.user_status != "pinned" and m.score < opts.min_score:
            continue
        sc = m.scores or {}
        out.append(Cand(m.media_id, mr.fingerprint, m.start, m.end, m.score, m.category, m.id, float(sc.get("peak_t", (m.start + m.end) / 2)),
                        float(sc.get("core_start", m.start)), float(sc.get("core_end", m.end)), m.reason, m.transcript,
                        m.user_status == "pinned", media_dur=mr.duration))
    return out


def _window(c: Cand, lo: float, hi: float, max_len: float) -> tuple[float, float]:
    """Janela de no máximo `max_len` dentro de [lo, hi], centrada no miolo da ação/fala (mantém contexto antes e depois)."""
    if hi - lo <= max_len:
        return lo, hi
    mid = (min(max(c.core_s, lo), hi) + min(max(c.core_e, lo), hi)) / 2
    mid = min(max(c.peak_t, lo), hi) if c.core_e - c.core_s > max_len else mid
    a = min(max(lo, mid - max_len * 0.42), hi - max_len)
    return a, a + max_len


def plan_montage(moments: Iterable[Moment], media: dict[str, MediaRef], used_lookup: UsedLookup, opts: MontageOptions,
                 session_seen: list | None = None, pinned: list[PlannedSegment] | None = None,
                 media_order: list[str] | None = None, boundary_fn: Callable | None = None) -> MontagePlan:
    rnd = random.Random(opts.seed * 7919 + 13)
    lo_len, ideal, hi_len = STYLES.get(opts.style, STYLES["balanced"])
    hi_len = min(hi_len, opts.max_clip)
    lo_len = max(lo_len * 0.9, opts.min_clip)
    plan = MontagePlan(target_seconds=opts.target_seconds, seed=opts.seed, mode=opts.mode, options=dict(opts.__dict__))
    cands = build_candidates(moments, media, opts)
    weights = GROUP_WEIGHTS.get(opts.focus, GROUP_WEIGHTS["balanced"])

    # ---- bloqueados: histórico (exportados) e, em "novas partes", o que já foi mostrado nesta sessão
    used_cache: dict[str, list] = {}
    def used(fp: str) -> list:
        if fp not in used_cache:
            used_cache[fp] = iv.merge(used_lookup(fp)) if opts.avoid_used else []
        return used_cache[fp]
    seen_by_fp: dict[str, list] = {}
    for fp, a, b in (session_seen or []):
        seen_by_fp.setdefault(fp, []).append((a, b))

    def expand_free(blocked_fn, mark_reused=False) -> list[Cand]:
        res: list[Cand] = []
        for c in cands:
            if c.pinned:
                res.append(c)
                continue
            for a, b in _free_parts(c, blocked_fn(c.fp), opts.tolerance, lo_len * 0.8):
                if iv.is_reused((a, b), blocked_fn(c.fp), opts.tolerance, opts.overlap_ratio) and blocked_fn(c.fp):
                    continue
                w0, w1 = _window(c, a, b, hi_len)
                nc = Cand(**{**c.__dict__, "start": w0, "end": w1, "reused": mark_reused})
                if (a, b) != (c.start, c.end):                       # recorte de sobra: o pico precisa estar dentro, senão perde força
                    if not (w0 <= c.peak_t <= w1):
                        nc.score *= 0.85
                res.append(nc)
        return res

    hard_seen = opts.mode == "new_parts" and opts.avoid_session_repeats
    def blocked_hard(fp): return iv.merge(used(fp) + (seen_by_fp.get(fp, []) if hard_seen else []))
    def blocked_hist(fp): return used(fp)

    pool = expand_free(blocked_hard)
    active_blocked = blocked_hard
    total_possible = _union_seconds(pool)
    if hard_seen and total_possible < opts.target_seconds * 0.85:          # sem material novo nem na sessão: volta só ao histórico
        pool = expand_free(blocked_hist)
        active_blocked = blocked_hist
        plan.notes.append("Já mostrei quase tudo o que é inédito nas montagens anteriores; reaproveitei partes que você viu mas ainda não exportou.")
    plan.available_seconds = _union_seconds(pool)
    everything = expand_free(lambda fp: [])
    plan.history_blocked_seconds = max(0.0, _union_seconds(everything) - _union_seconds(expand_free(blocked_hist)))

    fixed = list(pinned or [])
    chosen = _select(pool, fixed, opts, weights, ideal, lo_len, hi_len, rnd, session_seen=seen_by_fp, plan=plan)
    short = opts.target_seconds - _total(chosen, fixed)

    if short > opts.target_seconds * 0.10:                                  # faltou inédito
        reuse_pool = [c for c in everything if not any(_ovl(c, x) > 0.2 for x in chosen) and c not in pool]
        extra = _union_seconds(reuse_pool)
        plan.reuse_extra_seconds = extra
        if opts.allow_reuse and reuse_pool:
            for c in reuse_pool:
                c.reused = True
            more = _select(reuse_pool, [], MontageOptions(**{**opts.__dict__, "target_seconds": short}), weights, ideal, lo_len, hi_len, rnd, plan=None,
                           existing=chosen)
            chosen += more
            plan.notes.append("Reutilização liberada por você: completei com partes já usadas em vídeos exportados (marcadas na lista).")
        elif opts.avoid_used or hard_seen:
            plan.needs_decision = True
            plan.notes.append(f"Só há {_fmt(_total(chosen, fixed))} de partes inéditas; você pediu {_fmt(opts.target_seconds)}.")

    segs = _to_segments(chosen, fixed, media, boundary_fn, opts, active_blocked)
    segs = _order(segs, opts, media_order or list(media))
    segs = _fit(segs, opts, lo_len)
    plan.segments = segs
    plan.total_seconds = round(sum(s.duration for s in segs), 3)
    return plan


# --------------------------------------------------------------------------- seleção (utilidade + diversidade)
def _total(chosen: list[Cand], fixed: list[PlannedSegment]) -> float:
    return sum(c.dur for c in chosen) + sum(s.duration for s in fixed)


def _union_seconds(cands: list[Cand]) -> float:
    by: dict[tuple, list] = {}
    for c in cands:
        by.setdefault((c.media_id,), []).append((c.start, c.end))
    return sum(iv.total_length(iv.merge(v)) for v in by.values())


def _ovl(a: Cand, b: Cand) -> float:
    if a.media_id != b.media_id:
        return 0.0
    ov = min(a.end, b.end) - max(a.start, b.start)
    return ov / max(1e-6, min(a.dur, b.dur)) if ov > 0 else 0.0


def _select(pool: list[Cand], fixed: list[PlannedSegment], opts: MontageOptions, weights: dict, ideal: float, lo_len: float,
            hi_len: float, rnd: random.Random, session_seen: dict | None = None, plan: MontagePlan | None = None,
            existing: list[Cand] | None = None) -> list[Cand]:
    chosen: list[Cand] = []
    taken = list(existing or [])
    budget = opts.target_seconds - sum(s.duration for s in fixed) - sum(c.dur for c in taken)
    # pinned primeiro (o usuário quer estes)
    for c in sorted([c for c in pool if c.pinned], key=lambda c: -c.score):
        if budget < lo_len * 0.5:
            break
        if any(_ovl(c, x) > 0.1 for x in chosen + taken):
            continue
        chosen.append(c)
        budget -= c.dur
    rest = [c for c in pool if not c.pinned]
    media_len = {c.media_id: max(c.media_dur, 1.0) for c in pool}
    cat_time: dict[str, float] = {}
    for c in chosen:
        cat_time[c.group] = cat_time.get(c.group, 0.0) + c.dur
    zone_count: dict[tuple, int] = {}
    zone_of = lambda c: (c.media_id, int(((c.start + c.end) / 2) / max(60.0, media_len[c.media_id] / 12)))
    for c in chosen + taken:
        zone_count[zone_of(c)] = zone_count.get(zone_of(c), 0) + 1
    noise = {id(c): 1.0 + rnd.gauss(0, 0.07) for c in rest}
    for c in rest:                                         # um pouco mais de variação nas gerações "novas"
        if opts.mode == "new_parts":
            noise[id(c)] *= 1.0 + rnd.uniform(0, 0.08)
    while budget >= lo_len * 0.8 and rest:
        total_so_far = max(1.0, opts.target_seconds - budget)
        best, best_u = None, -1.0
        for c in rest:
            if any(_ovl(c, x) > 0.05 for x in chosen + taken):
                continue
            w = weights.get(c.group, 0.5)
            u = (c.score / 100.0) * w * noise[id(c)]
            share = cat_time.get(c.group, 0.0) / total_so_far
            if share > 0.5 and c.group != "acao" or share > 0.75:                 # nenhuma categoria domina
                u *= 1.0 - min(0.5, (share - 0.45))
            u /= 1.0 + 0.30 * zone_count.get(zone_of(c), 0)                       # espalha pelo vídeo inteiro
            near_same = sum(1 for x in chosen if x.media_id == c.media_id and x.category == c.category and abs((x.start + x.end) / 2 - (c.start + c.end) / 2) < 25)
            u *= 0.8 ** near_same                                                 # não repetir o mesmo tipo de acontecimento colado
            if c.dur < lo_len * 0.9:
                u *= 0.8
            if session_seen and iv.is_reused((c.start, c.end), session_seen.get(c.fp, []), 0.5, 0.3):
                u *= 0.55                                                         # já foi mostrado: só se não houver coisa melhor
            if u > best_u:
                best, best_u = c, u
        if best is None:
            break
        rest.remove(best)
        c = best
        if c.dur > budget + 0.12 * opts.target_seconds * 0.1 + 1.0:               # não cabe inteiro: encurta em torno do miolo
            a, b = _window(c, c.start, c.end, max(lo_len, budget))
            c = Cand(**{**c.__dict__, "start": a, "end": b})
        if c.dur < lo_len * 0.8:
            continue
        chosen.append(c)
        budget -= c.dur
        cat_time[c.group] = cat_time.get(c.group, 0.0) + c.dur
        zone_count[zone_of(c)] = zone_count.get(zone_of(c), 0) + 1
    return chosen


# --------------------------------------------------------------------------- segmentos, ordem e duração
def _to_segments(chosen: list[Cand], fixed: list[PlannedSegment], media: dict[str, MediaRef], boundary_fn, opts: MontageOptions,
                 blocked_fn=None) -> list[PlannedSegment]:
    out: list[PlannedSegment] = list(fixed)
    for c in chosen:
        a, b = c.start, c.end
        if boundary_fn:
            a, b = boundary_fn(c.media_id, a, b)
        mr = media[c.media_id]
        a, b = max(0.0, a), min(mr.duration, b)
        if blocked_fn and not c.reused and not c.pinned:
            # o refinamento (não cortar palavra/ação) NUNCA pode invadir o que o histórico (ou a sessão) já bloqueou:
            # limita à parte livre que contém o candidato
            parts = iv.free_parts((0.0, mr.duration), blocked_fn(c.fp), opts.tolerance)
            home = next((p for p in parts if p[0] - 1e-6 <= c.start and c.end <= p[1] + 1e-6), None)
            if home:
                a, b = max(a, home[0]), min(b, home[1])
            else:
                a, b = c.start, c.end
        if b - a < 0.5:
            continue
        out.append(PlannedSegment(c.media_id, c.fp, round(a, 3), round(b, 3), c.moment_id, round(c.score, 1), c.category, c.reason,
                                  c.clip_id, c.reused))
    return _no_overlap(_merge_close(out))


def _no_overlap(segs: list[PlannedSegment]) -> list[PlannedSegment]:
    """Depois dos ajustes de corte, dois segmentos do mesmo vídeo nunca podem se sobrepor."""
    segs = sorted(segs, key=lambda s: (s.media_id, s.src_start))
    out: list[PlannedSegment] = []
    for s in segs:
        p = out[-1] if out else None
        if p and p.media_id == s.media_id and s.src_start < p.src_end - 1e-6:
            if s.pinned_clip_id or (not p.pinned_clip_id and s.score > p.score and s.src_end - p.src_end >= 0.5 and False):
                out.append(s)
                continue
            if s.src_end - p.src_end >= 0.5 and not p.pinned_clip_id and not s.pinned_clip_id:
                s.src_start = p.src_end
                out.append(s)
            continue
        out.append(s)
    return out


def _merge_close(segs: list[PlannedSegment], gap: float = 1.5) -> list[PlannedSegment]:
    """Cortes do MESMO vídeo separados por menos de ~1,5 s viram um só (evita pulinho que parece defeito)."""
    segs = sorted(segs, key=lambda s: (s.media_id, s.src_start))
    out: list[PlannedSegment] = []
    for s in segs:
        p = out[-1] if out else None
        if p and p.media_id == s.media_id and 0 <= s.src_start - p.src_end <= gap and not p.pinned_clip_id and not s.pinned_clip_id:
            p.src_end = max(p.src_end, s.src_end)
            if s.score > p.score:
                p.score, p.category, p.reason, p.moment_id = s.score, s.category, s.reason, s.moment_id
            p.reused = p.reused or s.reused
        else:
            out.append(s)
    return out


def _order(segs: list[PlannedSegment], opts: MontageOptions, media_order: list[str]) -> list[PlannedSegment]:
    rank = {m: i for i, m in enumerate(media_order)}
    chrono = sorted(segs, key=lambda s: (rank.get(s.media_id, 999), s.src_start))
    if opts.order != "rhythm" or len(chrono) < 4:
        return chrono
    by_score = sorted(chrono, key=lambda s: -s.score)
    hook, finale = by_score[0], by_score[1]
    mid = [s for s in chrono if s is not hook and s is not finale]
    for i in range(2, len(mid)):                       # evita 3 do mesmo tipo seguidos
        if mid[i].category == mid[i - 1].category == mid[i - 2].category:
            for j in range(i + 1, len(mid)):
                if mid[j].category != mid[i].category:
                    mid[i], mid[j] = mid[j], mid[i]
                    break
    return [hook] + mid + [finale]


def _fit(segs: list[PlannedSegment], opts: MontageOptions, lo_len: float) -> list[PlannedSegment]:
    """Respeita a duração pedida com inteligência: primeiro aparar as margens dos menos importantes, só depois remover."""
    tgt = opts.target_seconds
    total = sum(s.duration for s in segs)
    guard = 0
    while total > tgt * 1.04 and guard < 200:
        guard += 1
        trimmable = [s for s in segs if not s.pinned_clip_id and s.duration > lo_len + 0.8]
        if trimmable:
            s = min(trimmable, key=lambda s: s.score / max(s.duration, 1.0))
            cut = min((s.duration - lo_len) * 0.5, total - tgt, 3.0)
            s.src_start += cut * 0.4
            s.src_end -= cut * 0.6
            total -= cut
            continue
        droppable = [s for s in segs if not s.pinned_clip_id]
        if not droppable:
            break
        d = min(droppable, key=lambda s: s.score)
        segs.remove(d)
        total -= d.duration
    return segs


def _fmt(s: float) -> str:
    m, sec = divmod(int(round(s)), 60)
    return f"{m} min {sec:02d} s" if m else f"{sec} s"


def format_duration(s: float) -> str:
    return _fmt(s)

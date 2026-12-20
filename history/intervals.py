"""Aritmética de intervalos usada para decidir se um trecho já foi usado (sem depender de banco ou de Qt)."""
from __future__ import annotations

from typing import Iterable, Sequence

Interval = tuple[float, float]


def merge(intervals: Iterable[Interval], gap: float = 0.0) -> list[Interval]:
    """Une intervalos que se tocam/sobrepõem (ou ficam a menos de `gap` segundos um do outro)."""
    out: list[list[float]] = []
    for a, b in sorted((float(a), float(b)) for a, b in intervals if b > a):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def expand(intervals: Iterable[Interval], tol: float) -> list[Interval]:
    return merge(((a - tol, b + tol) for a, b in intervals))


def overlap_seconds(a: Interval, b: Interval) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def covered_seconds(span: Interval, merged: Sequence[Interval]) -> float:
    """Quanto de `span` está coberto pela união de `merged` (que precisa estar mesclado)."""
    return sum(overlap_seconds(span, m) for m in merged)


def is_reused(span: Interval, used: Sequence[Interval], tolerance: float = 1.0, ratio: float = 0.2) -> bool:
    """Um trecho conta como JÁ USADO se, depois de alargar o que foi usado em `tolerance` segundos para cada lado
    (anti-"deslocar o corte alguns segundos"), cobrir pelo menos `ratio` da duração do trecho, ou se o seu centro
    cair dentro de algo usado."""
    if not used:
        return False
    dur = max(1e-6, span[1] - span[0])
    wide = expand(used, tolerance)
    mid = (span[0] + span[1]) / 2
    if any(a <= mid <= b for a, b in wide):
        return True
    return covered_seconds(span, wide) / dur >= ratio


def free_parts(total: Interval, used: Sequence[Interval], tolerance: float = 1.0) -> list[Interval]:
    """Partes de `total` que NÃO foram usadas (considerando a tolerância)."""
    wide = expand(used, tolerance)
    out, cur = [], total[0]
    for a, b in wide:
        if b <= total[0] or a >= total[1]:
            continue
        if a > cur:
            out.append((cur, min(a, total[1])))
        cur = max(cur, b)
    if cur < total[1]:
        out.append((cur, total[1]))
    return [(a, b) for a, b in out if b - a > 1e-6]


def total_length(intervals: Iterable[Interval]) -> float:
    return sum(b - a for a, b in intervals)

"""Aplica um MontagePlan na timeline: tudo em UMA transação (um Ctrl+Z desfaz a geração inteira)."""
from __future__ import annotations

from editor.model import Clip, MontageMeta, Project, new_id
from editor.ops import Editor
from history.store import UsedSegment

MAX_SEEN = 600


def apply_plan(project: Project, editor: Editor, plan, label: str = "Gerar montagem com IA") -> list[str]:
    """Substitui os clipes da IA que o usuário NÃO fixou; mantém os fixados; guarda o que foi mostrado em `montage.seen`."""
    p = project
    with p.transaction(label):
        old_ai = [c for c in p.clips_on("V1") if c.origin == "ai" and not c.pinned and c.kind == "video"]
        seen = [list(x) for x in p.montage.seen]
        for c in old_ai:                                   # o que saiu da timeline foi "visto": novas partes evita repetir
            m = p.media.get(c.media_id or "")
            if m:
                seen.append([m.fingerprint, round(c.src_in, 3), round(c.src_out, 3)])
        for c in old_ai:
            p.remove_clip(c.id)
        for cid in getattr(plan, "dropped_clip_ids", []):          # fixados que já saíram em vídeo exportado (regra "partes inéditas")
            if cid in p.clips and p.clips[cid].track_id == "V1":
                m = p.media.get(p.clips[cid].media_id or "")
                if m:
                    seen.append([m.fingerprint, round(p.clips[cid].src_in, 3), round(p.clips[cid].src_out, 3)])
                p.remove_clip(cid)
        order: list[str] = []
        for seg in plan.segments:
            if seg.pinned_clip_id and seg.pinned_clip_id in p.clips:
                order.append(seg.pinned_clip_id)
                continue
            m = p.media[seg.media_id]
            fps = m.fps or 30.0
            src_in = round(seg.src_start * fps) / fps
            dur = p.settings.floor_snap(min(seg.src_end, m.duration) - src_in)
            if dur < editor.min_dur():
                continue
            c = Clip(id=new_id("c"), track_id="V1", kind="video", media_id=seg.media_id, start=0.0, duration=dur, src_in=src_in,
                     origin="ai", pinned=False, moment_id=seg.moment_id, label=f"{seg.category} · {seg.score:.0f}")
            c.muted = not m.has_audio
            p.add_clip(c)
            order.append(c.id)
        editor.compact("V1", order)
        meta = MontageMeta.from_dict(p.montage.to_dict())
        meta.generation += 1
        meta.current_id = new_id("mt")
        meta.params = {k: v for k, v in plan.options.items() if isinstance(v, (int, float, str, bool))}
        meta.seen = _compact_seen(seen)[-MAX_SEEN:]
        meta.last_summary = {"segments": len(order), "seconds": round(plan.total_seconds, 2), "mode": plan.mode,
                             "needs_decision": plan.needs_decision, "notes": list(plan.notes)}
        p.set_meta(montage=meta)
    return order


def _compact_seen(seen: list) -> list:
    from history import intervals as iv
    by: dict[str, list] = {}
    for fp, a, b in seen:
        by.setdefault(fp, []).append((a, b))
    return [[fp, a, b] for fp, lst in by.items() for a, b in iv.merge(lst, gap=0.3)]


def pinned_segments(project: Project) -> list:
    """Clipes fixados na V1 viram âncoras do planejador (seu tempo conta na duração e eles nunca são trocados)."""
    from ai.montage import PlannedSegment
    out = []
    for c in project.clips_on("V1"):
        if c.kind == "video" and c.pinned:
            m = project.media.get(c.media_id or "")
            if m:
                out.append(PlannedSegment(c.media_id, m.fingerprint, c.src_in, c.src_out, c.moment_id or "", 100.0, "fixado", "Trecho fixado por você", c.id))
    return out


def split_pinned(project: Project, used_lookup, tolerance: float = 1.0, ratio: float = 0.2) -> tuple[list, list[str]]:
    """(âncoras que ficam, ids dos clipes liberados). Um clipe fixado cujo trecho JÁ FOI EXPORTADO não entra num vídeo de
    partes inéditas: é liberado (e o usuário é avisado)."""
    from history import intervals as iv
    keep, drop = [], []
    for seg in pinned_segments(project):
        used = iv.merge(used_lookup(seg.fingerprint))
        if used and iv.is_reused((seg.src_start, seg.src_end), used, tolerance, ratio):
            drop.append(seg.pinned_clip_id)
        else:
            keep.append(seg)
    return keep, drop


def used_segments_for_history(project: Project) -> list[UsedSegment]:
    """Intervalos REAIS que vão para o arquivo exportado (clipes de vídeo da faixa principal, e extras vindos da análise)."""
    out: list[UsedSegment] = []
    for c in sorted(project.clips.values(), key=lambda c: c.start):
        if c.kind != "video":
            continue
        tr = project.tracks.get(c.track_id)
        if not tr or tr.hidden:
            continue
        if c.track_id != "V1" and not c.moment_id:
            continue
        m = project.media.get(c.media_id or "")
        if not m:
            continue
        out.append(UsedSegment(m.fingerprint, round(c.src_in, 3), round(c.src_out, 3), c.moment_id or "", round(c.start, 3), m.name, m.path, m.duration))
    return out

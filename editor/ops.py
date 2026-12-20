"""OPERAÇÕES DE EDIÇÃO — toda ação do usuário (mouse, teclado, painéis ou IA) passa por aqui.

Cada operação é UMA transação (um passo de desfazer) e deixa o projeto consistente: sem duração negativa,
sem corte fora do arquivo original, sem sobreposição na mesma faixa, tudo na grade de quadros.
A faixa V1 é "magnética" (como no CapCut): sem buracos; mover/aparar/excluir fecham o espaço.
"""
from __future__ import annotations

import math
from typing import Iterable

from editor.model import EPS, Clip, MediaRef, Project, Transform, new_id

IMAGE_DEFAULT_S = 5.0
TEXT_DEFAULT_S = 4.0
MIN_SPEED, MAX_SPEED = 0.25, 4.0


class EditError(Exception):
    """Operação recusada (mensagem pronta para mostrar ao usuário)."""


def _overlap(a0: float, a1: float, b0: float, b1: float) -> bool:
    return a0 < b1 - 1e-6 and b0 < a1 - 1e-6


class Editor:
    def __init__(self, project: Project, music_default_db: float = -12.0) -> None:
        self.p = project
        self.music_default_db = music_default_db

    # ------------------------------------------------------------------ utilidades
    @property
    def fd(self) -> float:
        return self.p.settings.frame_dur

    def snap(self, t: float) -> float:
        return self.p.settings.snap(t)

    def min_dur(self) -> float:
        return max(self.fd, self.p.settings.ceil_snap(0.1))

    def max_duration(self, clip: Clip, src_in: float | None = None, speed: float | None = None) -> float:
        """Maior duração possível na montagem sem passar do fim do arquivo original."""
        if clip.kind not in ("video", "audio"):
            return 1e9
        m = self.p.media.get(clip.media_id or "")
        if not m:
            return clip.duration
        si = clip.src_in if src_in is None else src_in
        sp = clip.speed if speed is None else speed
        return max(self.fd, self.p.settings.floor_snap(max(0.0, m.duration - si) / sp))

    def track_ok(self, clip_kind: str, track_id: str) -> bool:
        t = self.p.tracks.get(track_id)
        if not t:
            return False
        if clip_kind == "audio":
            return t.kind == "audio"
        return t.kind == "video"

    def _others(self, track_id: str, ignore: Iterable[str] = ()) -> list[Clip]:
        ig = set(ignore)
        return [c for c in self.p.clips_on(track_id) if c.id not in ig]

    def free_start(self, track_id: str, desired: float, duration: float, ignore: Iterable[str] = ()) -> float:
        """Posição livre MAIS PRÓXIMA de `desired` onde o clipe cabe sem tocar em outro da mesma faixa."""
        desired = max(0.0, self.snap(desired))
        others = self._others(track_id, ignore)
        cands = [desired] + [c.end for c in others] + [max(0.0, c.start - duration) for c in others] + [0.0]
        best, best_d = None, 1e18
        for s in cands:
            s = self.snap(s)
            if s < -EPS:
                continue
            if any(_overlap(s, s + duration, o.start, o.end) for o in others):
                continue
            d = abs(s - desired)
            if d < best_d - 1e-9:
                best, best_d = s, d
        if best is None:                                   # impossível por construção, mas nunca devolvemos None
            best = self.snap(max((o.end for o in others), default=0.0))
        return best

    def compact(self, track_id: str, order: list[str] | None = None) -> None:
        """Faixa magnética: sem buracos, a partir do 0, na ordem atual (ou na ordem dada)."""
        cl = self.p.clips_on(track_id)
        if order:
            by = {c.id: c for c in cl}
            cl = [by[i] for i in order if i in by] + [c for c in cl if c.id not in order]
        t = 0.0
        for c in cl:
            if abs(c.start - t) > 1e-9:
                self.p.update_clip(c.id, start=self.snap(t))
            t += c.duration

    def _is_magnetic(self, track_id: str) -> bool:
        t = self.p.tracks.get(track_id)
        return bool(t and t.magnetic)

    def _pin(self, clip_id: str) -> None:
        c = self.p.clips[clip_id]
        if not c.pinned:
            self.p.update_clip(clip_id, pinned=True)

    # ------------------------------------------------------------------ inserir
    def add_media_clip(self, media_id: str, track_id: str, start: float, *, src_in: float = 0.0,
                       duration: float | None = None, origin: str = "manual", pinned: bool | None = None,
                       moment_id: str | None = None, label: str = "", role: str | None = None,
                       label_undo: str = "Inserir mídia") -> Clip:
        m = self.p.media[media_id]
        tr = self.p.tracks[track_id]
        if tr.locked:
            raise EditError(f"A faixa {tr.name} está bloqueada.")
        if tr.kind == "audio":
            if not m.has_audio:
                raise EditError(f"“{m.name}” não tem áudio.")
            kind = "audio"
        else:
            if m.kind == "audio":
                raise EditError("Áudios só podem ir nas faixas de áudio (A1, A2, A3).")
            kind = "video" if m.kind == "video" else "image"
        if kind == "image":
            dur = duration if duration is not None else IMAGE_DEFAULT_S
            src = 0.0
        else:
            fps = m.fps if (m.fps and kind == "video") else 0
            src = round(max(0.0, src_in) * fps) / fps if fps else max(0.0, src_in)
            avail = max(0.0, m.duration - src)
            dur = duration if duration is not None else avail
            dur = min(dur, avail)
        dur = max(self.min_dur(), self.p.settings.floor_snap(dur)) if kind != "image" else max(self.min_dur(), self.snap(dur))
        c = Clip(id=new_id("c"), track_id=track_id, kind=kind, media_id=media_id, duration=dur, src_in=src,
                 origin=origin, moment_id=moment_id, label=label or m.name,
                 pinned=(origin == "manual") if pinned is None else pinned)
        c.audio_role = role or {"music": "music", "sfx": "sfx"}.get(tr.role, "original")
        if kind == "audio" and c.audio_role == "music":
            c.volume_db = self.music_default_db
        if kind == "video" and not m.has_audio:
            c.muted = True
        with self.p.transaction(label_undo):
            if tr.magnetic:
                self._insert_magnetic(c, start)
            else:
                c.start = self.free_start(track_id, start, c.duration)
                self.p.add_clip(c)
        return self.p.clips[c.id]

    def _insert_magnetic(self, c: Clip, desired_start: float, after_id: str | None = None) -> None:
        others = self._others(c.track_id)
        if after_id and any(o.id == after_id for o in others):
            idx = [o.id for o in others].index(after_id) + 1
        else:
            center = desired_start + c.duration / 2
            idx = sum(1 for o in others if o.start + o.duration / 2 < center)
        order = [o.id for o in others[:idx]] + [c.id] + [o.id for o in others[idx:]]
        c.start = self.snap(sum(o.duration for o in others[:idx]))
        self.p.add_clip(c)
        self.compact(c.track_id, order)

    def add_text_clip(self, track_id: str, start: float, content: str = "Texto", duration: float = TEXT_DEFAULT_S,
                      **style) -> Clip:
        tr = self.p.tracks[track_id]
        if tr.kind != "video" or tr.locked:
            raise EditError("Textos vão nas faixas de vídeo/overlay desbloqueadas.")
        spec = {"content": content, "font": "Inter", "size": 0.085, "color": "#FFFFFF", "bg": "", "bold": True,
                "align": "center", "outline": True}
        spec.update(style)
        c = Clip(id=new_id("c"), track_id=track_id, kind="text", duration=max(self.min_dur(), self.snap(duration)),
                 label=content[:24], text=spec, pinned=True)
        c.transform.y = 0.32
        with self.p.transaction("Inserir texto"):
            if tr.magnetic:
                self._insert_magnetic(c, start)
            else:
                c.start = self.free_start(track_id, start, c.duration)
                self.p.add_clip(c)
        return self.p.clips[c.id]

    # ------------------------------------------------------------------ mover
    def move_clips(self, ids: list[str], new_start: float, new_track: str | None = None,
                   merge_key: str | None = None, label: str = "Mover clipe") -> list[str]:
        """Move um ou mais clipes. `new_start` é onde o PRIMEIRO (mais à esquerda) deve ficar.
        Em grupo o movimento é rígido (todos andam o mesmo tempo) e para ao encostar em obstáculos."""
        ids = [i for i in ids if i in self.p.clips]
        if not ids:
            return []
        clips = sorted((self.p.clips[i] for i in ids), key=lambda c: (c.start, c.id))
        for c in clips:
            if self.p.tracks[c.track_id].locked:
                raise EditError("Há clipes em faixa bloqueada.")
        with self.p.transaction(label, merge_key):
            if len(clips) == 1:
                self._move_single(clips[0], new_start, new_track)
            else:
                self._move_group(clips, new_start)
            for c in clips:
                if c.id in self.p.clips and c.origin == "ai":
                    self._pin(c.id)
        return [c.id for c in clips if c.id in self.p.clips]

    def _move_single(self, c: Clip, new_start: float, new_track: str | None) -> None:
        target = new_track or c.track_id
        if not self.track_ok(c.kind, target):
            target = c.track_id
        if self.p.tracks[target].locked:
            target = c.track_id
        src_track = c.track_id
        if self._is_magnetic(target):
            others = [o for o in self._others(target, [c.id])]
            center = new_start + c.duration / 2
            idx = sum(1 for o in others if o.start + o.duration / 2 < center)
            order = [o.id for o in others[:idx]] + [c.id] + [o.id for o in others[idx:]]
            self.p.update_clip(c.id, track_id=target)
            self.compact(target, order)
        else:
            s = self.free_start(target, new_start, c.duration, ignore=[c.id])
            self.p.update_clip(c.id, track_id=target, start=s)
        if src_track != target and self._is_magnetic(src_track):
            self.compact(src_track)

    def _move_group(self, clips: list[Clip], new_start: float) -> None:
        dt = self.snap(new_start) - clips[0].start
        ids = {c.id for c in clips}
        dt = max(dt, -min(c.start for c in clips))
        magnetic = {c.track_id for c in clips if self._is_magnetic(c.track_id)}
        if magnetic:                                       # grupo que inclui a faixa principal: reordena em bloco
            for tid in magnetic:
                grp = [c for c in clips if c.track_id == tid]
                others = self._others(tid, ids)
                center = grp[0].start + dt + sum(c.duration for c in grp) / 2
                idx = sum(1 for o in others if o.start + o.duration / 2 < center)
                order = [o.id for o in others[:idx]] + [g.id for g in grp] + [o.id for o in others[idx:]]
                self.compact(tid, order)
            clips = [c for c in clips if c.track_id not in magnetic]
            if not clips:
                return
        # faixas livres: limita dt para não atravessar/encostar em clipes não selecionados
        lo, hi = -1e9, 1e9
        for c in clips:
            for o in self._others(c.track_id, ids):
                if o.end <= c.start + EPS:
                    lo = max(lo, o.end - c.start)
                elif o.start >= c.end - EPS:
                    hi = min(hi, o.start - c.end)
        dt = min(max(dt, lo), hi) if lo <= hi else 0.0
        dt = self.snap(dt)
        for c in clips:
            self.p.update_clip(c.id, start=self.snap(c.start + dt))

    # ------------------------------------------------------------------ aparar
    def trim_clip(self, clip_id: str, edge: str, new_time: float, merge_key: str | None = None,
                  label: str = "Ajustar clipe") -> Clip:
        """edge='left': move a entrada; edge='right': move a saída. `new_time` é tempo da MONTAGEM."""
        c = self.p.clips[clip_id]
        tr = self.p.tracks[c.track_id]
        if tr.locked:
            raise EditError(f"A faixa {tr.name} está bloqueada.")
        mn = self.min_dur()
        t = self.snap(new_time)
        mag = tr.magnetic
        others = self._others(c.track_id, [c.id])
        with self.p.transaction(label, merge_key):
            if edge == "left":
                end = c.end
                if mag:
                    # trilha magnética: a entrada não "anda"; cortar encurta e o resto corre; puxar para trás
                    # estende usando o que sobrou do arquivo original (como o ripple trim do CapCut)
                    delta = t - c.start
                    if c.kind in ("video", "audio"):
                        delta = max(delta, -c.src_in / c.speed)
                    else:
                        delta = max(delta, -3600.0)
                    delta = self.snap(min(delta, c.duration - mn))
                    new_in = c.src_in + delta * c.speed if c.kind in ("video", "audio") else 0.0
                    self.p.update_clip(c.id, duration=self.snap(c.duration - delta), src_in=max(0.0, new_in))
                    self.compact(c.track_id)
                else:
                    lo = max((o.end for o in others if o.end <= c.start + EPS), default=0.0)
                    if c.kind in ("video", "audio"):                   # não dá para ir antes do início do arquivo
                        lo = max(lo, c.start - c.src_in / c.speed)
                    t = min(max(t, lo), end - mn)
                    delta = t - c.start
                    new_in = c.src_in + delta * c.speed if c.kind in ("video", "audio") else 0.0
                    self.p.update_clip(c.id, start=t, duration=self.snap(end - t), src_in=max(0.0, new_in))
            else:
                hi = 1e9
                if not mag:
                    nxt = min((o.start for o in others if o.start >= c.end - EPS), default=1e9)
                    hi = nxt
                hi = min(hi, c.start + self.max_duration(c))
                t = max(min(t, hi), c.start + mn)
                self.p.update_clip(c.id, duration=self.snap(t - c.start))
                if mag:
                    self.compact(c.track_id)
            self._fix_fades(c.id)
            if self.p.clips[c.id].origin == "ai":
                self._pin(c.id)
        return self.p.clips[c.id]

    def _fix_fades(self, clip_id: str) -> None:
        c = self.p.clips[clip_id]
        fi, fo = min(c.fade_in, c.duration), min(c.fade_out, c.duration)
        if fi + fo > c.duration:
            scale = c.duration / (fi + fo)
            fi, fo = fi * scale, fo * scale
        if abs(fi - c.fade_in) > 1e-9 or abs(fo - c.fade_out) > 1e-9:
            self.p.update_clip(clip_id, fade_in=fi, fade_out=fo)

    # ------------------------------------------------------------------ dividir
    def split_at(self, t: float, clip_ids: Iterable[str] | None = None) -> list[str]:
        """Divide no tempo `t`. Sem `clip_ids`: todos os clipes sob o cursor em faixas desbloqueadas."""
        t = self.snap(t)
        mn = self.min_dur()
        if clip_ids is None:
            targets = [c for c in self.p.clips.values() if c.start + EPS < t < c.end - EPS
                       and not self.p.tracks[c.track_id].locked]
        else:
            targets = [self.p.clips[i] for i in clip_ids if i in self.p.clips and self.p.clips[i].start + EPS < t < self.p.clips[i].end - EPS]
        targets = [c for c in targets if t - c.start >= mn - EPS and c.end - t >= mn - EPS]
        if not targets:
            return []
        new_ids: list[str] = []
        with self.p.transaction("Dividir clipe"):
            for c in targets:
                left_dur = self.snap(t - c.start)
                right_dur = self.snap(c.end - t)
                r = Clip(id=new_id("c"), track_id=c.track_id, kind=c.kind, media_id=c.media_id,
                         start=t, duration=right_dur,
                         src_in=(c.src_in + left_dur * c.speed) if c.kind in ("video", "audio") else 0.0,
                         speed=c.speed, volume_db=c.volume_db, muted=c.muted, fade_in=0.0, fade_out=c.fade_out,
                         transform=Transform.from_dict(c.transform.to_dict()), audio_role=c.audio_role,
                         origin=c.origin, pinned=True, moment_id=c.moment_id, label=c.label,
                         text=dict(c.text) if c.text else None, link_id=c.link_id)
                self.p.update_clip(c.id, duration=left_dur, fade_out=0.0, pinned=True)
                self.p.add_clip(r)
                self._fix_fades(c.id)
                self._fix_fades(r.id)
                new_ids.append(r.id)
        return new_ids

    # ------------------------------------------------------------------ excluir / duplicar
    def delete_clips(self, ids: Iterable[str], label: str = "Excluir clipe") -> list[str]:
        ids = [i for i in ids if i in self.p.clips]
        if not ids:
            return []
        for i in ids:
            if self.p.tracks[self.p.clips[i].track_id].locked:
                raise EditError("Há clipes em faixa bloqueada.")
        tracks = {self.p.clips[i].track_id for i in ids}
        with self.p.transaction(label):
            for i in ids:
                self.p.remove_clip(i)
            for tid in tracks:
                if self._is_magnetic(tid):
                    self.compact(tid)
        return ids

    def duplicate_clips(self, ids: Iterable[str]) -> list[str]:
        ids = [i for i in ids if i in self.p.clips]
        if not ids:
            return []
        out: list[str] = []
        with self.p.transaction("Duplicar clipe"):
            for c in sorted((self.p.clips[i] for i in ids), key=lambda c: (c.track_id, c.start)):
                n = Clip.from_dict(c.to_dict())
                n.id = new_id("c")
                n.pinned, n.origin, n.moment_id = True, "manual", c.moment_id
                if self._is_magnetic(c.track_id):
                    self._insert_magnetic(n, c.end, after_id=c.id)
                else:
                    n.start = self.free_start(c.track_id, c.end, n.duration)
                    self.p.add_clip(n)
                out.append(n.id)
        return out

    # ------------------------------------------------------------------ propriedades
    def set_props(self, ids: Iterable[str], merge_key: str | None = None, label: str = "Alterar clipe", **f) -> None:
        ids = [i for i in ids if i in self.p.clips]
        if not ids:
            return
        with self.p.transaction(label, merge_key or f"props:{','.join(sorted(ids))}:{','.join(sorted(f))}"):
            for i in ids:
                c = self.p.clips[i]
                ch = dict(f)
                if "volume_db" in ch:
                    ch["volume_db"] = max(-60.0, min(12.0, float(ch["volume_db"])))
                if "fade_in" in ch or "fade_out" in ch:
                    fi = max(0.0, float(ch.get("fade_in", c.fade_in)))
                    fo = max(0.0, float(ch.get("fade_out", c.fade_out)))
                    if "fade_in" in ch and "fade_out" not in ch:
                        fi = min(fi, max(0.0, c.duration - fo))
                    elif "fade_out" in ch and "fade_in" not in ch:
                        fo = min(fo, max(0.0, c.duration - fi))
                    elif fi + fo > c.duration:
                        k = c.duration / (fi + fo)
                        fi, fo = fi * k, fo * k
                    ch["fade_in"], ch["fade_out"] = fi, fo
                if "speed" in ch:
                    self._set_speed(c, float(ch.pop("speed")))
                if "audio_role" in ch and ch["audio_role"] not in ("original", "music", "sfx", "voice"):
                    ch.pop("audio_role")
                if ch:
                    self.p.update_clip(i, **ch)

    def _set_speed(self, c: Clip, speed: float) -> None:
        if c.kind not in ("video", "audio"):
            return
        speed = max(MIN_SPEED, min(MAX_SPEED, speed))
        src_len = c.duration * c.speed
        dur = max(self.min_dur(), self.snap(src_len / speed))
        if not self._is_magnetic(c.track_id):
            nxt = min((o.start for o in self._others(c.track_id, [c.id]) if o.start >= c.end - EPS), default=1e9)
            dur = min(dur, self.snap(nxt - c.start))
        dur = max(self.min_dur(), dur)
        self.p.update_clip(c.id, speed=speed, duration=min(dur, self.max_duration(c, speed=speed)))
        self._fix_fades(c.id)
        if self._is_magnetic(c.track_id):
            self.compact(c.track_id)

    def set_transform(self, ids: Iterable[str], merge_key: str | None = None, **f) -> None:
        ids = [i for i in ids if i in self.p.clips]
        if not ids:
            return
        lim = {"opacity": (0.0, 1.0), "scale": (0.02, 8.0), "x": (-3.0, 3.0), "y": (-3.0, 3.0),
               "rotation": (-360.0, 360.0), "crop_l": (0.0, 0.9), "crop_t": (0.0, 0.9), "crop_r": (0.0, 0.9), "crop_b": (0.0, 0.9)}
        ch = {}
        for k, v in f.items():
            if k == "fit":
                if v in ("fit", "fill", "stretch"):
                    ch[k] = v
            elif k in lim:
                lo, hi = lim[k]
                ch[k] = max(lo, min(hi, float(v)))
        with self.p.transaction("Alterar posição/tamanho", merge_key or f"tf:{','.join(sorted(ids))}:{','.join(sorted(ch))}"):
            for i in ids:
                tr = self.p.clips[i].transform
                new = dict(ch)
                for a, b in (("crop_l", "crop_r"), ("crop_t", "crop_b")):          # nunca recortar tudo
                    if a in new or b in new:
                        va, vb = new.get(a, getattr(tr, a)), new.get(b, getattr(tr, b))
                        if va + vb > 0.95:
                            k = 0.95 / (va + vb)
                            new[a], new[b] = va * k, vb * k
                self.p.update_transform(i, **new)

    def set_track(self, track_id: str, **f) -> None:
        with self.p.transaction("Alterar faixa", f"track:{track_id}:{','.join(sorted(f))}"):
            self.p.update_track(track_id, **f)

    def separate_audio(self, clip_id: str) -> Clip | None:
        """Cria um clipe de áudio independente (na A1 ou na primeira faixa de áudio livre) e silencia o do vídeo."""
        c = self.p.clips[clip_id]
        m = self.p.media.get(c.media_id or "")
        if c.kind != "video" or not m or not m.has_audio:
            raise EditError("Este clipe não tem áudio para separar.")
        with self.p.transaction("Separar áudio"):
            tid = next((t.id for t in self.p.ordered_tracks() if t.kind == "audio" and not t.locked and
                        all(not _overlap(c.start, c.end, o.start, o.end) for o in self.p.clips_on(t.id))), None)
            if tid is None:
                tid = self.p.add_track("audio", role="sfx").id
            a = Clip(id=new_id("c"), track_id=tid, kind="audio", media_id=c.media_id, start=c.start, duration=c.duration,
                     src_in=c.src_in, speed=c.speed, volume_db=c.volume_db, fade_in=c.fade_in, fade_out=c.fade_out,
                     audio_role="original", origin=c.origin, pinned=True, label=f"Áudio de {c.label}", link_id=c.id)
            self.p.add_clip(a)
            self.p.update_clip(c.id, muted=True, link_id=a.id)
        return self.p.clips[a.id]

    def remove_gaps(self, track_id: str) -> None:
        with self.p.transaction("Remover espaços"):
            self.compact(track_id)

    # ------------------------------------------------------------------ consultas úteis para a interface
    def source_overlaps(self) -> dict[str, float]:
        """Clipes da faixa principal que repetem trecho do MESMO arquivo original (aviso, não bloqueio)."""
        out: dict[str, float] = {}
        main = [c for c in self.p.clips_on("V1") if c.kind == "video"]
        for i, a in enumerate(main):
            for b in main[i + 1:]:
                if a.media_id != b.media_id:
                    continue
                ov = min(a.src_out, b.src_out) - max(a.src_in, b.src_in)
                if ov > 0.25:
                    out[a.id] = max(out.get(a.id, 0), ov)
                    out[b.id] = max(out.get(b.id, 0), ov)
        return out

    def cut_points(self) -> list[float]:
        pts = {0.0}
        for c in self.p.clips.values():
            pts.add(round(c.start, 6))
            pts.add(round(c.end, 6))
        return sorted(pts)

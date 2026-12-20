"""MODELO CENTRAL DA EDIÇÃO — a única fonte da verdade.

A IA monta aqui, a timeline desenha daqui, a prévia compõe daqui e o exportador renderiza daqui.
Não existe cópia paralela da montagem em nenhum outro lugar.

Regras de projeto que evitam os defeitos da versão antiga:
  * Tempo da timeline e tempo do original são coisas diferentes e sempre explícitas:
        clip.start / clip.duration  -> posição e duração NA MONTAGEM (em segundos, sempre na grade de quadros)
        clip.src_in / clip.src_out  -> trecho do ARQUIVO ORIGINAL (src_out é derivado: src_in + duration*speed)
  * Toda alteração feita pelo usuário acontece dentro de uma transação (Project.transaction), que registra só
    o que mudou (antes/depois). Undo/redo restauram exatamente esse estado, sem copiar o projeto inteiro.
  * Project.validate() verifica as invariantes (sem duração negativa, sem corte fora do arquivo, sem
    sobreposição na mesma faixa...) e é usado nos testes aleatórios.
"""
from __future__ import annotations

import copy
import dataclasses
import math
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

EPS = 1e-6


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:10]


def _pick(cls, d: dict) -> dict:
    names = {f.name for f in dataclasses.fields(cls)}
    return {k: v for k, v in (d or {}).items() if k in names}


# ===================================================================== base de tempo
@dataclass
class ProjectSettings:
    width: int = 1920
    height: int = 1080
    fps_num: int = 60
    fps_den: int = 1
    sample_rate: int = 48000
    background: str = "#000000"

    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den

    @property
    def frame_dur(self) -> float:
        return self.fps_den / self.fps_num

    @property
    def fps_str(self) -> str:
        return f"{self.fps_num}/{self.fps_den}" if self.fps_den != 1 else str(self.fps_num)

    def frames(self, t: float) -> int:
        return int(round(t * self.fps_num / self.fps_den))

    def snap(self, t: float) -> float:
        """Arredonda para o quadro mais próximo (todo ponto de edição vive na grade de quadros)."""
        return self.frames(t) * self.fps_den / self.fps_num

    def floor_snap(self, t: float) -> float:
        return math.floor(t * self.fps_num / self.fps_den + 1e-9) * self.fps_den / self.fps_num

    def ceil_snap(self, t: float) -> float:
        return math.ceil(t * self.fps_num / self.fps_den - 1e-9) * self.fps_den / self.fps_num

    @staticmethod
    def fps_to_ratio(fps: float) -> tuple[int, int]:
        """Converte um fps real (29.97, 59.94...) para fração exata."""
        table = {23.976: (24000, 1001), 29.97: (30000, 1001), 59.94: (60000, 1001), 119.88: (120000, 1001)}
        for k, v in table.items():
            if abs(fps - k) < 0.02:
                return v
        r = round(fps)
        if abs(fps - r) < 0.02 and r > 0:
            return (int(r), 1)
        from fractions import Fraction
        fr = Fraction(fps).limit_denominator(1001)
        return (fr.numerator, fr.denominator)


# ===================================================================== mídia
@dataclass
class MediaRef:
    id: str
    path: str
    name: str = ""
    kind: str = "video"                # video | image | audio
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    audio_codec: str = ""
    pix_fmt: str = ""
    has_video: bool = False
    has_audio: bool = False
    sample_rate: int = 0
    channels: int = 0
    size_bytes: int = 0
    bitrate: int = 0
    rotation: int = 0
    fingerprint: str = ""
    proxy_path: str = ""
    thumb_path: str = ""
    folder: str = ""
    added: float = 0.0
    is_vfr: bool = False
    hdr: bool = False
    audio_role: str = "music"          # sugestão para áudios soltos: music | sfx | voice
    audio_offset: float = 0.0          # início do áudio menos início do vídeo no arquivo (s); corrige sincronia de gravações com offset

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "MediaRef":
        return cls(**_pick(cls, d))


# ===================================================================== clipes e trilhas
@dataclass
class Transform:
    x: float = 0.0            # deslocamento do centro (fração da LARGURA da tela)
    y: float = 0.0            # deslocamento do centro (fração da ALTURA da tela)
    scale: float = 1.0        # 1.0 = tamanho do modo de ajuste (fit/fill)
    rotation: float = 0.0     # graus, sentido horário
    opacity: float = 1.0
    crop_l: float = 0.0       # recorte (fração do quadro de origem)
    crop_t: float = 0.0
    crop_r: float = 0.0
    crop_b: float = 0.0
    fit: str = "fit"          # fit (barras) | fill (preenche e corta) | stretch (distorce)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Transform":
        return cls(**_pick(cls, d or {}))

    def is_identity(self) -> bool:
        return (abs(self.x) < 1e-9 and abs(self.y) < 1e-9 and abs(self.scale - 1) < 1e-9 and abs(self.rotation) < 1e-9
                and abs(self.opacity - 1) < 1e-9 and self.crop_l == self.crop_t == self.crop_r == self.crop_b == 0)


@dataclass
class Clip:
    id: str
    track_id: str
    kind: str                         # video | image | audio | text
    media_id: str | None = None
    start: float = 0.0                # posição na montagem (s)
    duration: float = 1.0             # duração na montagem (s)
    src_in: float = 0.0               # início no arquivo original (s)
    speed: float = 1.0
    volume_db: float = 0.0            # 0 dB = áudio original, sem alteração
    muted: bool = False
    fade_in: float = 0.0
    fade_out: float = 0.0
    transform: Transform = field(default_factory=Transform)
    audio_role: str = "original"      # original | music | sfx | voice  (ducking só age em music/sfx)
    origin: str = "manual"            # ai | manual
    pinned: bool = False              # escolhido/ajustado à mão: a próxima geração mantém
    moment_id: str | None = None
    label: str = ""
    text: dict | None = None
    link_id: str | None = None

    # -------- derivados
    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def src_out(self) -> float:
        return self.src_in + self.duration * self.speed

    @property
    def has_av_source(self) -> bool:
        return self.kind in ("video", "audio")

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Clip":
        d = dict(d)
        tr = Transform.from_dict(d.get("transform"))
        base = _pick(cls, d)
        base["transform"] = tr
        return cls(**base)


@dataclass
class Track:
    id: str
    kind: str                         # video | audio
    name: str = ""
    sub: str = ""
    role: str = "extra"               # main | extra | overlay | original | music | sfx
    height: int = 46
    locked: bool = False
    hidden: bool = False              # vídeo: não aparece na prévia/exportação
    muted: bool = False               # áudio: silencia a faixa
    solo: bool = False
    magnetic: bool = False            # faixa principal: sem buracos (como no CapCut)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Track":
        return cls(**_pick(cls, d))


def default_tracks(lane_height: int = 46) -> list[Track]:
    h = lane_height
    return [
        Track("V3", "video", "V3", "Overlay", "overlay", h),
        Track("V2", "video", "V2", "Vídeos Extras", "extra", h),
        Track("V1", "video", "V1", "Principal", "main", h + 8, magnetic=True),
        Track("A1", "audio", "A1", "Áudio Original", "original", h),
        Track("A2", "audio", "A2", "Músicas", "music", h),
        Track("A3", "audio", "A3", "Efeitos e Narração", "sfx", h),
    ]


# ===================================================================== análise
@dataclass
class Moment:
    id: str
    media_id: str
    start: float
    end: float
    score: float = 0.0                # 0..100
    category: str = "baixa"           # acao | combate | humor | reacao | fala | inesperado | cinematico | tensao | exploracao | baixa
    event_type: str = ""
    audio_evidence: list = field(default_factory=list)
    visual_evidence: list = field(default_factory=list)
    speech_evidence: list = field(default_factory=list)
    confidence: float = 0.5
    relevance: str = "media"          # alta | media | baixa | descartavel  (recomendação da IA, não proibição)
    context: str = ""
    reason: str = ""
    transcript: str = ""
    scores: dict = field(default_factory=dict)     # action/speech/humor/... para auditoria
    user_status: str = ""             # "" | pinned | discarded
    user_relevance: str = ""          # reclassificação manual

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def effective_relevance(self) -> str:
        return self.user_relevance or self.relevance

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Moment":
        return cls(**_pick(cls, d))


@dataclass
class MontageMeta:
    """Controle das gerações automáticas (para 'partes inéditas' não repetir o que você já viu)."""
    generation: int = 0
    current_id: str = ""
    params: dict = field(default_factory=dict)
    seen: list = field(default_factory=list)        # [[fingerprint, start, end], ...] de montagens substituídas
    last_summary: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "MontageMeta":
        return cls(**_pick(cls, d or {}))


# ===================================================================== transações / undo
@dataclass
class ChangeSet:
    clips: set = field(default_factory=set)
    tracks: set = field(default_factory=set)
    media: set = field(default_factory=set)
    moments: set = field(default_factory=set)
    settings: bool = False
    order: bool = False
    meta: bool = False
    kind: str = "edit"               # edit | undo | redo | load

    def empty(self) -> bool:
        return not (self.clips or self.tracks or self.media or self.moments or self.settings or self.order or self.meta)


@dataclass
class UndoEntry:
    label: str
    changes: dict                     # (kind, id) -> (before, after)
    merge_key: str | None = None
    stamp: float = 0.0


class Project:
    SCHEMA = 4

    def __init__(self, name: str = "Novo projeto", settings: ProjectSettings | None = None) -> None:
        self.id: str = new_id("p")
        self.name = name
        self.created = time.time()
        self.modified = self.created
        self.settings = settings or ProjectSettings()
        self.media: dict[str, MediaRef] = {}
        self.tracks: dict[str, Track] = {}
        self.track_order: list[str] = []
        self.clips: dict[str, Clip] = {}
        self.moments: dict[str, Moment] = {}
        self.montage = MontageMeta()
        self.analyses: dict[str, dict] = {}          # media_id -> metadados da análise (versão, parâmetros, estatísticas)
        self.export_log: list[dict] = []
        self.ui: dict = {}
        self.path: str = ""                          # arquivo .aae (vazio = ainda não salvo)
        self.revision = 0                            # +1 a cada mudança (invalida prévia/autosave)
        self.saved_revision = 0
        self._tx: _Tx | None = None
        self._undo: list[UndoEntry] = []
        self._redo: list[UndoEntry] = []
        self._listeners: list[Callable[[ChangeSet], None]] = []
        self._pending = ChangeSet()
        self._silent = 0
        for t in default_tracks():
            self._put_track(t)

    # ------------------------------------------------------------------ observadores
    def subscribe(self, fn: Callable[[ChangeSet], None]) -> Callable[[], None]:
        self._listeners.append(fn)
        return lambda: self._listeners.remove(fn) if fn in self._listeners else None

    def _emit(self, cs: ChangeSet) -> None:
        if cs.empty():
            return
        self.revision += 1
        self.modified = time.time()
        for fn in list(self._listeners):
            fn(cs)

    @property
    def dirty(self) -> bool:
        return self.revision != self.saved_revision

    def mark_saved(self) -> None:
        self.saved_revision = self.revision

    # ------------------------------------------------------------------ transações
    @contextmanager
    def transaction(self, label: str, merge_key: str | None = None):
        """Agrupa tudo o que acontece dentro do bloco em UM passo de desfazer. Se der erro, reverte."""
        if self._tx is not None:                      # transação aninhada: junta na externa
            yield self
            return
        tx = _Tx(label, merge_key)
        self._tx = tx
        try:
            yield self
        except BaseException:
            self._tx = None
            self._pending = ChangeSet()
            self._apply_states(dict(tx.before), ChangeSet(kind="undo"), emit=True)
            raise
        self._tx = None
        self._pending = ChangeSet()
        self._commit(tx)

    def _commit(self, tx: "_Tx") -> None:
        changes = {}
        cs = ChangeSet()
        for key, before in tx.before.items():
            after = self._snapshot(*key)
            if after != before:
                changes[key] = (before, after)
                self._mark(cs, key)
        if not changes:
            return
        entry = UndoEntry(tx.label, changes, tx.merge_key, time.time())
        top = self._undo[-1] if self._undo else None
        if top and tx.merge_key and top.merge_key == tx.merge_key and entry.stamp - top.stamp < 2.0:
            for k, (b, a) in changes.items():
                top.changes[k] = (top.changes[k][0], a) if k in top.changes else (b, a)
            top.stamp = entry.stamp
        else:
            self._undo.append(entry)
            if len(self._undo) > 400:
                self._undo.pop(0)
        self._redo.clear()
        self._emit(cs)

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    @property
    def undo_label(self) -> str:
        return self._undo[-1].label if self._undo else ""

    @property
    def redo_label(self) -> str:
        return self._redo[-1].label if self._redo else ""

    def undo(self) -> bool:
        if self._tx is not None or not self._undo:
            return False
        e = self._undo.pop()
        self._apply_states({k: b for k, (b, a) in e.changes.items()}, ChangeSet(kind="undo"), emit=True)
        self._redo.append(e)
        return True

    def redo(self) -> bool:
        if self._tx is not None or not self._redo:
            return False
        e = self._redo.pop()
        self._apply_states({k: a for k, (b, a) in e.changes.items()}, ChangeSet(kind="redo"), emit=True)
        self._undo.append(e)
        return True

    def clear_undo(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def simulate(self, fn: Callable[[], Any]) -> dict:
        """Executa `fn` (uma operação de edição) e DEVOLVE o estado resultante dos clipes tocados, mas desfaz tudo em seguida,
        sem emitir eventos e sem tocar no histórico de desfazer. Usado para o "fantasma" do arraste mostrar EXATAMENTE
        o que a operação vai fazer (incluindo clipes que se deslocam na faixa magnética)."""
        if self._tx is not None:
            raise RuntimeError("simulate() não pode ser chamado dentro de uma transação")
        tx = _Tx("simulação", None)
        saved_pending = self._pending
        self._pending = ChangeSet()
        self._tx = tx
        out: dict = {}
        try:
            fn()
            for key in tx.before:
                if key[0] == "clip":
                    out[key[1]] = self._snapshot(*key)
        finally:
            self._tx = None
            for key, before in tx.before.items():
                self._restore(*key, before)
            self._pending = saved_pending
        return out

    @contextmanager
    def silent(self):
        """Mudanças sem desfazer (carregar arquivo, importar mídia em segundo plano...). Emite UM evento no fim."""
        self._silent += 1
        saved_tx, self._tx = self._tx, None
        try:
            yield self
        finally:
            self._silent -= 1
            self._tx = saved_tx
            if self._silent == 0:
                cs, self._pending = self._pending, ChangeSet()
                self._emit(cs)

    # ------------------------------------------------------------------ snapshots
    def _snapshot(self, kind: str, key: str):
        if kind == "clip":
            c = self.clips.get(key)
            return copy.deepcopy(c.to_dict()) if c else None
        if kind == "track":
            t = self.tracks.get(key)
            return copy.deepcopy(t.to_dict()) if t else None
        if kind == "media":
            m = self.media.get(key)
            return copy.deepcopy(m.to_dict()) if m else None
        if kind == "moment":
            m = self.moments.get(key)
            return copy.deepcopy(m.to_dict()) if m else None
        if kind == "settings":
            return copy.deepcopy(dataclasses.asdict(self.settings))
        if kind == "order":
            return list(self.track_order)
        if kind == "meta":
            return {"montage": copy.deepcopy(self.montage.to_dict()), "analyses": copy.deepcopy(self.analyses)}
        raise KeyError(kind)

    def _restore(self, kind: str, key: str, state) -> None:
        if kind == "clip":
            if state is None:
                self.clips.pop(key, None)
            else:
                self.clips[key] = Clip.from_dict(copy.deepcopy(state))
        elif kind == "track":
            if state is None:
                self.tracks.pop(key, None)
            else:
                self.tracks[key] = Track.from_dict(copy.deepcopy(state))
        elif kind == "media":
            if state is None:
                self.media.pop(key, None)
            else:
                self.media[key] = MediaRef.from_dict(copy.deepcopy(state))
        elif kind == "moment":
            if state is None:
                self.moments.pop(key, None)
            else:
                self.moments[key] = Moment.from_dict(copy.deepcopy(state))
        elif kind == "settings":
            self.settings = ProjectSettings(**_pick(ProjectSettings, state))
        elif kind == "order":
            self.track_order = list(state)
        elif kind == "meta":
            self.montage = MontageMeta.from_dict(copy.deepcopy(state["montage"]))
            self.analyses = copy.deepcopy(state["analyses"])

    @staticmethod
    def _mark(cs: ChangeSet, key: tuple) -> None:
        kind, ident = key
        if kind == "clip":
            cs.clips.add(ident)
        elif kind == "track":
            cs.tracks.add(ident)
        elif kind == "media":
            cs.media.add(ident)
        elif kind == "moment":
            cs.moments.add(ident)
        elif kind == "settings":
            cs.settings = True
        elif kind == "order":
            cs.order = True
        elif kind == "meta":
            cs.meta = True

    def _apply_states(self, states: dict, cs: ChangeSet, emit: bool) -> None:
        for key, state in states.items():
            self._restore(*key, state)
            self._mark(cs, key)
        if emit:
            self._emit(cs)

    def _touch(self, kind: str, key: str) -> None:
        """Chamado ANTES de alterar um objeto: guarda o estado anterior (se houver transação) e marca o que mudou."""
        if self._tx is not None:
            k = (kind, key)
            if k not in self._tx.before:
                self._tx.before[k] = self._snapshot(kind, key)
        self._mark(self._pending, (kind, key))

    def _after_mutation(self) -> None:
        """Mutação solta (fora de transação): avisa na hora e NÃO entra no histórico de desfazer."""
        if self._tx is None and self._silent == 0:
            cs, self._pending = self._pending, ChangeSet()
            self._emit(cs)

    # ------------------------------------------------------------------ mídia
    def add_media(self, ref: MediaRef) -> MediaRef:
        self._touch("media", ref.id)
        self.media[ref.id] = ref
        self._after_mutation()
        return ref

    def update_media(self, media_id: str, **fields) -> None:
        self._touch("media", media_id)
        m = self.media[media_id]
        for k, v in fields.items():
            if not hasattr(m, k):
                raise AttributeError(k)
            setattr(m, k, v)
        self._after_mutation()

    def remove_media(self, media_id: str) -> list[str]:
        """Remove a mídia do PROJETO (o arquivo original nunca é tocado) e os clipes que a usam."""
        used = [c.id for c in self.clips.values() if c.media_id == media_id]
        for cid in used:
            self.remove_clip(cid)
        self._touch("media", media_id)
        self.media.pop(media_id, None)
        for mid in [m.id for m in self.moments.values() if m.media_id == media_id]:
            self._touch("moment", mid)
            self.moments.pop(mid, None)
        self._after_mutation()
        return used

    def find_media_by_fingerprint(self, fp: str) -> MediaRef | None:
        for m in self.media.values():
            if m.fingerprint and m.fingerprint == fp:
                return m
        return None

    # ------------------------------------------------------------------ trilhas
    def _put_track(self, t: Track) -> None:
        self.tracks[t.id] = t
        self.track_order.append(t.id)

    def ordered_tracks(self) -> list[Track]:
        return [self.tracks[i] for i in self.track_order if i in self.tracks]

    def video_tracks_bottom_up(self) -> list[Track]:
        """Ordem de composição: a mais baixa (V1) primeiro, as demais por cima."""
        vt = [t for t in self.ordered_tracks() if t.kind == "video"]
        return list(reversed(vt))

    def add_track(self, kind: str, name: str = "", sub: str = "", role: str = "extra", index: int | None = None) -> Track:
        prefix = "V" if kind == "video" else "A"
        n = 1
        while f"{prefix}{n}" in self.tracks:
            n += 1
        t = Track(f"{prefix}{n}", kind, name or f"{prefix}{n}", sub, role, 46)
        self._touch("track", t.id)
        self._touch("order", "-")
        self.tracks[t.id] = t
        if index is None:
            # vídeo novo vai para o topo do bloco de vídeo; áudio novo vai para o fim
            if kind == "video":
                index = 0
            else:
                index = len(self.track_order)
        self.track_order.insert(index, t.id)
        self._after_mutation()
        return t

    def update_track(self, track_id: str, **fields) -> None:
        self._touch("track", track_id)
        t = self.tracks[track_id]
        for k, v in fields.items():
            if not hasattr(t, k):
                raise AttributeError(k)
            setattr(t, k, v)
        self._after_mutation()

    def remove_track(self, track_id: str) -> None:
        if track_id in ("V1",):
            raise ValueError("A faixa principal não pode ser removida.")
        for c in [c for c in self.clips.values() if c.track_id == track_id]:
            self.remove_clip(c.id)
        self._touch("track", track_id)
        self._touch("order", "-")
        self.tracks.pop(track_id, None)
        if track_id in self.track_order:
            self.track_order.remove(track_id)
        self._after_mutation()

    # ------------------------------------------------------------------ clipes
    def add_clip(self, clip: Clip) -> Clip:
        if clip.track_id not in self.tracks:
            raise KeyError(f"faixa inexistente: {clip.track_id}")
        self._touch("clip", clip.id)
        self.clips[clip.id] = clip
        self._after_mutation()
        return clip

    def update_clip(self, clip_id: str, **fields) -> Clip:
        c = self.clips[clip_id]
        self._touch("clip", clip_id)
        for k, v in fields.items():
            if k == "transform" and isinstance(v, dict):
                v = Transform.from_dict(v)
            if not hasattr(c, k):
                raise AttributeError(k)
            setattr(c, k, v)
        self._after_mutation()
        return c

    def update_transform(self, clip_id: str, **fields) -> None:
        c = self.clips[clip_id]
        self._touch("clip", clip_id)
        for k, v in fields.items():
            if not hasattr(c.transform, k):
                raise AttributeError(k)
            setattr(c.transform, k, v)
        self._after_mutation()

    def remove_clip(self, clip_id: str) -> None:
        if clip_id in self.clips:
            self._touch("clip", clip_id)
            del self.clips[clip_id]
            self._after_mutation()

    def clips_on(self, track_id: str) -> list[Clip]:
        # list(...) tira um "retrato" atômico: threads de leitura (prévia/áudio) nunca quebram se a interface editar ao mesmo tempo
        return sorted((c for c in list(self.clips.values()) if c.track_id == track_id), key=lambda c: (c.start, c.id))

    def clip_media(self, clip: Clip) -> MediaRef | None:
        return self.media.get(clip.media_id) if clip.media_id else None

    def end_time(self) -> float:
        return max((c.end for c in list(self.clips.values())), default=0.0)

    def video_end_time(self) -> float:
        """Fim da parte VISUAL (vídeo/imagem/texto em faixas visíveis). É a duração do vídeo exportado e da prévia."""
        return max((c.end for c in list(self.clips.values()) if c.kind in ("video", "image", "text")
                    and c.track_id in self.tracks and not self.tracks[c.track_id].hidden), default=0.0)

    def main_end_time(self) -> float:
        return max((c.end for c in self.clips.values() if c.track_id == "V1"), default=0.0)

    def clips_at(self, t: float, kinds: Iterable[str] | None = None) -> list[Clip]:
        ks = set(kinds) if kinds else None
        return [c for c in self.clips.values() if c.start - EPS <= t < c.end - EPS and (ks is None or c.kind in ks)]

    # ------------------------------------------------------------------ momentos / meta
    def set_moments_for_media(self, media_id: str, moments: list[Moment]) -> None:
        """Substitui os momentos de uma mídia preservando as decisões do usuário (fixar/descartar/reclassificar)."""
        keep = {(round(m.start, 1), round(m.end, 1)): m for m in self.moments.values() if m.media_id == media_id}
        for mid in [m.id for m in self.moments.values() if m.media_id == media_id]:
            self._touch("moment", mid)
            del self.moments[mid]
        for m in moments:
            old = keep.get((round(m.start, 1), round(m.end, 1)))
            if old:
                m.user_status, m.user_relevance = old.user_status, old.user_relevance
            self._touch("moment", m.id)
            self.moments[m.id] = m
        self._after_mutation()

    def update_moment(self, moment_id: str, **fields) -> None:
        self._touch("moment", moment_id)
        m = self.moments[moment_id]
        for k, v in fields.items():
            if not hasattr(m, k):
                raise AttributeError(k)
            setattr(m, k, v)
        self._after_mutation()

    def set_meta(self, montage: MontageMeta | None = None, analyses: dict | None = None) -> None:
        self._touch("meta", "-")
        if montage is not None:
            self.montage = montage
        if analyses is not None:
            self.analyses = analyses
        self._after_mutation()

    def update_settings(self, **fields) -> None:
        self._touch("settings", "project")
        for k, v in fields.items():
            if not hasattr(self.settings, k):
                raise AttributeError(k)
            setattr(self.settings, k, v)
        self._after_mutation()

    # ------------------------------------------------------------------ serialização
    def to_dict(self) -> dict:
        return {
            "schema": self.SCHEMA,
            "id": self.id,
            "name": self.name,
            "created": self.created,
            "modified": self.modified,
            "settings": dataclasses.asdict(self.settings),
            "media": [m.to_dict() for m in self.media.values()],
            "tracks": [self.tracks[i].to_dict() for i in self.track_order if i in self.tracks],
            "clips": [c.to_dict() for c in sorted(self.clips.values(), key=lambda c: (c.track_id, c.start))],
            "moments": [m.to_dict() for m in self.moments.values()],
            "montage": self.montage.to_dict(),
            "analyses": self.analyses,
            "export_log": self.export_log[-200:],
            "ui": self.ui,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        p = cls(d.get("name", "Projeto"))
        with p.silent():
            p.id = d.get("id", p.id)
            p.created = d.get("created", p.created)
            p.modified = d.get("modified", p.modified)
            p.settings = ProjectSettings(**_pick(ProjectSettings, d.get("settings", {})))
            p.tracks.clear()
            p.track_order.clear()
            for td in d.get("tracks", []):
                p._put_track(Track.from_dict(td))
            if not p.tracks:
                for t in default_tracks():
                    p._put_track(t)
            for md in d.get("media", []):
                m = MediaRef.from_dict(md)
                p.media[m.id] = m
            for cd in d.get("clips", []):
                c = Clip.from_dict(cd)
                if c.track_id in p.tracks:
                    p.clips[c.id] = c
            for md in d.get("moments", []):
                m = Moment.from_dict(md)
                p.moments[m.id] = m
            p.montage = MontageMeta.from_dict(d.get("montage"))
            p.analyses = d.get("analyses", {}) or {}
            p.export_log = list(d.get("export_log", []))
            p.ui = d.get("ui", {}) or {}
        p.revision = 0
        p.saved_revision = 0
        p.clear_undo()
        return p

    # ------------------------------------------------------------------ validação
    def validate(self) -> list[str]:
        """Invariantes do modelo. Lista vazia = projeto consistente."""
        bad: list[str] = []
        fd = self.settings.frame_dur
        for c in self.clips.values():
            tag = f"clip {c.id}"
            tr = self.tracks.get(c.track_id)
            if tr is None:
                bad.append(f"{tag}: faixa inexistente {c.track_id}")
                continue
            for name in ("start", "duration", "src_in", "speed", "volume_db", "fade_in", "fade_out"):
                v = getattr(c, name)
                if not isinstance(v, (int, float)) or not math.isfinite(v):
                    bad.append(f"{tag}: {name} inválido ({v})")
            if c.start < -EPS:
                bad.append(f"{tag}: início negativo {c.start}")
            if c.duration < fd - 1e-4:
                bad.append(f"{tag}: duração menor que 1 quadro ({c.duration})")
            if not (0.1 <= c.speed <= 8.0):
                bad.append(f"{tag}: velocidade fora do limite {c.speed}")
            if c.fade_in + c.fade_out > c.duration + 1e-3:
                bad.append(f"{tag}: fades maiores que o clipe")
            if abs(c.start / fd - round(c.start / fd)) > 1e-3 or abs(c.duration / fd - round(c.duration / fd)) > 1e-3:
                bad.append(f"{tag}: fora da grade de quadros (start={c.start}, dur={c.duration})")
            if c.kind in ("video", "audio"):
                m = self.media.get(c.media_id or "")
                if m is None:
                    bad.append(f"{tag}: mídia inexistente {c.media_id}")
                elif c.src_in < -EPS or c.src_out > m.duration + max(2 * fd, 0.05):
                    bad.append(f"{tag}: corte fora do arquivo original ({c.src_in:.3f}-{c.src_out:.3f} de {m.duration:.3f})")
            if c.kind == "video" and tr.kind != "video":
                bad.append(f"{tag}: vídeo em faixa de áudio")
            if c.kind == "audio" and tr.kind != "audio":
                bad.append(f"{tag}: áudio em faixa de vídeo")
            if c.kind in ("image", "text") and tr.kind != "video":
                bad.append(f"{tag}: imagem/texto em faixa de áudio")
        for t in self.tracks.values():
            cl = self.clips_on(t.id)
            for a, b in zip(cl, cl[1:]):
                if a.end > b.start + 1e-4:
                    bad.append(f"faixa {t.id}: clipes {a.id} e {b.id} se sobrepõem")
            if t.magnetic and cl:
                if abs(cl[0].start) > 1e-4:
                    bad.append(f"faixa magnética {t.id}: não começa em 0")
                for a, b in zip(cl, cl[1:]):
                    if abs(a.end - b.start) > 1e-4:
                        bad.append(f"faixa magnética {t.id}: buraco entre {a.id} e {b.id}")
        return bad


@dataclass
class _Tx:
    label: str
    merge_key: str | None
    before: dict = field(default_factory=dict)

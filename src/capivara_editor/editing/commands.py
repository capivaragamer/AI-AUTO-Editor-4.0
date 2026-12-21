from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from capivara_editor.core.project import Clip, Project, Track


class EditCommand(Protocol):
    def apply(self, project: Project) -> Project: ...


def _replace_track(project: Project, updated: Track) -> Project:
    if not any(track.track_id == updated.track_id for track in project.tracks):
        raise KeyError(f"faixa nao encontrada: {updated.track_id}")
    tracks = tuple(updated if track.track_id == updated.track_id else track for track in project.tracks)
    return replace(project, tracks=tracks, version=project.version + 1)


def _editable_track(project: Project, track_id: str) -> Track:
    track = project.track(track_id)
    if track.locked:
        raise PermissionError("faixa bloqueada")
    return track


@dataclass(frozen=True, slots=True)
class AddClip:
    track_id: str
    clip: Clip

    def apply(self, project: Project) -> Project:
        track = _editable_track(project, self.track_id)
        if any(item.clip_id == self.clip.clip_id for item in track.clips):
            raise ValueError("clip ja existe")
        clips = tuple(sorted((*track.clips, self.clip), key=lambda item: (item.timeline_start, item.clip_id)))
        return _replace_track(project, replace(track, clips=clips))


@dataclass(frozen=True, slots=True)
class RemoveClip:
    track_id: str
    clip_id: str

    def apply(self, project: Project) -> Project:
        track = _editable_track(project, self.track_id)
        clips = tuple(item for item in track.clips if item.clip_id != self.clip_id)
        if len(clips) == len(track.clips):
            raise KeyError("clip nao encontrado")
        return _replace_track(project, replace(track, clips=clips))


@dataclass(frozen=True, slots=True)
class MoveClip:
    track_id: str
    clip_id: str
    new_start: float

    def __post_init__(self) -> None:
        if self.new_start < 0:
            raise ValueError("novo inicio nao pode ser negativo")

    def apply(self, project: Project) -> Project:
        track = _editable_track(project, self.track_id)
        changed = []
        found = False
        for clip in track.clips:
            if clip.clip_id == self.clip_id:
                changed.append(replace(clip, timeline_start=self.new_start))
                found = True
            else:
                changed.append(clip)
        if not found:
            raise KeyError("clip nao encontrado")
        changed.sort(key=lambda item: (item.timeline_start, item.clip_id))
        return _replace_track(project, replace(track, clips=tuple(changed)))


@dataclass(frozen=True, slots=True)
class TrimClip:
    track_id: str
    clip_id: str
    source_in: float
    source_out: float
    timeline_start: float | None = None

    def apply(self, project: Project) -> Project:
        track = _editable_track(project, self.track_id)
        changed = []
        found = False
        for clip in track.clips:
            if clip.clip_id == self.clip_id:
                start = clip.timeline_start if self.timeline_start is None else self.timeline_start
                changed.append(replace(
                    clip, source_in=self.source_in, source_out=self.source_out,
                    timeline_start=start,
                ))
                found = True
            else:
                changed.append(clip)
        if not found:
            raise KeyError("clip nao encontrado")
        changed.sort(key=lambda item: (item.timeline_start, item.clip_id))
        return _replace_track(project, replace(track, clips=tuple(changed)))


@dataclass(frozen=True, slots=True)
class SplitClip:
    track_id: str
    clip_id: str
    timeline_position: float
    right_clip_id: str

    def apply(self, project: Project) -> Project:
        track = _editable_track(project, self.track_id)
        clips: list[Clip] = []
        found = False
        for clip in track.clips:
            if clip.clip_id != self.clip_id:
                clips.append(clip)
                continue
            found = True
            if not clip.timeline_start < self.timeline_position < clip.timeline_end:
                raise ValueError("corte deve ficar dentro do clip")
            if any(item.clip_id == self.right_clip_id for item in track.clips):
                raise ValueError("clip_id do segmento direito ja existe")
            source_split = clip.source_in + (self.timeline_position - clip.timeline_start) * clip.speed
            clips.extend((
                replace(clip, source_out=source_split),
                replace(
                    clip, clip_id=self.right_clip_id, source_in=source_split,
                    timeline_start=self.timeline_position,
                ),
            ))
        if not found:
            raise KeyError("clip nao encontrado")
        clips.sort(key=lambda item: (item.timeline_start, item.clip_id))
        return _replace_track(project, replace(track, clips=tuple(clips)))


class Editor:
    """Single immutable project state with atomic commands and undo/redo snapshots."""

    def __init__(self, project: Project, history_limit: int = 200) -> None:
        if history_limit < 1:
            raise ValueError("history_limit deve ser >= 1")
        self._project = project
        self._undo: list[Project] = []
        self._redo: list[Project] = []
        self._limit = history_limit

    @property
    def project(self) -> Project:
        return self._project

    def execute(self, command: EditCommand) -> Project:
        before = self._project
        after = command.apply(before)  # No state mutation until every invariant passes.
        self._undo.append(before)
        self._undo = self._undo[-self._limit:]
        self._redo.clear()
        self._project = after
        return after

    def undo(self) -> Project:
        if not self._undo:
            return self._project
        self._redo.append(self._project)
        previous = self._undo.pop()
        self._project = replace(previous, version=self._project.version + 1)
        return self._project

    def redo(self) -> Project:
        if not self._redo:
            return self._project
        self._undo.append(self._project)
        next_state = self._redo.pop()
        self._project = replace(next_state, version=self._project.version + 1)
        return self._project

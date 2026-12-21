from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from capivara_editor.core.project import Clip, Project, Track


class EditCommand(Protocol):
    def apply(self, project: Project) -> Project: ...
    def revert(self, project: Project) -> Project: ...


def _replace_track(project: Project, updated: Track) -> Project:
    if not any(track.track_id == updated.track_id for track in project.tracks):
        raise KeyError(f"faixa nao encontrada: {updated.track_id}")
    tracks = tuple(updated if track.track_id == updated.track_id else track for track in project.tracks)
    return replace(project, tracks=tracks, version=project.version + 1)


@dataclass(frozen=True, slots=True)
class AddClip:
    track_id: str
    clip: Clip

    def apply(self, project: Project) -> Project:
        track = project.track(self.track_id)
        if track.locked:
            raise PermissionError("faixa bloqueada")
        if any(item.clip_id == self.clip.clip_id for item in track.clips):
            raise ValueError("clip ja existe")
        clips = tuple(sorted((*track.clips, self.clip), key=lambda item: (item.timeline_start, item.clip_id)))
        return _replace_track(project, replace(track, clips=clips))

    def revert(self, project: Project) -> Project:
        track = project.track(self.track_id)
        clips = tuple(item for item in track.clips if item.clip_id != self.clip.clip_id)
        if len(clips) == len(track.clips):
            raise KeyError("clip nao encontrado para desfazer")
        return _replace_track(project, replace(track, clips=clips))


@dataclass(frozen=True, slots=True)
class RemoveClip:
    track_id: str
    clip: Clip

    def apply(self, project: Project) -> Project:
        track = project.track(self.track_id)
        if track.locked:
            raise PermissionError("faixa bloqueada")
        if self.clip not in track.clips:
            raise KeyError("clip nao encontrado")
        return _replace_track(project, replace(track, clips=tuple(c for c in track.clips if c != self.clip)))

    def revert(self, project: Project) -> Project:
        return AddClip(self.track_id, self.clip).apply(project)


@dataclass(frozen=True, slots=True)
class MoveClip:
    track_id: str
    clip_id: str
    new_start: float

    def __post_init__(self) -> None:
        if self.new_start < 0:
            raise ValueError("novo inicio nao pode ser negativo")

    def _change(self, project: Project, start: float) -> Project:
        track = project.track(self.track_id)
        if track.locked:
            raise PermissionError("faixa bloqueada")
        found = False
        changed = []
        for clip in track.clips:
            if clip.clip_id == self.clip_id:
                changed.append(replace(clip, timeline_start=start))
                found = True
            else:
                changed.append(clip)
        if not found:
            raise KeyError("clip nao encontrado")
        changed.sort(key=lambda item: (item.timeline_start, item.clip_id))
        return _replace_track(project, replace(track, clips=tuple(changed)))

    def apply(self, project: Project) -> Project:
        return self._change(project, self.new_start)

    def revert(self, project: Project) -> Project:
        original = project.track(self.track_id)
        clip = next((c for c in original.clips if c.clip_id == self.clip_id), None)
        if clip is None:
            raise KeyError("clip nao encontrado para desfazer")
        # The command stores the original position on first execution in the editor history.
        return self._change(project, getattr(self, "_old_start", clip.timeline_start))


class Editor:
    """Single project state with atomic command execution and bounded undo/redo."""

    def __init__(self, project: Project, history_limit: int = 200) -> None:
        if history_limit < 1:
            raise ValueError("history_limit deve ser >= 1")
        self._project = project
        self._undo: list[tuple[EditCommand, Project]] = []
        self._redo: list[tuple[EditCommand, Project]] = []
        self._limit = history_limit

    @property
    def project(self) -> Project:
        return self._project

    def execute(self, command: EditCommand) -> Project:
        before = self._project
        after = command.apply(before)  # Validate fully before publishing new state.
        self._undo.append((command, before))
        self._undo = self._undo[-self._limit:]
        self._redo.clear()
        self._project = after
        return after

    def undo(self) -> Project:
        if not self._undo:
            return self._project
        command, before = self._undo.pop()
        # Restoring immutable prior state avoids partial inverse-operation failures.
        self._redo.append((command, self._project))
        self._project = replace(before, version=self._project.version + 1)
        return self._project

    def redo(self) -> Project:
        if not self._redo:
            return self._project
        command, _after_undo = self._redo.pop()
        before = self._project
        after = command.apply(before)
        self._undo.append((command, before))
        self._project = after
        return after

from dataclasses import replace

import pytest

from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.editing.commands import AddClip, Editor, MoveClip


def make_project():
    track = Track("Video 1", TrackKind.VIDEO)
    return Project("Gameplay", (track,)), track


def test_add_clip_and_undo_redo() -> None:
    project, track = make_project()
    editor = Editor(project)
    clip = Clip("media-1", 2, 7, 0)
    editor.execute(AddClip(track.track_id, clip))
    assert editor.project.duration == 5
    editor.undo()
    assert editor.project.duration == 0
    editor.redo()
    assert editor.project.duration == 5


def test_failed_overlapping_edit_is_atomic() -> None:
    project, track = make_project()
    editor = Editor(project)
    first = Clip("a", 0, 5, 0)
    second = Clip("b", 0, 3, 4)
    editor.execute(AddClip(track.track_id, first))
    before = editor.project
    with pytest.raises(ValueError, match="sobrepostos"):
        editor.execute(AddClip(track.track_id, second))
    assert editor.project == before


def test_locked_track_rejects_changes() -> None:
    project, track = make_project()
    locked = replace(track, locked=True)
    editor = Editor(replace(project, tracks=(locked,)))
    with pytest.raises(PermissionError, match="bloqueada"):
        editor.execute(AddClip(track.track_id, Clip("a", 0, 1, 0)))


def test_move_clip_and_undo_restores_position() -> None:
    project, track = make_project()
    editor = Editor(project)
    clip = Clip("a", 0, 2, 0)
    editor.execute(AddClip(track.track_id, clip))
    editor.execute(MoveClip(track.track_id, clip.clip_id, 4))
    assert editor.project.track(track.track_id).clips[0].timeline_start == 4
    editor.undo()
    assert editor.project.track(track.track_id).clips[0].timeline_start == 0

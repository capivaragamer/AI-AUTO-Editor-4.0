from dataclasses import replace

import pytest

from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.editing.commands import AddClip, Editor, MoveClip, SplitClip, TrimClip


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
    editor = Editor(replace(project, tracks=(replace(track, locked=True),)))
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


def test_split_clip_preserves_source_and_timeline_continuity() -> None:
    project, track = make_project()
    editor = Editor(project)
    clip = Clip("a", 10, 20, 5, speed=2)
    editor.execute(AddClip(track.track_id, clip))
    editor.execute(SplitClip(track.track_id, clip.clip_id, 7.5, "right"))
    left, right = editor.project.track(track.track_id).clips
    assert (left.source_in, left.source_out) == (10, 15)
    assert (right.source_in, right.source_out) == (15, 20)
    assert left.timeline_end == right.timeline_start == 7.5
    editor.undo()
    assert editor.project.track(track.track_id).clips == (clip,)


def test_trim_clip_changes_source_range_and_duration() -> None:
    project, track = make_project()
    editor = Editor(project)
    clip = Clip("a", 0, 10, 2)
    editor.execute(AddClip(track.track_id, clip))
    editor.execute(TrimClip(track.track_id, clip.clip_id, 2, 8))
    trimmed = editor.project.track(track.track_id).clips[0]
    assert trimmed.duration == 6
    assert trimmed.timeline_start == 2
    editor.undo()
    assert editor.project.track(track.track_id).clips[0] == clip

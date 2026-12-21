from pathlib import Path

from capivara_editor.analysis.event_scoring import EventCandidate, EventClass
from capivara_editor.analysis.montage import MontageBuilder, MontageHistory, MontageSettings
from capivara_editor.core.project import TrackKind


def event(kind: EventClass, timestamp: float, confidence: float = 0.9) -> EventCandidate:
    return EventCandidate(kind, confidence, timestamp, (), f"{kind.value} detectado")


def test_builder_creates_editable_project_with_highlight_and_context() -> None:
    draft = MontageBuilder().build(
        "gameplay", 120,
        [event(EventClass.KILL, 20), event(EventClass.EXPLOSION, 80)],
        MontageSettings(target_duration_seconds=30, pre_roll_seconds=2, post_roll_seconds=3,
                        context_ratio=0.2, min_clip_seconds=2, max_clip_seconds=8),
    )
    assert draft.segments
    assert any(item.highlight for item in draft.segments)
    assert any(not item.highlight for item in draft.segments)
    project = draft.to_project()
    assert project.tracks[0].kind is TrackKind.VIDEO
    assert len(project.tracks[0].clips) == len(draft.segments)
    assert project.duration == draft.duration_seconds


def test_nearby_events_merge_without_duplicate_overlapping_clips() -> None:
    draft = MontageBuilder().build(
        "gameplay", 60,
        [event(EventClass.COMBAT, 10), event(EventClass.KILL, 12)],
        MontageSettings(target_duration_seconds=30, pre_roll_seconds=3, post_roll_seconds=4,
                        context_ratio=0, min_clip_seconds=2, max_clip_seconds=14),
    )
    highlights = [item for item in draft.segments if item.highlight]
    assert len(highlights) == 1
    assert set(highlights[0].event_classes) == {EventClass.COMBAT, EventClass.KILL}


def test_history_excludes_recently_published_source_ranges(tmp_path: Path) -> None:
    history = MontageHistory(tmp_path / "history.sqlite3")
    first = MontageBuilder().build(
        "gameplay", 60, [event(EventClass.KILL, 20)],
        MontageSettings(target_duration_seconds=20, pre_roll_seconds=2, post_roll_seconds=3,
                        context_ratio=0, min_clip_seconds=2, max_clip_seconds=10),
    )
    project = first.to_project()
    assert history.mark_published(project, "published-1", published_at=1_900_000_000) == 1
    used = history.used_intervals("gameplay", days=0)
    assert len(used) == 1
    repeated = MontageBuilder().build(
        "gameplay", 60, [event(EventClass.KILL, 20)],
        MontageSettings(target_duration_seconds=20, pre_roll_seconds=2, post_roll_seconds=3,
                        context_ratio=0, min_clip_seconds=2, max_clip_seconds=10,
                        history_days=1000),
        history=history,
    )
    assert not any(item.highlight for item in repeated.segments)


def test_low_confidence_and_out_of_range_events_are_ignored() -> None:
    draft = MontageBuilder().build(
        "gameplay", 20,
        [event(EventClass.KILL, 8, 0.1), event(EventClass.EXPLOSION, 22, 0.99)],
    )
    assert draft.segments == ()


def test_settings_reject_invalid_context_ratio() -> None:
    try:
        MontageSettings(context_ratio=0.8)
    except ValueError as exc:
        assert "context_ratio" in str(exc)
    else:
        raise AssertionError("configuracao invalida deveria ser rejeitada")

def test_overlapping_events_never_create_overlapping_source_segments() -> None:
    draft = MontageBuilder().build(
        "gameplay", 80,
        [event(EventClass.COMBAT, 20), event(EventClass.KILL, 25),
         event(EventClass.EXPLOSION, 29)],
        MontageSettings(target_duration_seconds=40, pre_roll_seconds=5, post_roll_seconds=7,
                        context_ratio=0, min_clip_seconds=2, max_clip_seconds=14),
    )
    highlights = [item for item in draft.segments if item.highlight]
    assert len(highlights) == 1
    assert highlights[0].duration <= 14

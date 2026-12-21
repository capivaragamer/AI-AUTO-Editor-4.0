import pytest

from capivara_editor.analysis.event_scoring import (
    Evidence, EvidenceTag, EventClass, EventScorer,
)


def ev(tag, confidence=0.9, timestamp=12.0, source="test-model"):
    return Evidence(tag, confidence, timestamp, source)


def test_music_or_generic_speech_never_becomes_gameplay_action() -> None:
    scorer = EventScorer()
    assert scorer.score((ev(EvidenceTag.MUSIC_ONLY),)) == ()
    assert scorer.score((ev(EvidenceTag.SPEECH_ONLY),)) == ()


def test_loading_screen_suppresses_music_and_action_false_positive() -> None:
    scorer = EventScorer()
    result = scorer.score((
        ev(EvidenceTag.LOADING_SCREEN, 0.98),
        ev(EvidenceTag.MUSIC_ONLY, 1.0),
        ev(EvidenceTag.EXPLOSION_AUDIO, 0.9),
    ))
    assert result == ()


def test_combat_requires_correlated_visual_and_audio_evidence() -> None:
    scorer = EventScorer()
    weak = scorer.score((ev(EvidenceTag.GUNFIRE_AUDIO, 0.8),))
    strong = scorer.score((
        ev(EvidenceTag.GUNFIRE_AUDIO, 0.9),
        ev(EvidenceTag.COMBAT_VISUAL, 0.9),
    ))
    assert weak == ()
    assert strong[0].event_class is EventClass.COMBAT


def test_kill_feed_is_strong_direct_evidence() -> None:
    result = EventScorer().score((ev(EvidenceTag.KILL_FEED, 0.95),))
    assert result[0].event_class is EventClass.KILL


def test_invalid_confidence_is_rejected() -> None:
    with pytest.raises(ValueError, match="entre 0 e 1"):
        ev(EvidenceTag.GUNFIRE_AUDIO, 1.1)

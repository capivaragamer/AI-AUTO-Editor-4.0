from pathlib import Path

import pytest

from capivara_editor.analysis.audio.beats import BEATsAudioClassifier, BEATsError, BEATsSettings
from capivara_editor.analysis.event_scoring import EvidenceTag


def test_beats_label_map_accepts_both_mapping_directions() -> None:
    assert BEATsAudioClassifier._label_map({"Gunshot, gunfire": 3, "Music": 4}) == {
        3: "Gunshot, gunfire", 4: "Music",
    }
    assert BEATsAudioClassifier._label_map({"3": "Explosion"}) == {3: "Explosion"}


def test_beats_maps_audio_labels_to_conservative_evidence() -> None:
    assert BEATsAudioClassifier._evidence_tag("Gunshot, gunfire") is EvidenceTag.GUNFIRE_AUDIO
    assert BEATsAudioClassifier._evidence_tag("Explosion") is EvidenceTag.EXPLOSION_AUDIO
    assert BEATsAudioClassifier._evidence_tag("Laughter") is EvidenceTag.LAUGHTER
    assert BEATsAudioClassifier._evidence_tag("Speech") is EvidenceTag.SPEECH_ONLY
    assert BEATsAudioClassifier._evidence_tag("Music") is EvidenceTag.MUSIC_ONLY
    assert BEATsAudioClassifier._evidence_tag("Aircraft") is None


def test_beats_requires_finetuned_local_checkpoint(tmp_path) -> None:
    classifier = BEATsAudioClassifier(BEATsSettings(checkpoint=tmp_path / "missing.pt"))
    with pytest.raises(BEATsError, match="checkpoint BEATs"):
        classifier.load()


def test_beats_settings_validate_windows() -> None:
    with pytest.raises(ValueError, match="janela"):
        BEATsSettings(window_seconds=0.1)

from pathlib import Path

from capivara_editor.analysis.event_scoring import Evidence, EvidenceTag
from capivara_editor.analysis.montage import MontageSettings
from capivara_editor.analysis.montage_service import MontageService


def test_montage_service_connects_evidence_to_editable_project(tmp_path: Path) -> None:
    service = MontageService(tmp_path / "history.sqlite3")
    evidence = [
        Evidence(EvidenceTag.KILL_FEED, 0.95, 15.0, "hud_reader"),
        Evidence(EvidenceTag.COMBAT_VISUAL, 0.8, 15.2, "vision"),
    ]
    draft = service.create_draft(
        "gameplay", 90, evidence,
        MontageSettings(target_duration_seconds=20, context_ratio=0),
    )
    assert draft.segments
    project = draft.to_project()
    assert project.tracks[0].clips
    assert service.mark_published(project, "upload-001") == len(project.tracks[0].clips)

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from capivara_editor.analysis.event_scoring import EventScorer, Evidence
from capivara_editor.analysis.montage import (
    MontageBuilder, MontageDraft, MontageHistory, MontageSettings,
)
from capivara_editor.core.project import Project


class MontageService:
    """Connects evidence fusion, editable montage generation and publish history."""

    def __init__(
        self,
        history_database: Path,
        scorer: EventScorer | None = None,
        builder: MontageBuilder | None = None,
    ) -> None:
        self.scorer = scorer or EventScorer()
        self.builder = builder or MontageBuilder()
        self.history = MontageHistory(history_database)

    def create_draft(
        self,
        asset_id: str,
        source_duration: float,
        evidence: Iterable[Evidence],
        settings: MontageSettings | None = None,
    ) -> MontageDraft:
        candidates = self.scorer.score(evidence)
        return self.builder.build(
            asset_id, source_duration, candidates,
            settings=settings, history=self.history,
        )

    def mark_published(self, project: Project, montage_id: str | None = None) -> int:
        return self.history.mark_published(project, montage_id=montage_id)

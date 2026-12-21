from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from uuid import uuid4

from capivara_editor.analysis.event_scoring import EventCandidate, EventClass
from capivara_editor.core.project import Clip, Project, Track, TrackKind


@dataclass(frozen=True, slots=True)
class MontageSettings:
    target_duration_seconds: float = 300.0
    pre_roll_seconds: float = 2.5
    post_roll_seconds: float = 4.0
    min_clip_seconds: float = 2.0
    max_clip_seconds: float = 14.0
    context_ratio: float = 0.12
    merge_gap_seconds: float = 0.75
    min_event_confidence: float = 0.42
    history_days: int = 90
    history_overlap_threshold: float = 0.25

    def __post_init__(self) -> None:
        if self.target_duration_seconds <= 0:
            raise ValueError("duracao alvo deve ser positiva")
        if self.pre_roll_seconds < 0 or self.post_roll_seconds < 0:
            raise ValueError("margens pre/post nao podem ser negativas")
        if self.min_clip_seconds <= 0 or self.max_clip_seconds < self.min_clip_seconds:
            raise ValueError("limites de duracao de clipe invalidos")
        if not 0 <= self.context_ratio < 0.5:
            raise ValueError("context_ratio deve ficar entre 0 e 0.5")
        if self.merge_gap_seconds < 0 or self.history_days < 0:
            raise ValueError("gap e historico nao podem ser negativos")
        if not 0 <= self.min_event_confidence <= 1:
            raise ValueError("confianca minima invalida")
        if not 0 < self.history_overlap_threshold <= 1:
            raise ValueError("limiar de repeticao invalido")


@dataclass(frozen=True, slots=True)
class MontageSegment:
    asset_id: str
    source_in: float
    source_out: float
    score: float
    highlight: bool
    event_classes: tuple[EventClass, ...]
    explanation: str

    @property
    def duration(self) -> float:
        return self.source_out - self.source_in


@dataclass(frozen=True, slots=True)
class MontageDraft:
    asset_id: str
    segments: tuple[MontageSegment, ...]
    target_duration_seconds: float

    @property
    def duration_seconds(self) -> float:
        return sum(segment.duration for segment in self.segments)

    @property
    def highlight_duration_seconds(self) -> float:
        return sum(segment.duration for segment in self.segments if segment.highlight)

    def to_project(self, name: str = "Montagem automática") -> Project:
        clips: list[Clip] = []
        cursor = 0.0
        for segment in self.segments:
            clips.append(Clip(
                asset_id=segment.asset_id,
                source_in=segment.source_in,
                source_out=segment.source_out,
                timeline_start=cursor,
            ))
            cursor += segment.duration
        return Project(name, (Track("Montagem", TrackKind.VIDEO, tuple(clips)),))


@dataclass(frozen=True, slots=True)
class _Window:
    start: float
    end: float
    score: float
    center: float
    event_classes: tuple[EventClass, ...]
    explanations: tuple[str, ...]


class MontageHistory:
    """Stores only segments the user explicitly marks as published."""

    def __init__(self, database: Path) -> None:
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.database, timeout=15) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS published_segments ("
                "record_id TEXT PRIMARY KEY, montage_id TEXT NOT NULL, asset_id TEXT NOT NULL, "
                "source_in REAL NOT NULL, source_out REAL NOT NULL, published_at REAL NOT NULL)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_published_asset_date "
                "ON published_segments(asset_id, published_at)"
            )

    def used_intervals(self, asset_id: str, days: int = 90) -> tuple[tuple[float, float], ...]:
        cutoff = time.time() - max(0, days) * 86400
        with sqlite3.connect(self.database, timeout=15) as connection:
            rows = connection.execute(
                "SELECT source_in, source_out FROM published_segments "
                "WHERE asset_id=? AND published_at>=? ORDER BY source_in",
                (asset_id, cutoff),
            ).fetchall()
        return tuple((float(start), float(end)) for start, end in rows)

    def mark_published(
        self, project: Project, montage_id: str | None = None,
        published_at: float | None = None,
    ) -> int:
        montage_id = montage_id or str(uuid4())
        timestamp = time.time() if published_at is None else published_at
        records = [
            (str(uuid4()), montage_id, clip.asset_id, clip.source_in, clip.source_out, timestamp)
            for track in project.tracks if track.kind is TrackKind.VIDEO and not track.muted
            for clip in track.clips if not clip.muted
        ]
        if not records:
            return 0
        with sqlite3.connect(self.database, timeout=15) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.executemany(
                "INSERT INTO published_segments "
                "(record_id, montage_id, asset_id, source_in, source_out, published_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                records,
            )
        return len(records)


class MontageBuilder:
    """Builds a deterministic, editable highlight draft from scored event candidates."""

    _PRIORITY = {
        EventClass.KILL: 1.0,
        EventClass.EXPLOSION: 0.98,
        EventClass.AIRCRAFT_CRASH: 0.96,
        EventClass.VEHICLE_COLLISION: 0.94,
        EventClass.FUNNY_MOMENT: 0.96,
        EventClass.COMBAT: 0.88,
    }

    def build(
        self,
        asset_id: str,
        source_duration: float,
        events: Iterable[EventCandidate],
        settings: MontageSettings | None = None,
        history: MontageHistory | None = None,
    ) -> MontageDraft:
        config = settings or MontageSettings()
        if not asset_id.strip():
            raise ValueError("asset_id nao pode ser vazio")
        if source_duration <= 0:
            raise ValueError("duracao da origem deve ser positiva")

        used = history.used_intervals(asset_id, config.history_days) if history else ()
        windows: list[_Window] = []
        for event in events:
            if event.confidence < config.min_event_confidence:
                continue
            if not 0 <= event.timestamp < source_duration:
                continue
            center = event.timestamp
            start = max(0.0, center - config.pre_roll_seconds)
            end = min(source_duration, center + config.post_roll_seconds)
            if end - start > config.max_clip_seconds:
                start = max(0.0, center - min(config.pre_roll_seconds, config.max_clip_seconds * 0.4))
                end = min(source_duration, start + config.max_clip_seconds)
            if end - start < config.min_clip_seconds:
                missing = config.min_clip_seconds - (end - start)
                start = max(0.0, start - missing / 2)
                end = min(source_duration, end + missing / 2)
            if end <= start:
                continue
            if self._was_used(start, end, used, config.history_overlap_threshold):
                continue
            priority = self._PRIORITY[event.event_class]
            windows.append(_Window(
                start, end, event.confidence * priority, center,
                (event.event_class,), (event.explanation,),
            ))

        merged = self._merge(windows, config.merge_gap_seconds, config.max_clip_seconds)
        highlight_budget = config.target_duration_seconds * (1.0 - config.context_ratio)
        selected: list[MontageSegment] = []
        remaining = highlight_budget
        for window in sorted(merged, key=lambda item: (-item.score, item.start)):
            if remaining < config.min_clip_seconds:
                break
            duration = min(window.end - window.start, remaining)
            if duration < config.min_clip_seconds:
                continue
            start = max(window.start, min(window.center - duration / 2, window.end - duration))
            end = start + duration
            selected.append(MontageSegment(
                asset_id, start, end, window.score, True,
                window.event_classes, "; ".join(window.explanations),
            ))
            remaining -= duration

        if not selected:
            return MontageDraft(asset_id, (), config.target_duration_seconds)

        selected.sort(key=lambda item: item.source_in)
        context_budget = config.target_duration_seconds * config.context_ratio
        context = self._context_segments(
            asset_id, source_duration, selected, used, context_budget, config
        )
        combined = sorted((*selected, *context), key=lambda item: item.source_in)
        return MontageDraft(asset_id, tuple(combined), config.target_duration_seconds)

    @staticmethod
    def _was_used(
        start: float, end: float, used: tuple[tuple[float, float], ...], threshold: float,
    ) -> bool:
        duration = max(end - start, 1e-9)
        for old_start, old_end in used:
            overlap = max(0.0, min(end, old_end) - max(start, old_start))
            if overlap / duration >= threshold:
                return True
        return False

    @staticmethod
    def _merge(
        windows: list[_Window], gap: float, max_duration: float,
    ) -> list[_Window]:
        if not windows:
            return []
        ordered = sorted(windows, key=lambda item: (item.start, item.end))
        merged: list[_Window] = []
        current = ordered[0]
        for item in ordered[1:]:
            if item.start <= current.end + gap:
                combined_score = min(1.0, 1.0 - (1.0 - current.score) * (1.0 - item.score))
                classes = tuple(dict.fromkeys((*current.event_classes, *item.event_classes)))
                center = (
                    current.center * current.score + item.center * item.score
                ) / max(current.score + item.score, 1e-9)
                union_start = current.start
                union_end = max(current.end, item.end)
                if union_end - union_start > max_duration:
                    union_start = max(
                        current.start,
                        min(center - max_duration / 2, union_end - max_duration),
                    )
                    union_end = union_start + max_duration
                current = _Window(
                    union_start, union_end, combined_score, center,
                    classes, (*current.explanations, *item.explanations),
                )
            else:
                merged.append(current)
                current = item
        merged.append(current)
        return merged

    def _context_segments(
        self,
        asset_id: str,
        source_duration: float,
        highlights: list[MontageSegment],
        used: tuple[tuple[float, float], ...],
        budget: float,
        settings: MontageSettings,
    ) -> list[MontageSegment]:
        if budget < settings.min_clip_seconds:
            return []
        occupied = sorted((item.source_in, item.source_out) for item in highlights)
        gaps: list[tuple[float, float]] = []
        cursor = 0.0
        for start, end in occupied:
            if start - cursor >= settings.min_clip_seconds:
                gaps.append((cursor, start))
            cursor = max(cursor, end)
        if source_duration - cursor >= settings.min_clip_seconds:
            gaps.append((cursor, source_duration))

        result: list[MontageSegment] = []
        remaining = budget
        for gap_start, gap_end in gaps:
            if remaining < settings.min_clip_seconds:
                break
            length = min(settings.max_clip_seconds, remaining, gap_end - gap_start, 3.0)
            if length < settings.min_clip_seconds:
                continue
            start = gap_start + (gap_end - gap_start - length) / 2
            end = start + length
            if self._was_used(start, end, used, settings.history_overlap_threshold):
                continue
            result.append(MontageSegment(
                asset_id, start, end, 0.05, False, (),
                "Trecho de contexto preservado para manter continuidade.",
            ))
            remaining -= length
        return result

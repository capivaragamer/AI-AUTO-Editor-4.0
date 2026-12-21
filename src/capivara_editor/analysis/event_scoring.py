from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable


class EventClass(StrEnum):
    COMBAT = "combat"
    KILL = "kill"
    EXPLOSION = "explosion"
    AIRCRAFT_CRASH = "aircraft_crash"
    VEHICLE_COLLISION = "vehicle_collision"
    FUNNY_MOMENT = "funny_moment"


class EvidenceTag(StrEnum):
    WEAPON_VISUAL = "weapon_visual"
    COMBAT_VISUAL = "combat_visual"
    GUNFIRE_AUDIO = "gunfire_audio"
    DAMAGE_HUD = "damage_hud"
    KILL_FEED = "kill_feed"
    ENEMY_DOWN_VISUAL = "enemy_down_visual"
    EXPLOSION_VISUAL = "explosion_visual"
    EXPLOSION_AUDIO = "explosion_audio"
    AIRCRAFT_VISUAL = "aircraft_visual"
    RAPID_DESCENT = "rapid_descent"
    CRASH_AUDIO = "crash_audio"
    VEHICLE_IMPACT_VISUAL = "vehicle_impact_visual"
    IMPACT_AUDIO = "impact_audio"
    LAUGHTER = "laughter"
    COMEDIC_SPEECH = "comedic_speech"
    RAGDOLL_OR_PHYSICS_GAG = "ragdoll_or_physics_gag"
    MUSIC_ONLY = "music_only"
    SPEECH_ONLY = "speech_only"
    LOADING_SCREEN = "loading_screen"
    MENU_SCREEN = "menu_screen"


@dataclass(frozen=True, slots=True)
class Evidence:
    tag: EvidenceTag
    confidence: float
    timestamp: float
    source: str

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence deve estar entre 0 e 1")
        if self.timestamp < 0:
            raise ValueError("timestamp nao pode ser negativo")
        if not self.source.strip():
            raise ValueError("source nao pode ser vazio")


@dataclass(frozen=True, slots=True)
class EventCandidate:
    event_class: EventClass
    confidence: float
    timestamp: float
    evidence: tuple[Evidence, ...]
    explanation: str


_WEIGHTS: dict[EventClass, dict[EvidenceTag, float]] = {
    EventClass.COMBAT: {
        EvidenceTag.WEAPON_VISUAL: 0.30,
        EvidenceTag.COMBAT_VISUAL: 0.34,
        EvidenceTag.GUNFIRE_AUDIO: 0.26,
        EvidenceTag.DAMAGE_HUD: 0.10,
    },
    EventClass.KILL: {
        EvidenceTag.KILL_FEED: 0.62,
        EvidenceTag.ENEMY_DOWN_VISUAL: 0.28,
        EvidenceTag.COMBAT_VISUAL: 0.10,
    },
    EventClass.EXPLOSION: {
        EvidenceTag.EXPLOSION_VISUAL: 0.58,
        EvidenceTag.EXPLOSION_AUDIO: 0.42,
    },
    EventClass.AIRCRAFT_CRASH: {
        EvidenceTag.AIRCRAFT_VISUAL: 0.40,
        EvidenceTag.RAPID_DESCENT: 0.25,
        EvidenceTag.CRASH_AUDIO: 0.35,
    },
    EventClass.VEHICLE_COLLISION: {
        EvidenceTag.VEHICLE_IMPACT_VISUAL: 0.65,
        EvidenceTag.IMPACT_AUDIO: 0.35,
    },
    EventClass.FUNNY_MOMENT: {
        EvidenceTag.LAUGHTER: 0.45,
        EvidenceTag.COMEDIC_SPEECH: 0.25,
        EvidenceTag.RAGDOLL_OR_PHYSICS_GAG: 0.30,
    },
}


class EventScorer:
    """Conservative multimodal evidence fusion; generic speech/music are not action."""

    def __init__(self, thresholds: dict[EventClass, float] | None = None) -> None:
        self.thresholds = thresholds or {
            EventClass.COMBAT: 0.42,
            EventClass.KILL: 0.48,
            EventClass.EXPLOSION: 0.48,
            EventClass.AIRCRAFT_CRASH: 0.48,
            EventClass.VEHICLE_COLLISION: 0.48,
            EventClass.FUNNY_MOMENT: 0.45,
        }

    def score(self, evidence: Iterable[Evidence]) -> tuple[EventCandidate, ...]:
        items = tuple(evidence)
        if not items:
            return ()
        # Strong loading/menu classification blocks generic gameplay event guesses.
        if any(
            item.tag is EvidenceTag.LOADING_SCREEN and item.confidence >= 0.80
            for item in items
        ) or any(
            item.tag is EvidenceTag.MENU_SCREEN and item.confidence >= 0.90
            for item in items
        ):
            return ()

        candidates: list[EventCandidate] = []
        for event_class, weights in _WEIGHTS.items():
            relevant = tuple(item for item in items if item.tag in weights)
            if not relevant:
                continue
            # Combine independent modalities while preventing repeated same-tag detections
            # from inflating the score without bound.
            best_by_tag: dict[EvidenceTag, Evidence] = {}
            for item in relevant:
                previous = best_by_tag.get(item.tag)
                if previous is None or item.confidence > previous.confidence:
                    best_by_tag[item.tag] = item
            confidence = min(1.0, sum(weights[tag] * item.confidence for tag, item in best_by_tag.items()))
            if confidence < self.thresholds[event_class]:
                continue
            timestamp = sum(item.timestamp * weights[tag] for tag, item in best_by_tag.items()) / max(
                sum(weights[tag] for tag in best_by_tag), 1e-9
            )
            labels = ", ".join(tag.value for tag in best_by_tag)
            candidates.append(EventCandidate(
                event_class, confidence, timestamp,
                tuple(best_by_tag.values()), f"Evidencias detectadas: {labels}",
            ))
        return tuple(sorted(candidates, key=lambda item: (item.timestamp, -item.confidence)))

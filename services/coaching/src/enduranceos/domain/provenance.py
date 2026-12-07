"""Provenance, freshness, and quality vocabulary shared by every domain value.

DATA_MODEL section 14: every displayed fact resolves to a kind, sources, definition, and
limitations. Kinds must not be presented as equivalent certainty.
"""

from dataclasses import dataclass, field
from enum import StrEnum


class ProvenanceKind(StrEnum):
    MEASURED = "measured"
    PROVIDER_SUMMARY = "provider_summary"
    CALCULATED = "calculated"
    ATHLETE_REPORTED = "athlete_reported"
    ESTIMATED = "estimated"
    INTERPRETED = "interpreted"


class Freshness(StrEnum):
    FRESH = "fresh"
    AGING = "aging"
    STALE = "stale"
    MISSING = "missing"


class Quality(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    ESTIMATED = "estimated"
    CONFLICTED = "conflicted"
    INVALID = "invalid"


@dataclass(frozen=True, slots=True)
class Provenance:
    kind: ProvenanceKind
    definition: str
    source_refs: tuple[str, ...] = ()
    quality: Quality = Quality.COMPLETE
    limitations: tuple[str, ...] = field(default_factory=tuple)


def freshness_for_age(age_hours: float | None, *, fresh_h: float, stale_h: float) -> Freshness:
    """Classify an observation age. ``None`` (no observation) is MISSING, never FRESH."""
    if age_hours is None:
        return Freshness.MISSING
    if age_hours < 0:
        # Future-dated observation: clock skew or bad data. Do not trust it.
        return Freshness.STALE
    if age_hours <= fresh_h:
        return Freshness.FRESH
    if age_hours <= stale_h:
        return Freshness.AGING
    return Freshness.STALE

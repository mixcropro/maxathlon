"""Shared scheduling vocabulary used by planning, strength interference, and adaptation.

Times are athlete-local wall-clock (date + optional time) because placement rules reason in
the athlete's day. Conversion to UTC happens at persistence/integration boundaries.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum

from enduranceos.domain.activity import Sport
from enduranceos.domain.strength.catalog import Level


class Phase(StrEnum):
    ONBOARDING = "onboarding"
    BASE = "base"
    BUILD = "build"
    RACE_SPECIFIC = "race_specific"
    PEAK = "peak"
    TAPER = "taper"
    RECOVERY = "recovery"
    TRANSITION = "transition"


class SessionKind(StrEnum):
    RECOVERY = "recovery"
    EASY = "easy"
    ENDURANCE = "endurance"
    LONG = "long"
    TEMPO = "tempo"
    THRESHOLD = "threshold"
    VO2 = "vo2"
    RACE_PACE = "race_pace"
    TECHNIQUE = "technique"
    BRICK = "brick"
    TEST = "test"
    RACE = "race"
    STRENGTH = "strength"
    MOBILITY = "mobility"


QUALITY_KINDS = frozenset(
    {
        SessionKind.TEMPO,
        SessionKind.THRESHOLD,
        SessionKind.VO2,
        SessionKind.RACE_PACE,
        SessionKind.TEST,
        SessionKind.RACE,
    }
)


class PlanSource(StrEnum):
    ENGINE = "engine"
    MANUAL = "manual"
    EXTERNAL_IMPORT = "external_import"  # e.g. MyWhoosh plan, spreadsheet, other coach


@dataclass(frozen=True, slots=True)
class StrengthDemand:
    lower: Level
    upper: Level
    novel: bool = False  # contains exercises the athlete has not done recently


@dataclass(frozen=True, slots=True)
class PlannedSession:
    id: str
    sport: Sport
    kind: SessionKind
    local_date: date
    duration_s: float
    start_local: time | None = None
    key: bool = False  # priority session whose quality should be protected
    strength: StrengthDemand | None = None
    source: PlanSource = PlanSource.ENGINE
    title: str = ""
    distance_m: float | None = None

    def __post_init__(self) -> None:
        if self.duration_s <= 0:
            raise ValueError("planned duration must be positive")
        if self.sport == Sport.STRENGTH and self.strength is None:
            raise ValueError("strength sessions require a demand profile")

    @property
    def is_key_or_quality(self) -> bool:
        return (
            self.key
            or self.kind in QUALITY_KINDS
            or self.kind
            in (
                SessionKind.LONG,
                SessionKind.BRICK,
            )
        )

    def start_dt(self) -> datetime | None:
        if self.start_local is None:
            return None
        return datetime.combine(self.local_date, self.start_local)

    def end_dt(self) -> datetime | None:
        start = self.start_dt()
        return None if start is None else start + timedelta(seconds=self.duration_s)


def hours_between_end_and_start(first: PlannedSession, second: PlannedSession) -> float | None:
    """Hours from ``first`` ending to ``second`` starting; None if times are unknown same-day."""
    end, start = first.end_dt(), second.start_dt()
    if end is not None and start is not None:
        return (start - end).total_seconds() / 3600.0
    days = (second.local_date - first.local_date).days
    if days == 0:
        return None
    # Unknown clock times: assume a conservative 12 h day gap per calendar day boundary.
    return days * 24.0 - 12.0

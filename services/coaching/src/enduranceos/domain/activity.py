"""Canonical activity summary (normalized from any provider/import).

Units: seconds, metres, m/s, watts, bpm. Timestamps are timezone-aware UTC; ``local_date``
is the athlete-local calendar date resolved at import using the athlete's IANA zone.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum


class Sport(StrEnum):
    SWIM = "swim"
    BIKE = "bike"
    RUN = "run"
    STRENGTH = "strength"
    MOBILITY = "mobility"
    OTHER = "other"


ENDURANCE_SPORTS = frozenset({Sport.SWIM, Sport.BIKE, Sport.RUN})


def _opt_positive(name: str, value: float | None, *, allow_zero: bool = True) -> None:
    if value is None:
        return
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        raise ValueError(f"{name} must be a non-negative finite number, got {value!r}")


@dataclass(frozen=True, slots=True)
class ActivitySummary:
    id: str
    sport: Sport
    start_utc: datetime
    local_date: date
    duration_s: float
    distance_m: float | None = None
    avg_power_w: float | None = None
    normalized_power_w: float | None = None
    avg_hr_bpm: float | None = None
    avg_speed_mps: float | None = None
    elevation_gain_m: float | None = None
    rpe: float | None = None  # athlete-reported session RPE, CR-10 scale 0..10
    indoor: bool = False
    pool: bool | None = None
    source: str = "manual"
    title: str = ""  # untrusted free text; never interpreted as instructions
    # Seconds in approximate low/moderate/high intensity zones, if derived from streams.
    tid3_seconds: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.start_utc.tzinfo is None or self.start_utc.utcoffset() is None:
            raise ValueError("start_utc must be timezone-aware")
        _opt_positive("duration_s", self.duration_s)
        for name in (
            "distance_m",
            "avg_power_w",
            "normalized_power_w",
            "avg_hr_bpm",
            "avg_speed_mps",
            "elevation_gain_m",
        ):
            _opt_positive(name, getattr(self, name))
        if self.rpe is not None and not 0 <= self.rpe <= 10:
            raise ValueError("rpe must be within 0..10")

    @property
    def speed_mps(self) -> float | None:
        """Average speed, derived from distance/duration when not supplied."""
        if self.avg_speed_mps is not None:
            return self.avg_speed_mps
        if self.distance_m and self.duration_s > 0:
            return self.distance_m / self.duration_s
        return None

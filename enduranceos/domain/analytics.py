"""Weekly volume, frequency, intensity distribution, and long-session progression."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from enduranceos.domain.activity import ActivitySummary, Sport
from enduranceos.domain.load import ThresholdAnchors, srpe_load, threshold_load


@dataclass(slots=True)
class SportWeek:
    sessions: int = 0
    duration_s: float = 0.0
    distance_m: float = 0.0
    threshold_load: float = 0.0
    srpe_load: float = 0.0
    unscored_sessions: int = 0
    longest_duration_s: float = 0.0
    longest_distance_m: float = 0.0


@dataclass(slots=True)
class WeekSummary:
    week_start: date
    by_sport: dict[Sport, SportWeek] = field(default_factory=dict)
    # Approximate 3-zone distribution from sessions that carry zone time (low/moderate/high).
    tid3_seconds: dict[str, float] = field(
        default_factory=lambda: {"low": 0.0, "moderate": 0.0, "high": 0.0}
    )
    tid3_coverage_s: float = 0.0  # endurance seconds that had zone data

    @property
    def total_duration_s(self) -> float:
        return sum(s.duration_s for s in self.by_sport.values())

    def tid3_fractions(self) -> dict[str, float] | None:
        total = sum(self.tid3_seconds.values())
        if total <= 0:
            return None
        return {k: v / total for k, v in self.tid3_seconds.items()}


def week_start_for(day: date, week_starts_on: int = 0) -> date:
    """Monday=0 .. Sunday=6 (athlete preference)."""
    return day - timedelta(days=(day.weekday() - week_starts_on) % 7)


def weekly_summaries(
    activities: Sequence[ActivitySummary],
    anchors: ThresholdAnchors,
    week_starts_on: int = 0,
) -> list[WeekSummary]:
    weeks: dict[date, WeekSummary] = {}
    for a in activities:
        ws = week_start_for(a.local_date, week_starts_on)
        week = weeks.setdefault(ws, WeekSummary(ws))
        sw = week.by_sport.setdefault(a.sport, SportWeek())
        sw.sessions += 1
        sw.duration_s += a.duration_s
        sw.distance_m += a.distance_m or 0.0
        sw.longest_duration_s = max(sw.longest_duration_s, a.duration_s)
        sw.longest_distance_m = max(sw.longest_distance_m, a.distance_m or 0.0)
        tl = threshold_load(a, anchors)
        if tl.value is None:
            if a.sport in (Sport.SWIM, Sport.BIKE, Sport.RUN):
                sw.unscored_sessions += 1
        else:
            sw.threshold_load += tl.value
        sl = srpe_load(a)
        if sl.value is not None:
            sw.srpe_load += sl.value
        if a.tid3_seconds:
            for k in ("low", "moderate", "high"):
                week.tid3_seconds[k] += a.tid3_seconds.get(k, 0.0)
            week.tid3_coverage_s += sum(a.tid3_seconds.values())
    return [weeks[k] for k in sorted(weeks)]


@dataclass(frozen=True, slots=True)
class Trend:
    first: float
    last: float
    change_percent: float | None
    points: int


def simple_trend(values: Sequence[float]) -> Trend | None:
    """First vs last over a window; None when fewer than two points (no fabricated trend)."""
    if len(values) < 2:
        return None
    first, last = values[0], values[-1]
    change = None if first == 0 else (last / first - 1.0) * 100.0
    return Trend(first, last, change, len(values))

"""Personal robust baselines (COACHING_ENGINE section 6, EVIDENCE EV-08/EV-09).

Median and MAD-scaled spread over a window, restricted to one source/method so unlike
statistics (e.g. nightly device HRV vs morning spot readings) are never merged.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

MAD_TO_SD = 1.4826


@dataclass(frozen=True, slots=True)
class Observation:
    day: date  # athlete-local date the value belongs to
    value: float
    source: str  # e.g. "garmin", "intervals", "manual"
    method: str  # e.g. "nightly_ln_rmssd", "morning_ln_rmssd", "resting_hr_daily"


@dataclass(frozen=True, slots=True)
class Baseline:
    median: float
    spread: float  # robust SD estimate (1.4826 x MAD), floored
    count: int
    window_start: date
    window_end: date
    source: str
    method: str


@dataclass(frozen=True, slots=True)
class BaselineStatus:
    baseline: Baseline | None
    reason: str  # "ok" | "no_data" | "insufficient_history" | "source_change_bridging"


def personal_baseline(
    observations: Sequence[Observation],
    today: date,
    *,
    window_days: int = 60,
    min_count: int = 14,
    exclude_recent_days: int = 0,
    spread_floor_fraction: float = 0.01,
) -> BaselineStatus:
    """Baseline from the most recent source/method only.

    ``exclude_recent_days`` keeps the evaluated period out of its own reference window.
    """
    window_end = today - timedelta(days=exclude_recent_days)
    window_start = today - timedelta(days=window_days)
    in_window = [o for o in observations if window_start <= o.day <= window_end]
    if not in_window:
        return BaselineStatus(None, "no_data")
    latest = max(in_window, key=lambda o: o.day)
    same = [o for o in in_window if (o.source, o.method) == (latest.source, latest.method)]
    if len(same) < min_count:
        changed = len(same) < len(in_window)
        return BaselineStatus(None, "source_change_bridging" if changed else "insufficient_history")
    values = [o.value for o in same]
    med = statistics.median(values)
    mad = statistics.median(abs(v - med) for v in values)
    spread = max(MAD_TO_SD * mad, abs(med) * spread_floor_fraction, 1e-9)
    return BaselineStatus(
        Baseline(med, spread, len(same), window_start, window_end, latest.source, latest.method),
        "ok",
    )


def rolling_mean(
    observations: Sequence[Observation],
    today: date,
    *,
    days: int = 7,
    min_count: int = 4,
    source: str | None = None,
    method: str | None = None,
) -> float | None:
    """Mean of the last ``days`` (inclusive of today). None when coverage is insufficient."""
    lo = today - timedelta(days=days - 1)
    vals = [
        o.value
        for o in observations
        if lo <= o.day <= today
        and (source is None or o.source == source)
        and (method is None or o.method == method)
    ]
    if len(vals) < min_count:
        return None
    return sum(vals) / len(vals)

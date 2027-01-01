"""Activity deduplication (GARMIN_AND_DATA_INTEGRATIONS section 8). Never destructive.

Layers: exact source id -> identical checksum -> similarity (same sport, start within
tolerance, duration/distance within tolerance). Ambiguous matches go to athlete review.
The classification is symmetric for two candidates (property-tested).
"""

from dataclasses import dataclass
from enum import StrEnum

from maxathlon.domain.activity import ActivitySummary

DEDUPE_VERSION = "dedupe_v1"


class Match(StrEnum):
    SAME_SOURCE = "same_source"  # same provider record: update, not new
    DUPLICATE = "duplicate"  # identical file/content
    LIKELY_SAME = "likely_same"  # link as another source of one logical activity
    AMBIGUOUS = "ambiguous"  # needs athlete review; keep separate
    DIFFERENT = "different"


@dataclass(frozen=True, slots=True)
class Fingerprint:
    activity: ActivitySummary
    source_key: str | None = None  # provider:account:external_id
    checksum: str | None = None


def _rel_diff(a: float, b: float) -> float:
    m = max(abs(a), abs(b))
    return 0.0 if m == 0 else abs(a - b) / m


def classify(
    a: Fingerprint,
    b: Fingerprint,
    *,
    start_tolerance_s: float = 180.0,
    ambiguous_window_s: float = 1800.0,
    duration_tolerance: float = 0.05,
    distance_tolerance: float = 0.03,
) -> Match:
    if a.source_key and a.source_key == b.source_key:
        return Match.SAME_SOURCE
    if a.checksum and a.checksum == b.checksum:
        return Match.DUPLICATE
    x, y = a.activity, b.activity
    gap = abs((x.start_utc - y.start_utc).total_seconds())
    if gap > ambiguous_window_s:
        return Match.DIFFERENT
    if x.sport != y.sport:
        return Match.AMBIGUOUS if gap <= start_tolerance_s else Match.DIFFERENT
    dur_ok = _rel_diff(x.duration_s, y.duration_s) <= duration_tolerance
    # Indoor virtual rides/runs (e.g. MyWhoosh vs Garmin Edge) have different virtual distances.
    dist_ok = (
        x.indoor
        or y.indoor
        or x.distance_m is None
        or y.distance_m is None
        or x.distance_m <= 0
        or y.distance_m <= 0
        or _rel_diff(x.distance_m, y.distance_m) <= distance_tolerance
    )
    if gap <= start_tolerance_s and dur_ok and dist_ok:
        return Match.LIKELY_SAME
    overlap = min(
        x.start_utc.timestamp() + x.duration_s, y.start_utc.timestamp() + y.duration_s
    ) - max(x.start_utc.timestamp(), y.start_utc.timestamp())
    return Match.AMBIGUOUS if overlap > 0 else Match.DIFFERENT

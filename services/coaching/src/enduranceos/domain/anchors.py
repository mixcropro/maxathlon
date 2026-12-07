"""Physiological anchors, estimators, and named/versioned zone models.

Anchors carry method, date, and provenance. Estimators always return ESTIMATED provenance
and must be confirmed by the athlete before replacing a measured anchor.

Formulas:
- Daniels & Gilbert (Daniels' Running Formula):
    VO2(v)       = -4.60 + 0.182258 v + 0.000104 v^2           (v in m/min)
    %VO2max(t)   = 0.8 + 0.1894393 e^(-0.012778 t) + 0.2989558 e^(-0.1932605 t)  (t in min)
    VDOT         = VO2(v) / %VO2max(t)
  Valid for maximal race efforts of roughly 1.5 km to marathon on flat terrain.
- Riegel: t2 = t1 * (d2/d1)^1.06 (a coarse equivalence; less valid beyond 2x distance change).
- FTP from 20-minute maximal test: 0.95 x mean power (protocol-dependent estimate).
- FTP from ramp test: 0.75 x best 1-minute power (protocol-dependent estimate).
- CSS (critical swim speed): (400 - 200) / (t400 - t200) m/s from maximal 400 m and 200 m.
"""

import math
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from enduranceos.domain.provenance import Freshness, Provenance, ProvenanceKind, Quality

DANIELS_VERSION = "daniels_gilbert_v1"


class AnchorType(StrEnum):
    FTP = "ftp"
    BIKE_LTHR = "bike_lthr"
    RUN_LTHR = "run_lthr"
    MAX_HR = "max_hr"
    RUN_THRESHOLD_SPEED = "run_threshold_speed"  # m/s
    CSS = "css"  # m/s
    VDOT = "vdot_estimate"


ANCHOR_UNITS: dict[AnchorType, str] = {
    AnchorType.FTP: "W",
    AnchorType.BIKE_LTHR: "bpm",
    AnchorType.RUN_LTHR: "bpm",
    AnchorType.MAX_HR: "bpm",
    AnchorType.RUN_THRESHOLD_SPEED: "m/s",
    AnchorType.CSS: "m/s",
    AnchorType.VDOT: "ml/kg/min-equivalent",
}

# Default validity before a retest/re-estimate is suggested (configurable policy).
DEFAULT_VALIDITY_DAYS: dict[AnchorType, int] = {
    AnchorType.FTP: 90,
    AnchorType.BIKE_LTHR: 180,
    AnchorType.RUN_LTHR: 180,
    AnchorType.MAX_HR: 365,
    AnchorType.RUN_THRESHOLD_SPEED: 120,
    AnchorType.CSS: 90,
    AnchorType.VDOT: 120,
}


@dataclass(frozen=True, slots=True)
class Anchor:
    type: AnchorType
    value: float
    method: str
    measured_on: date
    provenance: Provenance
    confirmed_by_athlete: bool = False

    @property
    def unit(self) -> str:
        return ANCHOR_UNITS[self.type]

    def age_days(self, today: date) -> int:
        return (today - self.measured_on).days

    def freshness(self, today: date, validity_days: int | None = None) -> Freshness:
        limit = validity_days if validity_days is not None else DEFAULT_VALIDITY_DAYS[self.type]
        age = self.age_days(today)
        if age < 0:
            return Freshness.STALE
        if age <= limit * 0.75:
            return Freshness.FRESH
        if age <= limit:
            return Freshness.AGING
        return Freshness.STALE


_METHOD_RANK = {"lab_test": 0, "field_test": 1, "race": 2, "estimate": 3, "self_reported": 4}


def select_anchor(candidates: list[Anchor], anchor_type: AnchorType, today: date) -> Anchor | None:
    """Pick the most trustworthy usable anchor: non-stale first, then method, then recency.

    Unconfirmed estimates are only used when nothing else is non-stale. Returns ``None``
    rather than inventing a value.
    """
    pool = [a for a in candidates if a.type == anchor_type and a.measured_on <= today]
    if not pool:
        return None

    def key(a: Anchor) -> tuple[int, int, int, int]:
        stale = a.freshness(today) == Freshness.STALE
        unconfirmed_estimate = a.provenance.kind == ProvenanceKind.ESTIMATED and not (
            a.confirmed_by_athlete
        )
        return (
            int(stale),
            int(unconfirmed_estimate),
            _METHOD_RANK.get(a.method, 5),
            a.age_days(today),
        )

    return min(pool, key=key)


# ---------------------------------------------------------------- Daniels / VDOT


def _vo2_cost(v_m_per_min: float) -> float:
    return -4.60 + 0.182258 * v_m_per_min + 0.000104 * v_m_per_min**2


def _fraction_sustainable(t_min: float) -> float:
    return 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)


def _velocity_for_vo2(vo2: float) -> float:
    """Invert the oxygen-cost quadratic for v (m/min)."""
    a, b, c = 0.000104, 0.182258, -4.60 - vo2
    return (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)


MIN_VDOT_DISTANCE_M = 1500.0
MAX_VDOT_DISTANCE_M = 42195.0


def vdot_from_race(distance_m: float, time_s: float) -> float:
    """Daniels VDOT from a maximal race effort. Raises for out-of-model inputs."""
    if not MIN_VDOT_DISTANCE_M <= distance_m <= MAX_VDOT_DISTANCE_M:
        raise ValueError("VDOT model is valid for 1500 m to marathon distance")
    if not math.isfinite(time_s) or time_s <= 0:
        raise ValueError("time must be positive")
    t_min = time_s / 60.0
    v = distance_m / t_min
    vdot = _vo2_cost(v) / _fraction_sustainable(t_min)
    if not 20.0 <= vdot <= 90.0:
        raise ValueError(f"implausible VDOT {vdot:.1f}; check distance/time units")
    return vdot


def race_time_for_vdot(vdot: float, distance_m: float) -> float:
    """Equivalent maximal race time (s) for a VDOT, by bisection (monotone in time)."""
    if not MIN_VDOT_DISTANCE_M <= distance_m <= MAX_VDOT_DISTANCE_M:
        raise ValueError("VDOT model is valid for 1500 m to marathon distance")
    lo, hi = 60.0, 60.0 * 600.0  # 1 min .. 10 h
    for _ in range(100):
        mid = (lo + hi) / 2
        t_min = mid / 60.0
        implied = _vo2_cost(distance_m / t_min) / _fraction_sustainable(t_min)
        # Longer time -> lower implied VDOT.
        if implied > vdot:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def speed_at_vdot_fraction(vdot: float, fraction: float) -> float:
    """Running speed (m/s) at a fraction of VDOT oxygen uptake."""
    return _velocity_for_vo2(vdot * fraction) / 60.0


@dataclass(frozen=True, slots=True)
class RunTrainingPaces:
    """Daniels-style training speeds in m/s. Ranges are (slow, fast)."""

    vdot: float
    easy: tuple[float, float]
    marathon: float
    threshold: float
    interval: float
    repetition: float


def run_training_paces(vdot: float) -> RunTrainingPaces:
    return RunTrainingPaces(
        vdot=vdot,
        # 62-70% reproduces the published Daniels table easy range (EVIDENCE EV-14).
        easy=(speed_at_vdot_fraction(vdot, 0.62), speed_at_vdot_fraction(vdot, 0.70)),
        marathon=MAX_VDOT_DISTANCE_M / race_time_for_vdot(vdot, MAX_VDOT_DISTANCE_M),
        threshold=speed_at_vdot_fraction(vdot, 0.88),
        interval=speed_at_vdot_fraction(vdot, 0.975),
        repetition=speed_at_vdot_fraction(vdot, 1.05),
    )


def riegel_predict(time_s: float, distance_m: float, target_distance_m: float) -> float:
    if time_s <= 0 or distance_m <= 0 or target_distance_m <= 0:
        raise ValueError("inputs must be positive")
    return float(time_s * (target_distance_m / distance_m) ** 1.06)


# ---------------------------------------------------------------- anchor estimators


def _estimate(
    anchor_type: AnchorType,
    value: float,
    on: date,
    definition: str,
    *lim: str,
    refs: tuple[str, ...] = (),
) -> Anchor:
    return Anchor(
        type=anchor_type,
        value=value,
        method="estimate",
        measured_on=on,
        provenance=Provenance(
            kind=ProvenanceKind.ESTIMATED,
            definition=definition,
            source_refs=refs,
            quality=Quality.ESTIMATED,
            limitations=tuple(lim),
        ),
    )


def estimate_run_anchors_from_race(
    distance_m: float, time_s: float, on: date, source_ref: str | None = None
) -> tuple[Anchor, Anchor]:
    """VDOT and threshold speed from a race. Requires athlete confirmation before use."""
    vdot = vdot_from_race(distance_m, time_s)
    lim = (
        "assumes a maximal effort on flat terrain in mild conditions",
        "single performance; day-to-day variation applies",
    )
    refs = (source_ref,) if source_ref else ()
    v = _estimate(AnchorType.VDOT, vdot, on, DANIELS_VERSION, *lim, refs=refs)
    t = _estimate(
        AnchorType.RUN_THRESHOLD_SPEED,
        speed_at_vdot_fraction(vdot, 0.88),
        on,
        f"{DANIELS_VERSION}:threshold_0.88",
        *lim,
        refs=refs,
    )
    return v, t


def estimate_ftp_from_20min(mean_power_w: float, on: date) -> Anchor:
    if not 30 <= mean_power_w <= 700:
        raise ValueError("implausible 20-minute power")
    return _estimate(
        AnchorType.FTP,
        0.95 * mean_power_w,
        on,
        "ftp_20min_x0.95_v1",
        "assumes a paced maximal 20-minute effort",
        "the 0.95 factor varies between individuals",
    )


def estimate_ftp_from_ramp(best_1min_power_w: float, on: date) -> Anchor:
    if not 50 <= best_1min_power_w <= 1000:
        raise ValueError("implausible ramp power")
    return _estimate(
        AnchorType.FTP,
        0.75 * best_1min_power_w,
        on,
        "ftp_ramp_x0.75_v1",
        "ramp tests overestimate FTP for anaerobically strong riders",
    )


def css_from_tests(t400_s: float, t200_s: float) -> float:
    """Critical swim speed in m/s from maximal 400 m and 200 m times."""
    if t200_s <= 0 or t400_s <= t200_s or t400_s > 3 * t200_s:
        raise ValueError("expect 200 m < 400 m time and 400 m within 3x the 200 m time")
    return 200.0 / (t400_s - t200_s)


def estimate_css(t400_s: float, t200_s: float, on: date) -> Anchor:
    """CSS calculated from measured test times (field test, not a population estimate)."""
    return Anchor(
        type=AnchorType.CSS,
        value=css_from_tests(t400_s, t200_s),
        method="field_test",
        measured_on=on,
        provenance=Provenance(
            kind=ProvenanceKind.CALCULATED,
            definition="css_400_200_v1",
            limitations=("requires paced maximal efforts in the same session/pool",),
        ),
    )


# ---------------------------------------------------------------- zone models


@dataclass(frozen=True, slots=True)
class Zone:
    label: str
    low: float  # inclusive fraction of anchor
    high: float | None  # exclusive upper fraction; None = open


@dataclass(frozen=True, slots=True)
class ZoneModel:
    key: str
    version: str
    anchor: AnchorType
    zones: tuple[Zone, ...]

    def zone_for(self, value: float, anchor_value: float) -> Zone:
        if anchor_value <= 0:
            raise ValueError("anchor must be positive")
        frac = value / anchor_value
        for z in self.zones:
            if frac >= z.low and (z.high is None or frac < z.high):
                return z
        return self.zones[0]

    def bounds(self, anchor_value: float) -> list[tuple[str, float, float | None]]:
        return [
            (z.label, z.low * anchor_value, None if z.high is None else z.high * anchor_value)
            for z in self.zones
        ]


POWER_ZONES_7 = ZoneModel(
    key="power_7zone",
    version="1",
    anchor=AnchorType.FTP,
    zones=(
        Zone("Z1 active recovery", 0.0, 0.56),
        Zone("Z2 endurance", 0.56, 0.76),
        Zone("Z3 tempo", 0.76, 0.91),
        Zone("Z4 threshold", 0.91, 1.06),
        Zone("Z5 VO2max", 1.06, 1.21),
        Zone("Z6 anaerobic", 1.21, 1.51),
        Zone("Z7 neuromuscular", 1.51, None),
    ),
)

RUN_HR_ZONES_LTHR = ZoneModel(
    key="run_hr_lthr_7zone",
    version="1",
    anchor=AnchorType.RUN_LTHR,
    zones=(
        Zone("Z1 recovery", 0.0, 0.85),
        Zone("Z2 aerobic", 0.85, 0.90),
        Zone("Z3 tempo", 0.90, 0.95),
        Zone("Z4 sub-threshold", 0.95, 1.00),
        Zone("Z5a threshold", 1.00, 1.03),
        Zone("Z5b aerobic capacity", 1.03, 1.07),
        Zone("Z5c anaerobic", 1.07, None),
    ),
)

BIKE_HR_ZONES_LTHR = ZoneModel(
    key="bike_hr_lthr_7zone",
    version="1",
    anchor=AnchorType.BIKE_LTHR,
    zones=(
        Zone("Z1 recovery", 0.0, 0.81),
        Zone("Z2 aerobic", 0.81, 0.90),
        Zone("Z3 tempo", 0.90, 0.94),
        Zone("Z4 sub-threshold", 0.94, 1.00),
        Zone("Z5a threshold", 1.00, 1.03),
        Zone("Z5b aerobic capacity", 1.03, 1.07),
        Zone("Z5c anaerobic", 1.07, None),
    ),
)

# Approximate 3-zone (low / moderate / high) model for intensity-distribution analytics.
# LT1 is rarely measured, so the low/moderate boundary is an approximation and labelled as such.
TID3_BY_ANCHOR: dict[AnchorType, ZoneModel] = {
    AnchorType.FTP: ZoneModel(
        "tid3_power",
        "1",
        AnchorType.FTP,
        (Zone("low", 0.0, 0.80), Zone("moderate", 0.80, 1.00), Zone("high", 1.00, None)),
    ),
    AnchorType.RUN_THRESHOLD_SPEED: ZoneModel(
        "tid3_run_speed",
        "1",
        AnchorType.RUN_THRESHOLD_SPEED,
        (Zone("low", 0.0, 0.87), Zone("moderate", 0.87, 1.00), Zone("high", 1.00, None)),
    ),
    AnchorType.RUN_LTHR: ZoneModel(
        "tid3_run_hr",
        "1",
        AnchorType.RUN_LTHR,
        (Zone("low", 0.0, 0.88), Zone("moderate", 0.88, 1.00), Zone("high", 1.00, None)),
    ),
    AnchorType.BIKE_LTHR: ZoneModel(
        "tid3_bike_hr",
        "1",
        AnchorType.BIKE_LTHR,
        (Zone("low", 0.0, 0.85), Zone("moderate", 0.85, 1.00), Zone("high", 1.00, None)),
    ),
    AnchorType.CSS: ZoneModel(
        "tid3_swim_speed",
        "1",
        AnchorType.CSS,
        (Zone("low", 0.0, 0.92), Zone("moderate", 0.92, 1.00), Zone("high", 1.00, None)),
    ),
}

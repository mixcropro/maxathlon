"""Training-load metrics. Context, not oracles (COACHING_ENGINE section 5, EVIDENCE EV-11).

Threshold-normalized ("TSS-family") load: 100 points = 1 hour at the athlete's threshold.
- Bike:  hours x IF^2 x 100, IF = NP / FTP                     (bike_power_tss_v1)
- Run:   hours x IF^2 x 100, IF = avg speed / threshold speed   (run_threshold_load_v1)
- Swim:  hours x IF^3 x 100, IF = avg speed / CSS               (swim_css_load_v1)
Summing these across sports is a convention with limitations (different tissue/systemic
cost per point). Session-RPE load (minutes x CR-10 RPE) is a separate series and is never
added to threshold load.

Rounding: functions return unrounded floats; presentation rounds to 1 decimal. ``None``
means "not computable" and is never coerced to zero.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from enduranceos.domain.activity import ActivitySummary, Sport
from enduranceos.domain.provenance import Provenance, ProvenanceKind, Quality

MAX_PLAUSIBLE_IF = 1.5
LONG_SESSION_S = 20 * 60


class LoadModel(StrEnum):
    BIKE_POWER_TSS = "bike_power_tss_v1"
    RUN_THRESHOLD = "run_threshold_load_v1"
    SWIM_CSS = "swim_css_load_v1"
    SRPE = "srpe_v1"


@dataclass(frozen=True, slots=True)
class LoadResult:
    value: float | None
    model: LoadModel | None
    provenance: Provenance | None = None
    intensity_factor: float | None = None
    reason: str | None = None  # why value is None


@dataclass(frozen=True, slots=True)
class ThresholdAnchors:
    """Anchor values valid on the activity date (already selected for freshness)."""

    ftp_w: float | None = None
    run_threshold_speed_mps: float | None = None
    css_mps: float | None = None
    limitations: tuple[str, ...] = ()


def normalized_power(power_w: Sequence[float | None], sample_s: float = 1.0) -> float | None:
    """Normalized power: 4th root of the mean of 4th powers of a 30 s rolling mean.

    Gaps (``None``) are treated as 0 W (coasting/stopped), the common convention; callers
    should strip long pauses before calling. Returns None for < 30 s of data.
    """
    window = max(1, round(30.0 / sample_s))
    if len(power_w) < window:
        return None
    values = [0.0 if p is None else max(0.0, p) for p in power_w]
    rolling_sum = sum(values[:window])
    fourth: list[float] = [(rolling_sum / window) ** 4]
    for i in range(window, len(values)):
        rolling_sum += values[i] - values[i - window]
        fourth.append((max(0.0, rolling_sum) / window) ** 4)
    return float((sum(fourth) / len(fourth)) ** 0.25)


def _threshold_load(hours: float, intensity: float, exponent: int) -> float:
    return hours * intensity**exponent * 100.0


@dataclass(frozen=True, slots=True)
class _Intensity:
    value: float
    model: LoadModel
    exponent: int
    limitation: str | None = None
    quality: Quality = Quality.COMPLETE


def _bike_intensity(a: ActivitySummary, anchors: ThresholdAnchors) -> _Intensity | str:
    if not anchors.ftp_w:
        return "no_ftp"
    if a.normalized_power_w is not None:
        return _Intensity(a.normalized_power_w / anchors.ftp_w, LoadModel.BIKE_POWER_TSS, 2)
    if a.avg_power_w is None:
        return "no_power"
    return _Intensity(
        a.avg_power_w / anchors.ftp_w,
        LoadModel.BIKE_POWER_TSS,
        2,
        "average power used in place of NP; underestimates variable rides",
        Quality.PARTIAL,
    )


def _run_intensity(a: ActivitySummary, anchors: ThresholdAnchors) -> _Intensity | str:
    if not anchors.run_threshold_speed_mps:
        return "no_run_threshold"
    if a.speed_mps is None:
        return "no_speed"
    return _Intensity(
        a.speed_mps / anchors.run_threshold_speed_mps,
        LoadModel.RUN_THRESHOLD,
        2,
        "average speed is not grade-adjusted; hilly runs are underestimated",
    )


def _swim_intensity(a: ActivitySummary, anchors: ThresholdAnchors) -> _Intensity | str:
    if not anchors.css_mps:
        return "no_css"
    if a.speed_mps is None:
        return "no_speed"
    return _Intensity(
        a.speed_mps / anchors.css_mps,
        LoadModel.SWIM_CSS,
        3,
        "average speed includes rest intervals when the source does not split them",
    )


_INTENSITY_BY_SPORT = {
    Sport.BIKE: _bike_intensity,
    Sport.RUN: _run_intensity,
    Sport.SWIM: _swim_intensity,
}


def threshold_load(activity: ActivitySummary, anchors: ThresholdAnchors) -> LoadResult:
    if activity.duration_s <= 0:
        return LoadResult(None, None, reason="no_duration")
    fn = _INTENSITY_BY_SPORT.get(activity.sport)
    if fn is None:
        return LoadResult(None, None, reason="no_threshold_model_for_sport")
    resolved = fn(activity, anchors)
    if isinstance(resolved, str):
        return LoadResult(None, None, reason=resolved)
    intensity, model = resolved.value, resolved.model
    lim = list(anchors.limitations)
    if resolved.limitation:
        lim.append(resolved.limitation)
    if not math.isfinite(intensity) or intensity <= 0:
        return LoadResult(None, model, reason="invalid_intensity")
    if intensity > MAX_PLAUSIBLE_IF and activity.duration_s >= LONG_SESSION_S:
        return LoadResult(None, model, intensity_factor=intensity, reason="implausible_intensity")
    return LoadResult(
        value=_threshold_load(activity.duration_s / 3600.0, intensity, resolved.exponent),
        model=model,
        intensity_factor=intensity,
        provenance=Provenance(
            kind=ProvenanceKind.CALCULATED,
            definition=model.value,
            source_refs=(f"activity:{activity.id}",),
            quality=resolved.quality,
            limitations=tuple(lim),
        ),
    )


def srpe_load(activity: ActivitySummary) -> LoadResult:
    """Session-RPE load = duration (min) x CR-10 RPE. Requires an athlete-reported RPE."""
    if activity.rpe is None:
        return LoadResult(None, None, reason="no_rpe")
    return LoadResult(
        value=activity.duration_s / 60.0 * activity.rpe,
        model=LoadModel.SRPE,
        provenance=Provenance(
            kind=ProvenanceKind.CALCULATED,
            definition=LoadModel.SRPE.value,
            source_refs=(f"activity:{activity.id}",),
            limitations=("depends on athlete-reported RPE",),
        ),
    )


# ---------------------------------------------------------------- daily aggregation / PMC


@dataclass(frozen=True, slots=True)
class DayLoad:
    load: float
    activities: int
    unscored_activities: int  # activities whose load could not be computed


def daily_threshold_loads(
    activities: Sequence[ActivitySummary],
    anchors_for: Mapping[date, ThresholdAnchors] | ThresholdAnchors,
) -> dict[date, DayLoad]:
    """Aggregate threshold load per athlete-local date. Unscored activities are counted."""
    out: dict[date, DayLoad] = {}
    for a in activities:
        anchors = (
            anchors_for
            if isinstance(anchors_for, ThresholdAnchors)
            else anchors_for.get(a.local_date, ThresholdAnchors())
        )
        res = threshold_load(a, anchors)
        prev = out.get(a.local_date, DayLoad(0.0, 0, 0))
        out[a.local_date] = DayLoad(
            load=prev.load + (res.value or 0.0),
            activities=prev.activities + 1,
            unscored_activities=prev.unscored_activities
            + (1 if res.value is None and a.sport != Sport.MOBILITY else 0),
        )
    return out


@dataclass(frozen=True, slots=True)
class PmcPoint:
    day: date
    load: float
    ctl: float
    atl: float
    tsb: float  # previous-day CTL - previous-day ATL
    incomplete: bool  # day contained unscored activities
    warming_up: bool  # fewer than ctl_tau days of history; CTL underestimates


def ewma_k(tau_days: float) -> float:
    if tau_days <= 0:
        raise ValueError("tau must be positive")
    return 1.0 - math.exp(-1.0 / tau_days)


def performance_management(
    daily: Mapping[date, DayLoad],
    start: date,
    end: date,
    *,
    ctl_tau: float = 42.0,
    atl_tau: float = 7.0,
    ctl0: float = 0.0,
    atl0: float = 0.0,
) -> list[PmcPoint]:
    """EWMA chronic (CTL) / acute (ATL) load and form (TSB). Formula version pmc_ewma_v1.

    Days without activities contribute zero load (rest). Days whose activities could not be
    scored are flagged ``incomplete`` so the UI shows the series as partial.
    """
    if end < start:
        raise ValueError("end before start")
    kc, ka = ewma_k(ctl_tau), ewma_k(atl_tau)
    ctl, atl = ctl0, atl0
    points: list[PmcPoint] = []
    day, i = start, 0
    while day <= end:
        d = daily.get(day)
        load = d.load if d else 0.0
        tsb = ctl - atl
        ctl += kc * (load - ctl)
        atl += ka * (load - atl)
        points.append(
            PmcPoint(
                day=day,
                load=load,
                ctl=ctl,
                atl=atl,
                tsb=tsb,
                incomplete=bool(d and d.unscored_activities),
                warming_up=i < ctl_tau and ctl0 == 0.0,
            )
        )
        day += timedelta(days=1)
        i += 1
    return points


# ---------------------------------------------------------------- stream analytics


def mean_max(
    values: Sequence[float | None], duration_s: int, sample_s: float = 1.0
) -> float | None:
    """Best rolling mean over ``duration_s`` (power-duration curve point). Gaps count as 0."""
    n = max(1, round(duration_s / sample_s))
    if len(values) < n:
        return None
    vals = [0.0 if v is None else v for v in values]
    s = sum(vals[:n])
    best = s
    for i in range(n, len(vals)):
        s += vals[i] - vals[i - n]
        best = max(best, s)
    return best / n


@dataclass(frozen=True, slots=True)
class DecouplingResult:
    eligible: bool
    reasons: tuple[str, ...]
    ef_first: float | None = None
    ef_second: float | None = None
    ef_change_percent: float | None = None  # negative = efficiency fell (cardiac drift)


def aerobic_decoupling(
    output: Sequence[float | None],
    hr: Sequence[float | None],
    *,
    sample_s: float = 1.0,
    warmup_s: float = 600.0,
    min_analysis_s: float = 2400.0,
    min_coverage: float = 0.9,
    max_cv: float = 0.20,
    max_stopped_fraction: float = 0.10,
) -> DecouplingResult:
    """Efficiency-factor change between halves after warm-up (decoupling_v1).

    ``output`` is power (bike) or speed (run). Eligibility requires a long, steady,
    continuous effort with good HR coverage; otherwise the result is ineligible with reasons.
    """
    if len(output) != len(hr):
        raise ValueError("output and hr streams must align")
    skip = round(warmup_s / sample_s)
    pairs = list(zip(output[skip:], hr[skip:], strict=True))
    reasons: list[str] = []
    if len(pairs) * sample_s < min_analysis_s:
        reasons.append("too_short")
        return DecouplingResult(False, tuple(reasons))
    valid = [(o, h) for o, h in pairs if o is not None and h is not None and h > 0]
    if len(valid) < min_coverage * len(pairs):
        reasons.append("insufficient_hr_or_output_coverage")
    stopped = sum(1 for o, _ in valid if o <= 0)
    if valid and stopped > max_stopped_fraction * len(valid):
        reasons.append("too_many_stops")
    moving = [o for o, _ in valid if o > 0]
    if moving:
        mean = sum(moving) / len(moving)
        sd = math.sqrt(sum((o - mean) ** 2 for o in moving) / len(moving))
        if mean <= 0 or sd / mean > max_cv:
            reasons.append("not_steady")
    else:
        reasons.append("no_output")
    if reasons:
        return DecouplingResult(False, tuple(reasons))
    half = len(pairs) // 2

    def ef(seg: Sequence[tuple[float | None, float | None]]) -> float:
        pts = [(o, h) for o, h in seg if o is not None and h is not None and h > 0 and o > 0]
        return (sum(o for o, _ in pts) / len(pts)) / (sum(h for _, h in pts) / len(pts))

    first, second = ef(pairs[:half]), ef(pairs[half:])
    return DecouplingResult(True, (), first, second, (second / first - 1.0) * 100.0)


# ---------------------------------------------------------------- run progression check


@dataclass(frozen=True, slots=True)
class RunSpikeCheck:
    flagged: bool | None  # None = cannot assess (no recent runs)
    longest_recent_m: float | None
    ratio: float | None
    reason_code: str


def run_session_spike(
    planned_distance_m: float,
    recent_runs: Sequence[ActivitySummary],
    on: date,
    *,
    window_days: int = 30,
    factor: float = 1.10,
) -> RunSpikeCheck:
    """Flag a single run exceeding ``factor`` x the longest run in the prior window (EV-05)."""
    lo = on - timedelta(days=window_days)
    distances = [
        r.distance_m
        for r in recent_runs
        if r.sport == Sport.RUN and r.distance_m and lo <= r.local_date < on
    ]
    if not distances:
        return RunSpikeCheck(None, None, None, "RUN_NO_RECENT_HISTORY")
    longest = max(distances)
    ratio = planned_distance_m / longest
    if ratio > factor:
        return RunSpikeCheck(True, longest, ratio, "RUN_SINGLE_SESSION_SPIKE")
    return RunSpikeCheck(False, longest, ratio, "RUN_WITHIN_RECENT_LONGEST")

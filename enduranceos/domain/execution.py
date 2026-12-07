"""Recognise completed training: match activities to planned workouts and judge execution.

Matching: same athlete-local day and same sport family; the closest duration wins. An
activity with no plausible plan is "unplanned" (it still counts in training load).

Execution: compares what was done with what was planned:
- duration: actual / planned
- intensity: session intensity factor from power (NP/FTP), pace (speed/threshold) or heart
  rate (avg HR/LTHR), compared with the expected range for the session type.
The verdict is a coaching observation, not a judgement: e.g. an easy ride done too hard is
worth knowing because it costs recovery for the next key session.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from enduranceos.domain.activity import ActivitySummary, Sport

MATCHING_VERSION = "match_v1"

# Expected whole-session intensity (fraction of threshold) by planned session kind.
# Interval sessions average lower than their work intervals; ranges are deliberately wide.
EXPECTED_IF = {
    "recovery": (0.40, 0.62),
    "easy": (0.50, 0.78),
    "endurance": (0.55, 0.78),
    "long": (0.55, 0.80),
    "technique": (0.40, 0.80),
    "tempo": (0.72, 0.90),
    "threshold": (0.78, 0.97),
    "vo2": (0.75, 0.98),
    "race_pace": (0.70, 0.95),
    "brick": (0.70, 0.95),
}
HR_EXPECTED = {  # fraction of lactate-threshold heart rate (approximate)
    "recovery": (0.60, 0.82),
    "easy": (0.65, 0.88),
    "endurance": (0.68, 0.89),
    "long": (0.68, 0.90),
    "technique": (0.55, 0.90),
    "tempo": (0.84, 0.96),
    "threshold": (0.87, 1.02),
    "vo2": (0.85, 1.03),
    "race_pace": (0.82, 0.99),
    "brick": (0.82, 0.99),
}


@dataclass(frozen=True, slots=True)
class PlannedRef:
    workout_id: int
    day: date
    sport: Sport
    kind: str
    duration_s: float
    already_matched: bool = False


def match(activity: ActivitySummary, planned: Sequence[PlannedRef]) -> PlannedRef | None:
    """Best planned workout for an activity, or None (unplanned)."""
    candidates = [
        p
        for p in planned
        if p.day == activity.local_date and p.sport == activity.sport and not p.already_matched
    ]
    if not candidates:
        return None

    def distance(p: PlannedRef) -> float:
        return abs(activity.duration_s - p.duration_s) / max(p.duration_s, 60.0)

    best = min(candidates, key=distance)
    # A 10-minute jog doesn't complete a 2-hour long run, but it is still that session done
    # partially; only reject wildly different durations (likely a different session).
    ratio = activity.duration_s / max(best.duration_s, 60.0)
    return best if 0.25 <= ratio <= 3.0 else None


@dataclass(frozen=True, slots=True)
class Execution:
    verdict: str  # on_target | shorter | longer | harder | easier | partial | no_intensity_data
    duration_ratio: float
    intensity: float | None  # session intensity factor (fraction of threshold)
    intensity_basis: str | None  # power | pace | heart_rate
    expected: tuple[float, float] | None
    summary: str
    reason_codes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def completed(self) -> bool:
        return self.verdict != "partial"


@dataclass(frozen=True, slots=True)
class Anchors:
    ftp_w: float | None = None
    run_threshold_mps: float | None = None
    css_mps: float | None = None
    lthr_bpm: float | None = None


def _intensity(
    a: ActivitySummary, kind: str, anchors: Anchors
) -> tuple[float, str, tuple[float, float]] | None:
    expected = EXPECTED_IF.get(kind, (0.5, 0.9))
    if a.sport == Sport.BIKE and anchors.ftp_w and (a.normalized_power_w or a.avg_power_w):
        return (a.normalized_power_w or a.avg_power_w or 0) / anchors.ftp_w, "power", expected
    if a.sport == Sport.RUN and anchors.run_threshold_mps and a.speed_mps:
        return a.speed_mps / anchors.run_threshold_mps, "pace", expected
    if a.sport == Sport.SWIM and anchors.css_mps and a.speed_mps:
        return a.speed_mps / anchors.css_mps, "pace", expected
    if anchors.lthr_bpm and a.avg_hr_bpm:
        return a.avg_hr_bpm / anchors.lthr_bpm, "heart_rate", HR_EXPECTED.get(kind, (0.6, 0.95))
    return None


def assess(
    activity: ActivitySummary, planned: PlannedRef, anchors: Anchors, planned_title: str = ""
) -> Execution:
    ratio = activity.duration_s / max(planned.duration_s, 60.0)
    done = f"{round(activity.duration_s / 60)} min"
    plan = f"{round(planned.duration_s / 60)} min {planned_title or planned.kind}".strip()
    found = _intensity(activity, planned.kind, anchors)
    codes: list[str] = []
    if ratio < 0.7:
        verdict, codes = "partial", ["EXEC_PARTIAL"]
    elif found is None:
        verdict = "no_intensity_data"
        codes = ["EXEC_DURATION_ONLY"]
    else:
        value, _, (lo, hi) = found
        if value > hi:
            verdict, codes = "harder", ["EXEC_HARDER_THAN_PLANNED"]
        elif value < lo and planned.kind not in ("recovery", "easy", "endurance", "technique"):
            verdict, codes = "easier", ["EXEC_EASIER_THAN_PLANNED"]
        elif ratio > 1.25:
            verdict, codes = "longer", ["EXEC_LONGER_THAN_PLANNED"]
        elif ratio < 0.85:
            verdict, codes = "shorter", ["EXEC_SHORTER_THAN_PLANNED"]
        else:
            verdict, codes = "on_target", ["EXEC_ON_TARGET"]
    intensity_text = ""
    if found:
        value, basis, (lo, hi) = found
        label = {"power": "IF", "pace": "pace vs threshold", "heart_rate": "HR vs threshold HR"}[
            basis
        ]
        intensity_text = f", {label} {value:.2f} (expected {lo:.2f}-{hi:.2f})"
    text = {
        "on_target": "Done as planned.",
        "partial": "Done partially.",
        "harder": "Done harder than planned: this costs extra recovery.",
        "easier": "Done easier than planned: the intended stimulus may have been missed.",
        "longer": "Done longer than planned.",
        "shorter": "Done a bit shorter than planned.",
        "no_intensity_data": "Done; intensity couldn't be checked (no power/pace/HR anchor).",
    }[verdict]
    return Execution(
        verdict,
        ratio,
        found[0] if found else None,
        found[1] if found else None,
        found[2] if found else None,
        f"{text} Planned {plan}; did {done}{intensity_text}.",
        tuple(codes),
    )

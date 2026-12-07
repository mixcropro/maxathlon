"""Workout library: parsing, selection, scaling, and target resolution.

Scaling preserves purpose (COACHING_ENGINE section 8 step 10):
- continuous templates scale the main work step only;
- interval templates change the repeat count within declared bounds, never the duration
  or intensity of individual repetitions;
- shortening never adds intensity to "compensate".

Target resolution follows the template's fallback order, using an anchor only when present
and not stale; otherwise it falls back (ultimately to RPE) and labels the fallback.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from enduranceos.domain.activity import Sport
from enduranceos.domain.athlete import Level
from enduranceos.domain.schedule import SessionKind
from enduranceos.domain.units import format_pace_per_100m, format_pace_per_km

KIND_PURPOSES: dict[SessionKind, tuple[str, ...]] = {
    SessionKind.RECOVERY: ("recovery",),
    SessionKind.EASY: ("endurance",),
    SessionKind.ENDURANCE: ("endurance",),
    SessionKind.LONG: ("long",),
    SessionKind.TEMPO: ("tempo", "sweet_spot"),
    SessionKind.THRESHOLD: ("threshold", "sweet_spot"),
    SessionKind.VO2: ("vo2",),
    SessionKind.RACE_PACE: ("race_pace",),
    SessionKind.TECHNIQUE: ("technique",),
    SessionKind.BRICK: ("brick",),
    SessionKind.TEST: ("test",),
}

STIMULUS: dict[str, str] = {
    "recovery": "Promotes circulation with minimal fatigue; no fitness stimulus is intended.",
    "endurance": "Aerobic base: capillarisation, fat oxidation, durability at low fatigue cost.",
    "long": "Aerobic durability and fueling practice; the key endurance session of the week.",
    "tempo": "Sustained moderate effort: muscular endurance and pacing control.",
    "sweet_spot": "High aerobic work just below threshold; time-efficient but tiring.",
    "threshold": "Raises sustainable power/pace near threshold.",
    "vo2": "Maximal aerobic capacity; high fatigue cost, needs freshness.",
    "race_pace": "Race-specific pacing, position, and fueling rehearsal.",
    "technique": "Skill and efficiency; low physiological load.",
    "brick": "Running off the bike: transition rhythm and race-specific tolerance.",
    "test": "Field test: sets your training zones so every session targets the right intensity.",
}


@dataclass(frozen=True, slots=True)
class Target:
    type: str  # power_percent_ftp | pace_percent_threshold | heart_rate_zone | rpe | free
    min: float | None
    max: float | None
    unit: str | None


@dataclass(frozen=True, slots=True)
class Step:
    kind: str
    duration_s: int
    instruction: str
    target: Target
    repeat: int = 1


@dataclass(frozen=True, slots=True)
class WorkoutTemplate:
    id: str
    version: str
    sport: Sport
    purpose: str
    title: str
    levels: frozenset[str]
    default_s: int
    min_s: int
    max_s: int
    equipment: tuple[str, ...]
    contraindications: tuple[str, ...]
    steps: tuple[Step, ...]
    fallback: tuple[str, ...]
    fueling: str
    scaling: Mapping[str, Any]
    review_status: str


def parse_library(data: Mapping[str, Any]) -> dict[str, WorkoutTemplate]:
    out: dict[str, WorkoutTemplate] = {}
    for raw in data["workouts"]:
        steps = tuple(
            Step(
                kind=s["kind"],
                duration_s=int(s["durationSeconds"]),
                instruction=s["instruction"],
                target=Target(
                    **s.get("target", {"type": "free", "min": None, "max": None, "unit": None})
                ),
                repeat=int(s.get("repeat", 1)),
            )
            for s in raw["steps"]
        )
        t = WorkoutTemplate(
            id=raw["id"],
            version=raw["version"],
            sport=Sport(raw["sport"]),
            purpose=raw["purpose"],
            title=raw["title"],
            levels=frozenset(raw.get("level", [])),
            default_s=int(raw["duration"]["defaultSeconds"]),
            min_s=int(raw["duration"]["minSeconds"]),
            max_s=int(raw["duration"]["maxSeconds"]),
            equipment=tuple(raw["equipment"]),
            contraindications=tuple(raw.get("contraindicationTags", [])),
            steps=steps,
            fallback=tuple(raw["targetFallbackOrder"]),
            fueling=raw.get("fuelingCategory", "none"),
            scaling=raw.get("scalingRules", {}),
            review_status=raw["review"]["status"],
        )
        if t.id in out:
            raise ValueError(f"duplicate workout template {t.id}")
        if not t.min_s <= t.default_s <= t.max_s:
            raise ValueError(f"{t.id}: default duration outside bounds")
        if total_seconds(t.steps) != t.default_s:
            raise ValueError(f"{t.id}: steps do not sum to the default duration")
        out[t.id] = t
    return out


def total_seconds(steps: Sequence[Step]) -> int:
    return sum(s.duration_s * s.repeat for s in steps)


def select_template(
    library: Mapping[str, WorkoutTemplate],
    sport: Sport,
    kind: SessionKind,
    level: Level,
    duration_s: float,
    *,
    excluded_tags: frozenset[str] = frozenset(),
) -> WorkoutTemplate | None:
    purposes = KIND_PURPOSES.get(kind, ())
    cands = [
        t
        for t in library.values()
        if t.sport == sport
        and t.purpose in purposes
        and t.review_status != "retired"
        and not set(t.contraindications) & excluded_tags
    ]
    if not cands:
        return None

    def score(t: WorkoutTemplate) -> tuple[int, int, int, str]:
        level_ok = 0 if level.value in t.levels else 1
        fits = 0 if t.min_s <= duration_s <= t.max_s else 1
        purpose_rank = purposes.index(t.purpose)
        return (level_ok, fits, purpose_rank, t.id)

    return min(cands, key=score)


@dataclass(frozen=True, slots=True)
class ScaledWorkout:
    template: WorkoutTemplate
    steps: tuple[Step, ...]
    duration_s: int
    reason_codes: tuple[str, ...]


def scale(template: WorkoutTemplate, target_s: float) -> ScaledWorkout:
    """Scale toward ``target_s`` within template bounds while preserving structure."""
    codes: list[str] = []
    target = int(min(max(target_s, template.min_s), template.max_s))
    if target != int(target_s):
        codes.append("WORKOUT_CLAMPED_TO_TEMPLATE_BOUNDS")
    steps = list(template.steps)
    mode = template.scaling.get("mode", "continuous")
    if mode == "repeats":
        idxs: list[int] = list(template.scaling["repeatStepIndices"])
        per_rep = sum(steps[i].duration_s for i in idxs)
        fixed = total_seconds(steps) - per_rep * steps[idxs[0]].repeat
        lo, hi = int(template.scaling["minRepeats"]), int(template.scaling["maxRepeats"])
        n = max(lo, min(hi, int((target - fixed) // per_rep)))  # never overshoot target
        for i in idxs:
            steps[i] = replace(steps[i], repeat=n)
    else:
        i = int(template.scaling.get("scaleStepIndex", 1))
        other = total_seconds(steps) - steps[i].duration_s * steps[i].repeat
        main = max(300, target - other)
        steps[i] = replace(steps[i], duration_s=int(main))
    total = total_seconds(steps)
    if total < target_s * 0.9:
        codes.append("WORKOUT_SHORTER_THAN_REQUESTED")
    if template.review_status == "draft":
        codes.append("CONTENT_UNREVIEWED_DRAFT")
    return ScaledWorkout(template, tuple(steps), total, tuple(codes))


# ------------------------------------------------------------------ target resolution


@dataclass(frozen=True, slots=True)
class AnchorValues:
    ftp_w: float | None = None
    run_threshold_mps: float | None = None
    css_mps: float | None = None
    lthr_bpm: float | None = None  # sport-appropriate LTHR


@dataclass(frozen=True, slots=True)
class ResolvedTarget:
    basis: str  # power | pace | heart_rate | rpe | technique | free
    low: float | None
    high: float | None
    display: str
    fallback_used: bool
    note: str | None = None


# Approximate cross-walks used only for fallback display (versioned, documented approximations).
_RPE_BANDS = (
    (0.56, (1, 2)),
    (0.76, (3, 4)),
    (0.88, (5, 6)),
    (0.95, (6, 7)),
    (1.05, (7, 8)),
    (1.20, (8, 9)),
    (9.99, (9, 10)),
)
_HR_FRACTION_BANDS = (
    (0.56, (0.70, 0.80)),
    (0.76, (0.80, 0.89)),
    (0.90, (0.89, 0.94)),
    (1.05, (0.94, 1.02)),
    (9.99, (1.00, 1.06)),
)


def _band(table: Sequence[tuple[float, tuple[float, float]]], frac: float) -> tuple[float, float]:
    for upper, band in table:
        if frac < upper:
            return band
    return table[-1][1]


def resolve_target(
    step: Step, sport: Sport, fallback: Sequence[str], a: AnchorValues
) -> ResolvedTarget:
    t = step.target
    if t.type == "rpe":
        return ResolvedTarget("rpe", t.min, t.max, f"RPE {t.min:g}-{t.max:g}/10", False)
    if t.type == "free" or t.min is None or t.max is None:
        return ResolvedTarget("free", None, None, "By feel / technique focus", False)
    mid = (t.min + t.max) / 2
    first = True
    for basis in fallback:
        if basis == "power" and t.type == "power_percent_ftp" and a.ftp_w:
            lo, hi = t.min * a.ftp_w, t.max * a.ftp_w
            return ResolvedTarget("power", lo, hi, f"{lo:.0f}-{hi:.0f} W", not first)
        if basis == "pace" and t.type == "pace_percent_threshold":
            ref = a.css_mps if sport == Sport.SWIM else a.run_threshold_mps
            if ref:
                slow, fast = t.min * ref, t.max * ref
                fmt = format_pace_per_100m if sport == Sport.SWIM else format_pace_per_km
                return ResolvedTarget("pace", slow, fast, f"{fmt(fast)} - {fmt(slow)}", not first)
        if basis == "heart_rate" and a.lthr_bpm:
            lo_f, hi_f = _band(_HR_FRACTION_BANDS, mid)
            lo, hi = lo_f * a.lthr_bpm, hi_f * a.lthr_bpm
            return ResolvedTarget(
                "heart_rate",
                lo,
                hi,
                f"{lo:.0f}-{hi:.0f} bpm",
                True,
                "HR estimated from intensity; HR lags in short intervals",
            )
        if basis == "rpe":
            lo_r, hi_r = _band(_RPE_BANDS, mid)
            return ResolvedTarget(
                "rpe",
                lo_r,
                hi_r,
                f"RPE {lo_r:g}-{hi_r:g}/10",
                True,
                "No valid anchor for this target; using perceived effort",
            )
        first = False
    lo_r, hi_r = _band(_RPE_BANDS, mid)
    return ResolvedTarget("rpe", lo_r, hi_r, f"RPE {lo_r:g}-{hi_r:g}/10", True, "fallback")


@dataclass(frozen=True, slots=True)
class FuelingNote:
    category: str
    text: str


def fueling_note(category: str, duration_s: float) -> FuelingNote:
    """General education ranges (EVIDENCE EV-12); individual tolerance must be rehearsed."""
    minutes = duration_s / 60
    if minutes < 60 or category == "none":
        return FuelingNote(category, "Water as needed; no in-session carbohydrate required.")
    if minutes < 150 and category != "race_specific":
        return FuelingNote(
            category, "Consider 30-60 g carbohydrate per hour plus fluids to thirst/sweat losses."
        )
    if category == "race_specific":
        return FuelingNote(
            category, "Rehearse your race fueling plan (products, amounts, timing) exactly."
        )
    return FuelingNote(
        category,
        "Plan 30-60 g carbohydrate per hour; up to ~90 g/h only if progressively gut-trained. "
        "Include sodium-containing fluids in heat or with heavy sweating.",
    )

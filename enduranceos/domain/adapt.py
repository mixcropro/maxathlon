"""Guided adaptation flows (no AI): turn a life event into a validated recommendation draft.

Principles (COACHING_ENGINE sections 11-12):
- safety first; preserve the session objective; never "compensate" with intensity;
- missed sessions are not made up automatically (a move may be offered as an option only
  when it validates against the rest of the week);
- one cautious change must not cascade into extra load later.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from enum import StrEnum

from enduranceos.domain.activity import Sport
from enduranceos.domain.athlete import AthleteProfile, Level
from enduranceos.domain.plan.validators import ValidationContext, hard, validate_week
from enduranceos.domain.plan.workouts import WorkoutTemplate, scale, select_template
from enduranceos.domain.readiness import ReadinessAssessment, ReadinessState
from enduranceos.domain.recommendation import (
    Alternative,
    Change,
    RecommendationDraft,
    RecType,
    Subject,
)
from enduranceos.domain.schedule import QUALITY_KINDS, PlannedSession, SessionKind
from enduranceos.domain.strength.catalog import normalize_area

ADAPT_VERSION = "guided_adaptation_v1"


class Trigger(StrEnum):
    LESS_TIME = "less_time"
    TIRED = "tired"
    POOR_SLEEP = "poor_sleep"
    SORENESS = "soreness"
    PAIN = "pain"
    MISSED = "missed"
    EQUIPMENT_UNAVAILABLE = "equipment_unavailable"
    POOL_UNAVAILABLE = "pool_unavailable"
    GYM_UNAVAILABLE = "gym_unavailable"
    TRAVEL = "travel"
    ILLNESS = "illness"
    BAD_WEATHER = "bad_weather"


@dataclass(frozen=True, slots=True)
class AdaptationInput:
    trigger: Trigger
    available_minutes: int | None = None
    readiness: ReadinessAssessment | None = None
    note: str = ""  # untrusted free text: stored, never interpreted


@dataclass(frozen=True, slots=True)
class WorkoutRef:
    """The workout being adapted, as stored (server-derived)."""

    session: PlannedSession
    template: WorkoutTemplate | None
    version: int


PURPOSE_CODE = {
    "endurance": "PURPOSE_AEROBIC_PRESERVED",
    "long": "PURPOSE_AEROBIC_PRESERVED",
    "recovery": "PURPOSE_RECOVERY_PRESERVED",
    "technique": "PURPOSE_TECHNIQUE_PRESERVED",
}


def _draft(
    athlete_id: str,
    ref: WorkoutRef,
    rtype: RecType,
    summary: str,
    codes: Sequence[str],
    changes: Sequence[Change],
    *,
    alternatives: Sequence[Alternative] = (),
    uncertainties: Sequence[str] = (),
    duration_delta_s: int | None = None,
    impact: str = "",
    evidence: Sequence[str] = (),
) -> RecommendationDraft:
    return RecommendationDraft(
        recommendation_type=rtype,
        athlete_id=athlete_id,
        subject=Subject("workout", ref.session.id, ref.version),
        summary=summary,
        reason_codes=tuple(dict.fromkeys(codes)),
        evidence_refs=(f"workout:{ref.session.id}", *evidence),
        changes=tuple(changes),
        uncertainties=tuple(uncertainties),
        alternatives=tuple(alternatives),
        duration_delta_s=duration_delta_s,
        impact_text=impact,
    )


def _cancel(
    athlete_id: str, ref: WorkoutRef, summary: str, codes: Sequence[str], **kw: object
) -> RecommendationDraft:
    return _draft(
        athlete_id,
        ref,
        RecType.CANCEL,
        summary,
        codes,
        [Change("replace", "/status", "cancelled")],
        duration_delta_s=-int(ref.session.duration_s),
        **kw,  # type: ignore[arg-type]
    )


def less_time(
    athlete_id: str,
    ref: WorkoutRef,
    minutes: int,
    library: Mapping[str, WorkoutTemplate],
    level: Level,
) -> RecommendationDraft:
    s = ref.session
    target = minutes * 60
    if target >= s.duration_s:
        return _draft(
            athlete_id,
            ref,
            RecType.KEEP,
            "You have enough time; keep the session.",
            ["SCHEDULE_TIME_SUFFICIENT"],
            [],
        )
    tpl = ref.template
    if tpl is not None and target >= tpl.min_s:
        scaled = scale(tpl, target)
        codes = [
            "SCHEDULE_TIME_REDUCED",
            PURPOSE_CODE.get(tpl.purpose, "PURPOSE_PRESERVED_SHORTER"),
        ]
        return _draft(
            athlete_id,
            ref,
            RecType.MODIFY,
            f"Shorten to {scaled.duration_s // 60} min with the same purpose and intensity; "
            "nothing is added elsewhere to compensate.",
            codes,
            [Change("replace", "/durationSeconds", scaled.duration_s)],
            duration_delta_s=int(scaled.duration_s - s.duration_s),
            impact="Slightly less training stimulus this week; no change to other sessions.",
        )
    # Below the template minimum: a shorter session of a gentler kind, or skip.
    alt = select_template(library, s.sport, SessionKind.ENDURANCE, level, target)
    if alt is not None and target >= alt.min_s and s.sport != Sport.STRENGTH:
        scaled = scale(alt, target)
        return _draft(
            athlete_id,
            ref,
            RecType.REPLACE,
            f"Not enough time for the planned structure. Do a {scaled.duration_s // 60}-min easy "
            f"{s.sport.value} instead, or skip it.",
            ["SCHEDULE_TIME_REDUCED", "PURPOSE_DOWNGRADED_TO_AEROBIC"],
            [
                Change("replace", "/templateId", alt.id),
                Change("replace", "/durationSeconds", scaled.duration_s),
            ],
            alternatives=[Alternative("Skip the session", "Full rest; no make-up later.")],
            duration_delta_s=int(scaled.duration_s - s.duration_s),
        )
    return _cancel(
        athlete_id,
        ref,
        "Too little time for a useful session today; skip it.",
        ["SCHEDULE_TIME_REDUCED", "MISSED_NO_MAKEUP"],
    )


def reduce_for_recovery(
    athlete_id: str,
    ref: WorkoutRef,
    library: Mapping[str, WorkoutTemplate],
    level: Level,
    codes: Sequence[str],
) -> RecommendationDraft:
    s = ref.session
    if s.sport == Sport.STRENGTH:
        return _draft(
            athlete_id,
            ref,
            RecType.MODIFY,
            "Lighter strength session: drop accessories, one fewer set, one more rep in reserve.",
            [*codes, "STRENGTH_READINESS_CAUTION_REDUCE"],
            [Change("replace", "/strength/volumeScale", 0.7)],
        )
    if s.kind in QUALITY_KINDS or s.kind == SessionKind.LONG:
        target = min(s.duration_s, max(30 * 60, s.duration_s * 0.7))
        alt = select_template(library, s.sport, SessionKind.ENDURANCE, level, target)
        if alt is not None:
            scaled = scale(alt, target)
            return _draft(
                athlete_id,
                ref,
                RecType.REPLACE,
                f"Swap the hard session for {scaled.duration_s // 60} min easy {s.sport.value}. "
                "The key session is not moved or added later this week.",
                [*codes, "INTENSITY_REMOVED_FOR_RECOVERY"],
                [
                    Change("replace", "/templateId", alt.id),
                    Change("replace", "/durationSeconds", scaled.duration_s),
                ],
                alternatives=[
                    Alternative("Rest day instead", "More recovery, less training stimulus.")
                ],
                duration_delta_s=int(scaled.duration_s - s.duration_s),
            )
    target = max(20 * 60, int(s.duration_s * 0.75))
    return _draft(
        athlete_id,
        ref,
        RecType.MODIFY,
        f"Keep it easy and shorter ({target // 60} min).",
        [*codes, "VOLUME_REDUCED_FOR_RECOVERY"],
        [Change("replace", "/durationSeconds", target)],
        duration_delta_s=int(target - s.duration_s),
    )


IMPACT_SPORTS = frozenset({Sport.RUN})
LOWER_LIMB = frozenset(
    {"knee", "hip", "ankle_achilles", "calf", "foot", "shin", "hamstring", "quad"}
)


def pain_or_safety(
    athlete_id: str,
    ref: WorkoutRef,
    readiness: ReadinessAssessment,
    library: Mapping[str, WorkoutTemplate],
    level: Level,
) -> RecommendationDraft:
    s = ref.session
    codes = list(readiness.reason_codes)
    if readiness.state == ReadinessState.STOP:
        if readiness.stop_scope == "all":
            return replace(
                _cancel(
                    athlete_id, ref, "Stop training today and follow the guidance shown.", codes
                ),
                recommendation_type=RecType.SAFETY_STOP,
            )
        areas = {normalize_area(a) for a in readiness.restricted_areas}
        affected = (s.sport in IMPACT_SPORTS and areas & LOWER_LIMB) or s.sport == Sport.STRENGTH
        if affected:
            return replace(
                _cancel(
                    athlete_id,
                    ref,
                    "Do not train the painful area today; get it assessed if it persists.",
                    [*codes, "SAFETY_NO_LOADED_ALTERNATIVE"],
                ),
                recommendation_type=RecType.SAFETY_STOP,
            )
        return reduce_for_recovery(athlete_id, ref, library, level, codes)
    areas = {normalize_area(a) for a in readiness.restricted_areas}
    if s.sport in IMPACT_SPORTS and areas & LOWER_LIMB:
        target = min(s.duration_s, 45 * 60)
        alt = select_template(library, Sport.BIKE, SessionKind.ENDURANCE, level, target)
        if alt is not None:
            scaled = scale(alt, target)
            return _draft(
                athlete_id,
                ref,
                RecType.REPLACE,
                "Replace the run with an easy ride only if pedalling is completely symptom-free; "
                "otherwise rest.",
                [*codes, "PAIN_LOW_IMPACT_SUBSTITUTE"],
                [
                    Change("replace", "/templateId", alt.id),
                    Change("replace", "/durationSeconds", scaled.duration_s),
                ],
                alternatives=[Alternative("Rest", "Safest option if any symptom appears.")],
                uncertainties=["The app cannot assess the cause of pain."],
            )
    return reduce_for_recovery(athlete_id, ref, library, level, codes)


def missed(
    athlete_id: str,
    ref: WorkoutRef,
    week: Sequence[PlannedSession],
    profile: AthleteProfile,
    today: date,
    ctx: ValidationContext | None = None,
) -> RecommendationDraft:
    """Default: let it go. A move is only offered as an alternative if it validates."""
    alternatives: list[Alternative] = []
    s = ref.session
    if s.key:
        others = [w for w in week if w.id != s.id]
        for offset in range(1, 7):
            day = today + timedelta(days=offset)
            if day > max((w.local_date for w in week), default=today):
                break
            moved = replace(s, local_date=day, start_local=None)
            violations = validate_week([*others, moved], profile, ctx)
            if not hard(violations) and day.weekday() not in profile.preferred_rest_days:
                alternatives.append(
                    Alternative(
                        f"Optionally move it to {day:%A} instead of an easy session",
                        "Only if you feel fresh; it replaces rather than adds load.",
                    )
                )
                break
    return _draft(
        athlete_id,
        ref,
        RecType.KEEP,
        "Missed sessions are not made up. Carry on with the plan as written.",
        ["MISSED_NO_MAKEUP"],
        [Change("replace", "/status", "skipped")],
        alternatives=alternatives,
    )


def location_unavailable(
    athlete_id: str,
    ref: WorkoutRef,
    library: Mapping[str, WorkoutTemplate],
    level: Level,
) -> RecommendationDraft:
    s = ref.session
    if s.sport == Sport.SWIM:
        alt = select_template(library, Sport.BIKE, SessionKind.ENDURANCE, level, s.duration_s)
        if alt is not None:
            scaled = scale(alt, s.duration_s)
            return _draft(
                athlete_id,
                ref,
                RecType.REPLACE,
                "Pool unavailable: easy aerobic ride instead. This is not equivalent swim-skill "
                "practice.",
                ["ACCESS_POOL_UNAVAILABLE", "PURPOSE_AEROBIC_PRESERVED", "SKILL_PRACTICE_LOST"],
                [
                    Change("replace", "/templateId", alt.id),
                    Change("replace", "/durationSeconds", scaled.duration_s),
                ],
                alternatives=[
                    Alternative("Dryland band pulls and mobility", "Keeps some swim-specific work.")
                ],
            )
    if s.sport == Sport.STRENGTH:
        return _draft(
            athlete_id,
            ref,
            RecType.REPLACE,
            "Gym unavailable: use the travel/no-gym strength session with available equipment.",
            ["ACCESS_GYM_UNAVAILABLE", "STRENGTH_SUBSTITUTED_FOR_CONSTRAINTS"],
            [Change("replace", "/templateId", "travel_no_gym")],
        )
    if s.sport == Sport.BIKE:
        target = min(s.duration_s, 45 * 60)
        alt = select_template(library, Sport.RUN, SessionKind.ENDURANCE, level, target)
        if alt is not None:
            scaled = scale(alt, target)
            return _draft(
                athlete_id,
                ref,
                RecType.REPLACE,
                "Bike unavailable: shorter easy run (running is higher impact, so it is shorter).",
                ["ACCESS_BIKE_UNAVAILABLE", "PURPOSE_AEROBIC_PRESERVED", "IMPACT_LIMITED"],
                [
                    Change("replace", "/templateId", alt.id),
                    Change("replace", "/durationSeconds", scaled.duration_s),
                ],
            )
    return _cancel(
        athlete_id,
        ref,
        "No suitable alternative; skip this session.",
        ["ACCESS_UNAVAILABLE", "MISSED_NO_MAKEUP"],
    )


def bad_weather(
    athlete_id: str,
    ref: WorkoutRef,
    equipment: frozenset[str],
    library: Mapping[str, WorkoutTemplate],
    level: Level,
) -> RecommendationDraft:
    """Move outdoors sessions inside with the same purpose; indoor riding is denser, so shorter."""
    s = ref.session
    indoor_bike = s.sport == Sport.BIKE and "indoor_trainer" in equipment
    indoor_run = s.sport == Sport.RUN and "treadmill" in equipment
    if indoor_bike:
        target = int(max(30 * 60, s.duration_s * 0.8))
        return _draft(
            athlete_id,
            ref,
            RecType.MODIFY,
            f"Ride indoors on the trainer: same targets, {target // 60} min (indoor riding has no "
            "coasting, so it is shorter for similar work).",
            ["ACCESS_WEATHER_INDOOR", "PURPOSE_PRESERVED_SHORTER"],
            [
                Change("replace", "/durationSeconds", target),
                Change("replace", "/notes/athleteVisible", "Indoor: use a fan and drink more."),
            ],
            duration_delta_s=target - int(s.duration_s),
        )
    if indoor_run:
        return _draft(
            athlete_id,
            ref,
            RecType.MODIFY,
            "Run on the treadmill with the same targets (1% incline).",
            ["ACCESS_WEATHER_INDOOR"],
            [
                Change(
                    "replace", "/notes/athleteVisible", "Treadmill: set 1% incline; go by effort."
                )
            ],
        )
    if s.sport in (Sport.BIKE, Sport.RUN):
        return less_time(athlete_id, ref, int(min(s.duration_s, 45 * 60) // 60), library, level)
    return _draft(
        athlete_id,
        ref,
        RecType.KEEP,
        "Indoor or unaffected session: no change needed.",
        ["READINESS_NO_MODIFY_REASON"],
        [],
    )


def adapt(
    inp: AdaptationInput,
    athlete_id: str,
    ref: WorkoutRef,
    library: Mapping[str, WorkoutTemplate],
    profile: AthleteProfile,
    week: Sequence[PlannedSession] = (),
    today: date | None = None,
) -> RecommendationDraft:
    level = profile.level(ref.session.sport)
    readiness = inp.readiness
    if readiness is not None and readiness.state in (ReadinessState.STOP,):
        return pain_or_safety(athlete_id, ref, readiness, library, level)
    match inp.trigger:
        case Trigger.LESS_TIME:
            return less_time(athlete_id, ref, inp.available_minutes or 0, library, level)
        case Trigger.TIRED | Trigger.POOR_SLEEP | Trigger.SORENESS:
            code = {
                Trigger.TIRED: "SUBJECTIVE_HIGH_FATIGUE",
                Trigger.POOR_SLEEP: "SUBJECTIVE_POOR_SLEEP",
                Trigger.SORENESS: "SUBJECTIVE_HIGH_SORENESS",
            }[inp.trigger]
            return reduce_for_recovery(athlete_id, ref, library, level, [code])
        case Trigger.PAIN | Trigger.ILLNESS:
            if readiness is None:
                return _draft(
                    athlete_id,
                    ref,
                    RecType.REQUEST_INFO,
                    "Tell us about the symptoms with the quick check-in so we can advise safely.",
                    ["SAFETY_CHECKIN_REQUIRED"],
                    [],
                )
            return pain_or_safety(athlete_id, ref, readiness, library, level)
        case Trigger.MISSED:
            return missed(athlete_id, ref, week, profile, today or ref.session.local_date)
        case Trigger.POOL_UNAVAILABLE | Trigger.GYM_UNAVAILABLE | Trigger.EQUIPMENT_UNAVAILABLE:
            return location_unavailable(athlete_id, ref, library, level)
        case Trigger.BAD_WEATHER:
            return bad_weather(athlete_id, ref, profile.equipment, library, level)
        case Trigger.TRAVEL:
            if ref.session.sport == Sport.STRENGTH:
                return location_unavailable(athlete_id, ref, library, level)
            return less_time(athlete_id, ref, min(inp.available_minutes or 45, 45), library, level)
    raise ValueError(f"unsupported trigger {inp.trigger}")

"""Weekly plan validators. Reused for engine plans, manual edits, and imported external plans.

Severities: ``hard`` violations block applying a plan/recommendation; ``soft`` ones are
warnings shown with explanations.
"""

from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from enduranceos.domain.activity import ActivitySummary, Sport
from enduranceos.domain.athlete import AthleteProfile, Level, Location
from enduranceos.domain.load import run_session_spike
from enduranceos.domain.schedule import QUALITY_KINDS, PlannedSession, SessionKind
from enduranceos.domain.strength.interference import (
    Severity,
    check_interference,
)

VALIDATOR_VERSION = "week_validators_v1"
QUALITY_CAP = {Level.BEGINNER: 2, Level.INTERMEDIATE: 3, Level.ADVANCED: 4}
SPORT_LOCATIONS: dict[Sport, frozenset[Location]] = {
    Sport.SWIM: frozenset({Location.POOL, Location.OPEN_WATER}),
    Sport.BIKE: frozenset({Location.HOME, Location.OUTDOOR}),
    Sport.RUN: frozenset({Location.OUTDOOR, Location.HOME, Location.GYM}),
    Sport.STRENGTH: frozenset({Location.GYM, Location.HOME}),
    Sport.MOBILITY: frozenset(Location),
    Sport.OTHER: frozenset(Location),
}
LOWER_LIMB_AREAS = frozenset(
    {"knee", "hip", "ankle_achilles", "calf", "foot", "shin", "hamstring", "quad"}
)


@dataclass(frozen=True, slots=True)
class Violation:
    code: str
    severity: Severity
    session_ids: tuple[str, ...]
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ValidationContext:
    recent_activities: Sequence[ActivitySummary] = ()
    race_dates: Sequence[date] = ()
    restricted_areas: frozenset[str] = frozenset()  # normalized body-area keys


def _is_run_key(s: PlannedSession) -> bool:
    return (
        s.sport == Sport.RUN
        and (s.kind in QUALITY_KINDS or s.kind in (SessionKind.LONG, SessionKind.BRICK) or s.key)
        and s.kind != SessionKind.BRICK
    )


def _check_days(
    by_day: Mapping[date, list[PlannedSession]], profile: AthleteProfile
) -> Iterator[Violation]:
    for day, items in sorted(by_day.items()):
        avail = profile.day(day.weekday())
        used = sum(s.duration_s for s in items) / 60
        ids = tuple(s.id for s in items)
        if used > avail.minutes + 1e-6:
            yield Violation(
                "PLAN_EXCEEDS_DAY_AVAILABILITY",
                Severity.HARD,
                ids,
                f"{used:.0f} > {avail.minutes} min",
            )
        if day.weekday() in profile.preferred_rest_days and items:
            yield Violation("PLAN_ON_PREFERRED_REST_DAY", Severity.SOFT, ids)
        locations = {loc for w in avail.windows for loc in w.locations}
        for s in items:
            if not SPORT_LOCATIONS[s.sport] & locations:
                yield Violation(
                    "PLAN_LOCATION_UNAVAILABLE",
                    Severity.HARD,
                    (s.id,),
                    f"{s.sport} needs one of {sorted(SPORT_LOCATIONS[s.sport])}",
                )


EASY_KINDS = frozenset({SessionKind.RECOVERY, SessionKind.TECHNIQUE, SessionKind.MOBILITY})


def _check_recovery_day(
    sessions: Sequence[PlannedSession],
    by_day: Mapping[date, list[PlannedSession]],
    profile: AthleteProfile,
) -> Iterator[Violation]:
    if not sessions:
        return
    first = min(s.local_date for s in sessions)
    days = [first + timedelta(days=i) for i in range(7)]
    if not any(all(s.kind in EASY_KINDS for s in by_day.get(d, [])) for d in days):
        sev = Severity.SOFT if profile.overall_level == Level.ADVANCED else Severity.HARD
        yield Violation("PLAN_NO_RECOVERY_DAY", sev, ())


def _check_density(
    sessions: Sequence[PlannedSession], profile: AthleteProfile
) -> Iterator[Violation]:
    quality = [s for s in sessions if s.kind in QUALITY_KINDS and s.sport != Sport.STRENGTH]
    cap = QUALITY_CAP[profile.overall_level]
    if len(quality) > cap:
        yield Violation(
            "PLAN_TOO_MANY_QUALITY_SESSIONS",
            Severity.HARD,
            tuple(s.id for s in quality),
            f"{len(quality)} > {cap}",
        )
    run_keys = sorted((s for s in sessions if _is_run_key(s)), key=lambda s: s.local_date)
    sev = Severity.SOFT if profile.level(Sport.RUN) == Level.ADVANCED else Severity.HARD
    for a, b in pairwise(run_keys):
        if (b.local_date - a.local_date).days <= 1:
            yield Violation("RUN_KEY_SESSIONS_ADJACENT", sev, (a.id, b.id))


def _check_runs_and_restrictions(
    sessions: Sequence[PlannedSession], ctx: ValidationContext
) -> Iterator[Violation]:
    for s in sessions:
        if s.sport == Sport.RUN and s.distance_m:
            chk = run_session_spike(s.distance_m, ctx.recent_activities, s.local_date)
            if chk.flagged:
                yield Violation(
                    "RUN_SINGLE_SESSION_SPIKE", Severity.SOFT, (s.id,), f"{chk.ratio:.2f}x longest"
                )
    restricted_all = "all" in ctx.restricted_areas
    if ctx.restricted_areas & LOWER_LIMB_AREAS or restricted_all:
        for s in sessions:
            if s.sport == Sport.RUN or (s.sport == Sport.STRENGTH and restricted_all):
                yield Violation("PLAN_CONFLICTS_WITH_RESTRICTION", Severity.HARD, (s.id,))


def validate_week(
    sessions: Sequence[PlannedSession],
    profile: AthleteProfile,
    ctx: ValidationContext | None = None,
) -> list[Violation]:
    ctx = ctx or ValidationContext()
    by_day: dict[date, list[PlannedSession]] = defaultdict(list)
    for s in sessions:
        by_day[s.local_date].append(s)
    out = [
        *_check_days(by_day, profile),
        *_check_recovery_day(sessions, by_day, profile),
        *_check_density(sessions, profile),
        *_check_runs_and_restrictions(sessions, ctx),
    ]
    for c in check_interference(sessions, priority=profile.priority, race_dates=ctx.race_dates):
        ids = (c.strength_id,) + ((c.other_id,) if c.other_id else ())
        out.append(Violation(c.code, c.severity, ids, c.detail))
    return out


def hard(violations: Sequence[Violation]) -> list[Violation]:
    return [v for v in violations if v.severity == Severity.HARD]

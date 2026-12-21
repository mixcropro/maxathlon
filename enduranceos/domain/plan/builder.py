"""Weekly plan builder: compose sessions for a plan week, then place them in availability.

Deterministic for the same profile, week, library, and version set. Every material choice
emits an explanation code. Sessions that cannot be placed are dropped with a reason rather
than squeezed into unsafe slots.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from enduranceos.domain.activity import Sport
from enduranceos.domain.athlete import (
    TRIATHLON_GOALS,
    AthleteProfile,
    Level,
    Location,
    StrengthExperience,
    Window,
)
from enduranceos.domain.plan.periodization import PlanWeek, sport_split
from enduranceos.domain.plan.races import RaceRef, adjust_for_races, drop_strength_near_races
from enduranceos.domain.plan.validators import (
    LOWER_LIMB_AREAS,
    SPORT_LOCATIONS,
    ValidationContext,
    Violation,
    hard,
    validate_week,
)
from enduranceos.domain.plan.workouts import (
    ScaledWorkout,
    WorkoutTemplate,
    fueling_note,
    scale,
    select_template,
)
from enduranceos.domain.return_to_training import run_history_caution
from enduranceos.domain.schedule import (
    QUALITY_KINDS,
    Phase,
    PlannedSession,
    SessionKind,
    StrengthDemand,
)
from enduranceos.domain.strength.catalog import Catalog
from enduranceos.domain.strength.catalog import Level as Demand
from enduranceos.domain.strength.interference import Priority, Severity, check_interference
from enduranceos.domain.strength.routine import rotation as routine_rotation
from enduranceos.domain.strength.routine import routine_context
from enduranceos.domain.strength.session import BuiltSession, StrengthTemplate, build_session
from enduranceos.domain.strength.substitution import SubstitutionContext

BUILDER_VERSION = "week_builder_v1"
MIN_SESSION_MIN = {Sport.SWIM: 25, Sport.BIKE: 30, Sport.RUN: 20}


@dataclass(frozen=True, slots=True)
class SessionSpec:
    id: str
    sport: Sport
    kind: SessionKind
    minutes: float
    order: int  # placement priority; lower first
    key: bool = False
    strength_template: str | None = None
    brick_after: str | None = None  # id of the bike session this run follows


@dataclass(frozen=True, slots=True)
class PlannedWorkout:
    session: PlannedSession
    workout: ScaledWorkout | None = None
    strength: BuiltSession | None = None
    fueling: str | None = None
    explanation: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WeekPlan:
    week: PlanWeek
    workouts: tuple[PlannedWorkout, ...]
    violations: tuple[Violation, ...]
    reason_codes: tuple[str, ...]
    builder_version: str = BUILDER_VERSION

    @property
    def sessions(self) -> tuple[PlannedSession, ...]:
        return tuple(w.session for w in self.workouts)


# ------------------------------------------------------------------ composition


def _strength_count(profile: AthleteProfile, week: PlanWeek) -> int:
    wanted = profile.strength_sessions_per_week
    if wanted <= 0 or profile.goal.type.value == "none":
        return 0
    strength_first = profile.priority == Priority.STRENGTH_FIRST
    by_phase = {
        Phase.ONBOARDING: min(wanted, 2),
        Phase.BASE: wanted,
        Phase.BUILD: wanted if strength_first else min(wanted, 2),
        Phase.RACE_SPECIFIC: min(wanted, 2) if strength_first else 1,
        Phase.PEAK: 1,
        Phase.TAPER: 0 if week.race_week else 1,
        Phase.RECOVERY: max(1, wanted - 1),
        Phase.TRANSITION: wanted,
    }
    n = by_phase[week.phase]
    if week.recovery_week:
        n = max(1, n - 1)
    return n


def _strength_templates(profile: AthleteProfile, week: PlanWeek, n: int) -> list[str]:
    if n == 0:
        return []
    if profile.strength_routines:
        # Your routines in order; phase/readiness scaling happens when each is built.
        keys = [key for key, _ in profile.strength_routines]
        return routine_rotation(keys, n, profile.strength_routine_start)
    if week.phase in (Phase.RACE_SPECIFIC, Phase.PEAK, Phase.TAPER):
        return ["maintenance_short"] * n
    if profile.strength_experience in (StrengthExperience.NONE, StrengthExperience.NOVICE):
        return ["novice_full_body_a"] * n
    rotation = [
        "hybrid_full_body_a_lower_heavy",
        "hybrid_full_body_b_upper_heavy",
        "hybrid_full_body_c_moderate",
    ]
    return [rotation[i % 3] for i in range(n)]


def _quality_kind(
    sport: Sport, phase: Phase, level: Level, short_course: bool, cleared: bool = True
) -> SessionKind | None:
    if not cleared:
        return None  # health screening: no intensity until a clinician clears it
    if phase in (Phase.RECOVERY, Phase.TRANSITION):
        return None
    if level == Level.BEGINNER:
        return SessionKind.TEMPO if phase != Phase.ONBOARDING else None
    if sport == Sport.SWIM:
        return SessionKind.THRESHOLD
    table = {
        Phase.ONBOARDING: None,
        Phase.BASE: SessionKind.TEMPO,
        Phase.BUILD: SessionKind.THRESHOLD,
        Phase.RACE_SPECIFIC: SessionKind.RACE_PACE
        if sport == Sport.BIKE
        else (SessionKind.THRESHOLD if short_course else SessionKind.TEMPO),
        Phase.PEAK: SessionKind.VO2 if short_course else SessionKind.THRESHOLD,
        Phase.TAPER: SessionKind.THRESHOLD,
    }
    return table[phase]


def _frequency(sport: Sport, minutes: float, profile: AthleteProfile, tri: bool) -> int:
    if minutes < MIN_SESSION_MIN[sport]:
        return 0
    per = {Sport.SWIM: 40, Sport.BIKE: 60, Sport.RUN: 45}[sport]
    floor = 2 if tri or minutes >= 2 * MIN_SESSION_MIN[sport] else 1
    n = max(floor, round(minutes / per))
    current = profile.capacity.sessions_per_week.get(sport)
    if current is not None:
        n = min(n, current + 1)  # add frequency gradually
    return max(1, min(n, 4, int(minutes // MIN_SESSION_MIN[sport])))


LONG_MIN = {Sport.BIKE: 60.0, Sport.RUN: 40.0}
QUALITY_MIN = {Sport.BIKE: 40.0, Sport.RUN: 30.0, Sport.SWIM: 30.0}
QUALITY_MAX = {Sport.BIKE: 60.0, Sport.RUN: 60.0, Sport.SWIM: 45.0}


def _round5(minutes: float) -> float:
    return max(5.0, 5.0 * round(minutes / 5.0))


def _sport_sessions(
    sport: Sport,
    minutes: float,
    *,
    n: int,
    level: Level,
    week: PlanWeek,
    profile: AthleteProfile,
    short_course: bool,
    codes: list[str],
    quality_allowed: bool,
) -> list[tuple[SessionKind, float, bool]]:
    """Split a sport's weekly minutes into (kind, minutes, key) sessions."""
    kinds: list[tuple[SessionKind, float, bool]] = []
    remaining = minutes
    if sport in LONG_MIN and n >= 2:
        long_min = remaining * (0.40 if sport == Sport.BIKE else 0.35)
        longest = profile.capacity.longest_recent_s.get(sport)
        # EV-05 style cap on long-session growth; tighter for runs after lower-leg injuries.
        growth = (
            1.05
            if sport == Sport.RUN and run_history_caution(profile.injury_history_areas)
            else 1.10
        )
        if longest and long_min > longest / 60 * growth:
            long_min = longest / 60 * growth
            codes.append(f"PLAN_LONG_{sport.value.upper()}_CAPPED_BY_HISTORY")
        if long_min >= LONG_MIN[sport]:
            kinds.append((SessionKind.LONG, long_min, True))
            remaining -= long_min
    q = _quality_kind(sport, week.phase, level, short_course, profile.intensity_cleared)
    if sport == Sport.SWIM and level == Level.BEGINNER:
        q = SessionKind.TECHNIQUE
    slots_left = n - len(kinds)
    if q is not None and slots_left > 0:
        q_min = min(QUALITY_MAX[sport], remaining / slots_left * (1.2 if slots_left > 1 else 1.0))
        if slots_left > 1 and remaining - q_min < MIN_SESSION_MIN[sport] * (slots_left - 1):
            q_min = remaining / slots_left  # keep the other sessions viable
        is_quality = q in QUALITY_KINDS
        if (not is_quality or quality_allowed) and q_min >= QUALITY_MIN[sport]:
            kinds.append((q, q_min, is_quality))
            remaining -= q_min
    fill = n - len(kinds)
    floor = MIN_SESSION_MIN[sport]
    if fill > 0 and remaining / fill < floor:
        fill = int(remaining // floor)
        codes.append("PLAN_FREQUENCY_REDUCED_FOR_MIN_DURATION")
    for j in range(fill):
        easy_kind = SessionKind.ENDURANCE
        if sport == Sport.SWIM and (level == Level.BEGINNER or j % 2 == 1):
            easy_kind = SessionKind.TECHNIQUE
        kinds.append((easy_kind, remaining / fill, False))
    return kinds


def compose_week(profile: AthleteProfile, week: PlanWeek) -> tuple[list[SessionSpec], list[str]]:
    codes: list[str] = []
    tri = profile.goal.type in TRIATHLON_GOALS
    short_course = profile.goal.type.value in ("sprint_triathlon", "olympic_triathlon")
    split = sport_split(profile.goal.type)
    if profile.restricted_areas & LOWER_LIMB_AREAS and Sport.RUN in split:
        split[Sport.BIKE] = split.get(Sport.BIKE, 0) + split.pop(Sport.RUN)
        codes.append("PLAN_RUNS_PAUSED_FOR_PAIN")
    if not profile.intensity_cleared:
        codes.append("PLAN_INTENSITY_HELD_FOR_CLEARANCE")
    if tri and profile.level(Sport.SWIM) == Level.BEGINNER:
        split[Sport.SWIM] += 0.05
        split[Sport.BIKE] -= 0.05
        codes.append("PLAN_EXTRA_SWIM_FOR_SKILL")

    strength_n = _strength_count(profile, week)
    strength_keys = _strength_templates(profile, week, strength_n)
    routine_minutes = dict(profile.strength_routines)
    strength_minutes = sum(routine_minutes.get(k, 50) for k in strength_keys)
    endurance_minutes = min(week.target_hours * 60, profile.available_hours * 60 - strength_minutes)
    if endurance_minutes < week.target_hours * 60:
        codes.append("PLAN_ENDURANCE_LIMITED_BY_STRENGTH_TIME")

    specs: list[SessionSpec] = []
    quality_cap = {Level.BEGINNER: 2, Level.INTERMEDIATE: 3, Level.ADVANCED: 4}[
        profile.overall_level
    ]
    if week.recovery_week:
        quality_cap = 1
    quality_used = 0
    wk = week.index
    for sport in (Sport.BIKE, Sport.RUN, Sport.SWIM):
        minutes = endurance_minutes * split.get(sport, 0.0)
        n = _frequency(sport, minutes, profile, tri)
        if n == 0:
            continue
        level = profile.level(sport)
        kinds = _sport_sessions(
            sport,
            minutes,
            n=n,
            level=level,
            week=week,
            profile=profile,
            short_course=short_course,
            codes=codes,
            quality_allowed=quality_used < quality_cap,
        )
        quality_used += sum(1 for k, _, _ in kinds if k in QUALITY_KINDS)
        for i, (kind, mins, key) in enumerate(kinds):
            order = 0 if kind == SessionKind.LONG else 1 if key else 3
            specs.append(
                SessionSpec(f"w{wk}-{sport.value}-{i}", sport, kind, _round5(mins), order, key)
            )

    if (
        tri
        and week.phase in (Phase.BUILD, Phase.RACE_SPECIFIC, Phase.PEAK)
        and not week.recovery_week
    ):
        bike_long = next(
            (s for s in specs if s.sport == Sport.BIKE and s.kind == SessionKind.LONG), None
        )
        run_easy = next(
            (s for s in specs if s.sport == Sport.RUN and s.kind == SessionKind.ENDURANCE), None
        )
        if bike_long and run_easy:
            specs.remove(run_easy)
            brick_min = min(20.0, run_easy.minutes)
            specs.append(
                SessionSpec(
                    f"w{wk}-run-brick",
                    Sport.RUN,
                    SessionKind.BRICK,
                    brick_min,
                    0,
                    True,
                    brick_after=bike_long.id,
                )
            )
            codes.append("PLAN_BRICK_ADDED")
    for i, template_key in enumerate(strength_keys):
        specs.append(
            SessionSpec(
                f"w{wk}-strength-{i}",
                Sport.STRENGTH,
                SessionKind.STRENGTH,
                routine_minutes.get(template_key, 50),
                2,
                False,
                strength_template=template_key,
            )
        )
    if strength_n < profile.strength_sessions_per_week:
        codes.append("STRENGTH_REDUCED_FOR_PHASE")
    return specs, codes


# ------------------------------------------------------------------ placement


@dataclass(slots=True)
class _Slot:
    day: date
    window: Window
    used_min: float = 0.0

    @property
    def free(self) -> float:
        return self.window.minutes - self.used_min

    def next_start(self) -> time:
        start = datetime.combine(self.day, self.window.start) + timedelta(minutes=self.used_min)
        return start.time()


@dataclass(slots=True)
class _State:
    slots: list[_Slot]
    rest_days: frozenset[int] = frozenset()
    preferred_long_day: int | None = None
    placed: list[PlannedSession] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)


def choose_rest_days(profile: AthleteProfile) -> frozenset[int]:
    """Preferred rest days, or the lowest-availability weekday (Friday, then Monday on ties)."""
    if profile.preferred_rest_days:
        return profile.preferred_rest_days
    preference = {4: 0, 0: 1}
    best = min(range(7), key=lambda d: (profile.day(d).minutes, preference.get(d, 2), d))
    return frozenset({best})


def _candidate_session(
    spec: SessionSpec, slot: _Slot, minutes: float, demand: StrengthDemand | None
) -> PlannedSession:
    return PlannedSession(
        id=spec.id,
        sport=spec.sport,
        kind=spec.kind,
        local_date=slot.day,
        duration_s=minutes * 60,
        start_local=slot.next_start(),
        key=spec.key,
        strength=demand,
    )


def _hard_reject(
    spec: SessionSpec,
    cand: PlannedSession,
    state: _State,
    profile: AthleteProfile,
    same_day: Sequence[PlannedSession],
) -> bool:
    day = cand.local_date
    max_per_day = 2 if profile.overall_level == Level.BEGINNER else 3
    is_brick = spec.brick_after is not None
    same_sport = any(p.sport == spec.sport for p in same_day)
    run_key = spec.sport == Sport.RUN and (spec.key or spec.kind == SessionKind.LONG)
    adjacent_run_key = any(
        p.sport == Sport.RUN
        and (p.key or p.kind == SessionKind.LONG)
        and p.kind != SessionKind.BRICK
        and abs((p.local_date - day).days) <= 1
        for p in state.placed
    )
    return (
        day.weekday() in state.rest_days
        or (len(same_day) >= max_per_day and not is_brick)
        or (same_sport and not is_brick)
        or (spec.kind == SessionKind.LONG and any(p.kind == SessionKind.LONG for p in same_day))
        or (
            run_key
            and spec.kind != SessionKind.BRICK
            and profile.level(Sport.RUN) != Level.ADVANCED
            and adjacent_run_key
        )
    )


def _soft_score(
    spec: SessionSpec,
    cand: PlannedSession,
    state: _State,
    same_day: Sequence[PlannedSession],
    soft_conflicts: int,
) -> float:
    day = cand.local_date
    score = 0.0
    weekend = day.weekday() in (5, 6)
    if spec.kind in (SessionKind.LONG, SessionKind.BRICK):
        score += 20 if weekend else 0
        if state.preferred_long_day is not None and day.weekday() == state.preferred_long_day:
            score += 15
    elif weekend and spec.key:
        score -= 5
    score -= 8 * soft_conflicts
    score -= 5 * len(same_day)
    if spec.key and spec.brick_after is None:
        score -= 12 * sum(
            1 for p in same_day if p.sport != Sport.STRENGTH and (p.key or p.kind in QUALITY_KINDS)
        )
        score -= 10 * sum(
            1
            for p in state.placed
            if (p.key or p.kind in QUALITY_KINDS or p.kind == SessionKind.LONG)
            and abs((p.local_date - day).days) == 1
        )
    if spec.sport == Sport.STRENGTH:
        heavy = cand.strength is not None and cand.strength.lower == Demand.HIGH
        if heavy and any(
            (p.key or p.kind in QUALITY_KINDS) and p.sport != Sport.STRENGTH for p in same_day
        ):
            score += 15  # "hard days hard": after a same-day quality endurance session
        score -= 12 * sum(
            1
            for p in state.placed
            if p.sport == Sport.STRENGTH and abs((p.local_date - day).days) == 1
        )  # spread strength through the week
    return score - day.weekday() * 0.01  # deterministic tie-break: earlier day


def _score(
    spec: SessionSpec,
    cand: PlannedSession,
    state: _State,
    profile: AthleteProfile,
    race_dates: Sequence[date],
) -> float | None:
    """None = hard-rejected; otherwise a soft preference score (higher is better)."""
    same_day = [p for p in state.placed if p.local_date == cand.local_date]
    if _hard_reject(spec, cand, state, profile, same_day):
        return None
    conflicts = check_interference(
        [*state.placed, cand], priority=profile.priority, race_dates=race_dates
    )
    mine = [c for c in conflicts if cand.id in (c.strength_id, c.other_id)]
    if any(c.severity == Severity.HARD for c in mine):
        return None
    return _soft_score(spec, cand, state, same_day, len(mine))


def _place(
    spec: SessionSpec,
    state: _State,
    profile: AthleteProfile,
    demand: StrengthDemand | None,
    race_dates: Sequence[date],
) -> PlannedSession | None:
    best: tuple[float, _Slot, PlannedSession] | None = None
    allowed = SPORT_LOCATIONS[spec.sport]
    min_minutes = MIN_SESSION_MIN.get(spec.sport, 25)
    for slot in state.slots:
        if not slot.window.locations & allowed:
            continue
        if spec.brick_after is not None:
            bike = next((p for p in state.placed if p.id == spec.brick_after), None)
            if bike is None or slot.day != bike.local_date:
                continue
        minutes = min(spec.minutes, slot.free)
        if minutes < min(spec.minutes, max(min_minutes, spec.minutes * 0.75)):
            continue
        cand = _candidate_session(spec, slot, minutes, demand)
        s = _score(spec, cand, state, profile, race_dates)
        if s is None:
            continue
        if minutes < spec.minutes:
            s -= 6
        if spec.sport != Sport.SWIM and slot.window.locations & {
            Location.POOL,
            Location.OPEN_WATER,
        }:
            s -= 6  # keep scarce pool/open-water windows for swimming
        if best is None or s > best[0]:
            best = (s, slot, cand)
    if best is None:
        return None
    _, slot, cand = best
    slot.used_min += cand.duration_s / 60
    state.placed.append(cand)
    if cand.duration_s / 60 < spec.minutes - 0.5:
        state.codes.append("PLAN_SESSION_SHORTENED_TO_FIT")
    return cand


_DOWNGRADE: dict[SessionKind, tuple[SessionKind, ...]] = {
    SessionKind.LONG: (SessionKind.ENDURANCE,),
    SessionKind.VO2: (SessionKind.THRESHOLD, SessionKind.TEMPO, SessionKind.ENDURANCE),
    SessionKind.THRESHOLD: (SessionKind.TEMPO, SessionKind.ENDURANCE),
    SessionKind.TEMPO: (SessionKind.ENDURANCE,),
    SessionKind.RACE_PACE: (SessionKind.TEMPO, SessionKind.ENDURANCE),
    SessionKind.ENDURANCE: (SessionKind.RECOVERY,),
    SessionKind.TECHNIQUE: (SessionKind.ENDURANCE,),
}


def _fit_template(
    library: Mapping[str, WorkoutTemplate], s: PlannedSession, level: Level
) -> tuple[SessionKind, ScaledWorkout] | None:
    """Pick a template whose scaled duration does not exceed the placed slot."""
    for kind in (s.kind, *_DOWNGRADE.get(s.kind, ())):
        tpl = select_template(library, s.sport, kind, level, s.duration_s)
        if tpl is None:
            continue
        scaled = scale(tpl, s.duration_s)
        if scaled.duration_s <= s.duration_s:
            return kind, scaled
    return None


def build_week(
    profile: AthleteProfile,
    week: PlanWeek,
    library: Mapping[str, WorkoutTemplate],
    catalog: Catalog,
    strength_templates: Mapping[str, StrengthTemplate],
    *,
    ctx: ValidationContext | None = None,
    familiar_exercises: frozenset[str] = frozenset(),
    races: Sequence[RaceRef] = (),
) -> WeekPlan:
    ctx = ctx or ValidationContext()
    specs, codes = compose_week(profile, week)
    slots = [
        _Slot(week.start + timedelta(days=i), w)
        for i in range(7)
        for w in profile.day((week.start + timedelta(days=i)).weekday()).windows
    ]
    state = _State(slots, choose_rest_days(profile), profile.preferred_long_day)
    if not profile.preferred_rest_days:
        codes.append("PLAN_AUTO_RECOVERY_DAY")
    max_skill = {
        StrengthExperience.NONE: 1,
        StrengthExperience.NOVICE: 1,
        StrengthExperience.INTERMEDIATE: 2,
        StrengthExperience.ADVANCED: 3,
    }[profile.strength_experience]
    restricted = ctx.restricted_areas | profile.restricted_areas
    ctx = replace(ctx, restricted_areas=restricted)
    sub_ctx = SubstitutionContext(
        equipment=profile.equipment,
        restricted_areas=restricted,
        max_skill=max_skill,
        cautious_areas=profile.injury_history_areas,
        familiar=familiar_exercises,
    )
    built_strength: dict[str, BuiltSession] = {}
    dropped: list[str] = []

    def feasible_slots(spec: SessionSpec) -> int:
        allowed = SPORT_LOCATIONS[spec.sport]
        return sum(
            1
            for sl in slots
            if sl.window.locations & allowed
            and sl.window.minutes >= min(spec.minutes, MIN_SESSION_MIN.get(spec.sport, 25))
            and sl.day.weekday() not in state.rest_days
        )

    def placement_key(spec: SessionSpec) -> tuple[int, int, int, float, str]:
        bucket = 0 if spec.kind == SessionKind.LONG else 1 if spec.brick_after else 2
        # Most-constrained first (fewest feasible windows), then key sessions, then longer.
        return (bucket, feasible_slots(spec), 0 if spec.key else 1, -spec.minutes, spec.id)

    for spec in sorted(specs, key=placement_key):
        demand = None
        if spec.strength_template:
            template = strength_templates[spec.strength_template]
            built = build_session(
                template, catalog, routine_context(template, catalog, sub_ctx), phase=week.phase
            )
            built_strength[spec.id] = built
            demand = built.demand
        if _place(spec, state, profile, demand, ctx.race_dates) is None:
            dropped.append(spec.id)
            codes.append(
                "PLAN_KEY_SESSION_DROPPED_NO_SLOT" if spec.key else "PLAN_SESSION_DROPPED_NO_SLOT"
            )

    placed = state.placed
    if races:
        week_end = week.start + timedelta(days=6)
        placed = drop_strength_near_races(placed, races)
        placed, race_codes = adjust_for_races(placed, races, (week.start, week_end))
        codes.extend(race_codes)
    workouts: list[PlannedWorkout] = []
    for s in sorted(placed, key=lambda p: (p.local_date, p.start_local or time(0), p.id)):
        if s.kind == SessionKind.RACE:
            workouts.append(PlannedWorkout(s, explanation=(f"PLAN_RACE_{s.title[:1]}",)))
            continue
        if s.sport == Sport.STRENGTH:
            built = built_strength[s.id]
            title = strength_templates[built.template_key].name
            workouts.append(
                PlannedWorkout(
                    replace(s, title=s.title or title),
                    strength=built,
                    explanation=built.reason_codes,
                )
            )
            continue
        fitted = _fit_template(library, s, profile.level(s.sport))
        if fitted is None:
            codes.append("PLAN_NO_TEMPLATE_FITS_SLOT")
            continue
        kind, scaled = fitted
        tpl = scaled.template
        if kind != s.kind:
            codes.append("PLAN_SESSION_KIND_DOWNGRADED_TO_FIT")
        session = PlannedSession(
            s.id,
            s.sport,
            kind,
            s.local_date,
            scaled.duration_s,
            s.start_local,
            s.key,
            None,
            s.source,
            tpl.title,
        )
        workouts.append(
            PlannedWorkout(
                session,
                workout=scaled,
                fueling=fueling_note(tpl.fueling, scaled.duration_s).text,
                explanation=scaled.reason_codes,
            )
        )
    sessions = [w.session for w in workouts]
    violations = validate_week(sessions, profile, ctx)
    if week.recovery_week:
        codes.append("PLAN_RECOVERY_WEEK")
    if week.phase == Phase.TAPER:
        codes.append("PLAN_TAPER_VOLUME_REDUCED")
    if hard(violations):
        codes.append("PLAN_WEEK_HAS_HARD_VIOLATIONS")
    return WeekPlan(week, tuple(workouts), tuple(violations), tuple(dict.fromkeys(codes)))

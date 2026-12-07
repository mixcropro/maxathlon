"""Periodization: phases, recovery weeks, taper, and weekly volume targets.

Defaults are conservative, configurable, and documented (EVIDENCE EV-06, EV-07, EV-10):
- Start from recently tolerated volume, never the athlete's aspirational maximum.
- Loading weeks progress by an athlete-specific cap (no universal "10% rule").
- Recovery weeks every ``mesocycle_weeks`` (default 4; 3 for beginners/masters).
- Taper: ~2 weeks for long-course, ~1 week for short-course; volume cut 40-60%.
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta

from enduranceos.domain.activity import Sport
from enduranceos.domain.athlete import TRIATHLON_GOALS, AthleteProfile, GoalType, Level
from enduranceos.domain.schedule import Phase

PERIODIZATION_VERSION = "periodization_v1"


@dataclass(frozen=True, slots=True)
class GoalProfile:
    min_weeks: int
    ideal_weeks: int
    taper_weeks: int
    specific_weeks: int
    split: dict[Sport, float]  # share of endurance hours
    peak_hours: dict[Level, float]  # typical upper bound for peak weeks


TRI_SPLIT_SHORT = {Sport.SWIM: 0.20, Sport.BIKE: 0.45, Sport.RUN: 0.35}
TRI_SPLIT_LONG = {Sport.SWIM: 0.15, Sport.BIKE: 0.52, Sport.RUN: 0.33}


def _peak(beginner: float, intermediate: float, advanced: float) -> dict[Level, float]:
    return {Level.BEGINNER: beginner, Level.INTERMEDIATE: intermediate, Level.ADVANCED: advanced}


GOAL_PROFILES: dict[GoalType, GoalProfile] = {
    GoalType.SPRINT_TRI: GoalProfile(6, 12, 1, 2, TRI_SPLIT_SHORT, _peak(6, 8, 11)),
    GoalType.OLYMPIC_TRI: GoalProfile(8, 16, 1, 3, TRI_SPLIT_SHORT, _peak(7, 10, 13)),
    GoalType.HALF_TRI: GoalProfile(12, 20, 2, 4, TRI_SPLIT_LONG, _peak(9, 12, 15)),
    GoalType.FULL_TRI: GoalProfile(20, 30, 2, 5, TRI_SPLIT_LONG, _peak(12, 15, 20)),
    GoalType.RUN_FOCUS: GoalProfile(
        6, 14, 1, 3, {Sport.RUN: 0.85, Sport.BIKE: 0.15}, _peak(4, 6, 9)
    ),
    GoalType.BIKE_FOCUS: GoalProfile(
        6, 14, 1, 3, {Sport.BIKE: 0.85, Sport.RUN: 0.15}, _peak(5, 8, 12)
    ),
    GoalType.SWIM_FOCUS: GoalProfile(
        6, 12, 1, 2, {Sport.SWIM: 0.75, Sport.RUN: 0.25}, _peak(3, 5, 8)
    ),
    GoalType.GENERAL_FITNESS: GoalProfile(
        1, 12, 0, 0, {Sport.SWIM: 0.2, Sport.BIKE: 0.4, Sport.RUN: 0.4}, _peak(4, 6, 8)
    ),
    GoalType.STRENGTH_FOCUS: GoalProfile(
        1, 12, 0, 0, {Sport.BIKE: 0.5, Sport.RUN: 0.5}, _peak(2, 3, 4)
    ),
}

PROGRESSION_CAP = {Level.BEGINNER: 0.06, Level.INTERMEDIATE: 0.08, Level.ADVANCED: 0.10}
RECOVERY_WEEK_FACTOR = 0.70
TAPER_FACTORS = (0.60, 0.45)  # by taper week; race week last
MIN_WEEKLY_HOURS = 2.0


@dataclass(frozen=True, slots=True)
class PlanWeek:
    index: int
    start: date
    phase: Phase
    recovery_week: bool
    target_hours: float
    race_week: bool = False


@dataclass(frozen=True, slots=True)
class Periodization:
    weeks: tuple[PlanWeek, ...]
    feasibility_codes: tuple[str, ...]
    start_hours: float
    peak_hours: float
    version: str = PERIODIZATION_VERSION


def week_start(day: date, starts_on: int = 0) -> date:
    return day - timedelta(days=(day.weekday() - starts_on) % 7)


def _phase_sequence(total: int, profile: GoalProfile, has_event: bool) -> list[Phase]:
    if not has_event or profile.taper_weeks == 0:
        # Rolling development blocks without a taper.
        return [Phase.BASE if (i // 6) % 2 == 0 else Phase.BUILD for i in range(total)]
    taper = min(profile.taper_weeks, max(1, total - 1))
    specific = min(profile.specific_weeks, max(0, total - taper - 1))
    remaining = total - taper - specific
    build = round(remaining * 0.4) if remaining >= 4 else max(0, remaining - 1)
    base = remaining - build
    return (
        [Phase.BASE] * base
        + [Phase.BUILD] * build
        + [Phase.RACE_SPECIFIC] * specific
        + [Phase.TAPER] * taper
    )


def _timeline(
    profile: AthleteProfile, gp: GoalProfile, start: date, first: date
) -> tuple[int, list[str]]:
    event = profile.goal.event_date
    if event is None:
        return gp.ideal_weeks, []
    if event <= start:
        raise ValueError("event date must be after plan start")
    total = (week_start(event, profile.week_starts_on) - first).days // 7 + 1
    return total, (["PLAN_TIMELINE_SHORT"] if total < gp.min_weeks else [])


def periodize(profile: AthleteProfile, start: date) -> Periodization:
    goal = profile.goal
    gp = GOAL_PROFILES[goal.type]
    first = week_start(start, profile.week_starts_on)
    total, codes = _timeline(profile, gp, start, first)

    phases = _phase_sequence(total, gp, goal.event_date is not None)
    level = profile.overall_level
    meso = 3 if level == Level.BEGINNER or profile.masters else 4
    cap = PROGRESSION_CAP[level] * (0.8 if profile.masters else 1.0)
    if profile.conservative_progression:
        cap *= 0.8
        codes.append("PLAN_CONSERVATIVE_LIFESTYLE")

    start_hours = max(MIN_WEEKLY_HOURS, profile.capacity.total_hours)
    available = profile.available_hours
    if start_hours > available:
        codes.append("PLAN_CAPACITY_EXCEEDS_AVAILABILITY")
        start_hours = available
    peak = min(available, max(start_hours, gp.peak_hours[level]))
    if peak < gp.peak_hours[level] * 0.6 and goal.type in TRIATHLON_GOALS:
        codes.append("PLAN_AVAILABILITY_LIMITS_GOAL")

    weeks: list[PlanWeek] = []
    hours = start_hours
    loading_count = 0
    last_loading = hours
    taper_idx = 0
    for i, phase in enumerate(phases):
        ws = first + timedelta(weeks=i)
        race_week = goal.event_date is not None and ws <= goal.event_date < ws + timedelta(days=7)
        if phase == Phase.TAPER:
            factor = TAPER_FACTORS[min(taper_idx, len(TAPER_FACTORS) - 1)]
            if race_week:
                factor = TAPER_FACTORS[-1]
            taper_idx += 1
            weeks.append(PlanWeek(i, ws, phase, False, round(last_loading * factor, 2), race_week))
            continue
        loading_count += 1
        recovery = loading_count % meso == 0 and i < len(phases) - 1
        if recovery:
            target = last_loading * RECOVERY_WEEK_FACTOR
        else:
            if i > 0:
                hours = min(peak, last_loading * (1 + cap))
            target = hours
            last_loading = hours
        weeks.append(PlanWeek(i, ws, phase, recovery, round(target, 2), race_week))
    if peak > start_hours and weeks and max(w.target_hours for w in weeks) < peak * 0.95:
        codes.append("PLAN_PEAK_NOT_REACHED_SAFELY")
    return Periodization(tuple(weeks), tuple(codes), start_hours, peak)


def sport_split(goal: GoalType) -> dict[Sport, float]:
    return dict(GOAL_PROFILES[goal].split)


def weeks_until(day: date, event: date) -> int:
    return math.ceil((event - day).days / 7)

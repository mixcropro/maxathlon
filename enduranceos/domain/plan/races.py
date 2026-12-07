"""Races in the season: A (goal), B (important), C (training races).

- A race: the plan's periodization peaks and tapers for it; race day appears in the calendar.
- B race: short mini-taper (last 3 days easier, no hard intervals, no strength in the last
  4 days) and 2 easy days after.
- C race: treated as a hard session: easy day before, easy day after, no heavy legs 2 days before.
Adjustments never add volume; they only reduce or replace sessions around the race.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from enduranceos.domain.activity import Sport
from enduranceos.domain.athlete import GoalType
from enduranceos.domain.schedule import QUALITY_KINDS, PlannedSession, PlanSource, SessionKind

# Rough race durations (minutes) for calendar and load purposes; refined by race-prep.
RACE_MINUTES = {
    GoalType.SPRINT_TRI: 80,
    GoalType.OLYMPIC_TRI: 150,
    GoalType.HALF_TRI: 330,
    GoalType.FULL_TRI: 720,
    GoalType.RUN_FOCUS: 60,
    GoalType.BIKE_FOCUS: 180,
    GoalType.SWIM_FOCUS: 40,
    GoalType.GENERAL_FITNESS: 60,
    GoalType.STRENGTH_FOCUS: 60,
}
RACE_SPORT = {
    GoalType.RUN_FOCUS: Sport.RUN,
    GoalType.BIKE_FOCUS: Sport.BIKE,
    GoalType.SWIM_FOCUS: Sport.SWIM,
}


@dataclass(frozen=True, slots=True)
class RaceRef:
    day: date
    priority: str  # A | B | C
    goal: GoalType
    name: str = ""
    minutes: int | None = None


def race_session(race: RaceRef) -> PlannedSession:
    return PlannedSession(
        id=f"race-{race.day.isoformat()}",
        sport=RACE_SPORT.get(race.goal, Sport.OTHER),
        kind=SessionKind.RACE,
        local_date=race.day,
        duration_s=(race.minutes or RACE_MINUTES.get(race.goal, 90)) * 60,
        key=True,
        source=PlanSource.ENGINE,
        title=f"{race.priority} race: {race.name or race.goal.value.replace('_', ' ')}",
    )


def _ease(s: PlannedSession, factor: float) -> PlannedSession:
    kind = SessionKind.EASY if s.sport == Sport.RUN else SessionKind.ENDURANCE
    if s.sport == Sport.SWIM:
        kind = SessionKind.TECHNIQUE
    new_kind = (
        kind
        if s.kind in QUALITY_KINDS or s.kind in (SessionKind.LONG, SessionKind.BRICK)
        else s.kind
    )
    return replace(s, kind=new_kind, duration_s=max(20 * 60, s.duration_s * factor), key=False)


def adjust_for_races(
    sessions: Sequence[PlannedSession], races: Sequence[RaceRef], week: tuple[date, date]
) -> tuple[list[PlannedSession], list[str]]:
    """Reshape the days around each race by priority and put races inside ``week`` on the calendar.

    ``races`` may include races just outside the week (their before/after days can fall inside).
    """
    out = list(sessions)
    codes: list[str] = []
    for race in races:
        kept: list[PlannedSession] = []
        for s in out:
            days_before = (race.day - s.local_date).days
            if days_before == 0:
                continue  # race day: only the race itself
            kept.append(_around_race(s, race.priority, days_before))
        out = kept
        if week[0] <= race.day <= week[1]:
            out.append(race_session(race))
            codes.append(f"PLAN_RACE_{race.priority}")
    return sorted(out, key=lambda s: (s.local_date, s.id)), codes


def _around_race(s: PlannedSession, priority: str, days_before: int) -> PlannedSession:
    """``days_before`` > 0: before the race; < 0: after it."""
    if priority == "A" and -3 <= days_before < 0:
        return _ease(s, 0.6)  # recovery after the goal race (the taper handles the days before)
    if priority == "B" and (0 < days_before <= 3 or -2 <= days_before < 0):
        return _ease(s, 0.7 if days_before > 0 else 0.8)
    if priority == "C" and days_before in (1, -1):
        return _ease(s, 0.8)
    return s


def drop_strength_near_races(
    sessions: Sequence[PlannedSession], races: Sequence[RaceRef]
) -> list[PlannedSession]:
    """No strength in the last 4 days before a B race; no heavy legs 2 days before a C race."""
    out = []
    for s in sessions:
        if s.sport == Sport.STRENGTH:
            too_close = any(
                (r.priority == "B" and 0 < (r.day - s.local_date).days <= 4)
                or (
                    r.priority == "C"
                    and 0 < (r.day - s.local_date).days <= 2
                    and s.strength is not None
                    and s.strength.lower.value == "high"
                )
                for r in races
            )
            if too_close:
                continue
        out.append(s)
    return out

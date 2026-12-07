"""Season races: the goal (A) race from your profile plus B and C races you add."""

from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from enduranceos.db import AuditEvent, Race, User, Workout, WorkoutVersion
from enduranceos.domain.athlete import GoalType
from enduranceos.domain.plan.races import RaceRef
from enduranceos.services.profile import latest_profile


def list_races(s: Session, user_id: int) -> list[Race]:
    return list(s.scalars(select(Race).where(Race.user_id == user_id).order_by(Race.day)))


def race_refs(s: Session, user_id: int) -> list[RaceRef]:
    """All races the planner must respect: profile goal race (A) + added races."""
    refs = [
        RaceRef(r.day, r.priority, GoalType(r.goal_type), r.name) for r in list_races(s, user_id)
    ]
    form = latest_profile(s, user_id)
    if form and form.event_date and not any(r.day == form.event_date for r in refs):
        refs.append(RaceRef(form.event_date, "A", form.goal_type, form.event_name))
    return sorted(refs, key=lambda r: r.day)


def races_near(refs: list[RaceRef], start: date, end: date) -> list[RaceRef]:
    """Races whose before/after window touches [start, end]."""
    return [r for r in refs if start - timedelta(days=4) <= r.day <= end + timedelta(days=4)]


def add_race(
    s: Session, user: User, name: str, day: date, goal_type: GoalType, priority: str, today: date
) -> Race:
    if priority not in ("A", "B", "C"):
        raise ValueError("priority must be A, B or C")
    race = Race(
        user_id=user.id, name=name[:100], day=day, goal_type=goal_type.value, priority=priority
    )
    s.add(race)
    s.add(AuditEvent(user_id=user.id, action="race.added", details={"priority": priority}))
    _refresh_future_weeks(s, user.id, day, today)
    return race


def remove_race(s: Session, user: User, race_id: int, today: date) -> None:
    race = s.get(Race, race_id)
    if race is None or race.user_id != user.id:
        return
    day = race.day
    s.delete(race)
    s.add(AuditEvent(user_id=user.id, action="race.removed"))
    _refresh_future_weeks(s, user.id, day, today)


def _refresh_future_weeks(s: Session, user_id: int, around: date, today: date) -> None:
    """Remove upcoming, not-yet-done engine sessions in the weeks around the race so those
    weeks are rebuilt with the race taken into account (completed sessions and sessions you
    added yourself are kept)."""
    first = around - timedelta(days=around.weekday() + 7)  # Monday of the week before
    last = first + timedelta(days=20)  # through the week after the race week
    query = select(Workout).where(
        Workout.user_id == user_id,
        Workout.local_date.between(max(first, today), last),
        Workout.source == "engine",
        Workout.status == "scheduled",
    )
    for w in s.scalars(query):
        s.execute(delete(WorkoutVersion).where(WorkoutVersion.workout_id == w.id))
        s.delete(w)

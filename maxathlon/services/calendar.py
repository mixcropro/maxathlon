"""Calendar views: everything for a day in one place (plan, done, recovery, nutrition).

Month -> week -> day. Each day shows planned sessions (with "done as planned / harder /
partial..." once Garmin syncs), extra unplanned activities, the day's nutrition load and
your check-in readiness. The week view adds the coach's checks on the week as it stands.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon.db import Activity, CheckIn, User, Workout
from maxathlon.domain import nutrition
from maxathlon.domain.load import daily_threshold_loads, performance_management
from maxathlon.domain.readiness import LoadContext, assess_readiness
from maxathlon.services import data
from maxathlon.services.coaching import STATE_LABEL
from maxathlon.services.plan import active_plan, current_contents, week_check

SPORT_ICON = {
    "swim": "🏊",
    "bike": "🚴",
    "run": "🏃",
    "strength": "🏋️",
    "mobility": "🧘",
    "other": "•",
}
HARD_KINDS = {"threshold", "vo2", "race_pace", "tempo"}


@dataclass(slots=True)
class PlannedItem:
    workout: Workout
    content: dict[str, Any]
    execution: dict[str, Any] | None

    @property
    def icon(self) -> str:
        return SPORT_ICON.get(self.workout.sport, "•")


@dataclass(slots=True)
class Day:
    day: date
    planned: list[PlannedItem] = field(default_factory=list)
    unplanned: list[Activity] = field(default_factory=list)
    planned_min: int = 0
    done_min: int = 0
    readiness: tuple[str, str] | None = None  # (icon, label) when a check-in exists
    nutrition_load: str = "rest"
    phase: str = ""
    week_hours: float | None = None  # plan target for the week (shown on Mondays)

    @property
    def has_hard(self) -> bool:
        return any(
            p.workout.kind in HARD_KINDS and p.workout.status != "cancelled" for p in self.planned
        )


def activity_highlights(a: Activity) -> str:
    """Format duration, sport-relevant metrics, HR, kcal, training load and TE for display."""
    ex = a.extra or {}
    parts: list[str] = []
    dur_min = round((a.duration_s or 0) / 60)
    moving_s = ex.get("moving_duration_s")
    if (
        isinstance(moving_s, (int, float))
        and a.sport in ("strength", "mobility", "swim", "other")
        and 0 < moving_s < (a.duration_s or 0) - 120
    ):
        parts.append(f"{dur_min} min ({round(moving_s / 60)} min active)")
    else:
        parts.append(f"{dur_min} min")

    if a.distance_m and a.distance_m > 0:
        if a.sport == "swim":
            parts.append(f"{round(a.distance_m)} m")
        else:
            parts.append(f"{a.distance_m / 1000:.1f} km")

    if a.sport == "bike":
        if a.avg_power_w:
            np = f" (NP {round(a.normalized_power_w)} W)" if a.normalized_power_w else ""
            parts.append(f"{round(a.avg_power_w)} W{np}")
        if a.elevation_gain_m and a.elevation_gain_m >= 5:
            parts.append(f"+{round(a.elevation_gain_m)} m")
    elif a.sport == "run":
        if a.avg_speed_mps and a.avg_speed_mps > 0:
            sec_per_km = 1000 / a.avg_speed_mps
            m, s = divmod(round(sec_per_km), 60)
            parts.append(f"{m}:{s:02d}/km")
        if a.elevation_gain_m and a.elevation_gain_m >= 5:
            parts.append(f"+{round(a.elevation_gain_m)} m")
        if ex.get("avg_cadence"):
            parts.append(f"{round(ex['avg_cadence'])} spm")
    elif a.sport == "swim" and ex.get("swolf"):
        parts.append(f"SWOLF {round(ex['swolf'])}")
    elif a.sport == "strength" and (ex.get("total_sets") or ex.get("total_reps")):
        sets = round(ex["total_sets"]) if ex.get("total_sets") else None
        reps = round(ex["total_reps"]) if ex.get("total_reps") else None
        if sets and reps:
            parts.append(f"{sets} sets / {reps} reps")
        elif sets:
            parts.append(f"{sets} sets")

    if a.avg_hr_bpm:
        max_hr = f" (max {round(ex['max_hr_bpm'])})" if ex.get("max_hr_bpm") else ""
        parts.append(f"HR {round(a.avg_hr_bpm)}{max_hr}")
    if ex.get("calories"):
        parts.append(f"{round(ex['calories'])} kcal")
    if ex.get("garmin_load"):
        parts.append(f"Load {round(ex['garmin_load'])}")
    if ex.get("aerobic_te") is not None or ex.get("anaerobic_te") is not None:
        aer = f"{ex['aerobic_te']:.1f}" if ex.get("aerobic_te") is not None else "-"
        ana = f"{ex['anaerobic_te']:.1f}" if ex.get("anaerobic_te") is not None else "-"
        lbl = f" {ex['te_label'].lower()}" if ex.get("te_label") else ""
        parts.append(f"TE {aer}/{ana}{lbl}")
    return " · ".join(parts)


def _days(s: Session, user: User, start: date, n: int) -> list[Day]:
    end = start + timedelta(days=n - 1)
    days = {start + timedelta(days=i): Day(start + timedelta(days=i)) for i in range(n)}
    workouts = list(
        s.scalars(
            select(Workout)
            .where(Workout.user_id == user.id, Workout.local_date.between(start, end))
            .order_by(Workout.local_date, Workout.start_time)
        )
    )
    contents = current_contents(s, workouts)
    for w in workouts:
        content, _ = contents.get(w.id, ({}, []))
        d = days[w.local_date]
        d.planned.append(PlannedItem(w, content, w.feedback.get("execution")))
        if w.status != "cancelled":
            d.planned_min += round(content.get("duration_s", 0) / 60)
    activities = s.scalars(
        select(Activity).where(
            Activity.user_id == user.id,
            Activity.local_date.between(start, end),
            Activity.duplicate_of.is_(None),
        )
    )
    for a in activities:
        d = days[a.local_date]
        d.done_min += round(a.duration_s / 60)
        if a.workout_id is None:
            d.unplanned.append(a)
    checkins = {
        c.day: c
        for c in s.scalars(
            select(CheckIn).where(CheckIn.user_id == user.id, CheckIn.day.between(start, end))
        )
    }
    if checkins:
        wellness = data.wellness(s, user.id, today=end)
        acts = data.activities(s, user.id, days=90 + n, today=end)
        pmc_by_day: dict[date, LoadContext] = {}
        if acts:
            daily = daily_threshold_loads(acts, data.anchors(s, user.id, end).threshold())
            for pt in performance_management(daily, start - timedelta(days=89), end):
                pmc_by_day[pt.day] = LoadContext(ctl=pt.ctl, tsb=pt.tsb)
        for day, c in checkins.items():
            r = assess_readiness(
                day, data.to_checkin(day, c.data), wellness, pmc_by_day.get(day, LoadContext())
            )
            days[day].readiness = STATE_LABEL[r.state]
    plan = active_plan(s, user.id)
    plan_weeks = {w["start"]: w for w in (plan.weeks if plan else [])}
    for d in days.values():
        hard = sum(
            round(p.content.get("duration_s", 0) / 60)
            for p in d.planned
            if p.workout.kind in HARD_KINDS
        )
        d.nutrition_load = nutrition.classify_day(d.planned_min, hard).value
        monday = d.day - timedelta(days=d.day.weekday())
        week = plan_weeks.get(monday.isoformat())
        if week:
            d.phase = week["phase"] + (" (recovery)" if week["recovery"] else "")
            if week.get("race_week"):
                d.phase += " · race week"
            d.week_hours = week["hours"]
    return [days[k] for k in sorted(days)]


def month_view(s: Session, user: User, any_day: date) -> tuple[date, list[list[Day]]]:
    first = any_day.replace(day=1)
    grid_start = first - timedelta(days=first.weekday())
    next_month = (first + timedelta(days=32)).replace(day=1)
    weeks = ((next_month - grid_start).days + 6) // 7
    days = _days(s, user, grid_start, weeks * 7)
    return first, [days[i * 7 : (i + 1) * 7] for i in range(weeks)]


def week_view(s: Session, user: User, start: date) -> tuple[list[Day], list[str]]:
    return _days(s, user, start, 7), week_check(s, user, start)


def day_view(
    s: Session, user: User, day: date
) -> tuple[Day, dict[str, Any], dict[str, Any] | None]:
    [d] = _days(s, user, day, 1)
    form_weight = None
    from maxathlon.services.profile import latest_profile

    form = latest_profile(s, user.id)
    if form:
        form_weight = form.weight_kg
    hard = sum(
        round(p.content.get("duration_s", 0) / 60)
        for p in d.planned
        if p.workout.kind in HARD_KINDS
    )
    plan = nutrition.daily_plan(d.planned_min, hard_minutes=hard, body_mass_kg=form_weight)
    from maxathlon.services.insights import logged_nutrition

    conditions = frozenset(form.medical_conditions) if form else frozenset()
    intake = None if "eating_disorder" in conditions else logged_nutrition(s, user.id, day)
    food = {
        "load": plan.load.value,
        "carbs": plan.carbs.text(),
        "protein": plan.protein.text(),
        "per_meal": plan.protein_per_meal.text(),
        "notes": list(plan.notes),
        "intake": intake,
    }
    c = s.scalars(select(CheckIn).where(CheckIn.user_id == user.id, CheckIn.day == day)).first()
    return d, food, (c.data if c else None)

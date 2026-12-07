"""Training plan: create, materialize weeks (rolling, adaptive), calendar, workout content.

Weeks are generated just ahead of time (current + next week) so each week uses the latest
data. Adaptive progression: if last week had several caution/stop days or low completion,
the next week's volume is held instead of increased (reason PLAN_PROGRESSION_HELD).
"""

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from enduranceos.content.loader import load_catalog, load_strength_templates, load_workout_library
from enduranceos.db import AuditEvent, CheckIn, Plan, User, Workout, WorkoutVersion
from enduranceos.domain.activity import Sport
from enduranceos.domain.plan.builder import PlannedWorkout, build_week
from enduranceos.domain.plan.periodization import PlanWeek, periodize, week_start
from enduranceos.domain.plan.validators import ValidationContext
from enduranceos.domain.plan.workouts import STIMULUS, resolve_target
from enduranceos.domain.schedule import Phase
from enduranceos.domain.strength.progression import Prescription, next_prescription
from enduranceos.services import data
from enduranceos.services.profile import ProfileForm, latest_profile, to_athlete


def active_plan(s: Session, user_id: int) -> Plan | None:
    return s.scalars(
        select(Plan).where(Plan.user_id == user_id, Plan.active.is_(True)).order_by(Plan.id.desc())
    ).first()


def create_plan(s: Session, user: User, start: date) -> Plan:
    form = latest_profile(s, user.id)
    if form is None:
        raise ValueError("Complete your profile first.")
    athlete = to_athlete(user.id, form)
    periodization = periodize(athlete, start)
    for old in s.scalars(select(Plan).where(Plan.user_id == user.id, Plan.active.is_(True))):
        old.active = False
    # Remove future engine-generated workouts that were never touched.
    for w in s.scalars(
        select(Workout).where(
            Workout.user_id == user.id,
            Workout.local_date >= start,
            Workout.source == "engine",
            Workout.status == "scheduled",
        )
    ):
        s.delete(w)
    plan = Plan(
        user_id=user.id,
        goal={
            "type": form.goal_type.value,
            "event_date": form.event_date.isoformat() if form.event_date else None,
            "event_name": form.event_name,
        },
        weeks=[
            {
                "index": w.index,
                "start": w.start.isoformat(),
                "phase": w.phase.value,
                "recovery": w.recovery_week,
                "hours": w.target_hours,
                "race_week": w.race_week,
            }
            for w in periodization.weeks
        ],
        notes=list(periodization.feasibility_codes),
    )
    s.add(plan)
    s.flush()
    s.add(AuditEvent(user_id=user.id, action="plan.created", subject=f"plan:{plan.id}"))
    ensure_weeks(s, user, plan, start)
    return plan


def _plan_week(raw: dict[str, Any]) -> PlanWeek:
    return PlanWeek(
        raw["index"],
        date.fromisoformat(raw["start"]),
        Phase(raw["phase"]),
        raw["recovery"],
        float(raw["hours"]),
        raw.get("race_week", False),
    )


def _week_workouts(s: Session, user_id: int, start: date) -> list[Workout]:
    end = start + timedelta(days=6)
    query = select(Workout).where(
        Workout.user_id == user_id, Workout.local_date.between(start, end)
    )
    return list(s.scalars(query))


def _planned_hours(s: Session, workouts: list[Workout]) -> float:
    return float(sum(current_content(s, w)[0].get("duration_s", 0) for w in workouts)) / 3600


def _poor_tolerance_days(s: Session, user_id: int, start: date) -> int:
    """Check-in days last week with high fatigue, pain or illness symptoms."""
    query = select(CheckIn).where(
        CheckIn.user_id == user_id, CheckIn.day.between(start, start + timedelta(days=6))
    )
    return sum(
        1
        for c in s.scalars(query)
        if (c.data.get("fatigue") or 0) >= 4 or c.data.get("pains") or c.data.get("symptoms")
    )


def _held_target(s: Session, user: User, week: PlanWeek) -> tuple[PlanWeek, list[str]]:
    """Adaptive progression: don't increase volume after a week of poor tolerance."""
    last_start = week.start - timedelta(days=7)
    last_week = _week_workouts(s, user.id, last_start)
    if not last_week:
        return week, []
    compliance = sum(w.status == "completed" for w in last_week) / len(last_week)
    poor_days = _poor_tolerance_days(s, user.id, last_start)
    last_hours = _planned_hours(s, last_week)
    if (poor_days >= 3 or compliance < 0.6) and 0 < last_hours < week.target_hours:
        return replace(week, target_hours=round(last_hours, 2)), ["PLAN_PROGRESSION_HELD"]
    return week, []


def ensure_weeks(s: Session, user: User, plan: Plan, today: date, ahead: int = 2) -> None:
    form = latest_profile(s, user.id)
    if form is None:
        return
    athlete = to_athlete(user.id, form)
    weeks = [_plan_week(w) for w in plan.weeks]
    current = week_start(today)
    history = data.activities(s, user.id, days=45)
    ctx = ValidationContext(
        recent_activities=history,
        race_dates=[form.event_date] if form.event_date else [],
    )
    for week in weeks:
        if not current <= week.start < current + timedelta(weeks=ahead):
            continue
        exists = s.scalars(
            select(Workout.id).where(
                Workout.user_id == user.id,
                Workout.plan_id == plan.id,
                Workout.local_date.between(week.start, week.start + timedelta(days=6)),
            )
        ).first()
        if exists:
            continue
        adjusted, extra_codes = _held_target(s, user, week)
        built = build_week(
            athlete,
            adjusted,
            load_workout_library(),
            load_catalog(),
            load_strength_templates(),
            ctx=ctx,
        )
        for pw in built.workouts:
            if pw.session.local_date < today:
                continue
            _persist(s, user.id, plan.id, pw, [*built.reason_codes, *extra_codes])


def _persist(
    s: Session, user_id: int, plan_id: int | None, pw: PlannedWorkout, week_codes: list[str]
) -> Workout:
    sess = pw.session
    w = Workout(
        user_id=user_id,
        plan_id=plan_id,
        local_date=sess.local_date,
        start_time=sess.start_local,
        sport=sess.sport.value,
        kind=sess.kind.value,
        key=sess.key,
        source=sess.source.value,
    )
    s.add(w)
    s.flush()
    s.add(
        WorkoutVersion(
            workout_id=w.id,
            version=1,
            content=workout_content(pw),
            reason_codes=list(dict.fromkeys([*pw.explanation, *week_codes])),
        )
    )
    return w


def workout_content(pw: PlannedWorkout) -> dict[str, Any]:
    sess = pw.session
    content: dict[str, Any] = {
        "title": sess.title or sess.kind.value.title(),
        "duration_s": sess.duration_s,
        "sport": sess.sport.value,
        "kind": sess.kind.value,
    }
    if pw.workout:
        t = pw.workout.template
        content.update(
            template_id=t.id,
            purpose=t.purpose,
            stimulus=STIMULUS.get(t.purpose, ""),
            equipment=list(t.equipment),
            fallback=list(t.fallback),
            fueling=pw.fueling,
            steps=[
                {
                    "kind": st.kind,
                    "duration_s": st.duration_s,
                    "repeat": st.repeat,
                    "instruction": st.instruction,
                    "target": {
                        "type": st.target.type,
                        "min": st.target.min,
                        "max": st.target.max,
                        "unit": st.target.unit,
                    },
                }
                for st in pw.workout.steps
            ],
            review=t.review_status,
        )
    if pw.strength:
        content.update(
            template_id=pw.strength.template_key,
            purpose="strength",
            stimulus="Strength and durability; supports running economy and injury resilience.",
            strength=[
                {
                    "key": b.exercise.key,
                    "name": b.exercise.name,
                    "role": b.role.value,
                    "sets": b.prescription.sets,
                    "rep_min": b.prescription.rep_min,
                    "rep_max": b.prescription.rep_max,
                    "rir_min": b.prescription.rir_min,
                    "rir_max": b.prescription.rir_max,
                    "rest_s": list(b.rest_s),
                    "cues": list(b.exercise.cues),
                    "substituted_from": b.substituted_from,
                }
                for b in pw.strength.exercises
            ],
            lower_demand=pw.strength.demand.lower.value,
        )
    return content


def current_content(s: Session, w: Workout) -> tuple[dict[str, Any], list[str]]:
    v = s.scalars(
        select(WorkoutVersion).where(
            WorkoutVersion.workout_id == w.id, WorkoutVersion.version == w.current_version
        )
    ).first()
    return (v.content, list(v.reason_codes)) if v else ({}, [])


def calendar(s: Session, user_id: int, start: date, days: int = 7) -> list[Workout]:
    return list(
        s.scalars(
            select(Workout)
            .where(
                Workout.user_id == user_id,
                Workout.local_date.between(start, start + timedelta(days=days - 1)),
            )
            .order_by(Workout.local_date, Workout.start_time)
        )
    )


def get_workout(s: Session, user_id: int, workout_id: int) -> Workout | None:
    w = s.get(Workout, workout_id)
    return w if w and w.user_id == user_id else None  # never another athlete's workout


def render_targets(s: Session, user_id: int, content: dict[str, Any]) -> list[dict[str, Any]]:
    """Resolve relative targets (e.g. 0.95-1.02 x FTP) to the athlete's own numbers.

    When an anchor is missing the target falls back (e.g. to RPE) and is labelled as such.
    """
    from enduranceos.domain.plan.workouts import Step, Target

    sport = Sport(content.get("sport", "other"))
    values = data.anchors(s, user_id).targets(sport)
    out = []
    for st in content.get("steps", []):
        step = Step(
            st["kind"], st["duration_s"], st["instruction"], Target(**st["target"]), st["repeat"]
        )
        r = resolve_target(step, sport, content.get("fallback", ["rpe"]), values)
        out.append(
            {**st, "target_text": r.display, "fallback_used": r.fallback_used, "note": r.note}
        )
    return out


def strength_suggestions(s: Session, user_id: int, content: dict[str, Any]) -> list[dict[str, Any]]:
    """Next load/reps per exercise from logged history (double progression)."""
    from enduranceos.content.loader import load_catalog

    history = data.strength_history(s, user_id)
    catalog = load_catalog()
    out = []
    for ex in content.get("strength", []):
        past = [h for h in history if h.exercise_key == ex["key"]]
        last_load = next((st.load_kg for h in reversed(past) for st in h.sets if st.load_kg), None)
        rx = Prescription(
            ex["key"],
            ex["sets"],
            ex["rep_min"],
            ex["rep_max"],
            ex["rir_min"],
            ex["rir_max"],
            last_load,
        )
        decision = next_prescription(rx, past, catalog.get(ex["key"]).increment_kg)
        nxt = decision.next
        out.append(
            {
                **ex,
                "suggested_load_kg": nxt.load_kg if nxt else None,
                "advice_codes": list(decision.reason_codes),
                "action": decision.action.value,
            }
        )
    return out


def set_status(
    s: Session, user_id: int, workout_id: int, status: str, feedback: dict[str, Any]
) -> None:
    w = get_workout(s, user_id, workout_id)
    if w is None or status not in ("completed", "skipped", "scheduled"):
        return
    w.status = status
    w.feedback = {**w.feedback, **{k: v for k, v in feedback.items() if v not in (None, "")}}
    s.add(AuditEvent(user_id=user_id, action=f"workout.{status}", subject=f"workout:{w.id}"))


def form_for(s: Session, user_id: int) -> ProfileForm | None:
    return latest_profile(s, user_id)

"""Graded return to training: start, show the next sessions, advance by how you feel.

While active, return sessions replace the plan's sessions for the next days (the replaced
sessions are kept as "cancelled" with a reason). When the return is complete, the normal
plan is rebuilt from the current week.
"""

from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from enduranceos.db import AuditEvent, ReturnPlan, User, Workout, WorkoutVersion
from enduranceos.domain.return_to_training import (
    Feedback,
    Kind,
    Progress,
    Stage,
    next_stage,
    stages_for,
)
from enduranceos.services.plan import add_workout

REPLACED = "replaced_by_return_plan"


def active_return_plan(s: Session, user_id: int) -> ReturnPlan | None:
    return s.scalars(
        select(ReturnPlan).where(ReturnPlan.user_id == user_id, ReturnPlan.status == "active")
    ).first()


def stages(plan: ReturnPlan) -> tuple[Stage, ...]:
    return stages_for(Kind(plan.kind), plan.area or None, plan.days_off)


def start(s: Session, user: User, kind: Kind, area: str, days_off: int, today: date) -> ReturnPlan:
    old = active_return_plan(s, user.id)
    if old is not None:
        old.status = "stopped"
    plan = ReturnPlan(
        user_id=user.id,
        kind=kind.value,
        area=area[:32],
        days_off=max(0, min(days_off, 90)),
        stage=1,
        stage_started=today,
        history=[],
    )
    s.add(plan)
    s.flush()
    s.add(
        AuditEvent(
            user_id=user.id, action="return.started", details={"kind": kind.value, "area": area}
        )
    )
    materialize(s, user, plan, today)
    return plan


def materialize(s: Session, user: User, plan: ReturnPlan, today: date, days: int = 7) -> None:
    """Replace upcoming plan sessions with the current stage's sessions."""
    stage = stages(plan)[plan.stage - 1]
    end = today + timedelta(days=days - 1)
    for w in s.scalars(
        select(Workout).where(
            Workout.user_id == user.id,
            Workout.local_date.between(today, end),
            Workout.status == "scheduled",
        )
    ):
        if w.feedback.get("return_session"):
            s.execute(delete(WorkoutVersion).where(WorkoutVersion.workout_id == w.id))
            s.delete(w)  # previous stage's sessions are regenerated below
        else:
            w.status = "cancelled"
            w.feedback = {**w.feedback, "reason": REPLACED}
    s.flush()
    if not stage.sessions:
        return
    for i in range(days):
        day = today + timedelta(days=i)
        if stage.alternate_days and i % 2 == 1:
            continue
        for session in stage.sessions:
            w, _ = add_workout(
                s,
                user,
                day,
                session.sport,
                session.kind,
                session.minutes,
                title=f"Return: {session.title}",
            )
            w.source = "engine"
            w.plan_id = None
            w.feedback = {"return_session": True}
            _set_note(s, w, f"{stage.name}: {session.note} {stage.guidance}")


def _set_note(s: Session, w: Workout, note: str) -> None:
    version = s.scalars(
        select(WorkoutVersion).where(
            WorkoutVersion.workout_id == w.id, WorkoutVersion.version == w.current_version
        )
    ).first()
    if version is not None:
        version.content = {**version.content, "note": note}  # new dict: change is saved


def record(s: Session, user: User, feedback: Feedback, today: date) -> Progress | None:
    """Update the return plan after a check-in about how the last session felt."""
    plan = active_return_plan(s, user.id)
    if plan is None:
        return None
    days_in_stage = (today - plan.stage_started).days
    progress = next_stage(stages(plan), plan.stage, days_in_stage, feedback)
    plan.history = [
        *plan.history,
        {
            "day": today.isoformat(),
            "feedback": feedback.value,
            "stage": plan.stage,
            "action": progress.action,
        },
    ]
    if progress.action == "stop":
        plan.status = "stopped"  # red flag: nothing scheduled until a doctor has seen you
        for w in s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.local_date >= today,
                Workout.status == "scheduled",
            )
        ):
            w.status = "cancelled"
            w.feedback = {**w.feedback, "reason": "medical_stop"}
    elif progress.action == "done":
        finish(s, user, plan, today)
    else:
        if progress.stage != plan.stage:
            plan.stage = progress.stage
            plan.stage_started = today
        materialize(s, user, plan, today + timedelta(days=1))
    s.add(
        AuditEvent(
            user_id=user.id, action=f"return.{progress.action}", details={"stage": progress.stage}
        )
    )
    return progress


def finish(s: Session, user: User, plan: ReturnPlan, today: date) -> None:
    """Return complete: remove remaining return sessions; the plan rebuilds the coming days
    (replaced sessions stay in history as cancelled)."""
    plan.status = "done"
    for w in s.scalars(
        select(Workout).where(Workout.user_id == user.id, Workout.local_date > today)
    ):
        if w.feedback.get("return_session") and w.status == "scheduled":
            s.execute(delete(WorkoutVersion).where(WorkoutVersion.workout_id == w.id))
            s.delete(w)

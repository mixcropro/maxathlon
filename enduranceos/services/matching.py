"""Connect completed activities to the plan: match, assess execution, update the calendar.

Runs after every sync/upload. The coach (and you) then see, for each planned session,
whether it was done and how it went, e.g. "Planned 60 min endurance ride; did 62 min,
IF 0.68 (expected 0.55-0.78): done as planned."
"""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from enduranceos.db import Activity, AuditEvent, Workout
from enduranceos.domain.activity import Sport
from enduranceos.domain.execution import Anchors, PlannedRef, assess, match
from enduranceos.services import data
from enduranceos.services.plan import current_content

LOOKBACK_DAYS = 14


def _anchors(s: Session, user_id: int, sport: Sport) -> Anchors:
    cur = data.anchors(s, user_id)
    lthr = cur.bike_lthr if sport == Sport.BIKE else cur.run_lthr
    return Anchors(
        ftp_w=cur.ftp.value if cur.ftp else None,
        run_threshold_mps=cur.run_threshold.value if cur.run_threshold else None,
        css_mps=cur.css.value if cur.css else None,
        lthr_bpm=lthr.value if lthr else None,
    )


def _planned_refs(s: Session, user_id: int, since: date) -> list[PlannedRef]:
    workouts = s.scalars(
        select(Workout).where(
            Workout.user_id == user_id,
            Workout.local_date >= since,
            Workout.status.in_(["scheduled", "completed", "partial"]),
        )
    )
    refs = []
    for w in workouts:
        content, _ = current_content(s, w)
        refs.append(
            PlannedRef(
                workout_id=w.id,
                day=w.local_date,
                sport=Sport(w.sport),
                kind=w.kind,
                duration_s=float(content.get("duration_s", 3600)),
                already_matched=bool(w.feedback.get("activity_id")),
            )
        )
    return refs


def link(s: Session, user_id: int, activity: Activity, workout: Workout) -> dict[str, Any]:
    """Link one activity to one planned workout and store the execution analysis."""
    content, _ = current_content(s, workout)
    summary = data.to_summary(activity)
    ref = PlannedRef(
        workout.id,
        workout.local_date,
        Sport(workout.sport),
        workout.kind,
        float(content.get("duration_s", 3600)),
    )
    result = assess(summary, ref, _anchors(s, user_id, summary.sport), content.get("title", ""))
    activity.workout_id = workout.id
    workout.status = "completed" if result.completed else "partial"
    workout.feedback = {
        **workout.feedback,
        "activity_id": activity.id,
        "execution": {
            "verdict": result.verdict,
            "summary": result.summary,
            "duration_ratio": round(result.duration_ratio, 2),
            "intensity": round(result.intensity, 2) if result.intensity else None,
            "basis": result.intensity_basis,
            "codes": list(result.reason_codes),
        },
    }
    s.add(
        AuditEvent(
            user_id=user_id,
            action="workout.matched",
            subject=f"workout:{workout.id}",
            details={"activity": activity.id, "verdict": result.verdict},
        )
    )
    return workout.feedback["execution"]  # type: ignore[no-any-return]


def match_recent(s: Session, user_id: int, today: date) -> int:
    """Match all not-yet-linked activities of the last two weeks. Returns matches made."""
    since = today - timedelta(days=LOOKBACK_DAYS)
    activities = s.scalars(
        select(Activity)
        .where(
            Activity.user_id == user_id,
            Activity.local_date >= since,
            Activity.workout_id.is_(None),
            Activity.duplicate_of.is_(None),
        )
        .order_by(Activity.start_utc)
    ).all()
    if not activities:
        return 0
    refs = _planned_refs(s, user_id, since)
    made = 0
    for act in activities:
        found = match(data.to_summary(act), refs)
        if found is None:
            continue
        workout = s.get(Workout, found.workout_id)
        if workout is None or workout.user_id != user_id:
            continue
        link(s, user_id, act, workout)
        refs = [
            r
            if r.workout_id != found.workout_id
            else PlannedRef(r.workout_id, r.day, r.sport, r.kind, r.duration_s, True)
            for r in refs
        ]
        made += 1
    return made


def unlink(s: Session, user_id: int, workout: Workout) -> None:
    """Undo a wrong match: the activity becomes unplanned and the workout scheduled again."""
    activity_id = workout.feedback.get("activity_id")
    if activity_id:
        act = s.get(Activity, activity_id)
        if act and act.user_id == user_id:
            act.workout_id = None
    workout.feedback = {
        k: v for k, v in workout.feedback.items() if k not in ("activity_id", "execution")
    }
    workout.status = "scheduled"


def activities_on(s: Session, user_id: int, day: date) -> list[Activity]:
    return list(
        s.scalars(
            select(Activity)
            .where(
                Activity.user_id == user_id,
                Activity.local_date == day,
                Activity.duplicate_of.is_(None),
            )
            .order_by(Activity.start_utc)
        )
    )

"""Training plan: create, materialize weeks (rolling, adaptive), calendar, workout content.

Weeks are generated just ahead of time (current + next week) so each week uses the latest
data. Adaptive progression: if last week had several caution/stop days or low completion,
the next week's volume is held instead of increased (reason PLAN_PROGRESSION_HELD).
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, time, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from maxathlon.content.loader import load_strength_templates, load_workout_library
from maxathlon.db import (
    Activity,
    AuditEvent,
    CheckIn,
    Plan,
    User,
    Workout,
    WorkoutVersion,
    utcnow,
)
from maxathlon.domain.activity import Sport
from maxathlon.domain.athlete import AthleteProfile, Level
from maxathlon.domain.explain import describe, describe_all
from maxathlon.domain.plan.builder import PlannedWorkout, build_week, compose_week
from maxathlon.domain.plan.periodization import GOAL_PROFILES, PlanWeek, periodize, week_start
from maxathlon.domain.plan.validators import ValidationContext, validate_week
from maxathlon.domain.plan.workouts import (
    STIMULUS,
    fueling_note,
    resolve_target,
    scale,
    select_template,
)
from maxathlon.domain.schedule import (
    QUALITY_KINDS,
    Phase,
    PlannedSession,
    PlanSource,
    SessionKind,
    StrengthDemand,
)
from maxathlon.domain.strength.catalog import Catalog
from maxathlon.domain.strength.catalog import Level as DemandLevel
from maxathlon.domain.strength.interference import Priority
from maxathlon.domain.strength.routine import routine_context
from maxathlon.domain.strength.session import StrengthTemplate, build_session
from maxathlon.domain.strength.substitution import SubstitutionContext
from maxathlon.services import data
from maxathlon.services.profile import ProfileForm, latest_profile, to_athlete


def active_plan(s: Session, user_id: int) -> Plan | None:
    return s.scalars(
        select(Plan).where(Plan.user_id == user_id, Plan.active.is_(True)).order_by(Plan.id.desc())
    ).first()


def create_plan(s: Session, user: User, start: date, choice: str = "coach") -> Plan:
    """Create the active plan. ``choice``: a PLAN_CHOICES key, or "own" (you add sessions)."""
    form = latest_profile(s, user.id)
    if form is None:
        raise ValueError("Complete your profile first.")
    athlete = athlete_for_choice(user.id, form, choice)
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
        s.execute(delete(WorkoutVersion).where(WorkoutVersion.workout_id == w.id))
        s.delete(w)
    plan = Plan(
        user_id=user.id,
        goal={
            "type": form.goal_type.value,
            "event_date": form.event_date.isoformat() if form.event_date else None,
            "event_name": form.event_name,
            "choice": choice,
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
    contents = current_contents(s, workouts)
    return float(sum(contents.get(w.id, ({}, []))[0].get("duration_s", 0) for w in workouts)) / 3600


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


def with_routines(
    s: Session, user_id: int, athlete: AthleteProfile, week_start_day: date
) -> tuple[AthleteProfile, Catalog, dict[str, StrengthTemplate]]:
    """The athlete with your own strength routines (if any) for the week starting then."""
    from maxathlon.services import strength

    rot = strength.rotation_for(s, user_id, week_start_day)
    templates = {**load_strength_templates(), **rot.templates}
    if not rot.routines:
        return athlete, rot.catalog, templates
    return (
        replace(athlete, strength_routines=rot.routines, strength_routine_start=rot.start),
        rot.catalog,
        templates,
    )


def ensure_weeks(s: Session, user: User, plan: Plan, today: date, ahead: int = 2) -> None:
    """Generate the coming weeks just in time, so each week uses your latest data.

    A week is (re)generated when it has no upcoming engine sessions left; days that already
    have engine sessions (done, modified or past) are kept. Races reshape the days around
    them. While a return-to-training plan is active, it controls the calendar instead.
    """
    from maxathlon.services.races import race_refs, races_near
    from maxathlon.services.return_plan import active_return_plan

    form = latest_profile(s, user.id)
    choice = plan.goal.get("choice", "coach")
    if form is None or choice == "own" or active_return_plan(s, user.id) is not None:
        return
    athlete = athlete_for_choice(user.id, form, choice)
    refs = race_refs(s, user.id)
    ctx = ValidationContext(
        recent_activities=data.activities(s, user.id, days=45, today=today),
        race_dates=[r.day for r in refs],
    )
    current = week_start(today)
    for week in (_plan_week(w) for w in plan.weeks):
        if not current <= week.start < current + timedelta(weeks=ahead):
            continue
        week_end = week.start + timedelta(days=6)
        in_week = s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.source == "engine",
                Workout.local_date.between(week.start, week_end),
            )
        )
        # Sessions you removed still count (we never re-add them); sessions the system
        # replaced (e.g. by a return-to-training plan) free their day again.
        engine = [w for w in in_week if w.feedback.get("reason") != "replaced_by_return_plan"]
        if any(w.local_date >= today for w in engine):
            continue  # already generated
        taken_days = {w.local_date for w in engine}
        adjusted, extra_codes = _held_target(s, user, week)
        week_athlete, catalog, templates = with_routines(s, user.id, athlete, week.start)
        built = build_week(
            week_athlete,
            adjusted,
            load_workout_library(),
            catalog,
            templates,
            ctx=ctx,
            races=races_near(refs, week.start, week_end),
        )
        for pw in built.workouts:
            if pw.session.local_date < today or pw.session.local_date in taken_days:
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


def current_contents(
    s: Session, workouts: Sequence[Workout]
) -> dict[int, tuple[dict[str, Any], list[str]]]:
    """Batch-load current WorkoutVersion content & reason_codes for many workouts."""
    if not workouts:
        return {}
    wanted = {w.id: w.current_version for w in workouts}
    rows = s.scalars(select(WorkoutVersion).where(WorkoutVersion.workout_id.in_(wanted)))
    out: dict[int, tuple[dict[str, Any], list[str]]] = {}
    for v in rows:
        if wanted.get(v.workout_id) == v.version:
            out[v.workout_id] = (v.content, list(v.reason_codes))
    return out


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
    from maxathlon.domain.plan.workouts import Step, Target

    sport = Sport(content.get("sport", "other"))
    values = data.anchors(s, user_id).targets(sport)
    out = []
    for st in content.get("steps", []):
        if "target" not in st:
            out.append(
                {
                    "kind": st.get("kind", "Block"),
                    "repeat": st.get("repeat", 1),
                    "duration_s": st.get("duration_s", 0),
                    "target_text": st.get("custom_target", ""),
                    "fallback_used": False,
                    "note": "",
                    "instruction": st.get("instruction", ""),
                }
            )
            continue
        step = Step(
            st["kind"], st["duration_s"], st["instruction"], Target(**st["target"]), st["repeat"]
        )
        r = resolve_target(step, sport, content.get("fallback", ["rpe"]), values)
        out.append(
            {**st, "target_text": r.display, "fallback_used": r.fallback_used, "note": r.note}
        )
    return out


def strength_suggestions(
    s: Session, user_id: int, content: dict[str, Any], day: date | None = None
) -> list[dict[str, Any]]:
    """Last time and this session's targets per exercise (see services.strength)."""
    from maxathlon.services import strength
    from maxathlon.services.sync import now_local_date

    user = s.get(User, user_id)
    today = now_local_date(user) if user else None
    return strength.session_plan(s, user_id, content, day=day, today=today)


def set_status(
    s: Session, user_id: int, workout_id: int, status: str, feedback: dict[str, Any]
) -> None:
    w = get_workout(s, user_id, workout_id)
    if w is None or status not in ("completed", "skipped", "scheduled"):
        return
    w.status = status
    w.feedback = {**w.feedback, **{k: v for k, v in feedback.items() if v not in (None, "")}}
    rpe = _rpe(feedback.get("rpe"))
    linked = s.get(Activity, w.feedback["activity_id"]) if w.feedback.get("activity_id") else None
    if linked is not None and linked.user_id == user_id and rpe is not None:
        linked.rpe = rpe  # session RPE -> training load even without power/pace/HR
    elif status == "completed" and linked is None:
        # Done without a Garmin recording (e.g. gym): log it so it counts in load and volume.
        content, _ = current_content(s, w)
        act = Activity(
            user_id=user_id,
            source="manual",
            external_id=f"workout-{w.id}",
            sport=w.sport,
            start_utc=utcnow(),
            local_date=w.local_date,
            duration_s=float(content.get("duration_s", 3600)),
            rpe=rpe,
            title=content.get("title", "")[:200],
            workout_id=w.id,
        )
        s.add(act)
        s.flush()
        w.feedback = {**w.feedback, "activity_id": act.id}
    s.add(AuditEvent(user_id=user_id, action=f"workout.{status}", subject=f"workout:{w.id}"))


def _rpe(value: Any) -> float | None:
    try:
        rpe = float(value)
    except (TypeError, ValueError):
        return None
    return rpe if 0 <= rpe <= 10 else None


def form_for(s: Session, user_id: int) -> ProfileForm | None:
    return latest_profile(s, user_id)


# ------------------------------------------------------------------ plan choices


@dataclass(frozen=True, slots=True)
class PlanChoice:
    key: str
    title: str
    description: str


PLAN_CHOICES = (
    PlanChoice(
        "coach",
        "Coach's recommendation",
        "Balanced for your goal, experience, time and strength preference.",
    ),
    PlanChoice(
        "endurance", "Endurance focus", "One fewer gym session; more time for swim, bike and run."
    ),
    PlanChoice(
        "strength",
        "Strength focus (hybrid)",
        "One more gym session and strength gets priority when sessions compete.",
    ),
    PlanChoice(
        "time_crunched",
        "Time-crunched",
        "Uses about 75% of your available time: fewer, more focused sessions.",
    ),
)


def athlete_for_choice(user_id: int, form: ProfileForm, choice: str) -> AthleteProfile:
    athlete = to_athlete(user_id, form)
    if choice == "endurance":
        return replace(
            athlete,
            strength_sessions_per_week=max(1, athlete.strength_sessions_per_week - 1),
            priority=Priority.ENDURANCE_FIRST,
        )
    if choice == "strength":
        return replace(
            athlete,
            strength_sessions_per_week=min(7, athlete.strength_sessions_per_week + 1),
            priority=Priority.STRENGTH_FIRST,
        )
    if choice == "time_crunched":
        # Cap available time at ~70% of what this goal would typically build to.
        typical_peak = GOAL_PROFILES[form.goal_type].peak_hours[athlete.overall_level]
        factor = min(0.75, 0.7 * typical_peak / max(athlete.available_hours, 1.0))
        days = tuple(
            replace(
                d,
                windows=tuple(
                    replace(w, minutes=max(20, int(w.minutes * factor))) for w in d.windows
                ),
            )
            for d in athlete.availability
        )
        return replace(athlete, availability=days)
    return athlete


@dataclass(frozen=True, slots=True)
class ChoicePreview:
    choice: PlanChoice
    weeks: int
    start_hours: float
    peak_hours: float
    sessions: list[str]  # first-week sessions, e.g. "Tue: bike threshold 55 min"
    notes: list[str]
    strength_by_phase: str  # e.g. "base 3 · build 3 · race-specific 2 · taper 1"
    priority: str


def plan_previews(s: Session, user: User, start: date) -> list[ChoicePreview]:
    form = latest_profile(s, user.id)
    if form is None:
        return []
    previews = []
    for choice in PLAN_CHOICES:
        athlete = athlete_for_choice(user.id, form, choice.key)
        p = periodize(athlete, start)
        athlete, catalog, templates = with_routines(s, user.id, athlete, p.weeks[0].start)
        first = build_week(athlete, p.weeks[0], load_workout_library(), catalog, templates)
        sessions = [
            f"{w.session.local_date:%a}: {w.session.sport.value} {w.session.kind.value} "
            f"{round(w.session.duration_s / 60)} min"
            for w in first.workouts
        ]
        by_phase: dict[str, int] = {}
        for week in p.weeks:
            if not week.recovery_week and week.phase.value not in by_phase:
                specs, _ = compose_week(athlete, week)
                by_phase[week.phase.value] = sum(1 for x in specs if x.sport == Sport.STRENGTH)
        strength_text = " · ".join(f"{k.replace('_', ' ')} {v}" for k, v in by_phase.items())
        previews.append(
            ChoicePreview(
                choice,
                len(p.weeks),
                p.start_hours,
                p.peak_hours,
                sessions,
                describe_all(p.feasibility_codes),
                strength_text,
                athlete.priority.value.replace("_", " "),
            )
        )
    return previews


# ------------------------------------------------- athlete edits (checked by the coach)


def week_check(s: Session, user: User, day: date) -> list[str]:
    """Run the coach's week rules on the calendar as it is now; returns readable warnings."""
    form = latest_profile(s, user.id)
    if form is None:
        return []
    start = week_start(day)
    sessions = []
    week_workouts = calendar(s, user.id, start)
    contents = current_contents(s, week_workouts)
    for w in week_workouts:
        if w.status == "cancelled":
            continue
        c, _ = contents.get(w.id, ({}, []))
        demand = None
        if w.sport == "strength":
            demand = StrengthDemand(
                DemandLevel(c.get("lower_demand", "moderate")), DemandLevel.MODERATE
            )
        sessions.append(
            PlannedSession(
                str(w.id),
                Sport(w.sport),
                SessionKind(w.kind),
                w.local_date,
                max(60.0, float(c.get("duration_s", 3600))),
                w.start_time,
                w.key,
                demand,
            )
        )
    ctx = ValidationContext(
        recent_activities=data.activities(s, user.id, days=45, today=day),
        race_dates=[form.event_date] if form.event_date else [],
    )
    violations = validate_week(sessions, to_athlete(user.id, form), ctx)
    return list(
        dict.fromkeys(
            f"{'Problem' if v.severity.value == 'hard' else 'Note'}: {describe(v.code)}"
            for v in violations
        )
    )


def add_workout(
    s: Session,
    user: User,
    day: date,
    sport: Sport,
    kind: SessionKind,
    minutes: int,
    *,
    start_time: time | None = None,
    title: str = "",
    routine_id: int | None = None,
    target: str = "",
    distance_m: int | None = None,
    blocks: str = "",
    notes: str = "",
) -> tuple[Workout, list[str]]:
    """You add a session. The coach builds its structure from the library and checks the week.

    Strength: the routine you picked, else your next routine in rotation, else the coach's.
    """
    form = latest_profile(s, user.id)
    level = to_athlete(user.id, form).level(sport) if form else Level.BEGINNER
    session = PlannedSession(
        "new",
        sport,
        kind,
        day,
        minutes * 60,
        start_time,
        key=kind in QUALITY_KINDS,
        # Strength sessions need a demand profile; refined below once the session is built.
        strength=StrengthDemand(DemandLevel.MODERATE, DemandLevel.MODERATE)
        if sport == Sport.STRENGTH
        else None,
        source=PlanSource.MANUAL,
        title=title,
    )
    if sport == Sport.STRENGTH:
        from maxathlon.services import strength

        athlete = to_athlete(user.id, form) if form else None
        template_key = "novice_full_body_a"
        if athlete and athlete.strength_experience.value in ("intermediate", "advanced"):
            template_key = "hybrid_full_body_c_moderate"
        rot = strength.rotation_for(s, user.id, day)
        templates = {**load_strength_templates(), **rot.templates}
        chosen = f"routine:{routine_id}" if routine_id else None
        if chosen in rot.templates:
            template_key = chosen
        elif rot.routines:
            template_key = rot.routines[rot.start][0]
        template = templates[template_key]
        ctx = SubstitutionContext(
            equipment=athlete.equipment if athlete else frozenset(),
            restricted_areas=athlete.restricted_areas if athlete else frozenset(),
            cautious_areas=athlete.injury_history_areas if athlete else frozenset(),
        )
        built = build_session(template, rot.catalog, routine_context(template, rot.catalog, ctx))
        if template_key.startswith("routine:"):
            session = replace(session, duration_s=template.estimated_minutes * 60)
        session = replace(session, strength=built.demand, title=title or template.name)
        pw = PlannedWorkout(session, strength=built)
    else:
        tpl = select_template(load_workout_library(), sport, kind, level, minutes * 60)
        scaled = scale(tpl, minutes * 60) if tpl else None
        if scaled and not (blocks.strip() or target.strip()):
            session = replace(
                session, duration_s=scaled.duration_s, title=title or scaled.template.title
            )
        elif tpl and not title:
            session = replace(session, title=tpl.title)
        pw = PlannedWorkout(
            session,
            workout=scaled,
            fueling=fueling_note(tpl.fueling, minutes * 60).text if tpl else None,
        )
    plan = active_plan(s, user.id)
    w = _persist(s, user.id, plan.id if plan else None, pw, ["ATHLETE_ADDED_SESSION"])
    w.source = "manual"
    if any((target.strip(), distance_m, blocks.strip(), notes.strip())):
        wv = s.scalars(
            select(WorkoutVersion).where(
                WorkoutVersion.workout_id == w.id,
                WorkoutVersion.version == w.current_version,
            )
        ).one()
        updated = dict(wv.content)
        if notes.strip():
            updated["stimulus"] = notes.strip()[:500]
        if distance_m is not None and distance_m > 0:
            updated["distance_m"] = distance_m
        if target.strip() and not blocks.strip():
            updated["note"] = f"Target: {target.strip()[:120]}"
        if blocks.strip():
            lines = [ln.strip() for ln in blocks.splitlines() if ln.strip()][:20]
            updated["steps"] = [
                {
                    "kind": f"Block {i + 1}",
                    "repeat": 1,
                    "duration_s": 0,
                    "custom_target": target.strip()[:120],
                    "instruction": ln[:240],
                }
                for i, ln in enumerate(lines)
            ]
        wv.content = updated
    s.add(AuditEvent(user_id=user.id, action="workout.added", subject=f"workout:{w.id}"))
    s.flush()
    return w, week_check(s, user, day)


def move_workout(s: Session, user: User, w: Workout, new_day: date) -> list[str]:
    """You move a session (your decision); the coach re-checks the week and tells you."""
    content, _ = current_content(s, w)
    old_day = w.local_date
    w.local_date = new_day
    w.current_version += 1
    s.add(
        WorkoutVersion(
            workout_id=w.id,
            version=w.current_version,
            content=content,
            reason_codes=["ATHLETE_MOVED_SESSION"],
            created_by="athlete",
        )
    )
    s.add(
        AuditEvent(
            user_id=user.id,
            action="workout.moved",
            subject=f"workout:{w.id}",
            details={"from": old_day.isoformat(), "to": new_day.isoformat()},
        )
    )
    s.flush()
    return week_check(s, user, new_day)


def remove_workout(s: Session, user: User, w: Workout) -> None:
    w.status = "cancelled"
    s.add(AuditEvent(user_id=user.id, action="workout.removed", subject=f"workout:{w.id}"))


def repeat_week(s: Session, user: User, week_start_day: date, weeks: int) -> int:
    """Copy all active sessions from ``week_start_day`` forward for ``weeks`` (1-12) weeks."""
    weeks = max(1, min(12, weeks))
    week_end = week_start_day + timedelta(days=6)
    source = list(
        s.scalars(
            select(Workout)
            .where(
                Workout.user_id == user.id,
                Workout.local_date.between(week_start_day, week_end),
                Workout.status != "cancelled",
            )
            .order_by(Workout.local_date, Workout.start_time, Workout.id)
        )
    )
    if not source:
        return 0
    src_items = [(w, current_content(s, w)[0]) for w in source]
    target_end = week_start_day + timedelta(days=7 * (weeks + 1) - 1)
    existing_rows = list(
        s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.local_date.between(week_start_day + timedelta(days=7), target_end),
                Workout.status != "cancelled",
            )
        )
    )
    existing_keys = {
        (w.local_date, w.sport, current_content(s, w)[0].get("title", "")) for w in existing_rows
    }
    p = active_plan(s, user.id)
    created = 0
    for offset in range(1, weeks + 1):
        for orig, content in src_items:
            day = orig.local_date + timedelta(days=7 * offset)
            title = str(content.get("title", ""))
            if (day, orig.sport, title) in existing_keys:
                continue
            nw = Workout(
                user_id=user.id,
                plan_id=p.id if p else orig.plan_id,
                local_date=day,
                start_time=orig.start_time,
                sport=orig.sport,
                kind=orig.kind,
                key=orig.key,
                source="manual",
                status="planned",
                current_version=1,
            )
            s.add(nw)
            s.flush()
            s.add(
                WorkoutVersion(
                    workout_id=nw.id,
                    version=1,
                    content=dict(content),
                    reason_codes=["ATHLETE_REPEATED_WEEK"],
                    created_by="athlete",
                )
            )
            existing_keys.add((day, orig.sport, title))
            created += 1
    s.add(
        AuditEvent(
            user_id=user.id,
            action="week.repeated",
            subject=week_start_day.isoformat(),
            details={"weeks": weeks, "created": created},
        )
    )
    return created


def deload_week(s: Session, user: User, week_start_day: date) -> int:
    """Reduce volume and intensity for all planned sessions in the given week."""
    week_end = week_start_day + timedelta(days=6)
    rows = list(
        s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.local_date.between(week_start_day, week_end),
                Workout.status == "planned",
            )
        )
    )
    adjusted = 0
    for w in rows:
        content, _ = current_content(s, w)
        updated = dict(content)
        old_min = round((updated.get("duration_s", 0) or 0) / 60)
        new_min = max(15, round(old_min * 0.6 / 5) * 5) if old_min > 0 else 30
        updated["duration_s"] = new_min * 60
        updated["deload"] = True
        if w.sport == "strength" and isinstance(updated.get("strength"), list):
            updated["strength"] = [
                {
                    **ex,
                    "sets": max(1, min(2, int(ex.get("sets", 3)) - 1)),
                    "rir_min": min(5.0, float(ex.get("rir_min", 2.0)) + 1.5),
                    "rir_max": min(6.0, float(ex.get("rir_max", 3.0)) + 1.5),
                }
                for ex in updated["strength"]
            ]
            updated["note"] = (
                "Deload week: cut sets, keep loads crisp and leave 3+ reps in reserve."
            )
        else:
            updated["note"] = "Deload week: reduced volume, keep effort easy."
        w.key = False
        w.current_version += 1
        s.add(
            WorkoutVersion(
                workout_id=w.id,
                version=w.current_version,
                content=updated,
                reason_codes=["ATHLETE_DELOAD_WEEK"],
                created_by="athlete",
            )
        )
        adjusted += 1
    s.add(
        AuditEvent(
            user_id=user.id,
            action="week.deloaded",
            subject=week_start_day.isoformat(),
            details={"adjusted": adjusted},
        )
    )
    return adjusted


def update_workout_inline(
    s: Session,
    user: User,
    w: Workout,
    *,
    sport: Sport,
    kind: SessionKind,
    title: str,
    minutes: int,
    notes: str,
    target: str,
    status: str,
) -> None:
    """Update an existing workout's details inline from the week sheet builder."""
    content, _ = current_content(s, w)
    updated = dict(content)
    changed = False
    if w.sport != sport.value:
        w.sport = sport.value
        updated["sport"] = sport.value
        changed = True
    if w.kind != kind.value:
        w.kind = kind.value
        updated["kind"] = kind.value
        w.key = kind in QUALITY_KINDS
        changed = True
    if title and updated.get("title") != title:
        updated["title"] = title[:80]
        changed = True
    if updated.get("duration_s") != minutes * 60:
        updated["duration_s"] = minutes * 60
        changed = True
    if notes and updated.get("stimulus") != notes:
        updated["stimulus"] = notes[:500]
        changed = True
    if target != str(updated.get("note") or ""):
        updated["note"] = target[:120]
        changed = True
    if status in ("planned", "completed", "skipped", "cancelled") and w.status != status:
        w.status = status
    if changed:
        w.current_version += 1
        s.add(
            WorkoutVersion(
                workout_id=w.id,
                version=w.current_version,
                content=updated,
                reason_codes=["ATHLETE_EDITED_SHEET"],
                created_by="athlete",
            )
        )
        s.add(AuditEvent(user_id=user.id, action="workout.edited", subject=f"workout:{w.id}"))

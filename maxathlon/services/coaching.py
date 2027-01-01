"""Daily coaching: readiness, today's view, adaptations, and the recommendation workflow.

Flow for any change (engine, guided flow or AI):
  draft -> deterministic policy check -> pending (you confirm) -> new workout version.
The original version is kept, and every step is audited.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon.content.loader import load_strength_templates, load_workout_library
from maxathlon.db import (
    AuditEvent,
    CheckIn,
    RecommendationRow,
    User,
    Workout,
    WorkoutVersion,
    utc_today,
    utcnow,
)
from maxathlon.domain.activity import Sport
from maxathlon.domain.adapt import AdaptationInput, Trigger, WorkoutRef, adapt
from maxathlon.domain.explain import ESCALATION_TEXT, describe_all
from maxathlon.domain.load import daily_threshold_loads, performance_management
from maxathlon.domain.plan.workouts import STIMULUS, fueling_note, scale
from maxathlon.domain.readiness import (
    LoadContext,
    ReadinessAssessment,
    ReadinessState,
    assess_readiness,
)
from maxathlon.domain.recommendation import (
    Change,
    PolicyContext,
    RecommendationDraft,
    RecType,
    Subject,
    validate_recommendation,
)
from maxathlon.domain.schedule import PlannedSession, SessionKind
from maxathlon.services import data
from maxathlon.services.plan import current_content, current_contents, get_workout
from maxathlon.services.profile import latest_profile, to_athlete

# Template purpose -> calendar session kind (inverse of the workout library mapping).
KIND_FOR_PURPOSE = {
    "recovery": "recovery",
    "endurance": "endurance",
    "long": "long",
    "tempo": "tempo",
    "sweet_spot": "tempo",
    "threshold": "threshold",
    "vo2": "vo2",
    "race_pace": "race_pace",
    "technique": "technique",
    "brick": "brick",
}

STATE_LABEL = {
    ReadinessState.GREEN: ("🟢", "Good to go"),
    ReadinessState.CAUTION: ("🟡", "Take it easier"),
    ReadinessState.STOP: ("🔴", "Stop / rest"),
    ReadinessState.UNKNOWN: ("⚪", "Not enough data"),
}


# ------------------------------------------------------------------ readiness


def load_context(s: Session, user_id: int, today: date) -> LoadContext:
    acts = data.activities(s, user_id, days=90, today=today)
    if not acts:
        return LoadContext()
    daily = daily_threshold_loads(acts, data.anchors(s, user_id, today).threshold())
    pmc = performance_management(daily, today - timedelta(days=89), today)
    last = pmc[-1]
    return LoadContext(ctl=last.ctl, tsb=last.tsb)


def readiness(
    s: Session, user_id: int, today: date, *, lc: LoadContext | None = None
) -> ReadinessAssessment:
    return assess_readiness(
        today,
        data.checkin_for(s, user_id, today),
        data.wellness(s, user_id, today=today),
        lc if lc is not None else load_context(s, user_id, today),
    )


def save_checkin(s: Session, user_id: int, day: date, payload: dict[str, Any]) -> None:
    row = s.scalars(select(CheckIn).where(CheckIn.user_id == user_id, CheckIn.day == day)).first()
    if row is None:
        s.add(CheckIn(user_id=user_id, day=day, data=payload))
    else:
        row.data = payload
    s.add(AuditEvent(user_id=user_id, action="checkin.saved", subject=day.isoformat()))


@dataclass(slots=True)
class TodayView:
    day: date
    readiness: ReadinessAssessment
    icon: str
    label: str
    reasons: list[str]
    escalation: str | None
    workouts: list[tuple[Workout, dict[str, Any]]]
    upcoming: list[tuple[Workout, dict[str, Any]]]
    observation: str
    metrics: dict[str, str] = field(default_factory=dict)
    pending: list[RecommendationRow] = field(default_factory=list)


def today_view(s: Session, user: User, today: date) -> TodayView:
    lc = load_context(s, user.id, today)
    r = readiness(s, user.id, today, lc=lc)
    icon, label = STATE_LABEL[r.state]
    todays_rows = list(
        s.scalars(
            select(Workout)
            .where(Workout.user_id == user.id, Workout.local_date == today)
            .order_by(Workout.start_time)
        )
    )
    upcoming_rows = list(
        s.scalars(
            select(Workout)
            .where(
                Workout.user_id == user.id,
                Workout.local_date.between(today + timedelta(days=1), today + timedelta(days=3)),
            )
            .order_by(Workout.local_date, Workout.start_time)
        )
    )
    contents = current_contents(s, [*todays_rows, *upcoming_rows])
    todays = [(w, contents.get(w.id, ({}, []))[0]) for w in todays_rows]
    upcoming = [(w, contents.get(w.id, ({}, []))[0]) for w in upcoming_rows]
    metrics = {}
    for sig in r.signals:
        if sig.value is None or sig.provenance_kind != "measured":
            continue
        if sig.key == "hrv":
            metrics["HRV"] = f"{2.71828**sig.value:.0f} ms"
        elif sig.key == "resting_hr":
            metrics["Resting HR"] = f"{sig.value:.0f} bpm"
        elif sig.key == "sleep":
            metrics["Sleep"] = f"{int(sig.value // 3600)}h {int(sig.value % 3600 // 60):02d}m"
    if lc.ctl is not None:
        metrics["Fitness (CTL)"] = f"{lc.ctl:.0f}"
        metrics["Form (TSB)"] = f"{lc.tsb:+.0f}"
    pending = list(
        s.scalars(
            select(RecommendationRow).where(
                RecommendationRow.user_id == user.id,
                RecommendationRow.status == "pending_confirmation",
            )
        )
    )
    return TodayView(
        today,
        r,
        icon,
        label,
        describe_all(r.reason_codes),
        ESCALATION_TEXT.get(r.escalation.value) if r.escalation else None,
        todays,
        upcoming,
        observation(r, todays),
        metrics,
        pending,
    )


def observation(r: ReadinessAssessment, todays: list[tuple[Workout, dict[str, Any]]]) -> str:
    """The no-AI coach's daily note, built from structured facts."""
    if r.state == ReadinessState.STOP:
        return "Safety first today: no training for the affected area. See the guidance above."
    if not todays:
        return "Rest day. Easy walking, mobility and good food and sleep are all helpful."
    main = todays[0][1]
    purpose = main.get("stimulus") or ""
    if r.state == ReadinessState.CAUTION:
        return (
            "Your signals suggest taking it easier. Use 'Adjust' on today's session: the coach "
            "will keep its purpose but lower the stress. " + purpose
        )
    if r.state == ReadinessState.UNKNOWN:
        return (
            "There isn't enough recent data to judge readiness. Do the 15-second check-in, or "
            "go by feel: if it's harder than expected, ease off. " + purpose
        )
    measured = [
        s for s in r.signals if s.provenance_kind == "measured" and s.status.value != "missing"
    ]
    basis = (
        "Your recovery indicators are within your normal range"
        if measured
        else "Based on your check-in (no device recovery data yet)"
    )
    return f"{basis}. Today's plan stands. {purpose}"


# ------------------------------------------------------------------ adaptations


def _session_of(w: Workout, content: dict[str, Any]) -> PlannedSession:
    from maxathlon.domain.schedule import StrengthDemand
    from maxathlon.domain.strength.catalog import Level

    demand = (
        StrengthDemand(Level(content.get("lower_demand", "moderate")), Level.MODERATE)
        if w.sport == "strength"
        else None
    )
    return PlannedSession(
        str(w.id),
        Sport(w.sport),
        SessionKind(w.kind),
        w.local_date,
        max(60.0, float(content.get("duration_s", 3600))),
        w.start_time,
        w.key,
        demand,
    )


def propose_adaptation(
    s: Session,
    user: User,
    workout_id: int,
    trigger: Trigger,
    minutes: int | None = None,
    source: str = "engine",
) -> RecommendationRow | None:
    w = get_workout(s, user.id, workout_id)
    form = latest_profile(s, user.id)
    if w is None or form is None:
        return None
    content, _ = current_content(s, w)
    library = load_workout_library()
    ref = WorkoutRef(
        _session_of(w, content), library.get(content.get("template_id", "")), w.current_version
    )
    week = [
        _session_of(x, current_content(s, x)[0])
        for x in s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.local_date.between(w.local_date, w.local_date + timedelta(days=6)),
            )
        )
    ]
    r = readiness(s, user.id, w.local_date)
    draft = adapt(
        AdaptationInput(trigger, minutes, r),
        str(user.id),
        ref,
        library,
        to_athlete(user.id, form),
        week,
        w.local_date,
    )
    return submit(s, user, w, draft, source)


def submit(
    s: Session, user: User, w: Workout | None, draft: RecommendationDraft, source: str
) -> RecommendationRow:
    """Validate deterministically and store as pending.

    Safe reductions are applied automatically only if the athlete opted in.
    """
    content = current_content(s, w)[0] if w else {}
    library = load_workout_library()
    strength = load_strength_templates()
    ctx = PolicyContext(
        owner_athlete_id=str(user.id),
        current_version=w.current_version if w else 0,
        current_duration_s=content.get("duration_s"),
        readiness_state=readiness(s, user.id, w.local_date if w else utc_today()).state.value,
        evidence_exists=lambda ref: _evidence_exists(s, user.id, ref),
        template_exists=lambda t: t in library or t in strength,
        auto_apply_reductions=user.auto_apply_reductions,
    )
    policy = validate_recommendation(draft, ctx)
    status = "pending_confirmation" if policy.ok else "policy_rejected"
    row = RecommendationRow(
        user_id=user.id,
        workout_id=w.id if w else None,
        source=source,
        status=status,
        draft=draft.to_schema(),
        policy={"ok": policy.ok, "codes": list(policy.codes), "effect": policy.load_effect},
    )
    s.add(row)
    s.flush()
    s.add(
        AuditEvent(
            user_id=user.id,
            action="recommendation.created",
            subject=f"rec:{row.id}",
            details={"status": status, "source": source, "codes": list(draft.reason_codes)},
        )
    )
    if policy.ok and not policy.requires_confirmation:
        decide(s, user, row.id, accept=True, actor="athlete_preference")
    return row


def _evidence_exists(s: Session, user_id: int, ref: str) -> bool:
    kind, _, ident = ref.partition(":")
    if kind == "workout" and ident.isdigit():
        return get_workout(s, user_id, int(ident)) is not None
    return kind in {"readiness", "metric", "checkin", "knowledge", "profile", "activity"}


def decide(s: Session, user: User, rec_id: int, accept: bool, actor: str = "athlete") -> str:
    row = s.get(RecommendationRow, rec_id)
    if row is None or row.user_id != user.id or row.status != "pending_confirmation":
        return "Not found or already decided."
    row.decided_at = utcnow()
    if not accept:
        row.status = "rejected"
        s.add(
            AuditEvent(user_id=user.id, action="recommendation.rejected", subject=f"rec:{row.id}")
        )
        return "Kept the original plan."
    w = get_workout(s, user.id, row.workout_id) if row.workout_id else None
    expected = row.draft["subject"]["expectedVersion"]
    if w is None or w.current_version != expected:
        row.status = "failed"
        return "The workout changed since this suggestion was made; please ask again."
    apply_changes(s, w, row.draft, actor)
    row.status = "applied"
    s.add(
        AuditEvent(
            user_id=user.id,
            action="recommendation.applied",
            subject=f"rec:{row.id}",
            details={"workout": w.id, "version": w.current_version, "actor": actor},
        )
    )
    return "Change applied. The original version is kept in the workout history."


def apply_changes(s: Session, w: Workout, draft: dict[str, Any], actor: str) -> None:
    content, _ = current_content(s, w)
    new = dict(content)
    library = load_workout_library()
    for c in draft["changes"]:
        path, value = c["path"], c.get("value")
        if path == "/status":
            w.status = (
                "skipped"
                if value == "skipped"
                else ("cancelled" if value == "cancelled" else w.status)
            )
        elif path == "/templateId" and value in library:
            t = library[value]
            new.update(
                template_id=t.id,
                title=t.title,
                purpose=t.purpose,
                fallback=list(t.fallback),
                stimulus=STIMULUS.get(t.purpose, ""),
                fueling=fueling_note(t.fueling, t.default_s).text,
            )
            new["kind"] = w.kind = KIND_FOR_PURPOSE.get(t.purpose, w.kind)
        elif path == "/templateId":
            new.update(template_id=value, title=str(value).replace("_", " ").title())
        elif path == "/durationSeconds":
            new["duration_s"] = value
        elif path == "/strength/volumeScale":
            new["strength"] = [
                {**e, "sets": max(1, round(e["sets"] * value))} for e in new.get("strength", [])
            ]
        elif path == "/scheduledLocalDate":
            w.local_date = date.fromisoformat(value)
        elif path == "/notes/athleteVisible":
            new["note"] = str(value)[:500]
    tid = new.get("template_id")
    if tid in library and new.get("duration_s"):
        scaled = scale(library[tid], float(new["duration_s"]))
        new["steps"] = [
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
            for st in scaled.steps
        ]
        new["duration_s"] = scaled.duration_s
    w.current_version += 1
    s.add(
        WorkoutVersion(
            workout_id=w.id,
            version=w.current_version,
            content=new,
            reason_codes=list(draft.get("reasonCodes", [])),
            created_by=actor,
        )
    )


def move_draft(user: User, w: Workout, new_day: date, reason: str) -> RecommendationDraft:
    return RecommendationDraft(
        RecType.MOVE,
        str(user.id),
        Subject("workout", str(w.id), w.current_version),
        f"Move to {new_day:%A %d %b}.",
        (reason,),
        (f"workout:{w.id}",),
        (Change("replace", "/scheduledLocalDate", new_day.isoformat()),),
    )


def explain_recommendation(row: RecommendationRow) -> dict[str, Any]:
    d = row.draft
    return {
        "summary": d.get("summary", ""),
        "why": describe_all(d.get("reasonCodes", [])),
        "alternatives": d.get("alternatives", []),
        "impact": (d.get("impact") or {}).get("text", ""),
        "policy_codes": describe_all(row.policy.get("codes", []))
        if not row.policy.get("ok")
        else [],
    }


def recent_results(s: Session, user: User, today: date, days: int = 3) -> list[dict[str, Any]]:
    """Recently completed/partial sessions with the coach's execution verdict."""
    workouts = list(
        s.scalars(
            select(Workout)
            .where(
                Workout.user_id == user.id,
                Workout.local_date.between(today - timedelta(days=days), today),
                Workout.status.in_(["completed", "partial"]),
            )
            .order_by(Workout.local_date.desc())
        )
    )
    contents = current_contents(s, workouts)
    results = []
    for w in workouts:
        content, _ = contents.get(w.id, ({}, []))
        execution = w.feedback.get("execution") or {}
        results.append(
            {
                "workout": w,
                "title": content.get("title", w.kind),
                "verdict": execution.get("verdict", "done"),
                "summary": execution.get("summary", "Marked as done."),
            }
        )
    return results


def cycle_note(s: Session, user: User, today: date) -> str | None:
    """REDs referral note when logged cycles look irregular or a period seems missing."""
    from maxathlon.domain.cycle import cycle_status

    starts = [
        c.day
        for c in s.scalars(select(CheckIn).where(CheckIn.user_id == user.id))
        if (c.data.get("cycle") or {}).get("period_started")
    ]
    if not starts:
        return None
    return cycle_status(starts, today).message

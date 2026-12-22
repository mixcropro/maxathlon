"""Strength in one place: your routines, your own exercises, session targets, logging, import.

Ownership: every query filters by the logged-in user's id; ids from forms are only used
together with that filter, so another athlete's routine or workout can never be read or
changed.
"""

import secrets
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from enduranceos.content.loader import load_catalog
from enduranceos.db import (
    AuditEvent,
    CustomExercise,
    StrengthLog,
    StrengthRoutine,
    User,
    Workout,
    WorkoutVersion,
    utcnow,
)
from enduranceos.domain.strength.catalog import Catalog, Exercise, normalize_area
from enduranceos.domain.strength.progression import (
    Exposure,
    Prescription,
    next_prescription,
)
from enduranceos.domain.strength.routine import (
    ROUTINE_PREFIX,
    Region,
    Routine,
    RoutineError,
    RoutineExercise,
    SetTarget,
    custom_exercise,
    estimate_minutes,
    guess_region,
    last_exposure,
    next_start,
    set_targets,
    slug,
    to_template,
    validate_routine,
    with_exercises,
)
from enduranceos.domain.strength.session import StrengthTemplate
from enduranceos.integrations.spreadsheet import RowError, import_strength_csv
from enduranceos.services import data

# ------------------------------------------------------------------ exercises


def custom_exercises(s: Session, user_id: int) -> list[Exercise]:
    rows = s.scalars(select(CustomExercise).where(CustomExercise.user_id == user_id))
    return [
        custom_exercise(
            r.key, r.name, Region(r.region), compound=r.compound, increment_kg=r.increment_kg
        )
        for r in rows
    ]


def user_catalog(s: Session, user_id: int) -> Catalog:
    return with_exercises(load_catalog(), custom_exercises(s, user_id))


def add_custom_exercise(
    s: Session,
    user_id: int,
    name: str,
    region: Region,
    *,
    compound: bool = False,
    increment_kg: float | None = None,
) -> str:
    """Add (or update) your own exercise; returns its key."""
    name = " ".join(name.split())[:80]
    if not name:
        raise RoutineError("exercise needs a name")
    key = slug(name)
    custom_exercise(key, name, region, compound=compound, increment_kg=increment_kg)  # validates
    row = s.scalars(
        select(CustomExercise).where(CustomExercise.user_id == user_id, CustomExercise.key == key)
    ).first()
    if row is None:
        row = CustomExercise(user_id=user_id, key=key)
        s.add(row)
    row.name, row.region, row.compound, row.increment_kg = (
        name,
        region.value,
        compound,
        increment_kg,
    )
    s.flush()
    return key


# ------------------------------------------------------------------ routines


def routines(s: Session, user_id: int) -> list[StrengthRoutine]:
    return list(
        s.scalars(
            select(StrengthRoutine)
            .where(StrengthRoutine.user_id == user_id, StrengthRoutine.active.is_(True))
            .order_by(StrengthRoutine.position, StrengthRoutine.id)
        )
    )


def get_routine(s: Session, user_id: int, routine_id: int) -> StrengthRoutine | None:
    row = s.get(StrengthRoutine, routine_id)
    return row if row and row.user_id == user_id and row.active else None


def routine_key(row: StrengthRoutine) -> str:
    return f"{ROUTINE_PREFIX}{row.id}"


def to_domain(row: StrengthRoutine) -> Routine:
    return Routine(
        routine_key(row),
        row.name,
        tuple(RoutineExercise(**e) for e in row.exercises),
    )


def _as_json(e: RoutineExercise) -> dict[str, Any]:
    return {
        "exercise_key": e.exercise_key,
        "sets": e.sets,
        "rep_min": e.rep_min,
        "rep_max": e.rep_max,
        "rir": e.rir,
        "increment_kg": e.increment_kg,
        "start_load_kg": e.start_load_kg,
    }


def save_routine(
    s: Session,
    user_id: int,
    routine_id: int | None,
    name: str,
    exercises: list[RoutineExercise],
) -> StrengthRoutine:
    """Create or update a routine (validated against the catalog + your exercises)."""
    name = " ".join(name.split())[:60]
    catalog = user_catalog(s, user_id)
    validate_routine(Routine("routine:new", name, tuple(exercises)), catalog)
    clash = s.scalars(
        select(StrengthRoutine).where(
            StrengthRoutine.user_id == user_id, StrengthRoutine.name == name
        )
    ).first()
    row = get_routine(s, user_id, routine_id) if routine_id else None
    if routine_id and row is None:
        raise RoutineError("routine not found")
    if clash is not None and clash is not row:
        if clash.active:
            raise RoutineError(f"you already have a routine called {name!r}")
        row = row or clash  # reuse a deleted routine's name
    if row is None:
        last = routines(s, user_id)
        row = StrengthRoutine(user_id=user_id, position=(last[-1].position + 1) if last else 0)
        s.add(row)
    row.name, row.exercises, row.active, row.updated_at = (
        name,
        [_as_json(e) for e in exercises],
        True,
        utcnow(),
    )
    s.flush()
    s.add(AuditEvent(user_id=user_id, action="strength.routine_saved", subject=routine_key(row)))
    return row


def delete_routine(s: Session, user_id: int, routine_id: int) -> bool:
    row = get_routine(s, user_id, routine_id)
    if row is None:
        return False
    row.active = False  # kept so past sessions still show their routine name
    s.add(AuditEvent(user_id=user_id, action="strength.routine_deleted", subject=routine_key(row)))
    return True


def move_routine(s: Session, user_id: int, routine_id: int, step: int) -> None:
    rows = routines(s, user_id)
    index = next((i for i, r in enumerate(rows) if r.id == routine_id), None)
    if index is None:
        return
    other = index + (1 if step > 0 else -1)
    if 0 <= other < len(rows):
        rows[index], rows[other] = rows[other], rows[index]
    for i, r in enumerate(rows):
        r.position = i


def routine_templates(s: Session, user_id: int) -> dict[str, StrengthTemplate]:
    catalog = user_catalog(s, user_id)
    out: dict[str, StrengthTemplate] = {}
    for row in routines(s, user_id):
        try:
            out[routine_key(row)] = to_template(to_domain(row), catalog)
        except RoutineError:
            continue  # e.g. an exercise you deleted; the routine page shows the problem
    return out


def _last_planned_routine(s: Session, user_id: int, before: date) -> str | None:
    """Template key of the latest strength session before ``before`` that wasn't dropped."""
    rows = s.execute(
        select(WorkoutVersion.content)
        .join(Workout, Workout.id == WorkoutVersion.workout_id)
        .where(
            Workout.user_id == user_id,
            Workout.sport == "strength",
            Workout.local_date < before,
            Workout.status.not_in(["cancelled", "skipped"]),
            WorkoutVersion.version == Workout.current_version,
        )
        .order_by(Workout.local_date.desc(), Workout.id.desc())
        .limit(20)
    ).scalars()
    for content in rows:
        key = str(content.get("template_id", ""))
        if key.startswith(ROUTINE_PREFIX):
            return key
    return None


@dataclass(frozen=True, slots=True)
class Rotation:
    routines: tuple[tuple[str, int], ...]  # (template key, minutes) in order
    start: int
    templates: dict[str, StrengthTemplate]
    catalog: Catalog


def rotation_for(s: Session, user_id: int, week_start: date) -> Rotation:
    """Your routines and which one comes next in the week starting ``week_start``."""
    catalog = user_catalog(s, user_id)
    templates = routine_templates(s, user_id)
    order = tuple((k, t.estimated_minutes) for k, t in templates.items())
    start = next_start([k for k, _ in order], _last_planned_routine(s, user_id, week_start))
    return Rotation(order, start, templates, catalog)


# ------------------------------------------------------------------ session targets

# Exercise -> (profile 5RM field, fraction of that lift). Conservative starting estimates.
KNOWN_LIFT_MAP = {
    "back_squat": ("squat_5rm_kg", 1.0),
    "front_squat": ("squat_5rm_kg", 0.8),
    "goblet_squat": ("squat_5rm_kg", 0.3),
    "hack_squat": ("squat_5rm_kg", 0.9),
    "deadlift": ("deadlift_5rm_kg", 1.0),
    "trap_bar_deadlift": ("deadlift_5rm_kg", 1.0),
    "romanian_deadlift": ("deadlift_5rm_kg", 0.6),
    "bench_press": ("bench_5rm_kg", 1.0),
    "incline_bench_press": ("bench_5rm_kg", 0.8),
}


def start_from_known_lift(
    form: Any, key: str, rep_max: int, increment: float | None
) -> float | None:
    """First working load from a known 5RM: ~85% for sets of 6-8 (more for fewer reps),
    rounded down to the equipment increment. Labelled as an estimate."""
    if form is None or key not in KNOWN_LIFT_MAP:
        return None
    field_name, fraction = KNOWN_LIFT_MAP[key]
    five_rm = getattr(form, field_name, None)
    if not five_rm:
        return None
    percent = 0.9 if rep_max <= 5 else 0.85 if rep_max <= 8 else 0.75
    load = five_rm * fraction * percent
    step = increment or 2.5
    return float(int(load / step) * step)


def _sets_text(e: Exposure) -> str:
    parts = []
    for st in e.sets:
        txt = f"{st.reps}"
        if st.load_kg:
            txt += f"\u00d7{st.load_kg:g} kg"
        parts.append(txt)
    return ", ".join(parts)


def _routine_rows(s: Session, user_id: int, template_id: str) -> dict[str, RoutineExercise]:
    if not template_id.startswith(ROUTINE_PREFIX):
        return {}
    try:
        row = get_routine(s, user_id, int(template_id[len(ROUTINE_PREFIX) :]))
    except ValueError:
        return {}
    if row is None:
        return {}
    return {e.exercise_key: e for e in to_domain(row).exercises}


def readiness_by_exercise(
    s: Session, user_id: int, day: date, catalog: Catalog, keys: list[str]
) -> dict[str, str]:
    """green/caution/stop per exercise for ``day`` (pain areas stop only what loads them)."""
    from enduranceos.services.coaching import readiness

    r = readiness(s, user_id, day)
    state = r.state.value
    areas = {normalize_area(a) for a in r.restricted_areas}
    out = {}
    for key in keys:
        if (state == "stop" and r.stop_scope != "areas") or (
            key in catalog and catalog.get(key).loads_areas & areas
        ):
            out[key] = "stop"
        elif state == "caution":
            out[key] = "caution"
        else:
            out[key] = "green"  # unknown readiness: follow the plan as written
    return out


def exercise_choices(s: Session, user_id: int) -> list[tuple[str, str]]:
    """All catalog + custom exercises sorted by display name."""
    cat = user_catalog(s, user_id)
    return sorted(((k, ex.name) for k, ex in cat.exercises.items()), key=lambda x: x[1].lower())


def _last_notes(s: Session, user_id: int, keys: list[str]) -> dict[str, str]:
    if not keys:
        return {}
    rows = s.scalars(
        select(StrengthLog)
        .where(
            StrengthLog.user_id == user_id,
            StrengthLog.exercise_key.in_(keys),
            StrengthLog.note != "",
        )
        .order_by(StrengthLog.day.desc(), StrengthLog.id.desc())
    )
    out: dict[str, str] = {}
    for row in rows:
        out.setdefault(row.exercise_key, row.note)
    return out


def _compact_reps(targets: list[SetTarget]) -> str:
    if not targets:
        return ""
    reps = [str(t.reps) for t in targets]
    return reps[0] if len(set(reps)) == 1 else "/".join(reps)


def _compact_kg(targets: list[SetTarget]) -> str:
    if not targets:
        return ""
    vals = [f"{round(float(t.load_kg), 2):g}" for t in targets if t.load_kg is not None]
    if not vals:
        return ""
    return vals[0] if len(set(vals)) == 1 else "/".join(vals)


def session_plan(
    s: Session,
    user_id: int,
    content: dict[str, Any],
    *,
    day: date | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Per exercise: what you did last time and this session's targets (double progression).

    Readiness adjusts targets only for a session happening today.
    """
    from enduranceos.services.profile import latest_profile

    catalog = user_catalog(s, user_id)
    history = data.strength_history(s, user_id)
    form = latest_profile(s, user_id)
    rows = _routine_rows(s, user_id, str(content.get("template_id", "")))
    items = content.get("strength", [])
    keys = [ex["key"] for ex in items]
    notes_by_key = _last_notes(s, user_id, keys)
    ready = (
        readiness_by_exercise(s, user_id, day, catalog, keys)
        if day is not None and day == today
        else {}
    )
    out = []
    for ex in items:
        key = ex["key"]
        row = rows.get(key)
        known = catalog.exercises.get(key)
        increment = (row.increment_kg if row else None) or (known.increment_kg if known else None)
        past = [h for h in history if h.exercise_key == key]
        last = last_exposure(past, key)
        last_load = next((st.load_kg for st in (last.sets if last else ()) if st.load_kg), None)
        rx = Prescription(
            key,
            ex["sets"],
            ex["rep_min"],
            ex["rep_max"],
            ex["rir_min"],
            ex["rir_max"],
            last_load,
        )
        decision = next_prescription(rx, past, increment, ready.get(key, "green"))
        codes = list(decision.reason_codes)
        targets = list(set_targets(decision, last))
        load = decision.next.load_kg if decision.next else None
        if last is None and decision.next is not None:
            start = row.start_load_kg if row and row.start_load_kg else None
            code = "STRENGTH_START_FROM_YOUR_SHEET"
            if start is None:
                start = start_from_known_lift(form, key, ex["rep_max"], increment)
                code = "STRENGTH_START_FROM_KNOWN_LIFT"
            if start is not None:
                load = start
                codes = [code]
                targets = [SetTarget(t.reps, start) for t in targets]
                if code == "STRENGTH_START_FROM_YOUR_SHEET":  # not new to you: all sets
                    targets = [SetTarget(ex["rep_min"], start)] * ex["sets"]
        out.append(
            {
                **ex,
                "name": ex.get("name") or (known.name if known else key),
                "cues": ex.get("cues") or (list(known.cues) if known else []),
                "suggested_load_kg": load,
                "advice_codes": codes,
                "action": decision.action.value,
                "targets": [{"reps": t.reps, "load_kg": t.load_kg} for t in targets],
                "reps_line": _compact_reps(targets),
                "kg_line": _compact_kg(targets),
                "last": (
                    {
                        "day": last.day,
                        "text": _sets_text(last),
                        "note": notes_by_key.get(key, ""),
                    }
                    if last
                    else None
                ),
                "last_note": notes_by_key.get(key, ""),
                "increment_kg": increment,
            }
        )
    return out


def routine_content(s: Session, user_id: int, routine_id: int) -> dict[str, Any] | None:
    """A routine as session content (for starting it now, outside the plan)."""
    row = get_routine(s, user_id, routine_id)
    if row is None:
        return None
    catalog = user_catalog(s, user_id)
    routine = to_domain(row)
    template = to_template(routine, catalog)
    return {
        "title": routine.name,
        "template_id": routine.key,
        "duration_s": estimate_minutes(routine, catalog) * 60,
        "strength": [
            {
                "key": slot.preferred[0],
                "name": catalog.get(slot.preferred[0]).name,
                "role": slot.role.value,
                "sets": slot.sets,
                "rep_min": slot.rep_min,
                "rep_max": slot.rep_max,
                "rir_min": slot.rir_min,
                "rir_max": slot.rir_max,
                "rest_s": list(slot.rest_s),
                "cues": list(catalog.get(slot.preferred[0]).cues),
            }
            for slot in template.slots
        ],
    }


# ------------------------------------------------------------------ logging


@dataclass(frozen=True, slots=True)
class LoggedExercise:
    key: str
    sets: list[dict[str, Any]]  # {reps, load_kg, rir, technique_ok, pain}
    note: str = ""


def new_log_token() -> str:
    return secrets.token_hex(8)


def log_session(
    s: Session,
    user: User,
    day: date,
    entries: list[LoggedExercise],
    *,
    token: str,
    workout_id: int | None = None,
    routine_id: int | None = None,
    rpe: str = "",
) -> str:
    """Save a session's sets. Idempotent: the same form submitted twice is saved once."""
    from enduranceos.domain.activity import Sport
    from enduranceos.domain.schedule import SessionKind
    from enduranceos.services import plan

    source = f"s:{(token or new_log_token())[:16]}"
    already = s.scalars(
        select(StrengthLog.id).where(StrengthLog.user_id == user.id, StrengthLog.source == source)
    ).first()
    if already is not None:
        return "Already saved."
    catalog = user_catalog(s, user.id)
    saved = 0
    for e in entries:
        if e.key not in catalog or not e.sets:
            continue
        s.add(
            StrengthLog(
                user_id=user.id,
                day=day,
                exercise_key=e.key,
                sets=e.sets,
                source=source,
                note=e.note[:255],
            )
        )
        saved += 1
    if saved == 0:
        return "Nothing to save: enter reps for at least one set."
    w = plan.get_workout(s, user.id, workout_id) if workout_id else None
    if w is None and routine_id is not None:
        row = get_routine(s, user.id, routine_id)
        if row is not None:
            minutes = estimate_minutes(to_domain(row), catalog)
            w, _ = plan.add_workout(
                s, user, day, Sport.STRENGTH, SessionKind.STRENGTH, minutes, routine_id=row.id
            )
    if w is not None:
        plan.set_status(s, user.id, w.id, "completed", {"rpe": rpe})
    s.add(AuditEvent(user_id=user.id, action="strength.logged", subject=day.isoformat()))
    return f"Saved {saved} exercises. Next time's targets are updated."


# ------------------------------------------------------------------ sheet import


def import_sheet(s: Session, user: User, text: str) -> str:
    """Import history and/or routines from a CSV export of your sheet.

    Exercises the catalog doesn't know are added as your own exercises (body region guessed
    from the name; edit them on the Strength page). Re-importing the same sheet replaces the
    earlier import instead of duplicating it.
    """
    catalog = user_catalog(s, user.id)
    aliases = {ex.name: ex.key for ex in custom_exercises(s, user.id)}
    res = import_strength_csv(text, catalog, user_aliases=aliases)
    added: list[str] = []
    if res.unmapped:
        for u in res.unmapped:
            region = guess_region(u.name) or Region.FULL
            aliases[u.name] = add_custom_exercise(s, user.id, u.name, region)
            added.append(f"{u.name} ({region.value})")
        res = import_strength_csv(text, user_catalog(s, user.id), user_aliases=aliases)
    replaced = 0
    for e in res.exposures:
        old = s.scalars(
            select(StrengthLog).where(
                StrengthLog.user_id == user.id,
                StrengthLog.day == e.day,
                StrengthLog.exercise_key == e.exercise_key,
                StrengthLog.source == "sheet",
            )
        ).all()
        for row in old:
            s.delete(row)
            replaced += 1
        s.add(
            StrengthLog(
                user_id=user.id,
                day=e.day,
                exercise_key=e.exercise_key,
                equipment_id=e.equipment_id or "",
                sets=[
                    {
                        "reps": x.reps,
                        "load_kg": x.load_kg,
                        "rir": x.rir,
                        "technique_ok": x.technique_ok,
                        "pain": x.pain,
                    }
                    for x in e.sets
                ],
                source="sheet",
            )
        )
    made = []
    for draft in res.routines:
        existing = s.scalars(
            select(StrengthRoutine).where(
                StrengthRoutine.user_id == user.id, StrengthRoutine.name == draft.name
            )
        ).first()
        try:
            save_routine(
                s,
                user.id,
                existing.id if existing and existing.active else None,
                draft.name,
                list(draft.exercises),
            )
            made.append(draft.name)
        except RoutineError as exc:
            res.errors.append(RowError(1, f"{draft.name}: {exc}"))
    s.add(AuditEvent(user_id=user.id, action="strength.imported", details={"rows": res.rows_read}))
    parts = [f"Imported {len(res.exposures)} exercise sessions."]
    if replaced:
        parts.append("Earlier imports of the same days were replaced.")
    if made:
        parts.append(f"Routines: {', '.join(made)}.")
    if any(r.assumed_ranges for r in res.routines):
        parts.append("Where the sheet had one rep number (e.g. 8), the range was set to 8-10.")
    if added:
        parts.append(f"Added as your own exercises: {', '.join(added)}.")
    if res.errors:
        first = res.errors[0]
        parts.append(
            f"{len(res.errors)} rows had errors (e.g. line {first.line}: {first.message})."
        )
    return " ".join(parts)

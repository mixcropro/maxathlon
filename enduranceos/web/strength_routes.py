"""Strength pages: your routines, your own exercises, logging a session, importing a sheet."""

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from starlette.datastructures import FormData

from enduranceos import db
from enduranceos.db import StrengthLog, Workout
from enduranceos.domain.strength.routine import MAX_EXERCISES, Region, RoutineError, RoutineExercise
from enduranceos.services import plan, strength, sync
from enduranceos.services.profile import latest_profile, save_profile
from enduranceos.web.app import UserId
from enduranceos.web.pages import MAX_UPLOAD, back, load_user, page

router = APIRouter()
MAX_SETS = 10


def _num(raw: FormData, key: str, low: float, high: float) -> float | None:
    text = str(raw.get(key) or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if low <= value <= high else None


# ------------------------------------------------------------------ overview


@router.get("/strength")
def strength_page(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        catalog = strength.user_catalog(s, user.id)
        rows = strength.routines(s, user.id)
        upcoming = [
            (w, plan.current_content(s, w)[0])
            for w in plan.calendar(s, user.id, today, days=8)
            if w.sport == "strength" and w.status == "scheduled"
        ]
        logs = list(
            s.scalars(
                select(StrengthLog)
                .where(StrengthLog.user_id == user.id)
                .order_by(StrengthLog.day.desc(), StrengthLog.id.desc())
                .limit(40)
            )
        )
        form = latest_profile(s, user.id)
        p = plan.active_plan(s, user.id)
        return page(
            request,
            "strength.html",
            user,
            routines=[(r, strength.to_domain(r)) for r in rows],
            upcoming=upcoming,
            logs=logs,
            catalog=catalog,
            customs=strength.custom_exercises(s, user.id),
            per_week=form.strength_sessions if form else 2,
            own_plan=bool(p and p.goal.get("choice") == "own"),
            regions=list(Region),
        )


@router.post("/strength/frequency")
def strength_frequency(user_id: UserId, per_week: int = Form(...)) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        form = latest_profile(s, user.id)
        if form is None:
            return back("/onboarding", "Fill in your profile first.")
        save_profile(
            s, user, form.model_copy(update={"strength_sessions": max(0, min(7, per_week))})
        )
    return back(
        "/strength",
        "Saved. Weeks not yet planned use it; the coach still trims strength near races.",
    )


# ------------------------------------------------------------------ routines


def _editor(request: Request, user_id: int, routine_id: int | None) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        row = strength.get_routine(s, user.id, routine_id) if routine_id else None
        if routine_id and row is None:
            return back("/strength", "Routine not found.")
        catalog = strength.user_catalog(s, user.id)
        exercises = list(strength.to_domain(row).exercises) if row else []
        return page(
            request,
            "strength_routine.html",
            user,
            r=row,
            rows=exercises + [None] * (max(8, len(exercises) + 4) - len(exercises)),
            catalog=sorted(catalog.exercises.values(), key=lambda e: e.name),
            max_rows=MAX_EXERCISES,
        )


@router.get("/strength/routine/new")
def routine_new(request: Request, user_id: UserId) -> Response:
    return _editor(request, user_id, None)


@router.get("/strength/routine/{routine_id}")
def routine_edit(request: Request, user_id: UserId, routine_id: int) -> Response:
    return _editor(request, user_id, routine_id)


def _routine_rows(raw: FormData) -> list[RoutineExercise]:
    out = []
    for i in range(MAX_EXERCISES):
        key = str(raw.get(f"ex{i}") or "").strip()
        if not key:
            continue
        rep_min = int(_num(raw, f"rmin{i}", 1, 50) or 8)
        rep_max = int(_num(raw, f"rmax{i}", 1, 50) or max(rep_min, 12))
        out.append(
            RoutineExercise(
                key,
                sets=int(_num(raw, f"sets{i}", 1, 10) or 3),
                rep_min=min(rep_min, rep_max),
                rep_max=max(rep_min, rep_max),
                rir=2.0 if (rir := _num(raw, f"rir{i}", 0, 5)) is None else rir,
                increment_kg=_num(raw, f"inc{i}", 0.25, 50),
                start_load_kg=_num(raw, f"kg{i}", 0, 500),
            )
        )
    return out


@router.post("/strength/routine")
async def routine_save(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    rid = str(raw.get("routine_id") or "").strip()
    try:
        rows = _routine_rows(raw)
        with db.session() as s:
            row = strength.save_routine(
                s, user_id, int(rid) if rid.isdigit() else None, str(raw.get("name") or ""), rows
            )
            name = row.name
    except RoutineError as exc:
        return back(
            f"/strength/routine/{rid}" if rid.isdigit() else "/strength/routine/new", str(exc)
        )
    return back("/strength", f"Routine {name!r} saved. Upcoming unplanned weeks will use it.")


@router.post("/strength/routine/{routine_id}/delete")
def routine_delete(user_id: UserId, routine_id: int) -> Response:
    with db.session() as s:
        ok = strength.delete_routine(s, user_id, routine_id)
    return back("/strength", "Routine removed." if ok else "Routine not found.")


@router.post("/strength/routine/{routine_id}/move")
def routine_move(user_id: UserId, routine_id: int, step: int = Form(...)) -> Response:
    with db.session() as s:
        strength.move_routine(s, user_id, routine_id, step)
    return back("/strength")


@router.post("/strength/exercise")
def exercise_add(
    user_id: UserId,
    name: str = Form(...),
    region: str = Form(...),
    compound: str = Form(""),
    increment_kg: str = Form(""),
) -> Response:
    if region not in Region._value2member_map_:
        return back("/strength", "Choose a body region.")
    try:
        inc = float(increment_kg.replace(",", ".")) if increment_kg.strip() else None
        with db.session() as s:
            strength.add_custom_exercise(
                s, user_id, name, Region(region), compound=bool(compound), increment_kg=inc
            )
    except (RoutineError, ValueError) as exc:
        return back("/strength", f"Couldn't add the exercise: {exc}")
    return back("/strength", "Exercise added. You can now use it in your routines.")


# ------------------------------------------------------------------ session logger


@router.get("/strength/session")
def session_page(
    request: Request, user_id: UserId, workout: int | None = None, routine: int | None = None
) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        content: dict[str, Any] | None = None
        day = today
        w: Workout | None = None
        if workout is not None:
            w = plan.get_workout(s, user.id, workout)
            if w is None or w.sport != "strength":
                return back("/strength", "Session not found.")
            content, _ = plan.current_content(s, w)
            day = w.local_date
        elif routine is not None:
            content = strength.routine_content(s, user.id, routine)
        if not content or not content.get("strength"):
            return back("/strength", "Nothing to log for that session.")
        items = strength.session_plan(s, user.id, content, day=day if day == today else None)
        choices = strength.exercise_choices(s, user.id)
        return page(
            request,
            "strength_session.html",
            user,
            w=w,
            routine_id=routine,
            title=content.get("title", "Strength"),
            items=items[:MAX_EXERCISES],
            choices=choices,
            day=day,
            token=strength.new_log_token(),
            max_sets=MAX_SETS,
            stopped=all(not e["targets"] for e in items),
        )


def _compact_sets(
    reps_text: str, kg_text: str, default_sets: int, pain: int
) -> list[dict[str, Any]]:
    reps_parts = [p.strip() for p in reps_text.replace(",", "/").split("/") if p.strip()]
    if not reps_parts:
        return []
    rep_vals: list[int] = []
    for p in reps_parts[:MAX_SETS]:
        try:
            v = int(float(p))
        except ValueError:
            return []
        if 0 < v <= 100:
            rep_vals.append(v)
    if not rep_vals:
        return []
    if len(rep_vals) == 1 and default_sets > 1:
        rep_vals = rep_vals * min(default_sets, MAX_SETS)
    kg_parts = [p.strip().replace(",", ".") for p in kg_text.split("/") if p.strip()]
    kg_vals: list[float | None] = []
    for p in kg_parts:
        try:
            kv = float(p)
        except ValueError:
            kv = -1.0
        kg_vals.append(kv if 0 <= kv <= 1000 else None)
    out = []
    for i, r in enumerate(rep_vals):
        load = kg_vals[i] if i < len(kg_vals) else (kg_vals[-1] if kg_vals else None)
        out.append({"reps": r, "load_kg": load, "rir": None, "technique_ok": True, "pain": pain})
    return out


@router.post("/strength/session")
async def session_save(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    try:
        day = date.fromisoformat(str(raw.get("day")))
    except ValueError:
        return back("/strength", "Invalid date.")
    entries = []
    for j in range(MAX_EXERCISES):
        key = str(raw.get(f"key{j}") or "")
        if not key:
            continue
        pain = int(_num(raw, f"pain{j}", 0, 10) or 0)
        note = str(raw.get(f"note{j}") or "").strip()[:255]
        sets = []
        for k in range(MAX_SETS):
            reps = _num(raw, f"r{j}_{k}", 0, 100)
            if reps is None or reps == 0:
                continue
            sets.append(
                {
                    "reps": int(reps),
                    "load_kg": _num(raw, f"w{j}_{k}", 0, 1000),
                    "rir": _num(raw, f"rir{j}_{k}", 0, 10),
                    "technique_ok": not raw.get(f"bad{j}_{k}"),
                    "pain": pain,
                }
            )
        if not sets and raw.get(f"reps_line{j}"):
            n_sets = int(_num(raw, f"target_sets{j}", 1, MAX_SETS) or 1)
            sets = _compact_sets(
                str(raw.get(f"reps_line{j}") or ""),
                str(raw.get(f"kg_line{j}") or ""),
                n_sets,
                pain,
            )
        entries.append(strength.LoggedExercise(key, sets, note=note))
    workout = str(raw.get("workout_id") or "")
    routine = str(raw.get("routine_id") or "")
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        if not today - timedelta(days=60) <= day <= today:
            return back("/strength", "Log sessions from the last 60 days up to today.")
        msg = strength.log_session(
            s,
            user,
            day,
            entries,
            token=str(raw.get("token") or ""),
            workout_id=int(workout) if workout.isdigit() else None,
            routine_id=int(routine) if routine.isdigit() else None,
            rpe=str(raw.get("rpe") or ""),
        )
    return back("/strength", msg)


# ------------------------------------------------------------------ import


@router.post("/strength/import")
async def strength_import(user_id: UserId, file: UploadFile = File(...)) -> Response:
    text = (await file.read(MAX_UPLOAD)).decode("utf-8", errors="replace")
    with db.session() as s:
        user = load_user(s, user_id)
        msg = strength.import_sheet(s, user, text)
    return back("/strength", msg)

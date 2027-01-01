"""Profile data from your sources, season races, and return-to-training routes."""

from datetime import date

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from maxathlon import db
from maxathlon.domain.athlete import GoalType
from maxathlon.domain.return_to_training import Kind
from maxathlon.services import profile_sources, races, return_plan, sync
from maxathlon.services.profile import BODY_AREAS_FORM
from maxathlon.web.app import UserId
from maxathlon.web.pages import back, load_user, page

router = APIRouter()


# ------------------------------------------------------------------ profile from your data


@router.get("/profile/data")
def data_page(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        rows = [
            {
                "id": r.id,
                "label": profile_sources.label(r.field),
                "current": profile_sources.current_display(s, user, r.field),
                "new": r.value.get("display", r.value.get("value")),
                "source": r.source,
                "note": r.note,
            }
            for r in profile_sources.pending(s, user.id)
        ]
        connected = {
            "garmin": bool(user.garmin_key_encrypted),
            "intervals": bool(user.intervals_key_encrypted),
        }
        return page(request, "profile_data.html", user, rows=rows, connected=connected)


@router.post("/profile/data/refresh")
def data_refresh(user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        found = profile_sources.refresh(s, user, sync.now_local_date(user), include_files=True)
    msg = (
        f"Found {len(found)} new value(s) to review." if found else "Everything already up to date."
    )
    return back("/profile/data", msg)


@router.post("/profile/data/apply")
async def data_apply(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    ids = [int(str(x)) for x in raw.getlist("ids") if str(x).isdigit()]
    with db.session() as s:
        user = load_user(s, user_id)
        if raw.get("action") == "dismiss":
            profile_sources.dismiss(s, user.id, ids)
            return back("/profile/data", "Dismissed.")
        n = profile_sources.apply(s, user, ids, sync.now_local_date(user))
    return back(
        "/profile/data", f"Applied {n} change(s). Your zones and plan use them from now on."
    )


# ------------------------------------------------------------------ races


@router.post("/races/add")
def race_add(
    user_id: UserId,
    name: str = Form(""),
    day: str = Form(...),
    goal_type: str = Form(...),
    priority: str = Form("B"),
) -> Response:
    if goal_type not in GoalType._value2member_map_ or priority not in ("A", "B", "C"):
        return back("/race", "Choose a race type and priority.")
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        try:
            when = date.fromisoformat(day)
        except ValueError:
            return back("/race", "Invalid race date.")
        if when < today:
            return back("/race", "The race date is in the past.")
        races.add_race(s, user, name.strip(), when, GoalType(goal_type), priority, today)
    return back("/race", f"{priority} race added; the days around it are adjusted in your plan.")


@router.post("/races/{race_id}/remove")
def race_remove(user_id: UserId, race_id: int) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        races.remove_race(s, user, race_id, sync.now_local_date(user))
    return back("/race", "Race removed.")


# ------------------------------------------------------------------ return to training


@router.post("/return/start")
def return_start(
    user_id: UserId, kind: str = Form(...), area: str = Form(""), days_off: int = Form(3)
) -> Response:
    if kind not in ("illness", "injury") or (area and area not in BODY_AREAS_FORM):
        return back("/", "Choose illness or injury (and the area for an injury).")
    with db.session() as s:
        user = load_user(s, user_id)
        return_plan.start(s, user, Kind(kind), area, days_off, sync.now_local_date(user))
    return back(
        "/calendar?view=week",
        "Return-to-training plan started. Tell us how each session "
        "felt in your daily check-in; it moves on when you're ready.",
    )


@router.post("/return/stop")
def return_stop(user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        plan = return_plan.active_return_plan(s, user.id)
        if plan is not None:
            return_plan.finish(s, user, plan, sync.now_local_date(user))
    return back("/", "Return plan ended; your normal plan resumes.")

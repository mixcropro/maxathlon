"""Calendar, day view, plan choice, and your own edits (add / move / remove / re-link)."""

from datetime import date, time, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from maxathlon import db
from maxathlon.db import Activity
from maxathlon.domain.activity import Sport
from maxathlon.domain.schedule import SessionKind
from maxathlon.services import calendar, coaching, matching, plan, strength, sync
from maxathlon.web.app import UserId
from maxathlon.web.pages import back, load_user, page

router = APIRouter()

ADDABLE_KINDS = {
    "swim": ["technique", "endurance", "threshold", "race_pace"],
    "bike": ["recovery", "endurance", "long", "tempo", "threshold", "vo2", "race_pace"],
    "run": ["recovery", "easy", "endurance", "long", "tempo", "threshold", "vo2", "brick"],
    "strength": ["strength"],
}


# ------------------------------------------------------------------ plan choice


@router.get("/plan/choose")
def choose_page(request: Request, user_id: UserId, msg: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        previews = plan.plan_previews(s, user, sync.now_local_date(user))
        current = plan.active_plan(s, user.id)
        return page(
            request,
            "plan_choose.html",
            user,
            previews=previews,
            msg=msg,
            current=current.goal.get("choice") if current else None,
        )


@router.post("/plan/choose")
def choose(user_id: UserId, choice: str = Form(...)) -> Response:
    valid = {c.key for c in plan.PLAN_CHOICES} | {"own"}
    if choice not in valid:
        return back("/plan/choose", "Unknown choice.")
    with db.session() as s:
        user = load_user(s, user_id)
        plan.create_plan(s, user, sync.now_local_date(user), choice)
    if choice == "own":
        return back(
            "/calendar?view=week",
            "Your plan is empty: add sessions with 'Add session'. "
            "The coach checks every week for you.",
        )
    return back("/calendar?view=week", "Plan created. Add, move or remove sessions any time.")


# ------------------------------------------------------------------ calendar


@router.get("/calendar")
def calendar_page(
    request: Request, user_id: UserId, view: str = "month", start: str = "", msg: str = ""
) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        try:
            anchor = date.fromisoformat(start) if start else today
        except ValueError:
            anchor = today
        p = plan.active_plan(s, user.id)
        if p:
            plan.ensure_weeks(s, user, p, max(today, anchor - timedelta(days=anchor.weekday())))
        if view in ("week", "sheet"):
            from maxathlon.services import strength

            first = anchor - timedelta(days=anchor.weekday())
            days, warnings = calendar.week_view(s, user, first)
            tpl = "calendar_sheet.html" if view == "sheet" else "calendar_week.html"
            return page(
                request,
                tpl,
                user,
                days=days,
                warnings=warnings,
                first=first,
                prev=(first - timedelta(days=7)).isoformat(),
                next=(first + timedelta(days=7)).isoformat(),
                has_plan=p is not None,
                kinds=ADDABLE_KINDS,
                routines=strength.routines(s, user.id),
                msg=msg,
            )
        first, weeks = calendar.month_view(s, user, anchor)
        prev_month = (first - timedelta(days=1)).replace(day=1)
        next_month = (first + timedelta(days=32)).replace(day=1)
        return page(
            request,
            "calendar_month.html",
            user,
            first=first,
            weeks=weeks,
            prev=prev_month.isoformat(),
            next=next_month.isoformat(),
            has_plan=p is not None,
            msg=msg,
        )


@router.get("/day/{day}")
def day_page(request: Request, user_id: UserId, day: str, msg: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        try:
            the_day = date.fromisoformat(day)
        except ValueError:
            return back("/calendar", "Invalid date.")
        d, food, checkin = calendar.day_view(s, user, the_day)
        readiness = None
        if the_day == sync.now_local_date(user):
            readiness = coaching.today_view(s, user, the_day)
        return page(
            request,
            "day.html",
            user,
            d=d,
            food=food,
            checkin=checkin,
            readiness=readiness,
            kinds=ADDABLE_KINDS,
            routines=strength.routines(s, user.id),
            msg=msg,
            prev=(the_day - timedelta(days=1)).isoformat(),
            next=(the_day + timedelta(days=1)).isoformat(),
        )


# ------------------------------------------------------------------ your edits


@router.post("/workout/add")
def add(
    user_id: UserId,
    day: str = Form(...),
    sport: str = Form(...),
    kind: str = Form(...),
    minutes: int = Form(...),
    start_time: str = Form(""),
    title: str = Form(""),
    routine_id: str = Form(""),
    target: str = Form(""),
    distance_km: str = Form(""),
    blocks: str = Form(""),
    notes: str = Form(""),
) -> Response:
    if sport not in ADDABLE_KINDS or kind not in ADDABLE_KINDS[sport] or not 10 <= minutes <= 480:
        return back("/calendar", "Choose a sport, type and 10-480 minutes.")
    try:
        the_day = date.fromisoformat(day)
        when = time.fromisoformat(start_time) if start_time else None
    except ValueError:
        return back("/calendar", "Invalid date or time.")
    dist_m: int | None = None
    if distance_km.strip():
        try:
            km = float(distance_km.replace(",", "."))
            if 0 < km <= 500:
                dist_m = round(km * 1000)
        except ValueError:
            pass
    with db.session() as s:
        user = load_user(s, user_id)
        _workout, warnings = plan.add_workout(
            s,
            user,
            the_day,
            Sport(sport),
            SessionKind(kind),
            minutes,
            start_time=when,
            title=title.strip()[:80],
            routine_id=int(routine_id) if routine_id.isdigit() else None,
            target=target.strip()[:120],
            distance_m=dist_m,
            blocks=blocks.strip()[:2000],
            notes=notes.strip()[:500],
        )
        msg = "Session added." + (
            " Coach check: " + " ".join(warnings) if warnings else " The week looks good."
        )
        return back(f"/day/{day}", msg)


@router.post("/workout/{workout_id}/move")
def move(user_id: UserId, workout_id: int, new_day: str = Form(...)) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        w = plan.get_workout(s, user.id, workout_id)
        if w is None:
            return back("/calendar", "Workout not found.")
        try:
            target_day = date.fromisoformat(new_day)
        except ValueError:
            return back(f"/workout/{workout_id}", "Invalid date.")
        warnings = plan.move_workout(s, user, w, target_day)
        msg = "Moved." + (
            " Coach check: " + " ".join(warnings) if warnings else " The week looks good."
        )
        return back(f"/day/{new_day}", msg)


@router.post("/workout/{workout_id}/remove")
def remove(user_id: UserId, workout_id: int) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        w = plan.get_workout(s, user.id, workout_id)
        if w is None:
            return back("/calendar", "Workout not found.")
        plan.remove_workout(s, user, w)
        return back(f"/day/{w.local_date.isoformat()}", "Session removed (kept in history).")


@router.post("/workout/{workout_id}/unlink")
def unlink(user_id: UserId, workout_id: int) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        w = plan.get_workout(s, user.id, workout_id)
        if w is not None:
            matching.unlink(s, user.id, w)
    return back(f"/workout/{workout_id}", "Activity unlinked; the session is open again.")


@router.post("/activity/{activity_id}/link")
def link(user_id: UserId, activity_id: int, workout_id: int = Form(...)) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        act = s.get(Activity, activity_id)
        w = plan.get_workout(s, user.id, workout_id)
        if act is None or act.user_id != user.id or w is None:
            return back("/calendar", "Not found.")
        if w.feedback.get("activity_id"):
            matching.unlink(s, user.id, w)
        result = matching.link(s, user.id, act, w)
        return back(f"/workout/{w.id}", f"Linked. {result['summary']}")


@router.post("/week/sheet")
async def week_sheet_save(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    start_str = str(raw.get("start") or "")
    try:
        first = date.fromisoformat(start_str)
    except ValueError:
        return back("/calendar?view=sheet", "Invalid week date.")

    edited = 0
    added = 0
    with db.session() as s:
        user = load_user(s, user_id)
        count = int(str(raw.get("existing_count") or "0") or "0")
        for i in range(min(count, 50)):
            wid_str = str(raw.get(f"wid_{i}") or "")
            if not wid_str.isdigit():
                continue
            w = plan.get_workout(s, user.id, int(wid_str))
            if w is None:
                continue
            sp = str(raw.get(f"sport_{i}") or w.sport)
            kd = str(raw.get(f"kind_{i}") or w.kind)
            if sp not in ADDABLE_KINDS or kd not in ADDABLE_KINDS[sp]:
                sp, kd = w.sport, w.kind
            try:
                mins = max(10, min(480, int(str(raw.get(f"min_{i}") or "60"))))
            except ValueError:
                mins = 60
            status = str(raw.get(f"status_{i}") or w.status)
            if raw.get(f"rm_{i}"):
                status = "cancelled"
            plan.update_workout_inline(
                s,
                user,
                w,
                sport=Sport(sp),
                kind=SessionKind(kd),
                title=str(raw.get(f"title_{i}") or "").strip()[:80],
                minutes=mins,
                target=str(raw.get(f"target_{i}") or "").strip()[:120],
                notes=str(raw.get(f"notes_{i}") or "").strip()[:500],
                status=status,
            )
            edited += 1

        for d_idx in range(7):
            day_str = str(raw.get(f"new_day_{d_idx}") or "")
            min_str = str(raw.get(f"new_min_{d_idx}") or "").strip()
            title = str(raw.get(f"new_title_{d_idx}") or "").strip()[:80]
            target = str(raw.get(f"new_target_{d_idx}") or "").strip()[:120]
            notes = str(raw.get(f"new_notes_{d_idx}") or "").strip()[:500]
            if not (min_str or title or target or notes):
                continue
            try:
                day_val = date.fromisoformat(day_str)
                mins = int(min_str) if min_str else 60
            except ValueError:
                continue
            if not 10 <= mins <= 480:
                continue
            sp = str(raw.get(f"new_sport_{d_idx}") or "bike")
            kd = str(raw.get(f"new_kind_{d_idx}") or "endurance")
            if sp not in ADDABLE_KINDS:
                continue
            if kd not in ADDABLE_KINDS[sp]:
                kd = ADDABLE_KINDS[sp][0]
            rid = str(raw.get(f"new_routine_{d_idx}") or "")
            plan.add_workout(
                s,
                user,
                day_val,
                Sport(sp),
                SessionKind(kd),
                mins,
                title=title,
                routine_id=int(rid) if rid.isdigit() else None,
                target=target,
                notes=notes,
            )
            added += 1

        warnings = plan.week_check(s, user, first)
    msg = f"Saved week ({edited} updated, {added} added)." + (
        " Coach check: " + " ".join(warnings) if warnings else ""
    )
    return back(f"/calendar?view=sheet&start={first.isoformat()}", msg)


@router.post("/week/repeat")
def week_repeat(user_id: UserId, start: str = Form(...), weeks: int = Form(4)) -> Response:
    try:
        week_day = date.fromisoformat(start)
    except ValueError:
        return back("/calendar?view=week", "Invalid week date.")
    with db.session() as s:
        user = load_user(s, user_id)
        created = plan.repeat_week(s, user, week_day, weeks)
    n = max(1, min(12, weeks))
    msg = (
        f"Copied this week's sessions across the next {n} weeks ({created} sessions added)."
        if created
        else "Nothing new to copy (add sessions first, or they already exist in those weeks)."
    )
    return back(f"/calendar?view=week&start={week_day.isoformat()}", msg)


@router.post("/week/deload")
def week_deload(user_id: UserId, start: str = Form(...)) -> Response:
    try:
        week_day = date.fromisoformat(start)
    except ValueError:
        return back("/calendar?view=week", "Invalid week date.")
    with db.session() as s:
        user = load_user(s, user_id)
        adjusted = plan.deload_week(s, user, week_day)
    msg = (
        f"Marked week as deload ({adjusted} planned sessions reduced)."
        if adjusted
        else "No planned sessions in this week to deload."
    )
    return back(f"/calendar?view=week&start={week_day.isoformat()}", msg)


@router.post("/sync/now")
def sync_now(user_id: UserId, to: str = Form("/")) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        if sync.recently_synced(user):
            return back(to, "Synced moments ago; try again in a couple of minutes.")
        result = sync.sync_user(s, user)
    return back(to, f"Synced: {result.text()}")  # back() only allows same-site paths


# ------------------------------------------------------------------ field tests


@router.post("/tests/schedule")
def schedule_test(user_id: UserId, sport: str = Form(...)) -> Response:
    from maxathlon.services import testing

    if sport not in ("bike", "run", "swim"):
        return back("/", "Unknown test.")
    with db.session() as s:
        user = load_user(s, user_id)
        w, warnings = testing.schedule(s, user, Sport(sport), sync.now_local_date(user))
        note = " Coach check: " + " ".join(warnings) if warnings else ""
        return back(f"/workout/{w.id}", f"Test scheduled for {w.local_date:%A}.{note}")


@router.post("/workout/{workout_id}/test-result")
def test_result(
    user_id: UserId,
    workout_id: int,
    avg_power_w: str = Form(""),
    distance_km: str = Form(""),
    avg_hr_last20: str = Form(""),
    swim_400: str = Form(""),
    swim_200: str = Form(""),
) -> Response:
    from maxathlon.services import testing

    def number(text: str) -> float | None:
        try:
            return float(text.replace(",", ".")) if text.strip() else None
        except ValueError:
            return None

    with db.session() as s:
        user = load_user(s, user_id)
        w = plan.get_workout(s, user.id, workout_id)
        if w is None or w.kind != "test":
            return back("/", "Test not found.")
        msg = testing.record_result(
            s,
            user,
            w,
            avg_power_w=number(avg_power_w),
            distance_km=number(distance_km),
            avg_hr_last20=number(avg_hr_last20),
            swim_400=swim_400.strip()[:10],
            swim_200=swim_200.strip()[:10],
            today=sync.now_local_date(user),
        )
        return back(f"/workout/{workout_id}", msg)

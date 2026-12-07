"""Page routes. Thin: read the form, call a service, render a template."""

from datetime import date, timedelta
from typing import Any

import markdown
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from enduranceos import db, security
from enduranceos.ai import coach
from enduranceos.ai.providers import PRESETS, AIError, check_custom_url
from enduranceos.content.loader import load_catalog, load_knowledge
from enduranceos.db import (
    AuditEvent,
    ChatMessage,
    RecommendationRow,
    StrengthLog,
    User,
    WorkoutVersion,
)
from enduranceos.domain.adapt import Trigger
from enduranceos.domain.athlete import GoalType, Level, StrengthExperience
from enduranceos.domain.explain import describe_all
from enduranceos.domain.knowledge import search
from enduranceos.domain.readiness import PainQuality, Symptom
from enduranceos.domain.strength.interference import Priority
from enduranceos.integrations.spreadsheet import import_plan_csv
from enduranceos.services import coaching, insights, plan, sync
from enduranceos.services.profile import (
    WEEKDAYS,
    DayForm,
    ProfileForm,
    classification,
    latest_profile,
    save_profile,
)
from enduranceos.web.app import NotLoggedIn, UserId, templates

router = APIRouter()
MAX_UPLOAD = 20 * 1024 * 1024


def load_user(s: Session, user_id: int) -> User:
    user = s.get(User, user_id)
    if user is None:  # account deleted while the session cookie was still valid
        raise NotLoggedIn
    return user


def page(request: Request, name: str, user: User, **ctx: Any) -> Response:
    return templates.TemplateResponse(
        request, name, {"user": user, "today": sync.now_local_date(user), **ctx}
    )


def back(url: str, msg: str = "") -> Response:
    sep = "&" if "?" in url else "?"
    return RedirectResponse(f"{url}{sep}msg={msg}" if msg else url, status_code=303)


# ------------------------------------------------------------------ dashboard


@router.get("/")
def dashboard(request: Request, user_id: UserId, msg: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        if latest_profile(s, user.id) is None:
            return RedirectResponse("/onboarding", status_code=303)
        today = sync.now_local_date(user)
        if sync.sync_due(user, minutes=30):  # sync on open, in addition to the scheduled sync
            sync.sync_user(s, user)
        p = plan.active_plan(s, user.id)
        if p:
            plan.ensure_weeks(s, user, p, today)
        view = coaching.today_view(s, user, today)
        pending = [(r, coaching.explain_recommendation(r)) for r in view.pending]
        return page(
            request,
            "dashboard.html",
            user,
            v=view,
            has_plan=p is not None,
            pending=pending,
            msg=msg,
        )


# ------------------------------------------------------------------ onboarding / profile


@router.get("/onboarding")
def onboarding(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        form = latest_profile(s, user.id) or ProfileForm(days=[DayForm() for _ in range(7)])
        return page(
            request,
            "onboarding.html",
            user,
            f=form,
            weekdays=WEEKDAYS,
            levels=list(Level),
            goals=list(GoalType),
            strength_levels=list(StrengthExperience),
            priorities=list(Priority),
            cls=classification(form),
        )


EQUIPMENT_FIELDS = (
    "garmin_watch",
    "hr_strap",
    "power_meter",
    "indoor_trainer",
    "bike",
    "running_shoes",
    "pool_access",
    "open_water_access",
    "gym_membership",
    "barbell",
    "rack",
    "bench",
    "box",
    "dumbbell",
    "kettlebell",
    "band",
    "cable",
    "pullup_bar",
    "trap_bar",
    "machine_leg_press",
    "machine_leg_curl",
    "machine_chest_press",
    "lat_pulldown",
    "machine_seated_calf",
    "medicine_ball",
    "ab_wheel",
    "suspension_trainer",
)


@router.post("/onboarding")
async def onboarding_save(request: Request, user_id: UserId) -> Response:
    raw = await request.form()

    def get(key: str, default: str = "") -> str:
        return str(raw.get(key) or default).strip()

    def num(key: str) -> float | None:
        return float(get(key)) if get(key) else None

    def whole(key: str) -> int:
        return int(num(key) or 0)

    days = [
        DayForm(
            morning_min=whole(f"d{i}_am"),
            evening_min=whole(f"d{i}_pm"),
            locations=[str(x) for x in raw.getlist(f"d{i}_loc")],
        )
        for i in range(7)
    ]
    form = ProfileForm(
        name=get("name"),
        birth_year=whole("birth_year") or None,
        weight_kg=num("weight_kg"),
        height_cm=num("height_cm"),
        timezone=get("timezone", "UTC"),
        swim_level=Level(get("swim_level", "beginner")),
        bike_level=Level(get("bike_level", "beginner")),
        run_level=Level(get("run_level", "beginner")),
        strength_experience=StrengthExperience(get("strength_experience", "novice")),
        can_swim_continuously=bool(raw.get("can_swim_continuously")),
        goal_type=GoalType(get("goal_type", "general_fitness")),
        goal_outcome=get("goal_outcome", "finish"),
        event_name=get("event_name"),
        event_date=date.fromisoformat(get("event_date")) if get("event_date") else None,
        secondary_goals=get("secondary_goals"),
        swim_hours=num("swim_hours") or 0,
        bike_hours=num("bike_hours") or 0,
        run_hours=num("run_hours") or 0,
        swim_sessions=whole("swim_sessions"),
        bike_sessions=whole("bike_sessions"),
        run_sessions=whole("run_sessions"),
        longest_ride_min=whole("longest_ride_min"),
        longest_run_min=whole("longest_run_min"),
        days=days,
        rest_days=[int(str(x)) for x in raw.getlist("rest_days")],
        equipment=[str(x) for x in raw.getlist("equipment") if x in EQUIPMENT_FIELDS],
        priority=Priority(get("priority", "endurance_first")),
        strength_sessions=whole("strength_sessions"),
        limitations=get("limitations")[:1000],
        medical_conditions=[str(x) for x in raw.getlist("medical")],
        ftp_w=num("ftp_w"),
        ftp_20min_w=num("ftp_20min_w"),
        lthr_bpm=num("lthr_bpm"),
        max_hr_bpm=num("max_hr_bpm"),
        race_distance_km=num("race_distance_km"),
        race_time=get("race_time"),
        css_400=get("css_400"),
        css_200=get("css_200"),
    )
    with db.session() as s:
        user = load_user(s, user_id)
        save_profile(s, user, form)
        plan.create_plan(s, user, sync.now_local_date(user))
    return back("/", "Profile saved and your plan was generated.")


# ------------------------------------------------------------------ calendar & workouts


@router.get("/calendar")
def calendar_page(request: Request, user_id: UserId, start: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        first = date.fromisoformat(start) if start else today - timedelta(days=today.weekday())
        p = plan.active_plan(s, user.id)
        if p:
            plan.ensure_weeks(s, user, p, first)
        items = [(w, plan.current_content(s, w)[0]) for w in plan.calendar(s, user.id, first)]
        days = [first + timedelta(days=i) for i in range(7)]
        phase = next(
            (wk for wk in (p.weeks if p else []) if wk["start"] == first.isoformat()), None
        )
        return page(
            request,
            "calendar.html",
            user,
            items=items,
            days=days,
            first=first,
            phase=phase,
            prev=(first - timedelta(days=7)).isoformat(),
            next=(first + timedelta(days=7)).isoformat(),
        )


@router.get("/workout/{workout_id}")
def workout_page(request: Request, user_id: UserId, workout_id: int, msg: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        w = plan.get_workout(s, user.id, workout_id)
        if w is None:
            return back("/calendar", "Workout not found.")
        content, codes = plan.current_content(s, w)
        versions = list(
            s.scalars(
                select(WorkoutVersion)
                .where(WorkoutVersion.workout_id == w.id)
                .order_by(WorkoutVersion.version)
            )
        )
        recs = s.scalars(
            select(RecommendationRow)
            .where(
                RecommendationRow.user_id == user.id,
                RecommendationRow.workout_id == w.id,
                RecommendationRow.status.in_(["pending_confirmation", "policy_rejected"]),
            )
            .order_by(RecommendationRow.id.desc())
            .limit(3)
        )
        suggestions = [(r, coaching.explain_recommendation(r)) for r in recs]
        return page(
            request,
            "workout.html",
            user,
            w=w,
            c=content,
            why=describe_all(codes),
            steps=plan.render_targets(s, user.id, content),
            strength=plan.strength_suggestions(s, user.id, content)
            if content.get("strength")
            else [],
            versions=versions,
            triggers=list(Trigger),
            suggestions=suggestions,
            msg=msg,
        )


@router.post("/workout/{workout_id}/adapt")
def workout_adapt(
    user_id: UserId, workout_id: int, trigger: str = Form(...), minutes: int = Form(0)
) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        row = coaching.propose_adaptation(s, user, workout_id, Trigger(trigger), minutes or None)
        if row is None:
            return back("/", "Could not adapt that workout.")
        status = (
            "applied automatically" if row.status == "applied" else row.status.replace("_", " ")
        )
        return back(f"/workout/{workout_id}", f"Suggestion {status}: see below.")


@router.post("/workout/{workout_id}/status")
def workout_status(
    user_id: UserId,
    workout_id: int,
    status: str = Form(...),
    rpe: str = Form(""),
    notes: str = Form(""),
) -> Response:
    with db.session() as s:
        plan.set_status(s, user_id, workout_id, status, {"rpe": rpe, "notes": notes[:500]})
    return back(f"/workout/{workout_id}", "Saved.")


@router.post("/recommendation/{rec_id}")
def recommendation_decide(user_id: UserId, rec_id: int, decision: str = Form(...)) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        row = s.get(RecommendationRow, rec_id)
        msg = coaching.decide(s, user, rec_id, accept=decision == "accept")
        target = (
            f"/workout/{row.workout_id}"
            if row and row.user_id == user_id and row.workout_id
            else "/"
        )
    return back(target, msg)


# ------------------------------------------------------------------ check-in


@router.get("/checkin")
def checkin_page(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        return page(
            request, "checkin.html", user, symptoms=list(Symptom), qualities=list(PainQuality)
        )


@router.post("/checkin")
async def checkin_save(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    payload: dict[str, Any] = {
        k: int(str(raw[k]))
        for k in ("fatigue", "soreness", "sleep_quality", "stress", "motivation")
        if str(raw.get(k, "")).strip()
    }
    payload["symptoms"] = [
        str(x) for x in raw.getlist("symptoms") if x in Symptom._value2member_map_
    ]
    if str(raw.get("pain_area", "")).strip():
        payload["pains"] = [
            {
                "area": str(raw["pain_area"])[:40],
                "severity": int(str(raw.get("pain_severity") or "0")),
                "quality": str(raw.get("pain_quality") or "ache"),
                **{
                    k: bool(raw.get(k))
                    for k in (
                        "altered_gait",
                        "cannot_bear_weight",
                        "bony_point_tenderness",
                        "worsens_with_impact",
                    )
                },
            }
        ]
    with db.session() as s:
        user = load_user(s, user_id)
        coaching.save_checkin(s, user.id, sync.now_local_date(user), payload)
    return back("/", "Check-in saved; readiness updated.")


# ------------------------------------------------------------------ strength log


@router.get("/strength")
def strength_page(request: Request, user_id: UserId, msg: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        logs = list(
            s.scalars(
                select(StrengthLog)
                .where(StrengthLog.user_id == user.id)
                .order_by(StrengthLog.day.desc())
                .limit(30)
            )
        )
        catalog = load_catalog()
        return page(request, "strength.html", user, logs=logs, catalog=catalog, msg=msg)


@router.post("/strength/log")
async def strength_log(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    key = str(raw.get("exercise", ""))
    if key not in load_catalog():
        return back("/strength", "Choose an exercise from the list.")
    sets = []
    for i in range(1, 7):
        reps = str(raw.get(f"reps{i}", "")).strip()
        if reps:
            load = str(raw.get(f"load{i}", "")).strip()
            rir = str(raw.get(f"rir{i}", "")).strip()
            sets.append(
                {
                    "reps": int(reps),
                    "load_kg": float(load) if load else None,
                    "rir": float(rir) if rir else None,
                    "technique_ok": not raw.get(f"bad{i}"),
                    "pain": int(str(raw.get("pain") or 0)),
                }
            )
    with db.session() as s:
        s.add(
            StrengthLog(
                user_id=user_id,
                day=date.fromisoformat(str(raw.get("day"))),
                exercise_key=key,
                equipment_id=str(raw.get("equipment_id", ""))[:60],
                sets=sets,
            )
        )
    return back("/strength", "Logged.")


# ------------------------------------------------------------------ insights pages


@router.get("/progress")
def progress_page(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        return page(
            request,
            "progress.html",
            user,
            p=insights.progress(s, user, today),
            review=insights.review_last_week(s, user, today),
        )


@router.get("/nutrition")
def nutrition_page(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        return page(
            request,
            "nutrition.html",
            user,
            n=insights.nutrition_today(s, user, sync.now_local_date(user)),
        )


@router.post("/nutrition/sweat")
def sweat_test(
    request: Request,
    user_id: UserId,
    pre: float = Form(...),
    post: float = Form(...),
    fluid: float = Form(0),
    minutes: float = Form(...),
) -> Response:
    from enduranceos.domain.nutrition import sweat_rate

    with db.session() as s:
        user = load_user(s, user_id)
        n = insights.nutrition_today(s, user, sync.now_local_date(user))
        try:
            result = sweat_rate(pre, post, fluid, minutes / 60)
        except ValueError as exc:
            return page(request, "nutrition.html", user, n=n, sweat_error=str(exc))
        return page(request, "nutrition.html", user, n=n, sweat=result)


@router.get("/race")
def race_page(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        return page(
            request, "race.html", user, r=insights.race_prep(s, user, sync.now_local_date(user))
        )


@router.get("/knowledge")
def knowledge_page(request: Request, user_id: UserId, q: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        articles = load_knowledge()
        hits = search(articles, q, limit=8) if q else []
        topics: dict[str, list[Any]] = {}
        for a in articles:
            topics.setdefault(a.topic, []).append(a)
        return page(request, "knowledge.html", user, topics=topics, hits=hits, q=q)


@router.get("/knowledge/{topic}/{name}")
def article_page(request: Request, user_id: UserId, topic: str, name: str) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        article = next((a for a in load_knowledge() if a.slug == f"{topic}/{name}"), None)
        if article is None:
            return back("/knowledge")
        html = markdown.markdown(article.body)  # bundled, reviewed content only
        return page(request, "article.html", user, a=article, html=html)


# ------------------------------------------------------------------ coach (AI or guided)


@router.get("/coach")
def coach_page(request: Request, user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        history = list(
            s.scalars(
                select(ChatMessage)
                .where(ChatMessage.user_id == user.id)
                .order_by(ChatMessage.id.desc())
                .limit(20)
            )
        )[::-1]
        return page(
            request,
            "coach.html",
            user,
            history=history,
            questions=coach.GUIDED_QUESTIONS,
            ai=user.ai_provider != "none",
        )


@router.post("/coach")
def coach_ask(request: Request, user_id: UserId, message: str = Form(...)) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        text = message.strip()[:2000]
        if user.ai_provider == "none":
            s.add(ChatMessage(user_id=user.id, role="user", content=text))
            s.add(
                ChatMessage(
                    user_id=user.id,
                    role="assistant",
                    content=coach.guided_reply(s, user, text, today),
                )
            )
        else:
            coach.ai_reply(s, user, text, today)
    return RedirectResponse("/coach#latest", status_code=303)


# ------------------------------------------------------------------ settings & imports


@router.get("/settings")
def settings_page(request: Request, user_id: UserId, msg: str = "") -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        return page(
            request,
            "settings.html",
            user,
            presets=PRESETS,
            msg=msg,
            has={
                "ai": bool(user.ai_key_encrypted),
                "garmin": bool(user.garmin_key_encrypted),
                "intervals": bool(user.intervals_key_encrypted),
            },
        )


@router.post("/settings/ai")
def settings_ai(
    user_id: UserId,
    provider: str = Form("none"),
    model: str = Form(""),
    base_url: str = Form(""),
    api_key: str = Form(""),
) -> Response:
    if provider != "none" and provider not in PRESETS:
        return back("/settings", "Unknown provider.")
    if provider == "custom":
        try:
            base_url = check_custom_url(base_url)
        except AIError as exc:
            return back("/settings", str(exc))
    with db.session() as s:
        user = load_user(s, user_id)
        user.ai_provider, user.ai_model, user.ai_base_url = (
            provider,
            model.strip()[:100],
            base_url[:255],
        )
        if api_key.strip():
            user.ai_key_encrypted = security.encrypt(api_key.strip())
        if provider == "none":
            user.ai_key_encrypted = ""
        s.add(AuditEvent(user_id=user.id, action="settings.ai", details={"provider": provider}))
    return back("/settings", "AI settings saved.")


@router.post("/settings/connections")
def settings_connections(
    user_id: UserId,
    garmin_key: str = Form(""),
    intervals_key: str = Form(""),
    remove: str = Form(""),
    auto_apply: str = Form(""),
) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        if garmin_key.strip():
            user.garmin_key_encrypted, user.garmin_token_encrypted = (
                security.encrypt(garmin_key.strip()),
                "",
            )
        if intervals_key.strip():
            user.intervals_key_encrypted = security.encrypt(intervals_key.strip())
        if remove == "garmin":
            user.garmin_key_encrypted = user.garmin_token_encrypted = ""
        if remove == "intervals":
            user.intervals_key_encrypted = ""
        user.auto_apply_reductions = bool(auto_apply)
        s.add(AuditEvent(user_id=user.id, action="settings.connections"))
    return back("/settings", "Connections saved.")


@router.post("/sync")
def sync_now(user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        result = sync.sync_user(s, user)
    return back("/settings", f"Sync finished: {result.text()}")


@router.post("/import/file")
async def import_file(user_id: UserId, file: UploadFile = File(...)) -> Response:
    content = await file.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        return back("/settings", "File too large.")
    with db.session() as s:
        user = load_user(s, user_id)
        msg = sync.import_file(s, user, content)
    return back("/settings", msg)


@router.post("/import/strength")
async def import_strength(user_id: UserId, file: UploadFile = File(...)) -> Response:
    text = (await file.read(MAX_UPLOAD)).decode("utf-8", errors="replace")
    with db.session() as s:
        user = load_user(s, user_id)
        msg = sync.import_strength_sheet(s, user, text)
    return back("/settings", msg)


@router.post("/import/plan")
async def import_plan(user_id: UserId, file: UploadFile = File(...)) -> Response:
    """Add an external plan (e.g. MyWhoosh FTP plan, spreadsheet) to the calendar and check it."""
    from enduranceos.domain.plan.arbitrate import arbitrate_week
    from enduranceos.domain.plan.builder import PlannedWorkout

    text = (await file.read(MAX_UPLOAD)).decode("utf-8", errors="replace")
    result = import_plan_csv(text)
    with db.session() as s:
        user = load_user(s, user_id)
        form = latest_profile(s, user.id)
        for sess in result.sessions:
            plan._persist(s, user.id, None, PlannedWorkout(sess), ["IMPORTED_EXTERNAL_PLAN"])
        msg = f"Imported {len(result.sessions)} sessions."
        if form and result.sessions:
            from enduranceos.services.profile import to_athlete

            check = arbitrate_week(result.sessions, to_athlete(user.id, form))
            if check.violations:
                msg += (
                    " Conflicts found: "
                    + "; ".join(sorted({v.code for v in check.violations}))[:300]
                )
                msg += (
                    f". {len(check.proposals)} move suggestion(s) available in the AI/guided coach."
                )
        if result.errors:
            first = result.errors[0]
            msg += f" {len(result.errors)} rows skipped (e.g. line {first.line}: {first.message})."
    return back("/settings", msg)


@router.post("/plan/regenerate")
def plan_regenerate(user_id: UserId) -> Response:
    with db.session() as s:
        user = load_user(s, user_id)
        plan.create_plan(s, user, sync.now_local_date(user))
    return back("/calendar", "Plan regenerated from your latest profile and data.")

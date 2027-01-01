"""Page routes. Thin: read the form, call a service, render a template."""

import math
from datetime import date
from enum import Enum
from typing import Any
from zoneinfo import available_timezones

import markdown
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon import db, security
from maxathlon.ai import coach
from maxathlon.ai.providers import PRESETS, AIError, check_custom_url
from maxathlon.content.loader import load_knowledge
from maxathlon.db import (
    Activity,
    AuditEvent,
    ChatMessage,
    RecommendationRow,
    StrengthLog,
    User,
    WorkoutVersion,
)
from maxathlon.domain.adapt import Trigger
from maxathlon.domain.athlete import GoalType, Level, StrengthExperience
from maxathlon.domain.explain import describe_all
from maxathlon.domain.knowledge import search
from maxathlon.domain.readiness import PainQuality, Symptom
from maxathlon.domain.strength.interference import Priority
from maxathlon.services import coaching, insights, matching, plan, strength, sync
from maxathlon.services.profile import (
    BODY_AREAS_FORM,
    SCREENING_QUESTIONS,
    WEEKDAYS,
    DayForm,
    ProfileForm,
    age,
    classification,
    coaching_flags,
    latest_profile,
    save_profile,
)
from maxathlon.web.app import NotLoggedIn, UserId, redirect, render

router = APIRouter()
MAX_UPLOAD = 20 * 1024 * 1024


def _parse_enum[EnumT: Enum](enum_cls: type[EnumT], value: str, default: EnumT) -> EnumT:
    try:
        return enum_cls(value)
    except ValueError:
        return default


def load_user(s: Session, user_id: int) -> User:
    user = s.get(User, user_id)
    if user is None:  # account deleted while the session cookie was still valid
        raise NotLoggedIn
    return user


def page(request: Request, name: str, user: User, **ctx: Any) -> Response:
    """Render a page for the logged-in athlete (flash messages handled by render)."""
    ctx.pop("msg", None)  # messages arrive via the flash cookie, never via the URL
    return render(request, name, {"user": user, "today": sync.now_local_date(user), **ctx})


def back(url: str, msg: str = "") -> Response:
    """Redirect to a same-site path with an optional one-time message."""
    return redirect(url, msg)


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
        if p is None:
            return RedirectResponse("/plan/choose", status_code=303)
        plan.ensure_weeks(s, user, p, today)
        view = coaching.today_view(s, user, today)
        recent = coaching.recent_results(s, user, today)
        form = latest_profile(s, user.id)
        flags = coaching_flags(form) if form else []
        if note := coaching.cycle_note(s, user, today):
            flags.append(note)
        from maxathlon.services import profile_sources, return_plan

        active_return = return_plan.active_return_plan(s, user.id)
        return_stage = (
            return_plan.stages(active_return)[active_return.stage - 1] if active_return else None
        )
        stop_codes = {
            "SAFETY_SYSTEMIC_ILLNESS",
            "SAFETY_SHARP_PAIN",
            "SAFETY_SUSPECTED_BONE_STRESS",
            "SAFETY_SEVERE_PAIN",
            "ILLNESS_MILD_EASY_ONLY",
            "PAIN_MODIFY_AFFECTED_AREA",
        }
        offer_return = active_return is None and bool(set(view.readiness.reason_codes) & stop_codes)
        new_values = len(profile_sources.pending(s, user.id))
        from maxathlon.services import testing

        tests = testing.suggestions(s, user, today)
        pending = [(r, coaching.explain_recommendation(r)) for r in view.pending]
        return page(
            request,
            "dashboard.html",
            user,
            v=view,
            has_plan=p is not None,
            pending=pending,
            recent=recent,
            flags=flags,
            tests=tests,
            active_return=active_return,
            return_stage=return_stage,
            offer_return=offer_return,
            new_values=new_values,
            body_areas=BODY_AREAS_FORM,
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
            screening_questions=SCREENING_QUESTIONS,
            body_areas=BODY_AREAS_FORM,
        )


EQUIPMENT_FIELDS = (
    "garmin_watch",
    "hr_strap",
    "power_meter",
    "indoor_trainer",
    "treadmill",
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
        text = get(key).replace(",", ".")
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    def whole(key: str) -> int:
        value = num(key)
        return int(value) if value is not None else 0

    def choice(key: str, allowed: tuple[str, ...], default: str) -> str:
        value = get(key, default)
        return value if value in allowed else default  # only known values are stored

    def picked(key: str, allowed: Any) -> list[str]:
        return [str(x) for x in raw.getlist(key) if str(x) in allowed]

    event_date: date | None = None
    if raw_event := get("event_date"):
        try:
            event_date = date.fromisoformat(raw_event)
        except ValueError:
            return back("/onboarding", "Invalid event date.")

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
        swim_level=_parse_enum(Level, get("swim_level", "beginner"), Level.BEGINNER),
        bike_level=_parse_enum(Level, get("bike_level", "beginner"), Level.BEGINNER),
        run_level=_parse_enum(Level, get("run_level", "beginner"), Level.BEGINNER),
        strength_experience=_parse_enum(
            StrengthExperience, get("strength_experience", "novice"), StrengthExperience.NOVICE
        ),
        can_swim_continuously=bool(raw.get("can_swim_continuously")),
        goal_type=_parse_enum(
            GoalType, get("goal_type", "general_fitness"), GoalType.GENERAL_FITNESS
        ),
        goal_outcome=get("goal_outcome", "finish"),
        event_name=get("event_name"),
        event_date=event_date,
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
        rest_days=[
            int(str(x))
            for x in raw.getlist("rest_days")
            if str(x).isdigit() and 0 <= int(str(x)) <= 6
        ],
        equipment=[str(x) for x in raw.getlist("equipment") if x in EQUIPMENT_FIELDS],
        priority=_parse_enum(
            Priority, get("priority", "endurance_first"), Priority.ENDURANCE_FIRST
        ),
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
        # personal / health / lifestyle / nutrition / preferences
        sex=choice("sex", ("female", "male", "other", "prefer_not"), "prefer_not"),
        resting_hr_bpm=num("resting_hr_bpm"),
        screening=picked("screening", SCREENING_QUESTIONS),
        medical_clearance=bool(raw.get("medical_clearance")),
        hr_medication=bool(raw.get("hr_medication")),
        current_pain_areas=picked("current_pain_areas", BODY_AREAS_FORM),
        injury_history_areas=picked("injury_history_areas", BODY_AREAS_FORM),
        sleep_hours=num("sleep_hours"),
        work_type=choice("work_type", ("desk", "standing", "physical", "shift"), "desk"),
        life_stress=min(5, max(1, whole("life_stress") or 2)),
        travel=choice("travel", ("rarely", "monthly", "weekly"), "rarely"),
        diet=choice("diet", ("omnivore", "vegetarian", "vegan", "other"), "omnivore"),
        allergies=get("allergies")[:300],
        gi_sensitive=bool(raw.get("gi_sensitive")),
        caffeine=choice("caffeine", ("none", "some", "daily"), "some"),
        practised_carbs_g_per_h=min(120, whole("practised_carbs_g_per_h")),
        salty_sweater=bool(raw.get("salty_sweater")),
        body_goal=choice("body_goal", ("maintain", "gain_muscle", "reduce"), "maintain"),
        cycle_tracking=bool(raw.get("cycle_tracking")),
        cycle_regular=choice("cycle_regular", ("yes", "no", "not_applicable"), "not_applicable"),
        years_swim=num("years_swim") or 0,
        years_bike=num("years_bike") or 0,
        years_run=num("years_run") or 0,
        years_strength=num("years_strength") or 0,
        past_races=get("past_races")[:500],
        swim_continuous_m=whole("swim_continuous_m"),
        open_water_experience=bool(raw.get("open_water_experience")),
        run_weekly_km=num("run_weekly_km") or 0,
        squat_5rm_kg=num("squat_5rm_kg"),
        deadlift_5rm_kg=num("deadlift_5rm_kg"),
        bench_5rm_kg=num("bench_5rm_kg"),
        preferred_long_days=[
            int(str(x)) for x in raw.getlist("preferred_long_days") if str(x).isdigit()
        ],
        preferred_long_day=(
            int(str(raw.getlist("preferred_long_days")[0]))
            if raw.getlist("preferred_long_days")
            and str(raw.getlist("preferred_long_days")[0]).isdigit()
            else (whole("preferred_long_day") if get("preferred_long_day") else None)
        ),
        why=get("why")[:500],
        coach_tone=choice("coach_tone", ("supportive", "direct"), "supportive"),
        detail_level=choice("detail_level", ("short", "detailed"), "short"),
        auto_update_benchmarks=bool(raw.get("auto_update_benchmarks")),
    )
    if form.timezone not in available_timezones():
        form = form.model_copy(update={"timezone": "UTC"})
    years = age(form)
    if years is not None and years < 18:
        return back("/onboarding", "Maxathlon is for adults (18+).")
    with db.session() as s:
        user = load_user(s, user_id)
        save_profile(s, user, form)
        has_plan = plan.active_plan(s, user.id) is not None
    if has_plan:
        return back("/", "Profile saved. Upcoming weeks use it; past sessions stay as they were.")
    return back("/plan/choose", "Profile saved. Now choose how you want to plan.")


# ------------------------------------------------------------------ calendar & workouts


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
        linked = (
            s.get(Activity, w.feedback["activity_id"]) if w.feedback.get("activity_id") else None
        )
        candidates = [
            a for a in matching.activities_on(s, user.id, w.local_date) if a.workout_id is None
        ]
        return page(
            request,
            "workout.html",
            user,
            w=w,
            c=content,
            why=describe_all(codes),
            steps=plan.render_targets(s, user.id, content),
            strength=plan.strength_suggestions(s, user.id, content, w.local_date)
            if content.get("strength")
            else [],
            versions=versions,
            triggers=list(Trigger),
            suggestions=suggestions,
            linked=linked,
            candidates=candidates,
            execution=w.feedback.get("execution"),
            msg=msg,
        )


@router.post("/workout/{workout_id}/adapt")
def workout_adapt(
    user_id: UserId, workout_id: int, trigger: str = Form(...), minutes: int = Form(0)
) -> Response:
    try:
        trig = Trigger(trigger)
    except ValueError:
        return back(f"/workout/{workout_id}", "Unknown adjustment reason.")
    with db.session() as s:
        user = load_user(s, user_id)
        row = coaching.propose_adaptation(s, user, workout_id, trig, minutes or None)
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
        from maxathlon.domain.cycle import SYMPTOMS as CYCLE_SYMPTOMS
        from maxathlon.services.return_plan import active_return_plan

        form = latest_profile(s, user.id)
        return page(
            request,
            "checkin.html",
            user,
            symptoms=list(Symptom),
            qualities=list(PainQuality),
            cycle_tracking=bool(form and form.cycle_tracking),
            cycle_symptoms=CYCLE_SYMPTOMS,
            return_plan=active_return_plan(s, user.id),
            body_areas=BODY_AREAS_FORM,
        )


@router.post("/checkin")
async def checkin_save(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    try:
        payload: dict[str, Any] = {
            k: int(str(raw[k]))
            for k in ("fatigue", "soreness", "sleep_quality", "stress", "motivation")
            if str(raw.get(k, "")).strip()
        }
        payload["symptoms"] = [
            str(x) for x in raw.getlist("symptoms") if x in Symptom._value2member_map_
        ]
        if str(raw.get("pain_area", "")).strip():
            quality = str(raw.get("pain_quality") or "ache")
            if quality not in PainQuality._value2member_map_:
                quality = "ache"
            payload["pains"] = [
                {
                    "area": str(raw["pain_area"])[:40],
                    "severity": int(str(raw.get("pain_severity") or "0")),
                    "quality": quality,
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
    except ValueError:
        return back("/checkin", "Check the numbers in your check-in.")
    from maxathlon.domain.cycle import SYMPTOMS as CYCLE_SYMPTOMS

    cycle_symptoms = [str(x) for x in raw.getlist("cycle_symptoms") if str(x) in CYCLE_SYMPTOMS]
    severity = str(raw.get("cycle_severity", "")).strip()
    if raw.get("period_started") or cycle_symptoms or severity:
        payload["cycle"] = {
            "period_started": bool(raw.get("period_started")),
            "symptoms": cycle_symptoms,
            "severity": int(severity) if severity.isdigit() and int(severity) <= 10 else None,
        }
    return_feedback = str(raw.get("return_feedback", ""))
    with db.session() as s:
        user = load_user(s, user_id)
        today = sync.now_local_date(user)
        coaching.save_checkin(s, user.id, today, payload)
        message = "Check-in saved; readiness updated."
        if return_feedback:
            from maxathlon.domain.return_to_training import Feedback
            from maxathlon.services import return_plan

            if return_feedback in Feedback._value2member_map_:
                progress = return_plan.record(s, user, Feedback(return_feedback), today)
                if progress:
                    message = f"{message} Return to training: {progress.message}"
    return back("/", message)


# ------------------------------------------------------------------ strength log


@router.post("/strength/log")
async def strength_log(request: Request, user_id: UserId) -> Response:
    raw = await request.form()
    key = str(raw.get("exercise", ""))
    with db.session() as s:
        known = key in strength.user_catalog(s, user_id)
    if not known:
        return back("/strength", "Choose an exercise from the list.")
    sets = []
    try:
        log_day = date.fromisoformat(str(raw.get("day") or ""))
        pain = int(str(raw.get("pain") or 0))
        for i in range(1, 7):
            reps = str(raw.get(f"reps{i}", "")).strip()
            if reps:
                load = str(raw.get(f"load{i}", "")).strip().replace(",", ".")
                rir = str(raw.get(f"rir{i}", "")).strip().replace(",", ".")
                sets.append(
                    {
                        "reps": int(reps),
                        "load_kg": float(load) if load else None,
                        "rir": float(rir) if rir else None,
                        "technique_ok": not raw.get(f"bad{i}"),
                        "pain": pain,
                    }
                )
    except ValueError:
        return back("/strength", "Check the date and numbers you entered.")
    with db.session() as s:
        s.add(
            StrengthLog(
                user_id=user_id,
                day=log_day,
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


@router.post("/nutrition/log")
def nutrition_log(
    user_id: UserId,
    kcal: str = Form(""),
    carbs_g: str = Form(""),
    protein_g: str = Form(""),
    fat_g: str = Form(""),
    action: str = Form("save"),
) -> Response:
    from sqlalchemy import delete

    from maxathlon.db import WellnessDay

    def parse_opt(raw_val: str, lo: float, hi: float, ndigits: int) -> float | None:
        text = raw_val.strip().replace(",", ".")
        if not text:
            return None
        try:
            v = float(text)
        except ValueError:
            return None
        return round(v, ndigits) if math.isfinite(v) and lo <= v <= hi else None

    with db.session() as s:
        user = load_user(s, user_id)
        form = latest_profile(s, user.id)
        if form and "eating_disorder" in form.medical_conditions:
            return back("/nutrition")
        today = sync.now_local_date(user)
        if action == "clear":
            s.execute(
                delete(WellnessDay).where(
                    WellnessDay.user_id == user.id,
                    WellnessDay.day == today,
                    WellnessDay.source == "manual",
                )
            )
            s.add(
                AuditEvent(user_id=user.id, action="nutrition.cleared", subject=today.isoformat())
            )
            return back("/nutrition", "Cleared today's manual intake.")
        k_val = parse_opt(kcal, 1, 15000, 0)
        c_val = parse_opt(carbs_g, 0, 2500, 1)
        p_val = parse_opt(protein_g, 0, 600, 1)
        f_val = parse_opt(fat_g, 0, 600, 1)
        if all(v is None for v in (k_val, c_val, p_val, f_val)):
            return back(
                "/nutrition", "Enter at least one valid number (kcal, carbs, protein or fat)."
            )
        row = s.scalars(
            select(WellnessDay).where(
                WellnessDay.user_id == user.id,
                WellnessDay.day == today,
                WellnessDay.source == "manual",
            )
        ).first()
        if row is None:
            row = WellnessDay(user_id=user.id, day=today, source="manual")
            s.add(row)
        row.kcal_consumed = k_val
        row.carbs_g = c_val
        row.protein_g = p_val
        row.fat_g = f_val
        s.add(AuditEvent(user_id=user.id, action="nutrition.logged", subject=today.isoformat()))
    return back("/nutrition", "Today's intake saved.")


@router.post("/nutrition/sweat")
def sweat_test(
    request: Request,
    user_id: UserId,
    pre: float = Form(...),
    post: float = Form(...),
    fluid: float = Form(0),
    minutes: float = Form(...),
) -> Response:
    from maxathlon.domain.nutrition import sweat_rate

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
        from maxathlon.services.races import list_races

        return page(
            request,
            "race.html",
            user,
            r=insights.race_prep(s, user, sync.now_local_date(user)),
            season=list_races(s, user.id),
            goals=list(GoalType),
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
    thinking: str = Form(""),
    base_url: str = Form(""),
    api_key: str = Form(""),
    remove_key: str = Form(""),
) -> Response:
    if remove_key:
        with db.session() as s:
            user = load_user(s, user_id)
            user.ai_key_encrypted = ""
            s.add(
                AuditEvent(
                    user_id=user.id,
                    action="settings.ai",
                    details={"provider": user.ai_provider, "removed_key": True},
                )
            )
        return back("/settings", "AI API key removed.")
    if provider != "none" and provider not in PRESETS:
        return back("/settings", "Unknown provider.")
    if provider == "custom":
        try:
            base_url = check_custom_url(base_url)
        except AIError as exc:
            return back("/settings", str(exc))
    clean_thinking = thinking if thinking in ("minimal", "low", "medium", "high") else ""
    with db.session() as s:
        user = load_user(s, user_id)
        user.ai_provider, user.ai_model, user.ai_thinking, user.ai_base_url = (
            provider,
            model.strip()[:100],
            clean_thinking,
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
def sync_now(user_id: UserId, days: int = Form(0)) -> Response:
    lookback = 30 if days == 30 else None
    with db.session() as s:
        user = load_user(s, user_id)
        if sync.recently_synced(user):
            return back("/settings", "Synced moments ago; try again in a couple of minutes.")
        result = sync.sync_user(s, user, lookback_days=lookback)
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
        msg = strength.import_sheet(s, user, text)
    return back("/settings", msg)

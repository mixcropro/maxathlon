"""Insights: progress analytics, weekly review, response profile, nutrition, race prep."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon.db import Anchor, User, WellnessDay, Workout
from maxathlon.domain import nutrition, race
from maxathlon.domain.activity import Sport
from maxathlon.domain.analytics import weekly_summaries
from maxathlon.domain.anchors import run_training_paces
from maxathlon.domain.load import daily_threshold_loads, performance_management
from maxathlon.domain.review import PlannedItem, response_profile, weekly_review
from maxathlon.domain.units import format_duration, format_pace_per_100m, format_pace_per_km
from maxathlon.services import data
from maxathlon.services.plan import current_contents
from maxathlon.services.profile import latest_profile


@dataclass(slots=True)
class Progress:
    weeks: list[dict[str, Any]] = field(default_factory=list)
    pmc: list[dict[str, Any]] = field(default_factory=list)
    anchors: list[dict[str, str]] = field(default_factory=list)
    paces: dict[str, str] = field(default_factory=dict)
    efficiency: list[dict[str, Any]] = field(default_factory=list)
    observations: list[str] = field(default_factory=list)
    compliance: str = "-"
    zones: list[dict[str, Any]] = field(default_factory=list)


def progress(s: Session, user: User, today: date) -> Progress:
    acts = data.activities(s, user.id, days=120, today=today)
    cur = data.anchors(s, user.id, today)
    out = Progress()
    for w in weekly_summaries(acts, cur.threshold())[-12:]:
        row: dict[str, Any] = {
            "week": w.week_start.isoformat(),
            "total": format_duration(w.total_duration_s),
        }
        for sport in (Sport.SWIM, Sport.BIKE, Sport.RUN, Sport.STRENGTH):
            sw = w.by_sport.get(sport)
            row[sport.value] = (
                (
                    format_duration(sw.duration_s)
                    + (
                        f" / {sw.distance_m / 1000:.0f} km"
                        if sw.distance_m and sport != Sport.STRENGTH
                        else ""
                    )
                )
                if sw
                else "-"
            )
        row["load"] = round(sum(sw.threshold_load for sw in w.by_sport.values()))
        out.weeks.append(row)
    if acts:
        daily = daily_threshold_loads(acts, cur.threshold())
        for point in performance_management(daily, today - timedelta(days=89), today)[::7]:
            out.pmc.append(
                {
                    "day": point.day.isoformat(),
                    "ctl": round(point.ctl),
                    "atl": round(point.atl),
                    "tsb": round(point.tsb),
                    "partial": point.incomplete or point.warming_up,
                }
            )
    for a in s.scalars(
        select(Anchor).where(Anchor.user_id == user.id).order_by(Anchor.measured_on)
    ):
        out.anchors.append(
            {
                "type": a.type,
                "value": _fmt_anchor(a.type, a.value),
                "date": a.measured_on.isoformat(),
                "how": f"{a.method} ({a.provenance})",
            }
        )
    if cur.vdot:
        paces = run_training_paces(cur.vdot.value)
        out.paces = {
            "Easy": f"{format_pace_per_km(paces.easy[0])} - {format_pace_per_km(paces.easy[1])}",
            "Marathon": format_pace_per_km(paces.marathon),
            "Threshold": format_pace_per_km(paces.threshold),
            "Interval": format_pace_per_km(paces.interval),
            "Repetition": format_pace_per_km(paces.repetition),
        }
    # Easy-run efficiency: speed per heart beat (higher = fitter), only runs with HR.
    for act in acts:
        if act.sport == Sport.RUN and act.avg_hr_bpm and act.speed_mps and act.duration_s >= 1800:
            out.efficiency.append(
                {
                    "day": act.local_date.isoformat(),
                    "pace": format_pace_per_km(act.speed_mps),
                    "hr": round(act.avg_hr_bpm),
                    "m_per_beat": round(act.speed_mps * 60 / act.avg_hr_bpm, 2),
                }
            )
    out.efficiency = out.efficiency[-12:]
    out.observations = [
        o.text + f" ({o.evidence}; confidence {o.confidence})"
        for o in response_profile(acts, data.wellness(s, user.id, today=today).hrv_ln_rmssd, today)
    ]
    out.zones = zones(s, user, today)
    recent = list(
        s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.local_date.between(today - timedelta(days=28), today - timedelta(days=1)),
            )
        )
    )
    if recent:
        done = sum(w.status == "completed" for w in recent)
        out.compliance = (
            f"{done}/{len(recent)} sessions ({done / len(recent):.0%}) in the last 4 weeks"
        )
    return out


def _fmt_anchor(kind: str, value: float) -> str:
    if kind == "run_threshold_speed":
        return format_pace_per_km(value)
    if kind == "css":
        return format_pace_per_100m(value)
    if kind == "ftp":
        return f"{value:.0f} W"
    if kind.endswith("lthr") or kind == "max_hr":
        return f"{value:.0f} bpm"
    return f"{value:.1f}"


def review_last_week(s: Session, user: User, today: date) -> dict[str, Any]:
    start = today - timedelta(days=today.weekday() + 7)
    week_rows = list(
        s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.local_date.between(start, start + timedelta(days=6)),
            )
        )
    )
    contents = current_contents(s, week_rows)
    planned = [
        PlannedItem(
            w.local_date,
            Sport(w.sport),
            contents.get(w.id, ({}, []))[0].get("duration_s", 0),
            w.status,
            w.key,
        )
        for w in week_rows
    ]
    r = weekly_review(
        start,
        planned,
        data.activities(s, user.id, days=21, today=today),
        data.anchors(s, user.id, today).threshold(),
    )
    return {
        "week": start.isoformat(),
        "planned": r.planned_sessions,
        "completed": r.completed_sessions,
        "compliance": f"{r.compliance_percent:.0f}%" if r.compliance_percent is not None else "-",
        "by_sport": r.by_sport,
        "highlights": r.highlights,
        "concerns": r.concerns,
        "next": r.next_focus,
    }


def logged_nutrition(s: Session, user_id: int, day: date) -> dict[str, Any] | None:
    """Merged daily kcal/macros (priority: manual > intervals > garmin > other)."""
    rows = list(
        s.scalars(
            select(WellnessDay)
            .where(WellnessDay.user_id == user_id, WellnessDay.day == day)
            .order_by(WellnessDay.id.desc())
        )
    )
    priority = {"manual": 0, "intervals": 1, "garmin": 2}
    ordered = sorted(rows, key=lambda r: (priority.get(r.source, 3), -r.id))
    kcal: int | None = None
    carbs_g: float | None = None
    protein_g: float | None = None
    fat_g: float | None = None
    used: list[str] = []
    manual: dict[str, Any] | None = None
    for row in ordered:
        took = False
        if row.source == "manual" and any(
            v is not None for v in (row.kcal_consumed, row.carbs_g, row.protein_g, row.fat_g)
        ):
            manual = {
                "kcal": round(row.kcal_consumed) if row.kcal_consumed is not None else None,
                "carbs_g": round(row.carbs_g, 1) if row.carbs_g is not None else None,
                "protein_g": round(row.protein_g, 1) if row.protein_g is not None else None,
                "fat_g": round(row.fat_g, 1) if row.fat_g is not None else None,
            }
        if kcal is None and row.kcal_consumed is not None:
            kcal = round(row.kcal_consumed)
            took = True
        if carbs_g is None and row.carbs_g is not None:
            carbs_g = round(row.carbs_g)
            took = True
        if protein_g is None and row.protein_g is not None:
            protein_g = round(row.protein_g)
            took = True
        if fat_g is None and row.fat_g is not None:
            fat_g = round(row.fat_g)
            took = True
        if took and row.source not in used:
            used.append(row.source)
    if not used:
        return None
    return {
        "kcal": kcal,
        "carbs_g": carbs_g,
        "protein_g": protein_g,
        "fat_g": fat_g,
        "source": " + ".join(used),
        "manual": manual,
    }


def nutrition_today(s: Session, user: User, today: date) -> dict[str, Any]:
    form = latest_profile(s, user.id)
    workout_rows = list(
        s.scalars(
            select(Workout).where(
                Workout.user_id == user.id,
                Workout.local_date == today,
                Workout.status != "cancelled",
            )
        )
    )
    contents = current_contents(s, workout_rows)
    workouts = [contents.get(w.id, ({}, []))[0] for w in workout_rows]
    minutes = sum(w.get("duration_s", 0) for w in workouts) / 60
    hard = sum(
        w.get("duration_s", 0) / 60
        for w in workouts
        if w.get("kind") in ("threshold", "vo2", "race_pace", "tempo")
    )
    mass = form.weight_kg if form else None
    latest_weight = s.scalars(
        select(WellnessDay.weight_kg)
        .where(WellnessDay.user_id == user.id, WellnessDay.weight_kg.is_not(None))
        .order_by(WellnessDay.day.desc())
    ).first()
    mass = mass or latest_weight
    plan = nutrition.daily_plan(
        minutes,
        hard_minutes=hard,
        body_mass_kg=mass,
        conditions=frozenset(form.medical_conditions) if form else frozenset(),
    )
    sessions = []
    for w in workouts:
        f = nutrition.session_fuel(
            w.get("duration_s", 0) / 60,
            intensity="hard" if w.get("kind") in ("threshold", "vo2", "race_pace") else "moderate",
            body_mass_kg=mass,
        )
        sessions.append(
            {
                "title": w.get("title", ""),
                "before": f.before,
                "during": f.during_text,
                "after": f.after,
                "hydration": f.hydration,
            }
        )
    personal = []
    if form:
        personal = nutrition.personal_notes(
            diet=form.diet,
            allergies=form.allergies,
            gi_sensitive=form.gi_sensitive,
            salty_sweater=form.salty_sweater,
            caffeine=form.caffeine,
            body_goal=form.body_goal,
        )
    conditions = frozenset(form.medical_conditions) if form else frozenset()
    hide_intake = "eating_disorder" in conditions
    intake = None if hide_intake else logged_nutrition(s, user.id, today)
    return {
        "personal": personal,
        "load": plan.load.value,
        "carbs": plan.carbs.text(),
        "protein": plan.protein.text(),
        "per_meal": plan.protein_per_meal.text(),
        "notes": list(plan.notes),
        "referrals": list(plan.referrals),
        "sessions": sessions,
        "mass_known": bool(mass),
        "intake": intake,
        "hide_intake": hide_intake,
        "manual_intake": None if hide_intake else (intake.get("manual") if intake else None),
    }


def race_prep(s: Session, user: User, today: date) -> dict[str, Any] | None:
    form = latest_profile(s, user.id)
    if form is None or not race.is_triathlon_goal(form.goal_type) or not form.event_date:
        return None
    distance = race.GOAL_TO_DISTANCE[form.goal_type]
    cur = data.anchors(s, user.id, today)
    level = min(
        (form.swim_level, form.bike_level, form.run_level),
        key=lambda lv: ["beginner", "intermediate", "advanced"].index(lv.value),
    )
    pacing = race.pacing_plan(
        distance,
        level,
        ftp_w=cur.ftp.value if cur.ftp else None,
        css_mps=cur.css.value if cur.css else None,
        vdot=cur.vdot.value if cur.vdot else None,
    )
    _swim_m, bike_m, run_m = race.DISTANCES_M[distance]
    bike_h = bike_m / 1000 / 30  # rough planning assumption; refine with your race-effort speed
    run_h = run_m / 1000 * 6 / 60
    fuel = nutrition.race_fuel_plan(
        bike_hours=bike_h,
        run_hours=run_h,
        body_mass_kg=form.weight_kg,
        practised_g_per_h=form.practised_carbs_g_per_h,  # what you've trained your gut for
        hot=False,
    )
    return {
        "name": form.event_name or distance.value,
        "date": form.event_date,
        "days_to_go": (form.event_date - today).days,
        "distance": distance.value,
        "pacing": pacing,
        "countdown": race.countdown(form.event_date, distance),
        "checklist": race.EQUIPMENT_CHECKLIST,
        "transitions": race.TRANSITION_TIPS,
        "contingencies": race.CONTINGENCIES,
        "fuel": fuel,
    }


def zones(s: Session, user: User, today: date) -> list[dict[str, Any]]:
    """Training zones from current benchmarks, each labelled with where it comes from."""
    from maxathlon.domain.anchors import POWER_ZONES_7, RUN_HR_ZONES_LTHR

    cur = data.anchors(s, user.id, today)
    out: list[dict[str, Any]] = []
    if cur.ftp:
        rows = [
            (label, f"{lo:.0f}-{hi:.0f} W" if hi else f"{lo:.0f}+ W")
            for label, lo, hi in POWER_ZONES_7.bounds(cur.ftp.value)
        ]
        out.append(
            {
                "name": f"Bike power (FTP {cur.ftp.value:.0f} W)",
                "rows": rows,
                "source": f"{cur.ftp.method}, {cur.ftp.measured_on}",
            }
        )
    if cur.run_lthr:
        rows = [
            (label, f"{lo:.0f}-{hi:.0f} bpm" if hi else f"{lo:.0f}+ bpm")
            for label, lo, hi in RUN_HR_ZONES_LTHR.bounds(cur.run_lthr.value)
        ]
        out.append(
            {
                "name": f"Run heart rate (threshold {cur.run_lthr.value:.0f} bpm)",
                "rows": rows,
                "source": cur.run_lthr.method,
            }
        )
    else:
        max_hr = s.scalars(
            select(Anchor)
            .where(Anchor.user_id == user.id, Anchor.type == "max_hr")
            .order_by(Anchor.id.desc())
        ).first()
        form = latest_profile(s, user.id)
        if max_hr and not (form and form.hr_medication):
            bands = (
                ("Z1 recovery", 0.50, 0.60),
                ("Z2 endurance", 0.60, 0.70),
                ("Z3 tempo", 0.70, 0.80),
                ("Z4 threshold", 0.80, 0.90),
                ("Z5 max", 0.90, 1.0),
            )
            rows = [
                (n, f"{lo * max_hr.value:.0f}-{hi * max_hr.value:.0f} bpm") for n, lo, hi in bands
            ]
            out.append(
                {
                    "name": f"Heart rate (% of max {max_hr.value:.0f} bpm)",
                    "rows": rows,
                    "source": f"{max_hr.method} ({max_hr.note or max_hr.provenance}); a threshold "
                    "test gives better zones",
                }
            )
    if cur.css:
        css_pace = 100 / cur.css.value
        bands = (
            ("Recovery", 15, 25),
            ("Endurance", 8, 15),
            ("Tempo", 3, 8),
            ("Threshold (CSS)", -2, 2),
            ("Fast", -8, -3),
        )
        rows = [
            (n, f"{_pace100(css_pace + hi)} - {_pace100(css_pace + lo)}") for n, lo, hi in bands
        ]
        out.append(
            {
                "name": f"Swim pace (CSS {_pace100(css_pace)})",
                "rows": rows,
                "source": cur.css.method,
            }
        )
    return out


def _pace100(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)  # round first, so 1:59.6 -> 2:00 (not 1:60)
    return f"{minutes}:{secs:02d}/100m"

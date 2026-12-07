"""Athlete profile: onboarding answers <-> engine model, versioned on every save."""

from datetime import date, time
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from enduranceos.db import Anchor, AuditEvent, Profile, User, utc_today
from enduranceos.domain.activity import Sport
from enduranceos.domain.anchors import (
    estimate_css,
    estimate_ftp_from_20min,
    estimate_run_anchors_from_race,
)
from enduranceos.domain.athlete import (
    AthleteProfile,
    Capacity,
    DayAvailability,
    Goal,
    GoalType,
    Level,
    Location,
    StrengthExperience,
    Window,
)
from enduranceos.domain.strength.interference import Priority

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class DayForm(BaseModel):
    morning_min: int = 0
    evening_min: int = 0
    locations: list[str] = Field(default_factory=lambda: ["outdoor", "home"])


class ProfileForm(BaseModel):
    """Everything collected at onboarding. Optional fields are fine for beginners."""

    name: str = ""
    birth_year: int | None = None
    weight_kg: float | None = None
    height_cm: float | None = None
    timezone: str = "UTC"
    units: str = "metric"
    # experience (per discipline) and goals
    swim_level: Level = Level.BEGINNER
    bike_level: Level = Level.BEGINNER
    run_level: Level = Level.BEGINNER
    strength_experience: StrengthExperience = StrengthExperience.NOVICE
    can_swim_continuously: bool = True
    goal_type: GoalType = GoalType.GENERAL_FITNESS
    goal_outcome: str = "finish"  # finish | improve | compete
    event_name: str = ""
    event_date: date | None = None
    secondary_goals: str = ""
    # current training (recent, tolerated)
    swim_hours: float = 0
    bike_hours: float = 0
    run_hours: float = 0
    swim_sessions: int = 0
    bike_sessions: int = 0
    run_sessions: int = 0
    longest_ride_min: int = 0
    longest_run_min: int = 0
    # availability
    days: list[DayForm] = Field(default_factory=lambda: [DayForm() for _ in range(7)])
    rest_days: list[int] = Field(default_factory=list)
    # equipment / access
    equipment: list[str] = Field(default_factory=list)
    # strength
    priority: Priority = Priority.ENDURANCE_FIRST
    strength_sessions: int = 2
    # health (structured only drives logic; free text is stored but not interpreted)
    limitations: str = ""
    medical_conditions: list[str] = Field(default_factory=list)
    # optional anchors
    ftp_w: float | None = None
    ftp_20min_w: float | None = None
    lthr_bpm: float | None = None
    max_hr_bpm: float | None = None
    race_distance_km: float | None = None
    race_time: str = ""  # e.g. "43:10"
    css_400: str = ""
    css_200: str = ""


def latest_profile(s: Session, user_id: int) -> ProfileForm | None:
    row = s.scalars(
        select(Profile).where(Profile.user_id == user_id).order_by(Profile.version.desc()).limit(1)
    ).first()
    return ProfileForm.model_validate(row.data) if row else None


def save_profile(s: Session, user: User, form: ProfileForm) -> int:
    last = s.scalars(
        select(Profile.version).where(Profile.user_id == user.id).order_by(Profile.version.desc())
    ).first()
    version = (last or 0) + 1
    s.add(Profile(user_id=user.id, version=version, data=form.model_dump(mode="json")))
    user.name = form.name or user.name
    user.timezone = form.timezone or "UTC"
    _save_anchors_from_form(s, user.id, form)
    s.add(AuditEvent(user_id=user.id, action="profile.saved", subject=f"profile:{version}"))
    return version


def _save_anchors_from_form(s: Session, user_id: int, f: ProfileForm) -> None:
    from enduranceos.domain.units import parse_duration

    today = utc_today()

    def add(kind: str, value: float, method: str, provenance: str, note: str = "") -> None:
        s.add(
            Anchor(
                user_id=user_id,
                type=kind,
                value=value,
                method=method,
                measured_on=today,
                provenance=provenance,
                confirmed=True,
                note=note,
            )
        )

    if f.ftp_w:
        add("ftp", f.ftp_w, "self_reported", "athlete_reported")
    elif f.ftp_20min_w:
        a = estimate_ftp_from_20min(f.ftp_20min_w, today)
        add("ftp", a.value, "estimate", "estimated", "0.95 x 20-min power")
    if f.lthr_bpm:
        add("run_lthr", f.lthr_bpm, "self_reported", "athlete_reported")
        add("bike_lthr", f.lthr_bpm * 0.95, "estimate", "estimated", "bike LTHR ~ 95% of run LTHR")
    if f.max_hr_bpm:
        add("max_hr", f.max_hr_bpm, "self_reported", "athlete_reported")
    if f.race_distance_km and f.race_time:
        try:
            vdot, thr = estimate_run_anchors_from_race(
                f.race_distance_km * 1000, parse_duration(f.race_time), today
            )
            add("vdot_estimate", vdot.value, "race", "estimated", f"{f.race_distance_km} km race")
            add("run_threshold_speed", thr.value, "race", "estimated", "Daniels VDOT 88%")
        except ValueError:
            pass
    if f.css_400 and f.css_200:
        try:
            css = estimate_css(parse_duration(f.css_400), parse_duration(f.css_200), today)
            add("css", css.value, "field_test", "calculated")
        except ValueError:
            pass


LOCATION_MAP = {loc.value: loc for loc in Location}


def to_athlete(user_id: int, f: ProfileForm) -> AthleteProfile:
    availability = []
    for i, d in enumerate(f.days[:7]):
        locs = frozenset(LOCATION_MAP[x] for x in d.locations if x in LOCATION_MAP) or frozenset(
            {Location.OUTDOOR, Location.HOME}
        )
        windows = []
        if d.morning_min > 0:
            windows.append(Window(time(6, 0), d.morning_min, locs))
        if d.evening_min > 0:
            windows.append(Window(time(18, 0), d.evening_min, locs))
        availability.append(DayAvailability(i, tuple(windows)))
    masters = bool(f.birth_year and utc_today().year - f.birth_year >= 50)
    return AthleteProfile(
        athlete_id=str(user_id),
        timezone=f.timezone,
        levels={Sport.SWIM: f.swim_level, Sport.BIKE: f.bike_level, Sport.RUN: f.run_level},
        strength_experience=f.strength_experience,
        goal=Goal(f.goal_type, f.event_date, "A", f.event_name),
        availability=tuple(availability),
        capacity=Capacity(
            weekly_hours={
                Sport.SWIM: f.swim_hours,
                Sport.BIKE: f.bike_hours,
                Sport.RUN: f.run_hours,
            },
            longest_recent_s={
                k: v * 60
                for k, v in ((Sport.BIKE, f.longest_ride_min), (Sport.RUN, f.longest_run_min))
                if v
            },
            sessions_per_week={
                k: v
                for k, v in (
                    (Sport.SWIM, f.swim_sessions),
                    (Sport.BIKE, f.bike_sessions),
                    (Sport.RUN, f.run_sessions),
                )
                if v
            },
        ),
        equipment=frozenset(f.equipment),
        priority=f.priority,
        preferred_rest_days=frozenset(f.rest_days),
        strength_sessions_per_week=f.strength_sessions,
        masters=masters,
    )


def classification(f: ProfileForm) -> dict[str, Any]:
    """Transparent per-discipline classification shown to the athlete."""
    return {
        "swim": f.swim_level.value
        + ("" if f.can_swim_continuously else " (building continuous swimming)"),
        "bike": f.bike_level.value,
        "run": f.run_level.value,
        "strength": f.strength_experience.value,
        "goal": f"{f.goal_outcome} - {f.goal_type.value.replace('_', ' ')}",
        "weekly_hours_now": round(f.swim_hours + f.bike_hours + f.run_hours, 1),
    }

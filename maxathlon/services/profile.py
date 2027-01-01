"""Athlete profile: onboarding answers <-> engine model, versioned on every save."""

from datetime import date, time
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon.db import Anchor, AuditEvent, Profile, User, utc_today
from maxathlon.domain.activity import Sport
from maxathlon.domain.anchors import (
    estimate_css,
    estimate_ftp_from_20min,
    estimate_run_anchors_from_race,
)
from maxathlon.domain.athlete import (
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
from maxathlon.domain.strength.interference import Priority

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class DayForm(BaseModel):
    morning_min: int = 0
    evening_min: int = 0
    locations: list[str] = Field(default_factory=lambda: ["outdoor", "home"])


class ProfileForm(BaseModel):
    """Everything collected at onboarding. Optional fields are fine for beginners."""

    # --- about you
    name: str = ""
    birth_year: int | None = None
    sex: str = (
        "prefer_not"  # female | male | other | prefer_not (context only; plans aren't sex-based)
    )
    weight_kg: float | None = None
    height_cm: float | None = None
    resting_hr_bpm: float | None = None
    timezone: str = "UTC"
    units: str = "metric"
    # --- health screening (pre-exercise questions; any "yes" = doctor check before hard training)
    screening: list[str] = Field(default_factory=list)
    medical_clearance: bool = False  # a clinician has cleared me for hard training
    hr_medication: bool = False  # e.g. beta-blockers: heart-rate targets become unreliable
    current_pain_areas: list[str] = Field(default_factory=list)  # e.g. ["knee", "ankle_achilles"]
    injury_history_areas: list[str] = Field(default_factory=list)
    # --- lifestyle / recovery
    sleep_hours: float | None = None
    work_type: str = "desk"  # desk | standing | physical | shift
    life_stress: int = 2  # 1 low .. 5 very high
    travel: str = "rarely"  # rarely | monthly | weekly
    # --- nutrition
    diet: str = "omnivore"  # omnivore | vegetarian | vegan | other
    allergies: str = ""
    gi_sensitive: bool = False
    caffeine: str = "some"  # none | some | daily
    practised_carbs_g_per_h: int = 30
    salty_sweater: bool = False
    body_goal: str = "maintain"  # maintain | gain_muscle | reduce
    # --- cycle health (optional, only if it applies to you)
    cycle_tracking: bool = False
    cycle_regular: str = "not_applicable"  # yes | no | not_applicable
    # --- experience history
    years_swim: float = 0
    years_bike: float = 0
    years_run: float = 0
    years_strength: float = 0
    past_races: str = ""
    swim_continuous_m: int = 0
    open_water_experience: bool = False
    run_weekly_km: float = 0
    # --- strength numbers (optional; best recent sets you're confident in)
    squat_5rm_kg: float | None = None
    deadlift_5rm_kg: float | None = None
    bench_5rm_kg: float | None = None
    # --- preferences and coaching style
    preferred_long_day: int | None = 5
    preferred_long_days: list[int] = Field(default_factory=lambda: [5, 6])
    why: str = ""  # what drives you (used by the coach to keep you motivated)
    # Apply benchmark changes found in Garmin/Intervals/your rides automatically.
    auto_update_benchmarks: bool = False
    coach_tone: str = "supportive"  # supportive | direct
    detail_level: str = "short"  # short | detailed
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


SCREENING_QUESTIONS = {
    "heart_condition": "A doctor has said I have a heart condition or high blood pressure.",
    "chest_pain": "I get chest pain or pressure at rest, in daily life or during exercise.",
    "dizziness": "I've lost balance from dizziness or lost consciousness in the last 12 months.",
    "chronic_condition": "I have another chronic condition (e.g. diabetes, lung, kidney disease) "
    "that isn't well controlled.",
    "medication_chronic": "I take medication for a chronic medical condition.",
    "bone_joint": "I have a bone, joint or soft-tissue problem that gets worse with activity.",
    "pregnancy": "I'm pregnant or gave birth in the last 6 months.",
    "told_supervised": "A doctor has told me to only exercise under medical supervision.",
}
BODY_AREAS_FORM = (
    "knee",
    "hip",
    "lower_back",
    "hamstring",
    "calf",
    "ankle_achilles",
    "foot",
    "shin",
    "shoulder",
    "elbow",
    "wrist",
    "neck",
)


def age(f: ProfileForm, today: date | None = None) -> int | None:
    return (today or utc_today()).year - f.birth_year if f.birth_year else None


def needs_clearance(f: ProfileForm) -> bool:
    """Any screening 'yes' -> recommend a doctor's check before high-intensity training."""
    return bool(f.screening) and not f.medical_clearance


def estimated_max_hr(f: ProfileForm) -> float | None:
    """Tanaka et al. (2001): 208 - 0.7 x age. Population estimate with wide individual error."""
    years = age(f)
    return 208 - 0.7 * years if years else None


def coaching_flags(f: ProfileForm) -> list[str]:
    """What the coaching team needs you to know from your profile (shown on the dashboard)."""
    flags = []
    if needs_clearance(f):
        flags.append(
            "Your health screening suggests a check with your doctor before hard training. "
            "Until you confirm clearance in your profile, the plan uses easy/steady sessions only."
        )
    if f.current_pain_areas:
        flags.append(
            "You reported current pain ("
            + ", ".join(a.replace("_", " ") for a in f.current_pain_areas)
            + "). Training avoids loading it; get it assessed if it persists beyond 1-2 weeks."
        )
    if f.hr_medication:
        flags.append(
            "Your medication can change heart rate, so heart-rate targets aren't used; "
            "power, pace and perceived effort are used instead."
        )
    if f.cycle_regular == "no":
        flags.append(
            "Irregular or missing periods can be a sign of under-fuelling (REDs). Please "
            "discuss it with a sports doctor or dietitian; don't reduce food to train more."
        )
    if f.body_goal == "reduce":
        flags.append(
            "Body-composition change is best done in lighter training phases with a "
            "registered dietitian; the app never prescribes calorie deficits on hard days."
        )
    return flags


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
    from maxathlon.domain.units import parse_duration

    today = utc_today()

    def add(kind: str, value: float, method: str, provenance: str, note: str = "") -> None:
        latest = s.scalars(
            select(Anchor)
            .where(Anchor.user_id == user_id, Anchor.type == kind)
            .order_by(Anchor.id.desc())
        ).first()
        if latest is not None and abs(latest.value - value) < 1e-6 and latest.method == method:
            return  # unchanged: keep the original date/provenance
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
    elif (estimate := estimated_max_hr(f)) is not None:
        add(
            "max_hr",
            estimate,
            "estimate",
            "estimated",
            "208 - 0.7 x age (Tanaka); individual error is large",
        )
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
    years = age(f)
    masters = bool(years and years >= 50)
    return AthleteProfile(
        athlete_id=str(user_id),
        timezone=f.timezone,
        levels={
            Sport.SWIM: f.swim_level if f.can_swim_continuously else Level.BEGINNER,
            Sport.BIKE: f.bike_level,
            Sport.RUN: f.run_level,
        },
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
        intensity_cleared=not needs_clearance(f),
        restricted_areas=frozenset(f.current_pain_areas),
        injury_history_areas=frozenset(f.injury_history_areas),
        preferred_long_day=f.preferred_long_day,
        conservative_progression=(
            (f.sleep_hours is not None and f.sleep_hours < 7)
            or f.life_stress >= 4
            or f.work_type == "shift"
        ),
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

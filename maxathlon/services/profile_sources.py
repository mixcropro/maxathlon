"""Fill and update your profile from your data: Garmin, Intervals.icu and your history.

Everything found becomes a *suggestion* (current -> new, with its source). You choose what
to apply; optionally, benchmark changes (FTP, threshold HR/pace, CSS, max HR) are applied
automatically after each check so your zones keep up as you get fitter.

Rules:
- Values you entered stay until you accept a suggestion.
- An FTP estimated from training files (0.95 x best 20 min) is only suggested when it is
  *higher* than your current FTP: ordinary rides aren't maximal efforts, so a lower value
  doesn't mean you lost fitness.
- TrainingPeaks has no API for personal use; its data normally comes from Garmin anyway.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon import security
from maxathlon.db import Activity, Anchor, AuditEvent, ProfileSuggestion, User
from maxathlon.domain.activity import Sport
from maxathlon.domain.anchors import AnchorType, speed_at_vdot_fraction, vdot_from_race
from maxathlon.domain.load import mean_max
from maxathlon.domain.units import format_pace_per_100m, format_pace_per_km
from maxathlon.integrations import garmin, intervals
from maxathlon.integrations.files import ImportRejected, parse_fit
from maxathlon.services import data
from maxathlon.services.profile import ProfileForm, latest_profile, save_profile

WEEKDAY_INDEX = {
    d: i
    for i, d in enumerate(
        ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
    )
}
ANCHOR_FIELDS = {
    "anchor:ftp",
    "anchor:run_lthr",
    "anchor:bike_lthr",
    "anchor:max_hr",
    "anchor:run_threshold_speed",
    "anchor:css",
}
LABELS = {
    "birth_year": "Birth year",
    "sex": "Sex",
    "height_cm": "Height",
    "weight_kg": "Weight",
    "resting_hr_bpm": "Resting HR",
    "timezone": "Time zone",
    "preferred_long_day": "Long-session day",
    "rest_days": "Rest days",
    "swim_hours": "Swim h/week",
    "bike_hours": "Bike h/week",
    "run_hours": "Run h/week",
    "swim_sessions": "Swims/week",
    "bike_sessions": "Rides/week",
    "run_sessions": "Runs/week",
    "longest_ride_min": "Longest ride",
    "longest_run_min": "Longest run",
    "run_weekly_km": "Run km/week",
    "anchor:ftp": "FTP",
    "anchor:run_lthr": "Run threshold HR",
    "anchor:bike_lthr": "Bike threshold HR",
    "anchor:max_hr": "Max HR",
    "anchor:run_threshold_speed": "Run threshold pace",
    "anchor:css": "Swim CSS",
}


@dataclass(frozen=True, slots=True)
class Found:
    field: str
    value: Any
    display: str
    source: str
    note: str = ""


# ------------------------------------------------------------------ gather


def from_garmin(client: garmin.GarminClient, today: date) -> list[Found]:
    out: list[Found] = []
    settings = client.settings()
    if tz := settings.get("timeZone"):
        out.append(Found("timezone", tz, tz, "Garmin"))
    if long_days := [
        WEEKDAY_INDEX[d]
        for d in settings.get("preferredLongTrainingDays") or []
        if d in WEEKDAY_INDEX
    ]:
        out.append(
            Found(
                "preferred_long_day",
                long_days[0],
                ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[long_days[0]],
                "Garmin",
            )
        )
    available = {
        WEEKDAY_INDEX[d] for d in settings.get("availableTrainingDays") or [] if d in WEEKDAY_INDEX
    }
    if available and len(available) < 7:
        rest = sorted(set(range(7)) - available)
        out.append(
            Found(
                "rest_days",
                rest,
                ", ".join(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[d] for d in rest),
                "Garmin",
            )
        )
    for zone in client.heart_rate_zones():
        sport = str(zone.get("sport") or "DEFAULT").upper()
        lthr, max_hr, rest_hr = (
            zone.get(k)
            for k in ("lactateThresholdHeartRateUsed", "maxHeartRateUsed", "restingHeartRateUsed")
        )
        if isinstance(lthr, int) and 100 <= lthr <= 210:
            field = "anchor:bike_lthr" if "CYCL" in sport else "anchor:run_lthr"
            out.append(Found(field, float(lthr), f"{lthr} bpm", "Garmin", f"{sport.lower()} zones"))
        if isinstance(max_hr, int) and 120 <= max_hr <= 230:
            out.append(Found("anchor:max_hr", float(max_hr), f"{max_hr} bpm", "Garmin"))
        if isinstance(rest_hr, int) and 30 <= rest_hr <= 100:
            out.append(Found("resting_hr_bpm", float(rest_hr), f"{rest_hr} bpm", "Garmin"))
    weights = client.weights(today - timedelta(days=30), today).get("dailyWeightSummaries") or []
    latest = next((w.get("latestWeight") for w in reversed(weights) if w.get("latestWeight")), None)
    kg = (latest or {}).get("weight") if isinstance(latest, dict) else None
    if isinstance(kg, (int, float)) and 30 <= kg <= 250:
        out.append(Found("weight_kg", round(float(kg), 1), f"{kg:.1f} kg", "Garmin"))
    return out


def from_intervals(athlete: dict[str, Any]) -> list[Found]:
    out: list[Found] = []
    sex = {"M": "male", "F": "female"}.get(str(athlete.get("sex") or "").upper()[:1])
    if sex:
        out.append(Found("sex", sex, sex, "Intervals.icu"))
    dob = str(athlete.get("icu_date_of_birth") or "")
    if len(dob) >= 4 and dob[:4].isdigit():
        out.append(Found("birth_year", int(dob[:4]), dob[:4], "Intervals.icu"))
    height = athlete.get("height")
    if isinstance(height, (int, float)) and height > 0:
        cm = height * 30.48 if athlete.get("height_units") == "FEET" else height
        cm = cm * 100 if cm < 3 else cm  # some accounts store metres
        if 120 <= cm <= 230:
            out.append(Found("height_cm", round(cm), f"{cm:.0f} cm", "Intervals.icu"))
    weight = athlete.get("icu_weight") or athlete.get("weight")
    if isinstance(weight, (int, float)) and 30 <= weight <= 250:
        out.append(Found("weight_kg", round(float(weight), 1), f"{weight:.1f} kg", "Intervals.icu"))
    if isinstance(rest := athlete.get("icu_resting_hr"), int) and 30 <= rest <= 100:
        out.append(Found("resting_hr_bpm", float(rest), f"{rest} bpm", "Intervals.icu"))
    for ss in athlete.get("sportSettings") or []:
        types = set(ss.get("types") or [])
        pace = ss.get("threshold_pace")  # m/s
        if types & {"Ride", "VirtualRide"}:
            if isinstance(ftp := ss.get("ftp"), int) and 50 <= ftp <= 600:
                out.append(Found("anchor:ftp", float(ftp), f"{ftp} W", "Intervals.icu"))
            if isinstance(lthr := ss.get("lthr"), int) and 100 <= lthr <= 210:
                out.append(Found("anchor:bike_lthr", float(lthr), f"{lthr} bpm", "Intervals.icu"))
        if types & {"Run", "VirtualRun", "TrailRun"}:
            if isinstance(lthr := ss.get("lthr"), int) and 100 <= lthr <= 210:
                out.append(Found("anchor:run_lthr", float(lthr), f"{lthr} bpm", "Intervals.icu"))
            if isinstance(pace, (int, float)) and 2.0 <= pace <= 7.0:
                out.append(
                    Found(
                        "anchor:run_threshold_speed",
                        float(pace),
                        format_pace_per_km(pace),
                        "Intervals.icu",
                    )
                )
        if (
            types & {"Swim", "OpenWaterSwim"}
            and isinstance(pace, (int, float))
            and 0.5 <= pace <= 2.5
        ):
            out.append(
                Found("anchor:css", float(pace), format_pace_per_100m(pace), "Intervals.icu")
            )
        if isinstance(mhr := ss.get("max_hr"), int) and 120 <= mhr <= 230:
            out.append(Found("anchor:max_hr", float(mhr), f"{mhr} bpm", "Intervals.icu"))
    return out


def from_history(s: Session, user: User, today: date) -> list[Found]:
    """Current training from the last 6 weeks of synced activities, and race results."""
    acts = data.activities(s, user.id, days=42, today=today)
    out: list[Found] = []
    if len(acts) >= 4:
        for sport, hours_f, sessions_f in (
            (Sport.SWIM, "swim_hours", "swim_sessions"),
            (Sport.BIKE, "bike_hours", "bike_sessions"),
            (Sport.RUN, "run_hours", "run_sessions"),
        ):
            mine = [a for a in acts if a.sport == sport]
            hours = round(sum(a.duration_s for a in mine) / 3600 / 6, 1)
            per_week = round(len(mine) / 6)
            out.append(Found(hours_f, hours, f"{hours} h", "Your activities (6 weeks)"))
            out.append(Found(sessions_f, per_week, str(per_week), "Your activities (6 weeks)"))
        rides = [a.duration_s for a in acts if a.sport == Sport.BIKE]
        runs = [a for a in acts if a.sport == Sport.RUN]
        if rides:
            out.append(
                Found(
                    "longest_ride_min",
                    round(max(rides) / 60),
                    f"{max(rides) / 60:.0f} min",
                    "Your activities",
                )
            )
        if runs:
            longest = max(a.duration_s for a in runs)
            km = round(sum(a.distance_m or 0 for a in runs) / 1000 / 6, 1)
            out.append(
                Found(
                    "longest_run_min",
                    round(longest / 60),
                    f"{longest / 60:.0f} min",
                    "Your activities",
                )
            )
            out.append(Found("run_weekly_km", km, f"{km} km", "Your activities (6 weeks)"))
    races = s.scalars(
        select(Activity).where(
            Activity.user_id == user.id,
            Activity.sport == "run",
            Activity.local_date >= today - timedelta(days=120),
        )
    )
    best: tuple[float, float, date] | None = None  # (vdot, distance_m, day)
    for r in races:
        if (r.extra or {}).get("event_type") != "race" or not r.distance_m:
            continue
        try:
            vdot = vdot_from_race(r.distance_m, r.duration_s)
        except ValueError:
            continue
        if best is None or vdot > best[0]:
            best = (vdot, r.distance_m, r.local_date)
    if best:
        speed = speed_at_vdot_fraction(best[0], 0.88)
        out.append(
            Found(
                "anchor:run_threshold_speed",
                speed,
                format_pace_per_km(speed),
                "Your race",
                f"{best[1] / 1000:.1f} km race on {best[2]}",
            )
        )
    return out


def ftp_from_rides(
    s: Session, user: User, client: garmin.GarminClient, today: date, max_files: int = 6
) -> Found | None:
    """0.95 x best 20-minute power from recent hard rides' FIT files (estimate)."""
    rides = list(
        s.scalars(
            select(Activity)
            .where(
                Activity.user_id == user.id,
                Activity.source == "garmin",
                Activity.sport == "bike",
                Activity.local_date >= today - timedelta(days=42),
                Activity.normalized_power_w.is_not(None),
                Activity.duration_s >= 1500,
            )
            .order_by(Activity.normalized_power_w.desc())
            .limit(max_files)
        )
    )
    best = 0.0
    for ride in rides:
        fit = client.activity_fit(ride.external_id)
        if fit is None:
            continue
        try:
            parsed = parse_fit(fit, user.timezone)
        except ImportRejected:
            continue
        best = max(best, mean_max(list(parsed.streams.power_w), 1200) or 0.0)
    if best < 80:
        return None
    ftp = round(0.95 * best)
    return Found(
        "anchor:ftp",
        float(ftp),
        f"{ftp} W",
        "Your rides (best 20 min x 0.95)",
        "estimate from training; only suggested when it's an improvement",
    )


# ------------------------------------------------------------------ suggestions


def _current(s: Session, user: User, form: ProfileForm | None, field: str) -> Any:
    if field.startswith("anchor:"):
        row = s.scalars(
            select(Anchor)
            .where(Anchor.user_id == user.id, Anchor.type == field[7:])
            .order_by(Anchor.measured_on.desc(), Anchor.id.desc())
        ).first()
        return row.value if row else None
    return getattr(form, field) if form else None


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(0.5, abs(b) * 0.005)
    return bool(a == b)


def refresh(
    s: Session, user: User, today: date, *, include_files: bool = False
) -> list[ProfileSuggestion]:
    """Gather from all connected sources and store new suggestions (one per field)."""
    form = latest_profile(s, user.id)
    found: list[Found] = from_history(s, user, today)
    errors: list[str] = []
    if key := security.decrypt(user.intervals_key_encrypted):
        client = intervals.IntervalsClient(key)
        try:
            found += from_intervals(client.athlete())
        except intervals.ProviderError as exc:
            errors.append(str(exc))
        finally:
            client.close()
    if key := security.decrypt(user.garmin_key_encrypted):
        cached = None
        token_raw = security.decrypt(user.garmin_token_encrypted)
        if token_raw and "|" in token_raw:
            value, exp = token_raw.rsplit("|", 1)
            try:
                cached = garmin.Token(value, float(exp))
            except ValueError:
                cached = None
        gclient = garmin.GarminClient(key, cached_token=cached)
        try:
            found += from_garmin(gclient, today)
            if include_files and (ftp := ftp_from_rides(s, user, gclient, today)):
                current = _current(s, user, form, "anchor:ftp")
                if current is None or ftp.value > current:
                    found.append(ftp)
        except garmin.GarminError as exc:
            errors.append(str(exc))
        finally:
            if gclient.token:
                user.garmin_token_encrypted = security.encrypt(
                    f"{gclient.token.value}|{gclient.token.expires_at}"
                )
            gclient.close()
    created = []
    for f in found:
        current = _current(s, user, form, f.field)
        if current is not None and _same(f.value, current):
            continue
        for old in s.scalars(
            select(ProfileSuggestion).where(
                ProfileSuggestion.user_id == user.id,
                ProfileSuggestion.field == f.field,
                ProfileSuggestion.status == "pending",
            )
        ):
            old.status = "replaced"
        row = ProfileSuggestion(
            user_id=user.id,
            field=f.field,
            value={"value": f.value, "display": f.display},
            source=f.source,
            note=f.note[:200],
        )
        s.add(row)
        created.append(row)
    s.flush()
    if form and form.auto_update_benchmarks:
        apply(s, user, [r.id for r in created if r.field in ANCHOR_FIELDS], today, actor="auto")
    for e in errors:
        s.add(
            AuditEvent(user_id=user.id, action="profile_sources.error", details={"error": e[:200]})
        )
    return created


def pending(s: Session, user_id: int) -> list[ProfileSuggestion]:
    return list(
        s.scalars(
            select(ProfileSuggestion)
            .where(ProfileSuggestion.user_id == user_id, ProfileSuggestion.status == "pending")
            .order_by(ProfileSuggestion.field)
        )
    )


def apply(s: Session, user: User, ids: list[int], today: date, actor: str = "athlete") -> int:
    """Apply chosen suggestions: profile fields -> new profile version; benchmarks -> anchors."""
    rows = [
        r
        for r in (s.get(ProfileSuggestion, i) for i in ids)
        if r is not None and r.user_id == user.id and r.status == "pending"
    ]
    if not rows:
        return 0
    form = latest_profile(s, user.id) or ProfileForm()
    updates: dict[str, Any] = {}
    for r in rows:
        value = r.value["value"]
        if r.field in ANCHOR_FIELDS:
            kind = r.field[7:]
            if kind not in AnchorType._value2member_map_:
                continue
            estimated = "0.95" in r.source or "estimate" in r.note
            s.add(
                Anchor(
                    user_id=user.id,
                    type=kind,
                    value=float(value),
                    method="provider",
                    measured_on=today,
                    provenance="estimated" if estimated else "provider_summary",
                    confirmed=True,
                    note=f"from {r.source}"[:255],
                )
            )
        elif r.field in ProfileForm.model_fields:
            updates[r.field] = value
        r.status = "applied"
    if updates:
        save_profile(s, user, form.model_copy(update=updates))
    s.add(
        AuditEvent(
            user_id=user.id,
            action="profile_sources.applied",
            details={"fields": [r.field for r in rows], "actor": actor},
        )
    )
    return len(rows)


def dismiss(s: Session, user_id: int, ids: list[int]) -> None:
    for i in ids:
        row = s.get(ProfileSuggestion, i)
        if row is not None and row.user_id == user_id and row.status == "pending":
            row.status = "dismissed"


def label(field: str) -> str:
    return LABELS.get(field, field.replace("_", " "))


def current_display(s: Session, user: User, field: str) -> str:
    value = _current(s, user, latest_profile(s, user.id), field)
    if value in (None, "", 0, []):
        return "not set"
    if field == "anchor:run_threshold_speed":
        return format_pace_per_km(float(value))
    if field == "anchor:css":
        return format_pace_per_100m(float(value))
    return str(value)

"""Field tests: suggest when a benchmark is missing/out of date, schedule, record results.

Benchmarks (FTP, run threshold pace/HR, CSS) set every target in the plan. Tests are only
suggested when your health screening allows hard efforts.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from enduranceos.db import Anchor, AuditEvent, User, Workout
from enduranceos.domain.activity import Sport
from enduranceos.domain.anchors import css_from_tests
from enduranceos.domain.provenance import Freshness
from enduranceos.domain.schedule import SessionKind
from enduranceos.domain.units import format_pace_per_100m, format_pace_per_km, parse_duration
from enduranceos.services import data
from enduranceos.services.plan import add_workout, calendar, current_content
from enduranceos.services.profile import latest_profile, needs_clearance

TEST_MINUTES = {Sport.BIKE: 65, Sport.RUN: 55, Sport.SWIM: 36}
TEST_NAMES = {
    Sport.BIKE: "FTP test",
    Sport.RUN: "30-min run threshold test",
    Sport.SWIM: "CSS swim test",
}


@dataclass(frozen=True, slots=True)
class TestSuggestion:
    sport: Sport
    text: str


def suggestions(s: Session, user: User, today: date) -> list[TestSuggestion]:
    form = latest_profile(s, user.id)
    if form is None or needs_clearance(form):
        return []
    cur = data.anchors(s, user.id, today)
    has_power = "power_meter" in form.equipment or "indoor_trainer" in form.equipment
    checks = [
        (Sport.BIKE, cur.ftp, has_power and form.bike_level.value != "beginner"),
        (Sport.RUN, cur.run_threshold, form.run_level.value != "beginner"),
        (Sport.SWIM, cur.css, form.can_swim_continuously and "pool_access" in form.equipment),
    ]
    out = []
    for sport, anchor, eligible in checks:
        if not eligible:
            continue
        if anchor is None:
            out.append(
                TestSuggestion(
                    sport,
                    f"No {sport.value} benchmark yet: a {TEST_NAMES[sport]} "
                    "makes your targets personal.",
                )
            )
        elif anchor.freshness(today) == Freshness.STALE:
            out.append(
                TestSuggestion(
                    sport,
                    f"Your {sport.value} benchmark is {anchor.age_days(today)} days "
                    f"old: a {TEST_NAMES[sport]} keeps targets accurate.",
                )
            )
    return out


def schedule(s: Session, user: User, sport: Sport, today: date) -> tuple[Workout, list[str]]:
    """Put the test on the first day in the next week without other hard sessions."""
    hard = {"threshold", "vo2", "race_pace", "tempo", "long", "test"}
    taken = {
        w.local_date
        for w in calendar(s, user.id, today + timedelta(days=1), 7)
        if w.kind in hard and w.status != "cancelled"
    }
    day = next(
        (
            today + timedelta(days=i)
            for i in range(1, 8)
            if today + timedelta(days=i) not in taken
            and today + timedelta(days=i - 1) not in taken
            and today + timedelta(days=i + 1) not in taken
        ),
        today + timedelta(days=1),
    )
    return add_workout(
        s,
        user,
        day,
        sport,
        SessionKind.TEST,
        TEST_MINUTES[sport],
        title=TEST_NAMES[sport].capitalize(),
    )


def record_result(
    s: Session,
    user: User,
    workout: Workout,
    *,
    avg_power_w: float | None = None,
    distance_km: float | None = None,
    avg_hr_last20: float | None = None,
    swim_400: str = "",
    swim_200: str = "",
    today: date,
) -> str:
    """Turn a test result into a measured benchmark (zones update everywhere)."""
    # Date the benchmark when the result is entered (never in the future, or it'd be ignored).
    day = min(workout.local_date, today)
    sport = Sport(workout.sport)

    def save(kind: str, value: float, provenance: str, note: str) -> None:
        s.add(
            Anchor(
                user_id=user.id,
                type=kind,
                value=value,
                method="field_test",
                measured_on=day,
                provenance=provenance,
                confirmed=True,
                note=note,
            )
        )

    if sport == Sport.BIKE and avg_power_w and 50 <= avg_power_w <= 700:
        save("ftp", 0.95 * avg_power_w, "calculated", "0.95 x 20-min test power")
        result = f"FTP set to {0.95 * avg_power_w:.0f} W."
    elif sport == Sport.RUN and distance_km and 2 <= distance_km <= 15:
        speed = distance_km * 1000 / 1800
        save("run_threshold_speed", speed, "calculated", "30-min solo test average pace")
        result = f"Threshold pace set to {format_pace_per_km(speed)}."
        if avg_hr_last20 and 100 <= avg_hr_last20 <= 220:
            save("run_lthr", avg_hr_last20, "measured", "average HR of last 20 min of 30-min test")
            result += f" Threshold HR {avg_hr_last20:.0f} bpm."
    elif sport == Sport.SWIM and swim_400 and swim_200:
        try:
            css = css_from_tests(parse_duration(swim_400), parse_duration(swim_200))
        except ValueError:
            return "Check the times (e.g. 7:20 and 3:25)."
        save("css", css, "calculated", "(400 m - 200 m) test")
        result = f"CSS set to {format_pace_per_100m(css)}."
    else:
        return "Please enter the test result."
    content, _ = current_content(s, workout)
    workout.status = "completed"
    workout.feedback = {**workout.feedback, "test_result": result}
    s.add(
        AuditEvent(
            user_id=user.id,
            action="anchor.tested",
            subject=f"workout:{workout.id}",
            details={"sport": sport.value, "title": content.get("title", "")},
        )
    )
    return result + " All future targets now use it."

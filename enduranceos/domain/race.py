"""Race preparation: pacing ranges, split estimates, countdown timeline, checklists.

Pacing ranges are common coaching starting points by distance and experience, expressed
relative to the athlete's own anchors (FTP, threshold pace, CSS). They are refined with
race-pace sessions and are never presented as precise predictions.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from enduranceos.domain.anchors import race_time_for_vdot, riegel_predict
from enduranceos.domain.athlete import GoalType, Level
from enduranceos.domain.units import format_duration, format_pace_per_100m, format_pace_per_km


class Distance(StrEnum):
    SPRINT = "sprint"
    OLYMPIC = "olympic"
    HALF = "70.3"
    FULL = "full"


DISTANCES_M = {  # swim, bike, run
    Distance.SPRINT: (750, 20_000, 5_000),
    Distance.OLYMPIC: (1_500, 40_000, 10_000),
    Distance.HALF: (1_900, 90_000, 21_097),
    Distance.FULL: (3_800, 180_000, 42_195),
}
GOAL_TO_DISTANCE = {
    GoalType.SPRINT_TRI: Distance.SPRINT,
    GoalType.OLYMPIC_TRI: Distance.OLYMPIC,
    GoalType.HALF_TRI: Distance.HALF,
    GoalType.FULL_TRI: Distance.FULL,
}

# Bike intensity factor (fraction of FTP) ranges by distance and level.
BIKE_IF = {
    Distance.SPRINT: {
        Level.BEGINNER: (0.80, 0.90),
        Level.INTERMEDIATE: (0.88, 0.95),
        Level.ADVANCED: (0.92, 1.00),
    },
    Distance.OLYMPIC: {
        Level.BEGINNER: (0.75, 0.83),
        Level.INTERMEDIATE: (0.83, 0.90),
        Level.ADVANCED: (0.88, 0.95),
    },
    Distance.HALF: {
        Level.BEGINNER: (0.68, 0.75),
        Level.INTERMEDIATE: (0.74, 0.80),
        Level.ADVANCED: (0.78, 0.85),
    },
    Distance.FULL: {
        Level.BEGINNER: (0.60, 0.68),
        Level.INTERMEDIATE: (0.65, 0.72),
        Level.ADVANCED: (0.70, 0.78),
    },
}
# Off-the-bike run slowdown vs a stand-alone run of the same distance.
RUN_SLOWDOWN = {
    Distance.SPRINT: (0.02, 0.06),
    Distance.OLYMPIC: (0.03, 0.08),
    Distance.HALF: (0.05, 0.12),
    Distance.FULL: (0.08, 0.20),
}
# Seconds per 100 m slower than CSS for race swim pace (open water, wetsuit varies).
SWIM_OFFSET = {
    Distance.SPRINT: (0, 4),
    Distance.OLYMPIC: (2, 6),
    Distance.HALF: (3, 8),
    Distance.FULL: (5, 10),
}


@dataclass(frozen=True, slots=True)
class PacingPlan:
    distance: Distance
    swim: str
    bike: str
    run: str
    estimated_total: str | None
    notes: tuple[str, ...]


def pacing_plan(
    distance: Distance,
    level: Level,
    *,
    ftp_w: float | None = None,
    css_mps: float | None = None,
    vdot: float | None = None,
    bike_speed_kmh: float | None = None,  # typical race-effort speed on similar terrain
) -> PacingPlan:
    swim_m, bike_m, run_m = DISTANCES_M[distance]
    notes = [
        "Ranges are starting points; confirm them in race-pace sessions and adjust for "
        "heat, wind, hills and how you feel.",
        "Start conservatively: the first 10-15 minutes of each leg should feel easy.",
    ]
    total_s = 0.0
    known = True
    if css_mps:
        lo, hi = SWIM_OFFSET[distance]
        css_pace = 100 / css_mps
        swim = (
            f"{format_pace_per_100m(100 / (css_pace + lo))} - "
            f"{format_pace_per_100m(100 / (css_pace + hi))} (CSS + {lo}-{hi} s/100 m)"
        )
        total_s += swim_m / 100 * (css_pace + (lo + hi) / 2)
    else:
        swim = "Steady, controlled effort (RPE 5-6/10); sight every 6-8 strokes."
        known = False
    lo_if, hi_if = BIKE_IF[distance][level]
    if ftp_w:
        watts = f"{lo_if * ftp_w:.0f}-{hi_if * ftp_w:.0f} W"
        bike = f"{watts} (IF {lo_if:.2f}-{hi_if:.2f}); cap surges on climbs."
    else:
        bike = "By feel: RPE 5-7/10 depending on distance; you should be able to eat and drink."
    if bike_speed_kmh:
        total_s += bike_m / (bike_speed_kmh / 3.6)
    else:
        known = False
        notes.append("Add your typical race-effort bike speed to estimate the bike split.")
    if vdot:
        standalone = race_time_for_vdot(vdot, min(run_m, 42_195)) if run_m >= 1500 else None
        if standalone is None:
            standalone = riegel_predict(race_time_for_vdot(vdot, 5000), 5000, run_m)
        s_lo, s_hi = RUN_SLOWDOWN[distance]
        fast, slow = run_m / (standalone * (1 + s_lo)), run_m / (standalone * (1 + s_hi))
        run = f"{format_pace_per_km(fast)} - {format_pace_per_km(slow)} (start at the slower end)"
        total_s += standalone * (1 + (s_lo + s_hi) / 2)
    else:
        run = "Start easy for the first 2-3 km, then settle to a strong but sustainable effort."
        known = False
    total_s += 4 * 60 if distance in (Distance.SPRINT, Distance.OLYMPIC) else 8 * 60
    return PacingPlan(
        distance,
        swim,
        bike,
        run,
        f"~{format_duration(total_s)} (estimate)" if known else None,
        tuple(notes),
    )


@dataclass(frozen=True, slots=True)
class Milestone:
    day: date
    text: str


def countdown(race_day: date, distance: Distance) -> list[Milestone]:
    def d(days: int) -> date:
        return race_day - timedelta(days=days)

    long_course = distance in (Distance.HALF, Distance.FULL)
    items = [
        Milestone(d(56), "Book travel/accommodation; check bike service schedule."),
        Milestone(
            d(42), "Race rehearsal: full race-morning routine + race nutrition in a long session."
        ),
        Milestone(d(28), "Final open-water/wetsuit practice; check wetsuit fit."),
        Milestone(d(21 if long_course else 14), "Last big training block ends; taper begins."),
        Milestone(d(14), "Bike service (gears, brakes, tyres); no new equipment after this."),
        Milestone(d(7), "Pack using the checklist; confirm race schedule and transition rules."),
        Milestone(d(3), "Short sharp sessions only; increase carbohydrate the last 1-2 days."),
        Milestone(d(1), "Register/rack bike, check tyre pressure, early dinner, lay out kit."),
        Milestone(race_day, "Race: familiar breakfast, start easy, follow the fuelling plan."),
    ]
    return sorted(items, key=lambda m: m.day)


EQUIPMENT_CHECKLIST = (
    "Swim: wetsuit (if legal), goggles + spare, race cap, anti-chafe",
    "Bike: bike serviced, helmet, shoes, race belt/number, bottles, spare tube/CO2/levers",
    "Run: shoes with elastic laces, cap/visor, sunglasses",
    "Nutrition: race products (tested), bottles mixed, salt/electrolytes per plan",
    "Admin: ID, race licence, timing chip, transition bag, sunscreen",
)
TRANSITION_TIPS = (
    "Walk the transition route: swim-in, your rack, bike-out, bike-in, run-out.",
    "Lay out kit in the order you need it; helmet on and buckled before touching the bike.",
    "Practise 2-3 transitions in training (brick sessions).",
)
CONTINGENCIES = (
    "Hot day: start slower, use ice/cooling at aid stations, keep sodium and fluids per plan.",
    "Stomach problems: slow down, switch to water and small sips of sports drink, resume carbs "
    "gradually.",
    "Dropped bottle: use aid stations; do not try to catch up on carbs all at once.",
    "Power meter fails: ride by heart rate and RPE using your race-pace session experience.",
    "Cramp: ease off, stretch gently, continue fuelling; seek medical help if symptoms are "
    "severe or unusual.",
)


def is_triathlon_goal(goal: GoalType) -> bool:
    return goal in GOAL_TO_DISTANCE

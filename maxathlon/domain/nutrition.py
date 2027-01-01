"""Nutrition coach: daily fuelling, session fuelling, hydration, race fuelling, gut training.

Sources (see docs/research/EVIDENCE_LEDGER.md):
- ACSM / Academy of Nutrition & Dietetics / Dietitians of Canada joint position (2016):
  daily carbohydrate by training load, in-session carbohydrate by duration, recovery.
- ISSN position stand on protein (2017): 1.4-2.0 g/kg/day, ~0.25-0.4 g/kg per meal.
- IOC REDs consensus (2023): low energy availability needs clinical assessment.

Everything here is general sports-nutrition education expressed as *ranges*. It is not
medical nutrition therapy. Medical conditions route to a qualified professional.
"""

from dataclasses import dataclass, field
from enum import StrEnum


class DayLoad(StrEnum):
    REST = "rest"  # rest or light skill work
    MODERATE = "moderate"  # ~1 h/day moderate
    HIGH = "high"  # 1-3 h/day moderate-high intensity
    VERY_HIGH = "very_high"  # 4-5+ h/day


# g carbohydrate per kg body mass per day (ACSM 2016).
CARB_RANGES = {
    DayLoad.REST: (3.0, 5.0),
    DayLoad.MODERATE: (5.0, 7.0),
    DayLoad.HIGH: (6.0, 10.0),
    DayLoad.VERY_HIGH: (8.0, 12.0),
}
PROTEIN_RANGE = (1.4, 2.0)  # g/kg/day (ISSN 2017)
PROTEIN_PER_MEAL = (0.25, 0.4)  # g/kg per meal, every 3-5 h

MEDICAL_FLAGS = {
    "diabetes": "Diabetes changes carbohydrate and insulin planning; plan with your diabetes team.",
    "kidney": "Kidney conditions change protein, fluid and electrolyte advice; ask your doctor.",
    "cardiac": "Heart conditions can change fluid and sodium advice; ask your doctor.",
    "pregnancy": "Pregnancy needs individual guidance from your midwife or doctor.",
    "eating_disorder": (
        "Please work with a qualified professional; this app will not give targets that could "
        "make things worse."
    ),
    "allergy": "Check every product against your allergies before training or racing with it.",
}

REDS_WARNING_SIGNS = (
    "missed or irregular periods (if applicable)",
    "repeated bone stress injuries",
    "persistent fatigue with falling performance despite rest",
    "frequent illness",
    "ongoing intentional restriction of food intake",
)


@dataclass(frozen=True, slots=True)
class Range:
    low: float
    high: float
    unit: str

    def text(self, digits: int = 0) -> str:
        return f"{self.low:.{digits}f}-{self.high:.{digits}f} {self.unit}"


@dataclass(frozen=True, slots=True)
class DailyPlan:
    load: DayLoad
    carbs: Range  # grams (or g/kg when body mass unknown)
    protein: Range
    protein_per_meal: Range
    notes: tuple[str, ...]
    referrals: tuple[str, ...] = ()


def classify_day(training_minutes: float, hard_minutes: float = 0) -> DayLoad:
    if training_minutes >= 240:
        return DayLoad.VERY_HIGH
    if training_minutes >= 75 or hard_minutes >= 45:
        return DayLoad.HIGH
    if training_minutes >= 30:
        return DayLoad.MODERATE
    return DayLoad.REST


def daily_plan(
    training_minutes: float,
    *,
    hard_minutes: float = 0,
    body_mass_kg: float | None = None,
    conditions: frozenset[str] = frozenset(),
) -> DailyPlan:
    load = classify_day(training_minutes, hard_minutes)
    c_lo, c_hi = CARB_RANGES[load]
    p_lo, p_hi = PROTEIN_RANGE
    m_lo, m_hi = PROTEIN_PER_MEAL
    if body_mass_kg:
        carbs = Range(c_lo * body_mass_kg, c_hi * body_mass_kg, "g")
        protein = Range(p_lo * body_mass_kg, p_hi * body_mass_kg, "g")
        per_meal = Range(m_lo * body_mass_kg, m_hi * body_mass_kg, "g")
    else:
        carbs = Range(c_lo, c_hi, "g/kg")
        protein = Range(p_lo, p_hi, "g/kg")
        per_meal = Range(m_lo, m_hi, "g/kg")
    notes = [
        "Spread protein over 4-5 meals/snacks every 3-5 hours.",
        "Fat: keep at least ~20% of energy; prioritise whole foods, fruit and vegetables.",
        "Match carbohydrate to the work: more on hard/long days, less on rest days.",
    ]
    if load in (DayLoad.HIGH, DayLoad.VERY_HIGH):
        notes.append("Eat a carbohydrate-rich meal 2-4 h before the key session.")
    referrals = tuple(MEDICAL_FLAGS[c] for c in sorted(conditions) if c in MEDICAL_FLAGS)
    return DailyPlan(load, carbs, protein, per_meal, tuple(notes), referrals)


@dataclass(frozen=True, slots=True)
class SessionFuel:
    before: str
    during_carbs_g_per_h: Range | None
    during_text: str
    after: str
    hydration: str


def session_fuel(
    duration_min: float,
    *,
    intensity: str = "moderate",  # easy | moderate | hard
    hot: bool = False,
    body_mass_kg: float | None = None,
    hours_to_next_key_session: float | None = None,
    gut_trained_g_per_h: float | None = None,
) -> SessionFuel:
    """In-session carbohydrate by duration (ACSM 2016)."""
    if duration_min < 45:
        during: Range | None = None
        during_text = "Water as needed. No carbohydrate needed."
    elif duration_min < 75:
        during = Range(0, 30, "g/h")
        during_text = "Optional small amounts or a carbohydrate mouth rinse, especially if hard."
    elif duration_min < 150:
        during = Range(30, 60, "g/h")
        during_text = "30-60 g carbohydrate per hour (drink mix, gels, bars)."
    else:
        top = 90.0 if (gut_trained_g_per_h or 0) >= 75 else 60.0
        during = Range(60 if top == 90 else 45, top, "g/h")
        during_text = (
            "60-90 g/h using glucose+fructose products; only go above ~60 g/h if you have "
            "practised it (gut training)."
            if top == 90
            else "45-60 g/h; build towards higher intakes gradually with gut training."
        )
    if duration_min >= 60 and intensity != "easy":
        before = (
            f"1-4 g/kg carbohydrate 1-4 h before"
            f"{f' (~{body_mass_kg:.0f}-{4 * body_mass_kg:.0f} g)' if body_mass_kg else ''}; "
            "smaller amounts closer to the start."
        )
    else:
        before = "A normal meal or small snack beforehand is enough."
    if hours_to_next_key_session is not None and hours_to_next_key_session < 8:
        after = (
            "Fast refuel: ~1.0-1.2 g/kg carbohydrate per hour for the first 4 h, plus "
            "~0.3 g/kg protein."
        )
    else:
        after = "Normal meal with carbohydrate and ~0.3 g/kg protein within a couple of hours."
    hydration = (
        "Drink to thirst / a plan based on your sweat rate. Aim to lose less than ~2% of body "
        "mass; never gain weight during a session (over-drinking risk)."
    )
    if hot or duration_min >= 120:
        hydration += (
            " In long or hot sessions include sodium; a common starting point is 300-600 mg "
            "per hour, adjusted to your sweat losses and experience (individual needs vary "
            "widely)."
        )
    return SessionFuel(before, during, during_text, after, hydration)


@dataclass(frozen=True, slots=True)
class SweatTest:
    sweat_rate_l_per_h: float
    body_mass_change_percent: float
    advice: str


def sweat_rate(
    pre_kg: float, post_kg: float, fluid_l: float, duration_h: float, urine_l: float = 0.0
) -> SweatTest:
    """Sweat rate = (pre - post + fluid in - urine) / hours. 1 kg ~ 1 L."""
    if duration_h <= 0 or pre_kg <= 0:
        raise ValueError("duration and pre-session mass must be positive")
    rate = (pre_kg - post_kg + fluid_l - urine_l) / duration_h
    change = (post_kg - pre_kg) / pre_kg * 100
    if change > 0:
        advice = "You gained weight: you drank more than you sweated. Drink less next time."
    elif change < -2:
        advice = (
            "You lost more than 2% of body mass. Plan to drink a bit more in similar conditions."
        )
    else:
        advice = "Fluid intake matched losses reasonably well for these conditions."
    return SweatTest(round(rate, 2), round(change, 1), advice)


def gut_training_plan(current_g_per_h: float, target_g_per_h: float, weeks: int) -> list[str]:
    """Increase in-session carbohydrate stepwise in long sessions; log GI comfort (0-10)."""
    if target_g_per_h <= current_g_per_h:
        return ["You already practise your target intake; keep rehearsing it in long sessions."]
    steps = max(1, min(weeks, round((target_g_per_h - current_g_per_h) / 10)))
    inc = (target_g_per_h - current_g_per_h) / steps
    plan = [
        f"Week {i + 1}: {current_g_per_h + inc * (i + 1):.0f} g/h in your long sessions; "
        "rate gut comfort 0-10 afterwards. Hold the step if discomfort is above 3."
        for i in range(steps)
    ]
    plan.append("Use the same products you will race with; practise at race intensity too.")
    return plan


@dataclass(frozen=True, slots=True)
class RaceFuelPlan:
    timeline: tuple[str, ...]
    carbs_total_g: Range
    notes: tuple[str, ...] = field(default_factory=tuple)


def race_fuel_plan(
    *,
    bike_hours: float,
    run_hours: float,
    body_mass_kg: float | None,
    practised_g_per_h: float,
    hot: bool = False,
) -> RaceFuelPlan:
    """Race-day fuelling from what the athlete has practised (no new products on race day)."""
    total_h = bike_hours + run_hours
    target = min(90.0, max(30.0, practised_g_per_h)) if total_h >= 1.25 else 0.0
    bike_rate = target
    run_rate = max(0.0, target - 15) if total_h >= 2.5 else target * 0.7
    pre = "1-4 g/kg carbohydrate 2-4 h before the start (familiar breakfast)."
    if body_mass_kg:
        grams = f"{body_mass_kg:.0f}-{3 * body_mass_kg:.0f} g"
        pre = f"{grams} carbohydrate 2-4 h before (familiar food)."
    lines = [
        f"Race morning: {pre}",
        "15-30 min before: optional small carbohydrate snack/gel if practised.",
        "Swim: nothing.",
        f"Bike: ~{bike_rate:.0f} g carbohydrate per hour, start in the first 10-15 min, "
        "eat/drink every 15-20 min.",
        f"Run: ~{run_rate:.0f} g/h from gels/drink at aid stations; sip, don't gulp.",
        "Fluids: per your sweat-rate plan; drink to thirst in cool conditions.",
    ]
    if hot:
        lines.append("Hot day: start sodium early (from your sweat-test plan) and use ice/cooling.")
    notes = (
        "Everything on race day must have been practised in training.",
        "Caffeine (~3 mg/kg) can help some athletes; only use it if tested in training.",
    )
    carbs = Range(
        bike_rate * bike_hours + run_rate * run_hours * 0.8,
        bike_rate * bike_hours + run_rate * run_hours,
        "g",
    )
    return RaceFuelPlan(tuple(lines), carbs, notes)


def reds_check(signs: frozenset[str]) -> str | None:
    """Returns referral text when any REDs warning sign is reported. Never a diagnosis."""
    if not signs:
        return None
    return (
        "Some of what you reported can be linked to low energy availability. This app cannot "
        "assess that. Please talk to a sports doctor or sports dietitian; meanwhile, do not "
        "cut food intake to train more."
    )


def personal_notes(
    *,
    diet: str = "omnivore",
    allergies: str = "",
    gi_sensitive: bool = False,
    salty_sweater: bool = False,
    caffeine: str = "some",
    body_goal: str = "maintain",
) -> list[str]:
    """Individual considerations the nutrition coach adds to general ranges."""
    notes = []
    if diet == "vegan":
        notes.append(
            "Vegan: combine protein sources (legumes, soy, grains) and aim for the upper end of "
            "the protein range; B12 needs a reliable source; iron, calcium, iodine, omega-3 and "
            "vitamin D are worth checking with a dietitian."
        )
    elif diet == "vegetarian":
        notes.append(
            "Vegetarian: include dairy/eggs/soy/legumes in each meal for protein; "
            "iron and B12 status are worth checking with your doctor."
        )
    if allergies.strip():
        notes.append("Allergies/intolerances noted: check every sports product's ingredients.")
    if gi_sensitive:
        notes.append(
            "Sensitive stomach: build in-session carbohydrate slowly (gut training), try "
            "lower-fibre/lower-fat pre-session meals, and test products in training."
        )
    if salty_sweater:
        notes.append(
            "Salty sweater: in long or hot sessions use the upper end of your sodium plan "
            "(a sweat test can personalise it)."
        )
    if caffeine == "none":
        notes.append(
            "You don't use caffeine: don't start on race day; test it in training first "
            "if you want to use it."
        )
    if body_goal == "reduce":
        notes.append(
            "Weight goals: keep carbohydrate around hard/long sessions; small changes in "
            "easy phases only, ideally guided by a registered dietitian."
        )
    return notes

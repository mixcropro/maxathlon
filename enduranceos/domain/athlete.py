"""Athlete profile, goals, availability, and capacity used by the planner.

Classification is a transparent per-discipline feature vector, not a hidden label
(PRODUCT_AND_SCOPE section 5).
"""

from dataclasses import dataclass, field
from datetime import date, time
from enum import StrEnum

from enduranceos.domain.activity import Sport
from enduranceos.domain.strength.interference import Priority


class Level(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class StrengthExperience(StrEnum):
    NONE = "none"
    NOVICE = "novice"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class GoalType(StrEnum):
    GENERAL_FITNESS = "general_fitness"
    SPRINT_TRI = "sprint_triathlon"
    OLYMPIC_TRI = "olympic_triathlon"
    HALF_TRI = "half_triathlon"
    FULL_TRI = "full_triathlon"
    SWIM_FOCUS = "swim_improvement"
    BIKE_FOCUS = "bike_improvement"
    RUN_FOCUS = "run_improvement"
    STRENGTH_FOCUS = "strength_development"


TRIATHLON_GOALS = frozenset(
    {GoalType.SPRINT_TRI, GoalType.OLYMPIC_TRI, GoalType.HALF_TRI, GoalType.FULL_TRI}
)


class Location(StrEnum):
    HOME = "home"  # indoor trainer / home gym
    GYM = "gym"
    POOL = "pool"
    OPEN_WATER = "open_water"
    OUTDOOR = "outdoor"  # roads/trails


@dataclass(frozen=True, slots=True)
class Window:
    start: time
    minutes: int
    locations: frozenset[Location]

    def __post_init__(self) -> None:
        if self.minutes <= 0:
            raise ValueError("availability window must be positive")


@dataclass(frozen=True, slots=True)
class DayAvailability:
    weekday: int  # Monday=0 .. Sunday=6
    windows: tuple[Window, ...] = ()

    @property
    def minutes(self) -> int:
        return sum(w.minutes for w in self.windows)


@dataclass(frozen=True, slots=True)
class Goal:
    type: GoalType
    event_date: date | None = None
    priority: str = "A"  # A/B/C
    event_name: str = ""


@dataclass(frozen=True, slots=True)
class Capacity:
    """Recent tolerated training (from history or report), per sport, hours/week."""

    weekly_hours: dict[Sport, float] = field(default_factory=dict)
    longest_recent_s: dict[Sport, float] = field(default_factory=dict)  # last 30 days
    sessions_per_week: dict[Sport, int] = field(default_factory=dict)

    @property
    def total_hours(self) -> float:
        return sum(self.weekly_hours.values())


@dataclass(frozen=True, slots=True)
class AthleteProfile:
    athlete_id: str
    timezone: str
    levels: dict[Sport, Level]
    strength_experience: StrengthExperience
    goal: Goal
    availability: tuple[DayAvailability, ...]
    capacity: Capacity
    equipment: frozenset[str] = frozenset()
    priority: Priority = Priority.ENDURANCE_FIRST
    preferred_rest_days: frozenset[int] = frozenset()
    strength_sessions_per_week: int = 2
    masters: bool = False  # >= 50 years old: more conservative defaults, not exclusion
    week_starts_on: int = 0
    # From health screening: until a clinician has cleared hard training, no intensity.
    intensity_cleared: bool = True
    # Body areas with current pain/injury (normalized keys, e.g. "knee", "ankle_achilles").
    restricted_areas: frozenset[str] = frozenset()
    preferred_long_day: int | None = None  # 0=Mon .. 6=Sun
    # Short sleep, high life stress or shift work: progress more conservatively.
    conservative_progression: bool = False
    injury_history_areas: frozenset[str] = frozenset()
    # Your own strength routines as (template key, minutes), in rotation order. Empty = the
    # coach's sessions. ``strength_routine_start`` = which routine comes next this week.
    strength_routines: tuple[tuple[str, int], ...] = ()
    strength_routine_start: int = 0

    def level(self, sport: Sport) -> Level:
        return self.levels.get(sport, Level.BEGINNER)

    def day(self, weekday: int) -> DayAvailability:
        for d in self.availability:
            if d.weekday == weekday:
                return d
        return DayAvailability(weekday)

    @property
    def available_hours(self) -> float:
        return sum(d.minutes for d in self.availability) / 60.0

    @property
    def overall_level(self) -> Level:
        endurance = [self.level(s) for s in (Sport.SWIM, Sport.BIKE, Sport.RUN)]
        order = [Level.BEGINNER, Level.INTERMEDIATE, Level.ADVANCED]
        return order[round(sum(order.index(lv) for lv in endurance) / len(endurance) - 0.01)]

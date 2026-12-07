"""Shared synthetic personas (never real athlete data)."""

from datetime import date, time

from enduranceos.domain.activity import Sport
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

HOME_GYM = frozenset(
    {
        "barbell",
        "rack",
        "bench",
        "box",
        "dumbbell",
        "kettlebell",
        "band",
        "pullup_bar",
        "trap_bar",
        "indoor_trainer",
        "bike",
    }
)

H, P, OUT, G = Location.HOME, Location.POOL, Location.OUTDOOR, Location.GYM


def w(hour: int, minutes: int, *locs: Location) -> Window:
    return Window(time(hour), minutes, frozenset(locs))


def hybrid_owner_like(
    goal: GoalType = GoalType.OLYMPIC_TRI, event: date | None = None
) -> AthleteProfile:
    """Intermediate hybrid athlete: 3x full-body strength, trainer FTP plan, runs, swims."""
    return AthleteProfile(
        athlete_id="synthetic-hybrid-1",
        timezone="Europe/Zagreb",
        levels={
            Sport.SWIM: Level.INTERMEDIATE,
            Sport.BIKE: Level.INTERMEDIATE,
            Sport.RUN: Level.INTERMEDIATE,
        },
        strength_experience=StrengthExperience.INTERMEDIATE,
        goal=Goal(goal, event or date(2027, 6, 13)),
        availability=(
            DayAvailability(0, (w(6, 60, OUT, H, P), w(18, 75, H, G))),
            DayAvailability(1, (w(6, 60, OUT, H, P), w(18, 75, H, G))),
            DayAvailability(2, (w(6, 60, OUT, H, P), w(18, 75, H, G))),
            DayAvailability(3, (w(6, 60, OUT, H, P), w(18, 75, H, G))),
            DayAvailability(4, (w(18, 60, H, G),)),
            DayAvailability(5, (w(8, 180, OUT, H), w(16, 60, H, G, P))),
            DayAvailability(6, (w(8, 120, OUT, H), w(16, 60, H, G, P))),
        ),
        capacity=Capacity(
            weekly_hours={Sport.BIKE: 3.0, Sport.RUN: 2.5, Sport.SWIM: 1.5},
            longest_recent_s={Sport.BIKE: 2 * 3600, Sport.RUN: 75 * 60},
            sessions_per_week={Sport.BIKE: 3, Sport.RUN: 3, Sport.SWIM: 2},
        ),
        equipment=HOME_GYM,
        priority=Priority.BALANCED,
        strength_sessions_per_week=3,
    )


def beginner_sprint() -> AthleteProfile:
    """First sprint triathlon, ~5 h/week, weak swimmer, no power meter, dumbbells at home."""
    return AthleteProfile(
        athlete_id="synthetic-beginner-1",
        timezone="Europe/London",
        levels={Sport.SWIM: Level.BEGINNER, Sport.BIKE: Level.BEGINNER, Sport.RUN: Level.BEGINNER},
        strength_experience=StrengthExperience.NOVICE,
        goal=Goal(GoalType.SPRINT_TRI, date(2027, 5, 16)),
        availability=(
            DayAvailability(1, (w(18, 60, OUT, H, P),)),
            DayAvailability(2, (w(18, 45, H, OUT),)),
            DayAvailability(3, (w(18, 60, P, H, OUT),)),
            DayAvailability(5, (w(9, 90, OUT, H),)),
            DayAvailability(6, (w(9, 75, OUT, P, H),)),
        ),
        capacity=Capacity(
            weekly_hours={Sport.BIKE: 1.0, Sport.RUN: 1.0, Sport.SWIM: 0.5},
            longest_recent_s={Sport.RUN: 30 * 60, Sport.BIKE: 45 * 60},
            sessions_per_week={Sport.BIKE: 1, Sport.RUN: 2, Sport.SWIM: 1},
        ),
        equipment=frozenset({"dumbbell", "band", "bike"}),
        priority=Priority.ENDURANCE_FIRST,
        preferred_rest_days=frozenset({0, 4}),
        strength_sessions_per_week=1,
    )

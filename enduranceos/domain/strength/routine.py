"""Your own strength routines (any split, any number of days) run through the coach's rules.

A routine is an ordered list of exercises with sets, a rep range and a target effort
(reps in reserve). The coach does not replace your choices; it applies the same rules as to
its own sessions:

- double progression per exercise (reps first, then a small load increase);
- current pain areas, phase (maintenance near races, taper) and today's readiness;
- heavy leg days are placed away from key runs/rides by the week builder;
- routines rotate in order, so a 3-routine split over 2 sessions a week continues
  A, B | C, A | B, C ... and nothing is ever "made up".

Exercises not in the catalog can be added as custom exercises. Their stress profile is
unknown, so it is inferred conservatively from the body region (see ``custom_exercise``).
"""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from enduranceos.domain.strength.catalog import (
    Catalog,
    Exercise,
    Impact,
    Level,
    LoadBasis,
    Pattern,
)
from enduranceos.domain.strength.progression import Action, Decision, Exposure
from enduranceos.domain.strength.session import Role, Slot, StrengthTemplate
from enduranceos.domain.strength.substitution import SubstitutionContext

ROUTINE_VERSION = "routine_v1"
ROUTINE_PREFIX = "routine:"
CUSTOM_PREFIX = "my_"
MAX_EXERCISES = 20


class Region(StrEnum):
    LOWER = "lower"
    UPPER = "upper"
    CORE = "core"
    FULL = "full"


class RoutineError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RoutineExercise:
    exercise_key: str
    sets: int = 3
    rep_min: int = 8
    rep_max: int = 12
    rir: float = 2.0  # target reps in reserve on work sets
    increment_kg: float | None = None  # None = the exercise's usual step
    start_load_kg: float | None = None  # used only until the first logged session

    def __post_init__(self) -> None:
        if not 1 <= self.sets <= 10:
            raise RoutineError("sets must be 1-10")
        if not 1 <= self.rep_min <= self.rep_max <= 50:
            raise RoutineError("reps must be 1-50 with min <= max")
        if not 0 <= self.rir <= 5:
            raise RoutineError("reps in reserve must be 0-5")
        for value in (self.increment_kg, self.start_load_kg):
            if value is not None and (not math.isfinite(value) or not 0 <= value <= 500):
                raise RoutineError("weights must be 0-500 kg")
        if self.increment_kg == 0:
            raise RoutineError("weight step must be more than 0 kg")


@dataclass(frozen=True, slots=True)
class Routine:
    key: str  # "routine:<id>"
    name: str
    exercises: tuple[RoutineExercise, ...]

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise RoutineError("routine needs a name")
        if not 1 <= len(self.exercises) <= MAX_EXERCISES:
            raise RoutineError(f"a routine has 1-{MAX_EXERCISES} exercises")


def validate_routine(routine: Routine, catalog: Catalog) -> None:
    unknown = [e.exercise_key for e in routine.exercises if e.exercise_key not in catalog]
    if unknown:
        raise RoutineError(f"unknown exercise(s): {', '.join(unknown)}")


# ------------------------------------------------------------------ custom exercises


def slug(name: str) -> str:
    return CUSTOM_PREFIX + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:50] or "exercise")


_REGION_PATTERNS = {
    Region.LOWER: frozenset({Pattern.LOWER_ISOLATION}),
    Region.UPPER: frozenset({Pattern.UPPER_ISOLATION}),
    Region.CORE: frozenset({Pattern.CORE_STABILIZATION}),
    Region.FULL: frozenset({Pattern.LOWER_ISOLATION, Pattern.UPPER_ISOLATION}),
}
# Pain in any of these areas excludes the exercise (we can't know which joint it loads).
_REGION_AREAS = {
    Region.LOWER: frozenset({"knee", "hip", "ankle_achilles", "hamstring", "quad", "calf"}),
    Region.UPPER: frozenset({"shoulder", "elbow", "wrist"}),
    Region.CORE: frozenset({"lower_back"}),
    Region.FULL: frozenset({"knee", "hip", "lower_back", "shoulder", "elbow", "wrist"}),
}


def custom_exercise(
    key: str, name: str, region: Region, *, compound: bool, increment_kg: float | None
) -> Exercise:
    """An exercise you added. Unknown stress profile, so assume the cautious side:
    compound = heavy multi-joint work (counts fully as heavy for interference checks)."""
    if not key.startswith(CUSTOM_PREFIX):
        raise RoutineError("custom exercise keys start with 'my_'")
    if increment_kg is not None and not 0 < increment_kg <= 50:
        raise RoutineError("weight step must be 0-50 kg")
    heavy = Level.HIGH if compound else Level.LOW
    return Exercise(
        key=key,
        name=name.strip()[:80] or key,
        patterns=_REGION_PATTERNS[region],
        primary=(),
        secondary=(),
        equipment=(),  # you chose it, so you have what it needs
        unilateral=False,
        skill=1,
        axial=Level.MODERATE if compound else Level.LOW,
        impact=Impact.NONE,
        eccentric=Level.MODERATE,
        systemic=heavy,
        loads_areas=_REGION_AREAS[region],
        load_basis=LoadBasis.EXTERNAL,
        increment_kg=increment_kg,
        cautions=(),
        cues=("Your own exercise: stop the set if technique breaks down or anything hurts",),
        alternatives=(),
        tri_tags=frozenset(),
    )


def with_exercises(catalog: Catalog, extra: Sequence[Exercise]) -> Catalog:
    """The catalog plus your own exercises (catalog keys always win)."""
    merged = dict(catalog.exercises)
    for ex in extra:
        merged.setdefault(ex.key, ex)
    return Catalog(catalog.version, catalog.review_status, merged)


_REGION_WORDS: tuple[tuple[Region, tuple[str, ...]], ...] = (
    (Region.CORE, ("ab", "abs", "core", "crunch", "plank", "sit", "oblique", "rollout")),
    (
        Region.LOWER,
        ("leg", "legs", "calf", "calves", "glute", "hip", "squat", "lunge", "quad", "hamstring"),
    ),
    (
        Region.UPPER,
        (
            "curl",
            "bicep",
            "biceps",
            "tricep",
            "triceps",
            "chest",
            "press",
            "fly",
            "raise",
            "row",
            "pull",
            "delt",
            "shoulder",
            "lat",
            "arm",
            "pec",
            "dip",
            "shrug",
        ),
    ),
)


def guess_region(name: str) -> Region | None:
    words = set(re.findall(r"[a-z]+", name.lower()))
    for region, keys in _REGION_WORDS:
        if words & set(keys):
            return region
    return None


# ------------------------------------------------------------------ routines -> sessions


def infer_role(ex: Exercise) -> Role:
    if Pattern.PLYOMETRIC in ex.patterns:
        return Role.POWER
    if ex.systemic == Level.HIGH:
        return Role.PRIMARY
    if ex.systemic == Level.MODERATE:
        return Role.SECONDARY
    return Role.ACCESSORY


def estimate_minutes(routine: Routine, catalog: Catalog) -> int:
    """Warm-up + per set (work ~45 s + rest by role), rounded up to 5 minutes."""
    rest = {Role.PRIMARY: 150, Role.SECONDARY: 105, Role.ACCESSORY: 60, Role.POWER: 120}
    seconds = 8 * 60
    for e in routine.exercises:
        seconds += e.sets * (45 + rest[infer_role(catalog.get(e.exercise_key))])
    return max(15, math.ceil(seconds / 300) * 5)


REST_BY_ROLE = {
    Role.PRIMARY: (120, 180),
    Role.SECONDARY: (90, 120),
    Role.ACCESSORY: (45, 75),
    Role.POWER: (90, 150),
}


def to_template(routine: Routine, catalog: Catalog) -> StrengthTemplate:
    """Your routine as a session template: one slot per exercise, your exercise preferred.

    If it can't be done today (pain area, missing equipment) the session builder swaps it
    for one with the same movement pattern, or leaves it out with a reason.
    """
    validate_routine(routine, catalog)
    slots = []
    for e in routine.exercises:
        ex = catalog.get(e.exercise_key)
        role = infer_role(ex)
        slots.append(
            Slot(
                role=role,
                patterns=ex.patterns,
                preferred=(ex.key,),
                sets=e.sets,
                rep_min=e.rep_min,
                rep_max=e.rep_max,
                rir_min=e.rir,
                rir_max=min(10.0, e.rir + 1),
                rest_s=REST_BY_ROLE[role],
            )
        )
    return StrengthTemplate(
        key=routine.key,
        version=ROUTINE_VERSION,
        name=routine.name,
        purpose="your_routine",
        levels=frozenset({"novice", "intermediate", "advanced"}),
        estimated_minutes=estimate_minutes(routine, catalog),
        slots=tuple(slots),
    )


def rotation(keys: Sequence[str], n: int, start: int = 0) -> list[str]:
    """Next ``n`` routines in order, continuing where the last one left off."""
    if not keys or n <= 0:
        return []
    return [keys[(start + i) % len(keys)] for i in range(n)]


def next_start(keys: Sequence[str], last_used: str | None) -> int:
    """Index of the routine after the last one done/planned (0 when unknown)."""
    if last_used is None or last_used not in keys:
        return 0
    return (list(keys).index(last_used) + 1) % len(keys)


def routine_context(
    template: StrengthTemplate, catalog: Catalog, ctx: SubstitutionContext
) -> SubstitutionContext:
    """For your own routine: you chose the exercises, so skill limits don't apply and the
    equipment they need is assumed available. Pain/restricted areas still apply."""
    if not template.key.startswith(ROUTINE_PREFIX):
        return ctx
    equipment = set(ctx.equipment)
    for slot in template.slots:
        for key in slot.preferred:
            if key in catalog:
                equipment.update(sorted(group)[0] for group in catalog.get(key).equipment)
    return replace(ctx, equipment=frozenset(equipment), max_skill=3)


# ------------------------------------------------------------------ per-set targets


@dataclass(frozen=True, slots=True)
class SetTarget:
    reps: int
    load_kg: float | None


def set_targets(decision: Decision, last: Exposure | None) -> tuple[SetTarget, ...]:
    """Concrete per-set targets for the next session (what your sheet formula did).

    - load increase / new exercise / deload / regress: bottom of the rep range;
    - repeat: one more rep than last time on each set, up to the top of the range;
    - reduce for readiness: last time's reps (no extra rep);
    - stop: nothing.
    """
    rx = decision.next
    if rx is None or decision.action == Action.STOP:
        return ()
    load = rx.load_kg
    previous = list(last.sets) if last else []
    out: list[SetTarget] = []
    for i in range(rx.sets):
        reps = rx.rep_min
        if decision.action in (Action.REPEAT, Action.PROGRESS_REPS_OR_VARIANT) and previous:
            done = previous[min(i, len(previous) - 1)].reps
            reps = min(rx.rep_max, max(rx.rep_min, done + 1))
        elif decision.action == Action.REDUCE_FOR_READINESS and previous:
            done = previous[min(i, len(previous) - 1)].reps
            reps = min(rx.rep_max, max(rx.rep_min, done))
        out.append(SetTarget(reps, load))
    return tuple(out)


def last_exposure(history: Sequence[Exposure], key: str) -> Exposure | None:
    mine = [e for e in history if e.exercise_key == key and e.sets]
    return max(mine, key=lambda e: e.day) if mine else None

"""Build a concrete strength session from a template (STRENGTH_ENGINE sections 4, 5, 10).

Steps: pick the first preferred exercise that is compatible; otherwise substitute within
the slot's pattern; skip the slot with reasons when nothing is safe. Then scale by phase
and readiness, and compute the session's demand profile for interference checks.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from enduranceos.domain.schedule import Phase, StrengthDemand
from enduranceos.domain.strength.catalog import (
    Catalog,
    Exercise,
    Level,
    Pattern,
)
from enduranceos.domain.strength.progression import Prescription
from enduranceos.domain.strength.substitution import (
    SubstitutionContext,
    compatibility_reasons,
    find_substitutes,
    strains_cautious_area,
)

BUILDER_VERSION = "strength_session_builder_v1"


class Role(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    ACCESSORY = "accessory"
    POWER = "power"


@dataclass(frozen=True, slots=True)
class Slot:
    role: Role
    patterns: frozenset[Pattern]
    preferred: tuple[str, ...]
    sets: int
    rep_min: int
    rep_max: int
    rir_min: float
    rir_max: float
    rest_s: tuple[int, int]


@dataclass(frozen=True, slots=True)
class StrengthTemplate:
    key: str
    version: str
    name: str
    purpose: str
    levels: frozenset[str]
    estimated_minutes: int
    slots: tuple[Slot, ...]


@dataclass(frozen=True, slots=True)
class BuiltExercise:
    role: Role
    exercise: Exercise
    prescription: Prescription
    rest_s: tuple[int, int]
    substituted_from: str | None = None
    changes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SkippedSlot:
    role: Role
    patterns: frozenset[Pattern]
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BuiltSession:
    template_key: str
    exercises: tuple[BuiltExercise, ...]
    skipped: tuple[SkippedSlot, ...]
    demand: StrengthDemand
    estimated_minutes: int
    reason_codes: tuple[str, ...] = field(default_factory=tuple)
    builder_version: str = BUILDER_VERSION


def parse_templates(data: Mapping[str, Any], catalog: Catalog) -> dict[str, StrengthTemplate]:
    out: dict[str, StrengthTemplate] = {}
    for raw in data["templates"]:
        slots = []
        for s in raw["slots"]:
            for key in s["preferred"]:
                if key not in catalog:
                    raise ValueError(f"template {raw['key']}: unknown exercise {key!r}")
            slot = Slot(
                role=Role(s["role"]),
                patterns=frozenset(Pattern(p) for p in s["patterns"]),
                preferred=tuple(s["preferred"]),
                sets=int(s["sets"]),
                rep_min=int(s["reps"][0]),
                rep_max=int(s["reps"][1]),
                rir_min=float(s["rir"][0]),
                rir_max=float(s["rir"][1]),
                rest_s=(int(s["restSeconds"][0]), int(s["restSeconds"][1])),
            )
            if not 1 <= slot.rep_min <= slot.rep_max or not 0 <= slot.rir_min <= slot.rir_max:
                raise ValueError(f"template {raw['key']}: invalid rep/RIR range")
            slots.append(slot)
        if raw["key"] in out:
            raise ValueError(f"duplicate template {raw['key']}")
        out[raw["key"]] = StrengthTemplate(
            key=raw["key"],
            version=raw["version"],
            name=raw["name"],
            purpose=raw["purpose"],
            levels=frozenset(raw["levels"]),
            estimated_minutes=int(raw["estimatedMinutes"]),
            slots=tuple(slots),
        )
    return out


@dataclass(frozen=True, slots=True)
class PhaseScaling:
    primary_max_sets: int | None
    secondary_sets_delta: int
    keep_accessories: bool
    rir_add: float
    drop_power: bool = False


PHASE_SCALING: dict[Phase, PhaseScaling] = {
    Phase.ONBOARDING: PhaseScaling(2, -1, True, 1.0, drop_power=True),
    Phase.BASE: PhaseScaling(None, 0, True, 0.0),
    Phase.BUILD: PhaseScaling(None, -1, True, 0.0),
    # In-season maintenance: keep intensity, cut volume (EVIDENCE EV-04).
    Phase.RACE_SPECIFIC: PhaseScaling(3, -1, False, 0.0),
    Phase.PEAK: PhaseScaling(2, -2, False, 1.0, drop_power=True),
    Phase.TAPER: PhaseScaling(2, -9, False, 2.0, drop_power=True),
    Phase.RECOVERY: PhaseScaling(2, -1, False, 2.0, drop_power=True),
    Phase.TRANSITION: PhaseScaling(None, 0, True, 1.0),
}


def _choose(
    slot: Slot, catalog: Catalog, ctx: SubstitutionContext
) -> tuple[Exercise | None, str | None, tuple[str, ...], tuple[str, ...]]:
    """Returns (exercise, substituted_from, changes, rejection_reasons)."""
    reasons: list[str] = []
    fallback: Exercise | None = None
    for key in slot.preferred:
        ex = catalog.get(key)
        why = compatibility_reasons(ex, ctx)
        if why:
            reasons.extend(why)
        elif strains_cautious_area(ex, ctx):
            fallback = fallback or ex  # usable, but try a gentler option for the old injury first
        else:
            return ex, None, (), ()
    if fallback is not None:
        candidates, _ = find_substitutes(catalog, fallback.key, ctx, limit=5)
        for cand in candidates:
            if cand.exercise.patterns & slot.patterns and not strains_cautious_area(
                cand.exercise, ctx
            ):
                return cand.exercise, fallback.key, (*cand.changes, "injury_history_caution"), ()
        return fallback, None, (), ()
    first = slot.preferred[0]
    candidates, _ = find_substitutes(catalog, first, ctx, limit=5)
    for cand in candidates:
        if cand.exercise.patterns & slot.patterns:
            return cand.exercise, first, cand.changes, ()
    return None, None, (), tuple(dict.fromkeys(reasons)) or ("NO_COMPATIBLE_EXERCISE",)


def _demand(built: Sequence[BuiltExercise], novel: bool) -> StrengthDemand:
    def level(exs: list[BuiltExercise]) -> Level:
        hard_sets = sum(
            b.prescription.sets
            for b in exs
            if b.prescription.rir_min <= 3 and b.role in (Role.PRIMARY, Role.SECONDARY, Role.POWER)
        )
        heavy_primary = any(
            b.role == Role.PRIMARY
            and b.prescription.rir_min <= 2
            and b.prescription.rep_max <= 8
            and Level.HIGH in (b.exercise.axial, b.exercise.eccentric)
            for b in exs
        )
        if hard_sets >= 6 or (heavy_primary and hard_sets >= 3):
            return Level.HIGH
        if hard_sets >= 3:
            return Level.MODERATE
        return Level.LOW

    lower = [b for b in built if b.exercise.is_lower_body]
    upper = [b for b in built if b.exercise.is_upper_body and not b.exercise.is_lower_body]
    return StrengthDemand(lower=level(lower), upper=level(upper), novel=novel)


def build_session(
    template: StrengthTemplate,
    catalog: Catalog,
    ctx: SubstitutionContext,
    *,
    phase: Phase = Phase.BASE,
    readiness: str = "green",
) -> BuiltSession:
    if readiness == "stop":
        return BuiltSession(
            template.key,
            (),
            (),
            StrengthDemand(Level.LOW, Level.LOW),
            0,
            ("STRENGTH_SESSION_CANCELLED_SAFETY",),
        )
    scale = PHASE_SCALING[phase]
    codes: list[str] = []
    built: list[BuiltExercise] = []
    skipped: list[SkippedSlot] = []
    for slot in template.slots:
        if slot.role == Role.ACCESSORY and (not scale.keep_accessories or readiness == "caution"):
            skipped.append(
                SkippedSlot(slot.role, slot.patterns, ("PHASE_OR_READINESS_VOLUME_CUT",))
            )
            continue
        if slot.role == Role.POWER and (scale.drop_power or readiness != "green"):
            skipped.append(SkippedSlot(slot.role, slot.patterns, ("POWER_NOT_ELIGIBLE_TODAY",)))
            continue
        ex, sub_from, changes, reasons = _choose(slot, catalog, ctx)
        if ex is None:
            skipped.append(SkippedSlot(slot.role, slot.patterns, reasons))
            codes.append("STRENGTH_SLOT_SKIPPED_NO_SAFE_OPTION")
            continue
        sets = slot.sets
        if slot.role == Role.PRIMARY and scale.primary_max_sets is not None:
            sets = min(sets, scale.primary_max_sets)
        elif slot.role != Role.PRIMARY:
            sets = sets + scale.secondary_sets_delta
        rir_add = scale.rir_add + (1.0 if readiness == "caution" else 0.0)
        if readiness == "caution":
            sets -= 1
        if sets < 1:
            skipped.append(
                SkippedSlot(slot.role, slot.patterns, ("PHASE_OR_READINESS_VOLUME_CUT",))
            )
            continue
        rx = Prescription(
            exercise_key=ex.key,
            sets=min(sets, 10),
            rep_min=slot.rep_min,
            rep_max=slot.rep_max,
            rir_min=min(10.0, slot.rir_min + rir_add),
            rir_max=min(10.0, slot.rir_max + rir_add),
        )
        if sub_from:
            codes.append("STRENGTH_SUBSTITUTED_FOR_CONSTRAINTS")
        built.append(BuiltExercise(slot.role, ex, rx, slot.rest_s, sub_from, changes))
    if phase != Phase.TAPER and readiness != "caution":
        added = _durability_for_history(built, catalog, ctx)
        if added:
            built.extend(added)
            codes.append("STRENGTH_PREHAB_FOR_INJURY_HISTORY")
    novel = any(b.exercise.key not in ctx.familiar for b in built) and bool(ctx.familiar)
    total_sets = sum(b.prescription.sets for b in built)
    template_sets = sum(s.sets for s in template.slots) or 1
    minutes = round(template.estimated_minutes * max(0.4, total_sets / template_sets))
    if phase in (Phase.RACE_SPECIFIC, Phase.PEAK, Phase.TAPER):
        codes.append("STRENGTH_MAINTENANCE_PHASE")
    if readiness == "caution":
        codes.append("STRENGTH_READINESS_CAUTION_REDUCE")
    return BuiltSession(
        template.key,
        tuple(built),
        tuple(skipped),
        _demand(built, novel),
        minutes,
        tuple(dict.fromkeys(codes)),
    )


def apply_progression(
    session: BuiltSession, prescriptions: Mapping[str, Prescription]
) -> BuiltSession:
    """Overlay progressed prescriptions (load/reps) onto a built session by exercise key."""
    exercises = tuple(
        replace(b, prescription=prescriptions.get(b.exercise.key, b.prescription))
        for b in session.exercises
    )
    return replace(session, exercises=exercises)


# Past injury area -> general durability exercises, in order of preference (not rehab protocols).
DURABILITY_BY_AREA: dict[str, tuple[str, ...]] = {
    "ankle_achilles": ("seated_calf_raise", "standing_calf_raise"),
    "calf": ("seated_calf_raise", "single_leg_calf_raise"),
    "shin": ("tibialis_raise",),
    "foot": ("single_leg_calf_raise", "standing_calf_raise"),
    "knee": ("step_up", "reverse_lunge"),
    "hamstring": ("single_leg_rdl", "leg_curl_machine", "glute_bridge"),
    "hip": ("side_plank", "glute_bridge"),
    "lower_back": ("dead_bug", "bird_dog"),
    "shoulder": ("face_pull", "band_external_rotation", "y_t_w_raise"),
    "neck": ("y_t_w_raise",),
}


def _durability_for_history(
    built: list[BuiltExercise], catalog: Catalog, ctx: SubstitutionContext, limit: int = 2
) -> list[BuiltExercise]:
    have = {b.exercise.key for b in built}
    added: list[BuiltExercise] = []
    for area in sorted(ctx.cautious_areas):
        for key in DURABILITY_BY_AREA.get(area, ()):
            if key in have or key not in catalog:
                continue
            ex = catalog.get(key)
            if compatibility_reasons(ex, ctx):
                continue
            rx = Prescription(ex.key, sets=2, rep_min=10, rep_max=15, rir_min=2, rir_max=3)
            added.append(BuiltExercise(Role.ACCESSORY, ex, rx, (45, 75), None, ("injury_history",)))
            have.add(key)
            break
        if len(added) >= limit:
            break
    return added

"""Exercise catalog model and integrity validation (STRENGTH_ENGINE section 3 and 11)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Pattern(StrEnum):
    SQUAT = "squat"
    HINGE = "hinge"
    LUNGE = "lunge"
    HORIZONTAL_PUSH = "horizontal_push"
    VERTICAL_PUSH = "vertical_push"
    HORIZONTAL_PULL = "horizontal_pull"
    VERTICAL_PULL = "vertical_pull"
    CARRY = "carry"
    ROTATION = "rotation"
    ANTI_ROTATION = "anti_rotation"
    CALF_ANKLE = "calf_ankle"
    CORE_STABILIZATION = "core_stabilization"
    SHOULDER_SCAPULAR = "shoulder_scapular"
    PLYOMETRIC = "plyometric"
    # Single-joint gym work (curls, raises, extensions); counted by body half for interference.
    UPPER_ISOLATION = "upper_isolation"
    LOWER_ISOLATION = "lower_isolation"


LOWER_BODY_PATTERNS = frozenset(
    {
        Pattern.SQUAT,
        Pattern.HINGE,
        Pattern.LUNGE,
        Pattern.CALF_ANKLE,
        Pattern.PLYOMETRIC,
        Pattern.LOWER_ISOLATION,
    }
)
UPPER_BODY_PATTERNS = frozenset(
    {
        Pattern.HORIZONTAL_PUSH,
        Pattern.VERTICAL_PUSH,
        Pattern.HORIZONTAL_PULL,
        Pattern.VERTICAL_PULL,
        Pattern.SHOULDER_SCAPULAR,
        Pattern.UPPER_ISOLATION,
    }
)


class Level(StrEnum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class Impact(StrEnum):
    NONE = "none"
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class LoadBasis(StrEnum):
    EXTERNAL = "external"
    BODYWEIGHT = "bodyweight"
    BAND = "band"


BODY_AREAS = frozenset(
    {
        "knee",
        "hip",
        "lower_back",
        "hamstring",
        "ankle_achilles",
        "calf",
        "foot",
        "shin",
        "shoulder",
        "elbow",
        "wrist",
        "neck",
        "quad",
    }
)

_AREA_ALIASES = {
    "achilles": "ankle_achilles",
    "ankle": "ankle_achilles",
    "groin": "hip",
    "glute": "hip",
    "back": "lower_back",
    "low_back": "lower_back",
    "plantar": "foot",
    "heel": "foot",
    "quadriceps": "quad",
    "thigh": "quad",
}


def normalize_area(area: str) -> str:
    """Map a reported area (e.g. ``left_achilles``) to a catalog body-area key."""
    key = area.strip().lower().replace("-", "_").replace(" ", "_")
    for side in ("left_", "right_", "both_"):
        if key.startswith(side):
            key = key[len(side) :]
    return _AREA_ALIASES.get(key, key)


@dataclass(frozen=True, slots=True)
class Exercise:
    key: str
    name: str
    patterns: frozenset[Pattern]
    primary: tuple[str, ...]
    secondary: tuple[str, ...]
    equipment: tuple[frozenset[str], ...]  # all groups required; any item within a group
    unilateral: bool
    skill: int  # 1 novice-friendly .. 3 high skill
    axial: Level
    impact: Impact
    eccentric: Level
    systemic: Level
    loads_areas: frozenset[str]
    load_basis: LoadBasis
    increment_kg: float | None
    cautions: tuple[str, ...]
    cues: tuple[str, ...]
    alternatives: tuple[str, ...]
    tri_tags: frozenset[str]

    def available_with(self, equipment: Iterable[str]) -> bool:
        have = set(equipment)
        return all(group & have for group in self.equipment)

    @property
    def is_lower_body(self) -> bool:
        return bool(self.patterns & LOWER_BODY_PATTERNS)

    @property
    def is_upper_body(self) -> bool:
        return bool(self.patterns & UPPER_BODY_PATTERNS)


@dataclass(frozen=True, slots=True)
class Catalog:
    version: str
    review_status: str
    exercises: Mapping[str, Exercise]

    def get(self, key: str) -> Exercise:
        try:
            return self.exercises[key]
        except KeyError as exc:
            raise KeyError(f"exercise {key!r} is not in the reviewed catalog") from exc

    def __contains__(self, key: object) -> bool:
        return key in self.exercises


class CatalogError(ValueError):
    pass


def _exercise(raw: Mapping[str, Any]) -> Exercise:
    try:
        return Exercise(
            key=raw["key"],
            name=raw["name"],
            patterns=frozenset(Pattern(p) for p in raw["patterns"]),
            primary=tuple(raw["primary"]),
            secondary=tuple(raw["secondary"]),
            equipment=tuple(frozenset(g) for g in raw["equipment"]),
            unilateral=bool(raw["unilateral"]),
            skill=int(raw["skill"]),
            axial=Level(raw["axial"]),
            impact=Impact(raw["impact"]),
            eccentric=Level(raw["eccentric"]),
            systemic=Level(raw["systemic"]),
            loads_areas=frozenset(raw["loadsAreas"]),
            load_basis=LoadBasis(raw["loadBasis"]),
            increment_kg=None if raw["incrementKg"] is None else float(raw["incrementKg"]),
            cautions=tuple(raw["cautions"]),
            cues=tuple(raw["cues"]),
            alternatives=tuple(raw["alternatives"]),
            tri_tags=frozenset(raw.get("triTags", ())),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise CatalogError(f"invalid exercise {raw.get('key', '?')!r}: {exc}") from exc


def parse_catalog(data: Mapping[str, Any]) -> Catalog:
    """Parse and validate: unique keys, known enums/areas, resolvable non-self alternatives."""
    exercises: dict[str, Exercise] = {}
    for raw in data["exercises"]:
        ex = _exercise(raw)
        if ex.key in exercises:
            raise CatalogError(f"duplicate exercise key {ex.key!r}")
        if not ex.patterns:
            raise CatalogError(f"{ex.key}: at least one movement pattern required")
        if not 1 <= ex.skill <= 3:
            raise CatalogError(f"{ex.key}: skill must be 1..3")
        unknown_areas = ex.loads_areas - BODY_AREAS
        if unknown_areas:
            raise CatalogError(f"{ex.key}: unknown body areas {sorted(unknown_areas)}")
        if ex.increment_kg is not None and ex.increment_kg <= 0:
            raise CatalogError(f"{ex.key}: increment must be positive")
        exercises[ex.key] = ex
    for ex in exercises.values():
        for alt in ex.alternatives:
            if alt == ex.key:
                raise CatalogError(f"{ex.key}: lists itself as an alternative")
            if alt not in exercises:
                raise CatalogError(f"{ex.key}: alternative {alt!r} not in catalog")
    return Catalog(
        version=str(data.get("catalogVersion", "0")),
        review_status=str(data.get("review", {}).get("status", "draft")),
        exercises=exercises,
    )

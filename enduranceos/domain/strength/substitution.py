"""Exercise substitution (STRENGTH_ENGINE section 11).

A substitute must share a movement pattern with the original (never "same muscle" alone),
fit available equipment and skill, avoid restricted (painful/professionally restricted)
body areas, and respect day-context limits (impact, eccentric demand). If nothing safe
remains, the result is empty: no "exercise roulette" around a pain stop.
"""

from collections import deque
from dataclasses import dataclass, field

from enduranceos.domain.strength.catalog import Catalog, Exercise, Impact, Level, normalize_area


@dataclass(frozen=True, slots=True)
class SubstitutionContext:
    equipment: frozenset[str]
    restricted_areas: frozenset[str] = frozenset()
    max_skill: int = 3
    familiar: frozenset[str] = frozenset()  # exercise keys with logged history
    disliked: frozenset[str] = frozenset()
    avoid_high_impact: bool = False
    avoid_high_eccentric: bool = False
    # Past injury areas: prefer exercises that don't load them with high axial/eccentric stress.
    cautious_areas: frozenset[str] = frozenset()

    @property
    def normalized_restricted(self) -> frozenset[str]:
        return frozenset(normalize_area(a) for a in self.restricted_areas)


@dataclass(frozen=True, slots=True)
class Rejection:
    exercise_key: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Candidate:
    exercise: Exercise
    score: float
    changes: tuple[str, ...] = field(default_factory=tuple)


def compatibility_reasons(ex: Exercise, ctx: SubstitutionContext) -> tuple[str, ...]:
    """Empty tuple = allowed. Used for both substitution and validating proposed exercises."""
    reasons: list[str] = []
    if not ex.available_with(ctx.equipment):
        reasons.append("EQUIPMENT_UNAVAILABLE")
    if ex.loads_areas & ctx.normalized_restricted or "all" in ctx.restricted_areas:
        reasons.append("LOADS_RESTRICTED_AREA")
    if ex.skill > ctx.max_skill:
        reasons.append("SKILL_ABOVE_ATHLETE_LEVEL")
    if ctx.avoid_high_impact and ex.impact in (Impact.MODERATE, Impact.HIGH):
        reasons.append("IMPACT_NOT_ALLOWED_TODAY")
    if ctx.avoid_high_eccentric and ex.eccentric == Level.HIGH:
        reasons.append("HIGH_ECCENTRIC_NOT_ALLOWED_TODAY")
    if ex.key in ctx.disliked:
        reasons.append("ATHLETE_DISLIKE")
    return tuple(reasons)


def _graph_neighbours(catalog: Catalog, key: str, depth: int) -> dict[str, int]:
    """Alternatives reachable within ``depth`` hops (key -> distance)."""
    seen = {key: 0}
    queue = deque([key])
    while queue:
        cur = queue.popleft()
        if seen[cur] >= depth:
            continue
        for alt in catalog.get(cur).alternatives:
            if alt not in seen:
                seen[alt] = seen[cur] + 1
                queue.append(alt)
    seen.pop(key)
    return seen


_LEVEL = {Level.LOW: 0, Level.MODERATE: 1, Level.HIGH: 2}


def _describe_changes(orig: Exercise, cand: Exercise) -> tuple[str, ...]:
    changes: list[str] = []
    lost = orig.patterns - cand.patterns
    if lost:
        changes.append("patterns_not_trained:" + ",".join(sorted(lost)))
    if cand.unilateral != orig.unilateral:
        changes.append("unilateral" if cand.unilateral else "bilateral")
    if _LEVEL[cand.axial] < _LEVEL[orig.axial]:
        changes.append("lower_axial_load")
    if _LEVEL[cand.systemic] < _LEVEL[orig.systemic]:
        changes.append("lower_systemic_demand")
    if _LEVEL[cand.eccentric] > _LEVEL[orig.eccentric]:
        changes.append("more_eccentric_soreness_risk")
    if cand.load_basis != orig.load_basis:
        changes.append(f"load_basis:{cand.load_basis.value}")
    return tuple(changes)


def find_substitutes(
    catalog: Catalog, original_key: str, ctx: SubstitutionContext, limit: int = 3
) -> tuple[list[Candidate], list[Rejection]]:
    orig = catalog.get(original_key)
    graph = _graph_neighbours(catalog, original_key, depth=2)
    pool = {k for k, ex in catalog.exercises.items() if ex.patterns & orig.patterns} | set(graph)
    pool.discard(original_key)
    accepted: list[Candidate] = []
    rejected: list[Rejection] = []
    for key in sorted(pool):
        ex = catalog.get(key)
        if not ex.patterns & orig.patterns:
            continue  # graph neighbour that no longer trains the pattern
        reasons = compatibility_reasons(ex, ctx)
        if reasons:
            rejected.append(Rejection(key, reasons))
            continue
        overlap = len(ex.patterns & orig.patterns) / len(ex.patterns | orig.patterns)
        score = 40.0 * overlap
        if key in graph:
            score += 20.0 / graph[key]
        if ex.unilateral == orig.unilateral:
            score += 5.0
        if key in ctx.familiar:
            score += 15.0
        score -= 5.0 * max(0, ex.skill - orig.skill)
        score -= 3.0 * max(0, _LEVEL[ex.eccentric] - _LEVEL[orig.eccentric])
        accepted.append(Candidate(ex, score, _describe_changes(orig, ex)))
    accepted.sort(key=lambda c: (-c.score, c.exercise.key))
    return accepted[:limit], rejected


def strains_cautious_area(ex: Exercise, ctx: SubstitutionContext) -> bool:
    """High axial or eccentric load on a previously injured area (a preference, not a ban)."""
    cautious = {normalize_area(a) for a in ctx.cautious_areas}
    return bool(ex.loads_areas & cautious) and (
        ex.axial == Level.HIGH or ex.eccentric == Level.HIGH
    )

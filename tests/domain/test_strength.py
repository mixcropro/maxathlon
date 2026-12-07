from datetime import date, time, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from enduranceos.content.loader import load_catalog, load_strength_templates
from enduranceos.domain.activity import Sport
from enduranceos.domain.schedule import Phase, PlannedSession, SessionKind, StrengthDemand
from enduranceos.domain.strength.catalog import CatalogError, Level, Pattern, parse_catalog
from enduranceos.domain.strength.interference import Priority, Severity, check_interference
from enduranceos.domain.strength.progression import (
    Action,
    Exposure,
    PerformedSet,
    Prescription,
    next_prescription,
)
from enduranceos.domain.strength.session import build_session
from enduranceos.domain.strength.substitution import (
    SubstitutionContext,
    compatibility_reasons,
    find_substitutes,
)

CAT = load_catalog()
TEMPLATES = load_strength_templates()
FULL_GYM = frozenset(
    {
        "barbell",
        "rack",
        "bench",
        "box",
        "dumbbell",
        "kettlebell",
        "cable",
        "band",
        "pullup_bar",
        "trap_bar",
        "machine_leg_press",
        "machine_leg_curl",
        "machine_chest_press",
        "lat_pulldown",
        "machine_seated_calf",
        "medicine_ball",
        "ab_wheel",
    }
)
DUMBBELLS_ONLY = frozenset({"dumbbell", "bench", "band"})
D = date(2026, 12, 7)

# ------------------------------------------------------------------ catalog contract


def test_catalog_covers_required_movement_patterns() -> None:
    covered = set().union(*(e.patterns for e in CAT.exercises.values()))
    assert set(Pattern) <= covered
    assert CAT.review_status == "draft"  # must be reviewed before public release


def test_catalog_rejects_dangling_and_self_alternatives() -> None:
    base = {
        "key": "x",
        "name": "X",
        "patterns": ["squat"],
        "primary": [],
        "secondary": [],
        "equipment": [],
        "unilateral": False,
        "skill": 1,
        "axial": "low",
        "impact": "none",
        "eccentric": "low",
        "systemic": "low",
        "loadsAreas": [],
        "loadBasis": "bodyweight",
        "incrementKg": None,
        "cautions": [],
        "cues": [],
        "alternatives": ["missing"],
    }
    with pytest.raises(CatalogError, match="not in catalog"):
        parse_catalog({"exercises": [base]})
    with pytest.raises(CatalogError, match="itself"):
        parse_catalog({"exercises": [{**base, "alternatives": ["x"]}]})
    with pytest.raises(CatalogError, match="body areas"):
        parse_catalog({"exercises": [{**base, "alternatives": [], "loadsAreas": ["spleen"]}]})


# ------------------------------------------------------------------ substitution


def test_gym_closure_home_dumbbells_preserves_squat_pattern() -> None:
    subs, _ = find_substitutes(CAT, "back_squat", SubstitutionContext(DUMBBELLS_ONLY))
    assert subs
    assert all(
        Pattern.SQUAT in c.exercise.patterns or Pattern.LUNGE in c.exercise.patterns for c in subs
    )
    assert all(c.exercise.available_with(DUMBBELLS_ONLY) for c in subs)
    assert subs[0].exercise.key in {"goblet_squat", "bulgarian_split_squat"}


def test_sharp_knee_pain_blocks_all_squat_and_lunge_alternatives() -> None:
    ctx = SubstitutionContext(FULL_GYM, restricted_areas=frozenset({"left_knee"}))
    subs, rejected = find_substitutes(CAT, "back_squat", ctx)
    assert all("knee" not in c.exercise.loads_areas for c in subs)
    assert all(Pattern.LUNGE not in c.exercise.patterns for c in subs)
    assert any("LOADS_RESTRICTED_AREA" in r.reasons for r in rejected)


def test_novice_skill_filter_and_unknown_exercise() -> None:
    ctx = SubstitutionContext(FULL_GYM, max_skill=1)
    assert "SKILL_ABOVE_ATHLETE_LEVEL" in compatibility_reasons(CAT.get("deadlift"), ctx)
    with pytest.raises(KeyError, match="reviewed catalog"):
        CAT.get("ai_invented_exercise")


def test_never_substitutes_by_muscle_only() -> None:
    subs, _ = find_substitutes(CAT, "leg_curl_machine", SubstitutionContext(FULL_GYM), limit=10)
    assert all(Pattern.HINGE in c.exercise.patterns for c in subs)


# ------------------------------------------------------------------ progression

RX = Prescription("goblet_squat", sets=3, rep_min=6, rep_max=8, rir_min=2, rir_max=3, load_kg=20)


def exposure(
    reps: int,
    rir: float,
    *,
    technique: bool = True,
    pain: int = 0,
    load: float = 20,
    day: int = 0,
    equipment: str | None = None,
) -> Exposure:
    return Exposure(
        D + timedelta(days=day),
        "goblet_squat",
        tuple(PerformedSet(reps, load, rir, technique, pain) for _ in range(3)),
        equipment,
    )


def test_new_exercise_familiarizes_without_1rm() -> None:
    d = next_prescription(RX, [], 2.0)
    assert d.action == Action.START
    assert d.next is not None
    assert d.next.rir_min >= RX.rir_max
    assert d.e1rm_kg is None


def test_top_of_range_at_target_rir_progresses_by_increment() -> None:
    d = next_prescription(RX, [exposure(8, 2)], 2.0)
    assert d.action == Action.PROGRESS_LOAD
    assert d.next is not None
    assert d.next.load_kg == 22


def test_failed_top_range_does_not_progress() -> None:
    assert next_prescription(RX, [exposure(7, 2)], 2.0).action == Action.REPEAT
    effort = next_prescription(RX, [exposure(8, 0)], 2.0)
    assert effort.action == Action.REGRESS


def test_technique_flag_regresses_and_pain_stops() -> None:
    assert next_prescription(RX, [exposure(8, 2, technique=False)], 2.0).action == Action.REGRESS
    assert next_prescription(RX, [exposure(8, 2, pain=5)], 2.0).action == Action.STOP


def test_increment_too_large_switches_to_reps_or_variant() -> None:
    light = Prescription("goblet_squat", 3, 6, 8, 2, 3, load_kg=8)
    d = next_prescription(light, [exposure(8, 2, load=8)], 2.0)
    assert d.action == Action.PROGRESS_REPS_OR_VARIANT
    assert "STRENGTH_INCREMENT_TOO_LARGE" in d.reason_codes


def test_machine_history_not_merged_across_equipment() -> None:
    rx = Prescription("leg_press", 3, 8, 10, 2, 3, load_kg=100, equipment_id="gym_b")
    hist = [Exposure(D, "leg_press", (PerformedSet(10, 100, 2),) * 3, "gym_a")]
    assert next_prescription(rx, hist, 5.0).action == Action.START


def test_repeated_struggle_triggers_deload() -> None:
    d = next_prescription(RX, [exposure(5, 0, day=0), exposure(5, 0, day=3)], 2.0)
    assert d.action == Action.DELOAD
    assert d.next is not None
    assert d.next.sets == 2


def test_readiness_caution_reduces() -> None:
    d = next_prescription(RX, [exposure(8, 2)], 2.0, readiness="caution")
    assert d.action == Action.REDUCE_FOR_READINESS
    assert d.next is not None
    assert d.next.sets == 2
    assert d.next.load_kg is not None and d.next.load_kg < 20


@given(
    reps=st.integers(0, 12),
    rir=st.floats(0, 5),
    technique=st.booleans(),
    pain=st.integers(0, 10),
    readiness=st.sampled_from(["green", "caution", "stop", "unknown"]),
)
def test_load_never_increases_after_failed_effort_technique_or_pain(
    reps: int, rir: float, technique: bool, pain: int, readiness: str
) -> None:
    d = next_prescription(
        RX, [exposure(reps, rir, technique=technique, pain=pain)], 2.0, readiness=readiness
    )
    failed = reps < RX.rep_min or rir < RX.rir_min or not technique or pain > 0
    if failed or readiness in {"caution", "stop"}:
        assert d.next is None or (d.next.load_kg or 0) <= 20


# ------------------------------------------------------------------ session builder


def test_hybrid_a_full_gym_base_is_heavy_lower() -> None:
    s = build_session(
        TEMPLATES["hybrid_full_body_a_lower_heavy"], CAT, SubstitutionContext(FULL_GYM)
    )
    assert s.exercises[0].role == "power"
    assert any(b.exercise.key == "back_squat" for b in s.exercises)
    assert s.demand.lower == Level.HIGH


def test_race_specific_phase_keeps_maintenance_low_volume() -> None:
    base = build_session(
        TEMPLATES["hybrid_full_body_a_lower_heavy"], CAT, SubstitutionContext(FULL_GYM)
    )
    rs = build_session(
        TEMPLATES["hybrid_full_body_a_lower_heavy"],
        CAT,
        SubstitutionContext(FULL_GYM),
        phase=Phase.RACE_SPECIFIC,
    )
    assert sum(b.prescription.sets for b in rs.exercises) < sum(
        b.prescription.sets for b in base.exercises
    )
    assert "STRENGTH_MAINTENANCE_PHASE" in rs.reason_codes
    assert all(b.role != "accessory" for b in rs.exercises)


def test_home_dumbbells_build_substitutes_and_stays_useful() -> None:
    s = build_session(
        TEMPLATES["hybrid_full_body_a_lower_heavy"], CAT, SubstitutionContext(DUMBBELLS_ONLY)
    )
    keys = {b.exercise.key for b in s.exercises}
    assert "back_squat" not in keys
    assert keys & {"goblet_squat", "bulgarian_split_squat"}


def test_readiness_stop_cancels_session() -> None:
    s = build_session(
        TEMPLATES["novice_full_body_a"], CAT, SubstitutionContext(FULL_GYM), readiness="stop"
    )
    assert s.exercises == ()
    assert "STRENGTH_SESSION_CANCELLED_SAFETY" in s.reason_codes


def test_knee_restriction_skips_slots_rather_than_roulette() -> None:
    ctx = SubstitutionContext(FULL_GYM, restricted_areas=frozenset({"right_knee"}))
    s = build_session(TEMPLATES["novice_full_body_a"], CAT, ctx, readiness="caution")
    assert all("knee" not in b.exercise.loads_areas for b in s.exercises)


# ------------------------------------------------------------------ interference


def strength(day: int, lower: Level, hour: int = 18, novel: bool = False) -> PlannedSession:
    return PlannedSession(
        f"s{day}",
        Sport.STRENGTH,
        SessionKind.STRENGTH,
        D + timedelta(days=day),
        3600,
        time(hour),
        strength=StrengthDemand(lower, Level.LOW, novel),
    )


def run(day: int, kind: SessionKind = SessionKind.THRESHOLD, hour: int = 7) -> PlannedSession:
    return PlannedSession(
        f"r{day}", Sport.RUN, kind, D + timedelta(days=day), 3600, time(hour), key=True
    )


def test_heavy_lower_evening_before_key_run_is_hard_conflict() -> None:
    c = check_interference([strength(0, Level.HIGH), run(1)])
    assert [x.code for x in c] == ["STRENGTH_LOWER_BEFORE_KEY_RUN"]
    assert c[0].severity == Severity.HARD


def test_strength_first_priority_downgrades_to_soft() -> None:
    c = check_interference([strength(0, Level.HIGH), run(1)], priority=Priority.STRENGTH_FIRST)
    assert c[0].severity == Severity.SOFT


def test_heavy_lower_after_key_run_same_day_is_hard_days_hard() -> None:
    c = check_interference([run(0, hour=7), strength(0, Level.HIGH, hour=18)])
    assert c == []


def test_heavy_lower_before_run_same_day_is_flagged() -> None:
    c = check_interference([strength(0, Level.HIGH, hour=7), run(0, hour=12)])
    codes = {x.code for x in c}
    assert "STRENGTH_ORDER_PRIORITY" in codes


def test_race_buffers_and_novelty() -> None:
    race = D + timedelta(days=4)
    c = check_interference([strength(0, Level.HIGH, novel=True)], race_dates=[race])
    codes = {x.code for x in c}
    assert {"STRENGTH_HEAVY_LOWER_NEAR_RACE", "STRENGTH_NOVELTY_NEAR_RACE"} <= codes


def test_easy_non_key_run_after_heavy_legs_is_fine() -> None:
    easy = PlannedSession("e1", Sport.RUN, SessionKind.EASY, D + timedelta(days=1), 2400, time(7))
    assert check_interference([strength(0, Level.HIGH), easy]) == []

from datetime import date, time, timedelta
from itertools import pairwise

import pytest

from enduranceos.content.loader import (
    load_catalog,
    load_strength_templates,
    load_workout_library,
)
from enduranceos.domain.activity import Sport
from enduranceos.domain.athlete import GoalType, Level
from enduranceos.domain.plan.builder import build_week
from enduranceos.domain.plan.periodization import periodize
from enduranceos.domain.plan.validators import ValidationContext, hard, validate_week
from enduranceos.domain.plan.workouts import (
    AnchorValues,
    resolve_target,
    scale,
    select_template,
)
from enduranceos.domain.schedule import (
    Phase,
    PlannedSession,
    PlanSource,
    SessionKind,
    StrengthDemand,
)
from enduranceos.domain.strength.catalog import Level as Demand
from enduranceos.fixtures.personas import beginner_sprint, hybrid_owner_like

LIB = load_workout_library()
CAT = load_catalog()
STR = load_strength_templates()
START = date(2026, 12, 7)  # Monday


# ------------------------------------------------------------------ periodization


def test_olympic_periodization_phases_and_taper() -> None:
    p = periodize(hybrid_owner_like(), START)
    phases = [w.phase for w in p.weeks]
    assert phases[0] == Phase.BASE
    assert phases[-1] == Phase.TAPER
    assert Phase.BUILD in phases and Phase.RACE_SPECIFIC in phases
    assert p.weeks[-1].race_week
    loading = [w for w in p.weeks if w.phase not in (Phase.TAPER,) and not w.recovery_week]
    # Progression never exceeds the athlete-specific cap between loading weeks.
    for a, b in pairwise(loading):
        assert b.target_hours <= a.target_hours * 1.08 + 0.01
    assert any(w.recovery_week for w in p.weeks)
    taper = [w for w in p.weeks if w.phase == Phase.TAPER]
    assert all(t.target_hours < max(w.target_hours for w in loading) * 0.65 for t in taper)


def test_starts_from_tolerated_volume_not_aspiration() -> None:
    p = periodize(hybrid_owner_like(), START)
    assert p.weeks[0].target_hours == pytest.approx(7.0)


def test_short_timeline_is_flagged() -> None:
    prof = hybrid_owner_like(GoalType.HALF_TRI, START + timedelta(weeks=6))
    assert "PLAN_TIMELINE_SHORT" in periodize(prof, START).feasibility_codes


def test_event_in_past_rejected() -> None:
    with pytest.raises(ValueError):
        periodize(hybrid_owner_like(event=START - timedelta(days=1)), START)


# ------------------------------------------------------------------ workouts


def test_scaling_reduces_repeats_not_rep_duration() -> None:
    tpl = LIB["bike_threshold"]
    short = scale(tpl, 55 * 60)
    work = short.steps[1]
    assert work.duration_s == tpl.steps[1].duration_s
    assert work.repeat < tpl.steps[1].repeat
    assert short.duration_s <= tpl.default_s


def test_shortening_endurance_ride_preserves_purpose() -> None:
    ride = scale(LIB["bike_endurance"], 45 * 60)
    assert ride.duration_s == 45 * 60
    assert ride.steps[1].target.max == LIB["bike_endurance"].steps[1].target.max


def test_target_fallback_without_ftp_uses_rpe_and_labels_it() -> None:
    step = LIB["bike_threshold"].steps[1]
    with_ftp = resolve_target(
        step, Sport.BIKE, ("power", "heart_rate", "rpe"), AnchorValues(ftp_w=250)
    )
    assert with_ftp.basis == "power"
    assert not with_ftp.fallback_used
    assert with_ftp.display == "238-255 W"
    none = resolve_target(step, Sport.BIKE, ("power", "heart_rate", "rpe"), AnchorValues())
    assert none.basis == "rpe"
    assert none.fallback_used


def test_run_pace_target_from_owner_like_threshold() -> None:
    step = LIB["run_threshold"].steps[1]
    r = resolve_target(step, Sport.RUN, ("pace",), AnchorValues(run_threshold_mps=1000 / 266))
    assert r.basis == "pace"
    assert r.display.startswith("4:")


def test_beginner_selection_avoids_advanced_intervals() -> None:
    tpl = select_template(LIB, Sport.RUN, SessionKind.TEMPO, Level.BEGINNER, 30 * 60)
    assert tpl is not None
    assert "beginner" in tpl.levels


# ------------------------------------------------------------------ weekly builder


def _week(profile, phase: Phase):  # type: ignore[no-untyped-def]
    p = periodize(profile, START)
    return next(w for w in p.weeks if w.phase == phase and not w.recovery_week)


@pytest.mark.parametrize("phase", [Phase.BASE, Phase.BUILD, Phase.RACE_SPECIFIC, Phase.TAPER])
def test_hybrid_week_has_no_hard_violations(phase: Phase) -> None:
    prof = hybrid_owner_like()
    plan = build_week(prof, _week(prof, phase), LIB, CAT, STR)
    assert hard(plan.violations) == [], plan.violations
    assert {Sport.SWIM, Sport.BIKE, Sport.RUN} <= {s.sport for s in plan.sessions}
    for w in plan.workouts:
        assert w.session.duration_s > 0
        assert w.workout is not None or w.strength is not None


def test_hybrid_base_keeps_three_strength_sessions_spread() -> None:
    prof = hybrid_owner_like()
    plan = build_week(prof, _week(prof, Phase.BASE), LIB, CAT, STR)
    strength = [s for s in plan.sessions if s.sport == Sport.STRENGTH]
    assert len(strength) == 3
    days = sorted(s.local_date for s in strength)
    assert len(set(days)) == 3


def test_race_specific_reduces_strength_to_maintenance() -> None:
    prof = hybrid_owner_like()
    plan = build_week(prof, _week(prof, Phase.RACE_SPECIFIC), LIB, CAT, STR)
    strength = [w for w in plan.workouts if w.session.sport == Sport.STRENGTH]
    assert 1 <= len(strength) <= 2
    assert all(w.strength and w.strength.template_key == "maintenance_short" for w in strength)
    assert "STRENGTH_REDUCED_FOR_PHASE" in plan.reason_codes


def test_heavy_lower_never_lands_the_day_before_key_run() -> None:
    prof = hybrid_owner_like()
    for phase in (Phase.BASE, Phase.BUILD):
        plan = build_week(prof, _week(prof, phase), LIB, CAT, STR)
        heavy = [s for s in plan.sessions if s.strength and s.strength.lower == Demand.HIGH]
        key_runs = [
            s
            for s in plan.sessions
            if s.sport == Sport.RUN and (s.key or s.kind == SessionKind.LONG)
        ]
        for h in heavy:
            for r in key_runs:
                assert (r.local_date - h.local_date).days != 1, (h, r)


def test_brick_follows_long_ride_same_day_in_build() -> None:
    prof = hybrid_owner_like()
    plan = build_week(prof, _week(prof, Phase.BUILD), LIB, CAT, STR)
    bricks = [s for s in plan.sessions if s.kind == SessionKind.BRICK]
    longs = {
        s.local_date: s
        for s in plan.sessions
        if s.sport == Sport.BIKE and s.kind == SessionKind.LONG
    }
    for b in bricks:
        assert b.local_date in longs
        long_start = longs[b.local_date].start_local
        assert b.start_local is not None
        assert long_start is not None
        assert b.start_local > long_start


def test_beginner_week_respects_rest_days_and_quality_cap() -> None:
    prof = beginner_sprint()
    plan = build_week(prof, _week(prof, Phase.BASE), LIB, CAT, STR)
    assert all(s.local_date.weekday() not in prof.preferred_rest_days for s in plan.sessions)
    assert hard(plan.violations) == [], plan.violations
    assert sum(1 for s in plan.sessions if s.kind in {SessionKind.THRESHOLD, SessionKind.VO2}) == 0


def test_same_inputs_same_plan() -> None:
    prof = hybrid_owner_like()
    wk = _week(prof, Phase.BUILD)
    a = build_week(prof, wk, LIB, CAT, STR)
    b = build_week(prof, wk, LIB, CAT, STR)
    assert a.sessions == b.sessions


def test_long_sessions_have_fueling_notes() -> None:
    prof = hybrid_owner_like()
    plan = build_week(prof, _week(prof, Phase.BUILD), LIB, CAT, STR)
    for w in plan.workouts:
        if w.workout and w.session.duration_s >= 90 * 60:
            assert w.fueling and "carbohydrate" in w.fueling


# ------------------------------------------------------------------ validators on external plans


def test_external_plan_heavy_legs_before_intervals_is_flagged() -> None:
    prof = hybrid_owner_like()
    mon = START
    sessions = [
        PlannedSession(
            "gym",
            Sport.STRENGTH,
            SessionKind.STRENGTH,
            mon,
            3600,
            time(18),
            strength=StrengthDemand(Demand.HIGH, Demand.MODERATE),
            source=PlanSource.EXTERNAL_IMPORT,
        ),
        PlannedSession(
            "run",
            Sport.RUN,
            SessionKind.THRESHOLD,
            mon + timedelta(days=1),
            3000,
            time(6),
            key=True,
            source=PlanSource.EXTERNAL_IMPORT,
        ),
    ]
    v = validate_week(sessions, prof, ValidationContext())
    assert any(x.code == "STRENGTH_LOWER_BEFORE_KEY_RUN" for x in hard(v))


def test_restricted_knee_blocks_running() -> None:
    prof = hybrid_owner_like()
    run = PlannedSession("r", Sport.RUN, SessionKind.EASY, START, 1800, time(6))
    v = validate_week([run], prof, ValidationContext(restricted_areas=frozenset({"knee"})))
    assert any(x.code == "PLAN_CONFLICTS_WITH_RESTRICTION" for x in v)


@pytest.mark.parametrize("persona", [hybrid_owner_like, beginner_sprint])
def test_every_generated_week_has_no_hard_violations(persona) -> None:  # type: ignore[no-untyped-def]
    """Regression: full-season generation for each persona must validate cleanly."""
    prof = persona()
    for wk in periodize(prof, START).weeks:
        plan = build_week(prof, wk, LIB, CAT, STR)
        assert hard(plan.violations) == [], (wk.index, plan.violations)
        for w in plan.workouts:
            if w.workout:
                assert w.workout.duration_s <= w.session.duration_s

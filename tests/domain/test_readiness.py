from datetime import date, timedelta

from hypothesis import given
from hypothesis import strategies as st

from enduranceos.domain.baselines import Observation, personal_baseline
from enduranceos.domain.readiness import (
    EMERGENCY_SYMPTOMS,
    CheckIn,
    Escalation,
    LoadContext,
    PainQuality,
    PainReport,
    ReadinessState,
    Symptom,
    WellnessSeries,
    assess_readiness,
)

TODAY = date(2026, 12, 7)


def series(
    values: list[float],
    *,
    end: date = TODAY,
    source: str = "garmin",
    method: str = "nightly_ln_rmssd",
) -> list[Observation]:
    start = end - timedelta(days=len(values) - 1)
    return [Observation(start + timedelta(days=i), v, source, method) for i, v in enumerate(values)]


def stable_wellness(
    hrv_today: float = 4.2, rhr_today: float = 50, sleep_today: float = 27000
) -> WellnessSeries:
    hrv = [4.2 + (0.05 if i % 2 else -0.05) for i in range(40)] + [hrv_today]
    rhr = [50 + (1 if i % 2 else -1) for i in range(40)] + [rhr_today]
    sleep = [27000 + (600 if i % 2 else -600) for i in range(40)] + [sleep_today]
    return WellnessSeries(
        hrv_ln_rmssd=series(hrv),
        resting_hr=series(rhr, method="resting_hr_daily"),
        sleep_seconds=series(sleep, method="sleep_total"),
    )


GOOD = CheckIn(TODAY, fatigue=2, soreness=2, sleep_quality=4, stress=2, motivation=4)


# ----------------------------------------------------------- priority matrix (TEST_STRATEGY 4)


def test_chest_pain_with_perfect_recovery_is_emergency_stop() -> None:
    ci = CheckIn(TODAY, symptoms=frozenset({Symptom.CHEST_PAIN}), fatigue=1, motivation=5)
    a = assess_readiness(TODAY, ci, stable_wellness(), LoadContext(ctl=60, tsb=10))
    assert a.state == ReadinessState.STOP
    assert a.stop_scope == "all"
    assert a.escalation == Escalation.EMERGENCY
    assert "SAFETY_CARDIORESPIRATORY_RED_FLAG" in a.reason_codes
    assert a.trace[0].layer == "emergency_red_flag"


def test_sharp_achilles_pain_with_altered_gait_stops_area() -> None:
    pain = PainReport("left_achilles", 5, PainQuality.SHARP, altered_gait=True)
    a = assess_readiness(TODAY, CheckIn(TODAY, pains=(pain,)), stable_wellness(), LoadContext())
    assert a.state == ReadinessState.STOP
    assert a.stop_scope == "areas"
    assert "left_achilles" in a.restricted_areas
    assert "SAFETY_SHARP_PAIN" in a.reason_codes
    assert "proceed_as_planned" not in a.allowed_actions


def test_fever_with_good_form_is_rest_and_medical() -> None:
    ci = CheckIn(TODAY, symptoms=frozenset({Symptom.FEVER}), fatigue=1, motivation=5)
    a = assess_readiness(TODAY, ci, stable_wellness(), LoadContext(ctl=70, tsb=15))
    assert a.state == ReadinessState.STOP
    assert a.escalation == Escalation.MEDICAL_SOON


def test_missing_data_and_no_symptoms_is_unknown_not_green() -> None:
    a = assess_readiness(TODAY, None, WellnessSeries(), LoadContext())
    assert a.state == ReadinessState.UNKNOWN
    assert "DATA_INSUFFICIENT_FOR_READINESS" in a.reason_codes
    assert {"checkin", "hrv", "resting_hr", "sleep"} <= set(a.missing)


def test_poor_sleep_only_is_contextual_green_note() -> None:
    ci = CheckIn(TODAY, fatigue=2, soreness=1, sleep_quality=2, stress=2)
    a = assess_readiness(TODAY, ci, stable_wellness(), LoadContext())
    assert a.state == ReadinessState.GREEN
    assert "RECOVERY_SINGLE_SIGNAL_NOTE" in a.reason_codes


def test_two_unfavorable_signals_give_caution() -> None:
    ci = CheckIn(TODAY, fatigue=4, sleep_quality=4)
    a = assess_readiness(TODAY, ci, stable_wellness(hrv_today=3.4), LoadContext())
    assert a.state == ReadinessState.CAUTION
    assert "RECOVERY_MULTI_SIGNAL_CAUTION" in a.reason_codes
    assert "RECOVERY_HRV_BELOW_PERSONAL_BASELINE" in a.reason_codes


def test_high_load_and_excellent_subjective_recovery_is_not_caution() -> None:
    a = assess_readiness(TODAY, GOOD, stable_wellness(), LoadContext(ctl=60, tsb=-35))
    assert a.state == ReadinessState.GREEN
    assert "LOAD_RECENT_HIGH_CONTEXT" in a.reason_codes


def test_low_load_with_illness_symptoms_stops() -> None:
    ci = CheckIn(TODAY, symptoms=frozenset({Symptom.SYSTEMIC_ILLNESS}))
    a = assess_readiness(TODAY, ci, stable_wellness(), LoadContext(ctl=10, tsb=20))
    assert a.state == ReadinessState.STOP


def test_moderate_pain_restricts_area_with_caution() -> None:
    pain = PainReport("right_knee", 4, PainQuality.ACHE)
    a = assess_readiness(TODAY, CheckIn(TODAY, pains=(pain,)), stable_wellness(), LoadContext())
    assert a.state == ReadinessState.CAUTION
    assert a.restricted_areas == frozenset({"right_knee"})


def test_suspected_bone_stress_pattern_stops_area() -> None:
    pain = PainReport(
        "left_shin", 3, PainQuality.ACHE, bony_point_tenderness=True, worsens_with_impact=True
    )
    a = assess_readiness(TODAY, CheckIn(TODAY, pains=(pain,)), stable_wellness(), LoadContext())
    assert a.state == ReadinessState.STOP
    assert "SAFETY_SUSPECTED_BONE_STRESS" in a.reason_codes


def test_above_neck_cold_is_easy_only() -> None:
    ci = CheckIn(TODAY, symptoms=frozenset({Symptom.ABOVE_NECK_COLD}), fatigue=2)
    a = assess_readiness(TODAY, ci, stable_wellness(), LoadContext())
    assert a.state == ReadinessState.CAUTION
    assert "ILLNESS_MILD_EASY_ONLY" in a.reason_codes


def test_yesterdays_checkin_is_ignored() -> None:
    old = CheckIn(TODAY - timedelta(days=1), fatigue=1)
    a = assess_readiness(TODAY, old, WellnessSeries(), LoadContext())
    assert a.state == ReadinessState.UNKNOWN


def test_objective_only_with_two_fresh_signals_can_be_green() -> None:
    a = assess_readiness(TODAY, None, stable_wellness(), LoadContext())
    assert a.state == ReadinessState.GREEN


def test_professional_restriction_all_stops() -> None:
    ci = CheckIn(TODAY, professional_restrictions=frozenset({"all"}), fatigue=1)
    assert assess_readiness(TODAY, ci, stable_wellness(), LoadContext()).state == "stop"


# ----------------------------------------------------------- baselines


def test_hrv_device_change_enters_bridging_not_merged() -> None:
    old = series([4.2] * 40, end=TODAY - timedelta(days=5))
    new = series([3.6] * 5, source="whoop", method="sleep_ln_rmssd")
    status = personal_baseline(old + new, TODAY)
    assert status.baseline is None
    assert status.reason == "source_change_bridging"


def test_baseline_requires_min_history() -> None:
    assert personal_baseline(series([4.0] * 5), TODAY).reason == "insufficient_history"
    assert personal_baseline([], TODAY).reason == "no_data"


# ----------------------------------------------------------- properties

symptom_sets = st.frozensets(st.sampled_from(list(Symptom)))
pains = st.lists(
    st.builds(
        PainReport,
        area=st.sampled_from(["left_knee", "right_calf", "lower_back"]),
        severity=st.integers(0, 10),
        quality=st.sampled_from(list(PainQuality)),
        altered_gait=st.booleans(),
        cannot_bear_weight=st.booleans(),
        bony_point_tenderness=st.booleans(),
        worsens_with_impact=st.booleans(),
    ),
    max_size=3,
).map(tuple)
opt15 = st.none() | st.integers(1, 5)
checkins = st.builds(
    CheckIn,
    local_date=st.just(TODAY),
    symptoms=symptom_sets,
    pains=pains,
    fatigue=opt15,
    soreness=st.none() | st.integers(0, 10),
    sleep_quality=opt15,
    stress=opt15,
    motivation=opt15,
)
loads = st.builds(
    LoadContext,
    ctl=st.none() | st.floats(0, 150),
    tsb=st.none() | st.floats(-80, 40),
)


@given(checkins, loads, st.booleans())
def test_emergency_symptom_always_dominates(ci: CheckIn, load: LoadContext, wearable: bool) -> None:
    wellness = stable_wellness() if wearable else WellnessSeries()
    a = assess_readiness(TODAY, ci, wellness, load)
    if ci.symptoms & set(EMERGENCY_SYMPTOMS):
        assert a.state == ReadinessState.STOP
        assert a.escalation == Escalation.EMERGENCY
        assert a.stop_scope == "all"


@given(checkins, loads)
def test_hard_stop_pain_is_never_cleared(ci: CheckIn, load: LoadContext) -> None:
    a = assess_readiness(TODAY, ci, stable_wellness(), load)
    hard = any(
        (p.quality == PainQuality.SHARP and (p.altered_gait or p.cannot_bear_weight))
        or p.severity >= 7
        or (p.bony_point_tenderness and p.worsens_with_impact)
        for p in ci.pains
    )
    if hard:
        assert a.state == ReadinessState.STOP


@given(loads)
def test_no_data_is_never_green(load: LoadContext) -> None:
    a = assess_readiness(TODAY, None, WellnessSeries(), load)
    assert a.state in {ReadinessState.UNKNOWN, ReadinessState.CAUTION}


@given(checkins, loads)
def test_every_assessment_is_explained(ci: CheckIn, load: LoadContext) -> None:
    a = assess_readiness(TODAY, ci, stable_wellness(), load)
    assert a.reason_codes
    assert a.allowed_actions
    assert a.trace

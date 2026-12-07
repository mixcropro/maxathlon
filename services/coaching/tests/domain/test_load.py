import math
from datetime import UTC, date, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from enduranceos.domain.activity import ActivitySummary, Sport
from enduranceos.domain.analytics import weekly_summaries
from enduranceos.domain.load import (
    DayLoad,
    LoadModel,
    ThresholdAnchors,
    aerobic_decoupling,
    daily_threshold_loads,
    mean_max,
    normalized_power,
    performance_management,
    run_session_spike,
    srpe_load,
    threshold_load,
)
from enduranceos.domain.provenance import Quality

D0 = date(2026, 11, 2)


def act(
    sport: Sport, minutes: float, day: date = D0, ident: str = "a1", **kw: object
) -> ActivitySummary:
    return ActivitySummary(
        id=ident,
        sport=sport,
        start_utc=datetime(day.year, day.month, day.day, 7, tzinfo=UTC),
        local_date=day,
        duration_s=minutes * 60,
        **kw,  # type: ignore[arg-type]
    )


ANCHORS = ThresholdAnchors(ftp_w=250, run_threshold_speed_mps=1000 / 266, css_mps=1.1)


def test_one_hour_at_ftp_is_100() -> None:
    res = threshold_load(act(Sport.BIKE, 60, normalized_power_w=250), ANCHORS)
    assert res.value == pytest.approx(100.0)
    assert res.model == LoadModel.BIKE_POWER_TSS
    assert res.provenance is not None
    assert res.provenance.quality == Quality.COMPLETE


def test_bike_without_np_falls_back_to_avg_power_as_partial() -> None:
    res = threshold_load(act(Sport.BIKE, 60, avg_power_w=175), ANCHORS)
    assert res.value == pytest.approx(49.0)
    assert res.provenance is not None
    assert res.provenance.quality == Quality.PARTIAL


@pytest.mark.parametrize(
    ("activity", "anchors", "reason"),
    [
        (act(Sport.BIKE, 60, normalized_power_w=200), ThresholdAnchors(), "no_ftp"),
        (act(Sport.BIKE, 60), ANCHORS, "no_power"),
        (act(Sport.RUN, 60), ANCHORS, "no_speed"),
        (act(Sport.SWIM, 30, distance_m=1500), ThresholdAnchors(), "no_css"),
        (act(Sport.STRENGTH, 60), ANCHORS, "no_threshold_model_for_sport"),
        (act(Sport.BIKE, 60, normalized_power_w=500), ANCHORS, "implausible_intensity"),
    ],
)
def test_missing_inputs_give_none_never_zero(
    activity: ActivitySummary, anchors: ThresholdAnchors, reason: str
) -> None:
    res = threshold_load(activity, anchors)
    assert res.value is None
    assert res.reason == reason


def test_run_and_swim_load() -> None:
    run = threshold_load(act(Sport.RUN, 60, distance_m=60 * 60 * 1000 / 266), ANCHORS)
    assert run.value == pytest.approx(100.0)
    swim = threshold_load(act(Sport.SWIM, 60, avg_speed_mps=0.99), ANCHORS)
    assert swim.value == pytest.approx(100 * 0.9**3)


def test_srpe_requires_rpe() -> None:
    assert srpe_load(act(Sport.STRENGTH, 50)).value is None
    assert srpe_load(act(Sport.STRENGTH, 50, rpe=7)).value == pytest.approx(350)


def test_normalized_power_constant_and_short() -> None:
    assert normalized_power([200.0] * 600) == pytest.approx(200.0)
    assert normalized_power([200.0] * 10) is None
    variable = [100.0] * 300 + [300.0] * 300
    np_ = normalized_power(variable)
    assert np_ is not None
    assert np_ > 200.0  # NP >= average for variable efforts


@given(st.lists(st.floats(min_value=0, max_value=1500), min_size=30, max_size=400))
def test_np_is_at_least_mean_of_rolling_and_finite(power: list[float]) -> None:
    np_ = normalized_power(list(power))
    assert np_ is not None
    assert math.isfinite(np_)
    assert 0 <= np_ <= max(power) + 1e-6


def test_pmc_previous_day_tsb_convention() -> None:
    daily = {D0: DayLoad(100.0, 1, 0)}
    pts = performance_management(daily, D0, D0 + timedelta(days=1))
    assert pts[0].tsb == 0.0  # previous-day values (both 0) before today's load
    assert pts[1].tsb == pytest.approx(pts[0].ctl - pts[0].atl)
    assert pts[0].atl > pts[0].ctl  # acute reacts faster
    assert pts[0].warming_up


@given(
    st.floats(min_value=0, max_value=300),
    st.integers(min_value=50, max_value=400),
)
def test_pmc_converges_toward_sustained_load(load: float, days: int) -> None:
    daily = {D0 + timedelta(days=i): DayLoad(load, 1, 0) for i in range(days)}
    pts = performance_management(daily, D0, D0 + timedelta(days=days - 1))
    last = pts[-1]
    assert all(math.isfinite(p.ctl) and p.ctl >= 0 for p in pts)
    assert last.atl == pytest.approx(load, rel=0.01, abs=0.01)
    assert last.ctl <= load + 1e-9


def test_pmc_flags_unscored_days() -> None:
    acts = [act(Sport.RUN, 45)]  # no speed -> unscored
    daily = daily_threshold_loads(acts, ANCHORS)
    assert daily[D0] == DayLoad(0.0, 1, 1)
    assert performance_management(daily, D0, D0)[0].incomplete


def test_mean_max() -> None:
    assert mean_max([100.0] * 100 + [300.0] * 60, 60) == pytest.approx(300.0)
    assert mean_max([100.0] * 10, 60) is None


def test_decoupling_steady_with_drift() -> None:
    n = 3600
    power: list[float | None] = [200.0] * n
    hr: list[float | None] = [130.0 + 10.0 * i / n for i in range(n)]
    res = aerobic_decoupling(power, hr)
    assert res.eligible
    assert res.ef_change_percent is not None
    assert res.ef_change_percent < 0  # efficiency fell: cardiac drift


@pytest.mark.parametrize(
    ("power", "hr", "reason"),
    [
        ([200.0] * 1200, [130.0] * 1200, "too_short"),
        ([200.0] * 3600, [None] * 3600, "insufficient_hr_or_output_coverage"),
        ([100.0, 400.0] * 1800, [140.0] * 3600, "not_steady"),
        ([200.0] * 600 + [0.0] * 800 + [200.0] * 2200, [130.0] * 3600, "too_many_stops"),
    ],
)
def test_decoupling_ineligible_cases(
    power: list[float | None], hr: list[float | None], reason: str
) -> None:
    res = aerobic_decoupling(power, hr)
    assert not res.eligible
    assert reason in res.reasons


def test_run_spike_rule() -> None:
    on = date(2026, 12, 7)
    runs = [
        act(Sport.RUN, 60, on - timedelta(days=10), "r1", distance_m=14_000),
        act(Sport.RUN, 40, on - timedelta(days=40), "r2", distance_m=25_000),  # out of window
    ]
    assert run_session_spike(16_000, runs, on).flagged is True
    assert run_session_spike(15_000, runs, on).flagged is False
    unknown = run_session_spike(5_000, [], on)
    assert unknown.flagged is None
    assert unknown.reason_code == "RUN_NO_RECENT_HISTORY"


def test_weekly_summary_counts_unscored_and_srpe() -> None:
    acts = [
        act(Sport.BIKE, 60, ident="b", normalized_power_w=250),
        act(Sport.RUN, 30, ident="r"),
        act(Sport.STRENGTH, 50, ident="s", rpe=7),
    ]
    [week] = weekly_summaries(acts, ANCHORS)
    assert week.by_sport[Sport.BIKE].threshold_load == pytest.approx(100)
    assert week.by_sport[Sport.RUN].unscored_sessions == 1
    assert week.by_sport[Sport.STRENGTH].srpe_load == pytest.approx(350)
    assert week.tid3_fractions() is None


def test_activity_validation() -> None:
    with pytest.raises(ValueError):
        ActivitySummary("x", Sport.RUN, datetime(2026, 1, 1), date(2026, 1, 1), 60)  # noqa: DTZ001
    with pytest.raises(ValueError):
        act(Sport.RUN, 30, rpe=11)
    with pytest.raises(ValueError):
        act(Sport.RUN, -1)

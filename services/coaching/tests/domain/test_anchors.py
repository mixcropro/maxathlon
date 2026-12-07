from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from enduranceos.domain.anchors import (
    POWER_ZONES_7,
    Anchor,
    AnchorType,
    estimate_css,
    estimate_ftp_from_20min,
    estimate_run_anchors_from_race,
    race_time_for_vdot,
    riegel_predict,
    run_training_paces,
    select_anchor,
    vdot_from_race,
)
from enduranceos.domain.provenance import Freshness, Provenance, ProvenanceKind
from enduranceos.domain.units import format_pace_per_km, parse_duration

TODAY = date(2026, 12, 7)


def test_vdot_golden_values_match_daniels_tables() -> None:
    # Daniels table (run-r.org/vdot-chart, retrieved 2026-12-07): VDOT 50 = 5k 19:56, 10k 41:20;
    # VDOT 47 = 10k 43:34.
    assert vdot_from_race(10_000, parse_duration("41:20")) == pytest.approx(50.0, abs=0.2)
    assert vdot_from_race(5_000, parse_duration("19:56")) == pytest.approx(50.0, abs=0.2)
    assert vdot_from_race(10_000, parse_duration("43:34")) == pytest.approx(47.0, abs=0.2)


def test_vdot_50_training_paces_match_table() -> None:
    # Same table: VDOT 50 -> E 5:07-5:38, M 4:31, T 4:15, I 3:54 per km. Tolerance 3 s/km.
    paces = run_training_paces(50.0)

    def s_per_km(mps: float) -> float:
        return 1000 / mps

    assert s_per_km(paces.threshold) == pytest.approx(255, abs=3)
    assert s_per_km(paces.interval) == pytest.approx(234, abs=3)
    assert s_per_km(paces.marathon) == pytest.approx(271, abs=3)
    assert s_per_km(paces.easy[1]) == pytest.approx(307, abs=5)
    assert s_per_km(paces.easy[0]) == pytest.approx(338, abs=5)
    assert s_per_km(paces.repetition) == pytest.approx(219, abs=3)


def test_vdot_50_threshold_pace_matches_table() -> None:
    paces = run_training_paces(50.0)
    assert format_pace_per_km(paces.threshold) == "4:15/km"
    assert paces.easy[0] < paces.easy[1] < paces.marathon < paces.threshold < paces.interval


def test_regression_owner_10k_4_19_per_km() -> None:
    """Owner-reported 10k at 4:19/km (43:10). Estimates only, labelled as such."""
    vdot, threshold = estimate_run_anchors_from_race(10_000, 43 * 60 + 10, TODAY, "race:owner-10k")
    assert vdot.value == pytest.approx(47.5, abs=0.3)
    assert format_pace_per_km(threshold.value) in {"4:25/km", "4:26/km", "4:27/km"}
    assert vdot.provenance.kind == ProvenanceKind.ESTIMATED
    assert threshold.provenance.source_refs == ("race:owner-10k",)
    assert not threshold.confirmed_by_athlete
    assert threshold.provenance.limitations


@given(st.floats(min_value=30.0, max_value=80.0), st.sampled_from([3000, 5000, 10000, 21097.5]))
def test_vdot_round_trip(vdot: float, distance: float) -> None:
    t = race_time_for_vdot(vdot, distance)
    assert vdot_from_race(distance, t) == pytest.approx(vdot, rel=1e-6)


@given(st.floats(min_value=30.0, max_value=80.0))
def test_longer_race_is_slower_for_same_vdot(vdot: float) -> None:
    assert 10000 / race_time_for_vdot(vdot, 10000) < 5000 / race_time_for_vdot(vdot, 5000)


@pytest.mark.parametrize(("distance", "time"), [(800, 120), (50_000, 15000), (10_000, 0)])
def test_vdot_rejects_out_of_model_inputs(distance: float, time: float) -> None:
    with pytest.raises(ValueError):
        vdot_from_race(distance, time)


def test_vdot_rejects_unit_mistakes() -> None:
    with pytest.raises(ValueError, match="implausible"):
        vdot_from_race(10_000, 43.17)  # minutes passed as seconds


def test_riegel_half_marathon_from_10k() -> None:
    assert riegel_predict(2590, 10_000, 21_097.5) == pytest.approx(5717, abs=5)


def test_ftp_and_css_estimators() -> None:
    ftp = estimate_ftp_from_20min(260, TODAY)
    assert ftp.value == pytest.approx(247)
    assert ftp.provenance.kind == ProvenanceKind.ESTIMATED
    css = estimate_css(t400_s=360, t200_s=170, on=TODAY)
    assert css.value == pytest.approx(200 / 190)
    with pytest.raises(ValueError):
        estimate_css(t400_s=160, t200_s=170, on=TODAY)


def test_power_zone_lookup() -> None:
    assert POWER_ZONES_7.zone_for(150, 250).label.startswith("Z2")
    assert POWER_ZONES_7.zone_for(250, 250).label.startswith("Z4")
    assert POWER_ZONES_7.zone_for(400, 250).label.startswith("Z7")


def _anchor(value: float, on: date, method: str, kind: ProvenanceKind) -> Anchor:
    return Anchor(AnchorType.FTP, value, method, on, Provenance(kind, "test"))


def test_select_anchor_prefers_fresh_measured_over_unconfirmed_estimate() -> None:
    tested = _anchor(240, date(2026, 11, 1), "field_test", ProvenanceKind.MEASURED)
    estimate = _anchor(260, date(2026, 12, 1), "estimate", ProvenanceKind.ESTIMATED)
    assert select_anchor([estimate, tested], AnchorType.FTP, TODAY) is tested


def test_select_anchor_uses_estimate_when_test_is_stale() -> None:
    old = _anchor(240, date(2025, 1, 1), "field_test", ProvenanceKind.MEASURED)
    estimate = _anchor(260, date(2026, 12, 1), "estimate", ProvenanceKind.ESTIMATED)
    assert old.freshness(TODAY) == Freshness.STALE
    assert select_anchor([old, estimate], AnchorType.FTP, TODAY) is estimate


def test_select_anchor_missing_is_none_and_ignores_future() -> None:
    future = _anchor(240, date(2027, 1, 1), "field_test", ProvenanceKind.MEASURED)
    assert select_anchor([future], AnchorType.FTP, TODAY) is None
    assert select_anchor([], AnchorType.CSS, TODAY) is None

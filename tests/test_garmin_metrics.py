"""Garmin activity metrics mapping (total vs active duration, kcal, load, TE, maxHR, sport stats)."""

from collections.abc import Iterator
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from enduranceos import db, security
from enduranceos.domain.activity import Sport
from enduranceos.integrations.garmin import GarminClient, map_activity
from enduranceos.services.sync import sync_garmin
from tests.test_app import _profile_form, signup


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_ENV", "test")
    db.reset_for_tests("sqlite://")
    from enduranceos.web.app import create_app

    yield TestClient(create_app(), headers={"origin": "http://testserver"})
    db.reset_for_tests("sqlite://")


def test_strength_and_swim_use_total_duration_and_capture_metrics() -> None:
    strength_raw = {
        "activityId": 1001,
        "activityName": "Gym A",
        "activityType": {"typeKey": "strength_training"},
        "startTimeGMT": "2026-12-07 10:00:00",
        "startTimeLocal": "2026-12-07 11:00:00",
        "duration": 3120.0,  # 52 min total
        "movingDuration": 1080.0,  # 18 min active lifting
        "averageHR": 112.0,
        "maxHR": 148.0,
        "calories": 340.0,
        "activityTrainingLoad": 55.0,
        "aerobicTrainingEffect": 2.1,
        "anaerobicTrainingEffect": 1.4,
        "trainingEffectLabel": "STRENGTH",
        "totalSets": 18,
        "totalReps": 162,
    }
    m = map_activity(strength_raw)
    assert m is not None
    assert m.summary.sport == Sport.STRENGTH
    assert m.summary.duration_s == 3120.0
    assert m.metrics["moving_duration_s"] == 1080.0
    assert m.metrics["calories"] == 340.0
    assert m.metrics["max_hr_bpm"] == 148.0
    assert m.metrics["garmin_load"] == 55.0
    assert m.metrics["aerobic_te"] == 2.1
    assert m.metrics["anaerobic_te"] == 1.4
    assert m.metrics["total_sets"] == 18
    assert m.metrics["total_reps"] == 162

    swim_raw = {
        "activityId": 1002,
        "activityName": "Pool Swim",
        "activityType": {"typeKey": "lap_swimming"},
        "startTimeGMT": "2026-12-07 07:00:00",
        "duration": 2700.0,  # 45 min total
        "movingDuration": 2100.0,  # 35 min swimming
        "distance": 1700.0,
        "averageHR": 127.0,
        "maxHR": 154.0,
        "calories": 420.0,
        "averageSwolf": 34.0,
    }
    sw = map_activity(swim_raw)
    assert sw is not None
    assert sw.summary.sport == Sport.SWIM
    assert sw.summary.duration_s == 2700.0
    assert sw.metrics["swolf"] == 34.0


def test_day_page_renders_garmin_metrics(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    signup(client)
    client.post("/onboarding", data=_profile_form())

    now_str = datetime.combine(today, datetime.min.time()).strftime("%Y-%m-%d 10:00:00")
    monkeypatch.setattr(
        GarminClient,
        "activities",
        lambda self, start, end, limit=100: [
            {
                "activityId": 555,
                "activityName": "Gym A",
                "activityType": {"typeKey": "strength_training"},
                "startTimeGMT": now_str,
                "startTimeLocal": now_str,
                "duration": 3120.0,
                "movingDuration": 1080.0,
                "averageHR": 112.0,
                "maxHR": 148.0,
                "calories": 340.0,
                "activityTrainingLoad": 55.0,
                "aerobicTrainingEffect": 2.1,
                "anaerobicTrainingEffect": 1.4,
                "totalSets": 18,
                "totalReps": 162,
            }
        ],
    )
    monkeypatch.setattr(GarminClient, "hrv", lambda self, start, end: [])
    monkeypatch.setattr(GarminClient, "sleep", lambda self, start, end: [])
    monkeypatch.setattr(GarminClient, "daily_summaries", lambda self, start, end: [])

    with db.session() as s:
        u = s.query(db.User).one()
        u.garmin_key_encrypted = security.encrypt("fake-garmin-key")
        sync_garmin(s, u, today=today)

    page = client.get(f"/day/{today.isoformat()}").text
    assert "52 min (18 min active)" in page
    assert "18 sets / 162 reps" in page
    assert "HR 112 (max 148)" in page
    assert "340 kcal" in page
    assert "Load 55" in page
    assert "TE 2.1/1.4" in page

    week_page = client.get(f"/calendar?view=week&start={today.isoformat()}").text
    assert "340 kcal" in week_page
    assert "Load 55" in week_page
    assert "Strength" in week_page


def test_settings_30_day_resync_uses_30_day_window(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    seen: list[int] = []
    monkeypatch.setattr(
        GarminClient, "activities", lambda self, s, e, limit=100: seen.append((e - s).days) or []
    )
    monkeypatch.setattr(GarminClient, "hrv", lambda self, s, e: [])
    monkeypatch.setattr(GarminClient, "sleep", lambda self, s, e: [])
    monkeypatch.setattr(GarminClient, "daily_summaries", lambda self, s, e: [])
    with db.session() as s:
        u = s.query(db.User).one()
        u.garmin_key_encrypted = security.encrypt("fake-garmin-key")
    resp = client.post("/sync", data={"days": "30"})
    assert resp.status_code == 200
    assert seen == [30]


def test_garmin_consumed_kcal_and_multi_long_days(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    signup(client)
    form = _profile_form()
    form["preferred_long_days"] = ["5", "6"]  # type: ignore[assignment]
    client.post("/onboarding", data=form)

    monkeypatch.setattr(GarminClient, "activities", lambda self, s, e, limit=100: [])
    monkeypatch.setattr(GarminClient, "hrv", lambda self, s, e: [])
    monkeypatch.setattr(GarminClient, "sleep", lambda self, s, e: [])
    monkeypatch.setattr(
        GarminClient,
        "daily_summaries",
        lambda self, s, e: [{"calendarDate": today.isoformat(), "consumedKilocalories": 2580}],
    )
    with db.session() as s:
        u = s.query(db.User).one()
        u.garmin_key_encrypted = security.encrypt("fake-garmin-key")
        sync_garmin(s, u, today=today)

    nut = client.get("/nutrition").text
    assert "2580 kcal" in nut
    from enduranceos.services.profile import latest_profile

    with db.session() as s:
        u = s.query(db.User).one()
        prof = latest_profile(s, u.id)
        assert prof is not None and prof.preferred_long_days == [5, 6]

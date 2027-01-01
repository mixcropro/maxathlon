"""Automatic daily nutrition sync (kcal, carbs, protein, fat) from Intervals.icu wellness."""

from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient

from maxathlon import db, security
from maxathlon.integrations.intervals import IntervalsClient, map_wellness
from maxathlon.services.sync import sync_intervals
from tests.test_app import _profile_form, signup


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_ENV", "test")
    db.reset_for_tests("sqlite://")
    from maxathlon.web.app import create_app

    yield TestClient(create_app(), headers={"origin": "http://testserver"})
    db.reset_for_tests("sqlite://")


def test_map_wellness_extracts_nutrition_and_ignores_invalid() -> None:
    d1 = date(2026, 12, 7)
    d2 = date(2026, 12, 8)
    mapped = map_wellness(
        [
            {
                "id": d1.isoformat(),
                "kcalConsumed": 2450,
                "carbohydrates": 280.4,
                "protein": 165.2,
                "fat": 72.8,
            },
            {
                "id": d2.isoformat(),
                "kcalConsumed": -100,  # invalid
                "carbohydrates": None,
                "protein": 9999,  # out of bounds
                "fat": 60,
            },
            {"id": "2026-12-09"},  # no nutrition fields
        ]
    )
    assert mapped.nutrition[d1].kcal == 2450
    assert mapped.nutrition[d1].carbs_g == 280.4
    assert mapped.nutrition[d1].protein_g == 165.2
    assert mapped.nutrition[d1].fat_g == 72.8
    assert mapped.nutrition[d2].kcal is None
    assert mapped.nutrition[d2].protein_g is None
    assert mapped.nutrition[d2].fat_g == 60.0
    assert date(2026, 12, 9) not in mapped.nutrition


def test_intervals_nutrition_sync_renders_and_isolates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    signup(client)
    client.post("/onboarding", data=_profile_form())

    monkeypatch.setattr(IntervalsClient, "activities", lambda self, oldest, newest: [])
    monkeypatch.setattr(IntervalsClient, "events", lambda self, oldest, newest: [])
    monkeypatch.setattr(
        IntervalsClient,
        "wellness",
        lambda self, oldest, newest: [
            {
                "id": today.isoformat(),
                "kcalConsumed": 2610,
                "carbohydrates": 310,
                "protein": 170,
                "fat": 75,
            }
        ],
    )
    with db.session() as s:
        u = s.query(db.User).one()
        u.intervals_key_encrypted = security.encrypt("fake-intervals-key")
        sync_intervals(s, u, today=today)

    nut_page = client.get("/nutrition").text
    assert "2610 kcal" in nut_page
    assert "310 g carbs" in nut_page
    assert "170 g protein" in nut_page
    assert "75 g fat" in nut_page

    day_page = client.get(f"/day/{today.isoformat()}").text
    assert "2610 kcal" in day_page
    assert "310 g carbs" in day_page

    # Cross-tenant isolation: another user does not see user 1's logged intake.
    client.post("/logout")
    signup(client, "other@example.com")
    client.post("/onboarding", data=_profile_form())
    other_nut = client.get("/nutrition").text
    assert "2610 kcal" not in other_nut
    assert "No food intake logged for today yet" in other_nut


def test_eating_disorder_flag_hides_logged_intake(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    signup(client)
    form = _profile_form()
    form["medical"] = "eating_disorder"
    client.post("/onboarding", data=form)

    monkeypatch.setattr(IntervalsClient, "activities", lambda self, oldest, newest: [])
    monkeypatch.setattr(IntervalsClient, "events", lambda self, oldest, newest: [])
    monkeypatch.setattr(
        IntervalsClient,
        "wellness",
        lambda self, oldest, newest: [
            {
                "id": today.isoformat(),
                "kcalConsumed": 1800,
                "carbohydrates": 200,
                "protein": 120,
                "fat": 55,
            }
        ],
    )
    with db.session() as s:
        u = s.query(db.User).one()
        u.intervals_key_encrypted = security.encrypt("fake-intervals-key")
        sync_intervals(s, u, today=today)

    assert "1800 kcal" not in client.get("/nutrition").text
    assert "1800 kcal" not in client.get(f"/day/{today.isoformat()}").text


def test_intervals_planned_events_sync_and_respects_removal(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    signup(client)
    client.post("/onboarding", data=_profile_form())

    monkeypatch.setattr(IntervalsClient, "activities", lambda self, oldest, newest: [])
    monkeypatch.setattr(IntervalsClient, "wellness", lambda self, oldest, newest: [])
    monkeypatch.setattr(
        IntervalsClient,
        "events",
        lambda self, oldest, newest: [
            {
                "id": "ev-901",
                "category": "WORKOUT",
                "start_date_local": f"{today.isoformat()}T00:00:00",
                "type": "VirtualRide",
                "name": "TT Speed #1",
                "moving_time": 3900,
                "icu_intensity": 77,
                "icu_training_load": 63,
                "description": "MyWhoosh Early Base",
            },
            {
                "id": "ev-note",
                "category": "NOTE",
                "start_date_local": f"{today.isoformat()}T00:00:00",
                "name": "Ignore notes",
            },
        ],
    )
    with db.session() as s:
        u = s.query(db.User).one()
        u.intervals_key_encrypted = security.encrypt("fake-intervals-key")
        sync_intervals(s, u, today=today)

    day_page = client.get(f"/day/{today.isoformat()}").text
    assert "TT Speed #1" in day_page
    assert "Ignore notes" not in day_page

    # Athlete removes the workout -> re-syncing must NOT re-add it
    from maxathlon.db import Workout

    with db.session() as s:
        w = s.query(Workout).filter(Workout.source == "intervals_icu").one()
        wid = w.id
    client.post(f"/workout/{wid}/remove")
    with db.session() as s:
        u = s.query(db.User).one()
        sync_intervals(s, u, today=today)
        assert (
            s.query(Workout).filter(Workout.source == "intervals_icu").one().status == "cancelled"
        )


def test_manual_nutrition_entry_merges_isolates_and_respects_ed_guard(client: TestClient) -> None:
    today = date.today()
    signup(client)
    client.post("/onboarding", data=_profile_form())

    # Health Connect webhook and settings card are removed.
    assert client.post("/api/nutrition", json={"kcal": 2000}).status_code == 404
    assert "Health Connect" not in client.get("/settings").text

    # Garmin total kcal merges cleanly with manually entered macros.
    with db.session() as s:
        u = s.query(db.User).one()
        s.add(db.WellnessDay(user_id=u.id, day=today, source="garmin", kcal_consumed=2300))
    client.post(
        "/nutrition/log",
        data={"kcal": "", "carbs_g": "280", "protein_g": "165", "fat_g": "70"},
    )
    nut = client.get("/nutrition").text
    assert (
        "2300 kcal" in nut and "280 g carbs" in nut and "165 g protein" in nut and "70 g fat" in nut
    )
    assert "2300 kcal" in client.get(f"/day/{today.isoformat()}").text

    # Clearing manual entry removes manual macros while preserving Garmin kcal.
    client.post("/nutrition/log", data={"action": "clear"})
    cleared = client.get("/nutrition").text
    assert "2300 kcal" in cleared and "280 g carbs" not in cleared

    # Cross-tenant isolation + eating-disorder flag hides form and blocks logging.
    client.post("/logout")
    signup(client, "other@example.com")
    ed_form = _profile_form()
    ed_form["medical"] = "eating_disorder"
    client.post("/onboarding", data=ed_form)
    other_nut = client.get("/nutrition").text
    assert "2300 kcal" not in other_nut and "/nutrition/log" not in other_nut
    client.post("/nutrition/log", data={"kcal": "1800"})
    with db.session() as s:
        other = s.query(db.User).filter(db.User.email == "other@example.com").one()
        assert s.query(db.WellnessDay).filter(db.WellnessDay.user_id == other.id).count() == 0

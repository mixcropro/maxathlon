"""End-to-end check of the whole app (in-process, no network).

Covers: registration, onboarding -> plan, dashboard, every page, adapting a workout and
accepting it (new version kept with history), check-in, guided coach, AI coach with a fake
provider, and Garmin sync using payloads shaped like Garmin's Personal API.
"""

import base64
import json
import re
import time
from collections.abc import Iterator
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from enduranceos import db

PAGES = [
    "/calendar?view=week",
    "/plan/choose",
    "/account",
    "/",
    "/calendar",
    "/progress",
    "/nutrition",
    "/race",
    "/knowledge",
    "/coach",
    "/settings",
    "/checkin",
    "/strength",
    "/knowledge/nutrition/hydration",
]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_ENV", "test")
    db.reset_for_tests("sqlite://")
    from enduranceos.web.app import create_app

    yield TestClient(create_app())
    db.reset_for_tests("sqlite://")


def onboard(c: TestClient) -> None:
    r = c.post(
        "/register",
        data={"email": "me@example.com", "password": "supersecret123", "consent": "yes"},
    )
    assert r.status_code == 200
    form: dict[str, object] = {
        "name": "Max",
        "weight_kg": "76",
        "timezone": "Europe/Zagreb",
        "swim_level": "intermediate",
        "bike_level": "intermediate",
        "run_level": "intermediate",
        "strength_experience": "intermediate",
        "goal_type": "olympic_triathlon",
        "event_date": (date.today() + timedelta(weeks=26)).isoformat(),
        "swim_hours": "1.5",
        "bike_hours": "3",
        "run_hours": "2.5",
        "longest_ride_min": "120",
        "longest_run_min": "75",
        "priority": "balanced",
        "strength_sessions": "3",
        "race_distance_km": "10",
        "race_time": "43:10",
        "ftp_20min_w": "265",
        "equipment": [
            "indoor_trainer",
            "bike",
            "pool_access",
            "barbell",
            "rack",
            "bench",
            "dumbbell",
        ],
    }
    for i in range(7):
        form[f"d{i}_am"], form[f"d{i}_pm"] = ("60", "75") if i < 5 else ("180", "60")
        form[f"d{i}_loc"] = ["outdoor", "home", "pool", "gym"]
    assert c.post("/onboarding", data=form).status_code == 200
    assert c.post("/plan/choose", data={"choice": "coach"}).status_code == 200


def test_full_flow_without_ai(client: TestClient) -> None:
    onboard(client)
    for path in PAGES:
        assert client.get(path).status_code == 200, path
    ids = sorted(
        {int(x) for x in re.findall(r"/workout/(\d+)", client.get("/calendar?view=week").text)}
    )
    assert len(ids) >= 6
    wid = ids[0]
    client.post(f"/workout/{wid}/adapt", data={"trigger": "less_time", "minutes": "30"})
    page = client.get(f"/workout/{wid}").text
    rec = re.search(r"/recommendation/(\d+)", page)
    assert rec, "suggestion should be shown before anything changes"
    client.post(f"/recommendation/{rec.group(1)}", data={"decision": "accept"})
    assert "History" in client.get(f"/workout/{wid}").text  # original version kept
    client.post("/checkin", data={"fatigue": "2", "sleep_quality": "4"})
    reply = client.post("/coach", data={"message": "What should I eat today?"}).text
    assert "carbohydrate" in reply


def test_chest_pain_checkin_stops_training(client: TestClient) -> None:
    onboard(client)
    client.post("/checkin", data={"symptoms": ["chest_pain"]})
    page = client.get("/").text
    assert "Stop / rest" in page and "emergency" in page


def test_other_users_workouts_are_not_accessible(client: TestClient) -> None:
    onboard(client)
    wid = re.search(r"/workout/(\d+)", client.get("/calendar?view=week").text).group(1)  # type: ignore[union-attr]
    client.post("/logout")
    client.post(
        "/register",
        data={"email": "other@example.com", "password": "supersecret123", "consent": "yes"},
    )
    assert "Tempo" not in client.get(f"/workout/{wid}").text
    assert client.get(f"/workout/{wid}", follow_redirects=False).status_code == 303


def _jwt(exp: float) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"x.{payload}.y"


def test_garmin_sync_feeds_readiness(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from enduranceos.integrations import garmin

    today = date.today()
    days = [today - timedelta(days=i) for i in range(40)]

    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p.endswith("/personal-api-key/token"):
            assert req.headers["authorization"] == "ApiKey test-garmin-key"
            return httpx.Response(200, text=_jwt(time.time() + 86400))
        assert req.headers["authorization"].startswith("Bearer ")
        if "activitylist" in p:
            return httpx.Response(
                200,
                json=[
                    {
                        "activityId": 111,
                        "activityName": "Morning Ride",
                        "startTimeGMT": f"{today} 05:00:00",
                        "startTimeLocal": f"{today} 06:00:00",
                        "activityType": {"typeKey": "road_biking"},
                        "duration": 3600,
                        "movingDuration": 3500,
                        "distance": 30000,
                        "averageHR": 135,
                        "avgPower": 190,
                        "normPower": 205,
                    }
                ],
            )
        if "hrv-service" in p:
            return httpx.Response(
                200,
                json={
                    "hrvSummaries": [
                        {"calendarDate": d.isoformat(), "lastNightAvg": 60 + (i % 3)}
                        for i, d in enumerate(days)
                    ]
                },
            )
        if "sleep-service" in p:
            return httpx.Response(
                200, json=[{"calendarDate": d.isoformat(), "sleepTimeSeconds": 27000} for d in days]
            )
        if "dailysummaries" in p:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "calendarDate": d.isoformat(),
                            "heartRate": {"restingValue": 48 + (i % 2)},
                            "stress": {"avgLevel": 25},
                            "bodyBattery": {"maxValue": 80},
                        }
                        for i, d in enumerate(days)
                    ]
                },
            )
        return httpx.Response(404)

    real = garmin.GarminClient
    monkeypatch.setattr(
        garmin,
        "GarminClient",
        lambda key, cached_token=None: real(
            key, cached_token=cached_token, transport=httpx.MockTransport(handler)
        ),
    )
    onboard(client)
    client.post("/plan/choose", data={"choice": "own"})  # only the session we add below
    added = client.post(
        "/workout/add",
        data={"day": today.isoformat(), "sport": "bike", "kind": "endurance", "minutes": "60"},
    ).text
    assert "Session added" in added
    client.post("/settings/connections", data={"garmin_key": "test-garmin-key"})
    msg = client.post("/sync").text
    assert "1 new activities" in msg and "workouts recognised" in msg
    day_page = client.get(f"/day/{today.isoformat()}").text
    assert "Garmin:" in day_page and "Planned 60 min" in day_page  # recognised + analysed
    assert "IF 0.81" in day_page  # NP 205 W / FTP 251.75 W (0.95 x 265 W 20-min test)
    page = client.get("/").text
    assert "HRV" in page and "Resting HR" in page and "Sleep" in page
    assert "test-garmin-key" not in client.get("/settings").text  # secrets never shown


def test_ai_coach_uses_tools_and_cannot_apply_changes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from enduranceos.ai import providers

    calls: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        calls.append(body)
        assert req.headers["authorization"] == "Bearer fake-gemini-key"
        if len(calls) == 1:  # first turn: the model asks for today's data
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "type": "function",
                                        "function": {"name": "get_today", "arguments": "{}"},
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Keep it easy today."}}],
                "usage": {"total_tokens": 42},
            },
        )

    real = providers.Provider
    monkeypatch.setattr(
        "enduranceos.ai.coach.Provider",
        lambda *a, **k: real(*a, **k, transport=httpx.MockTransport(handler)),
    )
    onboard(client)
    client.post("/settings/ai", data={"provider": "gemini", "api_key": "fake-gemini-key"})
    page = client.post("/coach", data={"message": "How am I today?"}).text
    assert "Keep it easy today." in page
    assert calls[0]["model"] == "gemini-flash-latest"
    tool_names = {t["function"]["name"] for t in calls[0]["tools"]}  # type: ignore[index]
    assert "get_today" in tool_names and not any("accept" in n or "apply" in n for n in tool_names)
    assert any(m.get("role") == "tool" for m in calls[1]["messages"])  # type: ignore[union-attr]


def test_account_export_lockout_signout_and_delete(client: TestClient) -> None:
    onboard(client)
    export = client.get("/account/export")
    assert export.status_code == 200
    body = export.json()
    assert body["format"] == "enduranceos-export-v1" and body["workouts"]
    assert "password_hash" not in json.dumps(body) and "garmin_key_encrypted" not in json.dumps(
        body
    )

    # sign out everywhere invalidates the current cookie
    old_cookie = client.cookies.get("eos_session")
    client.post("/account/signout-all")
    client.cookies.set("eos_session", old_cookie or "")
    assert client.get("/", follow_redirects=False).status_code == 303

    # lockout after repeated wrong passwords
    for _ in range(5):
        client.post("/login", data={"email": "me@example.com", "password": "wrong-password"})
    locked = client.post("/login", data={"email": "me@example.com", "password": "supersecret123"})
    assert "Too many failed attempts" in locked.text

    # delete (log in as a second account to keep the test independent of the lockout)
    client.post(
        "/register",
        data={"email": "del@example.com", "password": "supersecret123", "consent": "yes"},
    )
    gone = client.post("/account/delete", data={"password": "supersecret123", "confirm": "DELETE"})
    assert "Log in" in gone.text
    again = client.post("/login", data={"email": "del@example.com", "password": "supersecret123"})
    assert "Wrong email or password" in again.text


def test_registration_requires_consent(client: TestClient) -> None:
    r = client.post("/register", data={"email": "x@example.com", "password": "supersecret123"})
    assert "accept the terms" in r.text


def test_build_my_own_plan_and_week_check(client: TestClient) -> None:
    onboard(client)
    client.post("/plan/choose", data={"choice": "own"})
    day = date.today().isoformat()
    r = client.post(
        "/workout/add", data={"day": day, "sport": "run", "kind": "threshold", "minutes": "50"}
    )
    assert "Session added" in r.text
    assert "Threshold" in client.get(f"/day/{day}").text

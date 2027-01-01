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

from maxathlon import db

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
    from maxathlon.web.app import create_app

    # Browsers send Origin on form posts; the app rejects state-changing requests without it.
    yield TestClient(create_app(), headers={"origin": "http://testserver"})
    db.reset_for_tests("sqlite://")


def signup(c: TestClient, email: str = "me@example.com") -> None:
    """Register and confirm the email via the link in the (console) verification email."""
    from maxathlon.services.email import OUTBOX

    OUTBOX.clear()
    r = c.post(
        "/register",
        data={"email": email, "password": "supersecret123", "consent": "yes", "adult": "yes"},
    )
    assert "Check your inbox" in r.text
    token = re.search(r"token=([\w-]+)", OUTBOX[-1].text).group(1)  # type: ignore[union-attr]
    assert c.get(f"/verify-email?token={token}").status_code == 200


def onboard(c: TestClient) -> None:
    signup(c)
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


def test_full_flow_without_ai(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monday = date.today() - timedelta(days=date.today().weekday())
    monkeypatch.setattr("maxathlon.services.sync.now_local_date", lambda _user: monday)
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
    signup(client, "other@example.com")
    assert "Tempo" not in client.get(f"/workout/{wid}").text
    assert client.get(f"/workout/{wid}", follow_redirects=False).status_code == 303


def _jwt(exp: float) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"x.{payload}.y"


def test_garmin_sync_feeds_readiness(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from maxathlon.integrations import garmin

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
    from maxathlon.ai import providers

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
        "maxathlon.ai.coach.Provider",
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
    assert body["format"] == "maxathlon-export-v1" and body["workouts"]
    assert "password_hash" not in json.dumps(body) and "garmin_key_encrypted" not in json.dumps(
        body
    )

    # sign out everywhere invalidates the current cookie
    old_cookie = client.cookies.get("maxathlon_session")
    client.post("/account/signout-all")
    client.cookies.set("maxathlon_session", old_cookie or "")
    assert client.get("/", follow_redirects=False).status_code == 303

    # lockout after repeated wrong passwords
    for _ in range(5):
        client.post("/login", data={"email": "me@example.com", "password": "wrong-password"})
    locked = client.post("/login", data={"email": "me@example.com", "password": "supersecret123"})
    assert "Too many failed attempts" in locked.text

    # delete (log in as a second account to keep the test independent of the lockout)
    signup(client, "del@example.com")
    gone = client.post("/account/delete", data={"password": "supersecret123", "confirm": "DELETE"})
    assert "Log in" in gone.text
    again = client.post("/login", data={"email": "del@example.com", "password": "supersecret123"})
    assert "Wrong email or password" in again.text


def test_registration_requires_consent(client: TestClient) -> None:
    r = client.post(
        "/register", data={"email": "x@example.com", "password": "supersecret123", "adult": "yes"}
    )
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


def test_unverified_user_cannot_use_the_app(client: TestClient) -> None:
    client.post(
        "/register",
        data={
            "email": "new@example.com",
            "password": "supersecret123",
            "consent": "yes",
            "adult": "yes",
        },
    )
    client.post("/login", data={"email": "new@example.com", "password": "supersecret123"})
    r = client.get("/calendar", follow_redirects=False)
    assert r.headers["location"] == "/verify-pending"


def test_password_reset_and_no_account_enumeration(client: TestClient) -> None:
    from maxathlon.services.email import OUTBOX

    signup(client)
    OUTBOX.clear()
    unknown = client.post("/forgot-password", data={"email": "nobody@example.com"}).text
    known = client.post("/forgot-password", data={"email": "me@example.com"}).text
    assert "If an account exists" in unknown and "If an account exists" in known
    assert len(OUTBOX) == 1 and OUTBOX[0].to == "me@example.com"
    token = re.search(r"token=([\w-]+)", OUTBOX[0].text).group(1)  # type: ignore[union-attr]
    client.post("/reset-password", data={"token": token, "new": "brand-new-pass-42"})
    reused = client.post("/reset-password", data={"token": token, "new": "another-pass-4242"})
    assert "invalid or has expired" in reused.text  # single use
    client.post("/logout")
    ok = client.post(
        "/login",
        data={"email": "me@example.com", "password": "brand-new-pass-42"},
        follow_redirects=False,
    )
    assert ok.status_code == 303 and ok.headers["location"] == "/"
    OUTBOX.clear()  # registering an existing email looks identical and notifies the owner instead
    again = client.post(
        "/register",
        data={
            "email": "me@example.com",
            "password": "supersecret123",
            "consent": "yes",
            "adult": "yes",
        },
    )
    assert "Check your inbox" in again.text and "sign-up attempt" in OUTBOX[-1].subject


def test_csrf_open_redirect_and_headers(client: TestClient) -> None:
    signup(client)
    evil = client.post("/account/signout-all", headers={"origin": "https://evil.example"})
    assert evil.status_code == 403
    bare = TestClient(client.app, cookies=dict(client.cookies))
    assert bare.post("/account/signout-all").status_code == 403  # no Origin/Referer at all
    for target in ("//evil.example/x", "/\\evil.example", "https://evil.example"):
        r = client.post("/sync/now", data={"to": target}, follow_redirects=False)
        assert r.headers["location"] == "/", target
    page = client.get("/account")
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    r = client.post("/sync/now", data={"to": "/"}, follow_redirects=False)
    assert "msg=" not in r.headers["location"]  # messages never travel in URLs


def _profile_form(**extra: object) -> dict[str, object]:
    form: dict[str, object] = {
        "birth_year": "1988",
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
        "priority": "balanced",
        "strength_sessions": "3",
        "can_swim_continuously": "on",
        "equipment": [
            "indoor_trainer",
            "power_meter",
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
    form.update(extra)
    return form


def _week_kinds(client: TestClient) -> list[str]:
    from maxathlon.db import Workout

    with db.session() as s:
        return [w.kind for w in s.query(Workout).all()]


def test_screening_holds_intensity_until_cleared(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form(screening=["chest_pain"]))
    client.post("/plan/choose", data={"choice": "coach"})
    kinds = _week_kinds(client)
    assert kinds and not set(kinds) & {"tempo", "threshold", "vo2", "race_pace"}
    assert "check with your doctor" in client.get("/").text
    client.post("/onboarding", data=_profile_form(screening=["chest_pain"], medical_clearance="on"))
    client.post("/plan/choose", data={"choice": "coach"})
    assert set(_week_kinds(client)) & {"tempo", "threshold"}


def test_current_knee_pain_pauses_running(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form(current_pain_areas=["knee"]))
    client.post("/plan/choose", data={"choice": "coach"})
    from maxathlon.db import Workout

    with db.session() as s:
        sports = {w.sport for w in s.query(Workout).all()}
    assert "run" not in sports and "bike" in sports
    assert "You reported current pain" in client.get("/").text


def test_under_18_rejected(client: TestClient) -> None:
    signup(client)
    r = client.post("/onboarding", data=_profile_form(birth_year=str(date.today().year - 16)))
    assert "for adults" in r.text


def test_field_test_updates_zones_and_known_lift_sets_start_load(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form(squat_5rm_kg="100"))
    client.post("/plan/choose", data={"choice": "coach"})
    page = client.get("/").text
    assert "Coach suggests a field test" in page  # no FTP/threshold/CSS yet
    r = client.post("/tests/schedule", data={"sport": "bike"})
    wid = re.search(r"/workout/(\d+)/test-result", r.text).group(1)  # type: ignore[union-attr]
    done = client.post(f"/workout/{wid}/test-result", data={"avg_power_w": "280"}).text
    assert "FTP set to 266 W" in done
    assert "Bike power (FTP 266 W)" in client.get("/progress").text
    # strength: a known 5RM gives a starting load instead of "start light"
    from maxathlon.db import Workout

    with db.session() as s:
        gym = [w.id for w in s.query(Workout).filter(Workout.sport == "strength").all()]
    pages = [client.get(f"/workout/{g}").text for g in gym]
    assert any("Starting load estimated from the lift" in p_ for p_ in pages)


def test_gym_session_marked_done_counts_with_rpe(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    client.post("/plan/choose", data={"choice": "own"})
    day = date.today().isoformat()
    client.post(
        "/workout/add", data={"day": day, "sport": "strength", "kind": "strength", "minutes": "50"}
    )
    from maxathlon.db import Activity, Workout

    with db.session() as s:
        wid = s.query(Workout).filter(Workout.sport == "strength").one().id
    client.post(f"/workout/{wid}/status", data={"status": "completed", "rpe": "7"})
    with db.session() as s:
        act = s.query(Activity).filter(Activity.workout_id == wid).one()
        assert act.rpe == 7 and act.sport == "strength"

"""Checks for: B/C races, graded return to training, injury history, cycle tracking,
and filling/updating the profile from Garmin and Intervals.icu (mocked, no network)."""

import base64
import io
import json
import re
import time
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from enduranceos import db
from enduranceos.content.loader import load_catalog, load_strength_templates
from enduranceos.db import Anchor, Workout
from enduranceos.domain.cycle import cycle_status
from enduranceos.domain.readiness import (
    CheckIn,
    LoadContext,
    ReadinessState,
    WellnessSeries,
    assess_readiness,
)
from enduranceos.domain.return_to_training import Feedback, Kind, next_stage, stages_for
from enduranceos.domain.strength.session import build_session
from enduranceos.domain.strength.substitution import SubstitutionContext
from enduranceos.fixtures.fit_writer import synthetic_fit

TODAY = date.today()
GYM = frozenset(
    {
        "barbell",
        "rack",
        "bench",
        "box",
        "dumbbell",
        "kettlebell",
        "band",
        "cable",
        "pullup_bar",
        "trap_bar",
        "machine_seated_calf",
    }
)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_ENV", "test")
    db.reset_for_tests("sqlite://")
    from enduranceos.web.app import create_app

    yield TestClient(create_app(), headers={"origin": "http://testserver"})
    db.reset_for_tests("sqlite://")


def ready(c: TestClient, **profile: object) -> None:
    from enduranceos.services.email import OUTBOX

    OUTBOX.clear()
    c.post(
        "/register",
        data={
            "email": "me@example.com",
            "password": "supersecret123",
            "consent": "yes",
            "adult": "yes",
        },
    )
    token = re.search(r"token=([\w-]+)", OUTBOX[-1].text).group(1)  # type: ignore[union-attr]
    c.get(f"/verify-email?token={token}")
    form: dict[str, object] = {
        "swim_level": "intermediate",
        "bike_level": "intermediate",
        "run_level": "intermediate",
        "strength_experience": "intermediate",
        "goal_type": "olympic_triathlon",
        "swim_hours": "1.5",
        "bike_hours": "3",
        "run_hours": "2.5",
        "strength_sessions": "2",
        "can_swim_continuously": "on",
        "equipment": [
            "bike",
            "indoor_trainer",
            "pool_access",
            "barbell",
            "rack",
            "bench",
            "dumbbell",
            "machine_seated_calf",
        ],
    }
    for i in range(7):
        form[f"d{i}_am"], form[f"d{i}_pm"] = ("60", "75") if i < 5 else ("180", "60")
        form[f"d{i}_loc"] = ["outdoor", "home", "pool", "gym"]
    form.update(profile)
    c.post("/onboarding", data=form)
    c.post("/plan/choose", data={"choice": "coach"})


def sessions_on(day: date) -> list[Workout]:
    with db.session() as s:
        return list(
            s.query(Workout).filter(Workout.local_date == day, Workout.status != "cancelled")
        )


# ------------------------------------------------------------------ everything optional


def test_empty_profile_is_accepted_and_editable(client: TestClient) -> None:
    from enduranceos.services.email import OUTBOX

    OUTBOX.clear()
    client.post(
        "/register",
        data={
            "email": "min@example.com",
            "password": "supersecret123",
            "consent": "yes",
            "adult": "yes",
        },
    )
    token = re.search(r"token=([\w-]+)", OUTBOX[-1].text).group(1)  # type: ignore[union-attr]
    client.get(f"/verify-email?token={token}")
    r = client.post("/onboarding", data={})  # nothing filled in at all
    assert "choose how you want to plan" in r.text.lower() or "How do you want to plan" in r.text
    client.post("/plan/choose", data={"choice": "coach"})
    assert client.get("/").status_code == 200
    edited = client.post("/onboarding", data={"weight_kg": "70"})  # later edit
    assert "Profile saved" in edited.text


# ------------------------------------------------------------------ races


def test_b_race_reshapes_surrounding_days(client: TestClient) -> None:
    ready(client)
    race_day = TODAY + timedelta(days=9)
    client.post(
        "/races/add",
        data={
            "name": "Local 10k",
            "day": race_day.isoformat(),
            "goal_type": "run_improvement",
            "priority": "B",
        },
    )
    client.get(f"/calendar?view=week&start={race_day.isoformat()}")  # triggers generation
    on_day = sessions_on(race_day)
    assert len(on_day) == 1 and on_day[0].kind == "race"
    for back in range(1, 4):
        assert not {w.kind for w in sessions_on(race_day - timedelta(days=back))} & {
            "threshold",
            "vo2",
            "tempo",
            "race_pace",
        }
    for back in range(1, 5):
        assert all(w.sport != "strength" for w in sessions_on(race_day - timedelta(days=back)))
    assert "B race" in client.get(f"/day/{race_day.isoformat()}").text


# ------------------------------------------------------------------ return to training


def test_return_stages_progress_and_red_flag_stops() -> None:
    stages = stages_for(Kind.ILLNESS, days_off=10)
    assert next_stage(stages, 1, 0, Feedback.NONE).action == "stay"
    assert next_stage(stages, 1, 5, Feedback.NONE).action == "advance"
    assert next_stage(stages, 2, 1, Feedback.WORSE).stage == 1
    assert next_stage(stages, 2, 1, Feedback.RED_FLAG).action == "stop"
    achilles = stages_for(Kind.INJURY, "ankle_achilles")
    assert achilles[0].sessions[0].sport.value == "bike"  # no running at first
    assert stages_for(Kind.INJURY, "shoulder")[0].sessions[0].sport.value == "swim"


def test_return_plan_replaces_sessions_and_stops_on_red_flag(client: TestClient) -> None:
    ready(client)
    r = client.post(
        "/return/start", data={"kind": "injury", "area": "ankle_achilles", "days_off": "5"}
    )
    assert "Return-to-training plan started" in r.text
    upcoming = [w for d in range(0, 7) for w in sessions_on(TODAY + timedelta(days=d))]
    assert upcoming and all(w.sport == "bike" for w in upcoming)  # stage 1: no running
    assert "stage 1" in client.get("/").text
    stopped = client.post("/checkin", data={"return_feedback": "red_flag"}).text
    assert "see a doctor" in stopped
    assert not [w for d in range(1, 7) for w in sessions_on(TODAY + timedelta(days=d))]


# ------------------------------------------------------------------ injury history


def test_injury_history_changes_exercise_choices() -> None:
    tpl = load_strength_templates()["hybrid_full_body_a_lower_heavy"]
    plain = build_session(tpl, load_catalog(), SubstitutionContext(GYM, max_skill=3))
    careful = build_session(
        tpl,
        load_catalog(),
        SubstitutionContext(
            GYM, max_skill=3, cautious_areas=frozenset({"lower_back", "ankle_achilles"})
        ),
    )
    plain_keys = {b.exercise.key for b in plain.exercises}
    careful_keys = {b.exercise.key for b in careful.exercises}
    assert "back_squat" in plain_keys and "back_squat" not in careful_keys  # high spinal load
    assert {"dead_bug", "bird_dog"} & careful_keys  # back durability work added
    assert "STRENGTH_PREHAB_FOR_INJURY_HISTORY" in careful.reason_codes
    calf = [b for b in careful.exercises if "injury_history" in b.changes]
    assert calf and len(calf) <= 2


# ------------------------------------------------------------------ cycle tracking


def test_cycle_symptoms_count_in_readiness_and_irregular_cycles_are_flagged() -> None:
    ci = CheckIn(TODAY, fatigue=4, cycle_severity=7, cycle_symptoms=frozenset({"cramps"}))
    r = assess_readiness(TODAY, ci, WellnessSeries(), LoadContext())
    assert r.state == ReadinessState.CAUTION and "SUBJECTIVE_CYCLE_SYMPTOMS" in r.reason_codes
    regular = [TODAY - timedelta(days=d) for d in (84, 56, 28)]
    assert cycle_status(regular, TODAY).message is None
    irregular = [TODAY - timedelta(days=d) for d in (150, 100, 45)]
    assert cycle_status(irregular, TODAY).message is not None


def test_cycle_checkin_only_shown_when_opted_in(client: TestClient) -> None:
    ready(client)
    assert "Cycle (private)" not in client.get("/checkin").text
    client.post("/onboarding", data={"cycle_tracking": "on"})
    assert "Cycle (private)" in client.get("/checkin").text
    client.post("/checkin", data={"period_started": "on", "cycle_severity": "3"})


# ------------------------------------------------------------------ profile from Garmin / Intervals


def _jwt() -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 86400}).encode()).decode()
    return f"x.{payload.rstrip('=')}.y"


def _zip(blob: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ride.fit", blob)
    return buf.getvalue()


def test_profile_filled_from_garmin_and_intervals_then_kept_up_to_date(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from enduranceos.integrations import garmin, intervals

    ride_start = datetime.combine(TODAY - timedelta(days=3), datetime.min.time(), tzinfo=UTC)
    fit = synthetic_fit(ride_start, sport="cycling", seconds=1800, power=[300] * 1800)

    def garmin_api(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p.endswith("/token"):
            return httpx.Response(200, text=_jwt())
        if p.endswith("/userprofile/settings"):
            return httpx.Response(
                200,
                json={
                    "timeZone": "Europe/Zagreb",
                    "preferredLongTrainingDays": ["SUNDAY"],
                    "availableTrainingDays": [
                        "MONDAY",
                        "TUESDAY",
                        "WEDNESDAY",
                        "THURSDAY",
                        "SATURDAY",
                        "SUNDAY",
                    ],
                },
            )
        if p.endswith("/heartRateZones/v2"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sport": "RUNNING",
                        "lactateThresholdHeartRateUsed": 171,
                        "maxHeartRateUsed": 192,
                        "restingHeartRateUsed": 46,
                    }
                ],
            )
        if "weight-service" in p:
            return httpx.Response(
                200, json={"dailyWeightSummaries": [{"latestWeight": {"weight": 74.6}}]}
            )
        if "activitylist" in p:
            return httpx.Response(
                200,
                json=[
                    {
                        "activityId": 7,
                        "startTimeGMT": f"{ride_start:%Y-%m-%d %H:%M:%S}",
                        "startTimeLocal": f"{ride_start:%Y-%m-%d %H:%M:%S}",
                        "activityType": {"typeKey": "road_biking"},
                        "duration": 1800,
                        "movingDuration": 1800,
                        "normPower": 300,
                        "avgPower": 300,
                    }
                ],
            )
        if "download-service" in p:
            return httpx.Response(200, content=_zip(fit))
        if "hrv-service" in p:
            return httpx.Response(200, json={"hrvSummaries": []})
        if "dailysummaries" in p:
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json=[])

    def intervals_api(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/athlete/0":
            return httpx.Response(
                200,
                json={
                    "sex": "M",
                    "icu_date_of_birth": "1988-04-02",
                    "height": 182,
                    "height_units": "CM",
                    "sportSettings": [
                        {"types": ["Ride"], "ftp": 250},
                        {"types": ["Run"], "threshold_pace": 3.75},
                        {"types": ["Swim"], "threshold_pace": 1.1},
                    ],
                },
            )
        return httpx.Response(200, json=[])

    real_g, real_i = garmin.GarminClient, intervals.IntervalsClient
    monkeypatch.setattr(
        garmin,
        "GarminClient",
        lambda key, cached_token=None: real_g(
            key, cached_token=cached_token, transport=httpx.MockTransport(garmin_api)
        ),
    )
    monkeypatch.setattr(
        intervals,
        "IntervalsClient",
        lambda key: real_i(key, transport=httpx.MockTransport(intervals_api)),
    )
    ready(client)
    client.post("/settings/connections", data={"garmin_key": "g", "intervals_key": "i"})
    client.post("/sync")
    client.post("/profile/data/refresh")
    page = client.get("/profile/data").text
    for expected in (
        "Run threshold HR",
        "171 bpm",
        "Birth year",
        "1988",
        "FTP",
        "285 W",
        "Weight",
        "74.6 kg",
        "Swim CSS",
        "1:31/100m",
        "Long-session day",
        "Sun",
        "Rest days",
        "Fri",
    ):
        assert expected in page, expected
    ids = re.findall(r'name="ids" value="(\d+)"', page)
    client.post("/profile/data/apply", data={"ids": ids, "action": "apply"})
    with db.session() as s:
        ftp = s.query(Anchor).filter(Anchor.type == "ftp").order_by(Anchor.id.desc()).first()
        assert ftp is not None and ftp.value == 285  # 0.95 x 300 W from the ride file beats 250
    profile = client.get("/onboarding").text
    assert 'value="1988"' in profile and 'value="74.6"' in profile

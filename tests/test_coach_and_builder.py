"""AI coach error fallback to offline coach + universal custom session builder."""

from collections.abc import Iterator
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from enduranceos import db
from enduranceos.ai.providers import Provider
from tests.test_app import _profile_form, signup


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_ENV", "test")
    db.reset_for_tests("sqlite://")
    from enduranceos.web.app import create_app

    yield TestClient(create_app(), headers={"origin": "http://testserver"})
    db.reset_for_tests("sqlite://")


def test_ai_error_shows_reason_and_falls_back_to_offline_coach(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    client.post(
        "/settings/ai",
        data={
            "provider": "gemini",
            "model": "bad-model-name",
            "api_key": "AIza-fake-key-for-test",
        },
    )

    def fail_chat(self: Provider, system: str, messages: list, tools: list, max_tokens: int = 1200):  # type: ignore[no-untyped-def]
        req = httpx.Request("POST", "https://generativelanguage.googleapis.com")
        resp = httpx.Response(
            404,
            request=req,
            json={"error": {"message": "models/bad-model-name is not found"}},
        )
        from enduranceos.ai.providers import AIError

        raise AIError(f"AI provider error ({resp.status_code}): {resp.json()['error']['message']}")

    monkeypatch.setattr(Provider, "chat", fail_chat)
    resp = client.post("/coach", data={"message": "What should I do today?"})
    assert resp.status_code == 200
    assert "AI unavailable: AI provider error (404)" in resp.text
    assert "models/bad-model-name is not found" in resp.text
    assert "Offline coach:" in resp.text
    assert "AIza-fake-key-for-test" not in resp.text


def test_custom_session_builder_for_any_sport(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    today = date.today().isoformat()
    resp = client.post(
        "/workout/add",
        data={
            "day": today,
            "sport": "swim",
            "kind": "threshold",
            "minutes": "50",
            "title": "Swim A: CSS",
            "target": "Z3 / RPE 7-8",
            "distance_km": "2.2",
            "blocks": "Warmup: 200m easy\nMain: 5x100m CSS (15s rest)\nCooldown: 200m easy",
            "notes": "Focus on high elbow catch",
        },
    )
    assert resp.status_code == 200
    from enduranceos.db import Workout

    with db.session() as s:
        wid = s.query(Workout).order_by(Workout.id.desc()).first().id  # type: ignore[union-attr]
    wpage = client.get(f"/workout/{wid}").text
    assert "Swim A: CSS" in wpage
    assert "2.2 km" in wpage
    assert "Focus on high elbow catch" in wpage
    assert "Main: 5x100m CSS (15s rest)" in wpage
    assert "Z3 / RPE 7-8" in wpage


def test_repeat_week_and_deload_week(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    monday = date(2026, 12, 21)
    client.post(
        "/workout/add",
        data={
            "day": monday.isoformat(),
            "sport": "bike",
            "kind": "threshold",
            "minutes": "60",
            "title": "MyWhoosh FTP",
        },
    )
    resp = client.post("/week/repeat", data={"start": monday.isoformat(), "weeks": "3"})
    assert "3 weeks (3 sessions added)" in resp.text
    # Idempotent: repeating again adds 0 duplicates
    again = client.post("/week/repeat", data={"start": monday.isoformat(), "weeks": "3"})
    assert "Nothing new to copy" in again.text

    # Deload week 2 (2026-12-28)
    w2 = "2026-12-28"
    dresp = client.post("/week/deload", data={"start": w2})
    assert "1 planned sessions reduced" in dresp.text
    from enduranceos.db import Workout
    from enduranceos.services.plan import current_content

    with db.session() as s:
        w = s.query(Workout).filter(Workout.local_date == date(2026, 12, 28)).one()
        assert not w.key
        c, _ = current_content(s, w)
        assert c["duration_s"] == 35 * 60
        assert c.get("deload") is True


def test_gemini_thought_signature_preserved_and_thinking_level_sent(
    client: TestClient,
) -> None:
    import json

    signup(client)
    client.post("/onboarding", data=_profile_form())
    client.post(
        "/settings/ai",
        data={
            "provider": "gemini",
            "model": "gemini-3.5-flash-lite",
            "thinking": "low",
            "api_key": "AIza-fake-key-for-test",
        },
    )

    seen_bodies: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen_bodies.append(body)
        if len(seen_bodies) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "get_today", "arguments": "{}"},
                                        "extra_content": {
                                            "google": {"thought_signature": "sig-xyz-123"}
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"total_tokens": 50},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "Looking good today."}}],
                "usage": {"total_tokens": 80},
            },
        )

    from enduranceos.ai.coach import ai_reply
    from enduranceos.ai.providers import Tool

    p = Provider(
        "gemini",
        "AIza-fake-key-for-test",
        "gemini-3.5-flash-lite",
        thinking="low",
        transport=httpx.MockTransport(handler),
    )
    msgs = [{"role": "user", "content": "What should I do today?"}]
    r1 = p.chat("sys", msgs, [Tool("get_today", "desc", {"type": "object", "properties": {}})])
    assert r1.tool_calls[0].extra_content == {"google": {"thought_signature": "sig-xyz-123"}}
    msgs.append(
        {
            "role": "assistant",
            "content": r1.text,
            "tool_calls": [
                {
                    "id": r1.tool_calls[0].id,
                    "name": r1.tool_calls[0].name,
                    "arguments": r1.tool_calls[0].arguments,
                    "extra_content": r1.tool_calls[0].extra_content,
                }
            ],
        }
    )
    msgs.append({"role": "tool", "tool_call_id": "call_1", "name": "get_today", "content": "{}"})
    r2 = p.chat("sys", msgs, [Tool("get_today", "desc", {"type": "object", "properties": {}})])
    assert r2.text == "Looking good today."
    assert seen_bodies[0]["reasoning_effort"] == "low"
    replayed_tc = seen_bodies[1]["messages"][2]["tool_calls"][0]  # type: ignore[index]
    assert replayed_tc["extra_content"] == {"google": {"thought_signature": "sig-xyz-123"}}
    _ = ai_reply


def test_week_sheet_builder_creates_edits_and_isolates(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    monday = date(2026, 12, 21)
    sheet_get = client.get(f"/calendar?view=sheet&start={monday.isoformat()}").text
    assert "Week Sheet" in sheet_get
    assert "Copy week forward" in sheet_get

    resp = client.post(
        "/week/sheet",
        data={
            "start": monday.isoformat(),
            "existing_count": "0",
            "new_day_0": "2026-12-21",
            "new_sport_0": "strength",
            "new_kind_0": "strength",
            "new_title_0": "Gym A",
            "new_min_0": "60",
            "new_target_0": "RPE 8",
            "new_notes_0": "Full body",
            "new_day_1": "2026-12-22",
            "new_sport_1": "bike",
            "new_kind_1": "threshold",
            "new_title_1": "MyWhoosh FTP",
            "new_min_1": "65",
            "new_target_1": "220 W",
        },
    )
    assert "0 updated, 2 added" in resp.text
    assert "Gym A" in resp.text and "MyWhoosh FTP" in resp.text

    from enduranceos.db import Workout

    with db.session() as s:
        wid = s.query(Workout).filter(Workout.local_date == date(2026, 12, 22)).one().id

    # Edit existing row inline
    edit_resp = client.post(
        "/week/sheet",
        data={
            "start": monday.isoformat(),
            "existing_count": "1",
            "wid_0": str(wid),
            "sport_0": "bike",
            "kind_0": "threshold",
            "title_0": "MyWhoosh FTP Edited",
            "min_0": "75",
            "target_0": "230 W",
            "notes_0": "Sweet spot blocks",
            "status_0": "planned",
        },
    )
    assert "1 updated, 0 added" in edit_resp.text
    assert "MyWhoosh FTP Edited" in edit_resp.text

    # Cross-tenant isolation: other user cannot edit user 1's workout via /week/sheet
    client.post("/logout")
    signup(client, "other@example.com")
    client.post("/onboarding", data=_profile_form())
    hijack = client.post(
        "/week/sheet",
        data={
            "start": monday.isoformat(),
            "existing_count": "1",
            "wid_0": str(wid),
            "sport_0": "bike",
            "kind_0": "threshold",
            "title_0": "Hijacked",
            "min_0": "15",
            "rm_0": "1",
        },
    )
    assert "0 updated" in hijack.text
    with db.session() as s:
        w = s.get(Workout, wid)
        assert w is not None and w.status == "planned"

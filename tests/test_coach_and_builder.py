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

from fastapi.testclient import TestClient

from enduranceos_api.main import API_PREFIX, create_app


def _client() -> TestClient:
    return TestClient(create_app())


def test_health_returns_ok() -> None:
    response = _client().get(f"{API_PREFIX}/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_leaks_no_server_detail() -> None:
    body = _client().get(f"{API_PREFIX}/health").json()
    assert set(body) == {"status"}


def test_health_rejects_mutation_methods() -> None:
    assert _client().post(f"{API_PREFIX}/health").status_code == 405


def test_unversioned_path_is_not_routed() -> None:
    assert _client().get("/health").status_code == 404


def test_openapi_lists_health_route() -> None:
    schema = _client().get("/openapi.json").json()
    assert f"{API_PREFIX}/health" in schema["paths"]

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.registry import ENDPOINTS
from app.core.security import create_access_token
from app.main import app

client = TestClient(app)


def _operations() -> list[tuple[str, str, dict]]:
    spec = app.openapi()
    result: list[tuple[str, str, dict]] = []
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            if method in {"get", "post", "put", "patch", "delete"}:
                result.append((path, method.upper(), operation))
    return result


def test_openapi_exposes_exactly_the_31_user_contract_operations() -> None:
    operations = _operations()
    assert len(ENDPOINTS) == 31
    assert len(operations) == 31
    assert len({op["operationId"] for _, _, op in operations}) == 31

    actual = {(method, path.removeprefix("/api/v1")) for path, method, _ in operations}
    expected = {(row["method"], row["path"]) for row in ENDPOINTS}
    assert actual == expected
    assert not any(path.startswith("/api/v1/admin/") for path in app.openapi()["paths"])
    assert "API-080" not in {row["id"] for row in ENDPOINTS}


def test_contract_health_is_a_public_todo_not_a_fake_success() -> None:
    response = client.get("/api/v1/health", headers={"X-Request-Id": "req-health-001"})
    assert response.status_code == 501
    assert response.headers["X-Request-Id"] == "req-health-001"
    body = response.json()
    assert body["code"] == "NOT_IMPLEMENTED"
    assert body["requestId"] == "req-health-001"
    assert body["details"]["apiId"] == "API-001"
    assert body["details"]["status"] == "TODO"


def test_login_is_public_and_returns_todo_envelope() -> None:
    response = client.post("/api/v1/auth/login")
    assert response.status_code == 501
    assert response.json()["details"]["apiId"] == "API-002"


def test_protected_route_requires_bearer_token() -> None:
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_EXPIRED"
    assert response.json()["requestId"] == response.headers["X-Request-Id"]


def test_invalid_bearer_token_is_uniform_401() -> None:
    response = client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer definitely-not-a-token"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_EXPIRED"


def test_user_token_reaches_todo_handler() -> None:
    token = create_access_token("user-demo", role="user")
    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 501
    assert response.json()["details"]["apiId"] == "API-004"


def test_unsafe_inbound_request_id_is_replaced() -> None:
    response = client.get("/api/v1/health", headers={"X-Request-Id": "x" * 200})
    assert response.status_code == 501
    returned = response.headers["X-Request-Id"]
    assert len(returned) == 32
    assert returned != "x" * 65


def test_liveness_probe_is_separate_from_contract_health() -> None:
    response = client.get("/livez")
    assert response.status_code == 200
    assert response.json() == {"status": "alive", "service": "user-client"}


def test_cors_allows_vite_dev_origin() -> None:
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"

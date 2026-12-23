from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from campusqa_platform.db import Database, DatabaseUnavailable
from fastapi.testclient import TestClient

from app.api.registry import ENDPOINTS
from app.core.config import get_settings
from app.main import app, create_app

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


@pytest.mark.parametrize("ready", [True, False])
def test_contract_health_reports_only_authentication_readiness(monkeypatch, ready: bool) -> None:
    connection = AsyncMock()

    @asynccontextmanager
    async def open_database(_database: Database):
        if not ready:
            raise DatabaseUnavailable("private driver detail")
        yield connection

    monkeypatch.setenv("JWT_SECRET", "a" * 32)
    monkeypatch.setattr(Database, "connection", open_database)
    get_settings.cache_clear()
    try:
        with TestClient(create_app()) as probe_client:
            response = probe_client.get("/api/v1/health")
        assert response.status_code == (200 if ready else 503)
        assert response.json() == {"status": "ok" if ready else "unavailable"}
        assert response.headers["Cache-Control"] == "no-store"
        assert "X-Request-Id" in response.headers
        assert connection.execute.await_count == int(ready)
    finally:
        get_settings.cache_clear()


def test_login_is_public_and_validates_the_body() -> None:
    response = client.post("/api/v1/auth/login")
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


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


def test_server_request_ids_do_not_reuse_caller_values() -> None:
    ids = set()
    for supplied in ("valid-looking-client-id", "x" * 200):
        response = client.get("/api/v1/auth/me", headers={"X-Request-Id": supplied})
        assert response.status_code == 401
        request_id = response.headers["X-Request-Id"]
        assert response.json()["requestId"] == request_id
        assert request_id != supplied
        ids.add(request_id)
    assert len(ids) == 2


def test_server_error_keeps_request_id_and_sanitizes_failure(caplog) -> None:
    test_app = create_app()

    @test_app.get("/local-error-test")
    async def fail() -> None:
        raise RuntimeError("private failure detail")

    with TestClient(test_app) as error_client:
        response = error_client.get("/local-error-test")

    assert response.status_code == 500
    request_id = response.headers["X-Request-Id"]
    assert response.json()["requestId"] == request_id
    assert request_id in caplog.text
    assert "private failure detail" not in response.text + caplog.text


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
    assert "X-Request-Id" in response.headers

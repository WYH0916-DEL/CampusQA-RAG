from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.registry import ENDPOINTS
from app.core.security import create_access_token
from app.main import app
from app.schemas.rag_config import RAG_CONFIG_KEYS, RagConfig, parse_rag_config_submission

client = TestClient(app)


def _operations() -> list[tuple[str, str, dict]]:
    spec = app.openapi()
    result: list[tuple[str, str, dict]] = []
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            if method in {"get", "post", "put", "patch", "delete"}:
                result.append((path, method.upper(), operation))
    return result


def test_openapi_exposes_exactly_the_53_admin_contract_operations() -> None:
    operations = _operations()
    assert len(ENDPOINTS) == 53
    assert len(operations) == 53
    assert len({op["operationId"] for _, _, op in operations}) == 53

    actual = {(method, path.removeprefix("/api/v1")) for path, method, _ in operations}
    expected = {(row["method"], row["path"]) for row in ENDPOINTS}
    assert actual == expected
    assert all(path.startswith("/api/v1/admin/") for path in app.openapi()["paths"])
    assert "API-080" not in {row["id"] for row in ENDPOINTS}


def test_no_token_is_401_not_501() -> None:
    response = client.get("/api/v1/admin/documents")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_EXPIRED"


def test_regular_user_is_forbidden_on_admin_routes() -> None:
    token = create_access_token("user-demo", role="user")
    response = client.get(
        "/api/v1/admin/documents", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_admin_token_reaches_todo_handler() -> None:
    token = create_access_token("admin-demo", role="admin")
    response = client.get(
        "/api/v1/admin/documents",
        headers={"Authorization": f"Bearer {token}", "X-Request-Id": "req-admin-001"},
    )
    assert response.status_code == 501
    assert response.headers["X-Request-Id"] == "req-admin-001"
    body = response.json()
    assert body["code"] == "NOT_IMPLEMENTED"
    assert body["requestId"] == "req-admin-001"
    assert body["details"] == {
        "apiId": "API-033",
        "status": "TODO",
        "purpose": ENDPOINTS[1]["purpose"],
    }


def test_rag_config_has_exactly_the_seven_a07_keys() -> None:
    dumped = RagConfig().model_dump(by_alias=True)
    assert tuple(dumped) == RAG_CONFIG_KEYS
    assert dumped["topK"] == 5
    assert dumped["similarityThreshold"] == 0.45
    assert dumped["temperature"] == 0.2


def test_rag_config_whole_group_rejects_missing_or_unknown_keys() -> None:
    full = RagConfig().model_dump(by_alias=True)
    missing = dict(full)
    missing.pop("faqHitThreshold")
    with pytest.raises(ValueError, match="七个白名单键"):
        parse_rag_config_submission(missing)
    with pytest.raises(ValueError, match="七个白名单键"):
        parse_rag_config_submission({**full, "fulltextTopK": 50})
    with pytest.raises(ValueError, match="七个白名单键"):
        parse_rag_config_submission({**full, "rrfK": 60})
    assert parse_rag_config_submission(full).top_k == 5


@pytest.mark.parametrize(
    "patch",
    [
        {"topK": 0},
        {"topK": "5"},
        {"rerankEnabled": 1},
        {"similarityThreshold": 1.01},
        {"contextTurns": 11},
    ],
)
def test_rag_config_field_validation(patch: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RagConfig.model_validate(patch)

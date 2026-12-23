"连续两次健康探测恢复规则（02:336）纯状态机与真实 HTTP mock 测试。"

from __future__ import annotations

import httpx
from campusqa_shared.llm.llm_types import LlmRouteConfig
from pydantic import SecretStr

from app.integrations.health_gate import (
    ConsecutiveHealthGate,
    probe_routes_for_admission,
)

SECRET = "sk-health-probe-secret-abc"


def _route(name: str = "db-backup") -> LlmRouteConfig:
    return LlmRouteConfig(
        name=name,
        base_url="https://backup-health.example.com/v1",
        model="backup-model",
        api_key_env="LLM_BACKUP_KEY",
        api_key=SecretStr(SECRET),
        priority=2,
    )


def test_gate_state_machine_two_successes_required_and_failure_resets() -> None:
    gate = ConsecutiveHealthGate(required_successes=2)
    # 从未知/异常恢复：第 1 次 healthy 尚不接纳，第 2 次连续 healthy 才恢复
    assert gate.record_result("db-backup", True) is False
    assert gate.is_admitted("db-backup") is False
    assert gate.streak("db-backup") == 1
    assert gate.record_result("db-backup", True) is True
    assert gate.is_admitted("db-backup") is True

    # 故障立即撤出，恢复时同样需连续两次
    assert gate.record_result("db-backup", False) is False
    assert gate.is_admitted("db-backup") is False
    assert gate.streak("db-backup") == 0
    assert gate.record_result("db-backup", True) is False
    assert gate.record_result("db-backup", True) is True


async def test_probe_routes_for_admission_end_to_end_two_probe_rule() -> None:
    behavior = {"healthy": True}
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if not behavior["healthy"]:
            return httpx.Response(503, text=f"raw vendor failure {SECRET}")
        return httpx.Response(
            200,
            json={
                "model": "backup-model",
                "choices": [
                    {"message": {"role": "assistant", "content": "正常"}, "finish_reason": "stop"}
                ],
            },
        )

    gate = ConsecutiveHealthGate(required_successes=2)
    transport = httpx.MockTransport(handler)

    first = await probe_routes_for_admission([_route()], gate, transport=transport)
    assert first == []  # 第一次 healthy 尚不恢复接纳
    second = await probe_routes_for_admission([_route()], gate, transport=transport)
    assert [r.name for r in second] == ["db-backup"]

    behavior["healthy"] = False
    after_failure = await probe_routes_for_admission([_route()], gate, transport=transport)
    assert after_failure == [] and gate.is_admitted("db-backup") is False

    behavior["healthy"] = True
    recover_first = await probe_routes_for_admission([_route()], gate, transport=transport)
    assert recover_first == []
    recover_second = await probe_routes_for_admission([_route()], gate, transport=transport)
    assert [r.name for r in recover_second] == ["db-backup"]
    assert calls == 5

"""出站 PII 脱敏守卫（Issue #112 第一批 D 切片）纯函数与 payload 入口回归。"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from campusqa_shared.llm.llm_router import LlmRouter
from campusqa_shared.llm.llm_types import LlmRouteConfig
from campusqa_shared.llm.openai_chat import OpenAICompatibleChatClient
from campusqa_shared.llm.outbound_pii import (
    BANK_CARD_REDACTED,
    EMAIL_REDACTED,
    ID_CARD_REDACTED,
    PHONE_REDACTED,
    STUDENT_ID_REDACTED,
    redact_outbound_messages,
    redact_outbound_text,
    redact_pii,
)
from campusqa_shared.rag.generate import build_prompt_messages
from pydantic import SecretStr


def test_pii_redacts_mobile_email_id_card_bank_card_and_student_id() -> None:
    text = (
        "手机 13800138000 / +86 13900139000，邮箱 student@example.com，"
        "身份证 11010519491231002X，银行卡 4111 1111 1111 1111，学号：2026123456。"
    )
    redacted = redact_pii(text)
    for raw in (
        "13800138000",
        "13900139000",
        "student@example.com",
        "11010519491231002X",
        "4111111111111111",
        "4111 1111 1111 1111",
        "2026123456",
    ):
        assert raw not in redacted
    for placeholder in (
        PHONE_REDACTED,
        EMAIL_REDACTED,
        ID_CARD_REDACTED,
        BANK_CARD_REDACTED,
        STUDENT_ID_REDACTED,
    ):
        assert placeholder in redacted
    assert not any(ch.isdigit() for ch in redacted)
    assert "[1]" not in redacted


def test_pii_does_not_redact_dates_amounts_doc_numbers_or_terms() -> None:
    text = (
        "第3条 办理周期 5 天，最多借 10 本，金额 5000 元，截止 2026-12-31，"
        "文号 莞工〔2023〕57 号，绩点不低于 3.0。"
    )
    assert redact_pii(text) == text


def test_pii_suspicious_numbers_with_invalid_checksum_are_not_redacted() -> None:
    text = "编号 110105194912310021 与 4111111111111112 仅为普通测试编号。"
    assert redact_pii(text) == text


def test_outbound_guard_preserves_public_office_phone_in_evidence_only() -> None:
    text = (
        '<evidence index="1" title="办事指南">政策咨询电话 13800138000，'
        "学号：2026123456</evidence>\n"
        "用户手机 13900139000，学号 2026999999，邮箱 me@example.com。"
    )
    redacted = redact_outbound_text(text)
    # evidence 内公开咨询电话保留，但 evidence 内可判定的学号仍脱敏
    assert "13800138000" in redacted
    assert "13900139000" not in redacted
    assert "2026999999" not in redacted
    assert "2026123456" not in redacted
    assert "me@example.com" not in redacted
    assert redacted.count(PHONE_REDACTED) == 1
    assert redacted.count(STUDENT_ID_REDACTED) == 2


def test_build_prompt_messages_redacts_question_and_history_but_keeps_evidence() -> None:
    evidence = SimpleNamespace(
        doc_title="政策",
        section_title=None,
        version_no=1,
        content="政策咨询电话 13800138000。",
    )
    messages = build_prompt_messages(
        question="我的手机号 13900139000，学号：2026123456。",
        frame=SimpleNamespace(audience=None, grade=None, campus=None),
        evidence=[evidence],
        context_turns=[
            SimpleNamespace(
                user_seq=1,
                question="历史手机号 13700137000",
                answer="历史邮箱 old@example.com",
            )
        ],
    )
    content = messages[-1]["content"]
    for raw in ("13900139000", "2026123456", "13700137000", "old@example.com"):
        assert raw not in content
    assert "13800138000" in content
    assert "政策咨询电话 13800138000" in content
    assert "相同开放时段合并表述" in messages[0]["content"]


def test_client_payload_applies_guard_to_every_outbound_message() -> None:
    client = OpenAICompatibleChatClient(
        LlmRouteConfig(
            name="test",
            base_url="https://example.test/v1",
            model="model",
            api_key_env="TEST_KEY",
            api_key=SecretStr("secret"),
            priority=1,
        )
    )
    original = [
        {"role": "system", "content": "固定规则"},
        {
            "role": "user",
            "content": (
                '<evidence index="1">公开咨询电话 13800138000，学号：2026123456</evidence>\n'
                "本轮手机 13900139000，邮箱 me@example.com，学号 2026999999。"
            ),
        },
    ]
    payload = client._payload(  # noqa: SLF001 - 出站守卫测试直接核对最终请求体
        messages=original,
        model=None,
        temperature=0.2,
        max_tokens=32,
        stream=False,
    )
    outbound = payload["messages"][-1]["content"]
    assert "13800138000" in outbound
    for raw in ("2026123456", "13900139000", "me@example.com", "2026999999"):
        assert raw not in outbound
    assert "13900139000" in original[-1]["content"]
    assert "13900139000" in original[-1]["content"]


def test_redact_outbound_messages_does_not_mutate_input_and_handles_nonstring() -> None:
    original = [
        {"role": "user", "content": "手机 13900139000"},
        {"role": "assistant", "content": None},
        {"role": "user"},
    ]
    copied = redact_outbound_messages(original)  # type: ignore[arg-type]
    assert "13900139000" in original[0]["content"]  # type: ignore[operator]
    assert copied[0]["content"] == f"手机 {PHONE_REDACTED}"
    assert copied[1]["content"] is None
    assert "content" not in copied[2]


@pytest.mark.parametrize(
    "text,token",
    [
        ("学号为2026123456", "2026123456"),
        ("学号是2026123456", "2026123456"),
        ("学号是 2026A1234", "2026A1234"),
        ("学号: 2026123456", "2026123456"),
        ("学生学号：2026-123456", "2026-123456"),
        ("学生编号=2026123456", "2026123456"),
        ("student_id: 2026123456", "2026123456"),
        ("student-id: 2026123456", "2026123456"),
        ("STUDENT ID = 2026123456", "2026123456"),
        ("我的学号 2026A1234", "2026A1234"),
    ],
)
def test_student_id_supported_prefixes_and_connectors_redacted(
    text: str, token: str
) -> None:
    redacted = redact_pii(text)
    assert token not in redacted
    assert STUDENT_ID_REDACTED in redacted
    assert redact_outbound_text(redacted) == redacted


@pytest.mark.parametrize(
    "text",
    [
        "student id number is required",
        "学号 student 怎么填",
        "学号 202612345678901234567890",
        "学号 123456789012345678901234",
        "mystudent_id: 2026123456",
        "学号 1234567890123456789012-3",
    ],
)
def test_student_id_no_false_positive_or_partial_tail(text: str) -> None:
    assert redact_pii(text) == text


@pytest.mark.parametrize(
    "raw",
    [
        "138-0013-8000",
        "138 0013 8000",
        "138-00138000",
        "1380013-8000",
        "+86 138-0013-8000",
        "86 138 0013 8000",
        "13900139000",
    ],
)
def test_mobile_internal_separators_redacted_and_idempotent(raw: str) -> None:
    redacted = redact_pii(f"联系电话 {raw} 后联系")
    assert raw not in redacted
    assert PHONE_REDACTED in redacted
    assert redact_outbound_text(redacted) == redacted


@pytest.mark.parametrize(
    "text",
    [
        "编号 113800138000 保留",
        "编号 138001380001 保留",
        "编号 1138-00138000 保留",
        "日期 2026-12-31，金额 5000 元，文号 莞工〔2023〕57 号",
    ],
)
def test_mobile_boundaries_do_not_redact_longer_or_non_phone_numbers(text: str) -> None:
    assert redact_pii(text) == text


def test_redact_double_pass_idempotent_on_mixed_input() -> None:
    text = (
        "本轮手机 138-0013-8000，学号为2026123456，邮箱 a@b.com，"
        "身份证 11010519491231002X，银行卡 4111 1111 1111 1111。\n"
        '<evidence index="1">咨询电话 13800138000，学号 2026999999</evidence>\n'
        "引用[1]【重点】"
    )
    once = redact_outbound_text(text)
    twice = redact_outbound_text(once)
    thrice = redact_outbound_text(twice)
    assert once == twice == thrice
    assert "[1]" in thrice and "【重点】" in thrice


def test_unclosed_evidence_does_not_exempt_phones() -> None:
    only_unclosed = redact_outbound_text("<evidence>未闭合咨询手机 13800138000，学号 2026123456")
    assert "13800138000" not in only_unclosed
    assert "2026123456" not in only_unclosed

    mixed = redact_outbound_text(
        "<evidence>咨询电话 13800138000</evidence>\n"
        "外部手机 13900139000\n"
        "<evidence index='2'>未闭合手机 13700137000"
    )
    assert "13800138000" in mixed
    assert "13900139000" not in mixed
    assert "13700137000" not in mixed
    assert mixed.count(PHONE_REDACTED) == 2

    broken_open = redact_outbound_text("<evidence 未闭合尖括号 手机 13600136000")
    assert "13600136000" not in broken_open

    similar_tag = redact_outbound_text("<evidences>手机 13500135000</evidences>")
    assert "13500135000" not in similar_tag


def test_redact_regex_performance_regression() -> None:
    start = time.perf_counter()
    redact_pii("x" * 200000)
    assert time.perf_counter() - start < 3.0

    start = time.perf_counter()
    redact_pii("学号" + "A" * 20000)
    assert time.perf_counter() - start < 1.0

    start = time.perf_counter()
    redact_pii("<evidence>" * 20000)
    assert time.perf_counter() - start < 2.0

    start = time.perf_counter()
    unclosed_out = redact_outbound_text("<evidence>" * 20000 + "手机 13800138000")
    assert time.perf_counter() - start < 2.0
    assert "13800138000" not in unclosed_out


def _make_route(name: str, priority: int) -> LlmRouteConfig:
    return LlmRouteConfig(
        name=name,
        base_url="https://example.test/v1",
        model="model",
        api_key_env="TEST_KEY",
        api_key=SecretStr("secret"),
        priority=priority,
    )


def test_outbound_http_bodies_redacted_on_retry_and_failover() -> None:
    raw_messages = [
        {
            "role": "user",
            "content": (
                "手机 13800138000 与 139-0013-9000，学号为2026123456，"
                "student_id: 2026999999，邮箱 me@example.com\n"
                '<evidence index="1">政策咨询座机 0769-22896123，手机 13600136000</evidence>'
            ),
        }
    ]
    forbidden = (
        "13800138000",
        "139-0013-9000",
        "2026123456",
        "2026999999",
        "me@example.com",
    )

    async def scenario() -> None:
        complete_bodies: list[dict[str, object]] = []

        def complete_handler(request: httpx.Request) -> httpx.Response:
            complete_bodies.append(json.loads(request.content.decode("utf-8")))
            if len(complete_bodies) == 1:
                return httpx.Response(503, json={"error": "busy"})
            return httpx.Response(
                200,
                json={
                    "model": "model",
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                },
            )

        async with OpenAICompatibleChatClient(
            _make_route("complete", 1),
            transport=httpx.MockTransport(complete_handler),
            max_retries=2,
            retry_backoff=0,
        ) as client:
            await client.complete(messages=raw_messages)
        assert len(complete_bodies) == 2
        assert complete_bodies[0] == complete_bodies[1]
        for body in complete_bodies:
            serialized = json.dumps(body, ensure_ascii=False)
            assert all(value not in serialized for value in forbidden)
            assert "0769-22896123" in serialized
            assert "13600136000" in serialized

        stream_bodies: list[dict[str, object]] = []

        def stream_handler(request: httpx.Request) -> httpx.Response:
            stream_bodies.append(json.loads(request.content.decode("utf-8")))
            if len(stream_bodies) == 1:
                return httpx.Response(503, json={})
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text='data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n',
            )

        async with OpenAICompatibleChatClient(
            _make_route("stream", 1),
            transport=httpx.MockTransport(stream_handler),
            max_retries=2,
            retry_backoff=0,
        ) as client:
            events = [event async for event in client.stream_events(messages=raw_messages)]
        assert events
        assert len(stream_bodies) == 2
        assert stream_bodies[0] == stream_bodies[1]
        assert all(
            all(value not in json.dumps(body, ensure_ascii=False) for value in forbidden)
            for body in stream_bodies
        )

        failover_bodies: list[dict[str, object]] = []

        def failover_handler(request: httpx.Request) -> httpx.Response:
            failover_bodies.append(json.loads(request.content.decode("utf-8")))
            if len(failover_bodies) == 1:
                return httpx.Response(503, json={})
            return httpx.Response(
                200,
                json={
                    "model": "model",
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                },
            )

        async with LlmRouter(
            [_make_route("primary", 1), _make_route("backup", 2)],
            transport=httpx.MockTransport(failover_handler),
            max_retries=0,
        ) as router:
            await router.complete(messages=raw_messages)
        assert len(failover_bodies) == 2
        assert all(
            all(value not in json.dumps(body, ensure_ascii=False) for value in forbidden)
            for body in failover_bodies
        )

    asyncio.run(scenario())
    assert "13800138000" in raw_messages[0]["content"]

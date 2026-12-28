"""出站 PII 脱敏守卫（Issue #112 第一批 D 切片）纯函数与 payload 入口回归。"""

from __future__ import annotations

from types import SimpleNamespace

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

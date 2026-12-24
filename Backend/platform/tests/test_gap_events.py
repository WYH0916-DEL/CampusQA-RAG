"""FR-A11 自动缺口事件：问题摘要脱敏与规范化键纯函数回归。"""

from __future__ import annotations

from campusqa_platform.gap_events import (
    AUTO_GAP_REASONS,
    normalize_auto_gap_key,
    sanitize_auto_gap_title,
)


def test_auto_gap_reasons_cover_automatic_signals_only() -> None:
    assert AUTO_GAP_REASONS == {"refused", "partial", "down", "quality"}
    assert "clarify" not in AUTO_GAP_REASONS
    assert "unsupported" not in AUTO_GAP_REASONS
    assert "correction" not in AUTO_GAP_REASONS


def test_auto_gap_title_redacts_personal_and_credential_text() -> None:
    phone = "138" + "12345678"
    id_card = "2026" + "01234567890123"
    email = "student" + "@" + "example.com"
    jwt_value = "eyJ" + "a" * 16 + "." + "b" * 16 + ".signaturePart99"
    api_key = "sk-" + "abcdefghijklmnopqrstuvwx"
    raw = (
        f"  请问{phone}、{id_card}、{email} 如何补办？  "
        f"Authorization: Bearer {jwt_value} 密钥{api_key}  "
    )
    title = sanitize_auto_gap_title(raw)
    assert title.startswith("请问")
    assert "如何补办?" in title
    for leaked in (phone, id_card, email, jwt_value, api_key):
        assert leaked not in title
    assert "[REDACTED_PHONE]" in title
    assert "[REDACTED_ID]" in title
    assert "[REDACTED_EMAIL]" in title
    assert "[REDACTED_KEY]" in title
    assert "\n" not in sanitize_auto_gap_title("第一行\n第二行\x00问题")


def test_auto_gap_title_rejects_empty_or_only_redacted_content() -> None:
    assert sanitize_auto_gap_title("") == ""
    assert sanitize_auto_gap_title("？！……——") == ""
    assert sanitize_auto_gap_title("138" + "12345678") == ""
    assert sanitize_auto_gap_title("a" * 260).__len__() == 200


def test_auto_gap_normalized_key_matches_manual_normalization() -> None:
    assert normalize_auto_gap_key("  海外交流奖学金，申请条件？！ ") == "海外交流奖学金申请条件"
    assert normalize_auto_gap_key("ＡＢＣ　１２３") == "abc123"
    assert normalize_auto_gap_key("！！") == ""

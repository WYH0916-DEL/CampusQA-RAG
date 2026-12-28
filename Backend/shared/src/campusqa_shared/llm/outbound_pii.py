"""出站个人信息（PII）确定性脱敏守卫。

仅做纯函数字符串替换：所有外部模型出站消息在发送前必须经过同一入口；
占位符不含数字、不使用 `[n]` 形式，避免破坏引用编号与数值核验。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}(?!\d)")
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}"
    r"@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,24}"
)
_ID_CARD_RE = re.compile(
    r"(?<![0-9A-Za-z])([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])"
    r"(?![0-9A-Za-z])"
)
_BANK_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){15,18}\d(?!\d)")
_STUDENT_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_])((?:学生学号|学生编号|学号|student[_\s-]id)[\s:：=为是]*)"
    r"([A-Za-z0-9][A-Za-z0-9-]*)",
    re.IGNORECASE,
)

PHONE_REDACTED = "【手机号已脱敏】"
STUDENT_ID_REDACTED = "【学号已脱敏】"
ID_CARD_REDACTED = "【身份证号已脱敏】"
EMAIL_REDACTED = "【邮箱已脱敏】"
BANK_CARD_REDACTED = "【银行卡号已脱敏】"

_ID_CARD_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CARD_CHECK = "10X98765432"


def _valid_id_card(value: str) -> bool:
    try:
        date(int(value[6:10]), int(value[10:12]), int(value[12:14]))
    except ValueError:
        return False
    total = sum(int(n) * w for n, w in zip(value[:17], _ID_CARD_WEIGHTS, strict=True))
    check = _ID_CARD_CHECK[total % 11]
    return value[-1].upper() == check


def _replace_id_card(match: re.Match[str]) -> str:
    value = match.group(0)
    return ID_CARD_REDACTED if _valid_id_card(value) else value


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def _replace_bank_card(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = re.sub(r"[ -]", "", raw)
    if 16 <= len(digits) <= 19 and _luhn_valid(digits):
        return BANK_CARD_REDACTED
    return raw


def _replace_student_id(match: re.Match[str]) -> str:
    token = match.group(2)
    compact = token.replace("-", "")
    if (
        not 6 <= len(compact) <= 20
        or token.endswith("-")
        or "--" in token
        or not any("0" <= ch <= "9" for ch in token)
    ):
        return match.group(0)
    return f"{match.group(1)}{STUDENT_ID_REDACTED}"


def _next_evidence_open(text: str, pos: int) -> tuple[int, int] | None:
    while True:
        start = text.find("<evidence", pos)
        if start == -1:
            return None
        name_end = start + len("<evidence")
        if name_end < len(text) and (text[name_end].isalnum() or text[name_end] == "_"):
            pos = name_end
            continue
        tag_end = text.find(">", name_end)
        if tag_end == -1:
            return None
        return start, tag_end + 1


def redact_pii(text: str, *, preserve_public_phones: bool = False) -> str:
    """对单段文本做不可逆占位替换；evidence 中公开办公/咨询电话可保留。"""

    if not text:
        return text
    result = _EMAIL_RE.sub(EMAIL_REDACTED, text)
    result = _ID_CARD_RE.sub(_replace_id_card, result)
    if not preserve_public_phones:
        result = _MOBILE_RE.sub(PHONE_REDACTED, result)
    result = _BANK_CARD_RE.sub(_replace_bank_card, result)
    return _STUDENT_ID_RE.sub(_replace_student_id, result)


def redact_outbound_text(text: str) -> str:
    """出站文本统一入口：成对 `<evidence>...</evidence>` 内保留公开政策电话，其余按规则脱敏。

    线性游标切分：游标只向前推进，每个字符至多被查找扫描常数次。
    未闭合规则：只有其后存在 `</evidence>` 的 `<evidence...>` 才算证据区间；未闭合起始标签
    （或缺少 `>` 的残缺标签）不开启手机号豁免，其后到文末的剩余文本统一按普通文本脱敏。
    """

    if not text:
        return text
    parts: list[str] = []
    cursor = 0
    close_tag = "</evidence>"
    while True:
        opening = _next_evidence_open(text, cursor)
        if opening is None:
            break
        open_start, content_start = opening
        close_start = text.find(close_tag, content_start)
        if close_start == -1:
            break
        close_end = close_start + len(close_tag)
        parts.append(redact_pii(text[cursor:open_start]))
        parts.append(
            redact_pii(
                text[open_start:close_end],
                preserve_public_phones=True,
            )
        )
        cursor = close_end
    parts.append(redact_pii(text[cursor:]))
    return "".join(parts)


def redact_outbound_messages(
    messages: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """返回所有出站消息的脱敏副本，不修改调用方传入的 messages。"""

    sanitized: list[dict[str, Any]] = []
    for message in messages:
        copy = dict(message)
        content = copy.get("content")
        if isinstance(content, str):
            copy["content"] = redact_outbound_text(content)
        sanitized.append(copy)
    return sanitized


__all__ = [
    "BANK_CARD_REDACTED",
    "EMAIL_REDACTED",
    "ID_CARD_REDACTED",
    "PHONE_REDACTED",
    "STUDENT_ID_REDACTED",
    "redact_outbound_messages",
    "redact_outbound_text",
    "redact_pii",
]

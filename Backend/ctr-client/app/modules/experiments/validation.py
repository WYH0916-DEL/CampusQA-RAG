"""实验请求纯校验与 If-Match / ID 解析函数。"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from app.core.errors import AppError
from app.modules.experiments.constants import BEIJING, GROUP_ORDER

_ID_STR_RE = re.compile(r"^[1-9][0-9]{0,18}$")
_SNAPSHOT_RE = re.compile(r"^csnap_[0-9a-f]{64}$")
_AS_OF_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_IDCARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}")
_APIKEY_RE = re.compile(r"sk-[A-Za-z0-9]{16,}")
_LABELED_ID_RE = re.compile(r"(?:学号|工号|账号)\s*[:：#]?\s*\d{5,}")
_ARM_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")


def ensure_clean_string(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError("字段必须为字符串")
    for ch in raw:
        code = ord(ch)
        if code == 0 or 0xD800 <= code <= 0xDFFF:
            raise ValueError("字符串包含非法控制字符或代理项")
    return raw


def validate_question_text(raw: Any) -> str:
    value = ensure_clean_string(raw).strip()
    if not 1 <= len(value) <= 1000:
        raise ValueError("question 去空白后长度须为 1～1000 字")
    if any(
        p.search(value)
        for p in (_PHONE_RE, _IDCARD_RE, _EMAIL_RE, _JWT_RE, _APIKEY_RE, _LABELED_ID_RE)
    ):
        raise ValueError(
            "question 含手机号、证件号、邮箱、密钥或个人编号等敏感信息，请脱敏后再提交"
        )
    return value


def validate_groups(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        raise ValueError("groups 必须为字符串数组")
    for item in raw:
        ensure_clean_string(item)
    if "A" in raw:
        raise ValueError("在线对照仅支持 B～F，A 组仅只读展示离线归档结果")
    if any(g not in GROUP_ORDER for g in raw):
        raise ValueError("groups 元素仅允许大写字母 B～F")
    if len(set(raw)) != len(raw):
        raise ValueError("分组代码不可重复")
    if not 2 <= len(raw) <= 5:
        raise ValueError("在线对照 groups 至少选择 2 组且最多 5 组")
    order_map = {g: idx for idx, g in enumerate(GROUP_ORDER)}
    return sorted(raw, key=lambda g: order_map[g])


def validate_rerun_groups(raw: Any) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("rerunGroups 必须为非空字符串数组")
    for item in raw:
        ensure_clean_string(item)
    if "A" in raw:
        raise ValueError("rerunGroups 不允许包含 A 组")
    if any(g not in GROUP_ORDER for g in raw):
        raise ValueError("rerunGroups 元素仅允许大写字母 B～F")
    if len(set(raw)) != len(raw):
        raise ValueError("rerunGroups 分组代码不可重复")
    order_map = {g: idx for idx, g in enumerate(GROUP_ORDER)}
    return sorted(raw, key=lambda g: order_map[g])


def validate_rerun_groups_loose(raw: Any) -> list[str]:
    """先做与模式无关的结构校验，legacy/custom 白名单在模型 after 校验分流。"""

    if not isinstance(raw, list) or not raw:
        raise ValueError("rerunGroups 必须为非空字符串数组")
    normalized: list[str] = []
    for item in raw:
        cleaned = ensure_clean_string(item).strip()
        if not cleaned:
            raise ValueError("rerunGroups 元素不得为空字符串")
        normalized.append(cleaned)
    if len(set(normalized)) != len(normalized):
        raise ValueError("rerunGroups 分组代码不可重复")
    return sorted(normalized)


def validate_custom_arm_key(raw: Any) -> str:
    value = ensure_clean_string(raw).strip()
    if not _ARM_KEY_RE.fullmatch(value):
        raise ValueError("armKey 须匹配 ^[a-z][a-z0-9_-]{1,31}$")
    return value


def validate_custom_arm_label(raw: Any) -> str:
    raw_value = ensure_clean_string(raw)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_value):
        raise ValueError("label 不得包含控制字符")
    value = raw_value.strip()
    if not 1 <= len(value) <= 80:
        raise ValueError("label 去空白后长度须为 1～80 字")
    return value


def validate_custom_rerun_subset(rerun_groups: list[str] | None, arm_keys: set[str]) -> None:
    if rerun_groups is None:
        return
    for item in rerun_groups:
        if not _ARM_KEY_RE.fullmatch(item):
            raise ValueError("custom 模式 rerunGroups 元素必须为合法 armKey")
        if item not in arm_keys:
            raise ValueError("custom 模式 rerunGroups 必须存在于 customArms 的 armKey 集合")


def validate_snapshot_id(raw: Any) -> str:
    value = ensure_clean_string(raw).strip()
    if not _SNAPSHOT_RE.fullmatch(value):
        raise ValueError("snapshotId 必须为 csnap_ 加 64 位小写十六进制字符串")
    return value


def validate_as_of(raw: Any) -> date:
    value = ensure_clean_string(raw).strip()
    if not _AS_OF_RE.fullmatch(value):
        raise ValueError("asOf 必须为 YYYY-MM-DD 纯日期字符串")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError("asOf 不是合法日历日期") from None
    if parsed > datetime.now(BEIJING).date():
        raise ValueError("asOf 不得晚于北京时间今天")
    return parsed


def positive_id_value(raw: Any) -> int:
    value = ensure_clean_string(raw)
    if not _ID_STR_RE.fullmatch(value) or int(value) > 2**63 - 1:
        raise ValueError("ID 必须为正整数字符串（无前导零且不超过 bigint）")
    return int(value)


def parse_path_run_id(raw: str) -> int:
    try:
        return positive_id_value(raw)
    except ValueError:
        raise AppError(404, "NOT_FOUND", "实验批次不存在") from None


def parse_query_created_by(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return positive_id_value(raw)
    except ValueError:
        raise AppError(422, "VALIDATION_ERROR", "createdBy 必须为正整数字符串") from None


def parse_if_match_header(values: list[str]) -> int | None:
    """解析 If-Match 头列表（0 个返回 None，重复/非法 400）。"""

    if len(values) > 1:
        raise AppError(
            400,
            "BAD_REQUEST",
            "If-Match 请求头只能提供一次",
            [{"field": "If-Match", "message": "请求头不能重复"}],
        )
    if not values:
        return None
    value = values[0].strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1].strip()
    if not re.fullmatch(r"[0-9]+", value):
        raise AppError(
            400,
            "BAD_REQUEST",
            "If-Match 必须为正整数评分 revision",
            [{"field": "If-Match", "message": '必须为正整数，如 "2"'}],
        )
    number = int(value)
    if not 1 <= number <= 2**31 - 1:
        raise AppError(
            400,
            "BAD_REQUEST",
            "If-Match 必须为正整数评分 revision",
            [{"field": "If-Match", "message": "取值范围须为 1～2147483647"}],
        )
    return number


def seconds_to_next_beijing_midnight() -> int:
    now = datetime.now(BEIJING)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((midnight - now).total_seconds()))

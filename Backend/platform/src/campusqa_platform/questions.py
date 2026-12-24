"""标准问文本规范化：统一空白、标点与大小写，保留否定词、数字、日期和比较符号。"""

from __future__ import annotations

import re
import unicodedata

_NON_KEY_PUNCTUATION = re.compile(
    r"[，。！？、；：,.!?;:\"'“”‘’（）()\[\]【】{}《》〈〉…·—–_/\\|~`@#$^&*]+"
)
_WHITESPACE = re.compile(r"\s+")


def normalize_question_key(question: str) -> str:
    """生成标准问唯一键：全半角统一、小写、关键标点替换为空格并压缩空白。"""

    if not isinstance(question, str):
        raise TypeError("question must be a string")
    normalized = unicodedata.normalize("NFKC", question).strip().lower()
    normalized = _NON_KEY_PUNCTUATION.sub(" ", normalized)
    normalized = _WHITESPACE.sub(" ", normalized).strip()
    if not normalized:
        raise ValueError("question must contain non-punctuation text")
    return normalized

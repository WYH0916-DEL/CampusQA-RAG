"""API-031 全文检索：查询清洗、词元、命中片段与码点高亮区间。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

MIN_QUERY_CHARS = 2
MAX_QUERY_CHARS = 100
MAX_QUERY_TOKENS = 64
SNIPPET_MAX_CHARS = 220
SNIPPET_CONTEXT_CHARS = 60

_TOKEN_SAFE_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{1,20}$")


class SearchQueryError(ValueError):
    """搜索关键词不满足契约（清洗后 2～100 字、无非法控制字符）。"""


@dataclass(frozen=True, slots=True)
class SearchSnippet:
    """命中片段及片段内从零起的码点索引高亮区间（左闭右开）。"""

    snippet: str
    highlights: tuple[tuple[int, int], ...]


def clean_query(raw: object) -> str:
    """清洗搜索关键词：去首尾空白、折叠内部空白，校验 2～100 字。"""

    if not isinstance(raw, str):
        raise SearchQueryError("搜索关键词必须为字符串")
    if "\x00" in raw or any("\ud800" <= ch <= "\udfff" for ch in raw):
        raise SearchQueryError("搜索关键词含不可保存的控制字符")
    cleaned = re.sub(r"\s+", " ", raw).strip()
    if len(cleaned) < MIN_QUERY_CHARS:
        raise SearchQueryError("搜索关键词至少需要 2 个字符")
    if len(cleaned) > MAX_QUERY_CHARS:
        raise SearchQueryError("搜索关键词不能超过 100 个字符")
    return cleaned


def query_tokens(query: str) -> tuple[str, ...]:
    """复用与数据入库一致的词元规则（中文二元切词 + ASCII 词元），去重保序。"""

    from app.rag.turn.embeddings import tokenize_lexical

    seen: set[str] = set()
    result: list[str] = []
    for token in tokenize_lexical(query):
        if token in seen or not _TOKEN_SAFE_RE.fullmatch(token):
            continue
        seen.add(token)
        result.append(token)
        if len(result) >= MAX_QUERY_TOKENS:
            break
    return tuple(result)


def _find_all(text: str, needle: str) -> list[tuple[int, int]]:
    if not needle:
        return []
    text_lower = text.lower()
    needle_lower = needle.lower()
    if len(text_lower) == len(text) and len(needle_lower) == len(needle):
        haystack, target = text_lower, needle_lower
    else:
        haystack, target = text, needle
    positions: list[tuple[int, int]] = []
    start = 0
    step = max(1, len(target))
    while True:
        index = haystack.find(target, start)
        if index < 0:
            return positions
        positions.append((index, index + len(target)))
        start = index + step


def _merge_ranges(ranges: Sequence[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return tuple(merged)


def build_snippet(content: str, query: str, tokens: Sequence[str]) -> SearchSnippet:
    """从知识块正文截取命中片段，返回纯文本片段与码点区间高亮。"""

    text = content or ""
    if not text:
        return SearchSnippet("", ())

    exact_positions = _find_all(text, query)
    first_match: tuple[int, int] | None = None
    if exact_positions:
        first_match = exact_positions[0]
    else:
        for token in tokens:
            token_positions = _find_all(text, token)
            if token_positions:
                first_match = token_positions[0]
                break

    if first_match is None:
        start, end = 0, min(len(text), SNIPPET_MAX_CHARS)
    else:
        first_start, first_end = first_match
        start = max(0, first_start - SNIPPET_CONTEXT_CHARS)
        end = min(len(text), first_end + SNIPPET_CONTEXT_CHARS)
        if end - start > SNIPPET_MAX_CHARS:
            end = min(len(text), start + SNIPPET_MAX_CHARS)
        if end < first_end:
            end = first_end

    window = text[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    snippet = f"{prefix}{window}{suffix}"
    if first_match is None:
        return SearchSnippet(snippet, ())

    ranges: list[tuple[int, int]] = []
    if exact_positions:
        ranges.extend((s + len(prefix), e + len(prefix)) for s, e in _find_all(window, query))
    else:
        for token in tokens:
            ranges.extend((s + len(prefix), e + len(prefix)) for s, e in _find_all(window, token))
    upper_bound = len(prefix) + len(window)
    merged = tuple(
        (max(0, start_pos), min(upper_bound, end_pos))
        for start_pos, end_pos in _merge_ranges(ranges)
        if start_pos < upper_bound
    )
    return SearchSnippet(snippet, merged)

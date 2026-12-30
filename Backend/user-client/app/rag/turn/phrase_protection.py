"""#222 切片 1.5：原词精确短语保护——稀有原词命中块进入精排池（不改阈值/SQL/接口）。"""

from __future__ import annotations

import re
from collections.abc import Sequence

from campusqa_shared.rag.contracts import EvidenceCandidate

_CLAUSE_NO_RE = re.compile(r"第[一二三四五六七八九十百零\d]+条")
_QUOTED_PHRASE_RE = re.compile(r"[“\"]([^”\"]{2,30})[”\"]")
# 按疑问词、情态助词与虚词切分连续串，保留有语义的原词片段（如“嫖娼”“喝酒”）。
_PHRASE_SPLIT_RE = re.compile(
    r"[^\u4e00-\u9fffA-Za-z0-9]+"
    r"|能不能|能否|是不是|是否|会不会|该不该|应不应该|怎么办"
    r"|怎么|怎样|如何|为什么|什么|哪些|哪个|哪里|几点|多少"
    r"|请问|想问|我想问|想知道|问一下|一下"
    r"|可以|需要|吗|呢|吧|啊|呀|会|被|把|让|的|了|着|过|和|与|及|或|在|要|是|有"
)
_LEADING_FILLER_RE = re.compile(r"^(?:那|这|我|你|他|她)+")


def extract_original_phrases(query: str) -> list[str]:
    """从原始问句提取候选原词短语（引号短语、条款号、去虚词片段），去重保序。"""

    if not query or not query.strip():
        return []
    raw: list[str] = []
    raw.extend(p.strip() for p in _QUOTED_PHRASE_RE.findall(query) if p.strip())
    raw.extend(_CLAUSE_NO_RE.findall(query))
    for segment in _PHRASE_SPLIT_RE.split(query):
        seg = _LEADING_FILLER_RE.sub("", segment.strip()).strip()
        if 2 <= len(seg) <= 24:
            raw.append(seg)
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def build_phrase_protected_pool(
    *,
    original_query: str,
    candidates: Sequence[EvidenceCandidate],
    limit: int,
    max_extra: int = 3,
) -> tuple[list[EvidenceCandidate], list[str]]:
    """返回（送入精排的候选池, 额外保护块 ID 字符串列表）。

    - 只从已通过策略过滤的 ``candidates`` 尾部（第 ``limit`` 名之后）挑选保护块，
      不绕过权限/有效期/适用范围过滤，也不挤掉原 top-``limit`` 任何候选；
    - 仅保护在当前候选池内具区分度的原词短语（命中候选数在 ``1..max(2, N//4)`` 之间），
      避免泛词触发扩池；最多额外追加 ``max_extra`` 个候选；
    - 追加候选仍需经后续 ``apply_rerank`` 正常打分并满足 ``rerank_threshold`` 与 ``top_k``。
    """

    base = list(candidates[:limit] if limit > 0 else candidates)
    if limit <= 0 or max_extra <= 0 or len(candidates) <= limit:
        return base, []

    phrases = extract_original_phrases(original_query)
    if not phrases:
        return base, []

    pool_size = len(candidates)
    max_specific_df = max(2, pool_size // 4)
    specific_positions: list[tuple[str, list[int]]] = []
    for phrase in phrases:
        folded = phrase.lower()
        positions = [
            idx for idx, cand in enumerate(candidates) if folded in str(cand.content).lower()
        ]
        if 1 <= len(positions) <= max_specific_df:
            specific_positions.append((phrase, positions))

    if not specific_positions:
        return base, []

    base_ids = {c.chunk_id for c in base}
    tail_ranked: list[tuple[int, int, int, EvidenceCandidate]] = []
    for idx in range(limit, pool_size):
        cand = candidates[idx]
        if cand.chunk_id in base_ids:
            continue
        matched_lens: list[int] = []
        matched_dfs: list[int] = []
        content_folded = str(cand.content).lower()
        for phrase, positions in specific_positions:
            if phrase.lower() in content_folded:
                matched_lens.append(len(phrase))
                matched_dfs.append(len(positions))
        if not matched_lens:
            continue
        # 依次偏好：命中最长短语更长、匹配稀有度更高（命中数更少）、池内名次更靠前。
        tail_ranked.append((-max(matched_lens), min(matched_dfs), idx, cand))

    tail_ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    extras = [item[3] for item in tail_ranked[:max_extra]]
    return base + extras, [str(c.chunk_id) for c in extras]


__all__ = ["build_phrase_protected_pool", "extract_original_phrases"]

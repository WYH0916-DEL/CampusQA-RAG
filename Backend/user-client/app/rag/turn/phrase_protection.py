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
    max_replace: int = 2,
) -> tuple[list[EvidenceCandidate], list[str], list[str]]:
    """在 ``limit`` 精排预算硬上限内做“替换式”原词短语保护，绝不扩池。

    返回 ``(送入精排的候选池, 保护进入精排池的尾部块ID, 被替换的原池块ID)``：
    - ``limit <= 0`` 表示配置不截断，原样返回全部候选、不做替换；
    - 返回池长度严格 ``<= limit``，``candidate_limit`` 配置语义不变；
    - 只从第 ``limit`` 名之后（原本进不了精排池的尾部）挑稀有原词命中块，优先替换 base 中
      自身不含原词短语、且同文档占位较多 / 池内排名靠后的冗余候选；最多替换 ``max_replace`` 个；
    - base 中自身已命中原词短语的候选受保护不被替换；调用方须先完成权限/有效期过滤，
      本函数只从已过滤的 ``candidates`` 中选取；后续仍走原 ``rerank_threshold`` 与 ``top_k``。
    """

    if limit <= 0:
        return list(candidates), [], []
    base = list(candidates[:limit])
    if not base or len(candidates) <= limit or max_replace <= 0:
        return base, [], []

    phrases = extract_original_phrases(original_query)
    if not phrases:
        return base, [], []

    pool_size = len(candidates)
    max_specific_df = max(2, pool_size // 4)
    specific_df: list[tuple[str, int]] = []
    for phrase in phrases:
        folded = phrase.lower()
        df = sum(1 for cand in candidates if folded in str(cand.content).lower())
        if 1 <= df <= max_specific_df:
            specific_df.append((folded, df))

    if not specific_df:
        return base, [], []

    base_ids = {c.chunk_id for c in base}
    base_matches: list[bool] = [
        any(pf in str(cand.content).lower() for pf, _ in specific_df) for cand in base
    ]
    doc_counts: dict[object, int] = {}
    for cand in base:
        doc_counts[cand.document_id] = doc_counts.get(cand.document_id, 0) + 1

    tail_ranked: list[tuple[int, int, int, EvidenceCandidate]] = []
    for idx in range(limit, pool_size):
        cand = candidates[idx]
        if cand.chunk_id in base_ids:
            continue
        content_folded = str(cand.content).lower()
        matched_lens = [len(pf) for pf, _ in specific_df if pf in content_folded]
        if not matched_lens:
            continue
        matched_dfs = [df for pf, df in specific_df if pf in content_folded]
        tail_ranked.append((-max(matched_lens), min(matched_dfs), idx, cand))

    if not tail_ranked:
        return base, [], []
    tail_ranked.sort(key=lambda item: (item[0], item[1], item[2]))

    # 替换槽位：优先替换不含原词短语、同文档占位多、池内名次靠后（索引大）的候选。
    replaceable = [i for i in range(len(base)) if not base_matches[i]]
    replaceable.sort(key=lambda i: (-doc_counts[base[i].document_id], -i))
    count = min(len(tail_ranked), len(replaceable), max_replace)
    if count <= 0:
        return base, [], []

    slots = sorted(replaceable[:count])
    slot_set = set(slots)
    chosen_tail = [item[3] for item in tail_ranked[:count]]
    new_pool = [cand for i, cand in enumerate(base) if i not in slot_set] + chosen_tail
    return (
        new_pool,
        [str(c.chunk_id) for c in chosen_tail],
        [str(base[i].chunk_id) for i in slots],
    )


__all__ = ["build_phrase_protected_pool", "extract_original_phrases"]

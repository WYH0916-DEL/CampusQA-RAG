"""阶段 A（#198）：纯标准库 BM25 与生产等价中文/ASCII 分词（零 DB、零外网）。

`search_tokens` 与 `Backend/ctr-client/app/modules/documents/parsing.py::search_tokens`
保持同一规则：ASCII/数字/下划线词元整体保留；中文连续串切二元（单字保留）。
`bm25_pool_scores` 只在当前传入候选池内计算局部 IDF/avgdl/BM25（k1=1.5, b=0.75），
不建全库词索引，不访问数据库/网络；分数顺序与 `contents` 一一对应。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")
BM25_K1 = 1.5
BM25_B = 0.75

__all__ = ["BM25_B", "BM25_K1", "bm25_pool_scores", "search_tokens"]


def search_tokens(text: str) -> list[str]:
    """与生产 ctr parsing.search_tokens 等价的中文二元 + ASCII 词元切分。"""

    features: list[str] = []
    for token in _TOKEN_RE.findall(text.lower()):
        if ord(token[0]) < 128 or len(token) == 1:
            features.append(token)
        else:
            features.extend(token[index : index + 2] for index in range(len(token) - 1))
    return features


def bm25_pool_scores(
    query: str,
    contents: Sequence[str],
    *,
    k1: float = BM25_K1,
    b: float = BM25_B,
) -> list[float]:
    """在候选池 contents 内计算局部 BM25 分数，返回与 contents 等长的列表。"""

    docs = [search_tokens(str(content)) for content in contents]
    n = len(docs)
    if n == 0:
        return []
    terms = search_tokens(query)
    if not terms:
        return [0.0] * n

    docs_tf = [Counter(tokens) for tokens in docs]
    doc_lens = [len(tokens) for tokens in docs]
    avgdl = sum(doc_lens) / n if sum(doc_lens) > 0 else 1.0
    df: Counter[str] = Counter()
    for tf in docs_tf:
        for term in tf:
            df[term] += 1

    scores: list[float] = []
    for tf, dl in zip(docs_tf, doc_lens, strict=True):
        total = 0.0
        for term in terms:
            freq = tf.get(term, 0)
            if not freq:
                continue
            idf = math.log(1.0 + (n - df[term] + 0.5) / (df[term] + 0.5))
            denom = freq + k1 * (1.0 - b + b * dl / avgdl)
            total += idf * (freq * (k1 + 1.0)) / denom
        scores.append(total)
    return scores

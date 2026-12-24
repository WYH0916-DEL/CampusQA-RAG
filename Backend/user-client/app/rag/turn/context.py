"""上下文轮次窗口裁剪与留痕（AC-U01-05）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ContextTurn:
    user_seq: int
    assistant_seq: int
    question: str
    answer: str
    outcome: str


@dataclass(frozen=True, slots=True)
class ContextWindow:
    turns: list[ContextTurn]
    used_turn_seqs: list[int]
    dropped_turn_seqs: list[int]


def build_context_window(
    rows: Sequence[Mapping[str, Any]],
    *,
    context_turns: int,
    char_budget: int = 6000,
) -> ContextWindow:
    """最多保留最近 contextTurns 轮，超长时从最旧轮整轮裁剪并记录序号。

    rows 按用户提问 seq_no 升序传入（其中末尾 contextTurns 条为最近轮次）。
    """

    turns = [
        ContextTurn(
            user_seq=int(r["user_seq"]),
            assistant_seq=int(r["assistant_seq"]),
            question=str(r["question"]),
            answer=str(r["answer"]),
            outcome=str(r["outcome"]),
        )
        for r in rows
    ]
    if context_turns <= 0:
        return ContextWindow(
            turns=[],
            used_turn_seqs=[],
            dropped_turn_seqs=sorted(t.user_seq for t in turns),
        )

    cut = max(0, len(turns) - context_turns)
    dropped_seqs = [t.user_seq for t in turns[:cut]]
    window = list(turns[cut:])

    def _total_chars(items: list[ContextTurn]) -> int:
        return sum(len(t.question) + len(t.answer) for t in items)

    while window and _total_chars(window) > char_budget:
        removed = window.pop(0)
        dropped_seqs.append(removed.user_seq)

    return ContextWindow(
        turns=window,
        used_turn_seqs=sorted(t.user_seq for t in window),
        dropped_turn_seqs=sorted(dropped_seqs),
    )

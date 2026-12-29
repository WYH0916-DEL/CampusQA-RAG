"""#140 Top 4：自带主语独立问句不拼旧事项前缀、省略/指代/补条件追问保留继承。"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from campusqa_shared.rag.contracts import SemanticFrame
from campusqa_shared.rag.frame import FrameResolver
from test_chat_ask_contract import (
    FakeModelProvider,
    FakeRouter,
    _make_ask_data,
    _parse_sse,
    _patch_service_db,
)

from app.core.config import Settings
from app.modules.chat import ask_service as ask_mod
from app.modules.chat.ask_service import ChatAskService

_BASE = SemanticFrame(topic_id=2, matter="蓝桥奖", campus="南校区", confirmed={"campus": "南校区"})


def _resolve(content: str) -> str:
    _, rewritten = FrameResolver().resolve_turn(
        content=content,
        explicit_topic_id=None,
        effective_topic_id=None,
        explicit_as_of=None,
        user_identity=None,
        base_frame=_BASE,
    )
    return rewritten


@pytest.mark.parametrize(
    "q",
    [
        "处分申诉流程是什么",
        "校园网怎么缴费",
        "宿舍空调怎么报修",
        "学生休学最长几年",
        "一卡通丢了怎么办",
        "校园网缴费入口在哪",
        "转专业什么时候截止",
    ],
)
def test_independent_self_contained_questions_do_not_prepend_old_matter(q: str) -> None:
    assert _resolve(q) == q


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("那金额是多少", "蓝桥奖 那金额是多少"),
        ("我在北校区", "蓝桥奖 我在北校区"),
        ("南校区和北校区有什么区别？", "蓝桥奖 南校区和北校区有什么区别？"),
        ("什么时候开门", "蓝桥奖 什么时候开门"),
        ("那怎么办", "蓝桥奖 那怎么办"),
        ("本科生能申请吗", "蓝桥奖 本科生能申请吗"),
        ("研究生呢", "蓝桥奖 研究生呢"),
        ("这个怎么续期", "蓝桥奖 这个怎么续期"),
    ],
)
def test_followup_and_condition_supplement_keep_matter_inheritance(q: str, expected: str) -> None:
    assert _resolve(q) == expected


@pytest.mark.parametrize("q", ["处分申诉流程是什么", "校园网怎么缴费"])
async def test_service_retrieval_query_uses_clean_independent_question(monkeypatch, q: str) -> None:
    mocks = _patch_service_db(monkeypatch)
    mocks["base_frame"].return_value = {
        "id": 9,
        "frame_effective": SemanticFrame(topic_id=2, matter="蓝桥奖").to_dict(),
    }
    vector = AsyncMock(return_value=[])
    fulltext = AsyncMock(return_value=[])
    monkeypatch.setattr(ask_mod, "vector_search", vector)
    monkeypatch.setattr(ask_mod, "fulltext_search", fulltext)
    service = ChatAskService(Settings(), model_provider=FakeModelProvider(FakeRouter([])))
    reg = await service.register_turn(session_id=5, user_id=7, data=_make_ask_data(content=q))
    events, _ = _parse_sse(
        [part async for part in service.stream_turn(reg, request_id="req-top4-rewrite")]
    )
    assert events[-1][0] == "done"
    assert fulltext.await_args.kwargs["query_text"] == q
    assert vector.await_args is not None
    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["context"]["rewrittenQuery"] == q

"""#140 Top 5：“现在/目前/当前”问句不沿用历史继承旧 asOf 的优先级契约。"""

from __future__ import annotations

from datetime import date, datetime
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
from app.modules.chat.ask_service import BEIJING_TZ, ChatAskService


@pytest.mark.parametrize("content", ["那现在怎么处理", "目前怎么办理", "当前条件是什么"])
def test_current_time_cue_clears_inherited_as_of_without_resetting_matter(content: str) -> None:
    base = SemanticFrame(matter="蓝桥奖", as_of="2024-03-01", confirmed={"asOf": "2024-03-01"})
    frame, _ = FrameResolver().resolve_turn(
        content=content,
        explicit_topic_id=None,
        effective_topic_id=None,
        explicit_as_of=None,
        user_identity=None,
        base_frame=base,
    )
    assert frame.matter == "蓝桥奖", "本用例要求走同事项非重置路径，避免换事项重置假绿"
    assert frame.as_of is None
    assert "asOf" not in frame.confirmed
    assert base.as_of == "2024-03-01", "不得原地修改调用方传入的 base_frame"


def test_omission_followup_still_inherits_historical_as_of() -> None:
    base = SemanticFrame(matter="蓝桥奖", as_of="2024-03-01", confirmed={"asOf": "2024-03-01"})
    frame, _ = FrameResolver().resolve_turn(
        content="那金额是多少",
        explicit_topic_id=None,
        effective_topic_id=None,
        explicit_as_of=None,
        user_identity=None,
        base_frame=base,
    )
    assert frame.as_of == "2024-03-01"
    assert frame.confirmed["asOf"] == "2024-03-01"


def test_explicit_as_of_wins_even_when_content_mentions_now() -> None:
    base = SemanticFrame(matter="蓝桥奖", as_of="2024-03-01", confirmed={"asOf": "2024-03-01"})
    frame, _ = FrameResolver().resolve_turn(
        content="那现在按什么标准算",
        explicit_topic_id=None,
        effective_topic_id=None,
        explicit_as_of=date(2025, 5, 1),
        user_identity=None,
        base_frame=base,
    )
    assert frame.as_of == "2025-05-01"
    assert frame.confirmed["asOf"] == "2025-05-01"


@pytest.mark.parametrize(
    ("content", "explicit_date", "expected_fixed"),
    [
        ("那现在蓝桥奖怎么申请", None, None),
        ("目前蓝桥奖申请条件", None, None),
        ("那现在蓝桥奖怎么申请", date(2025, 5, 1), date(2025, 5, 1)),
        ("那金额是多少", None, date(2024, 3, 1)),
    ],
)
async def test_service_both_retrieval_routes_and_trace_effective_date(
    monkeypatch, content: str, explicit_date: date | None, expected_fixed: date | None
) -> None:
    mocks = _patch_service_db(monkeypatch)
    mocks["base_frame"].return_value = {
        "id": 9,
        "frame_effective": SemanticFrame(matter="蓝桥奖", as_of="2024-03-01").to_dict(),
    }
    vector = AsyncMock(return_value=[])
    fulltext = AsyncMock(return_value=[])
    monkeypatch.setattr(ask_mod, "vector_search", vector)
    monkeypatch.setattr(ask_mod, "fulltext_search", fulltext)
    service = ChatAskService(Settings(), model_provider=FakeModelProvider(FakeRouter([])))
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content=content, asOf=explicit_date)
    )

    before = datetime.now(BEIJING_TZ).date()
    chunks = [chunk async for chunk in service.stream_turn(reg, request_id="req-asof-top5")]
    after = datetime.now(BEIJING_TZ).date()

    vector.assert_awaited_once()
    fulltext.assert_awaited_once()
    vd = vector.await_args.kwargs["effective_date"]
    fd = fulltext.await_args.kwargs["effective_date"]
    assert vd == fd
    if expected_fixed is not None:
        assert vd == expected_fixed
    else:
        assert before <= vd <= after, f"当前性问句不应沿用 2024-03-01：{vd}"
    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["effectiveDate"] == vd.isoformat()
    assert _parse_sse(chunks)[0][-1][0] == "done"

from __future__ import annotations

import asyncio
from datetime import date

import pytest
from pydantic import ValidationError

from app.rag.contracts import RagTurnInput, StageTrace
from app.rag.pipeline import prepare_query
from app.schemas.rag_config import RAG_CONFIG_KEYS, RagConfig


def test_rag_config_defaults_match_a07_whitelist() -> None:
    config = RagConfig()
    dumped = config.model_dump(by_alias=True)
    assert tuple(dumped) == RAG_CONFIG_KEYS
    assert dumped == {
        "topK": 5,
        "similarityThreshold": 0.45,
        "rerankThreshold": 0.35,
        "rerankEnabled": True,
        "faqHitThreshold": 0.92,
        "contextTurns": 5,
        "temperature": 0.2,
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("topK", 0),
        ("similarityThreshold", 1.1),
        ("rerankThreshold", -0.1),
        ("faqHitThreshold", 2),
        ("contextTurns", 11),
        ("temperature", 2.1),
    ],
)
def test_rag_config_rejects_out_of_range_values(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        RagConfig.model_validate({field: value})


def test_rag_config_rejects_unknown_or_non_strict_values() -> None:
    with pytest.raises(ValidationError):
        RagConfig.model_validate({"fulltextTopK": 50})
    with pytest.raises(ValidationError):
        RagConfig.model_validate({"topK": "5"})
    with pytest.raises(ValidationError):
        RagConfig.model_validate({"rerankEnabled": 1})


def test_pipeline_stage_is_an_explicit_todo() -> None:
    turn = RagTurnInput(
        session_id="session-demo",
        client_request_id="request-demo",
        content="测试问题",
        as_of=date(2026, 12, 22),
    )
    with pytest.raises(NotImplementedError, match="TODO\\(prepare_query\\)"):
        asyncio.run(prepare_query(turn, StageTrace(turn_id="turn-demo")))

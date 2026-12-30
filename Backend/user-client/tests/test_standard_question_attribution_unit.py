from __future__ import annotations

from typing import Any

import pytest

from app.modules.chat import ask_repository


class _FakeConn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any]:
        self.calls.append((query, args))
        return {"id": 10, "seq_no": 2, "created_at": "2026-12-30T00:00:00+08:00"}


@pytest.mark.parametrize(
    ("content", "expected_key"),
    [
        ("国家励志奖学金如何申请？", "国家励志奖学金如何申请"),
        ("国家励志奖学金如何申请！", "国家励志奖学金如何申请"),
        ("！？。", None),
    ],
)
async def test_insert_user_message_appends_normalized_key_as_ninth_sql_arg(
    content: str, expected_key: str | None
) -> None:
    conn = _FakeConn()
    row = await ask_repository.insert_user_message(
        conn,  # type: ignore[arg-type]
        session_id=5,
        seq_no=1,
        client_request_id="c09a7f6e-8890-4b8a-9658-7a1f4c5a1d26",
        content=content,
        topic_id=2,
        as_of=None,
        clarifies_message_id=None,
        frame={"topicId": "2"},
    )
    assert row["id"] == 10
    sql, args = conn.calls[0]
    assert sql is ask_repository.INSERT_USER_SQL
    assert len(args) == 9
    assert args == (
        5,
        1,
        "c09a7f6e-8890-4b8a-9658-7a1f4c5a1d26",
        content,
        2,
        None,
        None,
        '{"topicId":"2"}',
        expected_key,
    )
    compact = " ".join(sql.split())
    assert "standard_question_id" in compact
    assert "standard_questions AS sq" in compact
    assert "topics AS t" in compact
    assert "sq.enabled = true AND t.enabled = true" in compact
    assert "sq.normalized_key = $9::text" in compact

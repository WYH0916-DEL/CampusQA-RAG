"""事务外块向量回填、迁移 0013 离线 DDL 与重排原始 logit trace 纯单测（0 skipped）。"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock

import httpx
import pytest
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.rerank import apply_rerank
from campusqa_shared.rag.retrieve import vector_search
from campusqa_shared.rag.trace_summary import build_candidate_snapshots, snapshot_route_hits

from app.modules.documents import service
from app.modules.documents.backfill import MAIN_VECTOR_WRITE_SQL, SHADOW_VECTOR_WRITE_SQL
from app.modules.documents.parsing import (
    DocumentParseError,
    embed_text,
    embed_texts_async,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION_PATH = BACKEND_DIR / "migrations" / "versions" / "0013_embedding_space_switch.py"


class _Recorder:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, sql: str) -> None:
        self.statements.append(sql)


def _load_0013() -> ModuleType:
    spec = importlib.util.spec_from_file_location("m0013_test", MIGRATION_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0013_offline_ddl_safety_and_linear_link() -> None:
    module = _load_0013()
    assert module.revision == "0013_embedding_space_switch"
    assert module.down_revision == "0012_experiment_tables"
    assert len(module.revision) <= 32
    up, down = _Recorder(), _Recorder()
    module.op = up
    module.upgrade()
    module.op = down
    module.downgrade()
    up_sql = "\n".join(up.statements)
    down_sql = "\n".join(down.statements)
    assert "SECURITY DEFINER" not in up_sql
    assert "campusqa_runtime" not in up_sql
    assert not re.search(r"GRANT\s+[^;]*\b(DELETE|TRUNCATE|ALL PRIVILEGES)\b", up_sql, re.I)
    assert "shadow_embedding" in up_sql and "embedding_space_state" in up_sql
    assert "DROP TABLE IF EXISTS public.embedding_space_state" in down_sql
    assert "campusqa_maintain_timestamps" not in down_sql.replace("'updated_at'", "")
    assert "DROP FUNCTION IF EXISTS public.campusqa_maintain_timestamps" not in down_sql


async def test_embed_texts_explicit_model_id_never_crosses_space() -> None:
    def forbidden_http(_req: httpx.Request) -> httpx.Response:
        raise AssertionError("local-hash 空间不应发起远程嵌入 HTTP")

    settings = type(
        "S",
        (),
        {
            "embedding_base_url": "http://model.test:8081",
            "embedding_model": "BAAI/bge-m3",
            "model_service_api_key": type(
                "K", (), {"get_secret_value": lambda self: ""}
            )(),
            "model_service_timeout_seconds": 5.0,
        },
    )()
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden_http)) as client:
        out = await embed_texts_async(
            ["奖学金"], settings, client=client, model_id="local-hash-v1"
        )
    assert out == [embed_text("奖学金")]

    with pytest.raises(DocumentParseError) as e1:
        await embed_texts_async(["x"], settings, model_id="other-space-model")
    assert e1.value.code == "EMBEDDING_FAILED"

    settings_no_url = type(
        "S",
        (),
        {
            "embedding_base_url": "",
            "embedding_model": "BAAI/bge-m3",
            "model_service_api_key": type(
                "K", (), {"get_secret_value": lambda self: ""}
            )(),
            "model_service_timeout_seconds": 5.0,
        },
    )()
    with pytest.raises(DocumentParseError) as e2:
        await embed_texts_async(["x"], settings_no_url, model_id="BAAI/bge-m3")
    assert e2.value.code == "EMBEDDING_FAILED"


def test_vector_write_sql_has_md5_guard_and_never_bumps_revision() -> None:
    for sql in (MAIN_VECTOR_WRITE_SQL, SHADOW_VECTOR_WRITE_SQL):
        assert "md5(c.content) = u.content_hash" in sql
        assert "revision" not in sql.lower()


class _FakeChunkConn:
    def __init__(self, total: int, matched: int) -> None:
        self.total = total
        self.matched = matched
        self.executed: list[tuple[str, tuple]] = []

    async def fetchval(self, sql: str, *args: object) -> object:
        assert "embedding_space_state" in sql
        return "local-hash-v1"

    async def fetchrow(self, sql: str, *args: object) -> dict[str, int]:
        return {"total": self.total, "matched": self.matched}

    async def execute(self, sql: str, *args: object) -> str:
        self.executed.append((sql, args))
        return "UPDATE 1"


async def test_after_chunk_change_does_no_http_and_marks_dirty_stage(monkeypatch) -> None:
    mock_embed = AsyncMock(side_effect=AssertionError("CRUD 事务内禁止嵌入 HTTP"))
    monkeypatch.setattr(service, "embed_texts_async", mock_embed)
    monkeypatch.setattr(service, "embed_text_async", AsyncMock(), raising=False)

    dirty_conn = _FakeChunkConn(total=3, matched=1)
    await service._after_chunk_change(
        dirty_conn,
        document_id=11,
        version={"id": 101, "version_no": 2},
        actor_id=9,
        request_id="req-h7-1",
        action="chunk.edit",
        target_id=5,
    )
    ver_updates = [s for s, _ in dirty_conn.executed if "UPDATE public.document_versions" in s]
    assert ver_updates and "$3" in ver_updates[0] and "stage" in ver_updates[0]

    clean_conn = _FakeChunkConn(total=3, matched=3)
    await service._after_chunk_change(
        clean_conn,
        document_id=11,
        version={"id": 101, "version_no": 2},
        actor_id=9,
        request_id="req-h7-2",
        action="chunk.edit",
        target_id=5,
    )
    empty_conn = _FakeChunkConn(total=0, matched=0)
    await service._after_chunk_change(
        empty_conn,
        document_id=11,
        version={"id": 101, "version_no": 2},
        actor_id=9,
        request_id="req-h7-3",
        action="chunk.delete",
        target_id=5,
    )
    assert mock_embed.await_count == 0
    empty_sqls = [s for s, _ in empty_conn.executed if "UPDATE public.documents" in s]
    assert any("NO_TEXT" in s or "failed" in s for s in empty_sqls)


def test_probe_report_metrics_and_json_safe() -> None:
    from app.modules.documents.vector_space import build_probe_report

    passed, report = build_probe_report(
        [(1, [1, 2, 3]), (2, [9, 2, 3, 4, 5]), (3, [8, 7])],
        source_model_id="local-hash-v1",
        target_model_id="BAAI/bge-m3",
        scope_total=10,
        shadow_ready=10,
        min_doc_recall_at_5=0.8,
    )
    assert passed is False
    assert report["docRecallAt1"] == pytest.approx(1 / 3)
    assert report["docRecallAt5"] == pytest.approx(2 / 3)
    assert "items" in report
    for item in report["items"]:
        assert set(item) == {"documentId", "topDocumentIds", "hitAt1", "hitAt5"}
    json.dumps(report, allow_nan=False)

    ok, ok_report = build_probe_report(
        [(1, [1]), (2, [9, 2])],
        source_model_id="local-hash-v1",
        target_model_id="BAAI/bge-m3",
        scope_total=2,
        shadow_ready=2,
        min_doc_recall_at_5=0.5,
    )
    assert ok is True and ok_report["docRecallAt5"] == 1.0


async def test_vector_search_ef_search_local_set() -> None:
    class _Conn:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def execute(self, sql: str) -> str:
            self.calls.append(sql)
            return "SET"

        async def fetch(self, sql: str, *args: object) -> list:
            self.calls.append(sql)
            return []

    from datetime import date

    c1 = _Conn()
    await vector_search(
        c1,
        query_vector=[0.1] * 1024,
        model_id="m",
        similarity_threshold=0.45,
        effective_date=date(2026, 12, 26),
    )
    assert not any(c.startswith("SET LOCAL") for c in c1.calls)

    c2 = _Conn()
    await vector_search(
        c2,
        query_vector=[0.1] * 1024,
        model_id="m",
        similarity_threshold=0.45,
        effective_date=date(2026, 12, 26),
        ef_search=200,
    )
    assert c2.calls[0] == "SET LOCAL hnsw.ef_search = 200"

    with pytest.raises(ValueError):
        await vector_search(
            c2,
            query_vector=[0.1] * 1024,
            model_id="m",
            similarity_threshold=0.45,
            effective_date=date(2026, 12, 26),
            ef_search=5,
        )


async def test_rerank_logit_and_threshold_pass_in_candidate_snapshots() -> None:
    class _Reranker:
        async def score_pairs(self, query: str, passages) -> list[float]:
            return [3.16, -11.0]

    cands = [
        EvidenceCandidate(1, 10, 1, "办法", None, None, None, "第五条 申请条件"),
        EvidenceCandidate(2, 10, 1, "办法", None, None, None, "无关内容"),
    ]
    route_snapshot = snapshot_route_hits(cands, [])
    rr = await apply_rerank("第五条", cands, config=RagConfig(), reranker=_Reranker())
    assert set(rr.candidate_logits) == {1, 2}
    assert rr.candidate_logits[1] == pytest.approx(3.16)
    assert rr.candidate_logits[2] == pytest.approx(-11.0)
    snaps = build_candidate_snapshots(
        route_snapshot,
        fused_raw=cands,
        policy_kept_ids={1, 2},
        selected=rr.candidates,
        rerank_skipped_by_config=False,
        rerank_logits=rr.candidate_logits,
        rerank_scores_all=rr.candidate_scores_all,
        rerank_threshold=0.35,
    )
    by_id = {s["chunkId"]: s for s in snaps}
    assert by_id["1"]["rerankLogit"] == pytest.approx(3.16)
    assert by_id["1"]["rerankPassed"] is True
    assert by_id["2"]["rerankLogit"] == pytest.approx(-11.0)
    assert by_id["2"]["rerankPassed"] is False

    legacy = build_candidate_snapshots(
        route_snapshot,
        fused_raw=cands,
        policy_kept_ids={1, 2},
        selected=rr.candidates,
        rerank_skipped_by_config=False,
    )
    assert all(s["rerankLogit"] is None and s["rerankPassed"] is None for s in legacy)

"""0004_chat_core 迁移与共享 ORM 元数据的离线契约测试（不依赖数据库连接）。"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

from alembic.config import Config
from alembic.script import ScriptDirectory
from campusqa_shared.db import Base, ChatMessage, ChatSession, MessageCitation
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
MIGRATION_PATH = BACKEND_DIR / "migrations" / "versions" / "0004_chat_core.py"

MODELS = (ChatSession, ChatMessage, MessageCitation)


class _SqlRecorder:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, sql: object) -> None:
        self.statements.append(str(sql))


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0004_chat_core", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_offline(direction: str) -> list[str]:
    module = _load_migration()
    recorder = _SqlRecorder()
    module.op = recorder
    getattr(module, direction)()
    return recorder.statements


def test_single_alembic_head_and_linear_chain() -> None:
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    assert script.get_heads() == ["0020_experiment_custom_arms"]
    revision = script.get_revision("0004_chat_core")
    assert revision.down_revision == "0003_operation_records"
    chain = [r.revision for r in reversed(list(script.walk_revisions("base", "heads")))]
    assert chain[-21:] == [
        "20261223_a08_routes",
        "0001_platform",
        "0002_auth_boundaries",
        "0003_operation_records",
        "0004_chat_core",
        "0005_documents",
        "0006_feedbacks_quality",
        "0007_favorites",
        "0008_knowledge_gaps",
        "0009_standard_questions",
        "0010_notifications",
        "0011_rag_configs",
        "0012_experiment_tables",
        "0013_embedding_space_switch",
        "0014_faqs",
        "0015_kb_domain_admission",
        "0016_faq_hit_count_grant",
        "0017_faq_embedding_model",
        "0018_doc_page_report",
        "0019_doc_page_confirm",
        "0020_experiment_custom_arms",
    ]


def test_upgrade_ddl_safety_and_downgrade_order() -> None:
    upgrade_sql = "\n".join(_run_offline("upgrade"))
    downgrade_sql = "\n".join(_run_offline("downgrade"))

    assert "SECURITY DEFINER" not in upgrade_sql
    assert "campusqa_runtime" not in upgrade_sql
    assert not re.search(r"GRANT\s+[^;]*\b(DELETE|TRUNCATE|ALL PRIVILEGES)\b", upgrade_sql, re.I)
    assert "SET LOCAL lock_timeout = '10s'" in upgrade_sql
    assert "DEFERRABLE INITIALLY DEFERRED" in upgrade_sql
    assert "ON DELETE SET NULL" in upgrade_sql
    assert "WHERE role = 'user' AND client_request_id IS NOT NULL" in upgrade_sql
    assert "WHERE status = 'streaming'" in upgrade_sql

    drop_tables = re.findall(r"DROP TABLE public\.(\w+)", downgrade_sql)
    assert drop_tables == ["message_citations", "chat_messages", "chat_sessions"]
    assert "DROP TABLE public.users" not in downgrade_sql
    assert "DROP TABLE public.model_routes" not in downgrade_sql
    assert "DROP FUNCTION public.campusqa_maintain_timestamps" not in downgrade_sql


def test_orm_metadata_names_match_migration_ddl_exactly() -> None:
    upgrade_sql = "\n".join(_run_offline("upgrade"))

    ddl_named_constraints = set(re.findall(r"CONSTRAINT\s+((?:ck|uq|fk)_[a-z0-9_]+)", upgrade_sql))
    orm_named_constraints = set()
    orm_index_names = set()
    ddl_index_names = set(re.findall(r"CREATE (?:UNIQUE )?INDEX\s+(\w+)", upgrade_sql))

    for model in MODELS:
        table = model.__table__
        for constraint in table.constraints:
            if isinstance(constraint, (CheckConstraint, UniqueConstraint, ForeignKeyConstraint)):
                assert constraint.name is not None
                orm_named_constraints.add(constraint.name)
        orm_index_names.update(index.name for index in table.indexes)

    # 0014_faqs 后补的 FAQ 外键由后续迁移建立，不属于 0004 初始 DDL。
    assert orm_named_constraints - {
        "fk_chat_messages_faq_id",
        "ck_message_citations_doc_kind",
        "ck_message_citations_issuer",
    } == ddl_named_constraints
    assert orm_index_names == ddl_index_names


def test_orm_columns_and_cross_table_fk_deferral_contract() -> None:
    expected_columns = {
        "chat_sessions": {
            "id",
            "user_id",
            "title",
            "is_pinned",
            "is_deleted",
            "deleted_at",
            "revision",
            "created_at",
            "updated_at",
        },
        "chat_messages": {
            "id",
            "session_id",
            "role",
            "seq_no",
            "reply_to",
            "client_request_id",
            "content",
            "topic_id",
            "standard_question_id",
            "status",
            "outcome",
            "faq_id",
            "trace",
            "error_code",
            "latency_ms",
            "first_token_ms",
            "finished_at",
            "clarifies_message_id",
            "as_of",
            "frame",
            "frame_effective",
            "created_at",
            "updated_at",
        },
        "message_citations": {
            "id",
            "message_id",
            "chunk_id",
            "document_id",
            "version_no",
            "doc_title",
            "section_title",
            "page_no",
            "page_end",
            "excerpt",
            "rank",
            "score",
            "doc_kind",
            "issuer",
            "created_at",
        },
    }
    for model in MODELS:
        table = model.__table__
        assert set(table.columns.keys()) == expected_columns[table.name]
        assert {col.name for col in table.primary_key.columns} == {"id"}
        assert table.c.id.primary_key

    # 0004 当时未就绪的 standard_questions / chunks 不得提前建外键；faqs 由 0014 后补。
    all_foreign_tables = {
        fk.target_fullname.split(".")[0]
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
    }
    assert not {"standard_questions", "chunks"} & all_foreign_tables

"""#138 检索切片第一步：真实隔离 PG16 下的全文短语绑定与每文档防霸榜验证。"""

from __future__ import annotations

import asyncpg
from campusqa_platform.db import normalize_database_url
from campusqa_shared.rag.embeddings import tokenize_lexical
from campusqa_shared.rag.retrieve import fulltext_search
from test_chat_ask_postgres import AskPgEnv, ask_env

from app.modules.knowledge.repository import PostgresKnowledgeRepository
from app.modules.knowledge.search import query_tokens

__all__ = ["ask_env"]


async def _insert_extra_chunk(
    env: AskPgEnv, doc_id: int, title: str, content: str, chunk_index: int
) -> int:
    st = " ".join(tokenize_lexical(f"{title} {content}")) or title
    cid = int(
        await env.owner.fetchval(
            """
            INSERT INTO public.chunks (
                document_id, version_no, chunk_index, section_title, page_no, page_end,
                char_start, char_end, source_text, content, search_text, token_count,
                embedding, embedding_model
            ) VALUES ($1, 1, $2, '第一条', 1, 1, 0, $3, $4, $4, $5, $6, $7::text::vector, $8)
            RETURNING id
            """,
            doc_id,
            chunk_index,
            len(content),
            content,
            st,
            max(1, len(st.split())),
            "[" + ",".join("0" for _ in range(1024)) + "]",
            "local-hash-v1",
        )
    )
    await env.owner.execute(
        "UPDATE public.document_versions SET chunk_count=$2 WHERE document_id=$1",
        doc_id,
        chunk_index,
    )
    return cid


async def test_fulltext_title_monopoly_overflow_friendly(ask_env: AskPgEnv) -> None:
    topic = f"检索防霸榜独立主题{ask_env.accounts['jia'].id}"
    doc_a, _, _ = await ask_env.add_policy_chunk(
        title="奖学金管理办法",
        content="宿舍楼道卫生巡查安排",
        topic_name=topic,
    )
    for idx in range(2, 26):
        await _insert_extra_chunk(
            ask_env, doc_a, "奖学金管理办法", f"宿舍楼道卫生巡查安排细则第{idx}款", idx
        )
    doc_b, _, chunk_b = await ask_env.add_policy_chunk(
        title="学籍管理规定",
        content="奖学金评定标准与发放条件",
        topic_name=topic,
    )
    topic_id = int(
        await ask_env.owner.fetchval("SELECT topic_id FROM public.documents WHERE id=$1", doc_b)
    )

    conn = await asyncpg.connect(normalize_database_url(ask_env.suite.runtime_url))
    try:
        hits = await fulltext_search(
            conn,
            query_text="奖学金",
            effective_date=ask_env_today(),
            explicit_topic_id=topic_id,
            limit=20,
        )
        ids = [c.chunk_id for c in hits]
        assert chunk_b in ids[:5], f"正文含奖学金的小文档被标题词元文档挤出前 5：{ids}"

        # 溢出友好而非硬截断：全主题只剩单文档 A 有匹配时，仍能返回该文档后续块
        doc_c, _, _ = await ask_env.add_policy_chunk(
            title="蓝桥奖学金申报细则",
            content="第一章总则第一条奖励办法说明",
            topic_name=f"{topic}单文档",
        )
        for idx in range(2, 15):
            await _insert_extra_chunk(
                ask_env, doc_c, "蓝桥奖学金申报细则", f"总则第{idx}款奖励说明文字", idx
            )
        topic_c = int(
            await ask_env.owner.fetchval("SELECT topic_id FROM public.documents WHERE id=$1", doc_c)
        )
        hits_c = await fulltext_search(
            conn,
            query_text="奖学金",
            effective_date=ask_env_today(),
            explicit_topic_id=topic_c,
            limit=10,
        )
        assert len(hits_c) == 10
        assert all(c.document_id == doc_c for c in hits_c)
    finally:
        await conn.close()


async def test_fulltext_pair_phrase_blocks_single_bigram_noise(ask_env: AskPgEnv) -> None:
    topic = f"检索短语绑定独立主题{ask_env.accounts['jia'].id}"
    doc_c, _, chunk_c = await ask_env.add_policy_chunk(
        title="学籍异动办法",
        content="申请转专业须绩点达标",
        topic_name=topic,
    )
    doc_d, _, chunk_d = await ask_env.add_policy_chunk(
        title="成绩查询须知",
        content="仅可查询专业成绩排名",
        topic_name=topic,
    )
    topic_id = int(
        await ask_env.owner.fetchval("SELECT topic_id FROM public.documents WHERE id=$1", doc_c)
    )

    conn = await asyncpg.connect(normalize_database_url(ask_env.suite.runtime_url))
    try:
        hits = await fulltext_search(
            conn,
            query_text="转专业",
            effective_date=ask_env_today(),
            explicit_topic_id=topic_id,
            limit=20,
        )
        ids = [c.chunk_id for c in hits]
        assert chunk_c in ids
        assert chunk_d not in ids

        repo = PostgresKnowledgeRepository(
            normalize_database_url(ask_env.suite.runtime_url)
        )
        rows, total = await repo.search_visible_chunks(
            tokens=query_tokens("转专业"),
            dept_id=None,
            topic_id=topic_id,
            page=1,
            page_size=20,
            today=ask_env_today(),
            max_results=20,
        )
        api_ids = [r.chunk_id for r in rows]
        assert chunk_c in api_ids and chunk_d not in api_ids
        assert total == 1

        # 带虚词“的”插入差异的长查询不能整串 0 召回
        rows_long, total_long = await repo.search_visible_chunks(
            tokens=query_tokens("转专业的申请条件"),
            dept_id=None,
            topic_id=topic_id,
            page=1,
            page_size=20,
            today=ask_env_today(),
            max_results=20,
        )
        assert total_long >= 1 and chunk_c in [r.chunk_id for r in rows_long]
        assert rows_long[0].chunk_id == chunk_c and total_long >= 1
        assert doc_d != doc_c
    finally:
        await conn.close()


def ask_env_today():
    from datetime import date

    return date.today()

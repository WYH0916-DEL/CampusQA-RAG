"""API-010 SSE 发问业务编排：受理、流式生成、终态原子提交与取消/断流收敛。"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import weakref
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Annotated, Any

import anyio
import httpx
from campusqa_platform.db import normalize_database_url
from campusqa_platform.gap_events import record_auto_gap_event_safe
from campusqa_shared.llm.llm_errors import LlmConfigurationError, LlmError
from campusqa_shared.llm.llm_router import LlmRouter
from campusqa_shared.llm.llm_types import LlmStreamEvent, LlmStreamEventType
from campusqa_shared.llm.outbound_pii import redact_pii
from campusqa_shared.rag.embeddings import EmbeddingUnavailableError
from campusqa_shared.rag.model_ports import (
    build_embedder_resolver,
    build_embedding_port,
    build_rerank_port,
)
from campusqa_shared.rag.retrieve import VECTOR_TOP_K
from fastapi import Depends, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.integrations.health_gate import ConsecutiveHealthGate, probe_routes_for_admission
from app.integrations.route_resolver import (
    build_model_attempts_trace,
    resolve_runtime_routes,
    serialize_model_attempts,
)
from app.modules.chat import ask_repository, faq_matcher, repository
from app.modules.chat.ask_schemas import (
    SSE_DB_HEARTBEAT_TOUCH_SECONDS,
    SSE_HEARTBEAT_INTERVAL_SECONDS,
    STALE_STREAM_TIMEOUT_SECONDS,
    AskRequest,
    CancelTurnResponse,
)
from app.modules.chat.conversation import (
    GENERATIVE,
    Dialogue,
    local_intent,
    render_reply,
    route_dialogue,
    split_question,
    summarize,
)
from app.modules.chat.repository import citation_from_row
from app.modules.chat.sse import (
    SentenceBuffer,
    encode_sse_comment,
    encode_sse_event,
    relabel_sentence,
)
from app.rag.turn.context import build_context_window
from app.rag.turn.contracts import (
    EmbeddingPort,
    EvidenceCandidate,
    Outcome,
    PolicyJudgePort,
    RagConfigSnapshot,
    RerankPort,
    SemanticFrame,
)
from app.rag.turn.embeddings import LocalHashEmbedding, tokenize_lexical
from app.rag.turn.frame import (
    DEFAULT_TOPIC_NAME,
    FrameResolver,
    classify_topic_name,
    decide_clarification,
    parse_raw_frame,
)
from app.rag.turn.generate import PROMPT_VERSION, build_prompt_messages
from app.rag.turn.phrase_protection import build_phrase_protected_pool
from app.rag.turn.policy import BasicPolicyJudge, assess_conflicts, classify_scope_question
from app.rag.turn.rerank import (
    RerankDegradedFailure,
    UnavailableReranker,
    apply_rerank,
    has_independent_corroboration,
)
from app.rag.turn.retrieve import fulltext_search, rrf_fuse, vector_search
from app.rag.turn.trace_summary import build_candidate_snapshots, snapshot_route_hits
from app.rag.turn.verify import GroundingVerifier, decide_final_outcome
from app.schemas.common import BEIJING_TZ

logger = logging.getLogger(__name__)

NO_EVIDENCE_REPLY = (
    "我还没找到能确认答案的学校文件。可以补充具体事项、年级或校区，也可以到知识库查阅原文。"
)
TRUNCATED_NOTICE_REPLY = (
    "本次回答因长度上限被截断，未形成可核验的完整结论，请缩短问题范围后重新提问。"
)


def _clean_evidence_content(content: str) -> str:
    """Normalize display/prompt noise without changing citation offsets or page fields."""

    cleaned = re.sub(r"^\s*00\s*(?:\r?\n|$)", "", content)
    cleaned = re.sub(r"校\s*区", "校区", cleaned)
    cleaned = re.sub(r"图\s*书\s*馆", "图书馆", cleaned)
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=(?:校区|图书馆))", "", cleaned)
    cleaned = re.sub(r"\s*\r?\n\s*", " ", cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def supplement_sibling_candidates(
    selected: Sequence[EvidenceCandidate],
    pool: Sequence[EvidenceCandidate],
    *,
    max_per_document: int = 3,
    max_supplemented: int = 4,
) -> list[EvidenceCandidate]:
    """Keep selected evidence and add nearby same-document pool siblings.

    The reranker may discard every page of a multi-page table except one. The
    retrieval pool is already policy-filtered, so adding a small, same-version
    sibling set restores the document context without changing thresholds or
    database content. Sibling slots are chosen by pool relevance order (RRF order),
    while final display order stays sorted by page and chunk id.
    """

    seeds = list(selected) or list(pool[:5])
    if not seeds:
        return []
    result: list[EvidenceCandidate] = []
    supplemented = 0
    seen: set[int] = set()
    group_order: list[tuple[int, int]] = []
    pool_position: dict[int, int] = {}
    for position, pool_item in enumerate(pool):
        if pool_item.chunk_id not in pool_position:
            pool_position[pool_item.chunk_id] = position
    for item in seeds:
        key = (item.document_id, item.version_no)
        if key not in group_order:
            group_order.append(key)
    for group_key in group_order:
        group_pool = [
            item
            for item in pool
            if (item.document_id, item.version_no) == group_key
        ]
        group_selected = [
            item for item in seeds if (item.document_id, item.version_no) == group_key
        ]
        selected_ids = {item.chunk_id for item in group_selected}
        anchor_pages = [item.page_no for item in group_selected if item.page_no is not None]
        ordered_group = sorted(
            group_pool,
            key=lambda item: (item.page_no or 0, item.chunk_id),
        )
        group_items = [item for item in ordered_group if item.chunk_id in selected_ids]
        relevance_pool = sorted(
            group_pool,
            key=lambda item: (
                pool_position.get(item.chunk_id, len(pool_position)),
                -float(item.rrf_score or 0.0),
                item.chunk_id,
            ),
        )
        for item in relevance_pool:
            if item.chunk_id in selected_ids:
                continue
            if supplemented >= max_supplemented:
                break
            if anchor_pages and item.page_no is not None and not any(
                abs(item.page_no - page) <= 1 for page in anchor_pages
            ):
                continue
            group_items.append(item)
            supplemented += 1
            if len(group_items) >= max_per_document:
                break
        for item in sorted(
            group_items,
            key=lambda value: (value.page_no or 0, value.chunk_id),
        ):
            if item.chunk_id in seen:
                continue
            result.append(replace(item, content=_clean_evidence_content(item.content)))
            seen.add(item.chunk_id)
    for item in seeds:
        if item.chunk_id not in seen:
            result.append(replace(item, content=_clean_evidence_content(item.content)))
    return result


def conversational_reply(content: str) -> str | None:
    intent = local_intent(content)
    return render_reply(intent) if intent else None


class EmbeddingSpaceChangedDuringTurn(RuntimeError):
    """读取指针到向量查询之间发生空间切换，按本轮向量路降级处理。"""
UNSUPPORTED_REPLY = (
    "我无法查看你的个人记录。请登录学校对应的业务系统查询，也可以问我查询步骤。"
)
ERROR_LLM_MESSAGE = "模型生成服务暂不可用，本次回答未完成。"
ERROR_TECH_MESSAGE = "问答服务依赖暂时异常，本次回答未完成，请稍后重试。"
CANCEL_LOCAL_GRACE_SECONDS = 1.5
MODEL_UNAVAILABLE_MESSAGE = "模型生成服务暂不可用"
_MAX_BLOCKED_UNIT_DETAILS = 32
_UNIT_LABEL_RE = re.compile(r"\[(\d+)\]")


class ActiveTurnRegistry:
    """进程内活跃轮次取消信号与完成事件注册表（供断流与未来 API-011 复用）。"""

    def __init__(self) -> None:
        self._cancel_events: dict[int, asyncio.Event] = {}
        self._done_events: dict[int, asyncio.Event] = {}

    def register(self, assistant_id: int) -> asyncio.Event:
        cancel_ev = asyncio.Event()
        self._cancel_events[assistant_id] = cancel_ev
        self._done_events[assistant_id] = asyncio.Event()
        return cancel_ev

    def done_event(self, assistant_id: int) -> asyncio.Event | None:
        return self._done_events.get(assistant_id)

    def is_active(self, assistant_id: int) -> bool:
        return assistant_id in self._cancel_events

    def request_cancel(self, assistant_id: int) -> bool:
        ev = self._cancel_events.get(assistant_id)
        if ev is None:
            return False
        ev.set()
        return True

    def complete(self, assistant_id: int) -> None:
        done_ev = self._done_events.get(assistant_id)
        if done_ev is not None:
            done_ev.set()

    def unregister(self, assistant_id: int) -> None:
        self._cancel_events.pop(assistant_id, None)
        self._done_events.pop(assistant_id, None)


@dataclass(slots=True)
class RegisteredTurn:
    session_id: int
    user_id: int
    assistant_id: int
    user_message_id: int
    client_request_id: str
    content: str
    explicit_topic_id: int | None
    as_of: date | None
    clarifies_message_id: int | None
    user_identity: str | None
    router: LlmRouter | None
    config_snapshot: RagConfigSnapshot
    resolved_topic_id: int | None = None
    intent: str | None = None
    session_title: str | None = None
    dialogue: Dialogue = field(default_factory=Dialogue)


@dataclass(slots=True)
class _StreamState:
    start_monotonic: float
    last_touch_monotonic: float
    verified_parts: list[str] = field(default_factory=list)
    ordered_chunks: list[EvidenceCandidate] = field(default_factory=list)
    chunk_rank_map: dict[int, int] = field(default_factory=dict)
    first_token_ms: int | None = None
    sent_unit_count: int = 0
    blocked_count: int = 0
    blocked_reasons: dict[str, int] = field(default_factory=dict)
    blocked_details: list[dict[str, Any]] = field(default_factory=list)
    verify_stage_emitted: bool = False
    terminal_db_written: bool = False
    finished_event: LlmStreamEvent | None = None
    trace_parts: dict[str, Any] = field(default_factory=dict)
    path: str = "rag"
    llm_called: bool = False
    candidate_snapshots: list[dict[str, Any]] | None = None
    stage_timings_ms: dict[str, int] = field(default_factory=dict)
    verify_elapsed_ms: float = 0.0
    policy_filter: dict[str, Any] | None = None
    truncated: bool = False
    truncated_tail_chars: int = 0
    failover_count: int = 0
    failover_dropped_chars: int = 0

    def citation_rank(self, chunk: EvidenceCandidate) -> int:
        if chunk.chunk_id not in self.chunk_rank_map:
            self.ordered_chunks.append(chunk)
            self.chunk_rank_map[chunk.chunk_id] = len(self.ordered_chunks)
        return self.chunk_rank_map[chunk.chunk_id]


def _opt_int(value: Any) -> int | None:
    return int(value) if value is not None else None


def _validation_error(field_name: str, msg: str) -> AppError:
    return AppError(
        422,
        "VALIDATION_ERROR",
        "请求参数校验失败",
        [{"loc": ["body", field_name], "msg": msg, "type": "value_error"}],
    )


async def _close_router_quietly(router: Any) -> None:
    close = getattr(router, "aclose", None)
    if close is None:
        return
    try:
        with anyio.CancelScope(shield=True):
            async with asyncio.timeout(3.0):
                await close()
    except Exception:
        logger.warning("chat ask router close failed")


_ROUTER_ENGINES: dict[
    int, tuple[weakref.ReferenceType[asyncio.AbstractEventLoop], dict[str, AsyncEngine]]
] = {}


def _router_engine(sa_url: str) -> AsyncEngine:
    """同一事件循环与 DSN 复用小容量 SQLAlchemy 只读解析池，避免每次解析新建引擎。"""

    loop = asyncio.get_running_loop()
    for key, (owner_ref, _engines) in list(_ROUTER_ENGINES.items()):
        owner = owner_ref()
        if owner is None or owner.is_closed():
            _ROUTER_ENGINES.pop(key, None)
    entry = _ROUTER_ENGINES.get(id(loop))
    if entry is None or entry[0]() is not loop:
        engines: dict[str, AsyncEngine] = {}
        entry = (weakref.ref(loop), engines)
        _ROUTER_ENGINES[id(loop)] = entry
    engines = entry[1]
    engine = engines.get(sa_url)
    if engine is None:
        engine = create_async_engine(
            sa_url,
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=2,
            pool_timeout=5.0,
            pool_recycle=300,
        )
        engines[sa_url] = engine
    return engine


async def dispose_router_engines() -> None:
    """用户端 lifespan 关闭阶段释放模型路由解析引擎池。"""

    entry = _ROUTER_ENGINES.pop(id(asyncio.get_running_loop()), None)
    if entry is None:
        return
    for engine in list(entry[1].values()):
        try:
            async with asyncio.timeout(5.0):
                await engine.dispose()
        except Exception:
            logger.warning("chat ask router engine dispose failed")
    entry[1].clear()


class RuntimeModelProvider:
    """默认模型运行时端口：DB 路由解析 + 连续健康门准入 + LlmRouter 组装。"""

    def __init__(
        self,
        settings: Settings,
        health_gate: ConsecutiveHealthGate,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._health_gate = health_gate
        self._transport = transport

    async def acquire_router(self) -> tuple[LlmRouter | None, str | None]:
        raw_dsn = normalize_database_url(self._settings.database_url.get_secret_value().strip())
        if not raw_dsn.startswith(("postgresql://", "postgres://")):
            raise AppError(503, "UNAVAILABLE", "会话服务暂不可用")
        if raw_dsn.startswith("postgresql://"):
            sa_url = "postgresql+asyncpg://" + raw_dsn[len("postgresql://") :]
        else:
            sa_url = "postgresql+asyncpg://" + raw_dsn[len("postgres://") :]

        engine = _router_engine(sa_url)
        try:
            async with AsyncSession(engine) as session:
                resolution = await resolve_runtime_routes(session, settings=self._settings)
        except LlmConfigurationError:
            return None, "llm_config_unavailable"
        except SQLAlchemyError:
            raise AppError(503, "UNAVAILABLE", "会话服务暂不可用") from None

        admitted = [
            r
            for r in resolution.routes
            if self._health_gate.admits_route(r, resolution.revisions.get(r.name))
        ]
        if not admitted:
            # 仅在当前快照未准入时触发真实上游探测；已准入路由不在每次发问前重复探测拖慢首帧。
            # 冷启动时健康门 streak 为 0，单次探测即使健康也达不到 required_successes；
            # 在请求内做有界补齐轮次（至多 required_successes 轮），仍保持“连续成功才准入”规则。
            max_rounds = max(1, self._health_gate.required_successes)
            for _ in range(max_rounds):
                try:
                    await probe_routes_for_admission(
                        resolution.routes,
                        self._health_gate,
                        revisions=resolution.revisions,
                        timeout_seconds=self._settings.llm_self_check_timeout_seconds,
                        connect_timeout_seconds=self._settings.llm_connect_timeout_seconds,
                        transport=self._transport,
                    )
                except (LlmError, RuntimeError):
                    logger.warning("chat ask health probe failed")
                admitted = [
                    r
                    for r in resolution.routes
                    if self._health_gate.admits_route(r, resolution.revisions.get(r.name))
                ]
                if admitted:
                    break
        if not admitted:
            return None, "health_pending"

        cfg = self._settings
        return (
            LlmRouter(
                admitted,
                connect_timeout=cfg.llm_connect_timeout_seconds,
                read_timeout=cfg.llm_read_timeout_seconds,
                max_retries=cfg.llm_max_retries,
                retry_backoff=cfg.llm_retry_backoff_seconds,
                default_max_tokens=cfg.llm_max_tokens,
                transport=self._transport,
            ),
            None,
        )


async def _pull_next(
    next_task: asyncio.Task[LlmStreamEvent],
    cancel_task: asyncio.Task[bool],
    timeout_seconds: float,
) -> tuple[str, Any]:
    """等待上游事件或取消信号，心跳超时后由调用方继续等待同一次拉取。"""

    done, _ = await asyncio.wait(
        {next_task, cancel_task}, timeout=timeout_seconds, return_when=asyncio.FIRST_COMPLETED
    )
    if cancel_task in done:
        return "cancel", None
    if next_task not in done:
        return "heartbeat", None
    try:
        return "event", next_task.result()
    except StopAsyncIteration:
        return "eof", None


class ChatAskService:
    """API-010 业务服务：开流前短事务受理，流内模型生成与句级校验，终态一次原子提交。"""

    def __init__(
        self,
        settings: Settings,
        *,
        model_provider: Any | None = None,
        health_gate: ConsecutiveHealthGate | None = None,
        llm_transport: httpx.AsyncBaseTransport | None = None,
        embedding_port: EmbeddingPort | None = None,
        rerank_port: RerankPort | None = None,
        policy_judge: PolicyJudgePort | None = None,
        registry: ActiveTurnRegistry | None = None,
        embedder_resolver: Any | None = None,
    ) -> None:
        self._settings = settings
        if model_provider is not None:
            self._models = model_provider
        else:
            gate = health_gate or ConsecutiveHealthGate()
            self._models = RuntimeModelProvider(settings, gate, transport=llm_transport)
        self._embedder = embedding_port or LocalHashEmbedding()
        self._embedder_resolver = embedder_resolver
        self._reranker = rerank_port or UnavailableReranker()
        self._policy_judge = policy_judge or BasicPolicyJudge()
        self._registry = registry or ActiveTurnRegistry()
        self._frame_resolver = FrameResolver()
        self._verifier = GroundingVerifier()

    async def register_turn(
        self, *, session_id: int, user_id: int, data: AskRequest
    ) -> RegisteredTurn:
        """两段短事务受理：先锁内 404/去重/忙碌/引用校验，再事务外模型预检，最后复查插入。"""

        # 第一段短事务（纯 DB，事务内零外部 HTTP）：先暴露正确的 404/409/422，保护 IDOR。
        async with repository._chat_db(self._settings) as conn:
            pre = await self._register_checks_and_optional_insert(
                conn,
                session_id=session_id,
                user_id=user_id,
                data=data,
                do_insert=False,
            )

        # 模型预检放在 DB 事务外执行，避免持会话行锁做健康探测 HTTP 调用。
        router = None
        plan = split_question(data.content, pre["previous_intent"])
        constrained = data.topic_id or data.as_of or data.clarifies_message_id
        scope = classify_scope_question(data.content)
        if scope:
            plan = Dialogue(tools=plan.tools)
        elif constrained:
            plan = Dialogue(tools=plan.tools, policy_question=plan.policy_question)
        elif not plan.tools and not plan.intent:
            plan = Dialogue(intent=local_intent(data.content))
        try:
            if scope is None and (plan.intent is None or plan.intent in GENERATIVE):
                try:
                    router, _reason = await self._models.acquire_router()
                except AppError as exc:
                    if not plan.intent or exc.status_code != 503:
                        raise
                if router is None and not plan.intent:
                    raise AppError(503, "LLM_UNAVAILABLE", MODEL_UNAVAILABLE_MESSAGE)
                if router is not None and not constrained and not plan.tools:
                    plan = await route_dialogue(
                        router, data.content, pre["social"],
                        previous_intent=pre["previous_intent"],
                        after_policy=bool(pre["last_user_id"] and not pre["social"]),
                    )
            async with repository._chat_db(self._settings) as conn:
                rows = await self._register_checks_and_optional_insert(
                    conn,
                    session_id=session_id,
                    user_id=user_id,
                    data=data,
                    do_insert=True,
                    intent=plan.intent,
                    expected_user_id=pre["last_user_id"],
                )
        except BaseException:
            await _close_router_quietly(router)
            raise

        a_row = rows["a_row"]
        return RegisteredTurn(
            session_id=session_id,
            user_id=user_id,
            assistant_id=int(a_row["id"]),
            user_message_id=int(rows["u_row"]["id"]),
            client_request_id=data.client_request_id,
            content=plan.policy_question or data.content,
            explicit_topic_id=pre["explicit_tid"],
            resolved_topic_id=rows["resolved_tid"],
            as_of=data.as_of,
            clarifies_message_id=pre["clarifies_id"],
            user_identity=pre["user_identity"],
            router=router,
            config_snapshot=pre["cfg_snap"],
            intent=plan.intent,
            dialogue=plan,
            session_title=rows.get("title"),
        )

    async def _register_checks_and_optional_insert(
        self,
        conn: Any,
        *,
        session_id: int,
        user_id: int,
        data: AskRequest,
        do_insert: bool,
        intent: str | None = None,
        expected_user_id: int | None = None,
    ) -> dict[str, Any]:
        locked = await repository.lock_owned_session(conn, session_id=session_id, user_id=user_id)
        if locked is None:
            raise AppError(404, "NOT_FOUND", "会话不存在")

        cfg_snap = await ask_repository.load_rag_config_snapshot(conn)
        user_identity = await ask_repository.load_user_identity(conn, user_id=user_id)

        explicit_tid = int(data.topic_id) if data.topic_id is not None else None
        resolved_tid = explicit_tid
        if explicit_tid is not None:
            topic_row = await ask_repository.get_enabled_topic(conn, topic_id=explicit_tid)
            if topic_row is None:
                raise _validation_error("topicId", "主题不存在或已停用")
            tid = explicit_tid
        else:
            topic_name = classify_topic_name(data.content)
            tid = await ask_repository.get_topic_id_by_name(conn, name=topic_name)
            # “其他”只用于消息归档，不能把“那金额呢”这样的追问视为切题。
            if topic_name != DEFAULT_TOPIC_NAME:
                resolved_tid = tid
            if tid is None:
                tid = await ask_repository.get_topic_id_by_name(conn, name=DEFAULT_TOPIC_NAME)

        clarifies_id = (
            int(data.clarifies_message_id) if data.clarifies_message_id is not None else None
        )
        existing = await ask_repository.find_by_client_request(
            conn, session_id=session_id, client_request_id=data.client_request_id
        )
        if existing is not None:
            same = (
                str(existing["content"]) == data.content
                and _opt_int(existing["topic_id"]) == tid
                and existing["as_of"] == data.as_of
                and _opt_int(existing["clarifies_message_id"]) == clarifies_id
            )
            if same:
                raise AppError(
                    409,
                    "DUPLICATE_REQUEST",
                    "该提问已受理，请勿重复提交",
                    {
                        "messageId": str(existing["assistant_id"]),
                        "status": str(existing["assistant_status"]),
                    },
                )
            raise AppError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "该 clientRequestId 已用于不同提问内容",
            )

        streaming = await ask_repository.find_streaming_message(conn, session_id=session_id)
        if streaming is not None:
            age = float(streaming["age_seconds"])
            if age >= STALE_STREAM_TIMEOUT_SECONDS:
                await ask_repository.reap_stale_message(conn, message_id=int(streaming["id"]))
            else:
                raise AppError(
                    409,
                    "SESSION_BUSY",
                    "会话正在生成其他回答，请等待原轮结束后再提问",
                )

        if clarifies_id is not None:
            ok = await ask_repository.is_valid_clarify_target(
                conn, session_id=session_id, target_id=clarifies_id
            )
            if not ok:
                raise _validation_error(
                    "clarifiesMessageId", "澄清目标必须是本会话已完成的澄清回答"
                )

        if not do_insert:
            return {
                "last_user_id": locked.get("last_user_id"),
                "previous_intent": locked.get("last_intent"),
                "social": (locked["social_question"], locked["social_answer"])
                if locked.get("social_question") and locked.get("social_answer") else None,
                "tid": tid,
                "explicit_tid": explicit_tid,
                "clarifies_id": clarifies_id,
                "user_identity": user_identity,
                "cfg_snap": cfg_snap,
            }

        if locked.get("last_user_id") != expected_user_id:
            raise AppError(409, "SESSION_BUSY", "会话刚有新回复，请确认后重新发送")

        raw_frame = parse_raw_frame(
            content=data.content,
            topic_id=tid,
            explicit_topic_id=explicit_tid,
            as_of=data.as_of,
        )
        max_seq = await ask_repository.get_max_seq_no(conn, session_id=session_id)
        previous = str(locked["title"])
        revision = int(locked.get("revision", 1))
        # 仅继续维护上轮自动命名且未被用户编辑的标题。旧会话只接管可确认的首句寒暄。
        managed = (
            (not max_seq and previous == "新会话" and revision == 1)
            or (previous == locked.get("auto_title")
                and str(revision) == locked.get("auto_revision"))
            or (revision == max_seq // 2 + 1 and previous == locked.get("opening")
                and local_intent(previous) is not None)
        )
        auto_title = None
        user_frame = raw_frame.to_dict()
        if managed:
            prior = previous if locked.get("auto_title") else ""
            auto_title = summarize(prior, data.content, intent)
            user_frame.update(autoTitle=auto_title, autoRevision=revision + 1)
        u_row = await ask_repository.insert_user_message(
            conn,
            session_id=session_id,
            seq_no=max_seq + 1,
            client_request_id=data.client_request_id,
            content=data.content,
            topic_id=tid,
            as_of=data.as_of,
            clarifies_message_id=clarifies_id,
            frame=user_frame,
        )
        a_row = await ask_repository.insert_assistant_placeholder(
            conn,
            session_id=session_id,
            seq_no=max_seq + 2,
            reply_to=int(u_row["id"]),
        )
        touched = await repository.touch_session_for_turn(
            conn, session_id=session_id, auto_title=auto_title, expected_title=previous
        )
        return {
            "u_row": u_row, "a_row": a_row, "resolved_tid": resolved_tid,
            "title": touched.get("title"),
        }

    def request_cancel_turn(self, assistant_id: int) -> bool:
        """进程内取消加速信号（供断流与未来 API-011 调用）。"""

        return self._registry.request_cancel(assistant_id)

    async def cancel_turn(
        self, *, session_id: int, user_id: int, client_request_id: str
    ) -> CancelTurnResponse:
        """API-011 取消协议：不依赖模型可用性；本进程信号优先、DB 条件 CAS 收敛后返回终态。"""

        # Tx1：会话行锁内做归属、软删与轮次存在性检查（只读，退出即释放连接与锁）。
        async with repository._chat_db(self._settings) as conn:
            locked = await repository.lock_owned_session(
                conn, session_id=session_id, user_id=user_id
            )
            if locked is None:
                raise AppError(404, "NOT_FOUND", "会话不存在")
            row = await ask_repository.find_by_client_request(
                conn, session_id=session_id, client_request_id=client_request_id
            )
            if row is None or row["assistant_id"] is None:
                raise AppError(404, "NOT_FOUND", "该提问轮次不存在")
            assistant_id = int(row["assistant_id"])
            initial_status = str(row["assistant_status"])

        # 已处于终态：幂等返回真实状态，不发取消信号以免干扰已提交 done 的 SSE 帧下发。
        if initial_status != "streaming":
            return CancelTurnResponse(message_id=str(assistant_id), status=initial_status)

        # streaming：本进程活跃流先发内存取消信号让其自行写入已验证片段，有界等待且不持有 DB 连接。
        if self._registry.is_active(assistant_id):
            self._registry.request_cancel(assistant_id)
            done_ev = self._registry.done_event(assistant_id)
            if done_ev is not None:
                try:
                    async with asyncio.timeout(CANCEL_LOCAL_GRACE_SECONDS):
                        await done_ev.wait()
                except TimeoutError:
                    logger.info(
                        "chat cancel local stream grace timeout assistant_id=%s",
                        assistant_id,
                    )

        # Tx2：跨进程/超时/竞争统一兜底。先锁会话行保持锁顺序，但不滤软删以免留下僵尸流。
        async with repository._chat_db(self._settings) as conn:
            await ask_repository.lock_session_row_by_id(conn, session_id=session_id)
            final_status = await ask_repository.get_message_status(
                conn, message_id=assistant_id, session_id=session_id
            )
            if final_status == "streaming":
                await ask_repository.finalize_cancelled(
                    conn,
                    message_id=assistant_id,
                    session_id=session_id,
                    content="",
                    latency_ms=0,
                    first_token_ms=None,
                    trace={"cancelReason": "user_cancel_api"},
                )
                final_status = await ask_repository.get_message_status(
                    conn, message_id=assistant_id, session_id=session_id
                )

        if final_status not in {"cancelled", "done", "error"}:
            raise AppError(503, "UNAVAILABLE", "会话服务暂不可用")
        return CancelTurnResponse(message_id=str(assistant_id), status=final_status)

    async def cancel_by_client_request(
        self, *, session_id: int, user_id: int, client_request_id: str
    ) -> dict[str, Any]:
        """兼容旧内部调用：薄委托到 cancel_turn 并返回字典。"""

        result = await self.cancel_turn(
            session_id=session_id, user_id=user_id, client_request_id=client_request_id
        )
        return {"messageId": result.message_id, "status": result.status}

    async def stream_turn(self, reg: RegisteredTurn, *, request_id: str) -> AsyncGenerator[bytes]:
        cancel_event = self._registry.register(reg.assistant_id)
        now = time.monotonic()
        state = _StreamState(
            start_monotonic=now - reg.dialogue.latency_ms / 1000, last_touch_monotonic=now
        )
        try:
            async with aclosing(self._iterate_turn(reg, state, cancel_event, request_id)) as turn:
                async for chunk in turn:
                    yield chunk
        except (asyncio.CancelledError, GeneratorExit):
            raise
        except Exception as exc:
            logger.warning("chat ask unexpected stream failure type=%s", type(exc).__name__)
            if not state.terminal_db_written:
                async for frame in self._finalize_error_frames(
                    reg,
                    state,
                    code="UNAVAILABLE",
                    message=ERROR_TECH_MESSAGE,
                    request_id=request_id,
                    extra_trace={},
                ):
                    yield frame
        finally:
            # 先完成 DB 收尾再置 done_event，保证等待完成事件的 cancel_turn 唤醒时 DB 已是终态。
            try:
                if not state.terminal_db_written:
                    await self._shield_cancel_cleanup(reg, state)
            finally:
                self._registry.complete(reg.assistant_id)
                try:
                    await _close_router_quietly(reg.router)
                finally:
                    self._registry.unregister(reg.assistant_id)

    async def _iterate_turn(
        self,
        reg: RegisteredTurn,
        state: _StreamState,
        cancel_event: asyncio.Event,
        request_id: str,
    ) -> AsyncGenerator[bytes]:
        config = reg.config_snapshot.config
        plan = reg.dialogue
        state.trace_parts["dialogue"] = {
            "status": plan.status, "tools": list(plan.tools), "called": plan.called,
            "latencyMs": plan.latency_ms, "totalTokens": plan.tokens,
        }
        if plan.called:
            state.stage_timings_ms["dialogue"] = plan.latency_ms
        reply = plan.reply
        if plan.tools:
            now = datetime.now(BEIJING_TZ)
            tool_reply = "".join(render_reply(tool, now) for tool in plan.tools)
            if reg.intent:
                reply = tool_reply
            else:
                if cancel_event.is_set():
                    await self._commit_cancelled(reg, state, reason="user_cancel")
                    return
                state.trace_parts["toolPrefixLength"] = len(tool_reply) + 2
                async for chunk in self._emit_controlled_token(state, tool_reply + "\n\n"):
                    yield chunk
        elif reg.intent and not reply:
            reply = render_reply(reg.intent)
        if reply is not None:
            # 日常回复沿用已有消息标识，独立于校务证据及知识缺口。
            state.path = "conversation_prompt"
            state.llm_called = plan.called
            state.trace_parts["conversationIntent"] = reg.intent
            frame, _ = self._frame_resolver.resolve_turn(
                content=reg.content, explicit_topic_id=reg.explicit_topic_id,
                effective_topic_id=reg.resolved_topic_id, explicit_as_of=reg.as_of,
                user_identity=reg.user_identity, base_frame=None,
            )
            if cancel_event.is_set():
                await self._commit_cancelled(reg, state, reason="user_cancel")
                return
            async for chunk in self._emit_controlled_token(state, reply):
                yield chunk
            async for chunk in self._finalize_done_frames(
                reg, state, outcome=Outcome.CLARIFY, choices=None, frame=frame
            ):
                yield chunk
            return

        t_rewrite_start = time.monotonic()
        yield encode_sse_event("stage", {"stage": "rewrite", "ts": int(time.time())})

        async with repository._chat_db(
            self._settings, isolation="repeatable read", readonly=True
        ) as conn:
            base_row = await ask_repository.load_base_frame_row(
                conn,
                session_id=reg.session_id,
                current_assistant_id=reg.assistant_id,
                clarifies_message_id=reg.clarifies_message_id,
            )
            context_rows = await ask_repository.load_recent_context_rows(
                conn,
                session_id=reg.session_id,
                current_assistant_id=reg.assistant_id,
                limit=max(config.context_turns * 2, 2),
            )
            active_model_id_snapshot = (
                await ask_repository.load_active_embedding_model_id(conn)
                if self._embedder_resolver is not None
                else None
            )

        base_frame = (
            SemanticFrame.from_dict(base_row["frame_effective"])
            if base_row is not None and base_row["frame_effective"] is not None
            else None
        )
        effective_frame, rewritten_query = self._frame_resolver.resolve_turn(
            content=reg.content,
            explicit_topic_id=reg.explicit_topic_id,
            effective_topic_id=reg.resolved_topic_id,
            explicit_as_of=reg.as_of,
            user_identity=reg.user_identity,
            base_frame=base_frame,
        )

        window_limit = config.context_turns
        if effective_frame.topic_id is not None:
            for index, row in enumerate(reversed(context_rows)):
                previous_topic = _opt_int(row.get("effective_topic_id"))
                if previous_topic is not None and previous_topic != effective_frame.topic_id:
                    window_limit = min(window_limit, index)
                    break
        # 混合轮次的时钟信息在下轮已过期，用户和助手两侧都只保留校务部分。
        context_window = build_context_window(
            [dict(row, question=split_question(row["question"]).policy_question or row["question"])
             for row in context_rows],
            context_turns=window_limit,
        )
        state.trace_parts["context"] = {
            "usedTurnSeqs": context_window.used_turn_seqs,
            "droppedTurnSeqs": context_window.dropped_turn_seqs,
            "rewrittenQuery": rewritten_query,
            "baseAssistantMessageId": (str(base_row["id"]) if base_row is not None else None),
            "contextTurns": config.context_turns,
        }
        state.stage_timings_ms["rewrite"] = max(0, int((time.monotonic() - t_rewrite_start) * 1000))

        scope_outcome = classify_scope_question(reg.content)
        if scope_outcome == "unsupported":
            state.path = "unsupported_scope"
            async for frame in self._emit_controlled_token(state, UNSUPPORTED_REPLY):
                yield frame
            async for frame in self._finalize_done_frames(
                reg, state, outcome=Outcome.UNSUPPORTED, choices=None, frame=effective_frame
            ):
                yield frame
            return

        effective_date = (
            date.fromisoformat(effective_frame.as_of)
            if effective_frame.as_of is not None
            else datetime.now(BEIJING_TZ).date()
        )
        state.trace_parts["effectiveDate"] = effective_date.isoformat()
        if (
            base_row is None
            and not context_window.used_turn_seqs
            and reg.clarifies_message_id is None
            and not effective_frame.pending
        ):
            faq_result = await self._match_faq_direct(
                reg,
                effective_frame=effective_frame,
                effective_date=effective_date,
                config=config,
                state=state,
            )
            if faq_result is not None and not await self._faq_still_current(
                faq_result, effective_frame=effective_frame,
                effective_date=effective_date, state=state,
            ):
                faq_result = None
            if faq_result is not None and self._faq_allowed(faq_result, state):
                state.path = "faq_direct"
                state.candidate_snapshots = []
                for candidate in faq_result.candidates:
                    state.citation_rank(candidate)
                if cancel_event.is_set():
                    await self._commit_cancelled(reg, state, reason="user_cancel")
                    return
                async for frame in self._emit_controlled_token(state, faq_result.answer):
                    yield frame
                if cancel_event.is_set():
                    await self._commit_cancelled(reg, state, reason="user_cancel")
                    return
                async for frame in self._finalize_done_frames(
                    reg,
                    state,
                    outcome=Outcome.ANSWERED,
                    choices=None,
                    frame=effective_frame,
                    faq_id=faq_result.faq_id,
                ):
                    yield frame
                return
        else:
            state.trace_parts["faqMatch"] = {
                "status": "skipped",
                "reason": "multi_turn",
            }
        yield encode_sse_event("stage", {"stage": "retrieve", "ts": int(time.time())})

        expected_embedding_model_id = (
            active_model_id_snapshot
            if self._embedder_resolver is not None and active_model_id_snapshot
            else self._embedder.model_id
        )

        async def _vector_route() -> tuple[list[EvidenceCandidate], bool]:
            # 按 DB 指针选编码器并在事务外算向量；同一 REPEATABLE READ 事务复核指针后检索。
            embedder = self._embedder
            model_id = self._embedder.model_id
            if self._embedder_resolver is not None and active_model_id_snapshot is not None:
                resolved = self._embedder_resolver(active_model_id_snapshot)
                if resolved is None:
                    raise EmbeddingUnavailableError("当前进程未配置激活向量空间对应的嵌入端口")
                embedder = resolved
                model_id = active_model_id_snapshot
            query_vec = await embedder.embed_query(rewritten_query)
            search_kwargs = {
                "query_vector": query_vec,
                "model_id": model_id,
                "similarity_threshold": config.similarity_threshold,
                "effective_date": effective_date,
                "explicit_topic_id": reg.explicit_topic_id,
                "audience": effective_frame.audience,
                "grade": effective_frame.grade,
                "campus": effective_frame.campus,
            }
            async with repository._chat_db(
                self._settings, isolation="repeatable read", readonly=True
            ) as vconn:
                if self._embedder_resolver is not None and active_model_id_snapshot is not None:
                    current_model_id = await ask_repository.load_active_embedding_model_id(
                        vconn
                    )
                    if current_model_id != model_id:
                        raise EmbeddingSpaceChangedDuringTurn(
                            f"active embedding model changed from {model_id} to {current_model_id}"
                        )
                hits = await vector_search(vconn, **search_kwargs)
                expanded = False
                if self._embedder_resolver is not None and len(hits) < VECTOR_TOP_K:
                    wider = await vector_search(vconn, **search_kwargs, ef_search=200)
                    expanded = True
                    if len(wider) > len(hits):
                        hits = wider
                return hits, expanded

        async def _fulltext_route() -> list[EvidenceCandidate]:
            async with repository._chat_db(
                self._settings, isolation="repeatable read", readonly=True
            ) as fconn:
                return await fulltext_search(
                    fconn,
                    query_text=rewritten_query,
                    effective_date=effective_date,
                    explicit_topic_id=reg.explicit_topic_id,
                    audience=effective_frame.audience,
                    grade=effective_frame.grade,
                    campus=effective_frame.campus,
                )

        t_retrieve_start = time.monotonic()
        vec_res, ft_res = await asyncio.gather(
            _vector_route(), _fulltext_route(), return_exceptions=True
        )
        state.stage_timings_ms["retrieve"] = max(
            0, int((time.monotonic() - t_retrieve_start) * 1000)
        )
        for result in (vec_res, ft_res):
            if isinstance(result, asyncio.CancelledError):
                raise result

        vec_ok = not isinstance(vec_res, BaseException)
        ft_ok = not isinstance(ft_res, BaseException)
        vec_hits = (
            list(vec_res[0])
            if vec_ok and isinstance(vec_res, tuple)
            else (vec_res if vec_ok and isinstance(vec_res, list) else [])
        )
        vector_expanded = bool(vec_res[1]) if vec_ok and isinstance(vec_res, tuple) else False
        state.trace_parts["retrieval"] = {
            "vectorCount": len(vec_hits) if vec_ok else 0,
            "fulltextCount": len(ft_res) if ft_ok and isinstance(ft_res, list) else 0,
            "vectorDegraded": not vec_ok,
            "fulltextDegraded": not ft_ok,
            "degraded": (not vec_ok or not ft_ok),
            "vectorExpanded": vector_expanded,
            "vectorErrorCategory": (
                type(vec_res).__name__ if isinstance(vec_res, BaseException) else None
            ),
            "fulltextErrorCategory": (
                type(ft_res).__name__ if isinstance(ft_res, BaseException) else None
            ),
            "embeddingModelId": expected_embedding_model_id,
        }
        if not vec_ok and not ft_ok:
            async for frame in self._finalize_error_frames(
                reg,
                state,
                code="UNAVAILABLE",
                message=ERROR_TECH_MESSAGE,
                request_id=request_id,
                extra_trace={},
            ):
                yield frame
            return

        ft_hits = ft_res if ft_ok and isinstance(ft_res, list) else []
        route_snapshot = snapshot_route_hits(vec_hits, ft_hits)
        fused_raw = rrf_fuse(vec_hits, ft_hits)
        fused = [
            c
            for c in fused_raw
            if self._policy_judge.check_policy_conditions(
                meta={
                    "audiences": c.audiences,
                    "grades": c.grades,
                    "campuses": c.campuses,
                },
                frame=effective_frame,
                on_date=effective_date,
            ).allowed
        ]
        state.trace_parts["retrieval"]["rrfTopCount"] = len(fused)
        policy_excluded_count = len(fused_raw) - len(fused)
        state.policy_filter = {
            "inputCount": len(fused_raw),
            "excludedCount": policy_excluded_count,
            "excludedReasons": {"policy_conditions": policy_excluded_count},
        }

        # 基线 5.5 降级表：单路检索技术失败时，候选须另有关键词/条款/实体佐证，否则走业务无据结果。
        corroboration_filtered_count = 0
        if (not vec_ok and ft_ok) or (vec_ok and not ft_ok):
            before_corroboration = len(fused)
            fused = [
                c
                for c in fused
                if has_independent_corroboration(rewritten_query, c)
            ]
            corroboration_filtered_count = before_corroboration - len(fused)
        state.trace_parts["retrieval"]["corroborationFilteredCount"] = corroboration_filtered_count

        clarify_info = decide_clarification(effective_frame, fused, query=reg.content)
        if clarify_info is not None:
            key, choices, text = clarify_info
            if key not in effective_frame.pending:
                effective_frame.pending.append(key)
            effective_frame.pending_choices[key] = list(choices)
            state.candidate_snapshots = build_candidate_snapshots(
                route_snapshot,
                fused_raw=fused_raw,
                policy_kept_ids={c.chunk_id for c in fused},
                selected=(),
                rerank_skipped_by_config=False,
                drop_override="clarify_short_circuit",
            )
            async for frame in self._emit_controlled_token(state, text):
                yield frame
            async for frame in self._finalize_done_frames(
                reg,
                state,
                outcome=Outcome.CLARIFY,
                choices=choices,
                frame=effective_frame,
            ):
                yield frame
            return

        if not fused:
            state.candidate_snapshots = build_candidate_snapshots(
                route_snapshot,
                fused_raw=fused_raw,
                policy_kept_ids=set(),
                selected=(),
                rerank_skipped_by_config=False,
                drop_override="no_fused_candidates",
            )
            async for frame in self._emit_controlled_token(state, NO_EVIDENCE_REPLY):
                yield frame
            async for frame in self._finalize_done_frames(
                reg, state, outcome=Outcome.REFUSED, choices=None, frame=effective_frame
            ):
                yield frame
            return

        if config.rerank_enabled:
            yield encode_sse_event("stage", {"stage": "rerank", "ts": int(time.time())})
        t_rerank_start = time.monotonic()
        pool_limit = int(getattr(self._settings, "rerank_candidate_limit", 0) or 0)
        rerank_pool, phrase_protected_ids, phrase_replaced_ids = build_phrase_protected_pool(
            original_query=reg.content,
            candidates=fused,
            limit=pool_limit,
        )
        if phrase_protected_ids:
            state.trace_parts["retrieval"]["phraseProtectedChunkIds"] = (
                phrase_protected_ids
            )
            state.trace_parts["retrieval"]["phraseReplacedChunkIds"] = (
                phrase_replaced_ids
            )
        pool_trace_extra = {"rerankPoolLimit": pool_limit} if pool_limit > 0 else {}
        rerank_extra: dict[str, Any] = {}
        if getattr(self._settings, "rerank_engine", "bge_reranker_v2_m3") == "bm25_rrf":
            rerank_extra["score_kind"] = "bm25_rrf"
            rerank_extra["bm25_alpha"] = float(getattr(self._settings, "bm25_alpha", 0.3))
        try:
            limit_kwargs = {"candidate_limit": pool_limit} if pool_limit > 0 else {}
            rerank_task = asyncio.create_task(
                apply_rerank(
                    rewritten_query,
                    rerank_pool,
                    config=config,
                    reranker=self._reranker,
                    **limit_kwargs,
                    **rerank_extra,
                )
            )
            cancel_wait_task = asyncio.create_task(cancel_event.wait())
            try:
                done_tasks, _ = await asyncio.wait(
                    {rerank_task, cancel_wait_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if cancel_wait_task in done_tasks and not rerank_task.done():
                    rerank_task.cancel()
                    await asyncio.gather(rerank_task, return_exceptions=True)
                    if config.rerank_enabled:
                        state.stage_timings_ms["rerank"] = max(
                            0, int((time.monotonic() - t_rerank_start) * 1000)
                        )
                    await self._commit_cancelled(reg, state, reason="user_cancel")
                    return
                rr = rerank_task.result()
            finally:
                for task in (rerank_task, cancel_wait_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(rerank_task, cancel_wait_task, return_exceptions=True)
        except RerankDegradedFailure as exc:
            if config.rerank_enabled:
                state.stage_timings_ms["rerank"] = max(
                    0, int((time.monotonic() - t_rerank_start) * 1000)
                )
            degraded_trace = {
                "degraded": True,
                "rerankSkippedDueToError": True,
                "promptCandidateChunkIds": [],
                "promptChunkIds": [],
                "promptSubmitted": False,
                "promptNotSentReason": "rerank_degraded_error",
                "reason": exc.reason,
                "rerankModelId": getattr(self._reranker, "model_id", None),
                "rerankThreshold": float(config.rerank_threshold),
                **pool_trace_extra,
            }
            if getattr(exc, "engine_attempted", None) == "bm25_rrf":
                degraded_trace.update(
                    {
                        "engineAttempted": "bm25_rrf",
                        "engineUsed": "bge_reranker_v2_m3",
                        "degradeReason": exc.degrade_reason or "no_lexical_terms",
                        "scoreKind": "sigmoid",
                        "scoreThresholdApplied": True,
                        "appliedScoreThreshold": float(config.rerank_threshold),
                    }
                )
            state.trace_parts["rerank"] = degraded_trace
            async for frame in self._finalize_error_frames(
                reg,
                state,
                code="UNAVAILABLE",
                message=ERROR_TECH_MESSAGE,
                request_id=request_id,
                extra_trace={},
            ):
                yield frame
            return

        if config.rerank_enabled:
            state.stage_timings_ms["rerank"] = max(
                0, int((time.monotonic() - t_rerank_start) * 1000)
            )
        original_selected = list(rr.candidates)
        reranked_count = len(original_selected)
        if rr.rerank_skipped_due_to_error:
            rr.candidates = [
                replace(item, content=_clean_evidence_content(item.content))
                for item in original_selected
            ]
        else:
            rr.candidates = supplement_sibling_candidates(original_selected, fused)
        original_selected_ids = {item.chunk_id for item in original_selected}
        rerank_trace = {
            "degraded": rr.degraded,
            "rerankSkippedDueToError": rr.rerank_skipped_due_to_error,
            "rerankSkippedByConfig": rr.rerank_skipped_by_config,
            "scoreSource": rr.score_source,
            "selectedCount": reranked_count,
            "promptCandidateCount": len(rr.candidates),
            "selectedChunkIds": [str(c.chunk_id) for c in original_selected],
            "promptCandidateChunkIds": [str(c.chunk_id) for c in rr.candidates],
            "promptChunkIds": [],
            "promptSubmitted": False,
            "promptNotSentReason": None,
            "siblingSupplementChunkIds": [
                str(c.chunk_id)
                for c in rr.candidates
                if c.chunk_id not in original_selected_ids
            ],
            "selectedBeforeSiblingSupplement": reranked_count,
            "siblingSupplementedCount": max(0, len(rr.candidates) - reranked_count),
            "rerankModelId": getattr(self._reranker, "model_id", None),
            "rerankThreshold": float(config.rerank_threshold),
            **pool_trace_extra,
        }
        if rr.score_kind == "bm25_rrf" or rr.engine_attempted == "bm25_rrf":
            if rr.score_kind == "bm25_rrf":
                rerank_trace.update(
                    {
                        "engineAttempted": "bm25_rrf",
                        "engineUsed": rr.engine_used,
                        "scoreKind": "bm25_rrf",
                        "rerankThreshold": None,
                        "scoreThresholdApplied": False,
                        "appliedScoreThreshold": None,
                        "bm25Alpha": (
                            rr.fusion_alpha
                            if rr.fusion_alpha is not None
                            else float(getattr(self._settings, "bm25_alpha", 0.3))
                        ),
                    }
                )
                rerank_trace["rerankModelId"] = None
            else:
                rerank_trace.update(
                    {
                        "engineAttempted": rr.engine_attempted or "bm25_rrf",
                        "engineUsed": rr.engine_used or "bge_reranker_v2_m3",
                        "scoreKind": rr.score_kind,
                        "scoreThresholdApplied": True,
                        "appliedScoreThreshold": float(config.rerank_threshold),
                        "degradeReason": rr.degrade_reason or "no_lexical_terms",
                    }
                )
                if rr.fusion_alpha is not None:
                    rerank_trace["bm25Alpha"] = rr.fusion_alpha
        state.trace_parts["rerank"] = rerank_trace
        state.candidate_snapshots = build_candidate_snapshots(
            route_snapshot,
            fused_raw=fused_raw,
            policy_kept_ids={c.chunk_id for c in fused},
            selected=original_selected,
            rerank_skipped_by_config=rr.rerank_skipped_by_config,
            rerank_logits=rr.candidate_logits,
            rerank_scores_all=rr.candidate_scores_all,
            rerank_threshold=(
                None if rr.score_kind == "bm25_rrf" else config.rerank_threshold
            ),
        )
        if not rr.candidates:
            rerank_trace["promptNotSentReason"] = "no_candidates_after_rerank"
            async for frame in self._emit_controlled_token(state, NO_EVIDENCE_REPLY):
                yield frame
            async for frame in self._finalize_done_frames(
                reg, state, outcome=Outcome.REFUSED, choices=None, frame=effective_frame
            ):
                yield frame
            return

        conflict = assess_conflicts(original_selected)
        if conflict.has_verifiable_conflict:
            rerank_trace["promptNotSentReason"] = "policy_conflict"
            yield encode_sse_event("stage", {"stage": "verify", "ts": int(time.time())})
            state.trace_parts["policyConflict"] = {"kind": conflict.details}
            quotes = []
            for index, clause in conflict.sources:
                rank = state.citation_rank(original_selected[index - 1])
                # 原文自带的方括号不能在客户端被识别为额外的引用编号。
                quote = clause.replace("[", "［").replace("]", "］")
                quotes.append(f"「{quote}」[{rank}]")
            text = "查到的规定存在冲突，暂时无法确认哪条适用。\n" + "\n".join(quotes)
            async for frame in self._emit_controlled_token(state, text):
                yield frame
            async for frame in self._finalize_done_frames(
                reg, state, outcome=Outcome.PARTIAL, choices=None, frame=effective_frame
            ):
                yield frame
            return

        # 模型启动前最后取消闸门：本地信号 + DB 状态双查，覆盖跨进程取消已落 DB cancelled 的情况。
        async with repository._chat_db(self._settings) as conn:
            pre_llm_status = await ask_repository.get_message_status(
                conn, message_id=reg.assistant_id, session_id=reg.session_id
            )
        if cancel_event.is_set():
            await self._commit_cancelled(reg, state, reason="user_cancel")
            return
        if pre_llm_status != "streaming":
            # DB 已被取消等终态收敛（本进程无内存取消信号）：绝不调用模型，也不覆盖既有终态。
            state.terminal_db_written = True
            return

        yield encode_sse_event("stage", {"stage": "generate", "ts": int(time.time())})
        messages = build_prompt_messages(
            question=reg.content,
            frame=effective_frame,
            evidence=rr.candidates,
            context_turns=context_window.turns,
        )
        rerank_trace["promptChunkIds"] = [str(c.chunk_id) for c in rr.candidates]
        rerank_trace["promptSubmitted"] = True
        buffer = SentenceBuffer()

        def _on_stream_failover(_from_route: str, _to_route: str) -> None:
            # 只在尚未向用户发出已核验 token 时触发；丢弃主路由未闭合缓冲残片防两路拼接。
            dropped = buffer.discard_tail()
            state.failover_count += 1
            state.failover_dropped_chars += dropped

        assert reg.router is not None
        stream_gen = reg.router.stream_events(
            messages=messages,
            temperature=config.temperature,
            request_id=request_id,
            body_committed=lambda: state.sent_unit_count > 0,
            on_failover=_on_stream_failover,
        )
        state.llm_called = True
        t_generate_start = time.monotonic()
        stream_error: LlmError | None = None
        cancel_reason: str | None = None
        next_task = asyncio.create_task(anext(stream_gen))
        cancel_task = asyncio.create_task(cancel_event.wait())
        try:
            while True:
                kind, payload = await _pull_next(
                    next_task, cancel_task, SSE_HEARTBEAT_INTERVAL_SECONDS
                )
                if kind == "heartbeat":
                    yield encode_sse_comment(f"ping {int(time.time())}")
                    await self._touch_heartbeat_if_due(reg.assistant_id, state)
                    continue
                if kind == "cancel":
                    cancel_reason = "user_cancel"
                    break
                if kind == "eof":
                    break

                # 连续 delta 可能每次都在心跳间隔内到达，不能只依赖静默 heartbeat 分支续期；
                # 按单调时钟节流到 SSE_DB_HEARTBEAT_TOUCH_SECONDS，事件再多也不逐 token 写库。
                await self._touch_heartbeat_if_due(reg.assistant_id, state)
                ev: LlmStreamEvent = payload
                if ev.type is LlmStreamEventType.FINISHED:
                    state.finished_event = ev
                    if ev.finish_reason == "length":
                        # 截断：未闭合尾句不得当作结论输出，直接丢弃并记账。
                        state.truncated = True
                        state.truncated_tail_chars = buffer.discard_tail()
                        units = []
                    else:
                        units = buffer.flush()
                else:
                    units = buffer.feed(ev.delta)

                if units and not state.verify_stage_emitted:
                    state.verify_stage_emitted = True
                    yield encode_sse_event("stage", {"stage": "verify", "ts": int(time.time())})
                for unit in units:
                    if cancel_event.is_set():
                        break
                    t_verify_start = time.monotonic()
                    token_frame = self._verify_one_unit(state, unit, rr.candidates)
                    state.verify_elapsed_ms += time.monotonic() - t_verify_start
                    if token_frame is not None:
                        yield token_frame
                if cancel_event.is_set():
                    cancel_reason = "user_cancel"
                    break
                if ev.type is LlmStreamEventType.FINISHED:
                    break
                next_task = asyncio.create_task(anext(stream_gen))
        except LlmError as exc:
            if cancel_event.is_set():
                cancel_reason = "cancel_during_error"
            else:
                stream_error = exc
        finally:
            state.stage_timings_ms["generate"] = max(
                0, int((time.monotonic() - t_generate_start) * 1000)
            )
            if state.verify_stage_emitted:
                state.stage_timings_ms["verify"] = max(0, int(state.verify_elapsed_ms * 1000))
            for task in (next_task, cancel_task):
                if not task.done():
                    task.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(next_task, cancel_task, return_exceptions=True)
                aclose_gen = getattr(stream_gen, "aclose", None)
                if aclose_gen is not None:
                    try:
                        async with asyncio.timeout(3.0):
                            await aclose_gen()
                    except Exception:
                        pass

        if cancel_reason is not None:
            await self._commit_cancelled(reg, state, reason=cancel_reason)
            return

        if stream_error is not None:
            attempts_trace = build_model_attempts_trace(stream_error.attempts or ())
            async for frame in self._finalize_error_frames(
                reg,
                state,
                code="LLM_UNAVAILABLE",
                message=ERROR_LLM_MESSAGE,
                request_id=request_id,
                extra_trace=attempts_trace,
            ):
                yield frame
            return

        if state.truncated:
            # 截断结果绝不落 answered：有已核验整句时为部分回答，0 整句时连引用都没有，
            # 只能走 refused + 固定受控提示，避免伪造证据或把半句当结论。
            if state.sent_unit_count:
                outcome = Outcome.PARTIAL
            else:
                async for frame in self._emit_controlled_token(state, TRUNCATED_NOTICE_REPLY):
                    yield frame
                outcome = Outcome.REFUSED
        else:
            outcome = decide_final_outcome(
                emitted_sentence_count=state.sent_unit_count,
                used_citation_count=len(state.ordered_chunks),
                blocked_sentence_count=state.blocked_count,
            )
            if outcome is Outcome.REFUSED and not state.sent_unit_count:
                async for frame in self._emit_controlled_token(state, NO_EVIDENCE_REPLY):
                    yield frame
                outcome = Outcome.REFUSED

        async for frame in self._finalize_done_frames(
            reg, state, outcome=outcome, choices=None, frame=effective_frame
        ):
            yield frame

    async def _emit_controlled_token(self, state: _StreamState, text: str) -> AsyncIterator[bytes]:
        now_mono = time.monotonic()
        if state.first_token_ms is None:
            state.first_token_ms = max(0, int((now_mono - state.start_monotonic) * 1000))
        state.verified_parts.append(text)
        yield encode_sse_event("token", {"delta": text})

    async def _match_faq_direct(
        self,
        reg: RegisteredTurn,
        *,
        effective_frame: SemanticFrame,
        effective_date: date,
        config: Any,
        state: _StreamState,
    ) -> faq_matcher.FaqMatchResult | None:
        trace: dict[str, Any] = {}
        active_model_id = await self._active_model_for_faq()
        try:
            result = await faq_matcher.find_faq_match(
                lambda: repository._chat_db(
                    self._settings, isolation="repeatable read", readonly=True
                ),
                question=reg.content,
                topic_id=effective_frame.topic_id,
                frame=effective_frame,
                today=effective_date,
                threshold=float(config.faq_hit_threshold),
                embedder=self._embedder,
                trace=trace,
                active_model_id=active_model_id,
            )
        except Exception as exc:  # noqa: BLE001 - FAQ 故障不得拖垮 RAG 主链
            logger.warning("faq match skipped type=%s", type(exc).__name__)
            state.trace_parts["faqMatch"] = {
                "status": "skipped",
                "reason": "lookup_error",
            }
            return None
        if result is None:
            state.trace_parts["faqMatch"] = dict(trace or {"status": "miss"})
            return None
        state.trace_parts["faqMatch"] = dict(result.trace)
        return result

    async def _active_model_for_faq(self) -> str | None:
        if self._embedder_resolver is None:
            return None
        try:
            async with repository._chat_db(
                self._settings, isolation="repeatable read", readonly=True
            ) as conn:
                return await ask_repository.load_active_embedding_model_id(conn)
        except Exception:  # noqa: BLE001 - 状态读取失败按跳过近似匹配处理
            return None

    async def _faq_still_current(
        self,
        result: faq_matcher.FaqMatchResult,
        *,
        effective_frame: SemanticFrame,
        effective_date: date,
        state: _StreamState,
    ) -> bool:
        try:
            async with repository._chat_db(
                self._settings, isolation="repeatable read", readonly=False
            ) as conn:
                current = await faq_matcher.is_current(
                    conn, result, effective_frame, effective_date
                )
        except Exception:  # noqa: BLE001 - 复核失败按 stale 回退普通链路
            current = False
        if not current:
            state.trace_parts["faqMatch"] = {**result.trace, "status": "stale"}
        return current

    def _faq_allowed(
        self, result: faq_matcher.FaqMatchResult, state: _StreamState
    ) -> bool:
        # 整份答案预检通过后才允许输出。每句只能使用该句标注的证据。
        buffer = SentenceBuffer()
        units = buffer.feed(result.answer) + buffer.flush()
        if not units:
            state.trace_parts["faqMatch"] = {**result.trace, "status": "fallback", "guard": "empty"}
            return False
        for unit in units:
            verification = self._verifier.verify_unit(unit, result.candidates)
            if not verification.ok:
                state.trace_parts["faqMatch"] = {
                    **result.trace,
                    "status": "fallback",
                    "guard": verification.reason,
                }
                return False
        if redact_pii(result.answer, preserve_public_phones=True) != result.answer:
            state.trace_parts["faqMatch"] = {
                **state.trace_parts.get("faqMatch", {}),
                "status": "fallback",
                "guard": "pii",
            }
            return False
        return True

    def _verify_one_unit(
        self,
        state: _StreamState,
        unit: str,
        evidence: Sequence[EvidenceCandidate],
    ) -> bytes | None:
        ver = self._verifier.verify_unit(unit, evidence)
        if not ver.ok:
            state.blocked_count += 1
            state.blocked_reasons[ver.reason] = state.blocked_reasons.get(ver.reason, 0) + 1
            if len(state.blocked_details) < _MAX_BLOCKED_UNIT_DETAILS:
                raw_indices = sorted({int(x) for x in _UNIT_LABEL_RE.findall(unit)})
                valid_indices = [idx for idx in raw_indices if 1 <= idx <= len(evidence)]
                state.blocked_details.append(
                    {
                        "seq": state.blocked_count,
                        "reason": str(ver.reason),
                        "labelIndices": raw_indices[:8],
                        "evidenceChunkIds": [
                            str(evidence[idx - 1].chunk_id)
                            for idx in valid_indices[:8]
                        ],
                    }
                )
            return None

        def _rank_of(evidence_idx: int) -> int:
            return state.citation_rank(evidence[evidence_idx - 1])

        final_sentence = relabel_sentence(unit, _rank_of)
        now_mono = time.monotonic()
        if state.first_token_ms is None:
            state.first_token_ms = max(0, int((now_mono - state.start_monotonic) * 1000))
        state.verified_parts.append(final_sentence)
        state.sent_unit_count += 1
        return encode_sse_event("token", {"delta": final_sentence})

    async def _touch_heartbeat(self, assistant_id: int, state: _StreamState) -> None:
        elapsed_ms = max(0, int((time.monotonic() - state.start_monotonic) * 1000))
        try:
            async with repository._chat_db(self._settings) as conn:
                await ask_repository.touch_streaming_latency(
                    conn, message_id=assistant_id, latency_ms=elapsed_ms
                )
        except AppError as exc:
            logger.warning("chat ask heartbeat touch failed status=%s", exc.status_code)
        except Exception:
            # 续期写库失败不得中断正在输出的原回答；由后续节流周期重试/终态竞争处理。
            logger.warning("chat ask heartbeat touch failed", exc_info=False)

    async def _touch_heartbeat_if_due(self, assistant_id: int, state: _StreamState) -> None:
        now_mono = time.monotonic()
        if now_mono - state.last_touch_monotonic < SSE_DB_HEARTBEAT_TOUCH_SECONDS:
            return
        await self._touch_heartbeat(assistant_id, state)
        # 记录尝试时刻用于节流；即使本次写库失败也不在下一个 delta 立即重试，避免放大写压力。
        state.last_touch_monotonic = now_mono

    def _build_trace(
        self, state: _StreamState, reg: RegisteredTurn, extra: dict[str, Any]
    ) -> dict[str, Any]:
        finish = state.finished_event
        if finish is not None:
            attempts = finish.attempts
            upstream_usage = {
                "promptTokens": finish.usage.prompt_tokens if finish.usage else None,
                "completionTokens": (finish.usage.completion_tokens if finish.usage else None),
                "totalTokens": finish.usage.total_tokens if finish.usage else None,
            }
        else:
            attempts = ()
            upstream_usage = {}
        trace: dict[str, Any] = {
            "promptVersion": PROMPT_VERSION,
            "configVersionNo": reg.config_snapshot.version_no,
            "configSource": reg.config_snapshot.source,
            "configSnapshot": reg.config_snapshot.config.model_dump(by_alias=True),
            "verify": {
                "passedCount": state.sent_unit_count,
                "blockedCount": state.blocked_count,
                "blockedReasons": dict(state.blocked_reasons),
                "blockedUnits": list(state.blocked_details),
            },
            "upstreamUsage": upstream_usage,
            "finishReason": finish.finish_reason if finish is not None else None,
            "truncated": state.truncated,
            "truncatedTailChars": state.truncated_tail_chars,
            "failoverCount": state.failover_count,
            "failoverDroppedChars": state.failover_dropped_chars,
        }
        trace.update(state.trace_parts)
        for key, val in extra.items():
            if key == "modelAttempts":
                trace[key] = val
            else:
                trace[key] = val
        trace.setdefault("modelAttempts", serialize_model_attempts(attempts))
        trace["path"] = state.path
        trace["llmCalled"] = state.llm_called or reg.dialogue.called
        trace["stageTimingsMs"] = dict(state.stage_timings_ms)
        if state.candidate_snapshots is not None:
            trace["candidates"] = [dict(item) for item in state.candidate_snapshots]
        if state.policy_filter is not None:
            trace["policyFilter"] = dict(state.policy_filter)
        return trace

    async def _finalize_done_frames(
        self,
        reg: RegisteredTurn,
        state: _StreamState,
        *,
        outcome: Outcome,
        choices: list[str] | None,
        frame: SemanticFrame,
        faq_id: int | None = None,
    ) -> AsyncIterator[bytes]:
        content = "".join(state.verified_parts)
        if outcome in (Outcome.ANSWERED, Outcome.PARTIAL) and (
            not content.strip() or not state.ordered_chunks
        ):
            outcome = Outcome.REFUSED
        latency_ms = max(0, int((time.monotonic() - state.start_monotonic) * 1000))
        token_count = len(tokenize_lexical(content)) if content.strip() else 0
        frame_effective = frame.to_dict(with_rule_version=True)
        trace = self._build_trace(state, reg, {})
        trace["frame_effective"] = frame_effective
        if choices and outcome is Outcome.CLARIFY:
            trace["clarifyChoices"] = list(choices)
        trace["clarifyRuleVersion"] = frame_effective["clarifyRuleVersion"]

        citation_rows: list[Any] = []
        done_row: Any = None
        async with repository._chat_db(self._settings) as conn:
            await ask_repository.lock_session_row_by_id(conn, session_id=reg.session_id)
            done_row = await ask_repository.finalize_done(
                conn,
                message_id=reg.assistant_id,
                session_id=reg.session_id,
                content=content,
                outcome=outcome.value,
                latency_ms=latency_ms,
                first_token_ms=state.first_token_ms,
                trace=trace,
                frame_effective=frame_effective,
                faq_id=faq_id,
            )
            if done_row is not None and faq_id is not None:
                # 触发器或锁异常仅回滚热度，外层仍原子提交消息与引用。
                try:
                    async with conn.transaction():
                        await ask_repository.increment_faq_hit_count(
                            conn,
                            faq_id=faq_id,
                            session_id=reg.session_id,
                            current_message_id=reg.assistant_id,
                        )
                except Exception as exc:  # noqa: BLE001 - 热度统计不影响已完成的回答
                    logger.warning("faq hit_count increment failed type=%s", type(exc).__name__)
            if done_row is not None and outcome in (Outcome.REFUSED, Outcome.PARTIAL):
                await record_auto_gap_event_safe(
                    conn,
                    assistant_message_id=reg.assistant_id,
                    reason=outcome.value,
                )
            if done_row is not None and outcome in (Outcome.ANSWERED, Outcome.PARTIAL):
                for rank, chunk in enumerate(state.ordered_chunks, start=1):
                    row = await ask_repository.insert_citation(
                        conn,
                        message_id=reg.assistant_id,
                        chunk_id=chunk.chunk_id,
                        document_id=chunk.document_id,
                        version_no=chunk.version_no,
                        doc_title=chunk.doc_title,
                        section_title=chunk.section_title,
                        page_no=chunk.page_no,
                        page_end=chunk.page_end,
                        excerpt=chunk.excerpt(),
                        rank=rank,
                        score=chunk.rerank_score,
                        doc_kind=getattr(chunk, "doc_kind", None) or "policy",
                        issuer=getattr(chunk, "issuer", None),
                    )
                    citation_rows.append(row)

        # 关键：先退出事务完成 COMMIT，再置位并下发 citation / done，绝不在事务内 yield。
        state.terminal_db_written = True
        if done_row is None:
            return

        for row in citation_rows:
            payload = citation_from_row(row).model_dump(mode="json", by_alias=True)
            yield encode_sse_event("citation", payload)

        done_payload: dict[str, Any] = {
            "messageId": str(reg.assistant_id),
            "outcome": outcome.value,
            "latencyMs": latency_ms,
            "tokenCount": token_count,
        }
        if reg.session_title:
            done_payload["sessionTitle"] = reg.session_title
        if reg.intent:
            done_payload["conversational"] = True
        if outcome is Outcome.CLARIFY and choices:
            done_payload["choices"] = list(choices)
        if state.truncated:
            # 仅截断时下发增量字段；非截断 done 载荷与改造前逐字段一致。
            done_payload["truncated"] = True
            done_payload["finishReason"] = (
                state.finished_event.finish_reason
                if state.finished_event is not None
                else "length"
            )
        yield encode_sse_event("done", done_payload)

    async def _finalize_error_frames(
        self,
        reg: RegisteredTurn,
        state: _StreamState,
        *,
        code: str,
        message: str,
        request_id: str,
        extra_trace: dict[str, Any],
    ) -> AsyncIterator[bytes]:
        latency_ms = max(0, int((time.monotonic() - state.start_monotonic) * 1000))
        trace = self._build_trace(state, reg, extra_trace)
        trace["partialContent"] = bool(state.verified_parts)
        async with repository._chat_db(self._settings) as conn:
            ok = await ask_repository.finalize_error(
                conn,
                message_id=reg.assistant_id,
                session_id=reg.session_id,
                content="".join(state.verified_parts),
                error_code=code,
                latency_ms=latency_ms,
                first_token_ms=state.first_token_ms,
                trace=trace,
            )
        state.terminal_db_written = True
        if not ok:
            return
        yield encode_sse_event(
            "error",
            {
                "code": code,
                "message": message,
                "requestId": request_id,
                "messageId": str(reg.assistant_id),
            },
        )

    async def _commit_cancelled(
        self, reg: RegisteredTurn, state: _StreamState, *, reason: str
    ) -> None:
        latency_ms = max(0, int((time.monotonic() - state.start_monotonic) * 1000))
        trace = self._build_trace(state, reg, {"cancelReason": reason})
        async with repository._chat_db(self._settings) as conn:
            await ask_repository.finalize_cancelled(
                conn,
                message_id=reg.assistant_id,
                session_id=reg.session_id,
                content="".join(state.verified_parts),
                latency_ms=latency_ms,
                first_token_ms=state.first_token_ms,
                trace=trace,
            )
        state.terminal_db_written = True

    async def _shield_cancel_cleanup(self, reg: RegisteredTurn, state: _StreamState) -> None:
        try:
            with anyio.CancelScope(shield=True):
                async with asyncio.timeout(5.0):
                    await self._commit_cancelled(reg, state, reason="client_disconnect")
        except Exception:
            logger.warning("chat ask disconnect cancel cleanup timed out/failed")


def get_chat_ask_service(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ChatAskService:
    """FastAPI 依赖：提供共享健康门与活跃轮次注册表的 ChatAskService。"""

    gate = getattr(request.app.state, "llm_health_gate", None)
    if gate is None:
        gate = ConsecutiveHealthGate()
        request.app.state.llm_health_gate = gate
    registry = getattr(request.app.state, "chat_active_turns", None)
    if registry is None:
        registry = ActiveTurnRegistry()
        request.app.state.chat_active_turns = registry
    bge_embedder: Any | None = None
    if settings.embedding_base_url.strip():
        bge_embedder = build_embedding_port(settings)
    default_embedder = bge_embedder or LocalHashEmbedding()
    rerank_port = build_rerank_port(settings)
    resolver = build_embedder_resolver(settings, bge_embedder=bge_embedder)
    return ChatAskService(
        settings,
        health_gate=gate,
        registry=registry,
        embedding_port=default_embedder,
        rerank_port=rerank_port,
        embedder_resolver=resolver,
    )

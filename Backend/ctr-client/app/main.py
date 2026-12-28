"CampusQA-RAG 管理端服务的 FastAPI 入口。"

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from campusqa_platform.auth import AuthStore
from campusqa_platform.db import (
    DatabaseUnavailable,
    close_database_pools,
    configure_database_pool,
    pool_config_from_settings,
)
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import require_admin_principal
from app.api.registry import ENDPOINTS
from app.api.routes import register_contract_routes
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.middleware import RequestIdMiddleware
from app.db.session import create_session_factory
from app.modules.audit_logs.router import AUDIT_LOG_ENDPOINT_IDS
from app.modules.audit_logs.router import router as audit_logs_router
from app.modules.documents.router import router as documents_router
from app.modules.experiments.router import EXPERIMENT_ENDPOINT_IDS
from app.modules.experiments.router import router as experiments_router
from app.modules.experiments.runner import ActiveExperimentRegistry
from app.modules.faqs.router import FAQ_ENDPOINT_IDS
from app.modules.faqs.router import router as faqs_router
from app.modules.gaps.router import GAP_ENDPOINT_IDS
from app.modules.gaps.router import router as gaps_router
from app.modules.governance.router import GOVERNANCE_ENDPOINT_IDS
from app.modules.governance.router import router as governance_router
from app.modules.model_routes.router import router as model_routes_router
from app.modules.qa_records.router import QA_RECORD_ENDPOINT_IDS
from app.modules.qa_records.router import router as qa_records_router
from app.modules.qa_trace.router import TRACE_ENDPOINT_IDS
from app.modules.qa_trace.router import router as qa_trace_router
from app.modules.rag_configs.router import RAG_CONFIG_ENDPOINT_IDS
from app.modules.rag_configs.router import router as rag_configs_router
from app.modules.standard_questions.router import STANDARD_QUESTION_ENDPOINT_IDS
from app.modules.standard_questions.router import router as standard_questions_router
from app.modules.stats.router import STATS_ENDPOINT_IDS
from app.modules.stats.router import router as stats_router
from app.workers.document_worker import document_worker_loop
from app.workers.experiment_worker import experiment_worker_loop

MODEL_ROUTE_IMPLEMENTED_IDS = frozenset({"API-075", "API-076", "API-077", "API-078"})
DOCUMENT_IMPLEMENTED_IDS = frozenset(f"API-{number:03d}" for number in range(32, 48)) | {
    "API-048",
    "API-079",
}
IMPLEMENTED_ADMIN_ENDPOINT_IDS = (
    MODEL_ROUTE_IMPLEMENTED_IDS
    | DOCUMENT_IMPLEMENTED_IDS
    | QA_RECORD_ENDPOINT_IDS
    | AUDIT_LOG_ENDPOINT_IDS
    | GAP_ENDPOINT_IDS
    | STANDARD_QUESTION_ENDPOINT_IDS
    | FAQ_ENDPOINT_IDS
    | RAG_CONFIG_ENDPOINT_IDS
    | GOVERNANCE_ENDPOINT_IDS
    | STATS_ENDPOINT_IDS
    | TRACE_ENDPOINT_IDS
    | EXPERIMENT_ENDPOINT_IDS
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    worker_task: asyncio.Task[None] | None = None
    exp_worker_task: asyncio.Task[None] | None = None
    exp_factory = None
    if not hasattr(app.state, "experiment_registry") or app.state.experiment_registry is None:
        app.state.experiment_registry = ActiveExperimentRegistry()
    if not hasattr(app.state, "experiment_wakeup") or app.state.experiment_wakeup is None:
        app.state.experiment_wakeup = asyncio.Event()

    if settings.database_url.get_secret_value().strip():
        worker_task = asyncio.create_task(document_worker_loop(), name="document-worker")
        if settings.experiment_worker_enabled:
            try:
                exp_factory = create_session_factory(settings.database_url.get_secret_value())
            except DatabaseUnavailable:
                # 非法或不可用 DATABASE_URL 不阻断应用启动，HTTP 层按既有口径返回脱敏 503。
                exp_factory = None
            if exp_factory is not None:
                app.state.experiment_session_factory = exp_factory
                exp_worker_task = asyncio.create_task(
                    experiment_worker_loop(
                        exp_factory,
                        settings,
                        wakeup=app.state.experiment_wakeup,
                        registry=app.state.experiment_registry,
                    ),
                    name="experiment-worker",
                )
    try:
        yield
    finally:
        if worker_task is not None:
            worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await worker_task
        if exp_worker_task is not None:
            exp_worker_task.cancel()
            with suppress(asyncio.CancelledError, TimeoutError):
                await asyncio.wait_for(exp_worker_task, timeout=5.0)
        if exp_factory is not None:
            exp_engine = exp_factory.kw.get("bind")
            if exp_engine is not None:
                await exp_engine.dispose()
        engine = getattr(app.state, "model_route_engine", None)
        if engine is not None:
            await engine.dispose()
        await close_database_pools()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_database_pool(pool_config_from_settings(settings))
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "CampusQA-RAG 管理端 API。已登记 53 项管理员契约；"
            "API-075～API-078 模型路由、API-032～API-048 文档治理、API-079 版本差异"
            "、API-049/050 问答审计、API-051/053/057～061 治理与缺口"
            "、API-062～064 标准问题、API-065～069 FAQ 审核工作区、"
            "API-070/071 RAG 参数配置、"
            "API-072～074 运行统计、API-052 检索过程诊断、"
            "API-081～085 对照实验、"
            "API-054～056 治理复核已接入，全部管理端契约均已挂载真实实现；"
            "CSV 的 TODO 表示待复核签署，不表示 501。"
        ),
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.state.auth_store = AuthStore(settings.database_url.get_secret_value())
    register_exception_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id"],
    )
    app.add_middleware(RequestIdMiddleware)

    @app.get("/", include_in_schema=False)
    async def service_root() -> dict[str, Any]:
        return {
            "service": settings.service_name,
            "status": "scaffold",
            "docs": "/docs",
            "openapi": "/openapi.json",
            "liveness": "/livez",
            "note": (
                "模型路由、文档治理、问答审计、统计诊断与对照实验接口已接入，"
                "标准问题、FAQ 审核工作区与 RAG 参数配置已接入，"
                "全部管理端契约已挂载真实实现。所有接口检查管理员登录态。"
            ),
        }

    @app.get("/livez", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        "仅检查进程存活，不等同于契约中检查依赖健康状态的 /api/v1/health。"

        return {"status": "alive", "service": settings.service_name}

    register_contract_routes(
        app,
        ENDPOINTS,
        require_admin_principal,
        skip_ids=IMPLEMENTED_ADMIN_ENDPOINT_IDS,
    )
    app.include_router(model_routes_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(documents_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(qa_records_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(audit_logs_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(gaps_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(
        standard_questions_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin"
    )
    app.include_router(faqs_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(rag_configs_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(stats_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(qa_trace_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(experiments_router, prefix=f"{settings.api_v1_prefix.rstrip('/')}/admin")
    app.include_router(governance_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()

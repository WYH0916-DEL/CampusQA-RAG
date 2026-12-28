"CampusQA-RAG 用户端服务的 FastAPI 入口。"

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from campusqa_platform.auth import AuthStore
from campusqa_platform.db import (
    Database,
    DatabaseUnavailable,
    close_database_pools,
    configure_database_pool,
    pool_config_from_settings,
)
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import get_current_principal
from app.api.registry import ENDPOINTS
from app.api.routes import PUBLIC_USER_ENDPOINT_IDS, register_contract_routes
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.middleware import RequestIdMiddleware
from app.modules.auth.router import AUTH_ENDPOINT_IDS
from app.modules.auth.router import router as auth_router
from app.modules.chat.ask_service import dispose_router_engines
from app.modules.chat.router import (
    CHAT_CANCEL_ENDPOINT_IDS,
    CHAT_SESSION_ENDPOINT_IDS,
    CHAT_STREAM_ENDPOINT_IDS,
)
from app.modules.chat.router import router as chat_router
from app.modules.corrections.router import CORRECTIONS_ENDPOINT_IDS
from app.modules.corrections.router import router as corrections_router
from app.modules.favorites.router import FAVORITES_ENDPOINT_IDS
from app.modules.favorites.router import router as favorites_router
from app.modules.feedback.router import FEEDBACK_ENDPOINT_IDS
from app.modules.feedback.router import router as feedback_router
from app.modules.knowledge.router import IMPLEMENTED_USER_ENDPOINT_IDS
from app.modules.knowledge.router import router as knowledge_router
from app.modules.profile.router import PROFILE_ENDPOINT_IDS
from app.modules.profile.router import router as profile_router
from app.modules.questions.router import QUESTIONS_ENDPOINT_IDS
from app.modules.questions.router import router as questions_router

_AUTH_READINESS = """
    SELECT u.recent_failed_at, s.login_request_digest, b.recent_failed_at
    FROM public.users AS u
    CROSS JOIN public.login_sessions AS s
    CROSS JOIN public.login_attempt_buckets AS b
WHERE false
"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await dispose_router_engines()
        await close_database_pools()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_database_pool(pool_config_from_settings(settings))
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "CampusQA-RAG 用户端 API。已登记 31 项契约；登录、退出、当前账号与就绪探测已接入"
            "统一认证基础设施；API-005～013（会话管理、历史消息、SSE 发问、取消与热榜推荐）"
            "已挂载真实实现（CSV 仍 TODO）；API-012/013 已接入真实 PostgreSQL，"
            "API-025～031 已接入真实 PostgreSQL 仓储/受控文件卷/全文检索"
            "（未配置数据库、文件卷或连接失败返回 503 UNAVAILABLE）；"
            "其余未实现业务接口为 TODO，调用返回 501 NOT_IMPLEMENTED，不返回伪造的业务数据。"
        ),
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    database_url = settings.database_url.get_secret_value()
    app.state.auth_store = AuthStore(database_url)
    auth_database = Database(database_url)
    register_exception_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id", "Retry-After"],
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
                "认证与就绪接口已接入；API-005～011 会话、历史、SSE 发问与取消，以及 "
                "API-012/013 热榜与推荐均已挂载真实实现（仍 TODO）；"
                "API-025～031 已接真实 DB/文件卷/全文检索；"
                "其余未实现业务接口为 TODO。"
            ),
        }

    @app.get("/livez", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        "仅检查进程存活，不等同于契约中检查依赖健康状态的 /api/v1/health。"

        return {"status": "alive", "service": settings.service_name}

    prefix = settings.api_v1_prefix.rstrip("/")

    @app.get(
        f"{prefix}/health",
        operation_id="api_api_001_health",
        tags=["平台基础"],
        responses={503: {"description": "身份认证依赖尚未就绪。"}},
    )
    async def readiness(response: Response) -> dict[str, str]:
        response.headers["Cache-Control"] = "no-store"
        if settings.jwt_secret.get_secret_value():
            try:
                async with asyncio.timeout(5):
                    async with auth_database.connection() as connection:
                        await connection.execute(_AUTH_READINESS)
            except (DatabaseUnavailable, TimeoutError):
                pass
            else:
                return {"status": "ok"}
        response.status_code = 503
        return {"status": "unavailable"}

    app.include_router(auth_router, prefix=prefix)
    app.include_router(chat_router, prefix=prefix)
    app.include_router(knowledge_router, prefix=settings.api_v1_prefix)
    app.include_router(feedback_router, prefix=prefix)
    app.include_router(favorites_router, prefix=prefix)
    app.include_router(profile_router, prefix=prefix)
    app.include_router(corrections_router, prefix=prefix)
    app.include_router(questions_router, prefix=prefix)
    register_contract_routes(
        app,
        ENDPOINTS,
        get_current_principal,
        public_ids=PUBLIC_USER_ENDPOINT_IDS,
        skip_ids=AUTH_ENDPOINT_IDS
        | CHAT_SESSION_ENDPOINT_IDS
        | CHAT_STREAM_ENDPOINT_IDS
        | CHAT_CANCEL_ENDPOINT_IDS
        | IMPLEMENTED_USER_ENDPOINT_IDS
        | FEEDBACK_ENDPOINT_IDS
        | FAVORITES_ENDPOINT_IDS
        | PROFILE_ENDPOINT_IDS
        | CORRECTIONS_ENDPOINT_IDS
        | QUESTIONS_ENDPOINT_IDS
        | {"API-001"},
    )
    return app


app = create_app()

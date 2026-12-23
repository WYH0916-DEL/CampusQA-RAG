"CampusQA-RAG 用户端服务的 FastAPI 入口。"

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import get_current_principal
from app.api.registry import ENDPOINTS
from app.api.routes import PUBLIC_USER_ENDPOINT_IDS, register_contract_routes
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.middleware import RequestIdMiddleware
from app.modules.knowledge.router import IMPLEMENTED_USER_ENDPOINT_IDS
from app.modules.knowledge.router import router as knowledge_router


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "CampusQA-RAG 用户端 API。已登记 31 项契约；API-025、API-027 的契约、参数校验与"
            "可见性规则已就绪，真实 PostgreSQL 仓储待 G2-C 接入（接入前返回 503 UNAVAILABLE）；"
            "其余业务接口为 TODO，调用返回 501 NOT_IMPLEMENTED，不返回伪造的业务数据。"
        ),
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )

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
                "API-025、API-027 契约与校验就绪，DB 仓储待 G2-C 接入；"
                "其余业务接口与 /api/v1/health 为 TODO。"
            ),
        }

    @app.get("/livez", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        "仅检查进程存活，不等同于契约中检查依赖健康状态的 /api/v1/health。"

        return {"status": "alive", "service": settings.service_name}

    app.include_router(knowledge_router, prefix=settings.api_v1_prefix)
    register_contract_routes(
        app,
        ENDPOINTS,
        get_current_principal,
        public_ids=PUBLIC_USER_ENDPOINT_IDS,
        skip_ids=IMPLEMENTED_USER_ENDPOINT_IDS,
    )
    return app


app = create_app()

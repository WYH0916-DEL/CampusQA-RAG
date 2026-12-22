"CampusQA-RAG 管理端服务的 FastAPI 入口。"

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import require_admin_principal
from app.api.registry import ENDPOINTS
from app.api.routes import register_contract_routes
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.middleware import RequestIdMiddleware


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "CampusQA-RAG 管理端 API 脚手架。已登记 53 项契约，全部为管理员接口且为 TODO；"
            "当前调用返回 501 NOT_IMPLEMENTED，不返回伪造的业务数据。"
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
            "note": "所有管理端契约均为 TODO；依赖管理员 JWT。",
        }

    @app.get("/livez", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        "仅检查进程存活，不等同于契约中检查依赖健康状态的 /api/v1/health。"

        return {"status": "alive", "service": settings.service_name}

    register_contract_routes(app, ENDPOINTS, require_admin_principal)
    return app


app = create_app()

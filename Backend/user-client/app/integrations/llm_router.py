"主备模型路由 re-export；实现已迁移至共享包 campusqa_shared.llm。"

from campusqa_shared.llm.llm_router import (
    LlmRouter,
    LlmSettingsProtocol,
    build_route_configs,
)

__all__ = ["LlmRouter", "LlmSettingsProtocol", "build_route_configs"]

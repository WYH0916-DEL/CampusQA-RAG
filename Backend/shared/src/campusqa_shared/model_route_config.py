"""模型路由密钥登记与密钥读取源的 Settings 公共基类。

进程环境、临时 .env 与直接构造统一经过 pydantic Settings；服务代码不再直接
读取 os.environ。只有模型密钥命名空间内的变量会进入密钥读取源，并从 repr、
错误详情与日志中隐藏。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any

from dotenv import dotenv_values
from pydantic import Field, PrivateAttr, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode

from campusqa_shared.model_route_rules import (
    is_allowed_model_key_ref,
    validate_model_route_keys_registry,
)

_DECLARED_MODEL_KEY_FIELDS = ("deepseek_api_key", "agnes_api_key")


class ModelRouteKeySettings(BaseSettings):
    """声明 CAMPUSQA_MODEL_ROUTE_KEYS 并维护脱敏的模型密钥读取源。"""

    llm_trust_env: bool = True
    campusqa_model_route_keys: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)
    _model_api_key_values: dict[str, SecretStr] = PrivateAttr(default_factory=dict)

    @field_validator("campusqa_model_route_keys", mode="before")
    @classmethod
    def validate_campusqa_model_route_keys(cls, value: object) -> dict[str, str]:
        parsed = value
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                raise ValueError("CAMPUSQA_MODEL_ROUTE_KEYS 必须是合法 JSON 对象") from None
        try:
            return validate_model_route_keys_registry(parsed)
        except ValueError as exc:
            raise ValueError(f"CAMPUSQA_MODEL_ROUTE_KEYS 校验失败：{exc}") from None

    def __init__(self, **values: Any) -> None:
        configured_env_file = self.model_config.get("env_file")
        env_file = values.get("_env_file", configured_env_file)
        super().__init__(**values)

        dotenv_values_map: dict[str, str] = {}
        if env_file:
            paths = env_file if isinstance(env_file, (list, tuple)) else (env_file,)
            for path in paths:
                candidate = Path(path)
                if not candidate.is_file():
                    continue
                for key, value in dotenv_values(candidate).items():
                    if value is not None and is_allowed_model_key_ref(key):
                        dotenv_values_map[key] = value

        resolved: dict[str, str] = dict(dotenv_values_map)
        for key, value in os.environ.items():
            if is_allowed_model_key_ref(key):
                resolved[key] = value
        for field_name in _DECLARED_MODEL_KEY_FIELDS:
            declared = getattr(self, field_name, None)
            if isinstance(declared, SecretStr) and is_allowed_model_key_ref(field_name.upper()):
                resolved[field_name.upper()] = declared.get_secret_value()
        self._model_api_key_values = {
            key: SecretStr(value) for key, value in resolved.items()
        }

    def model_api_key_values(self) -> Mapping[str, SecretStr]:
        """返回当前 Settings 已解析的模型密钥读取源副本。"""

        return dict(self._model_api_key_values)

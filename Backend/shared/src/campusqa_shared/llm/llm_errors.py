"模型调用异常体系：只携带安全错误分类，不暴露密钥、请求头或提示词内容。"

from __future__ import annotations

# 业务侧统一对外错误码（契约：LLM_UNAVAILABLE），避免把上游 401 映射成用户令牌失效。
LLM_ERROR_CODE = "LLM_UNAVAILABLE"


class LlmError(Exception):
    "模型适配层可预期错误基类。"

    def __init__(
        self,
        message: str,
        *,
        category: str,
        route_name: str,
        model: str,
        retryable: bool = False,
        upstream_status: int | None = None,
        latency_ms: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = LLM_ERROR_CODE
        self.safe_message = message
        self.category = category
        self.route_name = route_name
        self.model = model
        self.retryable = retryable
        self.upstream_status = upstream_status
        self.latency_ms = latency_ms
        self.attempts: tuple = ()


class LlmConfigurationError(LlmError):
    "环境变量或路由配置不合法（如密钥缺失、地址非 http(s)、模型名为空）。"

    def __init__(self, message: str, *, route_name: str, model: str) -> None:
        super().__init__(message, category="configuration", route_name=route_name, model=model)


class LlmTransportError(LlmError):
    "传输层连接、超时或读流异常。"

    def __init__(
        self,
        message: str,
        *,
        category: str,
        route_name: str,
        model: str,
        retryable: bool = False,
        latency_ms: int | None = None,
    ) -> None:
        super().__init__(
            message,
            category=category,
            route_name=route_name,
            model=model,
            retryable=retryable,
            latency_ms=latency_ms,
        )


class LlmHttpStatusError(LlmError):
    "上游返回非 2xx 状态码；message 为本地固定安全文案，不回显上游正文。"

    def __init__(
        self,
        *,
        upstream_status: int,
        category: str,
        route_name: str,
        model: str,
        retryable: bool,
        latency_ms: int | None = None,
    ) -> None:
        messages = {
            "auth": "模型服务鉴权失败，请检查服务端密钥配置",
            "rate_limit": "模型服务请求受限，请稍后重试",
            "bad_request": "模型请求参数不合法",
            "upstream": "模型服务暂时不可用",
        }
        super().__init__(
            messages.get(category, "模型服务暂时不可用"),
            category=category,
            route_name=route_name,
            model=model,
            retryable=retryable,
            upstream_status=upstream_status,
            latency_ms=latency_ms,
        )


class LlmResponseFormatError(LlmError):
    "上游返回非预期 JSON 结构、非法 UTF-8 或非 SSE 流。"

    def __init__(
        self, *, route_name: str, model: str, reason: str, latency_ms: int | None = None
    ) -> None:
        super().__init__(
            f"模型响应格式异常（{reason}）",
            category="invalid_response",
            route_name=route_name,
            model=model,
            latency_ms=latency_ms,
        )


class LlmStreamInterruptedError(LlmError):
    "SSE 流已打开后中断；content_emitted 供上层判断是否已向用户发出正文。"

    def __init__(
        self,
        *,
        route_name: str,
        model: str,
        reason: str,
        content_emitted: bool,
        latency_ms: int,
    ) -> None:
        super().__init__(
            f"模型流式生成中断（{reason}）",
            category="interrupted_stream",
            route_name=route_name,
            model=model,
            latency_ms=latency_ms,
        )
        self.content_emitted = content_emitted

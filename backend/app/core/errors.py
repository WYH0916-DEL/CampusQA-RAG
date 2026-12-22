"""统一错误体、错误码与公共响应头规则。

依据《04 前后端接口契约》v3.0 的以下小节：
- 「调用约定与数据类型 / 消息体与列表」：JSON 字段 camelCase、拒绝未知字段、分页结构
- 「响应、重试与并发写入 / 通用响应」：统一错误体、HTTP 与 code 对照、X-Request-Id
- 「响应、重试与并发写入 / 写入规则」：Idempotency-Key、If-Match、409 细分语义

设计约束：
1. 本文件只依赖 Python 标准库，不引入 FastAPI / Pydantic，任何模块都可以先引用它，
   也方便在没有装依赖的环境里直接单测。
2. 错误体固定为 ``{"code", "message", "requestId", "details"}`` 四个键，
   前端按 ``code`` 分支，不解析中文 ``message``。
3. 所有响应（包括错误响应与 SSE 首帧之前）都带 ``X-Request-Id``，由服务端生成，
   格式为 ``r-`` 加 12 位小写十六进制（契约示例为 ``r-310``，未限定长度，取足够随机值避免同进程/多实例重复）。
4. 本文件不包含业务鉴权逻辑；401/403/404 的触发条件由各模块按契约判断后抛对应错误。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field as dc_field
from typing import Any, Iterable, Mapping, MutableMapping

# ---------------------------------------------------------------------------
# 一、公共响应头常量
# ---------------------------------------------------------------------------

HEADER_REQUEST_ID = "X-Request-Id"
HEADER_IDEMPOTENCY_KEY = "Idempotency-Key"
HEADER_IF_MATCH = "If-Match"
HEADER_RETRY_AFTER = "Retry-After"
HEADER_AUTHORIZATION = "Authorization"

REQUEST_ID_PREFIX = "r-"

# 写入规则：除登录、登出、提问、取消外，POST 必须携带 Idempotency-Key（客户端新建的 UUID）。
# 该集合用于中间件或测试判断哪些路径豁免；具体实现由认证/对话模块落地。
IDEMPOTENCY_EXEMPT_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/chat/sessions/{id}/messages",  # 提问：改用 clientRequestId 保证同会话幂等
        "/api/v1/chat/sessions/{id}/cancel",    # 取消：携带 clientRequestId
    }
)

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_IF_MATCH_RE = re.compile(r'^(?:W/)?"?([1-9][0-9]*)"?$')


# ---------------------------------------------------------------------------
# 二、错误码登记表
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ErrorSpec:
    """一个错误码的静态定义：HTTP 状态、默认中文消息。"""

    status: int
    default_message: str


# 与 04 册「通用响应」表格及正文出现的错误码一一对应；status 以契约正文为准。
ERROR_SPECS: dict[str, ErrorSpec] = {
    # 400
    "BAD_REQUEST": ErrorSpec(400, "请求格式不正确"),
    # 401
    "AUTH_EXPIRED": ErrorSpec(401, "登录状态已失效，请重新登录"),
    "INVALID_CREDENTIALS": ErrorSpec(401, "账号或口令错误"),
    # 403
    "FORBIDDEN": ErrorSpec(403, "权限不足"),
    # 404：对象不存在，或非本人私有资源（按契约不暴露资源是否存在）
    "NOT_FOUND": ErrorSpec(404, "资源不存在"),
    # 409
    "REVISION_CONFLICT": ErrorSpec(409, "数据已被其他操作修改，请重新读取后再试"),
    "IN_PROGRESS": ErrorSpec(409, "相同请求正在处理中"),
    "IDEMPOTENCY_CONFLICT": ErrorSpec(409, "相同幂等键对应了不同的请求内容"),
    "DUPLICATE_REQUEST": ErrorSpec(409, "该请求已被受理"),
    "SESSION_BUSY": ErrorSpec(409, "当前会话正在生成回复"),
    "MESSAGE_NOT_READY": ErrorSpec(409, "消息尚未生成完成"),
    "VERSION_CHANGED": ErrorSpec(409, "文档版本已变化"),
    "PREVIEW_UNAVAILABLE": ErrorSpec(409, "原文预览不可用"),
    "PROCESSING": ErrorSpec(409, "任务正在处理中"),
    "NOT_READY": ErrorSpec(409, "文档尚未就绪，无法发布"),
    "NOT_DRAFT": ErrorSpec(409, "仅草稿状态允许该操作"),
    "MARK_EXISTS": ErrorSpec(409, "同一轮次该原因的低质量标记已存在"),
    "ALREADY_HANDLED": ErrorSpec(409, "该记录已被处理"),
    # 413 / 415
    "TOO_LARGE": ErrorSpec(413, "文件或请求体超过大小限制"),
    "UNSUPPORTED_TYPE": ErrorSpec(415, "不支持的文件类型"),
    # 422
    "VALIDATION_ERROR": ErrorSpec(422, "请求参数校验失败"),
    "NOT_ADJACENT": ErrorSpec(422, "知识块不相邻，无法合并"),
    "INVALID_BOUNDARY": ErrorSpec(422, "切分位置越界或知识块为空"),
    # 异步解析/入库失败原因（写入任务结果或 details，不追改已返回的 202）
    "DUPLICATE_FILE": ErrorSpec(422, "文件与已有资料重复"),
    "ENCRYPTED_FILE": ErrorSpec(422, "文件已加密，无法解析"),
    "OCR_REQUIRED": ErrorSpec(422, "文件需要 OCR 才能提取文本"),
    "NO_TEXT": ErrorSpec(422, "文件中未提取到有效文本"),
    "EMBEDDING_FAILED": ErrorSpec(422, "向量化失败"),
    # 429
    "RATE_LIMITED": ErrorSpec(429, "请求过于频繁，请稍后再试"),
    "ACCOUNT_LOCKED": ErrorSpec(429, "账号连续失败次数过多，已临时锁定"),
    # 500 / 503
    "INTERNAL": ErrorSpec(500, "服务内部错误"),
    "UNAVAILABLE": ErrorSpec(503, "服务暂不可用"),
    "LLM_UNAVAILABLE": ErrorSpec(503, "生成服务暂不可用"),
}


# ---------------------------------------------------------------------------
# 三、错误明细与统一异常
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ErrorDetail:
    """``details`` 数组的一项。

    常规字段错误使用 ``field`` + ``message``；文件批量上传等场景可附加
    结构化信息（如 ``index``、``existingId``），统一放进 ``extra``，
    序列化时与 field/message 平铺在同一对象中，保持契约示例的扁平结构。
    """

    field: str | None = None
    message: str | None = None
    extra: Mapping[str, Any] = dc_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.field is not None:
            out["field"] = self.field
        if self.message is not None:
            out["message"] = self.message
        for key, value in self.extra.items():
            out.setdefault(key, value)
        return out


DetailLike = ErrorDetail | Mapping[str, Any]


def _normalize_details(details: Iterable[DetailLike] | None) -> list[dict[str, Any]]:
    if not details:
        return []
    out: list[dict[str, Any]] = []
    for item in details:
        if isinstance(item, ErrorDetail):
            out.append(item.to_dict())
        elif isinstance(item, Mapping):
            out.append(dict(item))
        else:  # pragma: no cover - 防御性分支
            raise TypeError(f"不支持的 details 项类型: {type(item)!r}")
    return out


class ApiError(Exception):
    """业务错误基类：抛出后由统一异常处理器转成契约错误体。

    属性：
    - ``status``: HTTP 状态码
    - ``code``: 机器可读错误码，必须是 ``ERROR_SPECS`` 中的键
    - ``message``: 面向用户的中文消息，不参与前端分支判断
    - ``details``: 错误明细列表
    - ``headers``: 需要附加到响应上的头（如 429 的 ``Retry-After``）
    - ``request_id``: 由异常处理器/中间件写入，用于与响应头保持一致
    """

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        details: Iterable[DetailLike] | None = None,
        headers: Mapping[str, str] | None = None,
        status: int | None = None,
    ) -> None:
        spec = ERROR_SPECS.get(code)
        if spec is None:
            raise KeyError(f"未登记的 error code: {code}")
        self.code = code
        self.status = status if status is not None else spec.status
        self.message = message if message is not None else spec.default_message
        self.details: list[dict[str, Any]] = _normalize_details(details)
        self.headers: dict[str, str] = dict(headers or {})
        self.request_id: str | None = None
        super().__init__(f"{self.status} {self.code}: {self.message}")

    # -- 序列化 ---------------------------------------------------------
    def to_body(self, request_id: str | None = None) -> dict[str, Any]:
        """生成契约错误体；``requestId`` 优先取参数，其次取自身记录值。"""
        rid = request_id or self.request_id or new_request_id()
        return {
            "code": self.code,
            "message": self.message,
            "requestId": rid,
            "details": self.details,
        }

    def to_response(
        self, request_id: str | None = None
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """返回 ``(status, headers, body)``，便于适配任何 Web 框架。"""
        rid = request_id or self.request_id or new_request_id()
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            HEADER_REQUEST_ID: rid,
            **self.headers,
        }
        return self.status, headers, self.to_body(rid)


# ---------------------------------------------------------------------------
# 四、常用错误的快捷构造
# ---------------------------------------------------------------------------

def bad_request(
    message: str | None = None, *, field: str | None = None
) -> ApiError:
    """400 BAD_REQUEST：JSON 非法、参数编码错误、缺失必需请求头（含 If-Match / Idempotency-Key）。"""
    details = [ErrorDetail(field=field, message=message)] if field else None
    return ApiError("BAD_REQUEST", message, details=details)


def auth_expired(message: str | None = None) -> ApiError:
    """401 AUTH_EXPIRED：未携带令牌、令牌过期或已被撤销（登出/锁定）。"""
    return ApiError("AUTH_EXPIRED", message)


def forbidden(message: str | None = None) -> ApiError:
    """403 FORBIDDEN：已登录但角色不足，或管理员调用仅限用户端的动作。"""
    return ApiError("FORBIDDEN", message)


def not_found(message: str | None = None) -> ApiError:
    """404 NOT_FOUND：对象不存在，或为他人私有资源（不得返回 403 泄露存在性）。"""
    return ApiError("NOT_FOUND", message)


def validation_error(
    details: Iterable[DetailLike] | None = None, message: str | None = None
) -> ApiError:
    """422 VALIDATION_ERROR：字段级校验失败，details 中给出 field 与 message。"""
    return ApiError("VALIDATION_ERROR", message, details=details)


def conflict(
    code: str = "REVISION_CONFLICT",
    message: str | None = None,
    *,
    details: Iterable[DetailLike] | None = None,
) -> ApiError:
    """409 类冲突：code 可替换为 IN_PROGRESS / IDEMPOTENCY_CONFLICT / SESSION_BUSY 等。"""
    return ApiError(code, message, details=details)


def too_large(message: str | None = None) -> ApiError:
    """413 TOO_LARGE：请求体或文件超过大小限制。"""
    return ApiError("TOO_LARGE", message)


def unsupported_type(message: str | None = None) -> ApiError:
    """415 UNSUPPORTED_TYPE：媒体类型或文件实际内容不在允许范围内。"""
    return ApiError("UNSUPPORTED_TYPE", message)


def rate_limited(retry_after_seconds: int, message: str | None = None) -> ApiError:
    """429 RATE_LIMITED：必须带 Retry-After，单位为秒。"""
    return ApiError(
        "RATE_LIMITED",
        message,
        headers={HEADER_RETRY_AFTER: str(max(1, int(retry_after_seconds)))},
    )


def internal_error() -> ApiError:
    """500 INTERNAL：不向客户端暴露堆栈、数据库地址或密钥。"""
    return ApiError("INTERNAL")


def unavailable(message: str | None = None) -> ApiError:
    """503 UNAVAILABLE：依赖未就绪，可附带 Retry-After。"""
    return ApiError("UNAVAILABLE", message)


# ---------------------------------------------------------------------------
# 五、请求号（X-Request-Id）
# ---------------------------------------------------------------------------

def new_request_id() -> str:
    """生成服务端请求号，形如 ``r-3f9a1c2b7d4e``。"""
    return f"{REQUEST_ID_PREFIX}{uuid.uuid4().hex[:12]}"


def get_request_id(scope: MutableMapping[str, Any]) -> str:
    """从 ASGI scope 取本轮请求号；不存在时生成并写回。"""
    state = scope.setdefault("state", {})
    rid = state.get("request_id")
    if not rid:
        rid = new_request_id()
        state["request_id"] = rid
    return rid


class RequestIdMiddleware:
    """纯 ASGI 中间件：为每个 HTTP 响应写入 ``X-Request-Id``。

    用法（FastAPI/Starlette）::

        app.add_middleware(RequestIdMiddleware)

    行为约定：
    - 请求进入时生成请求号并放入 ``scope["state"]["request_id"]``，
      路由与异常处理器通过 ``get_request_id(request.scope)`` 取到同一个值；
    - 若响应已自带 ``X-Request-Id``（如错误处理器已写入），不重复添加；
    - 非 HTTP 作用域（lifespan/websocket）直接透传。
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = get_request_id(scope)

        async def send_with_request_id(message: MutableMapping[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                raw_headers = list(message.get("headers") or [])
                has_request_id = any(
                    key.lower() == b"x-request-id" for key, _ in raw_headers
                )
                if not has_request_id:
                    raw_headers.append(
                        (HEADER_REQUEST_ID.lower().encode("latin-1"), request_id.encode("latin-1"))
                    )
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_request_id)


# ---------------------------------------------------------------------------
# 六、写入规则相关的请求头校验
# ---------------------------------------------------------------------------

def require_idempotency_key(value: str | None) -> str:
    """校验 POST 的 ``Idempotency-Key``：必须是客户端新建的 UUID。

    缺失或非法统一按 400 BAD_REQUEST 处理。是否豁免由调用方按路径判断，
    可参考 ``IDEMPOTENCY_EXEMPT_PATHS``。
    重复键的三种结果（重放 200/201、处理中 409 IN_PROGRESS、内容变化 409
    IDEMPOTENCY_CONFLICT）由幂等存储层实现，不在本函数内。
    """
    if value is None or not value.strip():
        raise bad_request("缺少 Idempotency-Key 请求头", field=HEADER_IDEMPOTENCY_KEY)
    key = value.strip()
    if not _UUID_RE.match(key):
        raise bad_request(
            "Idempotency-Key 必须是 UUID 字符串", field=HEADER_IDEMPOTENCY_KEY
        )
    return key.lower()


def is_idempotency_exempt(path: str) -> bool:
    """判断路径是否属于豁免 Idempotency-Key 的 POST（登录、登出、提问、取消）。"""
    normalized = path.rstrip("/")
    for exempt in IDEMPOTENCY_EXEMPT_PATHS:
        if "{id}" in exempt:
            prefix, _, suffix = exempt.partition("{id}")
            # 将 {id} 视作单段路径参数，匹配 /chat/sessions/<id>/messages 等
            pattern = "^" + re.escape(prefix) + r"[^/]+" + re.escape(suffix) + "$"
            if re.match(pattern, normalized):
                return True
        elif normalized == exempt:
            return True
    return False


def parse_if_match(value: str | None) -> int:
    """解析 ``If-Match`` 为 revision 正整数；缺失或格式非法按 400 处理。

    契约要求值形如 ``"3"``（允许不带引号），revision 为正整数。
    """
    if value is None or not value.strip():
        raise bad_request("缺少 If-Match 请求头", field=HEADER_IF_MATCH)
    match = _IF_MATCH_RE.match(value.strip())
    if not match:
        raise bad_request(
            "If-Match 格式不正确，应为带引号的正整数版本号", field=HEADER_IF_MATCH
        )
    return int(match.group(1))


def check_revision(value: str | None, current_revision: int) -> int:
    """校验并发更新条件：缺失 400，与当前版本不符 409 REVISION_CONFLICT，成功返回目标版本号。

    调用方在写成功后应把资源 revision 递增 1，并在响应体中返回新值。
    """
    expected = parse_if_match(value)
    if expected != current_revision:
        raise ApiError(
            "REVISION_CONFLICT",
            details=[
                ErrorDetail(
                    field=HEADER_IF_MATCH,
                    message="资源版本已变化，请重新读取后再操作",
                    extra={"currentRevision": current_revision},
                )
            ],
        )
    return expected


# ---------------------------------------------------------------------------
# 七、成功响应的辅助约定
# ---------------------------------------------------------------------------

def ok_headers(request_id: str | None = None) -> dict[str, str]:
    """成功响应应带的公共头（JSON 接口）。204 无正文时去掉 Content-Type。"""
    return {
        "Content-Type": "application/json; charset=utf-8",
        HEADER_REQUEST_ID: request_id or new_request_id(),
    }


def no_content_headers(request_id: str | None = None, location: str | None = None) -> dict[str, str]:
    """204 删除成功响应头：无正文，仍带 X-Request-Id；可选 Location 用于创建类响应。"""
    headers = {HEADER_REQUEST_ID: request_id or new_request_id()}
    if location:
        headers["Location"] = location
    return headers


__all__ = [
    # 头常量
    "HEADER_REQUEST_ID",
    "HEADER_IDEMPOTENCY_KEY",
    "HEADER_IF_MATCH",
    "HEADER_RETRY_AFTER",
    "HEADER_AUTHORIZATION",
    "IDEMPOTENCY_EXEMPT_PATHS",
    # 错误结构
    "ErrorSpec",
    "ERROR_SPECS",
    "ErrorDetail",
    "ApiError",
    # 快捷构造
    "bad_request",
    "auth_expired",
    "forbidden",
    "not_found",
    "validation_error",
    "conflict",
    "too_large",
    "unsupported_type",
    "rate_limited",
    "internal_error",
    "unavailable",
    # 请求号与头校验
    "new_request_id",
    "get_request_id",
    "RequestIdMiddleware",
    "require_idempotency_key",
    "is_idempotency_exempt",
    "parse_if_match",
    "check_revision",
    "ok_headers",
    "no_content_headers",
]

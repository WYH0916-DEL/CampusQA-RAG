"""运行时配置安全规则：生产 JWT 密钥门禁等纯函数校验。"""

from __future__ import annotations

MIN_JWT_SECRET_BYTES = 32
_WEAK_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "dev-only",
    "dev_only",
    "change-me",
    "change_me",
    "changeme",
    "password",
    "secret",
    "replace-me",
    "placeholder",
    "example",
    "test-only",
    "test_only",
    "dummy",
    "sample",
    "weak",
)


def validate_jwt_secret(secret: str, *, environment: str) -> None:
    """校验 JWT 签名密钥；生产环境在进程启动时直接拒绝空、过短或弱占位值。"""

    if not isinstance(secret, str):
        raise ValueError("JWT_SECRET 必须是字符串")
    try:
        encoded = secret.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("JWT_SECRET 必须是合法 UTF-8 文本") from None
    if secret and not secret.strip():
        raise ValueError("JWT_SECRET 不得仅包含空白")
    if secret and len(encoded) < MIN_JWT_SECRET_BYTES:
        raise ValueError(f"JWT_SECRET 至少需要 {MIN_JWT_SECRET_BYTES} 字节")
    if environment != "production":
        return
    if not secret:
        raise ValueError("生产环境必须配置 JWT_SECRET")
    if len(encoded) < MIN_JWT_SECRET_BYTES:
        raise ValueError(f"生产环境 JWT_SECRET 至少需要 {MIN_JWT_SECRET_BYTES} 字节")
    lowered = secret.lower()
    if any(marker in lowered for marker in _WEAK_PLACEHOLDER_MARKERS):
        raise ValueError("生产环境 JWT_SECRET 不得包含占位词或弱口令")

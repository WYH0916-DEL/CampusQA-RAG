"""API-021 头像上传与鉴权读取离线测试（不依赖数据库，验证校验、原子落盘与旧图保护）。

真实 ``operation_keys`` 幂等表、最小权限角色与并发/冲突语义见
``test_profile_avatar_postgres.py``；这里用可控的内存幂等 runner 验证 service/router 编排。
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import get_settings
from app.core.errors import AppError
from app.main import create_app
from app.modules.profile.repository import (
    ProfileRecord,
    ProfileStoreUnavailable,
    get_profile_repository,
)
from app.modules.profile.router import PROFILE_ENDPOINT_IDS

USER_A_ID = 21
USER_B_ID = 22


def make_image(
    fmt: str, *, color: tuple[int, int, int] = (20, 120, 200), size: tuple[int, int] = (24, 24)
) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def png_bytes() -> bytes:
    return make_image("PNG")


def jpeg_bytes() -> bytes:
    return make_image("JPEG", color=(210, 90, 30))


def webp_bytes() -> bytes:
    return make_image("WEBP", color=(40, 180, 100))


def avatar_name(uid: int, data: bytes, ext: str) -> str:
    return f"{uid}-{sha256(data).hexdigest()[:12]}.{ext}"


def avatar_url(uid: int, data: bytes, ext: str) -> str:
    return f"/api/v1/media/avatars/{avatar_name(uid, data, ext)}"


class FakeProfileRepository:
    def __init__(self, records: dict[int, ProfileRecord]) -> None:
        self.records = records
        self.update_calls = 0
        self.fail_with_unavailable = False

    async def get_profile(self, *, user_id: int) -> ProfileRecord | None:
        return self.records.get(user_id)

    async def update_profile(
        self, *, user_id: int, changes: dict[str, Any]
    ) -> ProfileRecord | None:
        raise NotImplementedError

    async def update_avatar(self, *, user_id: int, avatar_url: str) -> ProfileRecord | None:
        self.update_calls += 1
        if self.fail_with_unavailable:
            raise ProfileStoreUnavailable("simulated db outage")
        current = self.records.get(user_id)
        if current is None:
            return None
        updated = ProfileRecord(
            id=current.id,
            nickname=current.nickname,
            avatar_url=avatar_url,
            identity=current.identity,
            notify_enabled=current.notify_enabled,
        )
        self.records[user_id] = updated
        return updated


@pytest.fixture
def avatar_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    secret = secrets.token_hex(32)
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("FILE_ROOT", str(tmp_path))
    get_settings.cache_clear()

    repo = FakeProfileRepository(
        {
            USER_A_ID: ProfileRecord(USER_A_ID, "甲同学", None, "undergraduate", True),
            USER_B_ID: ProfileRecord(USER_B_ID, "乙同学", None, "graduate", True),
        }
    )
    # 内存版幂等 runner：模拟 24h 同键同摘要回放、异摘要 409，执行次数可观测。
    cache: dict[tuple[int, str, str], tuple[str, int, dict[str, Any]]] = {}

    async def fake_run_idempotent(
        *,
        actor_id: int,
        path: str,
        key: str,
        payload: dict[str, Any],
        operation: Callable[[], Awaitable[tuple[int, Any]]],
    ) -> tuple[int, Any]:
        digest = sha256(repr(sorted(payload.items())).encode("utf-8")).hexdigest()
        entry_key = (actor_id, path, key)
        existing = cache.get(entry_key)
        if existing is not None:
            old_digest, code, body = existing
            if old_digest != digest:
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "该 Idempotency-Key 已用于不同请求内容")
            return code, body
        code, body = await operation()
        cache[entry_key] = (digest, code, body)
        return code, body

    monkeypatch.setattr("app.modules.profile.service.run_idempotent", fake_run_idempotent)

    app: FastAPI = create_app()
    from datetime import UTC, datetime, timedelta
    from unittest.mock import AsyncMock

    from campusqa_platform.tokens import encode_access_token

    users = {
        USER_A_ID: User(id=USER_A_ID, username="avatar_a", role="user", nickname="甲同学"),
        USER_B_ID: User(id=USER_B_ID, username="avatar_b", role="user", nickname="乙同学"),
    }
    issued_at = datetime.now(UTC).replace(microsecond=0)
    tokens: dict[str, User] = {}
    headers_by_uid: dict[int, dict[str, str]] = {}
    for uid, user in users.items():
        token = encode_access_token(
            user=user,
            jti=uuid4(),
            issued_at=issued_at,
            expires_at=issued_at + timedelta(hours=1),
            secret=secret,
        )
        tokens[token] = user
        headers_by_uid[uid] = {"Authorization": f"Bearer {token}"}

    store = AsyncMock(spec=AuthStore)
    store.resolve.side_effect = lambda user_id, jti: users.get(user_id)
    app.state.auth_store = store
    app.dependency_overrides[get_profile_repository] = lambda: repo
    with TestClient(app) as client:
        yield client, repo, tmp_path / "avatars", headers_by_uid
    get_settings.cache_clear()


def test_avatar_upload_requires_auth_key_and_rejects_query(avatar_env: Any) -> None:
    client, _, _, headers_by_uid = avatar_env
    h = headers_by_uid[USER_A_ID]
    url = "/api/v1/profile/avatar"
    file = {"file": ("a.png", png_bytes(), "image/png")}

    # 未登录 401
    resp = client.post(url, files=file)
    assert resp.status_code == 401 and resp.json()["code"] == "AUTH_EXPIRED"

    # 缺幂等键 400
    resp = client.post(url, files=file, headers=h)
    assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"
    assert resp.headers["cache-control"] == "no-store"

    # 非 UUID 400
    resp = client.post(url, files=file, headers={**h, "Idempotency-Key": "not-uuid"})
    assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"

    # 重复多值 Idempotency-Key 400
    resp = client.post(
        url,
        files=file,
        headers=[
            *list(h.items()),
            ("Idempotency-Key", str(uuid4())),
            ("Idempotency-Key", str(uuid4())),
        ],
    )
    assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"

    # 查询参数 422 且 field 为纯字段名
    resp = client.post(
        url, params={"userId": "1"}, files=file, headers={**h, "Idempotency-Key": str(uuid4())}
    )
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"
    assert resp.json()["details"]["field"] == "userId"

    # 缺 file 字段 422
    resp = client.post(url, headers={**h, "Idempotency-Key": str(uuid4())})
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "fmt_name,maker,ext",
    [
        ("png", png_bytes, "png"),
        ("jpg", jpeg_bytes, "jpg"),
        ("webp", webp_bytes, "webp"),
    ],
)
def test_avatar_accepts_three_formats_by_magic_not_filename_or_mime(
    avatar_env: Any, fmt_name: str, maker: Callable[[], bytes], ext: str
) -> None:
    client, _, _, headers_by_uid = avatar_env
    h = {**headers_by_uid[USER_A_ID], "Idempotency-Key": str(uuid4())}
    # 文件名和 Content-Type 故意写成不匹配的扩展/类型，按实际内容判定。
    resp = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("fake.gif", maker(), "image/gif")},
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    expected_url = avatar_url(USER_A_ID, maker(), ext)
    assert resp.json() == {"avatarUrl": expected_url}

    # 鉴权读取媒体成功
    get_resp = client.get(expected_url, headers=headers_by_uid[USER_A_ID])
    assert get_resp.status_code == 200
    assert get_resp.content == maker()
    assert get_resp.headers["content-type"] == (
        f"image/{fmt_name}" if fmt_name != "jpg" else "image/jpeg"
    )
    assert get_resp.headers["x-content-type-options"] == "nosniff"
    assert get_resp.headers["cache-control"] == "no-store"


def test_avatar_rejects_oversize_bad_magic_and_corrupted_decode_without_touching_old(
    avatar_env: Any,
) -> None:
    client, _, avatar_dir, headers_by_uid = avatar_env
    h = headers_by_uid[USER_A_ID]

    r1 = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("a.png", png_bytes(), "image/png")},
        headers={**h, "Idempotency-Key": str(uuid4())},
    )
    assert r1.status_code == 200
    old_name = r1.json()["avatarUrl"].rsplit("/", 1)[-1]
    original_disk = (avatar_dir / old_name).read_bytes()

    bad_cases = [
        (b"x" * (2 * 1024 * 1024 + 1), 413, "TOO_LARGE"),
        (b"", 415, "UNSUPPORTED_TYPE"),
        (b"GIF89a" + b"\x00" * 100, 415, "UNSUPPORTED_TYPE"),
        # 魔数正确但内容只有填充字节，完整解码必须拦截。
        (b"\x89PNG\r\n\x1a\n" + b"0" * 64, 415, "UNSUPPORTED_TYPE"),
        # 真 PNG 截断一半及仅缺 IEND 尾块，verify/load + 尾块校验必须拦截。
        (png_bytes()[: len(png_bytes()) // 2], 415, "UNSUPPORTED_TYPE"),
        (png_bytes()[:-12], 415, "UNSUPPORTED_TYPE"),
        # JPEG 伪造头部及真 JPEG 截尾（缺 EOI）。
        (b"\xff\xd8\xff\xe0" + b"0" * 128, 415, "UNSUPPORTED_TYPE"),
        (jpeg_bytes()[:-2], 415, "UNSUPPORTED_TYPE"),
    ]
    for payload, expected_status, expected_code in bad_cases:
        resp = client.post(
            "/api/v1/profile/avatar",
            files={"file": ("evil.png", payload, "image/png")},
            headers={**h, "Idempotency-Key": str(uuid4())},
        )
        assert resp.status_code == expected_status, (expected_status, resp.text)
        assert resp.json()["code"] == expected_code
        # 旧文件未被覆盖
        assert (avatar_dir / old_name).read_bytes() == original_disk
        # 目录无多余文件或 .tmp/.backup 残留
        leftovers = [p.name for p in avatar_dir.iterdir() if p.name != old_name]
        assert leftovers == []


def test_avatar_idempotent_replay_does_not_rewrite_file_and_conflict_keeps_old(
    avatar_env: Any,
) -> None:
    client, repo, avatar_dir, headers_by_uid = avatar_env
    key = str(uuid4())
    h = {**headers_by_uid[USER_A_ID], "Idempotency-Key": key}
    data = webp_bytes()

    r1 = client.post(
        "/api/v1/profile/avatar", files={"file": ("a.webp", data, "image/webp")}, headers=h
    )
    assert r1.status_code == 200 and r1.json() == {"avatarUrl": avatar_url(USER_A_ID, data, "webp")}
    fpath = avatar_dir / avatar_name(USER_A_ID, data, "webp")
    first_bytes = fpath.read_bytes()
    first_mtime = fpath.stat().st_mtime_ns

    # 同键同内容回放：返回相同 avatarUrl，磁盘 mtime 不变（未重写文件）、不重复更新 DB。
    r2 = client.post(
        "/api/v1/profile/avatar", files={"file": ("renamed.webp", data, "image/webp")}, headers=h
    )
    assert r2.status_code == 200 and r2.json() == r1.json()
    assert fpath.read_bytes() == first_bytes
    assert fpath.stat().st_mtime_ns == first_mtime
    assert repo.update_calls == 1

    # 同键异内容（换另一张有效 webp）→ 409 冲突且旧文件不变。
    r3 = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("b.webp", make_image("WEBP", color=(1, 2, 3)), "image/webp")},
        headers=h,
    )
    assert r3.status_code == 409 and r3.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert fpath.read_bytes() == first_bytes


def test_avatar_db_failure_rolls_back_new_file_and_preserves_old(avatar_env: Any) -> None:
    client, repo, avatar_dir, headers_by_uid = avatar_env
    h = headers_by_uid[USER_A_ID]
    r1 = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("a.png", png_bytes(), "image/png")},
        headers={**h, "Idempotency-Key": str(uuid4())},
    )
    assert r1.status_code == 200
    old_name = r1.json()["avatarUrl"].rsplit("/", 1)[-1]
    old_bytes = (avatar_dir / old_name).read_bytes()

    # 模拟 DB 更新失败：应回 503，旧 .png 原封不动，新 .jpg 不留存。
    repo.fail_with_unavailable = True
    r2 = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("b.jpg", jpeg_bytes(), "image/jpeg")},
        headers={**h, "Idempotency-Key": str(uuid4())},
    )
    assert r2.status_code == 503 and r2.json()["code"] == "UNAVAILABLE"
    assert (avatar_dir / old_name).read_bytes() == old_bytes
    assert [p.name for p in avatar_dir.iterdir()] == [old_name]
    assert list(avatar_dir.glob("*.tmp")) == []
    assert list(avatar_dir.glob(".*.tmp")) == []


def test_avatar_extension_change_removes_old_format_and_media_auth_rules(avatar_env: Any) -> None:
    client, _, avatar_dir, headers_by_uid = avatar_env
    ha = headers_by_uid[USER_A_ID]
    hb = headers_by_uid[USER_B_ID]

    r1 = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("a.png", png_bytes(), "image/png")},
        headers={**ha, "Idempotency-Key": str(uuid4())},
    )
    u1 = r1.json()["avatarUrl"]
    r2 = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("b.jpg", jpeg_bytes(), "image/jpeg")},
        headers={**ha, "Idempotency-Key": str(uuid4())},
    )
    assert r2.status_code == 200
    u2 = avatar_url(USER_A_ID, jpeg_bytes(), "jpg")
    assert r2.json() == {"avatarUrl": u2}
    assert not (avatar_dir / u1.rsplit("/", 1)[-1]).exists()
    assert (avatar_dir / u2.rsplit("/", 1)[-1]).is_file()

    # 旧扩展名 URL 404；未登录媒体读取 401；他人已登录可读取头像（鉴权读取口径）；
    # 非数字前缀或路径穿越文件名 404。
    assert client.get(u1, headers=ha).status_code == 404
    assert client.get(u2).status_code == 401
    assert client.get(u2, headers=hb).status_code == 200
    assert client.get("/api/v1/media/avatars/abc.jpg", headers=ha).status_code == 404
    assert client.get("/api/v1/media/avatars/..%2Fpyproject.toml", headers=ha).status_code == 404
    assert client.get(f"/api/v1/media/avatars/{USER_A_ID}.svg", headers=ha).status_code == 404


def test_profile_router_scope_and_openapi_no_501() -> None:
    from app.main import create_app

    assert "API-021" in PROFILE_ENDPOINT_IDS
    spec = create_app().openapi()
    post_spec = spec["paths"]["/api/v1/profile/avatar"]["post"]
    assert "501" not in post_spec["responses"]
    schema = post_spec["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema.get("$ref") == "#/components/schemas/AvatarOut"
    assert "avatarUrl" in spec["components"]["schemas"]["AvatarOut"]["properties"]
    assert "/api/v1/media/avatars/{filename}" not in spec["paths"]


def test_avatar_pixel_limit_rejects_before_full_load(
    avatar_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.profile import avatar_storage

    assert avatar_storage.AVATAR_MAX_PIXELS == 16_000_000
    monkeypatch.setattr(avatar_storage, "AVATAR_MAX_PIXELS", 100)
    client, _, avatar_dir, headers_by_uid = avatar_env
    resp = client.post(
        "/api/v1/profile/avatar",
        files={"file": ("big-pixel.png", png_bytes(), "image/png")},
        headers={**headers_by_uid[USER_A_ID], "Idempotency-Key": str(uuid4())},
    )
    assert resp.status_code == 415 and resp.json()["code"] == "UNSUPPORTED_TYPE"
    assert "分辨率过大" in resp.json()["message"]
    assert not avatar_dir.exists() or list(avatar_dir.iterdir()) == []


def test_legacy_fixed_filename_readable_and_strict_filename_rejected(avatar_env: Any) -> None:
    client, _, avatar_dir, headers_by_uid = avatar_env
    avatar_dir.mkdir(parents=True, exist_ok=True)
    legacy = f"{USER_A_ID}.png"
    (avatar_dir / legacy).write_bytes(png_bytes())
    ha = headers_by_uid[USER_A_ID]
    assert client.get(f"/api/v1/media/avatars/{legacy}", headers=ha).status_code == 200
    for bad in (
        f"{USER_A_ID}-ABCDEF123456.png",
        f"{USER_A_ID}-abc.png",
        "0.png",
        f"{USER_B_ID}0-{USER_A_ID}-abcdef123456.png",
        f"{USER_A_ID}_abcdef123456.png",
    ):
        assert client.get(f"/api/v1/media/avatars/{bad}", headers=ha).status_code == 404


def test_concurrent_uploads_interleaved_exit_never_delete_current_db_file(avatar_env: Any) -> None:
    """精确复现复核指出的时序：A 写库提交 → B 提交并退出 → A 最后退出，DB 目标仍可读。"""

    import asyncio

    from app.modules.profile.service import ProfileService

    client, repo, avatar_dir, _ = avatar_env
    del client
    service = ProfileService(repo)
    a_db_written = asyncio.Event()
    b_done = asyncio.Event()
    release_a = asyncio.Event()
    orig_update = repo.update_avatar

    async def gated_update(*, user_id: int, avatar_url: str) -> Any:
        rec = await orig_update(user_id=user_id, avatar_url=avatar_url)
        if avatar_url.endswith(".png"):
            a_db_written.set()
            await asyncio.wait_for(release_a.wait(), timeout=5)
        return rec

    repo.update_avatar = gated_update  # type: ignore[method-assign]

    async def run_both() -> None:
        task_a = asyncio.create_task(
            service.upload_avatar(
                actor_id=USER_A_ID,
                file_data=png_bytes(),
                key=str(uuid4()),
                request_path="/api/v1/profile/avatar",
            )
        )
        await asyncio.wait_for(a_db_written.wait(), timeout=5)
        task_b = asyncio.create_task(
            service.upload_avatar(
                actor_id=USER_A_ID,
                file_data=webp_bytes(),
                key=str(uuid4()),
                request_path="/api/v1/profile/avatar",
            )
        )
        await asyncio.wait_for(task_b, timeout=5)
        b_done.set()
        release_a.set()
        await asyncio.wait_for(task_a, timeout=5)

    try:
        asyncio.run(run_both())
    finally:
        repo.update_avatar = orig_update  # type: ignore[method-assign]

    assert b_done.is_set()
    final_url = asyncio.run(service.get_profile(actor_id=USER_A_ID)).avatar_url
    assert final_url == avatar_url(USER_A_ID, webp_bytes(), "webp")
    final_name = final_url.rsplit("/", 1)[-1]
    assert (avatar_dir / final_name).read_bytes() == webp_bytes()
    # A 退出后非当前引用文件已被清理，目录只保留数据库当前文件且无临时文件残留
    assert [p.name for p in avatar_dir.iterdir()] == [final_name]
    data, mime = asyncio.run(service.read_avatar(filename=final_name))
    assert data == webp_bytes() and mime == "image/webp"

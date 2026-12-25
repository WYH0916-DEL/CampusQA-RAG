"""API-021 头像上传真实 PostgreSQL 16 集成测试（campusqa_app 最小权限角色）。

覆盖：真实登录与 HTTP 链路更新 ``users.avatar_url``（不改 role）、``operation_keys``
24h 幂等回放不重写文件、异体 409 ``IDEMPOTENCY_CONFLICT``、换扩展名清理旧文件、
415 失败不预留幂等键不覆盖旧图、DB 写库失败回滚新文件且标记 failed 允许同键重试、
跨账号路径与数据隔离、媒体鉴权读取，以及测试结束种子/幂等键/审计/文件零残留。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from asyncpg.exceptions import InsufficientPrivilegeError
from campusqa_platform.auth import AuthStore
from campusqa_platform.db import DatabaseUnavailable, TestDatabaseSuite, normalize_database_url
from campusqa_platform.passwords import hash_password
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import get_settings
from app.main import create_app
from app.modules.profile.repository import PostgresProfileRepository

API = "/api/v1"
_PREFIX = "avatar_g4d_test_"


def _url_for(uid: int, data: bytes, ext: str) -> str:
    return f"{API}/media/avatars/{uid}-{sha256(data).hexdigest()[:12]}.{ext}"


def _make_image(fmt: str, color: tuple[int, int, int]) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, format=fmt)
    return buf.getvalue()


class AvatarPgContext:
    def __init__(
        self,
        *,
        client: TestClient,
        admin_conn: asyncpg.Connection,
        suite: TestDatabaseSuite,
        jia_id: int,
        yi_id: int,
        jia_name: str,
        yi_name: str,
        jia_pw: str,
        yi_pw: str,
        avatar_dir: Path,
    ) -> None:
        self.client = client
        self.conn = admin_conn
        self.suite = suite
        self.jia_id = jia_id
        self.yi_id = yi_id
        self.jia_name = jia_name
        self.yi_name = yi_name
        self.jia_pw = jia_pw
        self.yi_pw = yi_pw
        self.avatar_dir = avatar_dir

    def login(self, who: str) -> dict[str, str]:
        name, pw = (self.jia_name, self.jia_pw) if who == "jia" else (self.yi_name, self.yi_pw)
        resp = self.client.post(f"{API}/auth/login", json={"username": name, "password": pw})
        assert resp.status_code == 200, f"{who} login failed: {resp.text}"
        return {"Authorization": f"Bearer {resp.json()['accessToken']}"}


@pytest.fixture
async def pg_avatar(
    migrated_user_database: TestDatabaseSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AvatarPgContext]:
    import secrets

    suite = migrated_user_database
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    monkeypatch.setenv("FILE_ROOT", str(tmp_path))
    get_settings.cache_clear()

    conn = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    suffix = uuid4().hex[:8]
    jia_name = f"{_PREFIX}jia_{suffix}"
    yi_name = f"{_PREFIX}yi_{suffix}"
    jia_pw = f"pw-{uuid4().hex}"
    yi_pw = f"pw-{uuid4().hex}"
    user_ids: list[int] = []
    app = create_app()
    app.state.auth_store = AuthStore(suite.runtime_url)
    try:
        # 种子写在同一事务内：任何一步失败都会整体回滚，不留半截账号。
        async with conn.transaction():
            jia_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname, notify_enabled) "
                    "VALUES ($1, $2, 'user', 'undergraduate', '头像甲', true) RETURNING id",
                    jia_name,
                    hash_password(jia_pw),
                )
            )
            user_ids.append(jia_id)
            yi_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname, notify_enabled) "
                    "VALUES ($1, $2, 'user', 'graduate', '头像乙', true) RETURNING id",
                    yi_name,
                    hash_password(yi_pw),
                )
            )
            user_ids.append(yi_id)

        with TestClient(app) as client:
            ctx = AvatarPgContext(
                client=client,
                admin_conn=conn,
                suite=suite,
                jia_id=jia_id,
                yi_id=yi_id,
                jia_name=jia_name,
                yi_name=yi_name,
                jia_pw=jia_pw,
                yi_pw=yi_pw,
                avatar_dir=tmp_path / "avatars",
            )
            yield ctx
    finally:
        async with conn.transaction():
            for uid in user_ids:
                await conn.execute("DELETE FROM public.audit_logs WHERE actor_id = $1", uid)
                await conn.execute("DELETE FROM public.operation_keys WHERE actor_id = $1", uid)
                await conn.execute("DELETE FROM public.login_sessions WHERE user_id = $1", uid)
                await conn.execute("DELETE FROM public.users WHERE id = $1", uid)
            # 兜底按前缀再清一遍，确保异常中断也不留账号。
            await conn.execute("DELETE FROM public.users WHERE username LIKE $1", f"{_PREFIX}%")
            if (tmp_path / "avatars").exists():
                for file in (tmp_path / "avatars").iterdir():
                    if file.is_file():
                        file.unlink()
        residual_users = await conn.fetchval(
            "SELECT count(*) FROM public.users WHERE username LIKE $1", f"{_PREFIX}%"
        )
        residual_keys = (
            await conn.fetchval(
                "SELECT count(*) FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                user_ids,
            )
            if user_ids
            else 0
        )
        residual_avatar_rows = (
            await conn.fetchval(
                "SELECT count(*) FROM public.users "
                "WHERE id = ANY($1::bigint[]) AND avatar_url IS NOT NULL",
                user_ids,
            )
            if user_ids
            else 0
        )
        assert residual_users == 0 and residual_keys == 0 and residual_avatar_rows == 0
        leftover_files = (
            list((tmp_path / "avatars").iterdir()) if (tmp_path / "avatars").exists() else []
        )
        assert leftover_files == [], leftover_files
        await conn.close()
        get_settings.cache_clear()


async def test_pg_avatar_full_lifecycle_idempotency_and_minimal_privilege(
    pg_avatar: AvatarPgContext,
) -> None:
    ctx = pg_avatar
    h = ctx.login("jia")
    assert ctx.client.get(f"{API}/profile", headers=h).json()["avatarUrl"] is None

    # 缺幂等键 400，不建文件不预留键。
    r0 = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("a.png", _make_image("PNG", (1, 2, 3)), "image/png")},
        headers=h,
    )
    assert r0.status_code == 400

    png = _make_image("PNG", (10, 20, 30))
    key1 = str(uuid4())
    r1 = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("fake-name.gif", png, "image/gif")},
        headers={**h, "Idempotency-Key": key1},
    )
    url1 = _url_for(ctx.jia_id, png, "png")
    assert r1.status_code == 200 and r1.json() == {"avatarUrl": url1}
    assert r1.headers["cache-control"] == "no-store"
    assert (
        await ctx.conn.fetchval("SELECT avatar_url FROM public.users WHERE id=$1", ctx.jia_id)
        == url1
    )
    assert (
        await ctx.conn.fetchval("SELECT role FROM public.users WHERE id=$1", ctx.jia_id) == "user"
    )

    # 运行角色 campusqa_app 确为真实生效：可以改头像但绝不能改 role。
    app_conn = await asyncpg.connect(normalize_database_url(ctx.suite.runtime_url), timeout=10)
    try:
        with pytest.raises(InsufficientPrivilegeError):
            await app_conn.execute("UPDATE public.users SET role='admin' WHERE id=$1", ctx.jia_id)
    finally:
        await app_conn.close()

    # 媒体鉴权读取：无 token 401、有 token 200 且字节与上传原图完全一致。
    media_url = url1
    assert ctx.client.get(media_url).status_code == 401
    img_resp = ctx.client.get(media_url, headers=h)
    assert img_resp.status_code == 200 and img_resp.content == png

    # 同键同体回放：结果一致、文件 mtime_ns 不变（未重写文件）、结果审计仅 1 条。
    fpath = ctx.avatar_dir / url1.rsplit("/", 1)[-1]
    mtime_before = fpath.stat().st_mtime_ns
    r_replay = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("other-name.png", png, "image/png")},
        headers={**h, "Idempotency-Key": key1},
    )
    assert r_replay.status_code == 200 and r_replay.json() == r1.json()
    assert fpath.stat().st_mtime_ns == mtime_before
    assert (
        await ctx.conn.fetchval(
            "SELECT count(*) FROM public.audit_logs "
            "WHERE actor_id=$1 AND action='idempotency.result'",
            ctx.jia_id,
        )
        == 1
    )

    # 同键异体：409 冲突，DB 与文件仍保持原头像。
    key_conflict = r_conf = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("b.jpg", _make_image("JPEG", (200, 50, 10)), "image/jpeg")},
        headers={**h, "Idempotency-Key": key1},
    )
    _ = key_conflict
    assert r_conf.status_code == 409 and r_conf.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert (
        await ctx.conn.fetchval("SELECT avatar_url FROM public.users WHERE id=$1", ctx.jia_id)
        == url1
    )

    # 换 WebP 新键上传：旧 .png 文件被清理，旧 URL 404，新 URL 可读。
    webp = _make_image("WEBP", (50, 160, 80))
    key2 = str(uuid4())
    r2 = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("c.webp", webp, "image/webp")},
        headers={**h, "Idempotency-Key": key2},
    )
    url2 = _url_for(ctx.jia_id, webp, "webp")
    assert r2.status_code == 200 and r2.json() == {"avatarUrl": url2}
    assert not (ctx.avatar_dir / url1.rsplit("/", 1)[-1]).exists()
    assert ctx.client.get(media_url, headers=h).status_code == 404
    webp_resp = ctx.client.get(url2, headers=h)
    assert webp_resp.status_code == 200 and webp_resp.content == webp

    # 伪造魔数/损坏图：415，且因先校验后预留，不占用 operation_keys 记录，也不覆盖现有头像。
    key3 = str(uuid4())
    r_bad = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("bad.png", b"\x89PNG\r\n\x1a\n" + b"0" * 100, "image/png")},
        headers={**h, "Idempotency-Key": key3},
    )
    assert r_bad.status_code == 415 and r_bad.json()["code"] == "UNSUPPORTED_TYPE"
    assert (
        await ctx.conn.fetchval(
            "SELECT count(*) FROM public.operation_keys WHERE actor_id=$1 AND request_key=$2",
            ctx.jia_id,
            key3,
        )
        == 0
    )
    assert (
        await ctx.conn.fetchval("SELECT avatar_url FROM public.users WHERE id=$1", ctx.jia_id)
        == url2
    )


async def test_pg_avatar_db_failure_rolls_back_file_and_failed_key_can_retry(
    pg_avatar: AvatarPgContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = pg_avatar
    h = ctx.login("jia")
    png = _make_image("PNG", (11, 22, 33))
    r1 = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("a.png", png, "image/png")},
        headers={**h, "Idempotency-Key": str(uuid4())},
    )
    assert r1.status_code == 200

    # 写库抛 DatabaseUnavailable → 映射 503，恢复原 .png，operation_keys 记 failed。
    original_update = PostgresProfileRepository.update_avatar

    async def broken_update(self: PostgresProfileRepository, **kwargs: object):
        raise DatabaseUnavailable("forced db write failure")

    monkeypatch.setattr(PostgresProfileRepository, "update_avatar", broken_update)
    key_fail = str(uuid4())
    jpg = _make_image("JPEG", (220, 120, 40))
    r_fail = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("b.jpg", jpg, "image/jpeg")},
        headers={**h, "Idempotency-Key": key_fail},
    )
    assert r_fail.status_code == 503 and r_fail.json()["code"] == "UNAVAILABLE"
    png_name = _url_for(ctx.jia_id, png, "png").rsplit("/", 1)[-1]
    jpg_name = _url_for(ctx.jia_id, jpg, "jpg").rsplit("/", 1)[-1]
    assert (ctx.avatar_dir / png_name).read_bytes() == png
    assert not (ctx.avatar_dir / jpg_name).exists()
    assert (
        await ctx.conn.fetchval(
            "SELECT status FROM public.operation_keys WHERE actor_id=$1 AND request_key=$2",
            ctx.jia_id,
            key_fail,
        )
        == "failed"
    )

    # 恢复数据库后，同键同文件重试可成功（failed 预留允许重试）。
    monkeypatch.setattr(PostgresProfileRepository, "update_avatar", original_update)
    r_retry = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("b.jpg", jpg, "image/jpeg")},
        headers={**h, "Idempotency-Key": key_fail},
    )
    assert r_retry.status_code == 200
    assert r_retry.json() == {"avatarUrl": _url_for(ctx.jia_id, jpg, "jpg")}
    assert (
        await ctx.conn.fetchval(
            "SELECT status FROM public.operation_keys WHERE actor_id=$1 AND request_key=$2",
            ctx.jia_id,
            key_fail,
        )
        == "done"
    )


async def test_pg_avatar_two_account_isolation(pg_avatar: AvatarPgContext) -> None:
    ctx = pg_avatar
    ha = ctx.login("jia")
    hb = ctx.login("yi")

    pa = _make_image("PNG", (10, 10, 10))
    pb = _make_image("PNG", (240, 240, 240))
    ra = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("a.png", pa, "image/png")},
        headers={**ha, "Idempotency-Key": str(uuid4())},
    )
    rb = ctx.client.post(
        f"{API}/profile/avatar",
        files={"file": ("a.png", pb, "image/png")},
        headers={**hb, "Idempotency-Key": str(uuid4())},
    )
    assert ra.status_code == 200 and rb.status_code == 200
    assert ra.json()["avatarUrl"] != rb.json()["avatarUrl"]
    assert (ctx.avatar_dir / _url_for(ctx.jia_id, pa, "png").rsplit("/", 1)[-1]).read_bytes() == pa
    assert (ctx.avatar_dir / _url_for(ctx.yi_id, pb, "png").rsplit("/", 1)[-1]).read_bytes() == pb

    # 各自 GET /profile 只返回自己的 avatarUrl。
    prof_a = ctx.client.get(f"{API}/profile", headers=ha).json()
    prof_b = ctx.client.get(f"{API}/profile", headers=hb).json()
    assert prof_a["avatarUrl"] == _url_for(ctx.jia_id, pa, "png")
    assert prof_b["avatarUrl"] == _url_for(ctx.yi_id, pb, "png")

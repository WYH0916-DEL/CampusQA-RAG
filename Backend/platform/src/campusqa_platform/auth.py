"""共享账号和登录态存储。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from math import ceil
from uuid import UUID, uuid4

from asyncpg import Connection, Record

from .db import Database
from .passwords import verify_password

ACCESS_TOKEN_TTL_SECONDS = 8 * 60 * 60
_FAILURE_THRESHOLD = 5
_FAILURE_WINDOW = timedelta(minutes=5)
_LOCKOUT_SECONDS = 15 * 60


class InvalidCredentials(Exception):
    """账号或密码无效。"""


class LoginAttemptExpired(Exception):
    """本次登录尝试原先建立的会话已经失效。"""


class AccountLocked(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Account locked")
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class User:
    id: int
    username: str
    role: str
    nickname: str


@dataclass(frozen=True, slots=True)
class LoginResult:
    user: User
    jti: UUID
    issued_at: datetime
    expires_at: datetime


def _normalize_username(username: str) -> str | None:
    username = username.strip()
    if not username or len(username) > 64 or "\x00" in username:
        return None
    try:
        username.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return username


def _user_from_row(row: Record) -> User:
    return User(id=row["id"], username=row["username"], role=row["role"], nickname=row["nickname"])


def _require_unlocked(row: Record | None, now: datetime) -> None:
    locked_until = row["locked_until"] if row is not None else None
    if locked_until is not None and locked_until > now:
        raise AccountLocked(ceil((locked_until - now).total_seconds()))


def _next_failure(row: Record | None, now: datetime) -> tuple[list[datetime], datetime | None]:
    recent = [now]
    if row is not None and row["locked_until"] is None:
        cutoff = now - _FAILURE_WINDOW
        recent.extend(
            attempted_at for attempted_at in row["recent_failed_at"] if attempted_at > cutoff
        )
    recent.sort()
    if len(recent) >= _FAILURE_THRESHOLD:
        return recent[-_FAILURE_THRESHOLD:], now + timedelta(seconds=_LOCKOUT_SECONDS)
    return recent, None


async def _record_unknown_failure(
    connection: Connection, digest: bytes
) -> InvalidCredentials | AccountLocked:
    lock_id = int.from_bytes(digest[:8], byteorder="big", signed=True)
    # 同一摘要的首次插入和后续更新顺序执行。循环槽位仅在插入新摘要时推进。
    await connection.execute("SELECT pg_catalog.pg_advisory_xact_lock($1::bigint)", lock_id)
    row = await connection.fetchrow(
        """
        SELECT recent_failed_at, locked_until
        FROM public.login_attempt_buckets WHERE name_digest = $1 FOR UPDATE
        """,
        digest,
    )
    now = await connection.fetchval("SELECT clock_timestamp()")
    _require_unlocked(row, now)
    recent, locked_until = _next_failure(row, now)
    if row is None:
        await connection.execute(
            """
            INSERT INTO public.login_attempt_buckets
                (name_digest, failed_count, fail_since, locked_until, recent_failed_at)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (slot) DO UPDATE SET
                name_digest = EXCLUDED.name_digest, failed_count = EXCLUDED.failed_count,
                fail_since = EXCLUDED.fail_since, locked_until = EXCLUDED.locked_until,
                recent_failed_at = EXCLUDED.recent_failed_at
            """,
            digest,
            len(recent),
            recent[0],
            locked_until,
            recent,
        )
    else:
        await connection.execute(
            """
            UPDATE public.login_attempt_buckets SET
                failed_count = $2, fail_since = $3, locked_until = $4, recent_failed_at = $5
            WHERE name_digest = $1
            """,
            digest,
            len(recent),
            recent[0],
            locked_until,
            recent,
        )
    if locked_until is not None:
        return AccountLocked(_LOCKOUT_SECONDS)
    return InvalidCredentials()


class AuthStore:
    def __init__(self, database_url: str) -> None:
        self._database = Database(database_url)

    async def login(
        self, username: str, password: str, *, attempt_id: UUID | None = None
    ) -> LoginResult:
        login_name = _normalize_username(username)
        fallback_digest = None
        if login_name is None:
            fallback_name = username.strip().lower().encode("utf-8", errors="surrogatepass")
            fallback_digest = sha256(fallback_name).digest()
        async with self._database.connection() as connection:
            candidate = await connection.fetchrow(
                """
                WITH normalized AS (SELECT lower($1::text) AS login_name), lookup AS (
                    SELECT login_name,
                           COALESCE(sha256(convert_to(login_name, 'UTF8')), $2) AS digest
                    FROM normalized
                )
                SELECT lookup.login_name, lookup.digest, u.id, u.password_hash, u.enabled,
                       CASE WHEN u.id IS NULL THEN b.locked_until ELSE u.locked_until END
                           AS locked_until,
                       clock_timestamp() AS checked_at
                FROM lookup
                LEFT JOIN public.users AS u ON lower(u.username) = lookup.login_name
                LEFT JOIN public.login_attempt_buckets AS b ON b.name_digest = lookup.digest
                """,
                login_name,
                fallback_digest,
            )
            _require_unlocked(candidate, candidate["checked_at"])

        password_hash = candidate["password_hash"] if candidate["enabled"] else None
        verified = await verify_password(password, password_hash)

        # 校验之后锁行，使用当前账号状态和失败计数，同步并发登录及停用操作。
        async with self._database.connection() as connection, connection.transaction():
            row = await connection.fetchrow(
                """
                SELECT id, username, role, nickname, password_hash, enabled,
                       recent_failed_at, locked_until
                FROM public.users
                WHERE lower(username) = $1
                FOR UPDATE
                """,
                candidate["login_name"],
            )
            if row is None:
                failure = await _record_unknown_failure(connection, candidate["digest"])
            else:
                # 校验期间若凭据已变化，旧结果不应用于新账号状态或失败窗口。
                if (
                    row["id"] != candidate["id"]
                    or row["enabled"] != candidate["enabled"]
                    or row["password_hash"] != candidate["password_hash"]
                ):
                    raise InvalidCredentials()
                authenticated = verified and row["enabled"]
                result = await self._finish_login(connection, row, authenticated, attempt_id)
                if isinstance(result, LoginResult):
                    return result
                failure = result

        # 先提交失败计数，再把失败结果交给调用方。
        raise failure

    @staticmethod
    async def _finish_login(
        connection: Connection, row: Record, authenticated: bool, attempt_id: UUID | None
    ) -> LoginResult | InvalidCredentials | AccountLocked:
        now = await connection.fetchval("SELECT clock_timestamp()")
        _require_unlocked(row, now)
        user_id = row["id"]
        if not authenticated:
            recent, locked_until = _next_failure(row, now)
            await connection.execute(
                """
                UPDATE public.users SET
                    failed_count = $2, fail_since = $3, locked_until = $4, recent_failed_at = $5
                WHERE id = $1
                """,
                user_id,
                len(recent),
                recent[0],
                locked_until,
                recent,
            )
            if locked_until is not None:
                return AccountLocked(_LOCKOUT_SECONDS)
            return InvalidCredentials()

        request_digest = sha256(attempt_id.bytes).digest() if attempt_id is not None else None
        prior_session = None
        if request_digest is not None:
            prior_session = await connection.fetchrow(
                """
                SELECT jti, created_at, expires_at, revoked_at,
                       expires_at > clock_timestamp() AS active
                FROM public.login_sessions
                WHERE user_id = $1 AND login_request_digest = $2
                FOR UPDATE
                """,
                user_id,
                request_digest,
            )
            if prior_session is not None and (
                prior_session["revoked_at"] is not None or not prior_session["active"]
            ):
                raise LoginAttemptExpired()

        await connection.execute(
            """
            UPDATE public.users SET
                failed_count = 0, fail_since = NULL, locked_until = NULL, recent_failed_at = '{}'
            WHERE id = $1
            """,
            user_id,
        )
        if prior_session is not None:
            return LoginResult(
                _user_from_row(row),
                prior_session["jti"],
                prior_session["created_at"],
                prior_session["expires_at"],
            )

        issued_at = now.replace(microsecond=0)
        expires_at = issued_at + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS)
        jti = uuid4()
        await connection.execute(
            """
            INSERT INTO public.login_sessions
                (user_id, jti, created_at, expires_at, login_request_digest)
            VALUES ($1, $2, $3, $4, $5)
            """,
            user_id,
            jti,
            issued_at,
            expires_at,
            request_digest,
        )
        return LoginResult(_user_from_row(row), jti, issued_at, expires_at)

    async def resolve(self, user_id: int, jti: UUID) -> User | None:
        async with self._database.connection() as connection:
            row = await connection.fetchrow(
                """
                SELECT u.id, u.username, u.role, u.nickname
                FROM public.login_sessions AS s
                JOIN public.users AS u ON u.id = s.user_id
                WHERE u.id = $1 AND s.jti = $2 AND u.enabled
                  AND s.revoked_at IS NULL AND s.expires_at > clock_timestamp()
                """,
                user_id,
                jti,
            )
        return _user_from_row(row) if row is not None else None

    async def logout(self, user_id: int, jti: UUID) -> bool:
        async with self._database.connection() as connection:
            revoked = await connection.fetchval(
                """
                UPDATE public.login_sessions AS s
                SET revoked_at = GREATEST(clock_timestamp(), s.created_at)
                WHERE s.user_id = $1 AND s.jti = $2
                  AND s.revoked_at IS NULL AND s.expires_at > clock_timestamp()
                  AND EXISTS (SELECT 1 FROM public.users AS u WHERE u.id = s.user_id AND u.enabled)
                RETURNING true
                """,
                user_id,
                jti,
            )
        return revoked is True

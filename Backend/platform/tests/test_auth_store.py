from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe
from threading import Event
from uuid import uuid4

import asyncpg
import pytest

from campusqa_platform import auth, passwords
from campusqa_platform.auth import (
    ACCESS_TOKEN_TTL_SECONDS,
    AccountLocked,
    AuthStore,
    InvalidCredentials,
    LoginAttemptExpired,
)
from campusqa_platform.db import (
    DatabaseUnavailable,
    TestDatabaseSuite,
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
)
from campusqa_platform.passwords import PasswordCheckUnavailable, hash_password, verify_password


@dataclass(frozen=True, slots=True)
class AuthFixture:
    store: AuthStore
    database: asyncpg.Connection
    runtime_url: str = field(repr=False)
    identity: int
    username: str
    password: str
    unknown_names: tuple[str, ...]


def _load_auth_suite() -> TestDatabaseSuite:
    missing = missing_test_database_environments("auth")
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的认证测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    return load_test_database_suite("auth")


@asynccontextmanager
async def _auth_fixture() -> AsyncIterator[AuthFixture]:
    suite = _load_auth_suite()

    username = f"auth_test_{uuid4().hex}"
    unknown_names = (f"{username}_missing", username * 2, f"{username}\x00")
    password = token_urlsafe(24)
    database, _ = await connect_test_database("auth", role="migration")
    try:
        runtime_probe, _ = await connect_test_database("auth", role="runtime")
        await runtime_probe.close()
        identity = await database.fetchval(
            """
            INSERT INTO public.users (username, password_hash, role, nickname)
            VALUES ($1, $2, 'user', '认证测试') RETURNING id
            """,
            username,
            hash_password(password),
        )
        try:
            yield AuthFixture(
                AuthStore(suite.runtime_url),
                database,
                suite.runtime_url,
                identity,
                username,
                password,
                unknown_names,
            )
        finally:
            async with database.transaction():
                await database.execute(
                    "DELETE FROM public.login_attempt_buckets WHERE name_digest = ANY($1::bytea[])",
                    [sha256(name.encode("utf-8")).digest() for name in unknown_names],
                )
                await database.execute(
                    "DELETE FROM public.login_sessions WHERE user_id = $1", identity
                )
                await database.execute("DELETE FROM public.users WHERE id = $1", identity)
    finally:
        await database.close()


def test_seed_password_hash_uses_argon2id_and_random_salt() -> None:
    password = token_urlsafe(24)
    encoded = hash_password(password)
    assert encoded.startswith("$argon2id$")
    assert hash_password(password) != encoded
    assert asyncio.run(verify_password(password, encoded))
    assert not asyncio.run(verify_password(password, None))


def test_password_verification_rejects_over_budget_hash_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = token_urlsafe(24)
    encoded = hash_password(password).replace("m=65536", "m=1048576", 1)
    verified_hashes: list[str] = []
    verify = type(passwords._HASHER).verify

    def capture_verify(hasher, stored_hash: str, supplied_password: bytes) -> bool:
        verified_hashes.append(stored_hash)
        return verify(hasher, stored_hash, supplied_password)

    monkeypatch.setattr(type(passwords._HASHER), "verify", capture_verify)
    assert not asyncio.run(verify_password(password, encoded))
    assert verified_hashes == [passwords._DUMMY_HASH]


def test_cancelled_password_checks_keep_the_queue_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    release = Event()

    def wait_for_release(_password: str, _password_hash: str | None) -> bool:
        return release.wait(timeout=5)

    monkeypatch.setattr(passwords, "_check_password", wait_for_release)

    async def exercise() -> None:
        capacity = passwords._CHECK_WORKERS + passwords._CHECK_QUEUE_SIZE
        checks = [asyncio.create_task(verify_password("", None)) for _ in range(capacity)]
        try:
            await asyncio.sleep(0)
            checks[-1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await checks[-1]
            with pytest.raises(PasswordCheckUnavailable):
                await verify_password("", None)
        finally:
            release.set()
            await asyncio.gather(*checks, return_exceptions=True)

    asyncio.run(exercise())


@pytest.mark.parametrize("database_url", ["", " \t", "https://localhost/", "postgresql:///"])
def test_unconfigured_auth_store_fails_as_database_unavailable(database_url: str) -> None:
    store = AuthStore(database_url)
    with pytest.raises(DatabaseUnavailable):
        asyncio.run(store.resolve(1, uuid4()))


def test_concurrent_failures_and_failure_window_boundaries() -> None:
    async def exercise() -> None:
        async with _auth_fixture() as fixture:
            incorrect = fixture.password + "!"
            failures = await asyncio.gather(
                *(fixture.store.login(fixture.username, incorrect) for _ in range(5)),
                return_exceptions=True,
            )
            assert sum(isinstance(item, InvalidCredentials) for item in failures) == 4
            assert [item.retry_after for item in failures if isinstance(item, AccountLocked)] == [
                900
            ]
            with pytest.raises(AccountLocked) as locked:
                await fixture.store.login(fixture.username, fixture.password)
            assert 0 < locked.value.retry_after <= 900

            await fixture.database.execute(
                """
                UPDATE public.users SET locked_until = clock_timestamp() - interval '1 second'
                WHERE id = $1
                """,
                fixture.identity,
            )
            with pytest.raises(InvalidCredentials):
                await fixture.store.login(fixture.username, incorrect)
            failed_count = await fixture.database.fetchval(
                "SELECT failed_count FROM public.users WHERE id = $1", fixture.identity
            )
            assert failed_count == 1

            await fixture.database.execute(
                """
                UPDATE public.users SET failed_count = 4,
                    fail_since = clock_timestamp() - interval '5 minutes',
                    recent_failed_at = array_fill(
                        clock_timestamp() - interval '5 minutes', ARRAY[4]
                    )
                WHERE id = $1
                """,
                fixture.identity,
            )
            with pytest.raises(InvalidCredentials):
                await fixture.store.login(fixture.username, incorrect)
            failed_count = await fixture.database.fetchval(
                "SELECT failed_count FROM public.users WHERE id = $1", fixture.identity
            )
            assert failed_count == 1

            result = await fixture.store.login(f" {fixture.username.upper()} ", fixture.password)
            assert result.user.id == fixture.identity
            assert result.issued_at.utcoffset() == timedelta(0)
            assert result.expires_at - result.issued_at == timedelta(
                seconds=ACCESS_TOKEN_TTL_SECONDS
            )
            state = await fixture.database.fetchrow(
                "SELECT failed_count, fail_since, locked_until FROM public.users WHERE id = $1",
                fixture.identity,
            )
            assert tuple(state) == (0, None, None)

    asyncio.run(exercise())


@pytest.mark.parametrize("known_account", [True, False])
def test_lockout_uses_the_last_five_minutes_across_window_boundary(known_account: bool) -> None:
    async def exercise() -> None:
        async with _auth_fixture() as fixture:
            username = fixture.username if known_account else fixture.unknown_names[0]
            wrong_password = fixture.password + "!"
            with pytest.raises(InvalidCredentials):
                await fixture.store.login(username, wrong_password)

            attempts = """
                ARRAY[
                    clock_timestamp() - interval '301 seconds',
                    clock_timestamp() - interval '240 seconds',
                    clock_timestamp() - interval '180 seconds',
                    clock_timestamp() - interval '120 seconds'
                ]
            """
            if known_account:
                await fixture.database.execute(
                    f"""
                    UPDATE public.users SET failed_count = 4,
                        fail_since = clock_timestamp() - interval '301 seconds',
                        recent_failed_at = {attempts}
                    WHERE id = $1
                    """,
                    fixture.identity,
                )
            else:
                await fixture.database.execute(
                    f"""
                    UPDATE public.login_attempt_buckets SET failed_count = 4,
                        fail_since = clock_timestamp() - interval '301 seconds',
                        recent_failed_at = {attempts}
                    WHERE name_digest = $1
                    """,
                    sha256(username.encode()).digest(),
                )
            with pytest.raises(InvalidCredentials):
                await fixture.store.login(username, wrong_password)
            with pytest.raises(AccountLocked, match="Account locked") as locked:
                await fixture.store.login(username, wrong_password)
            assert locked.value.retry_after == 900

    asyncio.run(exercise())


def test_concurrent_login_retry_reuses_session_and_logout_prevents_reactivation() -> None:
    async def exercise() -> None:
        async with _auth_fixture() as fixture:
            shared_store = AuthStore(fixture.runtime_url)
            attempt_id = uuid4()
            first, second = await asyncio.gather(
                fixture.store.login(fixture.username, fixture.password, attempt_id=attempt_id),
                shared_store.login(
                    fixture.username.upper(), fixture.password, attempt_id=attempt_id
                ),
            )
            assert first == second
            session_count_sql = "SELECT count(*) FROM public.login_sessions WHERE user_id = $1"
            assert await fixture.database.fetchval(session_count_sql, fixture.identity) == 1
            assert await shared_store.resolve(fixture.identity, first.jti) == first.user

            with pytest.raises(InvalidCredentials):
                await shared_store.login(
                    fixture.username, fixture.password + "!", attempt_id=attempt_id
                )
            assert await fixture.store.logout(fixture.identity, first.jti)
            assert await shared_store.resolve(fixture.identity, first.jti) is None
            with pytest.raises(LoginAttemptExpired):
                await shared_store.login(fixture.username, fixture.password, attempt_id=attempt_id)
            independent = await fixture.store.login(fixture.username, fixture.password)
            assert independent.jti != first.jti
            assert await fixture.database.fetchval(session_count_sql, fixture.identity) == 2

    asyncio.run(exercise())


def test_password_rotation_during_verification_rejects_the_stale_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def exercise() -> None:
        verification_started = asyncio.Event()
        finish_verification = asyncio.Event()

        async def pause_verification(password: str, password_hash: str | None) -> bool:
            verification_started.set()
            await finish_verification.wait()
            return await verify_password(password, password_hash)

        async with _auth_fixture() as fixture:
            changed_hash = hash_password(token_urlsafe(24))
            monkeypatch.setattr(auth, "verify_password", pause_verification)
            pending = asyncio.create_task(fixture.store.login(fixture.username, fixture.password))
            try:
                async with asyncio.timeout(5):
                    await verification_started.wait()
                    await fixture.database.execute(
                        "UPDATE public.users SET password_hash = $2 WHERE id = $1",
                        fixture.identity,
                        changed_hash,
                    )
            finally:
                finish_verification.set()
                result = await asyncio.gather(pending, return_exceptions=True)

            assert isinstance(result[0], InvalidCredentials)
            failed_count = await fixture.database.fetchval(
                "SELECT failed_count FROM public.users WHERE id = $1", fixture.identity
            )
            assert failed_count == 0
            assert not await fixture.database.fetchval(
                "SELECT EXISTS (SELECT 1 FROM public.login_sessions WHERE user_id = $1)",
                fixture.identity,
            )

    asyncio.run(exercise())


def test_disabled_and_unknown_accounts_have_the_same_lockout() -> None:
    async def exercise() -> None:
        async with _auth_fixture() as fixture:
            await fixture.database.execute(
                "UPDATE public.users SET enabled = false WHERE id = $1", fixture.identity
            )
            unknown_name = fixture.unknown_names[0]
            for username in (fixture.username, unknown_name):
                attempts = [username, username.upper(), username, username.upper(), username]
                failures = await asyncio.gather(
                    *(fixture.store.login(name, fixture.password) for name in attempts),
                    return_exceptions=True,
                )
                assert sum(isinstance(item, InvalidCredentials) for item in failures) == 4
                locked = [item.retry_after for item in failures if isinstance(item, AccountLocked)]
                assert locked == [900]
                with pytest.raises(AccountLocked) as current:
                    await fixture.store.login(username.upper(), fixture.password)
                assert 0 < current.value.retry_after <= 900

            digest = sha256(unknown_name.encode("utf-8")).digest()
            await fixture.database.execute(
                """
                UPDATE public.login_attempt_buckets
                SET locked_until = clock_timestamp() - interval '1 second'
                WHERE name_digest = $1
                """,
                digest,
            )
            with pytest.raises(InvalidCredentials):
                await fixture.store.login(unknown_name, fixture.password)
            failed_count = await fixture.database.fetchval(
                "SELECT failed_count FROM public.login_attempt_buckets WHERE name_digest = $1",
                digest,
            )
            assert failed_count == 1

    asyncio.run(exercise())


def test_live_account_state_and_atomic_session_revocation() -> None:
    async def exercise() -> None:
        async with _auth_fixture() as fixture:
            store, database, identity = fixture.store, fixture.database, fixture.identity
            session = await store.login(fixture.username, fixture.password)
            assert await store.resolve(identity, session.jti) == session.user
            assert await store.resolve(identity + 1, session.jti) is None
            assert not await store.logout(identity + 1, session.jti)

            await database.execute(
                "UPDATE public.users SET nickname = '更新后的昵称' WHERE id = $1", identity
            )
            current = await store.resolve(identity, session.jti)
            assert current is not None and current.nickname == "更新后的昵称"

            outcomes = await asyncio.gather(
                store.logout(identity, session.jti), store.logout(identity, session.jti)
            )
            assert sorted(outcomes) == [False, True]
            assert await store.resolve(identity, session.jti) is None

            before_role_change = await store.login(fixture.username, fixture.password)
            await database.execute("UPDATE public.users SET role = 'admin' WHERE id = $1", identity)
            assert await store.resolve(identity, before_role_change.jti) is None
            active = await store.login(fixture.username, fixture.password)
            assert active.user.role == "admin"
            await database.execute(
                "UPDATE public.users SET enabled = false WHERE id = $1", identity
            )
            for username in (fixture.username, *fixture.unknown_names):
                with pytest.raises(InvalidCredentials):
                    await store.login(username, fixture.password)
            assert await store.resolve(identity, active.jti) is None
            await database.execute("UPDATE public.users SET enabled = true WHERE id = $1", identity)
            assert await store.resolve(identity, active.jti) is None

            expired = uuid4()
            await database.execute(
                """
                INSERT INTO public.login_sessions (user_id, jti, created_at, expires_at)
                VALUES ($1, $2, now() - interval '9 hours', now() - interval '1 hour')
                """,
                identity,
                expired,
            )
            assert await store.resolve(identity, expired) is None
            assert not await store.logout(identity, expired)

            active = await store.login(fixture.username, fixture.password)
            new_password = token_urlsafe(24)
            await database.execute(
                "UPDATE public.users SET password_hash = $2 WHERE id = $1",
                identity,
                hash_password(new_password),
            )
            assert await store.resolve(identity, active.jti) is None
            with pytest.raises(InvalidCredentials):
                await store.login(fixture.username, fixture.password)
            renewed = await store.login(fixture.username, new_password)
            assert await store.resolve(identity, renewed.jti) == renewed.user

    asyncio.run(exercise())

"""测试库安全护栏的纯单元测试，不连接真实 PostgreSQL。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from campusqa_platform import db
from campusqa_platform.db import (
    TEST_DATABASE_SUITES,
    TestDatabaseGuardError,
    TestDatabaseSuite,
    connect_test_database,
    ensure_current_database_matches,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
    validate_test_database_url,
)

_SECRET = "p@ss"


def _dsn(
    username: str = "campusqa_owner",
    *,
    password: str = _SECRET,
    host: str = "localhost",
    port: int = 5432,
    database: str = "campusqa_user_test",
    scheme: str = "postgresql",
) -> str:
    return f"{scheme}://{username}:{password}@{host}:{port}/{database}"


def _suite_env(
    suite: str = "user",
    *,
    database: str = "campusqa_user_test",
    migration_username: str = "campusqa_owner",
    runtime_username: str = "campusqa_app",
    host: str = "localhost",
    port: int = 5432,
    password: str = _SECRET,
) -> dict[str, str]:
    migration_env, runtime_env = TEST_DATABASE_SUITES[suite]
    return {
        migration_env: _dsn(
            migration_username,
            password=password,
            host=host,
            port=port,
            database=database,
        ),
        runtime_env: _dsn(
            runtime_username,
            password=password,
            host=host,
            port=port,
            database=database,
        ),
    }


def _fake_connection(*fetch_values: object) -> MagicMock:
    connection = MagicMock()
    connection.fetchval = AsyncMock(side_effect=list(fetch_values))
    connection.close = AsyncMock()
    return connection


def test_suite_environment_names_cover_the_four_isolated_databases() -> None:
    assert TEST_DATABASE_SUITES == {
        "user": ("A08_USER_DATABASE_URL", "A08_USER_RUNTIME_DATABASE_URL"),
        "ctr": ("A08_CTR_DATABASE_URL", "A08_CTR_RUNTIME_DATABASE_URL"),
        "migration": ("A08_MIG_DATABASE_URL", "A08_MIG_RUNTIME_DATABASE_URL"),
        "auth": (
            "CAMPUSQA_AUTH_TEST_DATABASE_URL",
            "CAMPUSQA_AUTH_TEST_APP_DATABASE_URL",
        ),
    }


@pytest.mark.parametrize(
    "database",
    ["test_campusqa", "test_a", "campusqa_test", "a_test", "test_campusqa_test"],
)
def test_test_prefix_and_suffix_database_names_are_accepted(database: str) -> None:
    target = validate_test_database_url(_dsn(database=database), environ={})

    assert target.database == database
    assert target.username == "campusqa_owner"
    assert target.identity == ("localhost", 5432, database)


def test_driver_scheme_loopback_ipv6_and_default_port_are_supported() -> None:
    async_target = validate_test_database_url(
        "postgresql+asyncpg://owner:pw@127.0.0.1/campusqa_test", environ={}
    )
    ipv6_target = validate_test_database_url(
        "postgresql://owner:pw@[::1]/campusqa_test", environ={}
    )

    assert async_target == db.TestDatabaseTarget(
        "test database URL", "owner", "127.0.0.1", 5432, "campusqa_test"
    )
    assert ipv6_target.host == "::1"
    assert ipv6_target.port == 5432


@pytest.mark.parametrize(
    "database", ["test_", "_test", "campusqa", "testing", "test-db", "test.db", "prod_test2"]
)
def test_non_conforming_database_names_are_rejected(database: str) -> None:
    with pytest.raises(TestDatabaseGuardError):
        validate_test_database_url(_dsn(database=database), environ={})


@pytest.mark.parametrize("factory_type", [AsyncMock, MagicMock])
def test_non_test_database_name_is_rejected_before_factory_call(factory_type: type) -> None:
    env = _suite_env(database="campusqa_prod")
    factory = factory_type()

    with pytest.raises(TestDatabaseGuardError):
        asyncio.run(
            connect_test_database(
                "user",
                role="migration",
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


@pytest.mark.parametrize("production_env_name", ["DATABASE_URL", "CAMPUSQA_MIGRATION_DATABASE_URL"])
def test_test_database_conflicting_with_production_target_is_rejected(
    production_env_name: str,
) -> None:
    env = _suite_env("user")
    env[production_env_name] = _dsn("prod_owner", database="campusqa_user_test")
    factory = AsyncMock()

    with pytest.raises(TestDatabaseGuardError):
        validate_test_database_url(
            env["A08_USER_DATABASE_URL"],
            environment_name="A08_USER_DATABASE_URL",
            environ=env,
        )
    with pytest.raises(TestDatabaseGuardError):
        load_test_database_suite("user", environ=env)
    with pytest.raises(TestDatabaseGuardError):
        asyncio.run(
            connect_test_database(
                "user",
                role="migration",
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


def test_production_conflict_normalizes_host_case_and_port() -> None:
    env = _suite_env("user")
    env["DATABASE_URL"] = _dsn(
        "prod_owner", host="LOCALHOST.", port=5432, database="campusqa_user_test"
    )

    with pytest.raises(TestDatabaseGuardError):
        load_test_database_suite("user", environ=env)


def test_two_suites_sharing_one_database_target_are_rejected() -> None:
    env = {
        **_suite_env("user", database="shared_campusqa_test"),
        **_suite_env("ctr", database="shared_campusqa_test"),
    }
    factory = AsyncMock()

    with pytest.raises(TestDatabaseGuardError, match="多套测试库"):
        load_test_database_suite("user", environ=env)
    with pytest.raises(TestDatabaseGuardError, match="多套测试库"):
        asyncio.run(
            connect_test_database(
                "user",
                role="migration",
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


def test_two_suites_with_distinct_database_targets_are_accepted() -> None:
    env = {
        **_suite_env("user", database="campusqa_user_test"),
        **_suite_env("ctr", database="campusqa_ctr_test"),
    }

    assert load_test_database_suite("user", environ=env).target.database == "campusqa_user_test"
    assert load_test_database_suite("ctr", environ=env).target.database == "campusqa_ctr_test"


def test_two_suites_sharing_a_database_name_on_different_ports_are_rejected() -> None:
    env = {
        **_suite_env("user", database="shared_campusqa_test", port=55432),
        **_suite_env("ctr", database="shared_campusqa_test", port=55433),
    }

    with pytest.raises(TestDatabaseGuardError, match="多套测试库"):
        load_test_database_suite("user", environ=env)


def test_remote_database_is_rejected_by_default() -> None:
    url = _dsn("remote_owner", host="db.example.com", database="campusqa_remote_test")
    factory = AsyncMock()

    with pytest.raises(TestDatabaseGuardError, match="白名单"):
        validate_test_database_url(url, environ={})
    env = _suite_env("user", database="campusqa_remote_test", host="db.example.com")
    with pytest.raises(TestDatabaseGuardError, match="白名单"):
        asyncio.run(
            connect_test_database(
                "user",
                role="migration",
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


def test_explicit_remote_allowlist_accepts_only_the_named_host() -> None:
    url = _dsn("remote_owner", host="db.example.com", database="campusqa_remote_test")

    target = validate_test_database_url(
        url, environ={"CAMPUSQA_TEST_DB_ALLOWED_HOSTS": "DB.Example.com."}
    )
    port_target = validate_test_database_url(
        url, environ={"CAMPUSQA_TEST_DB_ALLOWED_HOSTS": "db.example.com:5432"}
    )
    assert target.host == "db.example.com"
    assert port_target.port == 5432
    with pytest.raises(TestDatabaseGuardError, match="白名单"):
        validate_test_database_url(
            url, environ={"CAMPUSQA_TEST_DB_ALLOWED_HOSTS": "db.example.com:5433"}
        )


@pytest.mark.parametrize(
    "allowlist", ["*", "*.example.com", "db.example.com,*", "db.example.com:5432 *"]
)
def test_any_wildcard_in_remote_allowlist_is_rejected(allowlist: str) -> None:
    remote_url = _dsn("remote_owner", host="db.example.com", database="campusqa_remote_test")
    loopback_url = _dsn("local_owner", database="campusqa_local_test")

    with pytest.raises(TestDatabaseGuardError, match="通配符"):
        validate_test_database_url(
            remote_url, environ={"CAMPUSQA_TEST_DB_ALLOWED_HOSTS": allowlist}
        )
    with pytest.raises(TestDatabaseGuardError, match="通配符"):
        validate_test_database_url(
            loopback_url, environ={"CAMPUSQA_TEST_DB_ALLOWED_HOSTS": allowlist}
        )


def test_runtime_role_must_be_campusqa_app() -> None:
    env = _suite_env("user", runtime_username="campusqa_other_app")
    factory = AsyncMock()

    with pytest.raises(TestDatabaseGuardError, match="campusqa_app"):
        load_test_database_suite("user", environ=env)
    with pytest.raises(TestDatabaseGuardError, match="campusqa_app"):
        asyncio.run(
            connect_test_database(
                "user",
                role="runtime",
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


def test_migration_role_must_not_be_the_runtime_role() -> None:
    env = _suite_env("user", migration_username="campusqa_app")
    factory = AsyncMock()

    with pytest.raises(TestDatabaseGuardError, match="不得使用业务运行角色"):
        load_test_database_suite("user", environ=env)
    with pytest.raises(TestDatabaseGuardError, match="不得使用业务运行角色"):
        asyncio.run(
            connect_test_database(
                "user",
                role="migration",
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


def test_migration_and_runtime_targets_must_identify_the_same_database() -> None:
    env = _suite_env("user", database="campusqa_user_a_test")
    runtime_env = TEST_DATABASE_SUITES["user"][1]
    env[runtime_env] = _dsn("campusqa_app", database="campusqa_user_b_test")
    factory = AsyncMock()

    with pytest.raises(TestDatabaseGuardError, match="同一测试库"):
        load_test_database_suite("user", environ=env)
    with pytest.raises(TestDatabaseGuardError, match="同一测试库"):
        asyncio.run(
            connect_test_database(
                "user",
                role="migration",
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


@pytest.mark.parametrize("suite_name", list(TEST_DATABASE_SUITES))
def test_incomplete_suite_reports_missing_values_for_require_decision(suite_name: str) -> None:
    migration_env, runtime_env = TEST_DATABASE_SUITES[suite_name]
    env = {migration_env: _dsn("campusqa_owner", database="campusqa_shared_test")}

    assert missing_test_database_environments(suite_name, environ=env) == (runtime_env,)
    assert missing_test_database_environments(suite_name, environ={}) == (
        migration_env,
        runtime_env,
    )
    with pytest.raises(TestDatabaseGuardError, match="缺少"):
        load_test_database_suite(suite_name, environ=env)
    env["CAMPUSQA_REQUIRE_DB_TESTS"] = "1"
    assert is_db_tests_required(environ=env) is True


def test_unknown_suite_is_rejected() -> None:
    with pytest.raises(TestDatabaseGuardError, match="未知测试库套件"):
        load_test_database_suite("unknown", environ={})
    with pytest.raises(TestDatabaseGuardError, match="未知测试库套件"):
        missing_test_database_environments("unknown", environ={})


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), (" 1 ", True), ("0", False), ("true", False), ("", False), ("01", False)],
)
def test_is_db_tests_required_reads_strict_one_flag(value: str, expected: bool) -> None:
    assert is_db_tests_required({"CAMPUSQA_REQUIRE_DB_TESTS": value}) is expected
    assert is_db_tests_required({}) is False


def test_suite_and_target_repr_do_not_expose_passwords() -> None:
    env = _suite_env("user")

    suite = load_test_database_suite("user", environ=env)

    assert isinstance(suite, TestDatabaseSuite)
    assert _SECRET not in repr(suite)
    assert _SECRET not in repr(suite.target)
    assert _SECRET not in repr(suite.migration_target)
    assert suite.target.username == "campusqa_app"
    assert suite.migration_target.username == "campusqa_owner"


def test_guard_errors_do_not_expose_passwords() -> None:
    env = _suite_env("user")
    env["DATABASE_URL"] = _dsn("prod_owner", database="campusqa_user_test")

    with pytest.raises(TestDatabaseGuardError) as exc_info:
        load_test_database_suite("user", environ=env)

    assert _SECRET not in str(exc_info.value)
    assert _SECRET not in repr(exc_info.value)


def test_connect_migration_verifies_database_and_migration_username() -> None:
    env = _suite_env("user")
    connection = _fake_connection("campusqa_user_test", "campusqa_owner")
    factory = AsyncMock(return_value=connection)

    connected, suite = asyncio.run(
        connect_test_database(
            "user",
            role="migration",
            environ=env,
            connection_factory=factory,
        )
    )

    assert connected is connection
    assert suite.migration_target.username == "campusqa_owner"
    assert suite.target.username == "campusqa_app"
    factory.assert_awaited_once_with(
        _dsn("campusqa_owner", scheme="postgresql"),
        timeout=db._CONNECT_TIMEOUT,
        command_timeout=db._COMMAND_TIMEOUT,
    )
    assert [call.args[0] for call in connection.fetchval.await_args_list] == [
        "SELECT current_database()",
        "SELECT current_user",
    ]
    connection.close.assert_not_awaited()


def test_connect_runtime_verifies_database_and_campusqa_app_username() -> None:
    env = _suite_env("ctr", database="campusqa_ctr_test")
    connection = _fake_connection("campusqa_ctr_test", "campusqa_app")
    factory = AsyncMock(return_value=connection)

    connected, suite = asyncio.run(
        connect_test_database(
            "ctr",
            role="runtime",
            environ=env,
            connection_factory=factory,
        )
    )

    assert connected is connection
    assert suite.name == "ctr"
    factory.assert_awaited_once_with(
        _dsn("campusqa_app", database="campusqa_ctr_test", scheme="postgresql"),
        timeout=db._CONNECT_TIMEOUT,
        command_timeout=db._COMMAND_TIMEOUT,
    )
    connection.close.assert_not_awaited()


@pytest.mark.parametrize(
    ("role", "actual_database", "actual_user"),
    [
        ("migration", "campusqa_other_test", "campusqa_owner"),
        ("migration", "campusqa_user_test", "campusqa_app"),
        ("runtime", "campusqa_other_test", "campusqa_app"),
        ("runtime", "campusqa_user_test", "campusqa_owner"),
    ],
)
def test_connect_identity_mismatch_closes_connection_and_raises(
    role: str, actual_database: str, actual_user: str
) -> None:
    env = _suite_env("user")
    connection = _fake_connection(actual_database, actual_user)
    factory = AsyncMock(return_value=connection)

    with pytest.raises(TestDatabaseGuardError):
        asyncio.run(
            connect_test_database(
                "user",
                role=role,
                environ=env,
                connection_factory=factory,
            )
        )

    factory.assert_awaited_once()
    connection.close.assert_awaited_once()
    expected_calls = 1 if actual_database != "campusqa_user_test" else 2
    assert connection.fetchval.await_count == expected_calls


def test_connect_does_not_mask_guard_error_when_close_fails() -> None:
    env = _suite_env("user")
    connection = _fake_connection("campusqa_other_test", "campusqa_owner")
    connection.close = AsyncMock(side_effect=RuntimeError("close failed"))
    factory = AsyncMock(return_value=connection)

    with pytest.raises(TestDatabaseGuardError):
        asyncio.run(
            connect_test_database(
                "user",
                role="migration",
                environ=env,
                connection_factory=factory,
            )
        )

    connection.close.assert_awaited_once()


def test_connect_rejects_unknown_role_before_factory_call() -> None:
    env = _suite_env("user")
    factory = AsyncMock()

    with pytest.raises(TestDatabaseGuardError, match="角色"):
        asyncio.run(
            connect_test_database(
                "user",
                role="owner",  # type: ignore[arg-type]
                environ=env,
                connection_factory=factory,
            )
        )

    assert factory.call_count == 0


def test_ensure_current_database_matches_accepts_only_exact_name() -> None:
    target = validate_test_database_url(_dsn(database="campusqa_user_test"), environ={})

    ensure_current_database_matches("campusqa_user_test", target)
    with pytest.raises(TestDatabaseGuardError):
        ensure_current_database_matches("campusqa_user_test_2", target)
    with pytest.raises(TestDatabaseGuardError):
        ensure_current_database_matches(None, target)


def test_verify_current_database_sync_validates_before_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect = AsyncMock()
    monkeypatch.setattr(db.asyncpg, "connect", connect)

    with pytest.raises(TestDatabaseGuardError):
        db.verify_current_database_sync(
            _dsn(database="campusqa_prod"),
            environ={},
        )

    assert connect.call_count == 0


def test_verify_current_database_sync_checks_actual_database_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _fake_connection("campusqa_other_test", "campusqa_owner")
    connect = AsyncMock(return_value=connection)
    monkeypatch.setattr(db.asyncpg, "connect", connect)

    with pytest.raises(TestDatabaseGuardError):
        db.verify_current_database_sync(
            _dsn("campusqa_owner", database="campusqa_user_test"),
            environ={},
        )

    connect.assert_awaited_once()
    connection.close.assert_awaited_once()


def test_verify_current_database_sync_success_checks_username(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _fake_connection("campusqa_user_test", "campusqa_owner")
    connect = AsyncMock(return_value=connection)
    monkeypatch.setattr(db.asyncpg, "connect", connect)

    target = db.verify_current_database_sync(
        _dsn("campusqa_owner", database="campusqa_user_test"),
        environ={},
    )

    assert target.database == "campusqa_user_test"
    assert target.username == "campusqa_owner"
    assert [call.args[0] for call in connection.fetchval.await_args_list] == [
        "SELECT current_database()",
        "SELECT current_user",
    ]
    connection.close.assert_awaited_once()


def test_mock_factory_is_not_called_for_any_pure_validation_failure() -> None:
    cases = [
        ("user", {"A08_USER_DATABASE_URL": _dsn(database="prod_db")}),
        (
            "user",
            {
                **{
                    name: _dsn(database="campusqa_user_test")
                    for name in TEST_DATABASE_SUITES["user"]
                },
                "DATABASE_URL": _dsn(database="campusqa_user_test"),
            },
        ),
        (
            "user",
            {
                **_suite_env("user", database="campusqa_shared_test"),
                **_suite_env("ctr", database="campusqa_shared_test"),
            },
        ),
    ]
    for suite_name, env in cases:
        factory = Mock()
        with pytest.raises(TestDatabaseGuardError):
            asyncio.run(
                connect_test_database(
                    suite_name,
                    role="migration",
                    environ=env,
                    connection_factory=factory,
                )
            )
        assert factory.call_count == 0

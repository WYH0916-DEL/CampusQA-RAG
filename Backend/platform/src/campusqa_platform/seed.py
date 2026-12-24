"""按业务键幂等写入 G1 演示账号与分类字典。"""

import argparse
import asyncio
import os
import sys

import asyncpg

from campusqa_platform.db import normalize_database_url
from campusqa_platform.passwords import hash_password
from campusqa_platform.questions import normalize_question_key

MIGRATION_URL_ENV = "CAMPUSQA_MIGRATION_DATABASE_URL"
ACCOUNTS = (
    ("demo01", "user", "undergraduate", "青禾", "CAMPUSQA_SEED_DEMO01_PASSWORD"),
    ("demo02", "user", "graduate", "知远", "CAMPUSQA_SEED_DEMO02_PASSWORD"),
    ("admin", "admin", "unset", "演示管理员", "CAMPUSQA_SEED_ADMIN_PASSWORD"),
)
DEPARTMENTS = ("教务部（招生办公室）", "学生工作部", "总务后勤部", "图书馆")
TOPICS = ("教务", "学工", "后勤", "图书", "就业", "其他")
STANDARD_QUESTIONS = (
    ("教务", "如何办理缓考？"),
    ("教务", "如何申请转专业？"),
    ("教务", "如何查询课程成绩？"),
    ("教务", "课程免修需要什么条件？"),
    ("学工", "国家励志奖学金的申请条件是什么？"),
    ("学工", "学生请假手续如何办理？"),
    ("学工", "宿舍调换如何申请？"),
    ("后勤", "校园卡丢失后如何挂失和补办？"),
    ("图书", "图书馆借书需要什么证件？"),
    ("就业", "毕业生就业协议书如何办理？"),
    ("就业", "校园招聘会信息在哪里查看？"),
    ("其他", "校园网账号忘记密码怎么办？"),
)


async def _seed(database_url: str, passwords: tuple[str, ...]) -> None:
    dsn = normalize_database_url(database_url)
    if not dsn.startswith(("postgresql://", "postgres://")):
        raise ValueError("需要 PostgreSQL 连接地址")
    accounts = [
        (username, hash_password(password), role, identity, nickname)
        for (username, role, identity, nickname, _), password in zip(
            ACCOUNTS, passwords, strict=True
        )
    ]
    connection = await asyncpg.connect(dsn, timeout=10)
    try:
        async with connection.transaction(isolation="read_committed"):
            if await connection.fetchval(
                "SELECT current_user = 'campusqa_app' OR session_user = 'campusqa_app'"
            ):
                raise PermissionError("运行角色不能初始化数据库")
            await connection.execute(
                "SELECT pg_catalog.pg_advisory_xact_lock("
                "pg_catalog.hashtext('campusqa'), pg_catalog.hashtext('alembic'))"
            )
            await connection.executemany(
                """
                INSERT INTO public.users (username, password_hash, role, identity_type, nickname)
                SELECT $1::text, $2::text, $3::text, $4::text, $5::text
                WHERE NOT EXISTS (
                    SELECT 1 FROM public.users WHERE lower(username) = lower($1::text)
                )
                ON CONFLICT (lower(username)) DO NOTHING
                """,
                accounts,
            )
            await connection.executemany(
                """
                INSERT INTO public.departments (name, sort_order)
                SELECT $1::text, $2::integer
                WHERE NOT EXISTS (SELECT 1 FROM public.departments WHERE name = $1::text)
                ON CONFLICT (name) DO NOTHING
                """,
                ((name, position) for position, name in enumerate(DEPARTMENTS, start=1)),
            )
            await connection.executemany(
                """
                INSERT INTO public.topics (name, sort_order)
                SELECT $1::text, $2::integer
                WHERE NOT EXISTS (SELECT 1 FROM public.topics WHERE name = $1::text)
                ON CONFLICT (name) DO NOTHING
                """,
                ((name, position) for position, name in enumerate(TOPICS, start=1)),
            )
            await connection.executemany(
                """
                INSERT INTO public.standard_questions (
                    topic_id, question, normalized_key, enabled, sort_order, reviewed_by
                )
                SELECT t.id, $2::text, $3::text, true, $4::integer, u.id
                FROM public.topics AS t
                JOIN public.users AS u ON lower(u.username) = 'admin' AND u.role = 'admin'
                WHERE t.name = $1::text AND t.enabled = true
                ON CONFLICT (normalized_key) DO NOTHING
                """,
                (
                    (topic, question, normalize_question_key(question), position)
                    for position, (topic, question) in enumerate(STANDARD_QUESTIONS, start=1)
                ),
            )
    finally:
        await connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    password_env = tuple(account[4] for account in ACCOUNTS)
    required_env = (MIGRATION_URL_ENV, *password_env)
    missing = [name for name in required_env if not os.getenv(name, "").strip()]
    if missing:
        parser.error(f"请设置以下环境变量：{', '.join(missing)}")

    passwords = tuple(os.environ[name] for name in password_env)
    if len(set(passwords)) != len(ACCOUNTS):
        parser.error("请为每个演示账号设置互不相同的密码。")

    try:
        asyncio.run(_seed(os.environ[MIGRATION_URL_ENV].strip(), passwords))
    except asyncpg.UndefinedTableError:
        print("请先执行 Alembic 迁移，再运行 campusqa-seed。", file=sys.stderr)
        return 1
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError) as error:
        print(f"CampusQA 数据库初始化失败（{type(error).__name__}）。", file=sys.stderr)
        return 1
    print("CampusQA 演示账号与分类字典已初始化。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

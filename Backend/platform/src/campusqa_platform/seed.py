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
DEMO_ACCOUNTS = tuple(account for account in ACCOUNTS if account[0] != "demo02")
DEPARTMENTS = (
    "教务部（招生办公室）",
    "学生工作部",
    "总务后勤部",
    "图书馆",
    "研究生院",
    "国际交流处",
    "财务处",
    "学校办公室",
)
TOPICS = ("教务", "学工", "后勤", "图书", "就业", "其他")
STANDARD_QUESTIONS = (
    ("教务", "东莞理工学院2024-2025学年本科教学质量报告在哪里查看？"),
    ("教务", "2024年三二分段专升本转段招生专业目录在哪里查看？"),
    ("教务", "2024年三二分段招生专业考试科目有哪些？"),
    ("教务", "2024年三二分段专升本转段招生体格检查表在哪里下载？"),
    ("教务", "2024年三二分段专升本转段招生免予专业能力考核需要什么审核表？"),
    ("教务", "2024年普通专升本自命题考试考生如何报名缴费？"),
    ("学工", "东莞理工学院学生社区入住申请表在哪里下载？"),
    ("学工", "东莞理工学院学生社区学生调宿申请表怎么填写？"),
    ("学工", "东莞理工学院学生社区学生退宿申请表在哪里下载？"),
    ("后勤", "东莞理工学院国有资产验收管理办法适用于哪些验收范围？"),
    ("后勤", "东莞理工学院大型仪器设备使用效益考核实施细则有哪些要求？"),
    ("后勤", "东莞理工学院大型仪器设备开放共享收费分配管理如何规定？"),
)


def select_accounts(*, demo_only: bool) -> tuple[tuple[str, str, str, str, str], ...]:
    """默认保留全部开发账号；演示部署使用 --demo 只初始化 demo01 与 admin。"""

    return DEMO_ACCOUNTS if demo_only else ACCOUNTS


async def _seed(
    database_url: str,
    passwords: tuple[str, ...],
    accounts: tuple[tuple[str, str, str, str, str], ...] = ACCOUNTS,
) -> None:
    dsn = normalize_database_url(database_url)
    if not dsn.startswith(("postgresql://", "postgres://")):
        raise ValueError("需要 PostgreSQL 连接地址")
    prepared_accounts = [
        (username, hash_password(password), role, identity, nickname)
        for (username, role, identity, nickname, _), password in zip(
            accounts, passwords, strict=True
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
                prepared_accounts,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="只初始化演示账号 demo01 与 admin（不创建 demo02）",
    )
    args = parser.parse_args(argv)
    accounts = select_accounts(demo_only=args.demo)
    password_env = tuple(account[4] for account in accounts)
    required_env = (MIGRATION_URL_ENV, *password_env)
    missing = [name for name in required_env if not os.getenv(name, "").strip()]
    if missing:
        parser.error(f"请设置以下环境变量：{', '.join(missing)}")

    passwords = tuple(os.environ[name] for name in password_env)
    if len(set(passwords)) != len(accounts):
        parser.error("请为每个演示账号设置互不相同的密码。")

    try:
        asyncio.run(_seed(os.environ[MIGRATION_URL_ENV].strip(), passwords, accounts))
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

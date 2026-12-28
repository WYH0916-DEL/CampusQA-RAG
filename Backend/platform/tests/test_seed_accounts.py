from campusqa_platform.seed import ACCOUNTS, DEMO_ACCOUNTS, DEPARTMENTS, select_accounts


def test_default_seed_keeps_all_three_accounts() -> None:
    accounts = select_accounts(demo_only=False)
    assert accounts == ACCOUNTS
    assert {account[0] for account in accounts} == {"demo01", "demo02", "admin"}


def test_demo_seed_contains_only_demo01_and_admin() -> None:
    accounts = select_accounts(demo_only=True)
    assert accounts == DEMO_ACCOUNTS
    assert [(account[0], account[1]) for account in accounts] == [
        ("demo01", "user"),
        ("admin", "admin"),
    ]


def test_departments_seed_expands_open_dictionary_in_order() -> None:
    assert DEPARTMENTS == (
        "教务部（招生办公室）",
        "学生工作部",
        "总务后勤部",
        "图书馆",
        "研究生院",
        "国际交流处",
        "财务处",
        "学校办公室",
    )

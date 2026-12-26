from campusqa_platform.seed import ACCOUNTS, DEMO_ACCOUNTS, select_accounts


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

"""以唯一数据源（docs/Api/api-todo.csv）为准同步生成接口脚手架。

修改接口清单后，请在仓库根目录执行：

    python Backend/scripts/generate_contracts.py
"""

from __future__ import annotations

import csv
import pprint
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
CSV_PATH = ROOT / "docs" / "Api" / "api-todo.csv"
USER_REGISTRY = ROOT / "Backend" / "user-client" / "app" / "api" / "registry.py"
ADMIN_REGISTRY = ROOT / "Backend" / "ctr-client" / "app" / "api" / "registry.py"
FRONTEND_REGISTRY = ROOT / "Frontend" / "src" / "api" / "generated" / "endpoints.ts"

COLUMN_MAP = {
    "接口ID": "id",
    "模块分组": "group",
    "方法": "method",
    "路径": "path",
    "用途": "purpose",
    "关联需求": "requirements",
    "优先级": "priority",
    "计划阶段": "stage",
    "负责人": "owner",
    "实现状态": "status",
    "契约备注": "notes",
}


def load_rows() -> list[dict[str, str]]:
    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = [dict(row) for row in reader]

    if not rows:
        raise SystemExit("API register is empty.")
    missing = [key for key in COLUMN_MAP if key not in rows[0]]
    if missing:
        raise SystemExit(f"Missing CSV columns: {', '.join(missing)}")

    result = [
        {target: (row.get(source) or "").strip() for source, target in COLUMN_MAP.items()}
        for row in rows
    ]
    ids = [row["id"] for row in result]
    if len(ids) != len(set(ids)):
        raise SystemExit("Duplicate API IDs found in the register.")
    return result


def is_admin(row: dict[str, str]) -> bool:
    return row["path"] == "/admin" or row["path"].startswith("/admin/")


def write_python_registry(path: Path, rows: list[dict[str, str]], title: str) -> None:
    body = pprint.pformat(tuple(rows), width=110, sort_dicts=False)
    content = f'''"""由 Backend/scripts/generate_contracts.py 自动生成，请勿手工编辑。

来源：docs/Api/api-todo.csv（{title}，共 {len(rows)} 个接口）。
"""

from __future__ import annotations

from typing import TypedDict


class Endpoint(TypedDict):
    id: str
    group: str
    method: str
    path: str
    purpose: str
    requirements: str
    priority: str
    stage: str
    owner: str
    status: str
    notes: str


ENDPOINTS: tuple[Endpoint, ...] = {body}
'''
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def write_frontend_registry(rows: list[dict[str, str]]) -> None:
    data: list[dict[str, Any]] = []
    for row in rows:
        data.append(row)

    lines = [
        "// 由 Backend/scripts/generate_contracts.py 自动生成，请勿手工编辑。",
        "// 数据来源：docs/Api/api-todo.csv；接口状态请统一通过该生成器同步。",
        "",
        "export interface ApiEndpointContract {",
        "  readonly id: string",
        "  readonly group: string",
        "  readonly method: string",
        "  readonly path: string",
        "  readonly purpose: string",
        "  readonly requirements: string",
        "  readonly priority: string",
        "  readonly stage: string",
        "  readonly owner: string",
        "  readonly status: string",
        "  readonly notes: string",
        "}",
        "",
        f"export const API_ENDPOINTS = {__import__('json').dumps(data, ensure_ascii=False, indent=2)} as const satisfies readonly ApiEndpointContract[]",
        "",
        "export type ApiId = (typeof API_ENDPOINTS)[number]['id']",
        "",
        "/** 按稳定的接口 ID 查找契约记录。 */",
        "export function findApi(id: string): ApiEndpointContract | undefined {",
        "  return API_ENDPOINTS.find((item) => item.id === id)",
        "}",
        "",
        "/** 返回路径属于指定页面前缀的全部接口契约。 */",
        "export function findApisByPrefix(prefix: string): ApiEndpointContract[] {",
        "  return API_ENDPOINTS.filter((item) => item.path.startsWith(prefix))",
        "}",
        "",
    ]
    FRONTEND_REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    FRONTEND_REGISTRY.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main() -> None:
    rows = load_rows()
    user_rows = [row for row in rows if not is_admin(row)]
    admin_rows = [row for row in rows if is_admin(row)]

    if len(user_rows) != 31 or len(admin_rows) != 53:
        raise SystemExit(
            f"Unexpected split: user={len(user_rows)}, admin={len(admin_rows)}; expected 31/53."
        )

    write_python_registry(USER_REGISTRY, user_rows, "用户端 user-client")
    write_python_registry(ADMIN_REGISTRY, admin_rows, "管理端 ctr-client")
    write_frontend_registry(rows)
    print(f"Generated {len(user_rows)} user + {len(admin_rows)} admin = {len(rows)} endpoints.")


if __name__ == "__main__":
    main()

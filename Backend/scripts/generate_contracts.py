"""以唯一数据源（docs/Api/api-todo.csv）为准同步生成接口脚手架。

用法（在仓库根目录执行）：
    python Backend/scripts/generate_contracts.py          # 重新生成三份生成文件
    python Backend/scripts/generate_contracts.py --check  # 只读检查生成文件是否与 CSV 同步
"""

from __future__ import annotations

import argparse
import csv
import json
import pprint
import sys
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


def render_python_registry(rows: list[dict[str, str]], title: str) -> str:
    body = pprint.pformat(tuple(rows), width=110, sort_dicts=False)
    return f'''"""由 Backend/scripts/generate_contracts.py 自动生成，请勿手工编辑。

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


def render_frontend_registry(rows: list[dict[str, Any]]) -> str:
    data = list(rows)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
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
        f"export const API_ENDPOINTS = {payload} as const satisfies readonly ApiEndpointContract[]",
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
    return "\n".join(lines)


def render_outputs(rows: list[dict[str, str]]) -> dict[Path, str]:
    user_rows = [row for row in rows if not is_admin(row)]
    admin_rows = [row for row in rows if is_admin(row)]
    return {
        USER_REGISTRY: render_python_registry(user_rows, "用户端 user-client"),
        ADMIN_REGISTRY: render_python_registry(admin_rows, "管理端 ctr-client"),
        FRONTEND_REGISTRY: render_frontend_registry(rows),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="从 api-todo.csv 生成前后端接口契约文件")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只读校验生成文件是否与 CSV 一致，不写文件",
    )
    args = parser.parse_args()

    rows = load_rows()
    outputs = render_outputs(rows)
    user_count = sum(1 for row in rows if not is_admin(row))
    admin_count = len(rows) - user_count

    if args.check:
        stale = [
            str(path.relative_to(ROOT))
            for path, expected in outputs.items()
            if not path.is_file() or path.read_text(encoding="utf-8") != expected
        ]
        if stale:
            print("[FAIL] 生成文件与 api-todo.csv 不同步：" + "、".join(stale))
            print("请运行 python Backend/scripts/generate_contracts.py 重新生成。")
            return 1
        print(f"[OK] 3 份生成文件与 api-todo.csv 一致（{user_count}+{admin_count}={len(rows)}）。")
        return 0

    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    print(f"Generated {user_count} user + {admin_count} admin = {len(rows)} endpoints.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

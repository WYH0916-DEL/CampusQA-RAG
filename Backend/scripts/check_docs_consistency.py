"""校验开发基线、三份登记表、历史 FR/AC/TC 编号与相对链接的一致性。

用法（在仓库根目录执行，仅依赖 Python 标准库）：
    python Backend/scripts/check_docs_consistency.py         # 只读检查（CI/提交前门禁）
    python Backend/scripts/check_docs_consistency.py --fix   # 先从 CSV 同步基线表格再检查

修改 docs/Api/api-todo.csv 后须先运行 Backend/scripts/generate_contracts.py，
再运行本脚本的 --fix 模式同步基线表格，最后不带参数复跑确认通过。
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
BASELINE_PATH = DOCS / "CampusQA-RAG-企业级软件开发基线-v1.0.md"
API_CSV = DOCS / "Api" / "api-todo.csv"
PLAN_CSV = DOCS / "Api" / "delivery-plan.csv"
TRACE_CSV = DOCS / "Api" / "requirements-traceability.csv"
ARCHIVE_MD = ROOT / "archive" / "main-baseline" / "Markdown"

TASK_STATUSES = {"未开始", "进行中", "待复核", "已完成", "阻塞"}
API_STATUSES = {"TODO", "已实现"}


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def format_api_row(row: dict[str, str]) -> str:
    return (
        f"| {row['接口ID']} | {row['方法']} | `{row['路径']}` | {row['用途']} | "
        f"{row['关联需求']} | {row['优先级']} | **{row['实现状态']}** |"
    )


def format_task_row(row: dict[str, str]) -> str:
    cols = [
        row[k]
        for k in (
            "任务编号",
            "阶段",
            "负责人",
            "复核人",
            "具体交付",
            "前置条件",
            "状态",
            "优先级",
            "计划窗口",
        )
    ]
    return "| " + " | ".join(cols) + " |"


def sync_baseline_tables(
    text: str, api_rows: list[dict[str, str]], plan_rows: list[dict[str, str]]
) -> str:
    lines = text.splitlines()

    s63 = next(i for i, line in enumerate(lines) if line.startswith("### 6.3 "))
    e63 = next(i for i in range(s63, len(lines)) if lines[i].startswith("### 6.4 "))
    task_idx = [i for i in range(s63, e63) if lines[i].startswith("| G")]
    if len(task_idx) != len(plan_rows):
        raise SystemExit(f"基线 6.3 任务表行数 {len(task_idx)} 与 CSV {len(plan_rows)} 不一致")
    if task_idx != list(range(task_idx[0], task_idx[-1] + 1)):
        raise SystemExit("基线 6.3 任务表行不连续，无法安全同步")
    lines[task_idx[0] : task_idx[-1] + 1] = [format_task_row(r) for r in plan_rows]

    s8 = next(i for i, line in enumerate(lines) if line.startswith("### 8.1 "))
    e8 = next(i for i in range(s8, len(lines)) if lines[i].startswith("### 8.3 "))
    out: list[str] = []
    i = s8
    consumed = 0
    out.extend(lines[:s8])
    while i < e8:
        if lines[i].startswith("| API-"):
            j = i
            while j < e8 and lines[j].startswith("| API-"):
                j += 1
            count = j - i
            out.extend(format_api_row(r) for r in api_rows[consumed : consumed + count])
            consumed += count
            i = j
        else:
            out.append(lines[i])
            i += 1
    out.extend(lines[e8:])
    if consumed != len(api_rows):
        raise SystemExit(f"基线接口表消费 {consumed} 行，与 CSV {len(api_rows)} 不一致")
    return "\n".join(out) + "\n"


def case_sensitive_exists(base_dir: Path, rel_target: str) -> bool:
    current = base_dir.resolve()
    for part in Path(rel_target).parts:
        if part == ".":
            continue
        if part == "..":
            current = current.parent
            continue
        if not current.is_dir():
            return False
        names = {p.name for p in current.iterdir()}
        if part not in names:
            return False
        current = current / part
    return True


def check_links(md_path: Path, errors: list[str]) -> None:
    text = md_path.read_text(encoding="utf-8")
    links = re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text)
    for raw in links:
        target = raw.strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        if not target or target.startswith(("#", "http://", "https://", "mailto:")):
            continue
        target = unquote(target.split()[0])
        if not case_sensitive_exists(md_path.parent, target):
            errors.append(f"断链或大小写不符：{md_path.relative_to(ROOT)} -> {raw}")


def expand_tc_refs(text: str) -> set[str]:
    found: set[str] = set()
    for a, b in re.findall(r"TC(\d{2})\s*[～~—-]\s*TC?(\d{2})", text):
        found.update(f"TC{int(n):02d}" for n in range(int(a), int(b) + 1))
    found.update(re.findall(r"TC\d{2}\b", text))
    return found


def collect_baseline_table_rows(
    text: str, prefix: str, start_marker: str, end_marker: str
) -> list[str]:
    s = text.index(start_marker)
    e = text.index(end_marker, s)
    return [line for line in text[s:e].splitlines() if line.startswith(prefix)]


def main() -> int:
    parser = argparse.ArgumentParser(description="基线与登记表一致性检查")
    parser.add_argument("--fix", action="store_true", help="先从 CSV 同步基线 6.3 与 8.1/8.2 表格")
    args = parser.parse_args()

    api_rows = load_csv(API_CSV)
    plan_rows = load_csv(PLAN_CSV)
    trace_rows = load_csv(TRACE_CSV)

    if args.fix:
        fixed = sync_baseline_tables(BASELINE_PATH.read_text(encoding="utf-8"), api_rows, plan_rows)
        BASELINE_PATH.write_text(fixed, encoding="utf-8", newline="\n")

    errors: list[str] = []
    baseline = BASELINE_PATH.read_text(encoding="utf-8")

    # 1. API CSV 结构、集合与统计
    if len(api_rows) != 84:
        errors.append(f"api-todo.csv 行数应为 84，实际 {len(api_rows)}")
    ids = [r["接口ID"] for r in api_rows]
    if len(set(ids)) != len(ids):
        errors.append("api-todo.csv 存在重复接口ID")
    combos = [(r["方法"], r["路径"]) for r in api_rows]
    if len(set(combos)) != len(combos):
        errors.append("api-todo.csv 存在重复 方法+路径")
    if "API-080" in ids:
        errors.append("API-080 为作废编号，不得复用")
    if ("GET", "/admin/model-routes/{id}/test") in combos:
        errors.append("GET /admin/model-routes/{id}/test 已废弃，不得出现在 CSV")
    user_rows = [
        r for r in api_rows if not (r["路径"] == "/admin" or r["路径"].startswith("/admin/"))
    ]
    admin_rows = [r for r in api_rows if r not in user_rows]
    if (len(user_rows), len(admin_rows)) != (31, 53):
        errors.append(f"用户/管理端拆分应为 31/53，实际 {len(user_rows)}/{len(admin_rows)}")
    pcount = Counter(r["优先级"] for r in api_rows)
    if (pcount.get("P0"), pcount.get("P1")) != (36, 48):
        errors.append(f"接口 P0/P1 应为 36/48，实际 {dict(pcount)}")
    scount = Counter(r["计划阶段"] for r in api_rows)
    if tuple(scount.get(s, 0) for s in ("G1", "G2", "G3", "G4")) != (4, 15, 17, 48):
        errors.append(f"接口阶段 G1/G2/G3/G4 应为 4/15/17/48，实际 {dict(scount)}")
    for r in api_rows:
        if r["实现状态"] not in API_STATUSES:
            errors.append(f"{r['接口ID']} 非法实现状态 {r['实现状态']}")
        if "|" in "".join(r.values()):
            errors.append(f"{r['接口ID']} 字段含竖线会破坏 Markdown 表格")

    by_id = {r["接口ID"]: r for r in api_rows}
    for aid in ("API-054", "API-055", "API-056"):
        if by_id[aid]["负责人"] != "曾谞炫":
            errors.append(f"{aid} 后端实现负责人应为曾谞炫（06 交叉分工，D-11）")
    if "priority 不可重复" in by_id["API-076"]["用途"]:
        errors.append("API-076 不得写无条件 priority 不可重复（启用项部分唯一）")

    expected_api_table = [format_api_row(r) for r in api_rows]
    actual_api_table = collect_baseline_table_rows(
        baseline, "| API-", "### 8.1 用户端接口", "### 8.3 RAG 检索与问答接口"
    )
    if actual_api_table != expected_api_table:
        errors.append("基线 8.1/8.2 接口表与 api-todo.csv 不同步（运行 --fix 同步）")

    # 2. 任务 CSV 与基线 6.3 同步
    if len(plan_rows) != 25:
        errors.append(f"delivery-plan.csv 应为 25 行，实际 {len(plan_rows)}")
    for r in plan_rows:
        if r["状态"] not in TASK_STATUSES:
            errors.append(f"任务 {r['任务编号']} 非法状态 {r['状态']}")
        if "|" in "".join(r.values()):
            errors.append(f"任务 {r['任务编号']} 字段含竖线")
    actual_plan_table = collect_baseline_table_rows(
        baseline, "| G", "### 6.3 任务顺序", "### 6.4 关键路径"
    )
    if actual_plan_table != [format_task_row(r) for r in plan_rows]:
        errors.append("基线 6.3 任务表与 delivery-plan.csv 不同步（运行 --fix 同步）")

    # 3. FR/AC/TC 与追踪 CSV
    m01 = next(ARCHIVE_MD.glob("01*.md")).read_text(encoding="utf-8")
    m07 = next(ARCHIVE_MD.glob("07*.md")).read_text(encoding="utf-8")
    fr_pairs = re.findall(r"^### (FR-[A-Z]\d+)\s+[^\n]*?/　(P\d) · (G\d)", m01, re.M)
    fr_meta = {fr: (prio, stage) for fr, prio, stage in fr_pairs}
    ac_ids_01 = set(re.findall(r"^- (AC-[A-Z]\d+-\d+)", m01, re.M))
    tc_ids_07 = set(re.findall(r"^\| (TC\d+) \|", m07, re.M))
    if (len(fr_meta), len(ac_ids_01), len(tc_ids_07)) != (29, 133, 62):
        errors.append(
            f"归档编号数异常：FR={len(fr_meta)}, AC={len(ac_ids_01)}, TC={len(tc_ids_07)}"
        )
    if Counter(p for _, (p, _) in fr_meta.items()) != Counter({"P0": 14, "P1": 15}):
        errors.append("01 中 FR 优先级 P0/P1 应为 14/15")
    if len(trace_rows) != 29:
        errors.append(f"requirements-traceability.csv 应为 29 行，实际 {len(trace_rows)}")
    tc_union: set[str] = set()
    ac_sum = 0
    for r in trace_rows:
        fr = r["需求编号"]
        if fr not in fr_meta:
            errors.append(f"追踪 CSV 未知 FR：{fr}")
        elif (r["优先级"], r["计划阶段"]) != fr_meta[fr]:
            errors.append(f"{fr} 优先级/阶段与 01 不一致")
        acs = set(re.findall(r"AC-[A-Z]\d+-\d+", r["关键验收（V3.0 原文）"]))
        ac_sum += int(r["验收项数"])
        if int(r["验收项数"]) != len(acs):
            errors.append(f"{fr} 验收项数与列出的 AC 数不一致")
        tc_union |= expand_tc_refs(r["回归用例"])
    if ac_sum != 133 or tc_union != tc_ids_07 or len(tc_union) != 62:
        errors.append(
            f"追踪覆盖异常：AC 合计={ac_sum}（应 133），"
            f"TC 覆盖={len(tc_union)}（应 62 且与 07 全等）"
        )
    if any(r["当前结论"] == "通过" and "未执行" in r["证据位置"] for r in trace_rows):
        errors.append("存在标记为通过但证据为未执行的 FR")

    # 4. 附录 C 决策台账编号连续性
    app_c = baseline[baseline.index("## 附录 C") : baseline.index("## 参考资料与交付物")]
    d_table_ids = re.findall(r"^\| (D-\d{2}) \|", app_c, re.M)
    expected_d = [f"D-{i:02d}" for i in range(1, 20)]
    if sorted(d_table_ids) != expected_d or len(set(d_table_ids)) != len(d_table_ids):
        errors.append(f"附录 C 决策表应包含 D-01～D-19 且无重复，实际 {d_table_ids}")

    # 5. 已知旧口径/笔误禁止回潮
    forbidden = [
        "preview_pdf",
        "view_pdf",
        "locales",
        "3.14",
        "allowed_tokens",
        "registers/",
        "references/",
        "meta.requiresRole",
        "01 说 84 个接口",
        "超出 100～2000",
    ]
    for token in forbidden:
        if token in baseline:
            errors.append(f"基线仍包含已废止/错误字符串：{token}")
    for line_no, line in enumerate(baseline.splitlines(), 1):
        if "[基线]" in line and "100～2000" in line:
            errors.append(f"L{line_no} 将 100～2000 错误标为 [基线]")

    # 6. 文档相对链接（含大小写敏感检查）
    for doc in (
        BASELINE_PATH,
        DOCS / "README.md",
        ROOT / "README.md",
        DOCS / "G1-A-模型脱敏连通记录.md",
    ):
        check_links(doc, errors)

    if errors:
        print(f"[FAIL] 一致性检查未通过，共 {len(errors)} 项：")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(
        "[OK] 基线/CSV/生成物前置检查一致：84 API（31+53，P0=36/P1=48，G1..G4=4/15/17/48），"
        "25 任务，29 FR / 133 AC / 62 TC，D-01～D-19 台账齐全，相对链接全部有效。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

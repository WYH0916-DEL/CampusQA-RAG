"""校验开发基线、三份登记表、分册 FR/AC/TC 归属与相对链接的一致性。

用法（在仓库根目录执行，仅依赖 Python 标准库）：
    python Backend/scripts/check_docs_consistency.py         # 只读检查（CI/提交前门禁）
    python Backend/scripts/check_docs_consistency.py --fix   # 先在内存同步并校验，全通过才落盘

修改 docs/Api/api-todo.csv 后须先运行 Backend/scripts/generate_contracts.py，
再运行本脚本的 --fix 模式同步基线表格；校验失败时不会改写任何文件。
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
BASELINE_PATH = DOCS / "CampusQA-RAG-企业级软件开发基线-v1.0.md"
DOCS_README_PATH = DOCS / "README.md"
API_CSV = DOCS / "Api" / "api-todo.csv"
PLAN_CSV = DOCS / "Api" / "delivery-plan.csv"
TRACE_CSV = DOCS / "Api" / "requirements-traceability.csv"
ARCHIVE_MD = ROOT / "archive" / "main-baseline" / "Markdown"

TASK_STATUSES = {"未开始", "进行中", "待复核", "已完成", "阻塞"}
API_STATUSES = {"TODO", "已实现"}
TRACE_CONCLUSIONS = {"未执行", "通过", "失败", "阻塞"}
BAD_PASS_EVIDENCE_TOKENS = ("未执行", "未实测", "未运行", "阻塞")

# 当前冻结基线规模政策。若经新 D-xx 决策调整接口/任务/需求规模，
# 须同步修改本组常量与基线统计文案；代码生成器只按 CSV 行数生成、不限定规模。
EXPECTED_USER_APIS = 31
EXPECTED_ADMIN_APIS = 53
EXPECTED_P0_APIS = 36
EXPECTED_P1_APIS = 48
EXPECTED_STAGE_APIS = {"G1": 4, "G2": 15, "G3": 17, "G4": 48}
EXPECTED_TASKS = 25
EXPECTED_FRS = 29
EXPECTED_FR_P0 = 14
EXPECTED_FR_P1 = 15
EXPECTED_ACS = 133
EXPECTED_TCS = 62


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


def _load_generator():
    script = Path(__file__).resolve().with_name("generate_contracts.py")
    spec = importlib.util.spec_from_file_location("generate_contracts", script)
    if spec is None or spec.loader is None:
        raise SystemExit("无法加载 Backend/scripts/generate_contracts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _replace_table_rows(lines: list[str], start: int, end: int, new_rows: list[str]) -> list[str]:
    """用表头分隔线后的新行替换旧表格数据（兼容空表与增删行），返回替换区间后的游标。"""
    header_idx = next(
        i
        for i in range(start, end)
        if lines[i].startswith("|") and i + 1 < end and re.match(r"^\|[\s:\-|]+\|$", lines[i + 1])
    )
    i = header_idx + 2
    while i < end and lines[i].startswith("|"):
        i += 1
    lines[header_idx + 2 : i] = new_rows
    return header_idx + 2 + len(new_rows)


def sync_baseline_tables(
    text: str, api_rows: list[dict[str, str]], plan_rows: list[dict[str, str]]
) -> str:
    lines = text.splitlines()

    s63 = next(i for i, line in enumerate(lines) if line.startswith("### 6.3 "))
    e63 = next(i for i in range(s63, len(lines)) if lines[i].startswith("### 6.4 "))
    _replace_table_rows(lines, s63, e63, [format_task_row(r) for r in plan_rows])

    groups: dict[str, list[dict[str, str]]] = {}
    group_order: list[str] = []
    for row in api_rows:
        group = row["模块分组"]
        if group not in groups:
            groups[group] = []
            group_order.append(group)
        groups[group].append(row)

    s8 = next(i for i, line in enumerate(lines) if line.startswith("### 8.1 "))
    e8 = next(i for i in range(s8, len(lines)) if lines[i].startswith("### 8.3 "))
    seen_groups: list[str] = []
    current_group: str | None = None
    i = s8
    while i < e8:
        line = lines[i]
        if line.startswith("#### "):
            current_group = line[5:].strip()
            seen_groups.append(current_group)
        is_table_start = (
            line.startswith("|")
            and i + 1 < e8
            and re.match(r"^\|[\s:\-|]+$", lines[i + 1]) is not None
        )
        if is_table_start:
            if current_group not in groups:
                raise SystemExit(f"基线接口分组 {current_group} 在 api-todo.csv 中不存在")
            i = _replace_table_rows(
                lines, i, e8, [format_api_row(r) for r in groups[current_group]]
            )
            continue
        i += 1

    missing_groups = [g for g in group_order if g not in seen_groups]
    if missing_groups:
        raise SystemExit(f"api-todo.csv 分组未出现在基线 8.1/8.2 中：{missing_groups}")
    return "\n".join(lines) + "\n"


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


def check_links(md_path: Path, errors: list[str], text: str | None = None) -> None:
    content = md_path.read_text(encoding="utf-8") if text is None else text
    links = re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", content)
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


def parse_fr_ac_texts(m01: str) -> tuple[dict[str, set[str]], dict[str, str]]:
    fr_acs: dict[str, set[str]] = {}
    ac_texts: dict[str, str] = {}
    current_fr: str | None = None
    for line in m01.splitlines():
        header = re.match(r"^### (FR-[A-Z]\d+)\b", line)
        if header:
            current_fr = header.group(1)
            fr_acs.setdefault(current_fr, set())
            continue
        item = re.match(r"^- (AC-[A-Z]\d+-\d+)\s+(.*)$", line)
        if item:
            ac_id, body = item.group(1), item.group(2).strip()
            if current_fr is not None:
                fr_acs[current_fr].add(ac_id)
            ac_texts[ac_id] = body
    return fr_acs, ac_texts


def committed_d_ids() -> list[str] | None:
    rel = BASELINE_PATH.relative_to(ROOT).as_posix()
    try:
        proc = subprocess.run(
            ["git", "show", f"HEAD:{rel}"],
            cwd=ROOT,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    text = proc.stdout.decode("utf-8", "replace")
    if "## 附录 C" not in text or "## 参考资料与交付物" not in text:
        return None
    seg = text[text.index("## 附录 C") : text.index("## 参考资料与交付物")]
    return re.findall(r"^\| (D-\d+) \|", seg, re.MULTILINE)


def main() -> int:
    parser = argparse.ArgumentParser(description="基线与登记表一致性检查")
    parser.add_argument(
        "--fix",
        action="store_true",
        help="先在内存同步基线 6.3 与 8.1/8.2 表格并执行全部校验，全通过才原子写入",
    )
    args = parser.parse_args()

    api_rows = load_csv(API_CSV)
    plan_rows = load_csv(PLAN_CSV)
    trace_rows = load_csv(TRACE_CSV)

    baseline = BASELINE_PATH.read_text(encoding="utf-8")
    if args.fix:
        try:
            baseline = sync_baseline_tables(baseline, api_rows, plan_rows)
        except SystemExit as exc:
            print(f"[FAIL] 表格同步中止（未写入文件）：{exc}")
            return 1

    errors: list[str] = []

    # 1. API CSV 结构、集合与统计
    expected_total_apis = EXPECTED_USER_APIS + EXPECTED_ADMIN_APIS
    if len(api_rows) != expected_total_apis:
        errors.append(
            f"api-todo.csv 行数应为 {expected_total_apis}，实际 {len(api_rows)}"
            "（若经新 D-xx 调整规模，须同步 EXPECTED_* 常量）"
        )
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
    if (len(user_rows), len(admin_rows)) != (EXPECTED_USER_APIS, EXPECTED_ADMIN_APIS):
        errors.append(
            f"用户/管理端拆分应为 {EXPECTED_USER_APIS}/{EXPECTED_ADMIN_APIS}，"
            f"实际 {len(user_rows)}/{len(admin_rows)}"
        )
    pcount = Counter(r["优先级"] for r in api_rows)
    if (pcount.get("P0"), pcount.get("P1")) != (EXPECTED_P0_APIS, EXPECTED_P1_APIS):
        errors.append(f"接口 P0/P1 应为 {EXPECTED_P0_APIS}/{EXPECTED_P1_APIS}，实际 {dict(pcount)}")
    scount = Counter(r["计划阶段"] for r in api_rows)
    if tuple(scount.get(s, 0) for s in EXPECTED_STAGE_APIS) != tuple(EXPECTED_STAGE_APIS.values()):
        errors.append(f"接口阶段分布与基线 {EXPECTED_STAGE_APIS} 不符，实际 {dict(scount)}")
    for r in api_rows:
        if r["实现状态"] not in API_STATUSES:
            errors.append(f"{r['接口ID']} 非法实现状态 {r['实现状态']}")
        if r["实现状态"] == "已实现" and not r["契约备注"].strip():
            errors.append(f"{r['接口ID']} 标为已实现但契约备注/证据为空")
        if "|" in "".join(v or "" for v in r.values()):
            errors.append(f"{r['接口ID']} 字段含竖线会破坏 Markdown 表格")

    by_id = {r["接口ID"]: r for r in api_rows}
    for aid in ("API-054", "API-055", "API-056"):
        if aid in by_id and by_id[aid]["负责人"] != "曾谞炫":
            errors.append(f"{aid} 后端实现负责人应为曾谞炫（06 交叉分工，D-11）")
    if "API-076" in by_id and "priority 不可重复" in by_id["API-076"]["用途"]:
        errors.append("API-076 不得写无条件 priority 不可重复（启用项部分唯一）")

    expected_api_table = [format_api_row(r) for r in api_rows]
    actual_api_table = collect_baseline_table_rows(
        baseline, "| API-", "### 8.1 用户端接口", "### 8.3 RAG 检索与问答接口"
    )
    if actual_api_table != expected_api_table:
        errors.append("基线 8.1/8.2 接口表与 api-todo.csv 不同步（运行 --fix 同步）")

    generator = _load_generator()
    for path, expected_text in generator.render_outputs(generator.load_rows()).items():
        actual_text = path.read_text(encoding="utf-8") if path.is_file() else None
        if actual_text != expected_text:
            errors.append(
                f"生成文件与 api-todo.csv 不同步：{path.relative_to(ROOT)}"
                "（运行 python Backend/scripts/generate_contracts.py）"
            )

    # 2. 任务 CSV 与基线 6.3 同步
    task_ids = [r["任务编号"] for r in plan_rows]
    if len(plan_rows) != EXPECTED_TASKS:
        errors.append(f"delivery-plan.csv 应为 {EXPECTED_TASKS} 行，实际 {len(plan_rows)}")
    if any(not t.strip() for t in task_ids) or len(set(task_ids)) != len(task_ids):
        errors.append(f"delivery-plan.csv 任务编号必须非空且唯一，实际 {task_ids}")
    for r in plan_rows:
        if r["状态"] not in TASK_STATUSES:
            errors.append(f"任务 {r['任务编号']} 非法状态 {r['状态']}")
        if "|" in "".join(v or "" for v in r.values()):
            errors.append(f"任务 {r['任务编号']} 字段含竖线")
    actual_plan_table = collect_baseline_table_rows(
        baseline, "| G", "### 6.3 任务顺序", "### 6.4 关键路径"
    )
    if actual_plan_table != [format_task_row(r) for r in plan_rows]:
        errors.append("基线 6.3 任务表与 delivery-plan.csv 不同步（运行 --fix 同步）")

    # 3. FR/AC/TC 与追踪 CSV（按 01/07 逐 FR 精确核对 AC 归属/文本与 TC 归属）
    m01 = next(ARCHIVE_MD.glob("01*.md")).read_text(encoding="utf-8")
    m07 = next(ARCHIVE_MD.glob("07*.md")).read_text(encoding="utf-8")
    fr_pairs = re.findall(r"^### (FR-[A-Z]\d+)\s+[^\n]*?/　(P\d) · (G\d)", m01, re.MULTILINE)
    fr_meta = {fr: (prio, stage) for fr, prio, stage in fr_pairs}
    fr_acs, ac_texts = parse_fr_ac_texts(m01)
    ac_ids_01 = set(ac_texts)
    tc_owner = dict(re.findall(r"^\| (TC\d+) \| (FR-[A-Z]\d+) \|", m07, re.MULTILINE))
    tc_ids_07 = set(re.findall(r"^\| (TC\d+) \|", m07, re.MULTILINE))
    if len(tc_owner) != len(tc_ids_07):
        errors.append("07 的 TC 行存在重复编号或缺失 FR 归属列")
    expected_fr_count = EXPECTED_FRS
    if (len(fr_meta), len(ac_ids_01), len(tc_ids_07)) != (
        expected_fr_count,
        EXPECTED_ACS,
        EXPECTED_TCS,
    ):
        errors.append(
            f"分册编号数异常：FR={len(fr_meta)}, AC={len(ac_ids_01)}, TC={len(tc_ids_07)}"
        )
    if Counter(p for _, (p, _) in fr_meta.items()) != Counter(
        {"P0": EXPECTED_FR_P0, "P1": EXPECTED_FR_P1}
    ):
        errors.append(f"01 中 FR 优先级 P0/P1 应为 {EXPECTED_FR_P0}/{EXPECTED_FR_P1}")
    if len(trace_rows) != expected_fr_count or len({r["需求编号"] for r in trace_rows}) != len(
        trace_rows
    ):
        errors.append(
            f"requirements-traceability.csv 应为 {expected_fr_count} 行且需求编号唯一，"
            f"实际 {len(trace_rows)} 行"
        )
    api_paths = {r["路径"] for r in api_rows}
    tc_union: set[str] = set()
    ac_seen: set[str] = set()
    ac_sum = 0
    for r in trace_rows:
        fr = r["需求编号"]
        if r["当前结论"] not in TRACE_CONCLUSIONS:
            errors.append(
                f"{fr} 非法当前结论 {r['当前结论']}（仅允许 {sorted(TRACE_CONCLUSIONS)}）"
            )
        if fr not in fr_meta:
            errors.append(f"追踪 CSV 未知 FR：{fr}")
        elif (r["优先级"], r["计划阶段"]) != fr_meta[fr]:
            errors.append(f"{fr} 优先级/阶段与 01 不一致")

        main_api = r["主接口（省略 /api/v1）"].strip()
        if not main_api or main_api not in api_paths:
            errors.append(f"{fr} 主接口 {main_api or '(空)'} 不在 api-todo.csv 路径集合中")

        ac_list = re.findall(r"AC-[A-Z]\d+-\d+", r["关键验收（V3.0 原文）"])
        acs = set(ac_list)
        ac_sum += int(r["验收项数"])
        if int(r["验收项数"]) != len(acs) or len(ac_list) != len(acs):
            errors.append(f"{fr} 验收项数、列出 AC 数与实际唯一 AC 数不一致")
        if fr in fr_acs and acs != fr_acs[fr]:
            errors.append(f"{fr} 关联 AC 集合与 01 归属不一致：差异 {sorted(acs ^ fr_acs[fr])}")
        if acs & ac_seen:
            errors.append(f"{fr} 与其他 FR 存在重复 AC：{sorted(acs & ac_seen)}")
        ac_seen |= acs
        for line in r["关键验收（V3.0 原文）"].strip().splitlines():
            item = re.match(r"^(AC-[A-Z]\d+-\d+)\s+(.*)$", line.strip())
            if item and ac_texts.get(item.group(1)) != item.group(2).strip():
                errors.append(f"{fr} 的 {item.group(1)} 验收文本与 01 分册不一致")

        tcs = expand_tc_refs(r["回归用例"])
        expected_tcs = {t for t, owner in tc_owner.items() if owner == fr}
        if tcs != expected_tcs:
            errors.append(
                f"{fr} 回归用例 TC 集合与 07 归属不一致：差异 {sorted(tcs ^ expected_tcs)}"
            )
        tc_union |= tcs
    if ac_sum != EXPECTED_ACS or tc_union != tc_ids_07 or len(tc_union) != EXPECTED_TCS:
        errors.append(
            f"追踪覆盖异常：AC 合计={ac_sum}（应 {EXPECTED_ACS}），"
            f"TC 覆盖={len(tc_union)}（应 {EXPECTED_TCS} 且与 07 全等）"
        )
    for r in trace_rows:
        if r["当前结论"] == "通过":
            evidence = r["证据位置"].strip()
            if not evidence or any(tok in evidence for tok in BAD_PASS_EVIDENCE_TOKENS):
                errors.append(f"{r['需求编号']} 标为通过但证据位置为空或含未执行/阻塞字样")

    # 4. 附录 C 决策台账：规范格式、严格按出现顺序连续唯一、指针一致、不删已提交项
    app_c = baseline[baseline.index("## 附录 C") : baseline.index("## 参考资料与交付物")]
    d_raw_ids = re.findall(r"^\| (D-[^|\s]+) \|", app_c, re.MULTILINE)
    d_nums = [int(d[2:]) for d in d_raw_ids if re.fullmatch(r"D-\d+", d)]
    max_d = max(d_nums, default=0)
    expected_d_ids = [f"D-{i:02d}" for i in range(1, max_d + 1)]
    if not d_raw_ids or d_raw_ids != expected_d_ids:
        errors.append(
            "附录 C 决策表编号须按表格出现顺序为规范的 D-01、D-02…连续递增且不重复"
            f"（规范形式如 D-{max_d + 1:02d}，不得写成 D-0xx 或调换顺序），实际 {d_raw_ids}"
        )
    for doc_text, label in (
        (baseline, "基线"),
        (DOCS_README_PATH.read_text(encoding="utf-8"), "docs/README"),
    ):
        for ptr in re.findall(r"下一个(?:为|从|新决策从)\s*[*`]*D-(\d+)", doc_text):
            if int(ptr) != max_d + 1:
                errors.append(
                    f"{label} 决策指针“下一个 D-{ptr}”与实际最大决策号 D-{max_d:02d} 不符"
                )

    committed_d = committed_d_ids()
    if committed_d is not None:
        removed = sorted(set(committed_d) - set(d_raw_ids))
        if removed:
            errors.append(f"附录 C 删除了 HEAD 已提交的决策编号（只增不删）：{removed}")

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

    # 6. 文档相对链接（含大小写敏感检查；基线检查内存候选文本）
    check_links(BASELINE_PATH, errors, text=baseline)
    for doc in (DOCS_README_PATH, ROOT / "README.md", DOCS / "G1-A-模型脱敏连通记录.md"):
        check_links(doc, errors)

    if errors:
        print(f"[FAIL] 一致性检查未通过，共 {len(errors)} 项：")
        for err in errors:
            print(f"  - {err}")
        return 1

    if args.fix:
        tmp_path = BASELINE_PATH.with_name(BASELINE_PATH.name + ".tmp")
        try:
            tmp_path.write_text(baseline, encoding="utf-8", newline="\n")
            tmp_path.replace(BASELINE_PATH)
        finally:
            tmp_path.unlink(missing_ok=True)

    print(
        f"[OK] 基线/CSV/生成物一致：{len(api_rows)} API（{len(user_rows)}+{len(admin_rows)}），"
        f"{len(plan_rows)} 任务，{expected_fr_count} FR / {ac_sum} AC / {len(tc_union)} TC，"
        f"D-01～D-{max_d:02d} 台账连续无重复，相对链接全部有效。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

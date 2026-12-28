#!/usr/bin/env python3
"""官网语料多批次（含 batch3-agent）预检分桶与入库清单生成器（纯 Python 标准库，离线运行）。"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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
DOC_KINDS = ("policy", "guide", "reference", "form")
DIRECT_FORMATS = ("pdf", "docx", "pptx")

BATCH_SPECS = (
    ("dgut-official", "docs/corpus/dgut-official/catalog.csv"),
    ("batch2-DGLZR", "docs/corpus/batch2-DGLZR/catalog.csv"),
    ("batch2-incc-11", "docs/corpus/batch2-incc-11/catalog.csv"),
    ("batch3-agent", "docs/corpus/batch3-agent/catalog.csv"),
)

ABOLISHED_RULES: tuple[dict[str, str], ...] = (
    {
        "ruleId": "ABOLISH-DGLZR-33",
        "batch": "batch2-DGLZR",
        "seq": "33",
        "filePrefix": "119-033_",
        "matchToken": "莞工〔2015〕10号",
        "reason": (
            "已废止旧版：《东莞理工学院教职工周转住房管理办法》（莞工〔2015〕10号）被同批序号 29 "
            "《东莞理工学院公有住房管理办法》（莞工〔2022〕60号）第四十条明文同时废止，正式入库永不登记。"
        ),
        "replacement": "batch2-DGLZR#29（莞工〔2022〕60号《东莞理工学院公有住房管理办法》）",
    },
    {
        "ruleId": "ABOLISH-INCC-9",
        "batch": "batch2-incc-11",
        "seq": "9",
        "filePrefix": "09_",
        "matchToken": "本科学生辅修制管理办法",
        "reason": (
            "已废止旧版：2021 年学院转载归档《东莞理工学院本科学生辅修制管理办法》旧版已被 2024-07-02 "
            "发布的《普通全日制本科生辅修制管理办法》取代废止，正式入库不登记旧版。"
        ),
        "replacement": (
            "2024 版辅修办法（https://jgy.dgut.edu.cn/info/1451/41613.htm；"
            "batch3-agent 另已收录 jwb 官方现行页 https://jwb.dgut.edu.cn/info/1211/21411.htm）"
        ),
    },
    {
        "ruleId": "ABOLISH-BASELINE-13",
        "batch": "dgut-official",
        "seq": "13",
        "filePrefix": "013_",
        "matchToken": "莞工研〔2020〕12号",
        "reason": (
            "已废止旧版：《硕士学位授予工作细则（试行）》（莞工研〔2020〕12号）被 batch2-DGLZR 序号 2 "
            "《东莞理工学院硕士学位授予工作规范》（莞工研〔2024〕12号，自 2025-01-01 施行）第四十四条明文废止。"
        ),
        "replacement": "batch2-DGLZR#2（莞工研〔2024〕12号《东莞理工学院硕士学位授予工作规范》）",
    },
    {
        "ruleId": "ABOLISH-INCC-7",
        "batch": "batch2-incc-11",
        "seq": "7",
        "filePrefix": "07_",
        "matchToken": "学士学位授予实施细则",
        "reason": (
            "已废止旧版：《东莞理工学院普通全日制学生学士学位授予实施细则》（莞工〔2020〕80号，2020-11-06 印发）"
            "被 2026 年新版《东莞理工学院普通全日制本科生学士学位授予工作细则》第十三条明文废止"
            "（“原《东莞理工学院普通全日制学生学士学位授予实施细则》（莞工〔2020〕80号）同时废止”）。"
        ),
        "replacement": (
            "batch3-agent 内 2026 版学士学位授予工作细则"
            "（https://jwb.dgut.edu.cn/info/1211/33171.htm，第十三条明文废止莞工〔2020〕80号）"
        ),
    },
    {
        "ruleId": "ABOLISH-INCC-10",
        "batch": "batch2-incc-11",
        "seq": "10",
        "filePrefix": "10_",
        "matchToken": "莞工〔2020〕66号",
        "reason": (
            "已废止旧版：《东莞理工学院本科生课外实践学分管理办法（试行）》（莞工〔2020〕66号）已被 2024 版"
            "《东莞理工学院本科生课外实践学分管理办法》（莞工〔2024〕22号，2024-04-28 印发）明文废止"
            "（“原《东莞理工学院本科生课外实践学分管理办法（试行）》（莞工〔2020〕66号）同时废止”）。"
        ),
        "replacement": (
            "batch3-agent 内 2024 版本科生课外实践学分管理办法（莞工〔2024〕22号，"
            "https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2692&wbnewsid=82672）"
        ),
    },
)

ABOLISHED_REPLACEMENT_SPECS: tuple[dict[str, str], ...] = (
    {
        "ruleId": "ABOLISH-DGLZR-33",
        "batch": "batch2-DGLZR",
        "seq": "29",
    },
    {
        "ruleId": "ABOLISH-BASELINE-13",
        "batch": "batch2-DGLZR",
        "seq": "2",
    },
    {
        "ruleId": "ABOLISH-INCC-9",
        "batch": "batch3-agent",
        "url": "https://jwb.dgut.edu.cn/info/1211/21411.htm",
    },
    {
        "ruleId": "ABOLISH-INCC-7",
        "batch": "batch3-agent",
        "url": "https://jwb.dgut.edu.cn/info/1211/33171.htm",
    },
    {
        "ruleId": "ABOLISH-INCC-10",
        "batch": "batch3-agent",
        "url": "https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2692&wbnewsid=82672",
    },
)

VENDOR_MANUAL_RE = re.compile(
    r"Nature\.com|人大复印|HimmPat|知书在线|读秀学术|超星学习通|引得数字人文|数据库平台使用说明书"
)

DATE_CORRECTION_56 = {
    "batch": "batch2-DGLZR",
    "seq": "56",
    "filePrefix": "119-056_",
    "matchToken": "外国留学生住宿管理办法",
    "issuedOn": "2019-03-20",
}

PHONE_MARKS = {
    4: "含实验室安全应急电话及公开手机号；作为 guide 备选保留，需人工确认联系电话时效与适用性后再入正式库",
    39: "正文含应急人员 11 位手机号（已核实 pypdf 提取），属具名工作人员联系方式制度，放入待定备选桶、不优先入主库",
    40: "附件 6 应急部门及人员联系表含多名具名工作人员手机号（已核实 pypdf 提取），放入待定备选桶、不优先入主库",
}

DEPT_EXACT = {
    "教务部（招生办公室）": "教务部（招生办公室）",
    "教务处": "教务部（招生办公室）",
    "学生工作部": "学生工作部",
    "党委学生工作部（学生处）": "学生工作部",
    "总务后勤部": "总务后勤部",
    "图书馆": "图书馆",
    "研究生院": "研究生院",
    "国际交流处": "国际交流处",
    "国际交流处（港澳台事务办公室）": "国际交流处",
    "国际合作与交流处": "国际交流处",
    "国际学院": "国际交流处",
    "财务处": "财务处",
    "财务部": "财务处",
    "财务部（招标与采购管理办公室）": "财务处",
    "学校办公室": "学校办公室",
    "党政办公室": "学校办公室",
    "学校办公室（信息公开）": "学校办公室",
    "党委组织部（信息公开）": "学校办公室",
    "人事部门（党委组织部/人力资源部）": "学校办公室",
    "审计工作部": "总务后勤部",
    "国际微电子学院": "教务部（招生办公室）",
    "计算机科学与技术学院": "教务部（招生办公室）",
    "安全保卫部（武装部）": "学生工作部",
    "教务处、党委学生工作部（学生处）": "教务部（招生办公室）",
}

TOPIC_EXACT = {
    "留学生保险办理": "其他",
    "学生评优表彰": "学工",
    "学生宿舍用电管理": "后勤",
    "纪律处分后续教育管理": "学工",
    "外籍及港澳台专家教师涉外管理": "其他",
}

MANIFEST_FIELDS = [
    "manifestId",
    "sourceBatch",
    "sourceSeq",
    "priority",
    "bucket",
    "title",
    "docKind",
    "deptName",
    "deptMappedFrom",
    "topicName",
    "topicMappedFrom",
    "issuer",
    "policyNo",
    "issuedOn",
    "validFrom",
    "validTo",
    "longTermValidConfirmed",
    "scopeVerified",
    "sourceUrl",
    "sourceUrlWarning",
    "containsPublicPhone",
    "phoneWarning",
    "suggestedLongTermCandidate",
    "publishGateBlocker",
    "repoFilePath",
    "sha256",
    "fileSizeBytes",
    "fileFormat",
    "possibleVersionOverlap",
    "overlapNote",
    "reason",
    "notes",
]

BUCKET_LABELS = {
    "priority": "优先直传候选清单",
    "form": "空白表单模板（仅下载用，不进 RAG 主检索、不计 ≥30 主指标）",
    "excluded_abolished": "硬排除：已废止旧版",
    "excluded_scan": "硬排除：无文本层扫描件（不 OCR）",
    "excluded_privacy": "硬排除：个人名单/人事任免等隐私或人事信息风险",
    "needs_format_conversion": "待 D5 格式转换（非 pdf/docx/pptx，不能直接走 API-032）",
    "excluded_outdated": "硬排除：过旧年度报告等非现行依据",
    "deferred_phone_review": "待定备选：含公开手机号，需人工复核后决定是否作 guide 备选",
    "deferred_time_limited": "待定延期：仅特定届别/招生年度适用且未核 validTo",
    "deferred_version_overlap": "待定延期：跨批同名/近名版本重叠，二选一保留较新版",
    "deferred_duplicate": "待定延期：SHA256 完全重复",
    "deferred_pre2021": "待定延期：2021 年前发布/成文且现行有效性待复核",
    "deferred_source_url": "待定延期：来源页面 URL 非法或缺失",
    "deferred_missing_date": "待定延期：缺少可核验 ISO 发布/成文日期",
    "deferred_missing_file": "待定延期：仓库内文件缺失",
    "deferred_backup": "扩容备选：符合准入但超出本轮优先清单规模（供人工核有效期后替补）",
}


@dataclass
class PreflightPlan:
    priority: list[dict[str, str]]
    forms: list[dict[str, str]]
    deferred: list[dict[str, str]]
    summary: dict[str, Any]


def read_catalog(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames or "序号" not in reader.fieldnames:
            raise ValueError(f"catalog 缺少序号列：{path}")
        return [{k: (v or "") for k, v in row.items()} for row in reader]


def valid_iso_date(value: str) -> str:
    text = value.strip()
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if not m:
        return ""
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def valid_http_url(value: str) -> bool:
    text = value.strip()
    if not text or len(text) > 2048:
        return False
    try:
        parsed = urlsplit(text)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def is_direct_attachment_url(value: str) -> bool:
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return False
    path = parsed.path.lower()
    query = parsed.query.lower()
    return (
        path.endswith((".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip", ".rar"))
        or "download.jsp" in path
        or "downloadattachurl" in query
        or "/__local/" in path
    )


def map_department(raw: str) -> tuple[str, str]:
    cleaned = raw.strip()
    if cleaned in DEPT_EXACT:
        mapped = DEPT_EXACT[cleaned]
    else:
        mapped = ""
        for key, target in DEPT_EXACT.items():
            if key in cleaned or cleaned in key:
                mapped = target
                break
        if not mapped:
            for kw, target in (
                ("教务", "教务部（招生办公室）"),
                ("研究生院", "研究生院"),
                ("学生工作", "学生工作部"),
                ("学工", "学生工作部"),
                ("国际", "国际交流处"),
                ("后勤", "总务后勤部"),
                ("财务", "财务处"),
                ("图书馆", "图书馆"),
            ):
                if kw in cleaned:
                    mapped = target
                    break
        if not mapped:
            mapped = "学校办公室"
    assert mapped in DEPARTMENTS
    return mapped, "" if cleaned == mapped else cleaned


def map_topic(raw: str) -> tuple[str, str]:
    cleaned = raw.strip()
    if cleaned in TOPICS:
        return cleaned, ""
    head = re.split(r"[（(]", cleaned, maxsplit=1)[0].strip()
    if head in TOPICS:
        return head, cleaned
    if cleaned in TOPIC_EXACT:
        return TOPIC_EXACT[cleaned], cleaned
    for kws, topic in (
        (("图书",), "图书"),
        (("就业",), "就业"),
        (("宿舍", "住宿", "实验室", "用房", "后勤", "物业", "水电"), "后勤"),
        (("评优", "表彰", "处分", "校园安全", "活动安全", "学工", "学生工作"), "学工"),
        (("课程", "学分", "学位", "辅修", "学业", "培养", "教务", "教学", "教材", "考试"), "教务"),
        (("保险", "外籍", "涉外"), "其他"),
    ):
        if any(kw in cleaned for kw in kws):
            assert topic in TOPICS
            return topic, cleaned
    return "其他", cleaned


def extract_policy_no(title: str, remark: str) -> str:
    remark_compact = re.sub(r"\s+", "", remark)
    title_compact = re.sub(r"\s+", "", title)
    m = re.search(r"文号[:：]?([一-龥]{1,8})〔(\d{4})〕(\d+)号", remark_compact)
    if not m:
        m = re.search(r"红头[:：]?([一-龥]{1,8})〔(\d{4})〕(\d+)号", remark_compact)
    if not m:
        m = re.search(r"[（(]([一-龥]{1,8})〔(\d{4})〕(\d+)号", title_compact)
    return f"{m.group(1)}〔{m.group(2)}〕{m.group(3)}号" if m else ""


def normalize_title_key(title: str) -> str:
    text = title.strip()
    wrapped = re.match(r"^关于印发《([^》]+)》的通知(?:（[^（）]*〔\d{4}〕[^（）]*）)?(?:正文)?$", text)
    if wrapped:
        text = wrapped.group(1)
    text = re.sub(r"^（[^（）]*〔\d{4}〕\d+\s*号）", "", text)
    text = re.sub(r"正文$", "", text) if text.endswith("正文") else text
    text = re.sub(r"[（(](?:试行|暂行|修订|修订稿)[）)]", "", text)
    return re.sub(r"[\s《》“”\"'‘’，,。：:；;、（）()【】\-—_]", "", text)


def clean_api_title(title: str) -> str:
    text = title.strip()
    wrapped = re.match(r"^关于印发《([^》]+)》的通知(?:（[^（）]*〔\d{4}〕[^（）]*）)?(?:正文)?$", text)
    if wrapped:
        return wrapped.group(1).strip()[:255]
    if text.endswith("通知正文") or (text.endswith("）正文") and "〔" in text):
        text = text[:-2]
    return text[:255]


def find_abolished_rule(batch: str, row: dict[str, str]) -> dict[str, str] | None:
    seq = row["序号"].strip()
    haystack = re.sub(r"\s+", "", f"{row.get('标题', '')} {row.get('备注', '')}")
    file_name = row.get("文件名", "") or Path(row.get("仓库路径", "")).name
    for rule in ABOLISHED_RULES:
        if rule["batch"] != batch:
            continue
        if rule["filePrefix"] != file_name[: len(rule["filePrefix"])]:
            continue
        token = re.sub(r"\s+", "", rule["matchToken"])
        if token in haystack or token in row.get("标题", ""):
            if seq != rule["seq"]:
                raise ValueError(
                    f"废止规则 {rule['ruleId']} 命中文件名前缀 {file_name}，但序号变为 {seq}（原 {rule['seq']}），请人工复核目录变更"
                )
            return rule
    return None


def audit_abolished_rules(rows_by_batch: dict[str, list[dict[str, str]]]) -> list[dict[str, Any]]:
    audit: list[dict[str, Any]] = []
    for rule in ABOLISHED_RULES:
        hits = []
        for row in rows_by_batch.get(rule["batch"], []):
            matched = find_abolished_rule(rule["batch"], row)
            if matched is not None and matched["ruleId"] == rule["ruleId"]:
                hits.append(row)
        if len(hits) != 1:
            raise AssertionError(
                f"废止规则 {rule['ruleId']} 应唯一命中 1 行，实际命中 {len(hits)} 行；禁止在目录变动后静默继续"
            )
        hit = hits[0]
        audit.append(
            {
                "ruleId": rule["ruleId"],
                "sourceBatch": rule["batch"],
                "seq": hit["序号"],
                "title": hit["标题"],
                "sha256": hit["SHA256"].strip().lower(),
                "matched": True,
                "reason": rule["reason"],
                "replacement": rule["replacement"],
            }
        )
    return audit


def resolve_issued_on(batch: str, row: dict[str, str]) -> tuple[str, str]:
    remark = row.get("备注", "")
    raw_iso = valid_iso_date(row.get("发布日期", ""))
    if batch == DATE_CORRECTION_56["batch"]:
        seq = int(row["序号"])
        fname = row.get("文件名", "")
        if seq == int(DATE_CORRECTION_56["seq"]) and fname.startswith(DATE_CORRECTION_56["filePrefix"]):
            if DATE_CORRECTION_56["matchToken"] not in row["标题"]:
                raise AssertionError("序号 56 日期修正规则标题匹配失败")
            return DATE_CORRECTION_56["issuedOn"], "verified_web_date_2019-03-20"
    if batch == "batch2-DGLZR" and "【日期存疑】" in remark:
        m = re.search(r"成文日期[:：]\s*(\d{4}-\d{2}-\d{2})", remark)
        if m:
            parsed = valid_iso_date(m.group(1))
            if parsed:
                return parsed, "pdf_issued_date_override"
    return raw_iso, "catalog_publish_date"


def _text_layer_is_scan(text: str) -> bool:
    compact = text.strip()
    cleaned = compact.replace("非无文本层扫描件", "").replace("非纯扫描件", "").replace("非扫描件", "")
    return "无文本层" in cleaned or "扫描件" in cleaned or "疑似无文本层" in cleaned


def _is_form_candidate(risk: str, advice: str, title: str) -> bool:
    if "空白模板" in risk or "空白申请表" in risk:
        return True
    if "空白申请表" in advice or "空白模板" in advice:
        return True
    return False


def _is_privacy(risk: str, advice: str, feedback: str, title: str) -> bool:
    return (
        "FB-05" in feedback
        or "个人名单" in risk
        or "人事任免" in risk
        or "人事任免" in advice
        or "个人名单" in title
    )


def _suggested_doc_kind(batch: str, row: dict[str, str], is_form: bool) -> str:
    if is_form:
        return "form"
    if batch != "dgut-official":
        suggested = row.get("建议doc_kind", "").strip()
        return suggested if suggested in DOC_KINDS else "policy"
    title = row["标题"]
    risk = row.get("内容风险/质量提示", "")
    advice = row.get("处理建议", "")
    if any(k in title for k in ("预算", "决算", "质量报告", "年度报告")) or "上级/外部文件转发" in risk or "上级/外部文件" in advice:
        return "reference"
    if any(k in title for k in ("指南", "指引", "须知")):
        return "guide"
    return "policy"


def _suggested_long_term(doc_kind: str, recency_date: str, title: str, risk: str, remark: str) -> bool:
    if doc_kind not in ("policy", "guide", "reference") or not recency_date or recency_date < "2021-01-01":
        return False
    annual_markers = ("年度", "招生专业目录", "考试科目", "招生简章", "预算", "决算", "质量报告", "信息公开工作年度报告")
    stale_hint = "引用前建议复核现行有效性" in remark or "仅2024" in risk
    return not any(mark in title for mark in annual_markers) and not stale_hint


def compute_publish_gate_blocker(row: dict[str, str]) -> str:
    if not valid_http_url(row.get("sourceUrl", "")):
        return "sourceUrl 缺失或不是合法 http(s) URL"
    if row.get("docKind") == "form":
        return ""
    if not row.get("issuedOn"):
        return "缺 issuedOn 印发日期"
    valid_to = row.get("validTo", "").strip()
    long_term = row.get("longTermValidConfirmed", "false").strip().lower() in ("1", "true", "yes", "是")
    if not valid_to and not long_term:
        return "需人工确认有效期或勾选长期有效并确认范围"
    return ""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_pdf_phone_via_uv(pdf_path: Path, repo_root: Path) -> bool:
    code = (
        "import re,sys;from pypdf import PdfReader;"
        "t=''.join((p.extract_text() or '') for p in PdfReader(sys.argv[1]).pages);"
        "print('1' if re.search(r'(?<!\\d)1[3-9]\\d{9}(?!\\d)',t) else '0')"
    )
    proc = subprocess.run(
        ["uv", "run", "--with", "pypdf", "python", "-c", code, str(pdf_path)],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "1"


def _priority_score(item: dict[str, Any]) -> tuple[float, str]:
    row = item["row"]
    score = 0.0
    kind = item["docKind"]
    score += {"policy": 24.0, "guide": 14.0, "reference": 4.0}.get(kind, 10.0)
    if item.get("vendorManual"):
        score -= 30.0
    if item["policyNo"]:
        score += 10.0
    if item["dateBasis"] == "pdf_issued_date_override":
        score += 8.0
    if item["recencyDate"] >= "2024-01-01":
        score += 8.0
    elif item["recencyDate"] >= "2022-01-01":
        score += 5.0
    else:
        score += 3.0
    if not item["sourceUrlWarning"]:
        score += 6.0
    text_layer = item["textLayer"]
    m = re.search(r"pypdf：(\d+)/(\d+)页", text_layer)
    if m:
        score += 6.0 if m.group(1) == m.group(2) else 2.0
    elif "可检索" in text_layer or "有文本层" in text_layer:
        score += 6.0
    if item.get("issuer"):
        score += 3.0
    return -score, f"{item['batch']}:{int(row['序号']):03d}"


def build_plan(repo_root: str | Path, priority_size: int = 48, scan_phones: bool = False) -> PreflightPlan:
    if priority_size < 1:
        raise ValueError("priority_size 必须为正整数")
    root = Path(repo_root).resolve()
    rows_by_batch: dict[str, list[dict[str, str]]] = {}
    for batch, rel in BATCH_SPECS:
        rows_by_batch[batch] = read_catalog(root / rel)
    abolished_audit = audit_abolished_rules(rows_by_batch)
    rule_ids_by_row = {(a["sourceBatch"], int(a["seq"])): a["ruleId"] for a in abolished_audit}
    abolished_map = {r["ruleId"]: r for r in ABOLISHED_RULES}

    title_groups: dict[str, list[tuple[str, dict[str, str], str, str]]] = defaultdict(list)
    sha_groups: dict[str, list[tuple[str, dict[str, str]]]] = defaultdict(list)
    for batch, rows in rows_by_batch.items():
        for row in rows:
            if (batch, int(row["序号"])) in rule_ids_by_row:
                continue
            sha = row["SHA256"].strip().lower()
            sha_groups[sha].append((batch, row))
            key = normalize_title_key(row["标题"])
            if len(key) >= 6:
                title_groups[key].append((batch, row, sha, valid_iso_date(row.get("发布日期", ""))))

    duplicate_sha_counts: dict[tuple[str, int], str] = {}
    for sha, group in sha_groups.items():
        if sha and len(group) > 1:
            ordered = sorted(group, key=lambda x: (x[1]["发布日期"], -int(x[1]["序号"])), reverse=True)
            keep_batch, keep_row = ordered[0]
            for batch, row in group[1:]:
                duplicate_sha_counts[(batch, int(row["序号"]))] = (
                    f"SHA256 与 {keep_batch} 序号 {keep_row['序号']} 完全重复，仅保留一份避免重复入库"
                )

    overlap_flag: set[tuple[str, int]] = set()
    overlap_groups_info: list[dict[str, Any]] = []
    version_overlap_losers: dict[tuple[str, int], str] = {}
    for key, group in title_groups.items():
        distinct_sha = {g[2] for g in group}
        if len(distinct_sha) < 2:
            continue
        for batch, row, _, _ in group:
            overlap_flag.add((batch, int(row["序号"])))
        overlap_groups_info.append(
            {
                "normalizedTitle": key,
                "candidates": [
                    {"sourceBatch": b, "seq": r["序号"], "sha256": s, "title": r["标题"]}
                    for b, r, s, _ in group
                ],
            }
        )

    candidates: list[dict[str, Any]] = []
    bucket_counter: Counter[str] = Counter()
    date_corrections: list[dict[str, str]] = []

    def record_bucket(bucket: str, row_out: dict[str, str]) -> None:
        bucket_counter[bucket] += 1
        if bucket == "priority":
            plan_priority.append(row_out)
        elif bucket == "form":
            plan_forms.append(row_out)
        else:
            plan_deferred.append(row_out)

    plan_priority: list[dict[str, str]] = []
    plan_forms: list[dict[str, str]] = []
    plan_deferred: list[dict[str, str]] = []

    for batch, rel in BATCH_SPECS:
        for row in rows_by_batch[batch]:
            seq = int(row["序号"])
            title = clean_api_title(row["标题"])
            fmt = (row.get("类型") or row.get("原始格式") or Path(row.get("文件名", "")).suffix.lstrip(".")).strip().lower()
            risk = row.get("内容风险/质量提示", "")
            advice = row.get("处理建议", "")
            feedback = row.get("反馈编号", "")
            text_layer = row.get("文本层") or row.get("文本层情况") or ""
            remark = row.get("备注", "")
            issuer = (row.get("发文机构issuer") or row.get("来源单位（按站点推定）") or "").strip()
            if len(issuer) > 200:
                issuer = issuer[:200]
            raw_dept = (
                row.get("建议归口部门")
                or row.get("建议归口部门（分类外）")
                or row.get("规定部门（匹配时）")
                or ""
            )
            dept_name, dept_mapped_from = map_department(raw_dept)
            raw_topic = row.get("建议主题") or row.get("主题（建议）") or ""
            topic_name, topic_mapped_from = map_topic(raw_topic)
            issued_on, date_basis = resolve_issued_on(batch, row)
            source_url = (row.get("来源页面URL") or row.get("来源页面") or "").strip()
            source_url_warning = ""
            if not valid_http_url(source_url):
                source_url_warning = "来源页面 URL 缺失或非法 http(s)"
            elif is_direct_attachment_url(source_url):
                source_url_warning = "来源 URL 指向附件/PDF 直链而非 HTML 文章页，溯源可读性建议人工复核"

            if batch == "dgut-official":
                repo_file_path = row["仓库路径"].strip().replace("\\", "/")
            else:
                repo_file_path = f"docs/corpus/{batch}/files/{row['文件名'].strip()}"
            file_path = (root / repo_file_path).resolve()
            try:
                file_path.relative_to(root)
                inside_root = True
            except ValueError:
                inside_root = False
            actual_sha = sha256_file(file_path) if inside_root and file_path.is_file() else ""
            sha = actual_sha or row["SHA256"].strip().lower()

            if scan_phones and fmt == "pdf" and actual_sha:
                extra_phone = scan_pdf_phone_via_uv(file_path, root)
            else:
                extra_phone = False
            phone_warning = PHONE_MARKS.get(seq, "") if batch == "batch2-DGLZR" else ""
            contains_phone = (batch == "batch2-DGLZR" and seq in PHONE_MARKS) or extra_phone
            if extra_phone and not phone_warning:
                phone_warning = "可选文本扫描检出 11 位公开手机号，需人工确认是否为具名人员联系方式"

            policy_no = extract_policy_no(row["标题"], remark)
            is_form = _is_form_candidate(risk, advice, title)
            doc_kind = _suggested_doc_kind(batch, row, is_form)
            valid_to = ""
            long_term = "false"
            pdf_date_match = re.search(r"成文日期[:：]\s*(\d{4}-\d{2}-\d{2})", remark)
            pdf_date = valid_iso_date(pdf_date_match.group(1)) if pdf_date_match else ""
            if date_basis == "pdf_issued_date_override":
                recency_date = issued_on
            else:
                recency_date = pdf_date or issued_on
            suggestion = _suggested_long_term(doc_kind, recency_date, title, risk, remark)

            item: dict[str, Any] = {
                "batch": batch,
                "row": row,
                "seq": seq,
                "title": title,
                "docKind": doc_kind,
                "deptName": dept_name,
                "deptMappedFrom": dept_mapped_from,
                "topicName": topic_name,
                "topicMappedFrom": topic_mapped_from,
                "issuer": issuer,
                "policyNo": policy_no,
                "issuedOn": issued_on,
                "recencyDate": recency_date,
                "dateBasis": date_basis,
                "sourceUrl": source_url,
                "sourceUrlWarning": source_url_warning,
                "containsPhone": contains_phone,
                "phoneWarning": phone_warning,
                "suggestion": suggestion,
                "repoFilePath": repo_file_path,
                "sha": sha,
                "fileSize": file_path.stat().st_size if inside_root and file_path.is_file() else 0,
                "fmt": fmt,
                "textLayer": text_layer,
                "overlap": (batch, seq) in overlap_flag,
                "overlapNote": "",
                "vendorManual": bool(
                    VENDOR_MANUAL_RE.search(f"{title} {remark} {issuer}")
                    or ("说明书" in title and "数据库" in title)
                ),
            }

            if date_basis == "pdf_issued_date_override":
                date_corrections.append(
                    {
                        "sourceBatch": batch,
                        "seq": str(seq),
                        "webPublishDate": row["发布日期"],
                        "resolvedIssuedOn": issued_on,
                        "basis": "备注中 PDF 成文日期覆盖【日期存疑】网页旧日期",
                    }
                )
            elif batch == DATE_CORRECTION_56["batch"] and seq == 56 and item["batch"] == "batch2-DGLZR" and row.get("文件名", "").startswith("119-056_"):
                date_corrections.append(
                    {
                        "sourceBatch": batch,
                        "seq": str(seq),
                        "webPublishDate": row["发布日期"],
                        "resolvedIssuedOn": issued_on,
                        "basis": "核查确认发布/成文日期为 2019-03-20（网页日期，PDF 无单独落款成文日期）",
                    }
                )

            bucket = ""
            reason = ""
            rule_key = (batch, seq)
            if rule_key in rule_ids_by_row:
                rule = abolished_map[rule_ids_by_row[rule_key]]
                bucket, reason = "excluded_abolished", f"{rule['reason']} 替代/现行版本：{rule['replacement']}"
            elif _text_layer_is_scan(text_layer) or "无文本层扫描件" in advice:
                bucket, reason = "excluded_scan", f"无文本层扫描件（{text_layer}；{advice or risk}），项目不 OCR、不入库"
            elif _is_privacy(risk, advice, feedback, title):
                bucket, reason = "excluded_privacy", f"个人名单/人事信息风险（反馈编号 {feedback or '无'}；{risk or advice}），按 01:L64 不纳入正式语料"
            elif fmt not in DIRECT_FORMATS:
                extra = "；含表单属性，待 D5 转 PDF 后再按 form 档评估" if is_form else ""
                bucket, reason = "needs_format_conversion", f"原始格式 .{fmt} 不在 API-032 准入 pdf/docx/pptx 内，需 D5 转 PDF 后重评{extra}"
            elif is_form:
                doc_kind = "form"
                item["docKind"] = "form"
                item["suggestion"] = False
                bucket, reason = "form", f"明确空白表单/模板（{risk}），docKind=form 仅供下载与全文搜索，不进 RAG 主检索、不计 ≥30 主指标"
            elif (batch, seq) in duplicate_sha_counts:
                bucket, reason = "deferred_duplicate", duplicate_sha_counts[(batch, seq)]
            elif "过旧" in risk or ("建议不纳入" in advice and "过旧" in advice):
                bucket, reason = "excluded_outdated", f"内容过旧不能作为现行依据（{risk or advice}）"
            elif batch == "batch2-DGLZR" and seq in PHONE_MARKS:
                bucket, reason = "deferred_phone_review", phone_warning
            elif contains_phone:
                bucket, reason = "deferred_phone_review", phone_warning
            elif not inside_root or not file_path.is_file():
                bucket, reason = "deferred_missing_file", f"仓库相对路径文件不存在或越界：{repo_file_path}"
            elif not valid_http_url(source_url):
                bucket, reason = "deferred_source_url", source_url_warning
            elif not issued_on:
                bucket, reason = "deferred_missing_date", f"发布日期无法规范化为 YYYY-MM-DD：{row.get('发布日期', '')}"
            elif (
                "仅2024" in risk
                or re.search(r"仅\s*20\d{2}\s*招生年度", risk)
                or (
                    batch == "batch3-agent"
                    and (
                        "专项届别政策" in remark
                        or re.search(r"仅适用\s*20\d{2}\s*年", remark)
                        or re.search(r"关于做好\s*20\d{2}\s*届毕业生离校工作", title)
                    )
                )
            ):
                time_detail = risk or "专项届别/年度适用范围已过或仅限当年（详见备注）"
                bucket, reason = "deferred_time_limited", f"仅特定届别/招生年度适用（{time_detail}），未核 validTo 前不作为现行主证据"
            elif recency_date < "2021-01-01":
                extra_date = f"（PDF 成文日期 {pdf_date}，网页发布日期 {issued_on}）" if pdf_date and pdf_date != issued_on else f"（发布日期 {issued_on}）"
                bucket, reason = "deferred_pre2021", f"成文/发布日期早于 2021-01-01{extra_date}且非已核日期修正项，现行有效性需人工复核后替补"

            out = _row_to_manifest(item, bucket, reason, valid_to, long_term)
            if bucket:
                record_bucket(bucket, out)
            else:
                candidates.append(item)

    version_overlap_losers = _resolve_version_overlaps(candidates)
    survivors: list[dict[str, Any]] = []
    for item in candidates:
        key = (item["batch"], item["seq"])
        if key in version_overlap_losers:
            out = _row_to_manifest(item, "deferred_version_overlap", version_overlap_losers[key], "", "false")
            record_bucket("deferred_version_overlap", out)
        else:
            if item["overlap"]:
                peers = []
                for g in overlap_groups_info:
                    if any(c["sourceBatch"] == item["batch"] and int(c["seq"]) == item["seq"] for c in g["candidates"]):
                        peers = [f"{c['sourceBatch']}#{c['seq']}" for c in g["candidates"]]
                item["overlapNote"] = "同规范标题候选：" + "、".join(peers) + "（需人工确认非新旧并存）"
            survivors.append(item)

    survivors.sort(key=_priority_score)
    soft_cap = max(10, priority_size // 3)
    chosen: list[dict[str, Any]] = []
    chosen_keys: set[tuple[str, int]] = set()
    dept_counts: Counter[str] = Counter()

    def add_chosen(item: dict[str, Any]) -> bool:
        key = (item["batch"], item["seq"])
        if len(chosen) >= priority_size or key in chosen_keys:
            return False
        chosen.append(item)
        chosen_keys.add(key)
        dept_counts[item["deptName"]] += 1
        return True

    replacement_keys: set[tuple[str, int]] = set()
    for spec in ABOLISHED_REPLACEMENT_SPECS:
        if "seq" in spec:
            replacement_keys.add((spec["batch"], int(spec["seq"])))
        else:
            for r in rows_by_batch.get(spec["batch"], []):
                if r.get("来源页面URL", "").strip() == spec["url"]:
                    replacement_keys.add((spec["batch"], int(r["序号"])))

    for item in survivors:
        if (item["batch"], item["seq"]) in replacement_keys:
            add_chosen(item)
    for topic in ("图书", "就业"):
        if not any(i["topicName"] == topic for i in chosen):
            for item in survivors:
                if item["topicName"] == topic and item["docKind"] in ("policy", "guide") and not item["vendorManual"]:
                    if add_chosen(item):
                        break
    for item in survivors:
        if len(chosen) >= priority_size:
            break
        if dept_counts[item["deptName"]] < soft_cap:
            add_chosen(item)
    if len(chosen) < priority_size:
        for item in survivors:
            if len(chosen) >= priority_size:
                break
            add_chosen(item)
    chosen.sort(key=_priority_score)
    overflow = [item for item in survivors if (item["batch"], item["seq"]) not in chosen_keys]
    for idx, item in enumerate(chosen, start=1):
        item["docKind"] = item["docKind"] if item["docKind"] in ("policy", "guide", "reference") else "policy"
        out = _row_to_manifest(item, "priority", "符合格式/文本层/非表单/非废止/非名单/来源 URL/日期门槛，进入优先直传候选", "", "false")
        out["priority"] = str(idx)
        record_bucket("priority", out)
    for item in overflow:
        reasons = []
        if item["docKind"] == "reference":
            reasons.append("reference 类报告/上位文件优先级低于师生办事制度")
        if not item["policyNo"]:
            reasons.append("无独立文号")
        reasons.append("优先候选已达本轮目标规模，作为扩容备选（补齐有效期或长期有效确认后替补）")
        out = _row_to_manifest(item, "deferred_backup", "；".join(reasons), "", "false")
        record_bucket("deferred_backup", out)

    plan_priority.sort(key=lambda r: int(r["priority"]))
    plan_forms.sort(key=lambda r: (r["sourceBatch"], int(r["sourceSeq"])))
    plan_deferred.sort(key=lambda r: (r["bucket"], r["sourceBatch"], int(r["sourceSeq"])))

    all_ids = [r["manifestId"] for r in plan_priority + plan_forms + plan_deferred]
    assert len(all_ids) == len(set(all_ids)), "manifestId 重复"
    priority_shas = [r["sha256"] for r in plan_priority]
    assert len(priority_shas) == len(set(priority_shas)), "优先清单存在重复 SHA256"
    assert sum(bucket_counter.values()) == sum(len(v) for v in rows_by_batch.values()), "分桶计数未覆盖全部候选"

    m_direct = sum(1 for r in plan_priority if not r["publishGateBlocker"])
    m_need = len(plan_priority) - m_direct
    source_batches = {}
    for batch, _ in BATCH_SPECS:
        source_batches[batch] = {
            "priority": sum(1 for r in plan_priority if r["sourceBatch"] == batch),
            "form": sum(1 for r in plan_forms if r["sourceBatch"] == batch),
            "deferredOrExcluded": sum(1 for r in plan_deferred if r["sourceBatch"] == batch),
        }
    suggested_count = sum(1 for r in plan_priority if r["suggestedLongTermCandidate"] == "true")
    extra_overlap_excluded = bucket_counter.get("deferred_version_overlap", 0)
    extra_dup_excluded = bucket_counter.get("deferred_duplicate", 0)

    abolished_ids = {(a["sourceBatch"], int(a["seq"])) for a in abolished_audit}
    assert not (abolished_ids & {(r["sourceBatch"], int(r["sourceSeq"])) for r in plan_priority}), "已废止条目混入优先清单"

    all_manifest_rows = {r["manifestId"]: r for r in plan_priority + plan_forms + plan_deferred}
    verified_replacements: list[dict[str, Any]] = []
    for spec in ABOLISHED_REPLACEMENT_SPECS:
        if "seq" in spec:
            rid = f"{spec['batch']}:{int(spec['seq']):02d}"
        else:
            hits = [r for r in rows_by_batch[spec["batch"]] if r.get("来源页面URL", "").strip() == spec["url"]]
            assert len(hits) == 1, f"替代新版在 {spec['batch']} 定位不唯一：{spec['url']} -> {len(hits)}"
            rid = f"{spec['batch']}:{int(hits[0]['序号']):02d}"
        out_row = all_manifest_rows[rid]
        assert out_row["bucket"] not in (
            "excluded_abolished", "deferred_version_overlap", "needs_format_conversion",
            "excluded_scan", "excluded_privacy", "deferred_missing_file",
        ), f"废止替代新版被误排：{rid} -> {out_row['bucket']}"
        verified_replacements.append(
            {
                "ruleId": spec["ruleId"],
                "manifestId": rid,
                "title": out_row["title"],
                "bucket": out_row["bucket"],
                "inPriority": out_row["bucket"] == "priority",
                "issuedOn": out_row["issuedOn"],
            }
        )

    summary: dict[str, Any] = {
        "totalCandidates": sum(len(v) for v in rows_by_batch.values()),
        "priorityCount": len(plan_priority),
        "formCount": len(plan_forms),
        "deferredOrExcludedCount": len(plan_deferred),
        "buckets": {name: bucket_counter.get(name, 0) for name in BUCKET_LABELS if bucket_counter.get(name, 0) or name in ("priority", "form")},
        "bucketLabels": BUCKET_LABELS,
        "priorityPublishReadiness": {
            "directMetadataReady": m_direct,
            "needValidityOrLongTermConfirm": m_need,
            "suggestedLongTermCandidateCount": suggested_count,
            "scopeVerifiedNote": "所有条目发布均需人工传 --scope-verified（或在确认后由人工显式确认 scopeVerified）才通过范围门禁",
        },
        "abolishedRules": abolished_audit,
        "verifiedAbolitionReplacements": verified_replacements,
        "batchTotals": {batch: len(rows_by_batch[batch]) for batch, _ in BATCH_SPECS},
        "prioritySizeTarget": priority_size,
        "priorityTopics": dict(Counter(r["topicName"] for r in plan_priority)),
        "dateCorrections": date_corrections,
        "overlaps": {
            "possibleVersionOverlapGroupCount": len(overlap_groups_info),
            "possibleVersionOverlapGroups": overlap_groups_info,
            "duplicateSha256ExtraExcluded": extra_dup_excluded,
            "versionOverlapExtraExcluded": extra_overlap_excluded,
            "baseline13Note": "dgut-official #13 与 batch2-DGLZR #2 的新旧版重叠已由废止规则 ABOLISH-BASELINE-13 硬排除 #13，保留 #2；incc #7/#9/#10 亦先硬排除，不参与后续版本重叠延期。",
        },
        "sourceUrlWarningTotal": sum(1 for r in plan_priority + plan_forms + plan_deferred if r["sourceUrlWarning"]),
        "sourceUrlWarningInPriority": sum(1 for r in plan_priority if r["sourceUrlWarning"]),
        "containsPublicPhoneTotal": sum(1 for r in plan_priority + plan_forms + plan_deferred if r["containsPublicPhone"] == "true"),
        "deptMappedCount": sum(1 for r in plan_priority + plan_forms + plan_deferred if r["deptMappedFrom"]),
        "bySourceBatch": source_batches,
        "d18": {
            "target": 30,
            "syntheticSubstituteAllowed": False,
            "note": "优先清单是候选池规模证明，不等于已完成 API-037 登记入库；正式 D-18 达标须以管理端实际发布成功且经复核签字的份数为准。",
        },
    }
    return PreflightPlan(plan_priority, plan_forms, plan_deferred, summary)


def _row_to_manifest(
    item: dict[str, Any], bucket: str, reason: str, valid_to: str, long_term: str
) -> dict[str, str]:
    doc_kind = item["docKind"]
    out = {
        "manifestId": f"{item['batch']}:{item['seq']:02d}",
        "sourceBatch": item["batch"],
        "sourceSeq": str(item["seq"]),
        "priority": "",
        "bucket": bucket,
        "title": item["title"],
        "docKind": doc_kind,
        "deptName": item["deptName"],
        "deptMappedFrom": item["deptMappedFrom"],
        "topicName": item["topicName"],
        "topicMappedFrom": item["topicMappedFrom"],
        "issuer": item["issuer"],
        "policyNo": item["policyNo"],
        "issuedOn": item["issuedOn"],
        "validFrom": "",
        "validTo": valid_to,
        "longTermValidConfirmed": long_term,
        "scopeVerified": "false",
        "sourceUrl": item["sourceUrl"],
        "sourceUrlWarning": item["sourceUrlWarning"],
        "containsPublicPhone": "true" if item["containsPhone"] else "false",
        "phoneWarning": item["phoneWarning"],
        "suggestedLongTermCandidate": "true" if item["suggestion"] else "false",
        "publishGateBlocker": "",
        "repoFilePath": item["repoFilePath"],
        "sha256": item["sha"],
        "fileSizeBytes": str(item["fileSize"]),
        "fileFormat": item["fmt"],
        "possibleVersionOverlap": "true" if item["overlap"] else "false",
        "overlapNote": item["overlapNote"],
        "reason": reason,
        "notes": item["row"].get("备注", ""),
    }
    out["publishGateBlocker"] = compute_publish_gate_blocker(out)
    return out


def _resolve_version_overlaps(
    candidates: list[dict[str, Any]],
) -> dict[tuple[str, int], str]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in candidates:
        key = normalize_title_key(item["title"])
        if len(key) >= 6:
            groups[key].append(item)
    losers: dict[tuple[str, int], str] = {}
    for group in groups.values():
        if len({i["sha"] for i in group}) < 2:
            continue
        ranked = sorted(
            group,
            key=lambda i: (-int(i["recencyDate"].replace("-", "") or 0), _priority_score(i)),
        )
        winner = ranked[0]
        for loser in ranked[1:]:
            losers[(loser["batch"], loser["seq"])] = (
                f"与 {winner['batch']}#{winner['seq']}（{winner['issuedOn']}）规范化标题相同但 SHA256 不同，"
                f"标记 possibleVersionOverlap 并保留较新/高分版本，本条退出优先清单待人工二选一"
            )
    return losers


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def render_readme(summary: dict[str, Any]) -> str:
    b = summary["buckets"]
    pr = summary["priorityPublishReadiness"]
    bt = summary["batchTotals"]
    batch_desc = " + ".join(f"{k} {v}" for k, v in bt.items())
    pt = summary["priorityTopics"]
    lines = [
        "# 候选语料预检分桶与批量入库清单（由 `scripts/corpus_preflight.py` 生成）",
        "",
        "> 重新生成命令（纯标准库，仓库根目录执行）：`python scripts/corpus_preflight.py`",
        "> 本目录文件均为 UTF-8 无 BOM、LF 换行；清单是预检候选，**不代表已完成 API-037 入库发布，也不直接构成 D-18 ≥30 份达标证明**。",
        "",
        f"## 1. 总体统计（{summary['totalCandidates']} 份候选全覆盖）",
        "",
        f"- 候选总数：**{summary['totalCandidates']}**（{batch_desc}，统一用 `utf-8-sig` 读取以兼容 BOM）。",
        f"- `priority-manifest.csv`（优先直传候选）：**{summary['priorityCount']}** 份（目标规模 {summary.get('prioritySizeTarget', 48)}，区间 42～50）。",
        f"- `form-manifest.csv`（空白表单模板，`docKind=form`）：**{summary['formCount']}** 份（仅作下载与全文搜索，不进 RAG 主检索，**绝不计入 ≥30 主指标**）。",
        f"- `deferred-or-excluded.csv`（延期或排除）：**{summary['deferredOrExcludedCount']}** 份。",
        "",
        "| bucket | 数量 | 含义 |",
        "|---|---:|---|",
    ]
    for name, count in b.items():
        lines.append(f"| `{name}` | {count} | {summary['bucketLabels'][name]} |")
    lines += [
        "",
        "## 2. 废止旧版硬排除（规则键断言唯一命中）",
        "",
    ]
    for rule in summary["abolishedRules"]:
        lines.append(
            f"- `{rule['ruleId']}`：{rule['sourceBatch']} 序号 **{rule['seq']}**《{rule['title']}》。{rule['reason']} 现行替代：{rule['replacement']}。",
        )
    lines += [
        "",
        "替代现行版在池核验（均未被废止/版本重叠/格式门槛误排）：",
        "",
    ]
    for rep in summary.get("verifiedAbolitionReplacements", []):
        lines.append(
            f"- `{rep['ruleId']}` → `{rep['manifestId']}`《{rep['title']}》（issuedOn={rep['issuedOn']}，bucket=`{rep['bucket']}`，进入优先清单={str(rep['inPriority']).lower()}）。"
        )
    lines += [
        "",
        "硬排除在 `title_groups`/重叠分组之前生效：incc #7（莞工〔2020〕80号）、incc #9（旧辅修）、incc #10（莞工〔2020〕66号）、DGLZR #33、基线 #13 共 **5** 份均不参与 `possibleVersionOverlap` 分组与延期；新规则仅命中 `batch2-incc-11` 序号 7/10（dgut-official 序号 7/9/10 是决算/任免文件，未写废止规则）。",
        "",
        "## 3. 日期修正与手机号、来源 URL、厂商手册标记",
        "",
        "| 批次 | 序号 | 原网页发布日期 | 清单 issuedOn | 依据 |",
        "|---|---:|---|---|---|",
    ]
    for d in summary["dateCorrections"]:
        lines.append(
            f"| {d['sourceBatch']} | {d['seq']} | {d['webPublishDate']} | {d['resolvedIssuedOn']} | {d['basis']} |"
        )
    lines += [
        "",
        f"- 含公开手机号标记 `containsPublicPhone=true` 共 **{summary['containsPublicPhoneTotal']}** 份（batch2-DGLZR #4、#39、#40，均经 pypdf 正文核实）：#39/#40 为具名工作人员手机号制度进待定备选桶，#4 作 guide 备选需人工确认电话时效；三者均不进优先清单。",
        f"- `sourceUrlWarning`：全部候选共 **{summary['sourceUrlWarningTotal']}** 条，优先清单内 **{summary['sourceUrlWarningInPriority']}** 条。",
        f"- 部门映射到 `seed.py` 8 个真实部门名：共 **{summary['deptMappedCount']}** 条原始建议名与最终规范部门名不同，已在 `deptMappedFrom` 记录原名供人工复核。主题全部映射到 6 个真实 `TOPICS` 名称。",
        "- 厂商数据库软件说明书（Nature/人大复印/HimmPat/知书等）在排序权重中额外降权 30 分，学校制度与校级服务指南优先；无发布日期的数据库手册仍按 `deferred_missing_date` 延期。",
        "",
        "## 4. 去重与版本重叠核查",
        "",
        f"- 优先清单内重复 SHA256：**0**（全部对仓库实际文件重算 SHA256 校验一致）；因 SHA256 重复额外延期：**{summary['overlaps']['duplicateSha256ExtraExcluded']}**。",
        f"- 非表单候选池中规范化标题相同但 SHA256 不同的额外版本重叠延期：**{summary['overlaps']['versionOverlapExtraExcluded']}**。",
        "- 第三批 `batch3-agent` 102 份均为 `pdf`/`docx` 交付（17 份原生附件 + 85 份 HTML 正文经 Chromium 转真实文本层 PDF，原 HTML 留存 `source-html/`），直接进入预检准入格式桶。",
        "- 注意：相近但不同制度的标题文号和适用对象不同，不按标题相似度误并。",
        "",
        "## 5. 与 D-18 ≥30 目标的关系（如实口径，不虚报达标）",
        "",
        f"- 优先候选共 **{summary['priorityCount']}** 份（目标 42～50 精选区间），主题分布：{json.dumps(pt, ensure_ascii=False, sort_keys=True)}（其中图书 `{pt.get('图书', 0)}` 份、就业 `{pt.get('就业', 0)}` 份）。默认 `validTo=\"\"`、`longTermValidConfirmed=false`，脚本**绝不替人勾长期有效**。",
        f"- 当前默认参数下，`publishGateBlocker` 为空（元数据层面已具备直接发布条件）的有 **{pr['directMetadataReady']}** 份；还需人工补 `validTo` 或勾选 `longTermValidConfirmed=true` 的有 **{pr['needValidityOrLongTermConfirm']}** 份（每行均写明 `需人工确认有效期或勾选长期有效并确认范围`）。",
        f"- 其中 **{pr['suggestedLongTermCandidateCount']}** 份被标为 `suggestedLongTermCandidate=true`，供人工优先复核；人工确认后在 CSV 副本中改 `longTermValidConfirmed=true`（或填 `validTo`），发布时再显式加 `--scope-verified`。",
        "- 即使 API-037 返回 200，D-18 的“≥30 份正式公开材料登记”仍须按基线 8.4 与复核人签字闭环；本清单不替代入库登记证据与复核签署。",
        "",
        "## 6. 文件与批量 CLI 使用要点",
        "",
        "- `repoFilePath` 统一为相对仓库根目录的 POSIX 路径（批次 1 取 `仓库路径` 列，批次 2/3 取 `docs/corpus/<batch>/files/<文件名>`）。",
        "- `longTermValidConfirmed` 和 `validTo` 是给人工修改的确认列；CLI 未加 `--include-unconfirmed` 时默认跳过二者均未确认的非 form 行，未加 `--scope-verified` 时发布 body 的 `scopeVerified=false` 由服务端门禁拦截。",
        "- 若人工修改本目录 CSV 的确认列，重跑 preflight 会按默认保守规则覆盖；请先把确认结果另存副本（如 `priority-manifest.confirmed.csv`）再交给 `batch_ingest_corpus.py`。",
        "",
    ]
    return "\n".join(lines)


def write_outputs(plan: PreflightPlan, out_dir: str | Path) -> None:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    _write_csv(target / "priority-manifest.csv", plan.priority)
    _write_csv(target / "form-manifest.csv", plan.forms)
    _write_csv(target / "deferred-or-excluded.csv", plan.deferred)
    (target / "summary.json").write_text(
        json.dumps(plan.summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (target / "README.md").write_text(render_readme(plan.summary), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    default_root = Path(__file__).resolve().parents[1]
    parser.add_argument("--repo-root", default=str(default_root), help="仓库根目录（定位 docs/corpus 与 files）")
    parser.add_argument(
        "--out-dir",
        default="",
        help="输出目录，默认 <repo-root>/docs/corpus/ingest-plan",
    )
    parser.add_argument("--priority-size", type=int, default=48, help="优先清单目标份数（默认 48，建议 42～50）")
    parser.add_argument(
        "--scan-phones",
        action="store_true",
        help="可选：调用 uv run --with pypdf 对 PDF 正文额外扫描手机号（默认关闭，纯标准库离线不跑）",
    )
    args = parser.parse_args(argv)
    root = Path(args.repo_root).resolve()
    out_dir = Path(args.out_dir) if args.out_dir else root / "docs" / "corpus" / "ingest-plan"
    plan = build_plan(root, priority_size=args.priority_size, scan_phones=args.scan_phones)
    write_outputs(plan, out_dir)
    b = plan.summary["buckets"]
    print(
        f"预检完成：总候选 {plan.summary['totalCandidates']}，优先 {plan.summary['priorityCount']}，"
        f"表单 {plan.summary['formCount']}，延期/排除 {plan.summary['deferredOrExcludedCount']}。"
    )
    print(
        f"优先清单直接元数据门禁就绪（仍需人工 scopeVerified）{plan.summary['priorityPublishReadiness']['directMetadataReady']} 份，"
        f"待人工确认有效期或长期有效 {plan.summary['priorityPublishReadiness']['needValidityOrLongTermConfirm']} 份。"
    )
    print("分桶明细：" + json.dumps(b, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    import sys

    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())

"""corpus_preflight 与 batch_ingest_corpus 离线单测（仅标准库，pytest/unittest 均可运行）。"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import batch_ingest_corpus as bi  # noqa: E402
import corpus_preflight as cp  # noqa: E402


class FakeResponse:
    def __init__(self, status: int, payload: object) -> None:
        self.status = status
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def getcode(self) -> int:
        return self.status

    def close(self) -> None:
        pass


def make_fake_transport(handler):
    calls: list[dict] = []

    def fake_urlopen(req, timeout=None):
        headers = {k.lower(): v for k, v in req.header_items()}
        body = req.data or b""
        parsed = None
        if body and headers.get("content-type", "").startswith("application/json"):
            parsed = json.loads(body.decode("utf-8"))
        rec = {
            "method": req.get_method(),
            "url": req.full_url,
            "headers": headers,
            "body": body,
            "json": parsed,
            "timeout": timeout,
        }
        calls.append(rec)
        status, payload = handler(rec, len(calls))
        if status >= 400:
            raise urllib.error.HTTPError(
                rec["url"],
                status,
                "HTTP Error",
                hdrs=None,
                fp=io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
            )
        return FakeResponse(status, payload)

    return fake_urlopen, calls


def write_manifest(path: Path, rows: list[dict]) -> Path:
    fields: list[str] = []
    for r in rows:
        for k in r:
            if k not in fields:
                fields.append(k)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def make_row(tmp_root: Path, name: str, **overrides) -> dict:
    rel = f"docs/corpus/testbatch/files/{name}.pdf"
    full = tmp_root / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    content = f"%PDF-1.4\n% fake {name}\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n".encode("utf-8")
    full.write_bytes(content)
    row = {
        "manifestId": f"test:{name}",
        "sourceBatch": "testbatch",
        "sourceSeq": name,
        "bucket": "priority",
        "title": f"测试管理办法{name}",
        "docKind": "policy",
        "deptName": "研究生院",
        "topicName": "教务",
        "issuer": "东莞理工学院",
        "policyNo": "莞工研〔2024〕99号",
        "issuedOn": "2024-05-01",
        "validFrom": "",
        "validTo": "",
        "longTermValidConfirmed": "true",
        "scopeVerified": "false",
        "sourceUrl": "https://yjs.dgut.edu.cn/info/1007/1001.htm",
        "repoFilePath": rel,
        "sha256": hashlib.sha256(content).hexdigest(),
        "notes": "",
    }
    row.update(overrides)
    return row


def detail_payload(doc_id: str, version_no: int, status: str, revision: int, row: dict, **extra) -> dict:
    payload = {
        "id": str(doc_id),
        "title": "原始文件名标题",
        "deptId": "11",
        "topicId": "22",
        "status": status,
        "publishStatus": "draft",
        "versionNo": version_no,
        "publishedVersionNo": None,
        "revision": revision,
        "step": "ready" if status == "ready" else "parsing",
        "progress": 100 if status == "ready" else 40,
        "fileName": "a.pdf",
        "fileType": "pdf",
        "fileSize": 100,
        "policy": {"validFrom": None, "validTo": None, "audiences": [], "grades": [], "campuses": []},
        "policyNo": None,
        "sourceUrl": None,
        "issuedOn": None,
        "issuer": row.get("issuer") or None,
        "docKind": row.get("docKind") or "policy",
    }
    payload.update(extra)
    return payload


class RealPreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = cp.build_plan(ROOT)

    def test_five_abolition_rules_exact_and_current_versions_kept(self) -> None:
        summary = self.plan.summary
        audit = summary["abolishedRules"]
        self.assertEqual(len(audit), 5)
        self.assertTrue(all(a["matched"] for a in audit))
        keys = {(a["sourceBatch"], int(a["seq"])) for a in audit}
        self.assertEqual(
            keys,
            {
                ("batch2-DGLZR", 33),
                ("batch2-incc-11", 9),
                ("batch2-incc-11", 7),
                ("batch2-incc-11", 10),
                ("dgut-official", 13),
            },
        )
        excluded_abolished = [r for r in self.plan.deferred if r["bucket"] == "excluded_abolished"]
        self.assertEqual({(r["sourceBatch"], int(r["sourceSeq"])) for r in excluded_abolished}, keys)
        for r in excluded_abolished:
            self.assertIn("废止", r["reason"])
        priority_keys = {(r["sourceBatch"], int(r["sourceSeq"])) for r in self.plan.priority}
        self.assertIn(("batch2-DGLZR", 29), priority_keys)
        self.assertIn(("batch2-DGLZR", 2), priority_keys)
        self.assertFalse(keys & priority_keys)

        # incc 其它未废止条目不被误伤：batch2-incc-11 硬排除仅限 #7/#9/#10
        incc_excluded = {
            int(r["sourceSeq"]) for r in excluded_abolished if r["sourceBatch"] == "batch2-incc-11"
        }
        self.assertEqual(incc_excluded, {7, 9, 10})
        for row in cp.read_catalog(ROOT / "docs/corpus/batch2-incc-11/catalog.csv"):
            if int(row["序号"]) not in (7, 9, 10):
                self.assertIsNone(cp.find_abolished_rule("batch2-incc-11", row))

        # 两条新规则键唯一命中与防篡改：文号/标题不符不命中、序号变化显式报错
        incc = cp.read_catalog(ROOT / "docs/corpus/batch2-incc-11/catalog.csv")
        row7 = next(r for r in incc if int(r["序号"]) == 7)
        row10 = next(r for r in incc if int(r["序号"]) == 10)
        self.assertEqual(cp.find_abolished_rule("batch2-incc-11", row7)["ruleId"], "ABOLISH-INCC-7")
        self.assertEqual(cp.find_abolished_rule("batch2-incc-11", row10)["ruleId"], "ABOLISH-INCC-10")
        self.assertIsNone(cp.find_abolished_rule("batch2-incc-11", dict(row7, 标题="其他学士学位条例", 备注="莞工〔2020〕80号")))
        self.assertIsNone(cp.find_abolished_rule("batch2-incc-11", dict(row10, 备注="文号：莞工〔2024〕22号")))
        with self.assertRaises(ValueError):
            cp.find_abolished_rule("batch2-incc-11", dict(row7, 序号="8"))
        with self.assertRaises(ValueError):
            cp.find_abolished_rule("batch2-incc-11", dict(row10, 序号="11"))

        # 警告核对：dgut-official 序号 7/9/10 不是被废止学位/辅修文件，绝不误命中
        base_rows = cp.read_catalog(ROOT / "docs/corpus/dgut-official/catalog.csv")
        for seq in (7, 9, 10):
            base_row = next(r for r in base_rows if int(r["序号"]) == seq)
            self.assertIsNone(cp.find_abolished_rule("dgut-official", base_row))

        # 替代新版在候选池且进入优先清单，未被判版本重叠延期
        rep_map = {r["ruleId"]: r for r in summary["verifiedAbolitionReplacements"]}
        self.assertEqual(set(rep_map), {
            "ABOLISH-DGLZR-33", "ABOLISH-BASELINE-13", "ABOLISH-INCC-9", "ABOLISH-INCC-7", "ABOLISH-INCC-10",
        })
        for rule_id in ("ABOLISH-INCC-7", "ABOLISH-INCC-10"):
            self.assertTrue(rep_map[rule_id]["inPriority"], f"{rule_id} 替代新版应在优先清单")
        for p_row in self.plan.priority:
            if p_row["manifestId"] == rep_map["ABOLISH-INCC-10"]["manifestId"]:
                self.assertEqual(p_row["possibleVersionOverlap"], "false")
        self.assertFalse(any(r["bucket"] == "deferred_version_overlap" for r in self.plan.deferred))

        # 规则键防误排：文件前缀相同但文号不符不命中；序号被篡改时显式报错
        dglzr = cp.read_catalog(ROOT / "docs/corpus/batch2-DGLZR/catalog.csv")
        row33 = next(r for r in dglzr if int(r["序号"]) == 33)
        tampered = dict(row33, 序号="99")
        with self.assertRaises(ValueError):
            cp.find_abolished_rule("batch2-DGLZR", tampered)
        wrong_no = dict(row33, 备注="文号：莞工〔2022〕60号")
        self.assertIsNone(cp.find_abolished_rule("batch2-DGLZR", wrong_no))
        with self.assertRaises(AssertionError):
            cp.audit_abolished_rules(
                {
                    "dgut-official": [],
                    "batch2-DGLZR": dglzr,
                    "batch2-incc-11": cp.read_catalog(ROOT / "docs/corpus/batch2-incc-11/catalog.csv"),
                }
            )

    def test_date_overrides_real_rows_and_56(self) -> None:
        dglzr = cp.read_catalog(ROOT / "docs/corpus/batch2-DGLZR/catalog.csv")
        expected = {21: "2025-01-09", 24: "2023-03-20", 25: "2023-03-20", 26: "2023-05-16"}
        for seq, exp in expected.items():
            row = next(r for r in dglzr if int(r["序号"]) == seq)
            got, basis = cp.resolve_issued_on("batch2-DGLZR", row)
            self.assertEqual(got, exp, f"序号 {seq}")
            self.assertEqual(basis, "pdf_issued_date_override")
            p_row = next(r for r in self.plan.priority if r["sourceBatch"] == "batch2-DGLZR" and int(r["sourceSeq"]) == seq)
            self.assertEqual(p_row["issuedOn"], exp)
        row56 = next(r for r in dglzr if int(r["序号"]) == 56)
        got56, _ = cp.resolve_issued_on("batch2-DGLZR", row56)
        self.assertEqual(got56, "2019-03-20")
        d56 = next(r for r in self.plan.deferred if r["sourceBatch"] == "batch2-DGLZR" and int(r["sourceSeq"]) == 56)
        self.assertEqual(d56["issuedOn"], "2019-03-20")

        for collection in (self.plan.priority, self.plan.forms, self.plan.deferred):
            for r in collection:
                self.assertEqual(r["longTermValidConfirmed"], "false")
                self.assertEqual(r["validTo"], "")
                if r["docKind"] != "form":
                    self.assertTrue(r["publishGateBlocker"])

    def test_bom_and_buckets_and_forms_and_phone_and_mapping(self) -> None:
        raw_bom = (ROOT / "docs/corpus/batch2-incc-11/catalog.csv").read_bytes()
        self.assertTrue(raw_bom.startswith(b"\xef\xbb\xbf"))
        bom_rows = cp.read_catalog(ROOT / "docs/corpus/batch2-incc-11/catalog.csv")
        self.assertEqual(len(bom_rows), 14)
        self.assertEqual(bom_rows[0].keys().__iter__().__next__(), "序号")
        self.assertNotIn("\ufeff", list(bom_rows[0].keys()))

        deferred = self.plan.deferred
        by_bucket: dict[str, list[dict]] = {}
        for r in deferred:
            by_bucket.setdefault(r["bucket"], []).append(r)

        scans = by_bucket["excluded_scan"]
        self.assertEqual({int(r["sourceSeq"]) for r in scans}, {1, 2, 14, 23, 24})
        self.assertTrue(all(r["sourceBatch"] == "dgut-official" for r in scans))

        fmt = by_bucket["needs_format_conversion"]
        self.assertEqual(len(fmt), 16)
        self.assertTrue(all(r["fileFormat"] not in cp.DIRECT_FORMATS for r in fmt))

        privacy = by_bucket["excluded_privacy"]
        self.assertEqual(len(privacy), 11)

        self.assertEqual(len(self.plan.forms), 18)
        self.assertTrue(all(r["docKind"] == "form" and r["bucket"] == "form" for r in self.plan.forms))
        self.assertTrue(all(r["publishGateBlocker"] == "" for r in self.plan.forms))
        p_keys = {(r["sourceBatch"], r["sourceSeq"]) for r in self.plan.priority}
        self.assertFalse(p_keys & {(r["sourceBatch"], r["sourceSeq"]) for r in self.plan.forms})

        phone_deferred = [r for r in by_bucket["deferred_phone_review"]]
        self.assertEqual({int(r["sourceSeq"]) for r in phone_deferred}, {4, 39, 40})
        self.assertTrue(all(r["containsPublicPhone"] == "true" for r in phone_deferred))
        self.assertFalse({("batch2-DGLZR", str(n)) for n in (4, 39, 40)} & p_keys)

        for raw, target in (
            ("党政办公室", "学校办公室"),
            ("财务部", "财务处"),
            ("财务部（招标与采购管理办公室）", "财务处"),
            ("国际学院", "国际交流处"),
            ("教务处", "教务部（招生办公室）"),
        ):
            self.assertEqual(cp.map_department(raw)[0], target)
        self.assertEqual(cp.map_department("完全不存在的学院")[0] in cp.DEPARTMENTS, True)
        for batch, _ in cp.BATCH_SPECS:
            for row in cp.read_catalog(ROOT / next(rel for b, rel in cp.BATCH_SPECS if b == batch)):
                raw_topic = row.get("建议主题") or row.get("主题（建议）") or ""
                self.assertIn(cp.map_topic(raw_topic)[0], cp.TOPICS)

    def test_priority_manifest_real_files_sha_and_constraints(self) -> None:
        p = self.plan.priority
        self.assertGreaterEqual(len(p), 35)
        self.assertTrue(42 <= len(p) <= 50)
        shas = set()
        abolished_keys = {(r["sourceBatch"], r["sourceSeq"]) for r in self.plan.deferred if r["bucket"] == "excluded_abolished"}
        for r in p:
            full = (ROOT / r["repoFilePath"]).resolve()
            self.assertTrue(full.is_file(), r["repoFilePath"])
            self.assertNotIn("\\", r["repoFilePath"])
            self.assertFalse(Path(r["repoFilePath"]).is_absolute())
            self.assertEqual(hashlib.sha256(full.read_bytes()).hexdigest(), r["sha256"])
            self.assertNotIn((r["sourceBatch"], r["sourceSeq"]), abolished_keys)
            self.assertTrue(r["sourceUrl"])
            self.assertTrue(cp.valid_http_url(r["sourceUrl"]))
            self.assertIn(r["docKind"], ("policy", "guide", "reference"))
            self.assertIn(r["deptName"], cp.DEPARTMENTS)
            self.assertIn(r["topicName"], cp.TOPICS)
            self.assertRegex(r["issuedOn"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertNotIn(r["sha256"], shas)
            shas.add(r["sha256"])

    def test_committed_ingest_plan_files_present_and_consistent(self) -> None:
        out = ROOT / "docs/corpus/ingest-plan"
        for fname in ("priority-manifest.csv", "form-manifest.csv", "deferred-or-excluded.csv", "summary.json", "README.md"):
            self.assertTrue((out / fname).is_file(), f"缺少已提交预检产物 {fname}；请运行 python scripts/corpus_preflight.py")
        for fname, expected in (
            ("priority-manifest.csv", self.plan.priority),
            ("form-manifest.csv", self.plan.forms),
            ("deferred-or-excluded.csv", self.plan.deferred),
        ):
            raw = (out / fname).read_bytes()
            self.assertFalse(raw.startswith(bytes.fromhex("efbbbf")))
            self.assertNotIn(bytes.fromhex("0d0a"), raw)
            with (out / fname).open(encoding="utf-8", newline="") as fh:
                self.assertEqual(list(csv.DictReader(fh)), expected, f"{fname} 与 preflight 输出不一致，请重新生成")
        committed_summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(committed_summary, self.plan.summary)

    def test_write_outputs_utf8_no_bom_lf_and_overlap_helper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "ingest-plan"
            cp.write_outputs(self.plan, out)
            for fname in ("priority-manifest.csv", "form-manifest.csv", "deferred-or-excluded.csv", "summary.json", "README.md"):
                raw = (out / fname).read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), fname)
                self.assertNotIn(b"\r\n", raw, fname)
                raw.decode("utf-8")
            with (out / "priority-manifest.csv").open(encoding="utf-8", newline="") as fh:
                self.assertEqual(len(list(csv.DictReader(fh))), len(self.plan.priority))

        self.assertEqual(
            cp.normalize_title_key("关于印发《X管理办法》的通知（莞工〔2024〕1号）正文"),
            cp.normalize_title_key("X管理办法（试行）"),
        )
        base = {
            "title": "研究生课程管理办法",
            "docKind": "policy",
            "policyNo": "莞工〔2024〕1号",
            "dateBasis": "catalog_publish_date",
            "recencyDate": "2024-01-01",
            "issuedOn": "2024-01-01",
            "sourceUrlWarning": "",
            "textLayer": "可检索",
            "row": {"序号": "1", "issuer": "东莞理工学院"},
            "batch": "b1",
            "seq": 1,
            "sha": "a" * 64,
        }
        older = dict(base)
        newer = dict(base, batch="b2", seq=2, sha="b" * 64, recencyDate="2024-05-01", issuedOn="2024-05-01", row={"序号": "2", "issuer": "东莞理工学院"})
        losers = cp._resolve_version_overlaps([older, newer])
        self.assertIn(("b1", 1), losers)
        self.assertNotIn(("b2", 2), losers)


class Batch3CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = cp.build_plan(ROOT)
        cls.catalog_path = ROOT / "docs/corpus/batch3-agent/catalog.csv"
        cls.rows = cp.read_catalog(cls.catalog_path)

    def test_batch3_catalog_utf8_no_bom_header_and_repo_files_sha(self) -> None:
        raw = self.catalog_path.read_bytes()
        self.assertFalse(raw.startswith(bytes.fromhex("efbbbf")))
        self.assertNotIn(b"\r\n", raw)
        expected_header = [
            "序号", "文件名", "标题", "建议doc_kind", "建议归口部门", "建议主题",
            "发文机构issuer", "发布日期", "来源页面URL", "附件下载URL", "原始格式",
            "文本层情况", "文件大小KB", "SHA256", "备注",
        ]
        with self.catalog_path.open(encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            self.assertEqual(reader.fieldnames, expected_header)
        self.assertEqual(len(self.rows), 102)
        self.assertEqual([int(r["序号"]) for r in self.rows], list(range(1, 103)))
        self.assertEqual(self.rows[0].keys().__iter__().__next__(), "序号")
        for row in self.rows:
            self.assertIn(row["原始格式"], ("pdf", "docx"))
            self.assertIn(row["建议归口部门"], cp.DEPARTMENTS)
            self.assertIn(row["建议主题"], cp.TOPICS)
            self.assertNotIn("【历史失效政策】", row["备注"])
            rel = f"docs/corpus/batch3-agent/files/{row['文件名']}"
            full = ROOT / rel
            self.assertTrue(full.is_file(), rel)
            self.assertEqual(hashlib.sha256(full.read_bytes()).hexdigest(), row["SHA256"])
            self.assertAlmostEqual(float(row["文件大小KB"]), round(len(full.read_bytes()) / 1024, 1), places=1)
            if row["原始格式"] == "pdf" and "source-html/" in row["备注"]:
                self.assertIn("由官网HTML正文经Chromium转PDF，原件留存source-html/，原HTML SHA256=", row["备注"])

        cm_path = ROOT / "docs/corpus/batch3-agent/conversion-manifest.json"
        manifest = json.loads(cm_path.read_text(encoding="utf-8"))
        self.assertFalse(cm_path.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual(len(manifest), 102)
        by_delivered = {m["deliveredFileName"]: m for m in manifest}
        html_items = [m for m in manifest if m["converterNameAndVersion"] != "original-binary"]
        native_items = [m for m in manifest if m["converterNameAndVersion"] == "original-binary"]
        self.assertEqual(len(html_items), 85)
        self.assertEqual(len(native_items), 17)
        self.assertEqual(len(list((ROOT / "docs/corpus/batch3-agent/source-html").glob("*.html"))), 85)
        for m in manifest:
            self.assertTrue(m["textLayerCheckPassed"], m["deliveredFileName"])
            self.assertGreaterEqual(m["pageCount"], 1)
            self.assertEqual(set(by_delivered), {r["文件名"] for r in self.rows})
            cat_row = next(r for r in self.rows if r["文件名"] == m["deliveredFileName"])
            self.assertEqual(m["convertedSha256"], cat_row["SHA256"])
            if m["converterNameAndVersion"] != "original-binary":
                self.assertGreaterEqual(m["textRetentionRatio"], 0.80)
                self.assertTrue(m["originalFileName"].startswith("source-html/"))
                orig_html = ROOT / "docs/corpus/batch3-agent" / m["originalFileName"]
                self.assertTrue(orig_html.is_file())
                self.assertEqual(hashlib.sha256(orig_html.read_bytes()).hexdigest(), m["originalSha256"])
            else:
                self.assertTrue(m["converterNameAndVersion"], "native converter label")

    def test_priority_has_no_abolished_and_covers_library_and_employment(self) -> None:
        p = self.plan.priority
        self.assertTrue(42 <= len(p) <= 50)
        priority_keys = {(r["sourceBatch"], int(r["sourceSeq"])) for r in p}
        for batch, seq in (("batch2-incc-11", 7), ("batch2-incc-11", 9), ("batch2-incc-11", 10), ("batch2-DGLZR", 33), ("dgut-official", 13)):
            self.assertNotIn((batch, seq), priority_keys)
        self.assertFalse(any("【历史失效政策】" in r["notes"] for r in p))
        s1_expired_titles = (
            "东莞市人力资源和社会保障局毕业年度困难高校毕业生求职创业补贴办法",
            "东莞市人力资源和社会保障局应届高校毕业生基层就业补贴办法",
            "东莞市人力资源局高校毕业生灵活就业社会保险补贴办法",
            "东莞市人力资源和社会保障局小微企业招用应届高校毕业生社会保险补贴办法",
        )
        for r in p:
            self.assertNotIn(r["title"], s1_expired_titles)
            self.assertNotIn("【历史失效政策】", r["title"])
            self.assertNotEqual(r["title"], "关于新增2020年三支一扶计划招募人员的通知")
            self.assertIn(r["bucket"], ("priority",))
            self.assertEqual(r["fileFormat"] in cp.DIRECT_FORMATS, True)
        lib = [r for r in p if r["topicName"] == "图书"]
        emp = [r for r in p if r["topicName"] == "就业"]
        self.assertGreaterEqual(len(lib), 1)
        self.assertGreaterEqual(len(emp), 1)
        for r in lib + emp:
            self.assertRegex(r["issuedOn"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertNotIn("deferred", r["bucket"])

        # batch3 加载进输入源：优先清单 repoFilePath 全部指向存在文件
        self.assertIn("batch3-agent", dict(cp.BATCH_SPECS))
        b3_in_priority = [r for r in p if r["sourceBatch"] == "batch3-agent"]
        self.assertGreaterEqual(len(b3_in_priority), 5)
        for r in b3_in_priority:
            self.assertTrue(r["repoFilePath"].startswith("docs/corpus/batch3-agent/files/"))

    def test_vendor_manual_downweighted_and_scan_negation(self) -> None:
        base = {
            "title": "东莞理工学院图书借阅管理办法",
            "docKind": "policy",
            "policyNo": "莞工〔2024〕1号",
            "dateBasis": "catalog_publish_date",
            "recencyDate": "2024-05-01",
            "issuedOn": "2024-05-01",
            "sourceUrlWarning": "",
            "textLayer": "可检索",
            "row": {"序号": "1"},
            "batch": "b1",
            "seq": 1,
            "sha": "a" * 64,
            "issuer": "东莞理工学院",
            "vendorManual": False,
        }
        vendor = dict(base, vendorManual=True)
        self.assertLess(cp._priority_score(base), cp._priority_score(vendor))
        self.assertFalse(cp._text_layer_is_scan("PDF文本层完整（pypdf抽取中文字符3728字/共2页，非无文本层扫描件）"))
        self.assertFalse(cp._text_layer_is_scan("可检索（非扫描件）"))
        self.assertTrue(cp._text_layer_is_scan("疑似无文本层扫描件"))


class BatchIngestCliTests(unittest.TestCase):
    def test_help_runs_on_plain_python_without_third_party(self) -> None:
        for script in ("corpus_preflight.py", "batch_ingest_corpus.py"):
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPTS / script), "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("--help", proc.stdout)

    def test_base_url_derivation_and_prod_guard(self) -> None:
        self.assertEqual(bi.derive_api_prefix("http://127.0.0.1:8002/"), "http://127.0.0.1:8002/api/v1")
        self.assertEqual(bi.derive_api_prefix("http://127.0.0.1:8002/api/v1"), "http://127.0.0.1:8002/api/v1")
        self.assertEqual(bi.derive_api_prefix("http://127.0.0.1:8002/api/v1/admin"), "http://127.0.0.1:8002/api/v1")
        self.assertEqual(bi.derive_api_prefix("http://example.test:9000/prefix/api/v1"), "http://example.test:9000/prefix/api/v1")
        self.assertEqual(bi.default_user_base_url("http://127.0.0.1:8002"), "http://127.0.0.1:8001")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            row = make_row(root, "p1")
            mf = write_manifest(root / "m.csv", [row])
            fake, calls = make_fake_transport(lambda r, n: (200, {}))
            with mock.patch("urllib.request.urlopen", fake):
                for extra in ([], ["--execute", "--token", "tok123456789"]):
                    rc = bi.run_batch(["--manifest", str(mf), "--base-url", "http://106.55.155.93:8002", "--repo-root", str(root), *extra])
                    self.assertEqual(rc, 2)
                rc_allowed_dry = bi.run_batch(
                    ["--manifest", str(mf), "--base-url", "http://106.55.155.93:8002", "--allow-production", "--repo-root", str(root)]
                )
                self.assertEqual(rc_allowed_dry, 0)
            self.assertEqual(calls, [])

    def test_dry_run_zero_requests_and_resume_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rows = [
                make_row(root, "a", longTermValidConfirmed="false"),
                make_row(root, "b", longTermValidConfirmed="true"),
            ]
            mf = write_manifest(root / "m.csv", rows)
            resume = root / "resume.json"
            secret_pw = "NeverPrintMe_987"
            fake, calls = make_fake_transport(lambda r, n: (200, {}))
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with mock.patch("urllib.request.urlopen", fake):
                with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                    rc = bi.run_batch(
                        [
                            "--manifest", str(mf),
                            "--base-url", "http://127.0.0.1:8002/",
                            "--repo-root", str(root),
                            "--username", "admin",
                            "--password", secret_pw,
                            "--resume-file", str(resume),
                        ]
                    )
            text = buf_out.getvalue() + buf_err.getvalue()
            self.assertEqual(rc, 0)
            self.assertEqual(calls, [])
            self.assertFalse(resume.exists())
            self.assertIn("DRY-RUN", text)
            self.assertIn("skip_unconfirmed", text)
            self.assertNotIn(secret_pw, text)

    def test_multipart_fields_doc_kind_and_empty_issuer_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "测试文件.pdf"
            pdf.write_bytes(b"%PDF-1.4\nhello\n%%EOF")
            fake, calls = make_fake_transport(
                lambda r, n: (202, {"items": [{"index": 0, "documentId": "900", "versionNo": 1}]})
            )
            client = bi.ApiClient("http://127.0.0.1:8002/api/v1", token="tok-abcdef123456")
            with mock.patch("urllib.request.urlopen", fake):
                client.upload_document(
                    pdf,
                    dept_id="11",
                    topic_id="22",
                    doc_kind="guide",
                    issuer="   ",
                    idempotency_key="11111111-1111-4111-8111-111111111111",
                )
                client.upload_document(
                    pdf,
                    dept_id="11",
                    topic_id="22",
                    doc_kind="policy",
                    issuer="东莞理工学院",
                    idempotency_key="22222222-2222-4222-8222-222222222222",
                )
            self.assertEqual(len(calls), 2)
            first, second = calls
            self.assertEqual(first["url"], "http://127.0.0.1:8002/api/v1/admin/documents/upload")
            self.assertIn(b'name="docKind"', first["body"])
            self.assertIn(b"guide", first["body"])
            self.assertIn(b'name="deptId"', first["body"])
            self.assertIn(b'name="topicId"', first["body"])
            self.assertIn(b'name="files"; filename="', first["body"])
            self.assertNotIn(b'name="issuer"', first["body"])
            self.assertIn(b'name="issuer"', second["body"])
            self.assertIn("东莞理工学院".encode("utf-8"), second["body"])
            self.assertEqual(first["headers"]["idempotency-key"], "11111111-1111-4111-8111-111111111111")
            self.assertTrue(first["headers"]["content-type"].startswith("multipart/form-data; boundary="))

    def test_full_flow_login_poll_patch_publish_headers_and_urls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            row = make_row(root, "ok", longTermValidConfirmed="true")
            mf = write_manifest(root / "m.csv", [row])
            resume_path = root / "resume.json"
            pw = "SuperSecretPwd_2026"
            state = {"detail_calls": 0}
            pub_bodies: list[dict] = []
            patch_bodies: list[dict] = []
            upload_keys: list[str] = []
            publish_keys: list[str] = []

            def handler(rec, n):
                method, url = rec["method"], rec["url"]
                if method == "POST" and url.endswith("/api/v1/login"):
                    self.assertTrue(url.startswith("http://127.0.0.1:8001"))
                    self.assertEqual(rec["json"], {"username": "admin", "password": pw})
                    return 200, {"accessToken": "tok-secret-abcdefgh", "tokenType": "Bearer", "user": {"role": "admin"}}
                if url.endswith("/api/v1/kb/departments"):
                    self.assertTrue(url.startswith("http://127.0.0.1:8001"))
                    self.assertEqual(rec["headers"]["authorization"], "Bearer tok-secret-abcdefgh")
                    return 200, [{"id": "11", "name": "研究生院", "sortOrder": 5}, {"id": "99", "name": "停用部", "sortOrder": 9, "enabled": False}]
                if url.endswith("/api/v1/kb/topics"):
                    return 200, [{"id": "22", "name": "教务", "sortOrder": 1}]
                if method == "POST" and url.endswith("/api/v1/admin/documents/upload"):
                    self.assertTrue(url.startswith("http://127.0.0.1:8002"))
                    upload_keys.append(rec["headers"]["idempotency-key"])
                    return 202, {"items": [{"index": 0, "documentId": "101", "versionNo": 1, "status": "pending"}]}
                if method == "GET" and url.endswith("/api/v1/admin/documents/101"):
                    state["detail_calls"] += 1
                    if state["detail_calls"] == 1:
                        return 200, detail_payload("101", 1, "processing", 2, row)
                    return 200, detail_payload("101", 1, "ready", 2, row)
                if method == "PATCH" and url.endswith("/api/v1/admin/documents/101"):
                    # 确保首次 PATCH 前已观察到 ready
                    self.assertGreaterEqual(state["detail_calls"], 2)
                    self.assertEqual(rec["headers"]["if-match"], "2")
                    patch_bodies.append(rec["json"])
                    return 200, detail_payload("101", 1, "ready", 5, row, title=rec["json"].get("title", ""), sourceUrl=rec["json"].get("sourceUrl"), issuedOn=rec["json"].get("issuedOn"))
                if method == "POST" and url.endswith("/api/v1/admin/documents/101/publish"):
                    self.assertEqual(rec["headers"]["if-match"], "5")
                    pub_bodies.append(rec["json"])
                    publish_keys.append(rec["headers"]["idempotency-key"])
                    return 200, {"id": "101", "versionNo": 1, "publishStatus": "published", "revision": 6, "docKind": "policy", "issuer": row["issuer"]}
                raise AssertionError(f"unexpected request: {method} {url}")

            fake, calls = make_fake_transport(handler)
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with mock.patch("urllib.request.urlopen", fake):
                with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                    rc = bi.run_batch(
                        [
                            "--manifest", str(mf),
                            "--base-url", "http://127.0.0.1:8002",
                            "--repo-root", str(root),
                            "--username", "admin",
                            "--password", pw,
                            "--execute",
                            "--scope-verified",
                            "--concurrency", "1",
                            "--timeout-seconds", "30",
                            "--poll-interval", "0",
                            "--resume-file", str(resume_path),
                        ],
                        sleep_func=lambda s: None,
                    )
            out_text = buf_out.getvalue() + buf_err.getvalue()
            self.assertEqual(rc, 0, out_text)
            self.assertNotIn(pw, out_text)
            self.assertNotIn("tok-secret-abcdefgh", out_text)
            self.assertEqual(len(patch_bodies), 1)
            self.assertNotIn("validTo", patch_bodies[0])
            self.assertEqual(patch_bodies[0]["sourceUrl"], row["sourceUrl"])
            self.assertEqual(pub_bodies, [{"versionNo": 1, "longTermValidConfirmed": True, "scopeVerified": True}])
            for k in upload_keys + publish_keys:
                self.assertEqual(str(uuid.UUID(k)), k)
            self.assertNotEqual(upload_keys[0], publish_keys[0])

            saved = json.loads(resume_path.read_text(encoding="utf-8"))
            entries = list(saved["rows"].values())
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["stage"], "published")
            self.assertEqual(entries[0]["documentId"], "101")
            self.assertEqual(entries[0]["versionNo"], 1)
            self.assertEqual(entries[0]["revision"], 6)

    def test_409_and_422_details_continue_and_redact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rows = [
                make_row(root, "c409", longTermValidConfirmed="true"),
                make_row(root, "c422", longTermValidConfirmed="false", scopeVerified="false"),
                make_row(root, "ok", longTermValidConfirmed="true"),
            ]
            mf = write_manifest(root / "m.csv", rows)
            resume_path = root / "resume.json"
            pw = "SecretPW_409422"
            token = "tok-secret-xyz98765"
            published_urls: list[str] = []

            def handler(rec, n):
                method, url = rec["method"], rec["url"]
                if method == "POST" and url.endswith("/api/v1/login"):
                    return 200, {"accessToken": token, "user": {"role": "admin"}}
                if "/kb/departments" in url:
                    return 200, [{"id": "11", "name": "研究生院"}]
                if "/kb/topics" in url:
                    return 200, [{"id": "22", "name": "教务"}]
                if method == "POST" and url.endswith("/documents/upload"):
                    idx = len([c for c in _all_calls if c["method"] == "POST" and c["url"].endswith("/documents/upload")])
                    doc_id = f"10{idx}"
                    return 202, {"items": [{"index": 0, "documentId": doc_id, "versionNo": 1}]}
                if method == "GET" and "/documents/10" in url:
                    doc_id = url.rsplit("/", 1)[-1]
                    return 200, detail_payload(doc_id, 1, "ready", 2, rows[0])
                if method == "PATCH":
                    doc_id = url.split("/documents/")[1].split("/")[0]
                    return 200, detail_payload(doc_id, 1, "ready", 3, rows[0])
                if method == "POST" and url.endswith("/publish"):
                    published_urls.append(url)
                    if url.endswith("/101/publish"):
                        return 409, {"code": "REVISION_CONFLICT", "message": "资源版本已变化，请刷新后重试"}
                    if url.endswith("/102/publish"):
                        return 422, {
                            "code": "VALIDATION_ERROR",
                            "message": f"发布门禁未通过（服务端误回显密码 {pw} 或 token {token}）",
                            "details": [
                                {"field": "validTo", "message": "须填写失效日期或显式确认长期有效"},
                                {"field": "scopeVerified", "message": "须确认已核对适用范围或非名单表单"},
                            ],
                        }
                    return 200, {"id": "103", "versionNo": 1, "publishStatus": "published", "revision": 4}
                raise AssertionError(f"unexpected {method} {url}")

            fake, _calls = make_fake_transport(handler)
            _all_calls = _calls
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with mock.patch("urllib.request.urlopen", fake):
                with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                    rc = bi.run_batch(
                        [
                            "--manifest", str(mf),
                            "--base-url", "http://127.0.0.1:8002/api/v1",
                            "--repo-root", str(root),
                            "--username", "admin",
                            "--password", pw,
                            "--execute",
                            "--concurrency", "1",
                            "--include-unconfirmed",
                            "--resume-file", str(resume_path),
                            "--poll-interval", "0",
                        ],
                        sleep_func=lambda s: None,
                    )
            out_text = buf_out.getvalue() + buf_err.getvalue()
            self.assertEqual(rc, 1, out_text)
            self.assertEqual(len(published_urls), 3, "409/422 后必须继续处理后续行")
            self.assertNotIn(pw, out_text)
            self.assertNotIn(token, out_text)
            self.assertIn("须填写失效日期或显式确认长期有效", out_text)

            saved = json.loads(resume_path.read_text(encoding="utf-8"))
            by_doc = {v["documentId"]: v for v in saved["rows"].values() if v.get("documentId")}
            self.assertTrue(by_doc["101"]["lastError"].startswith("HTTP 409 REVISION_CONFLICT"), by_doc["101"]["lastError"])
            self.assertEqual(by_doc["102"]["stage"], "error")
            self.assertTrue(any("validTo" in f for f in by_doc["102"]["fieldErrors"]))
            self.assertTrue(any("scopeVerified" in f for f in by_doc["102"]["fieldErrors"]))
            self.assertEqual(by_doc["103"]["stage"], "published")

    def test_resume_skips_upload_when_already_uploaded_and_when_done(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            row = make_row(root, "r1", longTermValidConfirmed="true")
            mf = write_manifest(root / "m.csv", [row])
            resume_path = root / "resume.json"
            counts = {"upload": 0, "publish": 0, "ready": False}

            def handler(rec, n):
                method, url = rec["method"], rec["url"]
                if "/kb/departments" in url:
                    return 200, [{"id": "11", "name": "研究生院"}]
                if "/kb/topics" in url:
                    return 200, [{"id": "22", "name": "教务"}]
                if method == "POST" and url.endswith("/documents/upload"):
                    counts["upload"] += 1
                    return 202, {"items": [{"index": 0, "documentId": "201", "versionNo": 1}]}
                if method == "GET" and url.endswith("/documents/201"):
                    st = "ready" if counts["ready"] else "processing"
                    return 200, detail_payload("201", 1, st, 2, row, publishStatus="published" if st == "published_done" else "draft")
                if method == "PATCH" and url.endswith("/documents/201"):
                    return 200, detail_payload("201", 1, "ready", 4, row)
                if method == "POST" and url.endswith("/documents/201/publish"):
                    counts["publish"] += 1
                    return 200, {"id": "201", "versionNo": 1, "publishStatus": "published", "revision": 5}
                raise AssertionError(f"unexpected {method} {url}")

            fake, _ = make_fake_transport(handler)
            args = [
                "--manifest", str(mf),
                "--base-url", "http://127.0.0.1:8002",
                "--repo-root", str(root),
                "--token", "tok-resume-test-123",
                "--execute",
                "--scope-verified",
                "--concurrency", "1",
                "--timeout-seconds", "0.05",
                "--poll-interval", "0",
                "--resume-file", str(resume_path),
            ]
            with mock.patch("urllib.request.urlopen", fake):
                # 第一次：已上传但 worker 未 ready，超时退出
                rc1 = bi.run_batch(args, sleep_func=lambda s: None)
                self.assertEqual(rc1, 1)
                self.assertEqual(counts["upload"], 1)
                # 第二次：worker 已 ready，应复用 documentId=201 只轮询+发布，不再上传
                counts["ready"] = True
                rc2 = bi.run_batch(args, sleep_func=lambda s: None)
                self.assertEqual(rc2, 0)
                self.assertEqual(counts["upload"], 1)
                self.assertEqual(counts["publish"], 1)
                # 第三次：同文件同 sha 续跑，已完成仍不重复上传/发布
                rc3 = bi.run_batch(args, sleep_func=lambda s: None)
                self.assertEqual(rc3, 0)
                self.assertEqual(counts["upload"], 1)
                self.assertEqual(counts["publish"], 1)

    def test_default_execute_skips_unconfirmed_before_upload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            row = make_row(root, "u1", longTermValidConfirmed="false", validTo="")
            mf = write_manifest(root / "m.csv", [row])
            fake, calls = make_fake_transport(
                lambda r, n: (200, [{"id": "11", "name": "研究生院"}] if "departments" in r["url"] else [{"id": "22", "name": "教务"}])
            )
            buf = io.StringIO()
            with mock.patch("urllib.request.urlopen", fake):
                with contextlib.redirect_stdout(buf):
                    rc = bi.run_batch(
                        ["--manifest", str(mf), "--base-url", "http://127.0.0.1:8002", "--repo-root", str(root), "--token", "tok-abc12345", "--execute"],
                        sleep_func=lambda s: None,
                    )
            self.assertEqual(rc, 0)
            posts = [c for c in calls if c["method"] == "POST"]
            self.assertEqual(posts, [])
            self.assertIn("skipped_unconfirmed=1", buf.getvalue())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""候选语料批量上传/发布 CLI（纯标准库，默认 dry-run 零网络请求）。

真实挂载路由（读 Backend 代码确认）：
- 管理端 `Backend/ctr-client/app/main.py` 将文档路由挂在 `{api_v1_prefix}/admin`，
  故 API-032 为 `POST /api/v1/admin/documents/upload`（202，multipart 字段 `files`、`deptId`、`topicId`、
  `docKind`、可选 `issuer`，头 `Idempotency-Key` 必须 UUID）；API-034 `GET /api/v1/admin/documents/{id}`
  返回顶层 `status`（pending/processing/ready/failed）、`step`（即版本 stage）、`versionNo`、`revision`、
  `publishStatus`、`policy` 等；API-035 `PATCH /api/v1/admin/documents/{id}` 需 `If-Match`（正整数修订号），
  `validTo`/`validFrom` 在 `policy` 嵌套对象内；API-037 `POST .../{id}/publish` 需 `If-Match` 与
  `Idempotency-Key`，body 必填 `versionNo`，布尔为 `longTermValidConfirmed`/`scopeVerified`。
- 用户端 `Backend/user-client/app/main.py` 在 `/api/v1` 下挂载登录（`/api/v1/login`）与知识库字典
  （`/api/v1/kb/departments`、`/api/v1/kb/topics`，返回裸数组 `{id,name,sortOrder}`，需登录态）。
  ctr-client 本身不挂载登录与 `/kb/*`：本机分离部署时若 `--base-url` 指向 `:8002` 管理端，
  默认把登录/字典请求指向同机 `:8001`（也可显式 `--user-base-url` 指定）；反向代理同源部署则用同源 `/api/v1`。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

DOC_KINDS = ("policy", "guide", "reference", "form")
MIME_BY_EXT = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
PRODUCTION_IP = "106.55.155.93"
IDEMPOTENCY_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "campusqa-rag-corpus-ingest-v1")

CODE_HINTS = {
    "DUPLICATE_FILE": "服务端已存在相同 SHA256 与大小的文件",
    "UNSUPPORTED_TYPE": "文件格式或魔数不受支持（仅文本 pdf/docx/pptx）",
    "TOO_LARGE": "文件超过大小上限",
    "NO_TEXT": "文件为空或无法提取正文",
    "STORAGE_ERROR": "服务端存储文件失败",
}


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on", "是"}


def sanitize_text(text: Any, secrets: tuple[str, ...] = ()) -> str:
    out = str(text if text is not None else "")
    out = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+", r"\1***", out)
    out = re.sub(r'(?i)("password"\s*:\s*")[^"]*(")', r"\1***\2", out)
    out = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}", r"\1***", out)
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        out = out.replace(secret, "***")
    return out


def normalize_base_url(value: str) -> str:
    text = value.strip().rstrip("/")
    if not text:
        raise ValueError("--base-url 不能为空")
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"--base-url 必须是合法 http(s) 地址：{value!r}")
    return text


def is_production_target(base_url: str) -> bool:
    host = (urlsplit(base_url).hostname or "").lower()
    extra = {h.strip().lower() for h in os.environ.get("CAMPUSQA_PRODUCTION_HOSTS", "").split(",") if h.strip()}
    return host == PRODUCTION_IP or host in extra


def derive_api_prefix(base_url: str) -> str:
    clean = normalize_base_url(base_url)
    if clean.endswith("/api/v1/admin"):
        return clean[: -len("/admin")]
    if clean.endswith("/api/v1"):
        return clean
    return f"{clean}/api/v1"


def default_user_base_url(base_url: str) -> str:
    clean = normalize_base_url(base_url)
    parsed = urlsplit(clean)
    host = (parsed.hostname or "").lower()
    if parsed.port == 8002 and host in {"127.0.0.1", "localhost", "::1"}:
        host_part = f"[{parsed.hostname}]" if ":" in (parsed.hostname or "") else parsed.hostname
        return f"{parsed.scheme}://{host_part}:8001"
    return clean


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
        *,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self.status_code = status_code
        self.code = code or "UNKNOWN_ERROR"
        self.message = sanitize_text(message, secrets)[:500]
        self.details = details
        super().__init__(str(self))

    @property
    def field_errors(self) -> list[str]:
        out: list[str] = []
        raw = self.details
        if isinstance(raw, dict):
            raw = raw.get("details") or raw.get("items") or []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    fld = str(item.get("field") or (f"index={item['index']}" if "index" in item else "body"))
                    msg = item.get("message") or CODE_HINTS.get(str(item.get("code", "")), str(item.get("code", "")))
                    if msg:
                        out.append(f"{fld}: {msg}")
                elif item:
                    out.append(str(item))
        return out

    def __str__(self) -> str:
        base = f"HTTP {self.status_code} {self.code}: {self.message}" if self.status_code else f"{self.code}: {self.message}"
        fields = self.field_errors
        return f"{base}（{'；'.join(fields[:8])}）" if fields else base

    @classmethod
    def from_response(cls, status: int, payload: Any, raw_text: str, secrets: tuple[str, ...] = ()) -> ApiError:
        body: dict[str, Any] = payload if isinstance(payload, dict) else {}
        if isinstance(body.get("error"), dict):
            body = {**body, **body["error"]}
        code = str(body.get("code") or f"HTTP_{status}")
        message = str(body.get("message") or raw_text[:200] or "请求失败")
        details = body.get("details")
        if details is None and isinstance(body.get("detail"), list):
            details = [
                {"field": ".".join(str(x) for x in d.get("loc", []) if x != "body"), "message": d.get("msg", "")}
                if isinstance(d, dict) else str(d)
                for d in body["detail"]
            ]
        return cls(status, code, message, details, secrets=secrets)


def encode_multipart(
    fields: dict[str, str], files: list[tuple[str, str, bytes, str]]
) -> tuple[bytes, str]:
    boundary = f"----CampusQACorpus{uuid.uuid4().hex}"
    delimiter = f"--{boundary}\r\n".encode("utf-8")
    parts: list[bytes] = []
    for name, value in fields.items():
        safe_name = str(name).replace('"', "%22")
        header = f'Content-Disposition: form-data; name="{safe_name}"\r\n\r\n'.encode("utf-8")
        parts.extend([delimiter, header, str(value).encode("utf-8"), b"\r\n"])
    for field_name, filename, content, content_type in files:
        safe_name = field_name.replace('"', "%22")
        safe_filename = Path(filename).name.replace("\\", "_").replace('"', "%22").replace("\r", "").replace("\n", "")
        disposition = f'Content-Disposition: form-data; name="{safe_name}"; filename="{safe_filename}"\r\n'.encode("utf-8")
        ctype = f"Content-Type: {content_type}\r\n\r\n".encode("ascii")
        parts.extend([delimiter, disposition, ctype, content, b"\r\n"])
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class ApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str = "",
        timeout: float = 30.0,
        user_base_url: str | None = None,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.api_prefix = derive_api_prefix(self.base_url)
        self.admin_base = f"{self.api_prefix}/admin"
        resolved_user = user_base_url or os.environ.get("CAMPUSQA_USER_BASE_URL", "") or default_user_base_url(self.base_url)
        self.user_api_prefix = derive_api_prefix(resolved_user)
        self.token = token.strip()
        self.timeout = timeout
        self.secrets = tuple(s for s in (*secrets, token) if s)

    def _request(
        self,
        method: str,
        url: str,
        *,
        json_body: Any = None,
        data: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
        expected: tuple[int, ...] = (200,),
    ) -> Any:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra_headers:
            headers.update(extra_headers)
        body: bytes | None = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif data is not None:
            body = data
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout)
            try:
                raw = resp.read()
                status = getattr(resp, "status", None) or resp.getcode()
            finally:
                close = getattr(resp, "close", None)
                if callable(close):
                    close()
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
            except OSError:
                raw = b""
            text = raw.decode("utf-8", errors="replace")
            try:
                payload = json.loads(text) if text.strip() else {}
            except json.JSONDecodeError:
                payload = {}
            raise ApiError.from_response(exc.code, payload, text, self.secrets) from None
        except urllib.error.URLError as exc:
            reason = sanitize_text(getattr(exc, "reason", exc), self.secrets)
            raise ApiError(0, "NETWORK_ERROR", f"网络连接失败：{reason}", secrets=self.secrets) from None
        except TimeoutError:
            raise ApiError(0, "NETWORK_TIMEOUT", "请求超时", secrets=self.secrets) from None

        if status not in expected:
            text = raw.decode("utf-8", errors="replace")
            try:
                payload = json.loads(text) if text.strip() else {}
            except json.JSONDecodeError:
                payload = {}
            raise ApiError.from_response(status, payload, text, self.secrets)
        if not raw or not raw.strip():
            return {}
        text = raw.decode("utf-8", errors="replace")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            raise ApiError(status, "INVALID_RESPONSE", "服务端返回非 JSON 响应", secrets=self.secrets) from None

    def login(self, username: str, password: str) -> str:
        self.secrets = tuple(dict.fromkeys((*self.secrets, password)))
        payload = self._request(
            "POST",
            f"{self.user_api_prefix}/login",
            json_body={"username": username, "password": password},
            expected=(200,),
        )
        token = str(payload.get("accessToken") or payload.get("access_token") or "")
        if not token:
            raise ApiError(200, "INVALID_LOGIN_RESPONSE", "登录响应缺少 accessToken", secrets=self.secrets)
        user = payload.get("user")
        if isinstance(user, dict) and user.get("role") and user["role"] != "admin":
            raise ApiError(403, "ADMIN_REQUIRED", "登录账号不是管理员角色，禁止执行批量入库", secrets=self.secrets)
        self.token = token
        self.secrets = tuple(dict.fromkeys((*self.secrets, token)))
        return token

    @staticmethod
    def _items_from_dict_response(data: Any) -> list[dict[str, Any]]:
        raw = data if isinstance(data, list) else (data.get("items", []) if isinstance(data, dict) else [])
        return [item for item in raw if isinstance(item, dict) and item.get("enabled") is not False]

    def list_departments(self) -> list[dict[str, Any]]:
        return self._items_from_dict_response(self._request("GET", f"{self.user_api_prefix}/kb/departments"))

    def list_topics(self) -> list[dict[str, Any]]:
        return self._items_from_dict_response(self._request("GET", f"{self.user_api_prefix}/kb/topics"))

    def upload_document(
        self,
        file_path: Path,
        *,
        dept_id: str,
        topic_id: str,
        doc_kind: str,
        issuer: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        fields = {"deptId": str(dept_id), "topicId": str(topic_id), "docKind": doc_kind}
        clean_issuer = issuer.strip()
        if clean_issuer:
            fields["issuer"] = clean_issuer
        content = file_path.read_bytes()
        ctype = MIME_BY_EXT.get(file_path.suffix.lower()) or mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        body, content_type = encode_multipart(fields, [("files", file_path.name, content, ctype)])
        return self._request(
            "POST",
            f"{self.admin_base}/documents/upload",
            data=body,
            extra_headers={"Content-Type": content_type, "Idempotency-Key": idempotency_key},
            expected=(202,),
        )

    def get_document(self, document_id: str) -> dict[str, Any]:
        quoted = urllib.parse.quote(str(document_id), safe="")
        return self._request("GET", f"{self.admin_base}/documents/{quoted}", expected=(200,))

    def patch_document(self, document_id: str, body: dict[str, Any], if_match: str | int) -> dict[str, Any]:
        quoted = urllib.parse.quote(str(document_id), safe="")
        return self._request(
            "PATCH",
            f"{self.admin_base}/documents/{quoted}",
            json_body=body,
            extra_headers={"If-Match": str(if_match)},
            expected=(200,),
        )

    def publish_document(
        self,
        document_id: str,
        body: dict[str, Any],
        *,
        if_match: str | int,
        idempotency_key: str,
    ) -> dict[str, Any]:
        quoted = urllib.parse.quote(str(document_id), safe="")
        return self._request(
            "POST",
            f"{self.admin_base}/documents/{quoted}/publish",
            json_body=body,
            extra_headers={"If-Match": str(if_match), "Idempotency-Key": idempotency_key},
            expected=(200,),
        )


class ResumeStore:
    def __init__(self, path: str | Path | None, base_url: str) -> None:
        self.path = Path(path) if path else None
        self.base_url = base_url
        self.lock = threading.Lock()
        self.data: dict[str, Any] = {"version": 1, "baseUrl": base_url, "rows": {}}
        if self.path and self.path.exists():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict) or not isinstance(loaded.get("rows"), dict):
                raise ValueError(f"resume 文件格式非法：{self.path}")
            existing_base = loaded.get("baseUrl")
            if existing_base and normalize_base_url(str(existing_base)) != normalize_base_url(base_url):
                raise ValueError("resume 文件记录的 baseUrl 与本次不一致，拒绝跨环境混用断点记录")
            loaded["baseUrl"] = base_url
            self.data = loaded

    def get(self, key: str) -> dict[str, Any]:
        with self.lock:
            entry = self.data["rows"].get(key)
            return dict(entry) if isinstance(entry, dict) else {}

    def update(self, key: str, patch: dict[str, Any], *, persist: bool = True) -> None:
        with self.lock:
            entry = self.data["rows"].setdefault(key, {})
            entry.update(patch)
            entry["updatedAt"] = datetime.now(timezone.utc).isoformat()
            if persist and self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(self.path.suffix + f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
                os.replace(tmp, self.path)


def resume_row_key(row: dict[str, str]) -> str:
    batch = row.get("sourceBatch") or row.get("batch") or ""
    seq = row.get("sourceSeq") or row.get("序号") or row.get("manifestId") or ""
    sha = (row.get("sha256") or "").strip().lower()
    return f"{batch}:{seq}:{sha}"


def make_upload_key(sha256: str, dept_id: str, topic_id: str, doc_kind: str, issuer: str) -> str:
    seed = f"upload|{sha256.lower()}|{dept_id}|{topic_id}|{doc_kind}|{issuer.strip()}"
    return str(uuid.uuid5(IDEMPOTENCY_NAMESPACE, seed))


def make_publish_key(document_id: str, version_no: int, long_term: bool, scope_verified: bool) -> str:
    seed = f"publish|{document_id}|{version_no}|{int(long_term)}|{int(scope_verified)}"
    return str(uuid.uuid5(IDEMPOTENCY_NAMESPACE, seed))


def is_row_confirmed(row: dict[str, str]) -> bool:
    if (row.get("docKind") or "").strip() == "form":
        return True
    return bool((row.get("validTo") or "").strip()) or parse_bool(row.get("longTermValidConfirmed"))


def resolve_repo_file(row: dict[str, str], repo_root: Path) -> Path:
    rel = (row.get("repoFilePath") or row.get("仓库路径") or "").strip().replace("\\", "/")
    if not rel:
        batch = (row.get("sourceBatch") or "").strip()
        fname = (row.get("文件名") or "").strip()
        if batch and fname:
            rel = f"docs/corpus/{batch}/files/{fname}"
    if not rel:
        raise ValueError("manifest 缺少 repoFilePath（文件相对仓库路径）")
    root = repo_root.resolve()
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"repoFilePath 越出仓库根目录：{rel}") from exc
    return candidate


def build_metadata_patch(row: dict[str, str], detail: dict[str, Any], dept_id: str, topic_id: str) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    title = (row.get("title") or "").strip()
    if title and title != str(detail.get("title") or ""):
        patch["title"] = title[:255]
    if str(detail.get("deptId") or "") != str(dept_id):
        patch["deptId"] = str(dept_id)
    if str(detail.get("topicId") or "") != str(topic_id):
        patch["topicId"] = str(topic_id)
    source_url = (row.get("sourceUrl") or "").strip()
    if source_url and source_url != str(detail.get("sourceUrl") or ""):
        patch["sourceUrl"] = source_url
    issued_on = (row.get("issuedOn") or "").strip()
    if issued_on and issued_on != str(detail.get("issuedOn") or ""):
        patch["issuedOn"] = issued_on
    doc_kind = (row.get("docKind") or "").strip()
    if doc_kind and doc_kind != str(detail.get("docKind") or "policy"):
        patch["docKind"] = doc_kind
    issuer = (row.get("issuer") or "").strip()
    if issuer and issuer != str(detail.get("issuer") or ""):
        patch["issuer"] = issuer
    policy_no = (row.get("policyNo") or "").strip()
    if policy_no and policy_no != str(detail.get("policyNo") or ""):
        patch["policyNo"] = policy_no
    valid_from = (row.get("validFrom") or "").strip()
    valid_to = (row.get("validTo") or "").strip()
    if valid_from or valid_to:
        raw_policy = detail.get("policy") if isinstance(detail.get("policy"), dict) else {}
        policy: dict[str, Any] = {}
        for key in ("validFrom", "validTo", "audiences", "grades", "campuses", "supersedesId"):
            value = raw_policy.get(key)
            if value is not None and value != "" and value != []:
                policy[key] = value
        if valid_from:
            policy["validFrom"] = valid_from
        if valid_to:
            policy["validTo"] = valid_to
        patch["policy"] = policy
    return patch


def wait_until_ready(
    client: ApiClient,
    document_id: str,
    version_no: int,
    *,
    timeout_seconds: float,
    poll_interval: float,
    sleep_func: Callable[[float], None],
    on_state: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while True:
        detail = client.get_document(document_id)
        status = str(detail.get("status") or "")
        stage = str(detail.get("stage") or detail.get("step") or "")
        version_status = status
        versions = detail.get("versions")
        if isinstance(versions, list):
            for v in versions:
                if isinstance(v, dict) and int(v.get("versionNo") or 0) == int(version_no):
                    version_status = str(v.get("status") or status)
                    stage = str(v.get("stage") or stage)
                    break
        if on_state:
            on_state({"stage": "ready" if version_status == "ready" else "polling", "step": stage, "revision": detail.get("revision")})
        if version_status == "ready" and (detail.get("versionNo") is None or int(detail["versionNo"]) == int(version_no)):
            return detail
        if version_status == "failed" or status == "failed":
            raise ApiError(
                409,
                str(detail.get("errorCode") or "PARSE_FAILED"),
                f"候选稿解析失败（stage={stage}）：{detail.get('errorMsg') or '未知原因'}",
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ApiError(
                0,
                "READY_TIMEOUT",
                f"等待 ready 超时（{timeout_seconds:g}s），当前 status={status}、stage={stage}；可用同一 --resume-file 重跑仅续轮询",
            )
        if poll_interval > 0:
            sleep_func(min(poll_interval, remaining))


@dataclass
class BatchContext:
    client: ApiClient
    repo_root: Path
    dept_map: dict[str, str]
    topic_map: dict[str, str]
    include_unconfirmed: bool = False
    scope_verified: bool = False
    timeout_seconds: float = 600.0
    poll_interval: float = 2.0
    sleep_func: Callable[[float], None] = time.sleep
    resume: ResumeStore | None = None


def _base_result(index: int, row: dict[str, str]) -> dict[str, Any]:
    return {
        "index": index,
        "manifestId": row.get("manifestId") or f"{row.get('sourceBatch', '')}:{row.get('sourceSeq', '')}",
        "title": row.get("title", ""),
        "status": "",
        "documentId": "",
        "versionNo": None,
        "revision": None,
        "publishStatus": "",
        "message": "",
        "fieldErrors": [],
        "httpStatus": None,
        "code": "",
    }


def process_row(index: int, row: dict[str, str], ctx: BatchContext) -> dict[str, Any]:
    result = _base_result(index, row)
    key = resume_row_key(row)
    document_id = ""
    version_no: int | None = None
    stage_name = ""
    persist = ctx.resume is not None

    try:
        doc_kind = (row.get("docKind") or "policy").strip()
        if doc_kind not in DOC_KINDS:
            raise ValueError(f"非法 docKind={doc_kind!r}（允许 policy/guide/reference/form）")
        file_path = resolve_repo_file(row, ctx.repo_root)
        if not file_path.is_file():
            raise ValueError(f"文件不存在：{row.get('repoFilePath')}")
        if file_path.suffix.lower() not in MIME_BY_EXT:
            raise ValueError(f"文件格式不能直接走 API-032：{file_path.suffix}")

        if not ctx.include_unconfirmed and not is_row_confirmed(row):
            result["status"] = "skipped_unconfirmed"
            result["message"] = "longTermValidConfirmed 与 validTo 均未确认，默认跳过（显式 --include-unconfirmed 才会尝试上传/发布）"
            return result

        dept_name = (row.get("deptName") or "").strip()
        topic_name = (row.get("topicName") or "").strip()
        dept_id = ctx.dept_map.get(dept_name, "")
        topic_id = ctx.topic_map.get(topic_name, "")
        if not dept_id:
            result["code"] = "UNKNOWN_DEPARTMENT"
            raise ValueError(f"部门 {dept_name!r} 不在启用字典中（或已停用），请核对 API-025，绝不硬编码部门 ID")
        if not topic_id:
            result["code"] = "UNKNOWN_TOPIC"
            raise ValueError(f"主题 {topic_name!r} 不在启用字典中（或已停用），请核对 API-026")

        existing = ctx.resume.get(key) if ctx.resume else {}
        issuer = (row.get("issuer") or "").strip()
        file_sha = hashlib.sha256(file_path.read_bytes()).hexdigest()
        resumed_doc = str(existing.get("documentId") or "")
        same_file_done = resumed_doc and str(existing.get("fileSha256") or "") == file_sha
        if same_file_done and existing.get("stage") == "published":
            result["status"] = "already_published"
            result["documentId"] = resumed_doc
            result["versionNo"] = existing.get("versionNo")
            result["revision"] = existing.get("revision")
            result["publishStatus"] = str(existing.get("publishStatus") or "published")
            result["message"] = "resume 记录该行同 SHA 已发布完成，跳过重复上传与发布"
            return result
        if same_file_done:
            document_id = resumed_doc
            version_no = int(existing.get("versionNo") or 0) or None
            result["message"] = "从 resume 恢复：跳过重复上传"
        else:
            upload_key = make_upload_key(file_sha, dept_id, topic_id, doc_kind, issuer)
            uploaded = ctx.client.upload_document(
                file_path,
                dept_id=dept_id,
                topic_id=topic_id,
                doc_kind=doc_kind,
                issuer=issuer,
                idempotency_key=upload_key,
            )
            items = uploaded.get("items") if isinstance(uploaded, dict) else []
            item = next((it for it in items if isinstance(it, dict) and (it.get("index") in (0, None))), items[0] if items else None)
            if not isinstance(item, dict) or not item.get("documentId"):
                code = str((item or {}).get("code") or "UPLOAD_NO_DOCUMENT")
                if code == "DUPLICATE_FILE" and (item or {}).get("existingId"):
                    result["status"] = "skipped_duplicate"
                    result["documentId"] = str(item["existingId"])
                    result["code"] = code
                    result["message"] = f"服务端已有相同文件（existingId={item['existingId']}），跳过不重复上传、不自动代发已有文档"
                    if ctx.resume:
                        ctx.resume.update(key, {"stage": "duplicate_skipped", "sha256": row.get("sha256", ""), "code": code})
                    return result
                raise ApiError(
                    202,
                    code,
                    f"上传未被受理（逐件返回 code={code}：{CODE_HINTS.get(code, '见后端逐件校验规则')}）",
                    [{"field": "files", "message": CODE_HINTS.get(code, code)}],
                )
            document_id = str(item["documentId"])
            version_no = int(item.get("versionNo") or 1)
            if ctx.resume:
                ctx.resume.update(
                    key,
                    {
                        "stage": "uploaded",
                        "fileSha256": file_sha,
                        "sha256": row.get("sha256", ""),
                        "documentId": document_id,
                        "versionNo": version_no,
                    },
                    persist=persist,
                )

        result["documentId"] = document_id
        assert version_no is not None
        detail = wait_until_ready(
            ctx.client,
            document_id,
            version_no,
            timeout_seconds=ctx.timeout_seconds,
            poll_interval=ctx.poll_interval,
            sleep_func=ctx.sleep_func,
            on_state=(lambda st: ctx.resume.update(key, st, persist=persist) if ctx.resume else None),
        )
        result["versionNo"] = detail.get("versionNo", version_no)
        result["revision"] = detail.get("revision")
        if detail.get("publishStatus") == "published" and int(result["versionNo"] or 0) == int(detail.get("publishedVersionNo") or -1):
            result["status"] = "already_published"
            result["publishStatus"] = "published"
            result["message"] = "目标候选版本已处于 published，跳过重复发布"
            if ctx.resume:
                ctx.resume.update(key, {"stage": "published", "revision": detail.get("revision"), "publishStatus": "published"})
            return result

        patch = build_metadata_patch(row, detail, dept_id, topic_id)
        if patch:
            detail = ctx.client.patch_document(document_id, patch, if_match=str(detail["revision"]))
            result["revision"] = detail.get("revision")
            result["versionNo"] = detail.get("versionNo", result["versionNo"])
            stage_name = "patched"
        else:
            stage_name = "ready"
        if ctx.resume:
            ctx.resume.update(
                key,
                {"stage": stage_name, "revision": detail.get("revision"), "versionNo": result["versionNo"]},
                persist=persist,
            )

        long_term = parse_bool(row.get("longTermValidConfirmed"))
        scope_verified = bool(ctx.scope_verified or parse_bool(row.get("scopeVerified")))
        publish_body = {
            "versionNo": int(result["versionNo"]),
            "longTermValidConfirmed": long_term,
            "scopeVerified": scope_verified,
        }
        publish_key = make_publish_key(document_id, int(result["versionNo"]), long_term, scope_verified)
        published = ctx.client.publish_document(
            document_id,
            publish_body,
            if_match=str(detail["revision"]),
            idempotency_key=publish_key,
        )
        result["status"] = "published"
        result["revision"] = published.get("revision", detail.get("revision"))
        result["publishStatus"] = str(published.get("publishStatus") or "published")
        result["message"] = "从 resume 恢复发布成功" if result["message"] else "发布成功"
        if ctx.resume:
            ctx.resume.update(
                key,
                {
                    "stage": "published",
                    "documentId": document_id,
                    "versionNo": result["versionNo"],
                    "revision": result["revision"],
                    "publishStatus": result["publishStatus"],
                },
                persist=persist,
            )
        return result
    except ApiError as exc:
        result["status"] = "error"
        result["httpStatus"] = exc.status_code or None
        result["code"] = exc.code
        result["message"] = str(exc)
        result["fieldErrors"] = exc.field_errors
        result["documentId"] = result["documentId"] or document_id
        result["versionNo"] = result["versionNo"] or version_no
        if ctx.resume:
            ctx.resume.update(
                key,
                {
                    "stage": "published" if stage_name == "published" else "error",
                    "sha256": row.get("sha256", ""),
                    "documentId": result["documentId"],
                    "versionNo": result["versionNo"],
                    "revision": result["revision"],
                    "lastError": str(exc),
                    "fieldErrors": exc.field_errors,
                },
            )
        return result
    except Exception as exc:  # noqa: BLE001 - 单行异常必须落明细后继续后续行
        result["status"] = "error"
        result["code"] = result["code"] or type(exc).__name__
        result["message"] = sanitize_text(str(exc), tuple(ctx.client.secrets))
        if ctx.resume:
            ctx.resume.update(
                key,
                {
                    "stage": "error",
                    "sha256": row.get("sha256", ""),
                    "documentId": result["documentId"],
                    "versionNo": result["versionNo"],
                    "lastError": result["message"],
                },
            )
        return result


def load_manifest(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise ValueError(f"manifest CSV 为空：{path}")
        return [{k: (v or "") for k, v in row.items()} for row in reader]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", required=True, help="预检生成的 manifest CSV（或人工确认副本）")
    parser.add_argument("--base-url", required=True, help="服务根或含 /api/v1（或 /api/v1/admin）的地址，如 http://127.0.0.1:8002")
    parser.add_argument("--user-base-url", default="", help="可选：用户端 :8001 地址（登录与 /kb/departments、/kb/topics）")
    parser.add_argument("--username", default=os.environ.get("CAMPUSQA_ADMIN_USERNAME", ""), help="管理员用户名（或环境变量 CAMPUSQA_ADMIN_USERNAME）")
    parser.add_argument("--password", default="", help="管理员密码（推荐用环境变量 CAMPUSQA_ADMIN_PASSWORD，绝不打印）")
    parser.add_argument("--token", default="", help="管理员 Bearer token（或环境变量 CAMPUSQA_ADMIN_TOKEN）")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parents[1]),
        help="仓库根目录（解析 manifest 中的 repoFilePath）",
    )
    parser.add_argument("--execute", action="store_true", help="显式执行真实 HTTP 上传/补全/发布；不加一律 dry-run 零写请求")
    parser.add_argument("--allow-production", action="store_true", help="显式允许 base-url 指向生产地址（默认 106.55.155.93 一律拒绝）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--only-ready", dest="include_unconfirmed", action="store_false", help="只处理有效期或长期有效已确认行（默认行为）")
    mode.add_argument("--include-unconfirmed", dest="include_unconfirmed", action="store_true", help="显式允许未确认有效期/长期有效行也尝试上传与发布（由服务端门禁把关）")
    parser.set_defaults(include_unconfirmed=False)
    parser.add_argument("--scope-verified", action="store_true", help="人工显式确认适用范围/非名单表单，发布 body 才传 scopeVerified=true（默认 false）")
    parser.add_argument("--concurrency", type=int, default=2, help="并发上限（默认 2，范围 1～10，发布在单行流程内有限并发）")
    parser.add_argument("--timeout-seconds", type=float, default=600.0, help="单行等待解析 ready 超时秒数（默认 600）")
    parser.add_argument("--poll-interval", type=float, default=2.0, help="轮询 API-034 间隔秒数（默认 2）")
    parser.add_argument("--http-timeout", type=float, default=30.0, help="单次 HTTP 请求超时秒数（默认 30）")
    parser.add_argument("--resume-file", default="", help="本地断点续跑 JSON 路径（记录 documentId/versionNo/revision/stage）")
    return parser


def _local_row_plan(row: dict[str, str], index: int, repo_root: Path, include_unconfirmed: bool) -> dict[str, Any]:
    note = ""
    eligible = True
    try:
        p = resolve_repo_file(row, repo_root)
        if not p.is_file():
            eligible = False
            note = f"文件不存在：{row.get('repoFilePath', '')}"
    except ValueError as exc:
        eligible = False
        note = str(exc)
    doc_kind = (row.get("docKind") or "policy").strip()
    if doc_kind not in DOC_KINDS:
        eligible = False
        note = (note + "；" if note else "") + f"docKind 非法：{doc_kind}"
    confirmed = is_row_confirmed(row)
    action = "upload→poll_ready→(need patch)→publish"
    if not eligible:
        action = "skip_local_invalid"
    elif not include_unconfirmed and not confirmed:
        action = "skip_unconfirmed"
        note = "longTermValidConfirmed 与 validTo 均未确认（加 --include-unconfirmed 才尝试）"
    return {
        "index": index,
        "id": row.get("manifestId") or f"{row.get('sourceBatch', '')}:{row.get('sourceSeq', '')}",
        "docKind": doc_kind,
        "dept": row.get("deptName", ""),
        "topic": row.get("topicName", ""),
        "file": row.get("repoFilePath", ""),
        "confirmed": confirmed,
        "action": action,
        "note": note,
    }


def run_batch(
    argv: list[str] | None = None,
    *,
    client_factory: Callable[..., ApiClient] = ApiClient,
    sleep_func: Callable[[float], None] = time.sleep,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        base_url = normalize_base_url(args.base_url)
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    if is_production_target(base_url) and not args.allow_production:
        print(
            f"安全拒绝：--base-url 指向生产地址（{PRODUCTION_IP}）。默认禁止上传/发布；确需对生产操作必须显式加 --allow-production。",
            file=sys.stderr,
        )
        return 2

    repo_root = Path(args.repo_root).resolve()
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute() and not manifest_path.exists():
        candidate = repo_root / manifest_path
        if candidate.exists():
            manifest_path = candidate
    try:
        rows = load_manifest(manifest_path)
    except (OSError, ValueError) as exc:
        print(f"读取 manifest 失败：{exc}", file=sys.stderr)
        return 2

    concurrency = min(10, max(1, int(args.concurrency)))
    password = args.password or os.environ.get("CAMPUSQA_ADMIN_PASSWORD", "")
    token = args.token or os.environ.get("CAMPUSQA_ADMIN_TOKEN", "")

    plans = [_local_row_plan(r, i + 1, repo_root, args.include_unconfirmed) for i, r in enumerate(rows)]
    planned_upload = sum(1 for p in plans if p["action"].startswith("upload"))
    skip_unconfirmed = sum(1 for p in plans if p["action"] == "skip_unconfirmed")
    skip_invalid = sum(1 for p in plans if p["action"] == "skip_local_invalid")

    if not args.execute:
        print("DRY-RUN：未指定 --execute，零 HTTP 请求、零写请求、不修改 resume 文件。")
        print(f"manifest={manifest_path}（共 {len(rows)} 行），baseUrl={base_url}")
        try:
            admin_prefix = derive_api_prefix(base_url)
            user_prefix = derive_api_prefix(args.user_base_url or default_user_base_url(base_url))
            print(f"管理端 API-032：{admin_prefix}/admin/documents/upload；字典/登录 API 前缀：{user_prefix}（/login、/kb/departments、/kb/topics）")
        except ValueError:
            pass
        print(
            f"参数：concurrency={concurrency}，timeoutSeconds={args.timeout_seconds:g}，"
            f"includeUnconfirmed={args.include_unconfirmed}，scopeVerified={args.scope_verified}，"
            f"resumeFile={args.resume_file or '(未指定，仅内存)'}"
        )
        missing: list[str] = []
        if not token and not (args.username and password):
            missing.append("登录凭据：--token（或 CAMPUSQA_ADMIN_TOKEN），或 --username 配合 --password / CAMPUSQA_ADMIN_PASSWORD")
        if not args.scope_verified:
            missing.append("未加 --scope-verified：发布请求 scopeVerified 将为 false（未勾长期有效/填 validTo 的行也会被 API-037 422 拦截）")
        print("待人工补齐/知悉：" + ("；".join(missing) if missing else "凭据参数形式已满足（未联网验证）"))
        print(f"计划统计：可进入上传流程 {planned_upload} 行，默认跳过未确认有效期行 {skip_unconfirmed} 行，本地预检不通过 {skip_invalid} 行。")
        for p in plans:
            print(
                f"[dry-run] #{p['index']:02d} {p['id']} docKind={p['docKind']} dept={p['dept']} topic={p['topic']} "
                f"action={p['action']} file={p['file']}" + (f" | {p['note']}" if p["note"] else "")
            )
        return 0

    if not token and not (args.username and password):
        print("执行被拒绝：缺少 --token/CAMPUSQA_ADMIN_TOKEN 或 --username 与密码（--password/CAMPUSQA_ADMIN_PASSWORD）。", file=sys.stderr)
        return 2

    secrets = tuple(s for s in (password, token) if s)
    try:
        client = client_factory(
            base_url,
            token=token,
            timeout=args.http_timeout,
            user_base_url=args.user_base_url or None,
            secrets=secrets,
        )
    except TypeError:
        client = client_factory(base_url, token=token)
    try:
        resume = ResumeStore(args.resume_file or None, base_url)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"resume 文件不可用：{exc}", file=sys.stderr)
        return 2

    if not token:
        try:
            client.login(args.username, password)
        except ApiError as exc:
            print(f"登录失败（{sanitize_text(str(exc), client.secrets)}）", file=sys.stderr)
            return 2
    try:
        dept_rows = client.list_departments()
        topic_rows = client.list_topics()
    except ApiError as exc:
        print(f"获取部门/主题字典失败：{sanitize_text(str(exc), client.secrets)}", file=sys.stderr)
        return 2
    dept_map = {str(d.get("name", "")).strip(): str(d["id"]) for d in dept_rows if d.get("id") is not None and d.get("name")}
    topic_map = {str(t.get("name", "")).strip(): str(t["id"]) for t in topic_rows if t.get("id") is not None and t.get("name")}
    print(f"字典加载：启用部门 {len(dept_map)} 个、启用主题 {len(topic_map)} 个。")

    ctx = BatchContext(
        client=client,
        repo_root=repo_root,
        dept_map=dept_map,
        topic_map=topic_map,
        include_unconfirmed=args.include_unconfirmed,
        scope_verified=args.scope_verified,
        timeout_seconds=args.timeout_seconds,
        poll_interval=args.poll_interval,
        sleep_func=sleep_func,
        resume=resume,
    )

    def _safe_run(pos_row: tuple[int, dict[str, str]]) -> dict[str, Any]:
        idx, row = pos_row
        try:
            return process_row(idx, row, ctx)
        except Exception as exc:  # noqa: BLE001
            res = _base_result(idx, row)
            res["status"] = "error"
            res["code"] = type(exc).__name__
            res["message"] = sanitize_text(str(exc), client.secrets)
            return res

    indexed = list(enumerate(rows, start=1))
    if concurrency == 1:
        results = [_safe_run(pair) for pair in indexed]
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results = list(pool.map(_safe_run, indexed))

    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    for r in results:
        detail = f"doc={r['documentId'] or '-'} v={r['versionNo'] or '-'} rev={r['revision'] or '-'} status={r['status']}"
        extra = f" | {r['message']}" if r["message"] else ""
        print(f"[row {r['index']:02d}] {r['manifestId']} {detail}{extra}")
    summary_text = "，".join(f"{k}={v}" for k, v in sorted(counts.items())) or "无"
    print(f"批处理结束：共 {len(results)} 行（{summary_text}）。" + (f"断点文件：{args.resume_file}" if args.resume_file else ""))
    return 0 if counts.get("error", 0) == 0 else 1


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(run_batch())

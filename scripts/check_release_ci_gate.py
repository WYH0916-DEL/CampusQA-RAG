#!/usr/bin/env python3
"""CD 发布前 CI 门禁校验：确认目标 main SHA 上五项必需 check-runs 全绿且归属同一 SHA。"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from typing import Any

REQUIRED_JOBS: tuple[str, ...] = (
    "docs-and-lint",
    "test-offline",
    "test-pg",
    "frontend",
    "scripts-unit-tests",
)
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def evaluate_check_runs(
    payload: dict[str, Any], target_sha: str, required: tuple[str, ...] = REQUIRED_JOBS
) -> list[str]:
    """纯函数：返回未通过原因列表（空列表表示全部满足）。"""

    errors: list[str] = []
    if not isinstance(target_sha, str) or not _SHA_RE.match(target_sha):
        return ["非法 target_sha 格式（须 40 位小写十六进制）"]
    runs = payload.get("check_runs")
    if not isinstance(runs, list):
        return ["check-runs 响应缺少 check_runs 数组"]

    for job in required:
        candidates = [r for r in runs if isinstance(r, dict) and r.get("name") == job]
        if not candidates:
            errors.append(f"缺少 job={job} 的任何 check-run 记录")
            continue
        # 同一 job 可能有重跑产生的多条记录：只认最新一条（优先最大 id，缺 id 时取列表靠后项）。
        latest = max(
            enumerate(candidates),
            key=lambda item: (
                item[1].get("id") if isinstance(item[1].get("id"), int) else item[0],
                item[0],
            ),
        )[1]
        if latest.get("status") != "completed" or latest.get("conclusion") != "success":
            errors.append(
                f"job={job} 最新一次运行未通过"
                f"（id={latest.get('id')}, status={latest.get('status')}, "
                f"conclusion={latest.get('conclusion')}）"
            )
            continue
        if latest.get("head_sha") != target_sha:
            errors.append(
                f"job={job} 最新 success 结果 head_sha={latest.get('head_sha')} 与目标不一致"
            )
    return errors


def _fetch_all_pages(repo: str, sha: str, token: str) -> dict[str, Any]:
    all_runs: list[dict[str, Any]] = []
    expected_total = None
    for page in range(1, 11):
        url = (
            f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs"
            f"?per_page=100&page={page}"
        )
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "campusqa-release-ci-gate",
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        batch = data.get("check_runs") or []
        expected_total = data.get("total_count")
        all_runs.extend(x for x in batch if isinstance(x, dict))
        if len(batch) < 100:
            break
    if expected_total is not None and len(all_runs) < int(expected_total):
        raise RuntimeError(f"check-runs 分页未取全（{len(all_runs)}/{expected_total}）")
    return {"check_runs": all_runs, "total_count": expected_total}


def main() -> int:
    target_sha = os.environ.get("RELEASE_SHA", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not target_sha or not repo or not token:
        print("缺少 RELEASE_SHA / GITHUB_REPOSITORY / GH_TOKEN 环境变量", file=sys.stderr)
        return 2

    try:
        payload = _fetch_all_pages(repo, target_sha, token)
    except urllib.error.HTTPError as exc:
        print(f"查询 GitHub check-runs HTTP 失败：status={exc.code}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - 网络/解析异常不泄露 token，只报类型
        print(f"查询 GitHub check-runs 异常：{type(exc).__name__}", file=sys.stderr)
        return 1

    errors = evaluate_check_runs(payload, target_sha)
    if errors:
        for err in errors:
            print("CI_GATE_FAIL: " + err, file=sys.stderr)
        return 1
    print(f"CI_GATE_OK sha={target_sha} jobs={len(REQUIRED_JOBS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

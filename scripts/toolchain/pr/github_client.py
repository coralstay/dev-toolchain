# ---
# title: toolchain.pr.github_client
# description: gh CLI 기반 다중 저장소 열린 Pull Request(병합 요청) 병렬 조회 및 안전 병합 실행 어댑터(Imperative Shell)
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 여러 저장소의 Pull Request 조회와 병합 실행을 유한 타임아웃(run_captured)과 병렬 워커로 격리해
#   단일 저장소 오류나 네트워크 지연이 전체 실행을 멈추지 않도록 한다.
# [동작] gh pr list --json으로 열린 Pull Request를 수집해 PullRequestRecord로 변환하고,
#   gh pr merge로 스쿼시·병합·리베이스 및 --auto/--delete-branch를 실행한다.
# [확인] tests/test_pr.py의 gh 모의 단위 테스트와 실환경 `dev-toolchain pr list`로 검증한다.
# [한계] gh CLI가 설치되고 GitHub 인증이 완료된 환경에서만 원격 명령이 성공한다.
"""GitHub CLI adapter for listing and merging Pull Requests across repositories."""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Sequence

from toolchain.core.process import run_captured

from .models import PullRequestRecord, RepoTarget, summarize_status_checks

_PR_LIST_FIELDS = (
    "number,title,url,headRefName,baseRefName,isDraft,"
    "mergeable,mergeStateStatus,statusCheckRollup"
)
DEFAULT_GH_TIMEOUT = 20.0
DEFAULT_MAX_WORKERS = 8


def _invoke_gh(
    argv: Sequence[str],
    timeout_seconds: float,
) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
    try:
        completed = run_captured(argv, timeout_seconds=timeout_seconds)
        return completed, None
    except subprocess.TimeoutExpired:
        return None, f"timeout: {timeout_seconds:g}초 안에 끝나지 않아 중단"
    except OSError as exc:
        return None, f"gh 실행 실패: {exc}"


def _parse_pr_item(target: RepoTarget, raw_item: dict[str, Any]) -> PullRequestRecord:
    passed, failed, pending = summarize_status_checks(raw_item.get("statusCheckRollup"))
    return PullRequestRecord(
        repo_slug=target.slug,
        rel_path=target.rel_path,
        owner=target.owner,
        number=int(raw_item["number"]),
        title=str(raw_item.get("title") or ""),
        url=str(raw_item.get("url") or ""),
        head_branch=str(raw_item.get("headRefName") or ""),
        base_branch=str(raw_item.get("baseRefName") or "main"),
        is_draft=bool(raw_item.get("isDraft", False)),
        mergeable=str(raw_item.get("mergeable") or "UNKNOWN").upper(),
        merge_state=str(raw_item.get("mergeStateStatus") or "UNKNOWN").upper(),
        checks_passed=passed,
        checks_failed=failed,
        checks_pending=pending,
    )


def fetch_repo_open_prs(
    target: RepoTarget,
    timeout_seconds: float = DEFAULT_GH_TIMEOUT,
) -> tuple[list[PullRequestRecord], str | None]:
    """Fetch open Pull Requests for a single repository via gh CLI."""
    argv = [
        "gh",
        "pr",
        "list",
        "--repo",
        target.slug,
        "--state",
        "open",
        "--json",
        _PR_LIST_FIELDS,
    ]
    completed, error_reason = _invoke_gh(argv, timeout_seconds)
    if error_reason is not None or completed is None:
        return [], error_reason or "gh 실행 실패"
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip() or f"exit {completed.returncode}"
        return [], detail
    try:
        payload = json.loads(completed.stdout or "[]")
    except ValueError as exc:
        return [], f"JSON 파싱 실패: {exc}"
    return [_parse_pr_item(target, item) for item in payload], None


def list_open_pull_requests(
    targets: Sequence[RepoTarget],
    timeout_seconds: float = DEFAULT_GH_TIMEOUT,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> tuple[list[PullRequestRecord], list[dict[str, str]]]:
    """Collect open Pull Requests across multiple repositories in parallel."""
    if not targets:
        return [], []
    records: list[PullRequestRecord] = []
    errors: list[dict[str, str]] = []
    worker_count = max(1, min(max_workers, len(targets)))
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        future_map = {
            pool.submit(fetch_repo_open_prs, target, timeout_seconds): target
            for target in targets
        }
        for future in as_completed(future_map):
            target = future_map[future]
            repo_records, error_message = future.result()
            if error_message:
                errors.append({"repo": target.slug, "rel_path": target.rel_path, "error": error_message})
            else:
                records.extend(repo_records)
    records.sort(key=lambda item: (item.repo_slug, item.number))
    errors.sort(key=lambda item: item["repo"])
    return records, errors


def _extract_last_line(completed: subprocess.CompletedProcess[str], fallback: str) -> str:
    combined = (completed.stdout or completed.stderr).strip()
    lines = combined.splitlines()
    return lines[-1] if lines else fallback


def execute_pull_request_merge(
    record: PullRequestRecord,
    action: str,
    merge_method: str = "squash",
    timeout_seconds: float = DEFAULT_GH_TIMEOUT,
) -> tuple[bool, str]:
    """Execute gh pr merge for a single MergeDecision action ('merge' or 'auto_merge')."""
    base_argv = [
        "gh",
        "pr",
        "merge",
        str(record.number),
        "--repo",
        record.repo_slug,
        f"--{merge_method}",
        "--delete-branch",
    ]
    argv = [*base_argv, "--auto"] if action == "auto_merge" else base_argv
    completed, error_reason = _invoke_gh(argv, timeout_seconds)
    if error_reason is not None or completed is None:
        return False, error_reason or "gh 실행 실패"
    if completed.returncode == 0:
        return True, _extract_last_line(completed, "병합 완료")
    detail = _extract_last_line(completed, f"exit {completed.returncode}")
    can_retry_direct = action == "auto_merge" and record.checks_pending == 0 and record.checks_failed == 0
    if can_retry_direct:
        return _retry_direct_merge_if_clean(base_argv, detail, timeout_seconds)
    return False, detail


def _retry_direct_merge_if_clean(
    base_argv: list[str],
    initial_error: str,
    timeout_seconds: float,
) -> tuple[bool, str]:
    lowered = initial_error.lower()
    if "not allowed" not in lowered and "clean status" not in lowered and "protection" not in lowered:
        return False, initial_error
    completed, error_reason = _invoke_gh(base_argv, timeout_seconds)
    if error_reason is not None or completed is None:
        return False, error_reason or initial_error
    if completed.returncode == 0:
        return True, "즉시 병합 완료(자동 병합 불필요 저장소)"
    return False, _extract_last_line(completed, initial_error)

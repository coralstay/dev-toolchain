# ---
# title: toolchain.pr.models
# description: 다중 저장소 Pull Request(병합 요청) 데이터 모델, 원격 슬러그 파싱 및 순수 병합 판정 규칙(Functional Core)
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 원격 gh 호출(Imperative Shell)과 병합 가능·차단 판정 로직(Functional Core)을 분리해야
#   초안·충돌·뒤처짐(BEHIND)·실패/대기 검사 조합을 네트워크 없이 결정론적으로 검증할 수 있다.
# [동작] repos.tsv 행을 RepoTarget으로 변환하고, GitHub statusCheckRollup을 (passed, failed, pending)으로 집계해
#   merge / auto_merge / skip_* 중 하나의 MergeDecision을 반환한다.
# [확인] tests/test_pr.py 및 tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 실제 원격 브랜치 보호 세부 정책은 GitHub API 응답 시점에 최종 판정된다.
"""Pure data models and merge decision logic for `dev-toolchain pr`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from toolchain.core.ownership import load_repo_rows

_FAILED_CONCLUSIONS = frozenset({"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"})
_PASSED_CONCLUSIONS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
_IMMEDIATE_MERGE_STATES = frozenset({"CLEAN", "HAS_HOOKS", "UNSTABLE"})


@dataclass(frozen=True)
class RepoTarget:
    """Repository entry resolved from workspace/repos.tsv."""

    rel_path: str
    slug: str
    owner: str


@dataclass(frozen=True)
class PullRequestRecord:
    """Normalized open Pull Request snapshot from GitHub."""

    repo_slug: str
    rel_path: str
    owner: str
    number: int
    title: str
    url: str
    head_branch: str
    base_branch: str
    is_draft: bool
    mergeable: str
    merge_state: str
    checks_passed: int
    checks_failed: int
    checks_pending: int


@dataclass(frozen=True)
class MergeDecision:
    """Deterministic action decision for one Pull Request."""

    record: PullRequestRecord
    action: str
    reason: str


def parse_remote_slug(remote_url: str) -> str | None:
    """Extract 'owner/repo' slug from SSH or HTTPS GitHub remote URL."""
    cleaned = remote_url.strip()
    if cleaned.startswith("git@github.com:"):
        slug = cleaned[len("git@github.com:") :]
    elif cleaned.startswith("https://github.com/"):
        slug = cleaned[len("https://github.com/") :]
    else:
        return None
    if slug.endswith(".git"):
        slug = slug[:-4]
    slug = slug.strip("/")
    return slug if "/" in slug else None


def load_repo_targets(
    repos_manifest_path: str,
    owner_filter: str = "antigravity",
    repo_filter: str | None = None,
) -> list[RepoTarget]:
    """Load filtered RepoTarget entries from repos.tsv preserving manifest order."""
    rows = load_repo_rows(repos_manifest_path)
    targets: list[RepoTarget] = []
    seen_slugs: set[str] = set()
    for rel_path, remote_url, owner in rows:
        if owner_filter != "all" and owner != owner_filter:
            continue
        slug = parse_remote_slug(remote_url)
        if not slug or slug in seen_slugs:
            continue
        if repo_filter and not _matches_repo_filter(rel_path, slug, repo_filter):
            continue
        seen_slugs.add(slug)
        targets.append(RepoTarget(rel_path=rel_path, slug=slug, owner=owner))
    return targets


def _matches_repo_filter(rel_path: str, slug: str, repo_filter: str) -> bool:
    normalized = repo_filter.strip().rstrip("/")
    short_name = slug.split("/", 1)[1]
    return normalized in (rel_path, slug, short_name)


def summarize_status_checks(status_rollup: Sequence[dict[str, Any]] | None) -> tuple[int, int, int]:
    """Summarize GitHub statusCheckRollup into (passed, failed, pending) counts."""
    passed_count = 0
    failed_count = 0
    pending_count = 0
    for entry in status_rollup or ():
        outcome = _classify_single_check(entry)
        if outcome == "failed":
            failed_count += 1
        elif outcome == "pending":
            pending_count += 1
        else:
            passed_count += 1
    return passed_count, failed_count, pending_count


def _classify_single_check(entry: dict[str, Any]) -> str:
    conclusion = str(entry.get("conclusion") or "").upper()
    status = str(entry.get("status") or "").upper()
    state = str(entry.get("state") or "").upper()
    if conclusion in _FAILED_CONCLUSIONS or state in ("FAILURE", "ERROR"):
        return "failed"
    if conclusion in _PASSED_CONCLUSIONS or state == "SUCCESS":
        return "passed"
    if status and status != "COMPLETED":
        return "pending"
    if state == "PENDING":
        return "pending"
    return "pending" if not conclusion else "passed"


def decide_pull_request_action(
    record: PullRequestRecord,
    allow_auto: bool = True,
) -> MergeDecision:
    """Decide whether a Pull Request should be merged immediately, queued for auto-merge, or skipped."""
    if record.is_draft:
        return MergeDecision(record=record, action="skip_draft", reason="초안(Draft) 상태")
    if record.mergeable == "CONFLICTING" or record.merge_state == "DIRTY":
        return MergeDecision(record=record, action="skip_conflict", reason="병합 충돌 존재")
    if record.merge_state == "BEHIND":
        return MergeDecision(record=record, action="skip_behind", reason="기준 브랜치보다 뒤처짐(BEHIND)")
    if record.checks_failed > 0:
        return MergeDecision(record=record, action="skip_failed_checks", reason=f"실패 검사 {record.checks_failed}건")
    if record.checks_pending > 0:
        if allow_auto:
            return MergeDecision(record=record, action="auto_merge", reason=f"대기 검사 {record.checks_pending}건 자동 병합 예약")
        return MergeDecision(record=record, action="skip_pending_checks", reason=f"대기 검사 {record.checks_pending}건")
    if record.merge_state in _IMMEDIATE_MERGE_STATES:
        return MergeDecision(record=record, action="merge", reason="모든 검사 통과 · 즉시 병합 가능")
    if allow_auto:
        return MergeDecision(record=record, action="auto_merge", reason=f"병합 상태 {record.merge_state or 'UNKNOWN'} 자동 병합 예약")
    return MergeDecision(record=record, action="skip_blocked", reason=f"병합 차단 상태({record.merge_state or 'UNKNOWN'})")

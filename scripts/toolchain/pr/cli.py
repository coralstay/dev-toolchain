# ---
# title: toolchain.pr.cli
# description: dev-toolchain pr (list · merge) 서브커맨드 파서, 소유권 경계 가드 및 표/JSON 파이프 렌더러
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 여러 저장소에 분산된 원격 Pull Request를 소유권 규칙(repos.tsv)을 지키면서 한 번에 조회·자동 병합 예약할 수 있어야 한다.
# [동작] `pr list`로 열린 PR과 검사·권장 조치를 출력하고, `pr merge`는 기본 드라이런(--apply 시 실행)으로
#   초안·충돌·BEHIND·실패 검사를 차단한 채 안전한 PR만 스쿼시 병합 또는 --auto 예약한다.
# [확인] tests/test_pr.py, tests/test_advanced_quality.py(FF-01~07) 및 실환경 `dev-toolchain pr list --json`으로 검증한다.
# [한계] BEHIND 상태 PR의 자동 리베이스나 강제 푸시는 수행하지 않으며, 타 담당(claude) 저장소 병합은 명시 플래그 없이 차단한다.
"""Command-line interface for `dev-toolchain pr`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Sequence

from toolchain.core.errors import ManifestError
from toolchain.core.process import CLI_VERSION, env_timeout

from .github_client import DEFAULT_GH_TIMEOUT, execute_pull_request_merge, list_open_pull_requests
from .models import MergeDecision, decide_pull_request_action, load_repo_targets

PIPE_SCHEMA_VERSION = 1
PIPE_TOOL_NAME = "dev-toolchain"
_MERGEABLE_ACTIONS = frozenset({"merge", "auto_merge"})


def _default_repos_manifest() -> str:
    manifest_dir = os.environ.get("WORKSPACE_MANIFEST_DIR")
    if manifest_dir:
        return str(Path(manifest_dir) / "repos.tsv")
    repo_root = Path(__file__).resolve().parents[3]
    return str(repo_root / "workspace" / "repos.tsv")


def _add_shared_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--owner",
        choices=("antigravity", "claude", "null", "all"),
        default="antigravity",
        help="repos.tsv 담당 필터 (기본값: antigravity)",
    )
    parser.add_argument("--repo", default=None, help="특정 저장소만 대상으로 제한 (경로 · owner/repo · 저장소명)")
    parser.add_argument("--format", choices=("table", "json"), default="table", help="출력 형식")
    parser.add_argument("--json", dest="json_output", action="store_true", help="JSON 파이프 봉투 출력(--format json)")


def build_parser() -> argparse.ArgumentParser:
    """Construct argparse parser for `dev-toolchain pr`."""
    root_parser = argparse.ArgumentParser(
        prog="dev-toolchain pr",
        description="repos.tsv 기반 다중 저장소 원격 Pull Request(병합 요청) 조회 및 안전 일괄 병합",
    )
    root_parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {CLI_VERSION}")
    subparsers = root_parser.add_subparsers(dest="pr_subcommand", metavar="{list,merge}")

    list_parser = subparsers.add_parser("list", help="담당 저장소 전체의 열린 Pull Request와 검사 상태 조회")
    _add_shared_options(list_parser)

    merge_parser = subparsers.add_parser(
        "merge",
        help="검사 통과·대기 PR을 스쿼시 병합 또는 --auto 예약 (기본 드라이런, --apply 시 실행)",
    )
    _add_shared_options(merge_parser)
    merge_parser.add_argument("--method", choices=("squash", "merge", "rebase"), default="squash", help="병합 방식")
    merge_parser.add_argument("--no-auto", action="store_true", help="대기 검사 PR의 --auto 예약을 끄고 즉시 통과본만 병합")
    merge_parser.add_argument("--dry-run", action="store_true", help="실제 병합 없이 예정 조치만 출력(기본 동작)")
    merge_parser.add_argument("--apply", action="store_true", help="실제 원격 병합 및 자동 병합 예약 실행")
    merge_parser.add_argument(
        "--allow-other-owners",
        action="store_true",
        help="antigravity 외 담당(claude/all) 저장소 병합 허용 시 명시 필요",
    )
    return root_parser


def _decision_to_item(decision: MergeDecision, outcome: str | None = None, detail: str = "") -> dict[str, Any]:
    record = decision.record
    payload: dict[str, Any] = {
        "repo": record.repo_slug,
        "rel_path": record.rel_path,
        "owner": record.owner,
        "number": record.number,
        "title": record.title,
        "url": record.url,
        "head_branch": record.head_branch,
        "base_branch": record.base_branch,
        "is_draft": record.is_draft,
        "mergeable": record.mergeable,
        "merge_state": record.merge_state,
        "checks": {
            "passed": record.checks_passed,
            "failed": record.checks_failed,
            "pending": record.checks_pending,
        },
        "action": decision.action,
        "reason": decision.reason,
    }
    if outcome is not None:
        payload["outcome"] = outcome
        payload["detail"] = detail
    return payload


def _emit_json_envelope(
    command: str,
    verdict_ok: bool,
    summary: dict[str, Any],
    items: list[dict[str, Any]],
    errors: list[dict[str, str]],
) -> None:
    envelope = {
        "schema_version": PIPE_SCHEMA_VERSION,
        "tool": PIPE_TOOL_NAME,
        "command": command,
        "verdict": "PASS" if verdict_ok else "FAIL",
        "summary": summary,
        "items": items,
        "errors": errors,
    }
    print(json.dumps(envelope, ensure_ascii=False, indent=2))


def _print_decisions_table(
    header_line: str,
    items: list[dict[str, Any]],
    errors: list[dict[str, str]],
) -> None:
    print(header_line)
    if not items:
        print("  열린 Pull Request 없음")
    for item in items:
        checks = item["checks"]
        checks_label = f"P:{checks['passed']}/F:{checks['failed']}/W:{checks['pending']}"
        suffix = f" -> {item['outcome']} ({item['detail']})" if "outcome" in item else ""
        print(
            f"  {item['repo']}#{item['number']:<4d} [{item['action']:<18s}] "
            f"{checks_label:<13s} {item['title']}{suffix}"
        )
    for error_entry in errors:
        print(f"  [ERROR] {error_entry['repo']}: {error_entry['error']}", file=sys.stderr)


def run_pr_list(parsed: argparse.Namespace) -> int:
    """List open Pull Requests and recommended merge actions across filtered repos."""
    timeout_seconds = env_timeout("WORKSPACE_GH_TIMEOUT", DEFAULT_GH_TIMEOUT)
    targets = load_repo_targets(_default_repos_manifest(), parsed.owner, parsed.repo)
    records, errors = list_open_pull_requests(targets, timeout_seconds=timeout_seconds)
    decisions = [decide_pull_request_action(record, allow_auto=True) for record in records]
    items = [_decision_to_item(decision) for decision in decisions]
    summary = {
        "scanned_repos": len(targets),
        "open_prs": len(items),
        "mergeable_now": sum(1 for decision in decisions if decision.action == "merge"),
        "auto_merge_ready": sum(1 for decision in decisions if decision.action == "auto_merge"),
        "skipped": sum(1 for decision in decisions if decision.action not in _MERGEABLE_ACTIONS),
        "errors": len(errors),
    }
    output_format = "json" if parsed.json_output else parsed.format
    if output_format == "json":
        _emit_json_envelope("pr list", len(errors) == 0, summary, items, errors)
    else:
        header = (
            f"[pr list] 저장소 {summary['scanned_repos']}개 · 열린 PR {summary['open_prs']}건 "
            f"(즉시 {summary['mergeable_now']} · 자동예약 {summary['auto_merge_ready']} · 제외 {summary['skipped']})"
        )
        _print_decisions_table(header, items, errors)
    return 0 if not errors else 1


def _validate_merge_ownership(parsed: argparse.Namespace) -> str | None:
    if parsed.apply and parsed.owner != "antigravity" and not parsed.allow_other_owners:
        return (
            f"소유권 가드 차단: --owner {parsed.owner} 대상 --apply 는 "
            "--allow-other-owners 를 함께 명시해야 합니다."
        )
    return None


def _apply_merge_decisions(
    decisions: Sequence[MergeDecision],
    apply_changes: bool,
    merge_method: str,
    timeout_seconds: float,
) -> tuple[list[dict[str, Any]], int, int]:
    items: list[dict[str, Any]] = []
    merged_count = 0
    failed_count = 0
    for decision in decisions:
        if decision.action not in _MERGEABLE_ACTIONS:
            items.append(_decision_to_item(decision, outcome="skipped", detail=decision.reason))
            continue
        if not apply_changes:
            items.append(_decision_to_item(decision, outcome="planned", detail=decision.reason))
            continue
        succeeded, detail = execute_pull_request_merge(
            decision.record,
            decision.action,
            merge_method=merge_method,
            timeout_seconds=timeout_seconds,
        )
        if succeeded:
            merged_count += 1
            items.append(_decision_to_item(decision, outcome="merged", detail=detail))
        else:
            failed_count += 1
            items.append(_decision_to_item(decision, outcome="failed", detail=detail))
    return items, merged_count, failed_count


def run_pr_merge(parsed: argparse.Namespace) -> int:
    """Preview (default) or execute safe batch Pull Request merge across filtered repos."""
    guard_error = _validate_merge_ownership(parsed)
    if guard_error:
        print(f"ERROR: {guard_error}", file=sys.stderr)
        return 2
    timeout_seconds = env_timeout("WORKSPACE_GH_TIMEOUT", DEFAULT_GH_TIMEOUT)
    targets = load_repo_targets(_default_repos_manifest(), parsed.owner, parsed.repo)
    records, errors = list_open_pull_requests(targets, timeout_seconds=timeout_seconds)
    allow_auto = not parsed.no_auto
    decisions = [decide_pull_request_action(record, allow_auto=allow_auto) for record in records]
    apply_changes = bool(parsed.apply and not parsed.dry_run)
    items, merged_count, failed_count = _apply_merge_decisions(
        decisions, apply_changes, parsed.method, timeout_seconds
    )
    planned_count = sum(1 for item in items if item.get("outcome") == "planned")
    summary = {
        "mode": "apply" if apply_changes else "dry-run",
        "method": parsed.method,
        "allow_auto": allow_auto,
        "scanned_repos": len(targets),
        "open_prs": len(items),
        "planned": planned_count,
        "merged": merged_count,
        "failed": failed_count,
        "errors": len(errors),
    }
    output_format = "json" if parsed.json_output else parsed.format
    verdict_ok = failed_count == 0 and len(errors) == 0
    if output_format == "json":
        _emit_json_envelope("pr merge", verdict_ok, summary, items, errors)
    else:
        header = (
            f"[pr merge:{summary['mode']}] 저장소 {summary['scanned_repos']}개 · 열린 PR {summary['open_prs']}건 "
            f"(예정 {planned_count} · 완료 {merged_count} · 실패 {failed_count})"
        )
        _print_decisions_table(header, items, errors)
    return 0 if verdict_ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `dev-toolchain pr`."""
    parser = build_parser()
    parsed = parser.parse_args(list(argv) if argv is not None else None)
    if not parsed.pr_subcommand:
        parser.print_help()
        return 0
    try:
        if parsed.pr_subcommand == "merge":
            return run_pr_merge(parsed)
        return run_pr_list(parsed)
    except (ManifestError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

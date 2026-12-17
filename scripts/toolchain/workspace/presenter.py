# ---
# title: presenter
# description: workspace status·owner·tools status·tools audit 결과를 Split Phase 로 집계·렌더링하는 프레젠터 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 presenter.py 는 `cmd_tools_status`(CC=13)가 수집과 렌더링을 결합해 McCabe 상한(12)을 초과했고,
#   `_collect_status_data` 가 64줄 단일 함수였으며, 원시 상태 문자열과 4-튜플 언패킹·ValueError 재래핑에 의존했다.
#   마틴 파울러(Split Phase · Extract Function), 닐 포드(FF-03 · Connascence of Name),
#   로버트 C. 마틴(클린 소프트웨어 SRP), RFC 8259(https://www.rfc-editor.org/rfc/rfc8259),
#   NO_COLOR(https://no-color.org/)에 따라 데이터 수집과 표/JSON 렌더링을 분리한다.
# [동작] 입력: WorkspaceContext 와 output_format('table'|'json') → 처리: 스캐너·감사기 결과 단계별 집계 →
#   출력: 사람용 표 또는 RFC 8259 JSON 과 종료 코드(0/1)
# [확인] tests/test_workspace.py, tests/test_tools_audit.py, tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 텍스트 출력은 NO_COLOR 규약을 해치지 않도록 ANSI 컬러 코드를 사용하지 않는다.
"""Table and JSON presentation layer for workspace status, owner, and tools audit commands."""

from __future__ import annotations

import json
from typing import Any

from toolchain.audit import audit_workspace_bins
from toolchain.core.paths import redact_url_userinfo

from .manifests import (
    bin_links,
    load_links,
    load_repo_owners,
    load_repos,
    load_tools,
    owner_of,
)
from .models import LinkState, RepoState, ToolState, WorkspaceContext
from .scanner import link_state, repo_state, scan_links, scan_repos
from .tool_classifier import tool_state

PIPE_SCHEMA_VERSION = 1
PIPE_TOOL_NAME = "dev-toolchain"


def _build_pipe_envelope(
    command: str,
    ok: bool,
    summary: dict[str, Any],
    items: list[dict[str, Any]],
    extra: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": PIPE_SCHEMA_VERSION,
        "tool": PIPE_TOOL_NAME,
        "command": command,
        "verdict": "PASS" if ok else "FAIL",
        "summary": summary,
        "items": items,
        **extra,
    }


def _build_status_pipe_items(status_data: dict[str, Any]) -> list[dict[str, Any]]:
    pipe_items: list[dict[str, Any]] = []
    for entry in status_data["repos"]:
        pipe_items.append({"kind": "repo", "path": entry["rel_path"], **entry})
    for entry in status_data["links"]:
        pipe_items.append({"kind": "link", "path": entry["rel_path"], **entry})
    for entry in status_data["untracked_repos"]:
        pipe_items.append({"kind": "untracked_repo", "path": entry["rel_path"], **entry})
    for entry in status_data["untracked_links"]:
        pipe_items.append({"kind": "untracked_link", "path": entry["rel_path"], **entry})
    return pipe_items


def run_owner(
    workspace_context: WorkspaceContext,
    target_path: str,
    output_format: str = "text",
) -> int:
    """Print owner agent for target_path; return 0 if known, 1 if unknown."""
    owner = owner_of(workspace_context, target_path)
    known = owner != "unknown"
    if output_format == "json":
        payload = _build_pipe_envelope(
            command="workspace.owner",
            ok=known,
            summary={"known": known, "owner": owner},
            items=[{"path": target_path, "owner": owner}],
            extra={"ok": known, "path": target_path, "owner": owner},
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if known else 1
    print(owner)
    return 0 if known else 1  # ---- 1


def _collect_repo_status_entries(
    workspace_context: WorkspaceContext,
    repos: list[tuple[str, str]],
    owners: dict[str, str],
) -> tuple[list[dict[str, str]], int, int]:
    repo_entries: list[dict[str, str]] = []
    healthy_count = 0
    drift_count = 0
    for repo_rel_path, remote_url in repos:
        check_result = repo_state(workspace_context, repo_rel_path, remote_url)
        repo_entries.append(
            {
                "rel_path": repo_rel_path,
                "owner": owners.get(repo_rel_path, "-"),
                "url": redact_url_userinfo(remote_url),
                "state": check_result.state,
                "actual": redact_url_userinfo(check_result.detail),
            }
        )
        if check_result.state == RepoState.OK:
            healthy_count += 1
        else:
            drift_count += 1
    return repo_entries, healthy_count, drift_count


def _collect_link_status_entries(
    workspace_context: WorkspaceContext,
    links: list[tuple[str, str, str]],
) -> tuple[list[dict[str, str]], int, int]:
    link_entries: list[dict[str, str]] = []
    healthy_count = 0
    drift_count = 0
    for scope, link_rel_path, target in links:
        check_result = link_state(workspace_context, scope, link_rel_path, target)
        link_entries.append(
            {
                "scope": scope,
                "rel_path": link_rel_path,
                "target": target,
                "state": check_result.state,
                "actual": check_result.detail,
            }
        )
        if check_result.state == LinkState.OK:
            healthy_count += 1
        else:
            drift_count += 1
    return link_entries, healthy_count, drift_count


def _collect_untracked_entries(
    workspace_context: WorkspaceContext,
    repos: list[tuple[str, str]],
    links: list[tuple[str, str, str]],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    known_repos = {repo_rel_path for repo_rel_path, _ in repos}
    known_links = {(scope, link_rel_path) for scope, link_rel_path, _ in links}
    extra_repos = [
        {"rel_path": repo_rel_path, "url": redact_url_userinfo(url)}
        for repo_rel_path, url in sorted(scan_repos(workspace_context).items())
        if repo_rel_path not in known_repos
    ]
    extra_links = [
        {"scope": scope, "rel_path": link_rel_path, "target": target}
        for (scope, link_rel_path), target in sorted(scan_links(workspace_context).items())
        if (scope, link_rel_path) not in known_links
    ]
    return extra_repos, extra_links


def _collect_status_data(workspace_context: WorkspaceContext) -> dict[str, Any]:
    repos = load_repos(workspace_context)
    links = load_links(workspace_context)
    owners = load_repo_owners(workspace_context)
    repo_entries, repo_ok, repo_drift = _collect_repo_status_entries(workspace_context, repos, owners)
    link_entries, link_ok, link_drift = _collect_link_status_entries(workspace_context, links)
    extra_repos, extra_links = _collect_untracked_entries(workspace_context, repos, links)
    healthy_count = repo_ok + link_ok
    drift_count = repo_drift + link_drift + len(extra_repos) + len(extra_links)
    return {
        "root": workspace_context.to_manifest(workspace_context.root),
        "ok": drift_count == 0,
        "healthy_count": healthy_count,
        "drift_count": drift_count,
        "repos": repo_entries,
        "links": link_entries,
        "untracked_repos": extra_repos,
        "untracked_links": extra_links,
    }


def run_status(workspace_context: WorkspaceContext, output_format: str = "table") -> int:
    """Compare workspace repositories and symlinks against manifests and render status."""
    status_data = _collect_status_data(workspace_context)
    if output_format == "json":
        untracked_count = len(status_data["untracked_repos"]) + len(status_data["untracked_links"])
        payload = _build_pipe_envelope(
            command="workspace.status",
            ok=bool(status_data["ok"]),
            summary={
                "healthy": status_data["healthy_count"],
                "drift": status_data["drift_count"],
                "repos": len(status_data["repos"]),
                "links": len(status_data["links"]),
                "untracked": untracked_count,
            },
            items=_build_status_pipe_items(status_data),
            extra=status_data,
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if status_data["ok"] else 1

    print(f"[repos] {len(status_data['repos'])}개  (root: {status_data['root']})")
    for entry in status_data["repos"]:
        extra = (
            f"want {entry['url']}  got {entry['actual']}"
            if entry["state"] == RepoState.WRONG_REMOTE
            else entry["url"]
        )
        print(f"  {entry['state']:<13} {entry['owner']:<12} {entry['rel_path']:<50} {extra}")

    print(f"[links] {len(status_data['links'])}개")
    for entry in status_data["links"]:
        extra = (
            f"want {entry['target']}  got {entry['actual']}"
            if entry["state"] == LinkState.WRONG_TARGET
            else entry["target"]
        )
        print(f"  {entry['state']:<13} {entry['scope']:<8} {entry['rel_path']:<45} -> {extra}")

    untracked_total = len(status_data["untracked_repos"]) + len(status_data["untracked_links"])
    print(f"[untracked] {untracked_total}개 (목록에 없는 저장소·링크)")
    for entry in status_data["untracked_repos"]:
        print(f"  {'UNTRACKED':<13} {'repo':<8} {entry['rel_path']:<45} {entry['url']}")
    for entry in status_data["untracked_links"]:
        print(f"  {'UNTRACKED':<13} {entry['scope']:<8} {entry['rel_path']:<45} -> {entry['target']}")

    verdict = "일치" if status_data["ok"] else "어긋남 있음"
    print(f"요약: 정상 {status_data['healthy_count']}, 어긋남 {status_data['drift_count']} -> {verdict}")
    return 0 if status_data["ok"] else 1


def _collect_tools_status_data(workspace_context: WorkspaceContext) -> dict[str, Any]:
    tool_rows = load_tools(workspace_context)
    bin_link_names = set(bin_links(workspace_context))
    command_tools = [tool for tool in tool_rows if not tool.is_prereq]
    drift_count = 0
    healthy_count = 0
    entries: list[dict[str, str]] = []

    for tool in tool_rows:
        check_result = tool_state(workspace_context, tool)
        entries.append(
            {
                "cmd": tool.command,
                "provider": tool.provider,
                "package": tool.package,
                "state": check_result.state,
                "detail": check_result.detail,
            }
        )
        if check_result.state == ToolState.OK:
            healthy_count += 1
        else:
            drift_count += 1

    listed_names = {tool.command for tool in command_tools}
    unlisted = sorted(bin_link_names - listed_names)  # ---- 2
    extra_rows = sorted(listed_names - bin_link_names)
    drift_count += len(unlisted) + len(extra_rows)
    return {
        "ok": drift_count == 0,
        "healthy_count": healthy_count,
        "drift_count": drift_count,
        "tools": entries,
        "unlisted": unlisted,
        "extra": extra_rows,
        "prereq_count": len(tool_rows) - len(command_tools),
        "command_count": len(command_tools),
        "bin_link_count": len(bin_link_names),
        "listed_count": len(listed_names),
    }


def _render_tools_status_table(
    workspace_context: WorkspaceContext,
    status_data: dict[str, Any],
) -> None:
    print(
        f"[tools] 선행 도구 {status_data['prereq_count']} + 명령 {status_data['command_count']}  "
        f"(목록: {workspace_context.to_manifest(workspace_context.tools_file)})"
    )
    for entry in status_data["tools"]:
        if entry["state"] == ToolState.WRONG_PROVIDER:
            extra = f"want {entry['provider']} {entry['package']}  {entry['detail']}"
        else:
            extra = f"{entry['package']} {entry['detail']}".rstrip()
        print(f"  {entry['state']:<15} {entry['provider']:<8} {entry['cmd']:<24} {extra}")
    print(
        f"[bin 대조] links.tsv githubs bin/* {status_data['bin_link_count']}개 "
        f"vs tools.tsv 명령 {status_data['listed_count']}개"
    )
    for command_name in status_data["unlisted"]:
        print(f"  {'UNLISTED':<15} {command_name} (links.tsv 에만 있음)")
    for command_name in status_data["extra"]:
        print(f"  {'EXTRA':<15} {command_name} (tools.tsv 에만 있음)")
    verdict = "일치" if status_data["ok"] else "어긋남 있음"
    print(f"요약: 정상 {status_data['healthy_count']}, 어긋남 {status_data['drift_count']} -> {verdict}")


def run_tools_status(workspace_context: WorkspaceContext, output_format: str = "table") -> int:
    """Compare workspace/tools.tsv against machine state and links.tsv bin/* hub."""
    status_data = _collect_tools_status_data(workspace_context)
    if output_format == "json":
        payload = _build_pipe_envelope(
            command="workspace.tools.status",
            ok=bool(status_data["ok"]),
            summary={
                "healthy": status_data["healthy_count"],
                "drift": status_data["drift_count"],
                "prereqs": status_data["prereq_count"],
                "commands": status_data["command_count"],
            },
            items=list(status_data["tools"]),
            extra={
                "ok": status_data["ok"],
                "healthy_count": status_data["healthy_count"],
                "drift_count": status_data["drift_count"],
                "tools": status_data["tools"],
                "unlisted": status_data["unlisted"],
                "extra": status_data["extra"],
            },
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if status_data["ok"] else 1

    _render_tools_status_table(workspace_context, status_data)
    return 0 if status_data["ok"] else 1


def run_tools_audit(workspace_context: WorkspaceContext, output_format: str = "table") -> int:
    """Run reverse ~/githubs/bin coverage audit and print findings as table or JSON."""
    repo_rels = [repo_rel_path for repo_rel_path, _ in load_repos(workspace_context)]
    audit_report = audit_workspace_bins(
        workspace_context.root, repo_rels, workspace_context.tools_ignore_file
    )
    findings = audit_report.findings

    if output_format == "json":
        finding_items = [
            {
                "code": str(finding.code),
                "kind": finding.kind,
                "key": finding.key,
                "detail": finding.detail,
            }
            for finding in findings
        ]
        payload = _build_pipe_envelope(
            command="workspace.tools.audit",
            ok=len(findings) == 0,
            summary={
                "candidates": len(audit_report.candidates),
                "registered": audit_report.registered_count,
                "ignored": audit_report.ignored_count,
                "findings": len(findings),
            },
            items=finding_items,
            extra={
                "ok": len(findings) == 0,
                "candidate_count": len(audit_report.candidates),
                "registered_count": audit_report.registered_count,
                "ignored_count": audit_report.ignored_count,
                "findings": finding_items,
            },
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if not findings else 1

    print(
        f"[tools audit] 후보 {len(audit_report.candidates)} = bin 등록 {audit_report.registered_count} "
        f"+ 명시적 제외 {audit_report.ignored_count} "
        f"(제외 목록: {workspace_context.to_manifest(workspace_context.tools_ignore_file)})"
    )
    for finding in findings:
        print(f"  {finding.code:<15} {finding.kind:<9} {finding.key}  {finding.detail}")
    if not findings:
        print("요약: OK — 미분류 CLI 후보 0, 낡은 제외 항목 0, bin/README.md 일치")
        return 0
    print(f"요약: 어긋남 {len(findings)}건 -> 확인 필요")
    return 1


_LEGACY_EXPORTS: dict[str, object] = {
    "cmd_owner": run_owner,
    "cmd_status": run_status,
    "cmd_tools_status": run_tools_status,
    "cmd_tools_audit": run_tools_audit,
}


def __getattr__(name: str) -> object:
    if name in _LEGACY_EXPORTS:
        return _LEGACY_EXPORTS[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "run_owner",
    "run_status",
    "run_tools_audit",
    "run_tools_status",
]


# ======== 노트 ========
# 1 모르면 unknown 과 종료 1(TASK-179 B3)
#   설명: 목록 저장소 밖 경로는 담당을 추측하지 않는다. unknown 을 출력하고 1 로 끝나 에이전트가
#     유저에게 묻게 한다.
#   개념: fail-closed
# 2 bin/* 와 tools.tsv 명령 집합 대조(TASK-178 B2)
#   설명: links.tsv 의 githubs bin/* 이름과 tools.tsv 명령 이름이 같아야 한다. 한쪽에만 있으면
#     어긋남으로 세어 status 가 1 이 된다. 커밋된 두 목록은 테스트도 같은 규칙으로 검사한다.
#   관련: workspace/links.tsv, workspace/tools.tsv, TASK-178 B2

# ---
# title: capturer
# description: 현재 워크스페이스의 저장소·심볼릭 링크·bin 실행 파일 실체를 TSV 매니페스트로 원자적 기록하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 capturer.py 는 `bin/` 내 `*.bak` 항목과 개행·탭·제어문자 포함 셀을 검증 없이 직렬화해
#   TSV 레코드 주입(CWE-78/94) 및 격리 우회 위험이 있었다. 로버트 C. 마틴(클린 소프트웨어 SRP),
#   마틴 파울러(Extract Module), 톰 롱(굳코드 배드코드 Ch.4), OWASP ASVS v5.0, NIST SP 800-218 SSDF PW.7,
#   CWE-78/94, quarantined-context-guard 에 따라 셀 검증·*.bak 제외로 보강한다.
# [동작] 입력: WorkspaceContext · dry_run → 처리: 저장소·링크·bin/* 실체 스캔 및 기존 소유권/선행도구/비고 보존 →
#   출력: 결정론적 정렬 TSV 원자적 갱신 및 요약 로그
# [확인] tests/test_workspace.py, tests/test_idempotency_and_properties.py, arch-fitness.py --strict 로 검증한다.
# [한계] 읽기 전용 매니페스트 디렉터리 쓰기 실패는 write_manifest_file 을 통해 ManifestError 로 변환된다.
"""Deterministic manifest capturer for workspace/repos.tsv, links.tsv, and tools.tsv."""

from __future__ import annotations

import os

from toolchain.core.paths import is_quarantined_bak_path
from toolchain.core.tsv import validate_tsv_cell

from .manifests import (
    load_repo_owners,
    load_tools,
    render_tsv_manifest,
    write_manifest_file,
)
from .models import (
    LINKS_HEADER,
    PREREQ_ORDER,
    REPOS_HEADER,
    SCOPES,
    TOOLS_HEADER,
    Tool,
    WorkspaceContext,
)
from .scanner import scan_links, scan_repos, scandir_sorted
from .tool_classifier import classify_executable_provider


def prereq_sort_key(tool: Tool) -> tuple[int, int, str]:
    """Order prereq rows by PREREQ_ORDER first, then alphabetically."""
    if tool.command in PREREQ_ORDER:
        return (0, PREREQ_ORDER.index(tool.command), "")
    return (1, 0, tool.command)


def run_capture(workspace_context: WorkspaceContext, dry_run: bool) -> int:
    """Scan current repositories and symlinks and atomically rewrite repos.tsv and links.tsv."""
    repos = scan_repos(workspace_context)
    links = scan_links(workspace_context)
    owners = (  # ---- 1
        load_repo_owners(workspace_context) if os.path.exists(workspace_context.repos_file) else {}
    )
    repo_rows = [
        (repo_rel_path, remote_url, owners[repo_rel_path])
        if repo_rel_path in owners
        else (repo_rel_path, remote_url)
        for repo_rel_path, remote_url in repos.items()
    ]
    link_rows = [
        (scope, link_rel_path, link_target)
        for (scope, link_rel_path), link_target in links.items()
    ]
    write_manifest_file(  # ---- 2
        workspace_context.repos_file,
        render_tsv_manifest(REPOS_HEADER, repo_rows),
        dry_run,
    )
    write_manifest_file(
        workspace_context.links_file,
        render_tsv_manifest(LINKS_HEADER, link_rows),
        dry_run,
    )
    counts_by_scope = {
        scope: sum(1 for link_key in links if link_key[0] == scope) for scope in SCOPES
    }
    print(
        f"capture: 저장소 {len(repos)}, 링크 githubs {counts_by_scope['githubs']} "
        f"+ home {counts_by_scope['home']}"
    )
    return 0


def _capture_single_bin_entry(
    workspace_context: WorkspaceContext,
    bin_entry: os.DirEntry[str],
    existing_tools_by_command: dict[str, Tool],
) -> str | None:
    if not bin_entry.is_symlink() or is_quarantined_bak_path(bin_entry.path):
        return None
    classified_tool = (
        classify_executable_provider(workspace_context, os.path.realpath(bin_entry.path))
        if os.path.exists(bin_entry.path)
        else None
    )
    if classified_tool is None:
        if bin_entry.name in existing_tools_by_command:
            print(f"  KEEP          {bin_entry.name}: 실체를 분류할 수 없어 기존 행을 그대로 둠")
            return existing_tools_by_command[bin_entry.name].line
        print(
            f"  SKIP          {bin_entry.name}: 실체를 분류할 수 없고 기존 행도 없음 (손으로 추가하세요)"
        )
        return None

    note = classified_tool.note
    previous_tool = existing_tools_by_command.get(bin_entry.name)
    same_provider_pkg = previous_tool is not None and (
        previous_tool.provider,
        previous_tool.package,
    ) == (classified_tool.provider, classified_tool.package)
    if not note and same_provider_pkg and previous_tool is not None:
        note = previous_tool.note
    fields = [bin_entry.name, classified_tool.provider, classified_tool.package]
    if note:
        fields.append(note)
    for column_index, field_value in enumerate(fields):
        validate_tsv_cell(field_value, is_first_column=(column_index == 0))
    return "\t".join(fields)


def run_tools_capture(workspace_context: WorkspaceContext, dry_run: bool) -> int:
    """Rewrite command rows in workspace/tools.tsv from ~/githubs/bin while preserving prereq rows."""
    existing_tools = load_tools(workspace_context) if os.path.exists(workspace_context.tools_file) else []
    prereq_tools = sorted(  # ---- 3
        (tool for tool in existing_tools if tool.is_prereq), key=prereq_sort_key
    )
    existing_tools_by_command = {
        tool.command: tool for tool in existing_tools if not tool.is_prereq
    }

    command_lines = [
        captured_line
        for bin_entry in scandir_sorted(os.path.join(workspace_context.root, "bin"))
        if (
            captured_line := _capture_single_bin_entry(
                workspace_context, bin_entry, existing_tools_by_command
            )
        )
        is not None
    ]
    body_lines = [tool.line for tool in prereq_tools] + command_lines
    write_manifest_file(
        workspace_context.tools_file,
        "\n".join(list(TOOLS_HEADER) + body_lines) + "\n",
        dry_run,
    )
    print(f"capture: 선행 도구 {len(prereq_tools)}(보존) + 명령 {len(command_lines)}")
    return 0


_LEGACY_EXPORTS: dict[str, object] = {
    "cmd_capture": run_capture,
    "cmd_tools_capture": run_tools_capture,
}


def __getattr__(name: str) -> object:
    if name in _LEGACY_EXPORTS:
        return _LEGACY_EXPORTS[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "prereq_sort_key",
    "run_capture",
    "run_tools_capture",
]

# ======== 노트 ========
# 1 capture 는 담당을 보존(TASK-179 B2)
#   설명: capture 는 경로·URL 만 머신에서 알아낸다. 담당은 사람이 정한 값이라 기존 행의 값을
#   그대로 이어 붙인다. 새로 생긴 저장소는 담당 없이(2열) 들어가고 status 에 '-' 로 보인다.
#   관련: TASK-179 B2, TASK-178 (tools capture 비고 보존과 동일 패턴)
#   개념: 사람 지정 메타데이터 보존
# 2 결정적 출력(TASK-176 B5)
#   설명: 행을 정렬하고 고정 머리 주석으로 직렬화하므로 같은 머신 상태에서 capture 를 두 번
#   돌리면 바이트 단위까지 동일하다.
#   관련: TASK-176 B5, scripts/toolchain/core/tsv.py (노트 2)
#   개념: 결정성, 멱등성
# 3 capture 는 prereq 행을 보존(TASK-178 B5)
#   설명: 선행 도구 행은 bin/* 에서 알아낼 수 없어 손으로 적은 것이다. capture 는 명령 행만
#   다시 쓰고 prereq 행은 PREREQ_ORDER 고정 순서로 그대로 둔다.
#   관련: PREREQ_ORDER, TASK-178 B5, tests/test_workspace.py
#   개념: 수동 선언 행 보존

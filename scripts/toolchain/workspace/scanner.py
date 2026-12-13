# ---
# title: scanner
# description: ~/githubs 저장소·심볼릭 링크·원격 URL 상태를 StateCheckResult·열거형으로 읽기 전용 탐색·판정하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 scanner.py 는 `*.bak`/`*.BAK` 저장소·심링크를 그대로 캡처해 격리 규칙을 우회했고(CWE-59),
#   비-UTF-8 git 설정 출력 처리 경계가 취약했다. 닐 포드(The Hard Parts Ch.3), 마틴 파울러(Split Phase),
#   톰 롱(굳코드 배드코드 Ch.4), OWASP ASVS v5.0, CWE-59, RFC 3629, quarantined-context-guard 에 따라
#   StateCheckResult·run_captured·*.bak 격리 필터로 정비한다.
# [동작] 입력: WorkspaceContext 와 기대 저장소/링크 행 → 처리: run_captured 기반 git remote 조회,
#   깊이 1~3 디렉터리 순회, githubs/home 심링크 대조 → 출력: StateCheckResult 및 결정론적 정렬 스캔 딕셔너리
# [확인] tests/test_workspace.py, tests/test_idempotency_and_properties.py,
#   tests/test_round2_regressions.py 로 검증한다.
# [한계] 읽기 전용 모듈이며 디스크 상태를 변경하지 않는다.
"""Read-only filesystem and git scanner for workspace repositories and symlinks."""

from __future__ import annotations

import os
import subprocess

from toolchain.core.paths import is_path_within, is_quarantined_bak_path
from toolchain.core.process import run_captured

from .models import (
    HOME_LINK_DIRS,
    PROBE_TIMEOUT,
    REPO_SCAN_MAX_DEPTH,
    SCAN_EXCLUDE_NAMES,
    SCAN_EXCLUDE_TOP,
    LinkState,
    RepoState,
    StateCheckResult,
    WorkspaceContext,
)


def origin_url(repo_path: str) -> str | None:
    """Return origin remote URL, '' if git repo has no origin, or None if not a git repo."""
    if not os.path.exists(os.path.join(repo_path, ".git")):
        return None
    try:
        git_result = run_captured(
            ["git", "-C", repo_path, "remote", "get-url", "origin"],
            timeout_seconds=PROBE_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return ""
    return git_result.stdout.strip() if git_result.returncode == 0 else ""


def repo_state(
    workspace_context: WorkspaceContext,
    repo_rel_path: str,
    expected_url: str,
) -> StateCheckResult:
    """Compare one listed repository against disk state, returning StateCheckResult(state, detail)."""
    repo_abs_path = os.path.join(workspace_context.root, repo_rel_path)
    if not os.path.lexists(repo_abs_path):
        return StateCheckResult(RepoState.MISSING.value, "")
    actual_url = origin_url(repo_abs_path)
    if actual_url is None:
        return StateCheckResult(RepoState.WRONG_REMOTE.value, "(git 저장소 아님)")
    if actual_url != expected_url:
        return StateCheckResult(RepoState.WRONG_REMOTE.value, actual_url or "(origin 없음)")
    return StateCheckResult(RepoState.OK.value, "")


def link_state(
    workspace_context: WorkspaceContext,
    scope: str,
    link_rel_path: str,
    expected_target: str,
) -> StateCheckResult:
    """Compare one listed symlink against disk state, preserving exact readlink check (R1)."""
    link_abs_path = os.path.join(workspace_context.scope_root_dir(scope), link_rel_path)
    if not os.path.lexists(link_abs_path):
        return StateCheckResult(LinkState.MISSING.value, "")
    if not os.path.islink(link_abs_path):
        return StateCheckResult(LinkState.NOT_A_LINK.value, "")
    actual_target = os.readlink(link_abs_path)
    if actual_target != workspace_context.from_manifest(expected_target):
        return StateCheckResult(
            LinkState.WRONG_TARGET.value, workspace_context.to_manifest(actual_target)
        )
    if not os.path.exists(link_abs_path):
        return StateCheckResult(LinkState.DANGLING.value, "")
    return StateCheckResult(LinkState.OK.value, "")


def scandir_sorted(directory_path: str) -> list[os.DirEntry[str]]:  # ---- 1
    """Return directory entries sorted deterministically by entry name, or [] on OSError."""
    try:
        with os.scandir(directory_path) as dir_entries:
            return sorted(dir_entries, key=lambda entry: entry.name)
    except OSError:
        return []


def _walk_repos(
    workspace_context: WorkspaceContext,
    current_dir: str,
    parent_rel_path: str,
    depth: int,
    found_repos: dict[str, str],
) -> None:
    for entry in scandir_sorted(current_dir):
        if entry.name in SCAN_EXCLUDE_NAMES or (depth == 1 and entry.name in SCAN_EXCLUDE_TOP):
            continue
        if is_quarantined_bak_path(entry.path):
            continue
        if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
            continue
        entry_rel_path = f"{parent_rel_path}/{entry.name}" if parent_rel_path else entry.name
        remote_url = origin_url(entry.path)
        if remote_url and remote_url.startswith(workspace_context.owner_patterns):
            found_repos[entry_rel_path] = remote_url
        if depth < REPO_SCAN_MAX_DEPTH:
            _walk_repos(workspace_context, entry.path, entry_rel_path, depth + 1, found_repos)


def scan_repos(workspace_context: WorkspaceContext) -> dict[str, str]:
    """Scan depth 1..3 real directories under workspace root for owned git repositories."""
    found_repos: dict[str, str] = {}
    _walk_repos(workspace_context, workspace_context.root, "", 1, found_repos)
    return found_repos


def _scan_child_symlinks(
    workspace_context: WorkspaceContext,
    top_entry: os.DirEntry[str],
    found_links: dict[tuple[str, str], str],
) -> None:
    for child_entry in scandir_sorted(top_entry.path):
        if (
            child_entry.name not in SCAN_EXCLUDE_NAMES
            and child_entry.is_symlink()
            and not is_quarantined_bak_path(child_entry.path)
        ):
            link_rel_path = f"{top_entry.name}/{child_entry.name}"
            found_links[("githubs", link_rel_path)] = workspace_context.to_manifest(
                os.readlink(child_entry.path)
            )


def _scan_githubs_links(
    workspace_context: WorkspaceContext,
    found_links: dict[tuple[str, str], str],
) -> None:
    for top_entry in scandir_sorted(workspace_context.root):
        if top_entry.name in SCAN_EXCLUDE_NAMES or top_entry.name in SCAN_EXCLUDE_TOP:
            continue
        if is_quarantined_bak_path(top_entry.path):
            continue
        if top_entry.is_symlink():
            found_links[("githubs", top_entry.name)] = workspace_context.to_manifest(
                os.readlink(top_entry.path)
            )
            continue
        if top_entry.is_dir(follow_symlinks=False):
            _scan_child_symlinks(workspace_context, top_entry, found_links)


def _scan_home_links(
    workspace_context: WorkspaceContext,
    found_links: dict[tuple[str, str], str],
) -> None:
    workspace_roots = {
        os.path.normpath(workspace_context.root),
        os.path.realpath(workspace_context.root),
    }
    for sub_dir in HOME_LINK_DIRS:
        scan_dir = os.path.join(workspace_context.home, sub_dir) if sub_dir else workspace_context.home
        for entry in scandir_sorted(scan_dir):
            if not entry.is_symlink() or is_quarantined_bak_path(entry.path):
                continue
            raw_link_target = os.readlink(entry.path)
            expanded_target = workspace_context.from_manifest(raw_link_target)
            absolute_target = os.path.normpath(os.path.join(scan_dir, expanded_target))
            if any(
                is_path_within(absolute_target, workspace_root)
                for workspace_root in workspace_roots
            ):
                link_rel_path = f"{sub_dir}/{entry.name}" if sub_dir else entry.name
                found_links[("home", link_rel_path)] = workspace_context.to_manifest(raw_link_target)


def scan_links(workspace_context: WorkspaceContext) -> dict[tuple[str, str], str]:
    """Scan depth 1..2 symlinks in githubs root and home symlinks pointing into githubs root."""
    found_links: dict[tuple[str, str], str] = {}
    _scan_githubs_links(workspace_context, found_links)
    _scan_home_links(workspace_context, found_links)
    return found_links


# ======== 노트 ========
# 1 결정적 순회(TASK-176 B5)
#   설명: os.scandir 결과를 항상 이름순으로 정렬해 파일시스템 inode 순서에 관계없이
#   capture 와 status 가 바이트 단위까지 결정적으로 재현되도록 보장한다.
#   관련: TASK-176 B5, scripts/toolchain/workspace/capturer.py, tests/test_workspace.py
#   개념: 결정성, 멱등성

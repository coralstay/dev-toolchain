#!/usr/bin/env python3
# ---
# title: workspace
# description: toolchain.workspace 및 toolchain.core 패키지 파사드를 기존 CLI·import 계약 100% 호환으로 노출하는 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# task: TASK-176
# created_date: '2026-11-17'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 scripts/workspace.py 가 14개 내부 서브모듈에 직접 도달해 FF-06(Ce=14>12 · total_imports=17>15)
#   MUST 피트니스를 위반했다. 마틴 파울러(Hide Delegate · Facade), 닐 포드(Building Evolutionary Architectures FF-06),
#   마이클 페더스(레거시코드활용전략 Seam), 켄트 벡(Tidy First)에 따라 두 패키지 파사드(`toolchain.workspace`·
#   `toolchain.core`)만 import 해 Ce=2 · total_imports=5 로 축소하면서도 기존 83개 심볼 계약을 100% 유지한다.
# [동작] 입력: CLI 인자 또는 기존 심볼 import → 처리: toolchain.workspace · toolchain.core 패키지 파사드 위임 및
#   run_with_clean_sigpipe 로 조기 파이프 종료(SIGPIPE) 안전 처리 → 출력: 기존과 동일한 출력 및 종료 코드
# [확인] tests/test_workspace.py, tests/test_idempotency_and_properties.py,
#   tests/test_advanced_quality.py(FF-06)로 검증한다.
# [한계] 파사드 재노출 모듈이므로 테스트에서 내부 함수를 monkeypatch 할 때는 `toolchain.workspace.<submodule>`(예:
#   `toolchain.workspace.bootstrapper.run_bounded`)을 직접 대상으로 지정해야 한다.
"""Backward-compatible CLI entrypoint and thin facade over toolchain.workspace and toolchain.core."""

from __future__ import annotations

import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)  # ---- 1

from toolchain.core import (  # noqa: E402
    OWNERS,
    ManifestError,
    env_timeout,
    is_path_within,
    read_tsv_rows,
    relative_path_segments,
    render_tsv_manifest,
    run_bounded,
    run_with_clean_sigpipe,
)
from toolchain.workspace import (  # noqa: E402
    BLOCKING_PREREQS,
    BREW_SAFE_ENV,
    BUILD_PREFIX,
    CASK_PREFIX,
    CHECK_PREFIX,
    DEFAULT_GIT_TIMEOUT,
    DEFAULT_OWNER_PATTERNS,
    DEFAULT_TOOLS_TIMEOUT,
    GRADLE_NOTE,
    HOME_LINK_DIRS,
    LINKS_HEADER,
    OSS_IN_USE,
    PREREQ_CHECKS,
    PREREQ_METHODS,
    PREREQ_ORDER,
    PROBE_TIMEOUT,
    REPO_SCAN_MAX_DEPTH,
    REPOS_HEADER,
    SCAN_EXCLUDE_NAMES,
    SCAN_EXCLUDE_TOP,
    SCOPES,
    TOOL_PROVIDERS,
    TOOLS_HEADER,
    VENV_NOTE,
    ClassifiedTool,
    LinkState,
    RepoState,
    StateCheckResult,
    Step,
    Tool,
    ToolState,
    WorkspaceContext,
    bin_links,
    bin_path,
    build_note,
    build_parser,
    classify_executable_provider,
    clone_repository,
    cmd_bootstrap,
    cmd_capture,
    cmd_link,
    cmd_owner,
    cmd_status,
    cmd_tools,
    cmd_tools_audit,
    cmd_tools_capture,
    cmd_tools_install,
    cmd_tools_status,
    find_repo,
    git_timeout,
    link_state,
    load_links,
    load_repo_owners,
    load_repo_rows,
    load_repos,
    load_tools,
    main,
    origin_url,
    owner_of,
    parse_check,
    plan_install,
    prereq_guide,
    prereq_ok,
    prereq_sort_key,
    print_planned_action,
    repo_state,
    scan_links,
    scan_repos,
    scandir_sorted,
    tool_state,
    validate_tool_row,
    write_manifest_file,
)

# Backward-compatible aliases preserving legacy symbol names for tests and external scripts.
_LEGACY_EXPORTS: dict[str, object] = {"Ctx": WorkspaceContext}


def __getattr__(name: str) -> object:
    if name in _LEGACY_EXPORTS:
        return _LEGACY_EXPORTS[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


plan = print_planned_action
render = render_tsv_manifest
write_file = write_manifest_file
read_tsv = read_tsv_rows
validate_tool = validate_tool_row
under = is_path_within
parts_below = relative_path_segments
classify = classify_executable_provider
clone = clone_repository

__all__ = [
    "BLOCKING_PREREQS",
    "BREW_SAFE_ENV",
    "BUILD_PREFIX",
    "CASK_PREFIX",
    "CHECK_PREFIX",
    "DEFAULT_GIT_TIMEOUT",
    "DEFAULT_OWNER_PATTERNS",
    "DEFAULT_TOOLS_TIMEOUT",
    "GRADLE_NOTE",
    "HOME_LINK_DIRS",
    "LINKS_HEADER",
    "OSS_IN_USE",
    "OWNERS",
    "PREREQ_CHECKS",
    "PREREQ_METHODS",
    "PREREQ_ORDER",
    "PROBE_TIMEOUT",
    "REPOS_HEADER",
    "REPO_SCAN_MAX_DEPTH",
    "SCAN_EXCLUDE_NAMES",
    "SCAN_EXCLUDE_TOP",
    "SCOPES",
    "TOOLS_HEADER",
    "TOOL_PROVIDERS",
    "VENV_NOTE",
    "ClassifiedTool",
    "LinkState",
    "ManifestError",
    "RepoState",
    "StateCheckResult",
    "Step",
    "Tool",
    "ToolState",
    "WorkspaceContext",
    "bin_links",
    "bin_path",
    "build_note",
    "build_parser",
    "classify",
    "classify_executable_provider",
    "clone",
    "clone_repository",
    "cmd_bootstrap",
    "cmd_capture",
    "cmd_link",
    "cmd_owner",
    "cmd_status",
    "cmd_tools",
    "cmd_tools_audit",
    "cmd_tools_capture",
    "cmd_tools_install",
    "cmd_tools_status",
    "env_timeout",
    "find_repo",
    "git_timeout",
    "is_path_within",
    "link_state",
    "load_links",
    "load_repo_owners",
    "load_repo_rows",
    "load_repos",
    "load_tools",
    "main",
    "origin_url",
    "owner_of",
    "parse_check",
    "parts_below",
    "plan",
    "plan_install",
    "prereq_guide",
    "prereq_ok",
    "prereq_sort_key",
    "print_planned_action",
    "read_tsv",
    "relative_path_segments",
    "render",
    "repo_state",
    "run_bounded",
    "scan_links",
    "scan_repos",
    "scandir_sorted",
    "tool_state",
    "under",
    "validate_tool",
    "validate_tool_row",
    "write_file",
    "write_manifest_file",
]

if __name__ == "__main__":
    sys.exit(run_with_clean_sigpipe(main))  # ---- 2


# ======== 노트 ========
# 1 심볼릭 링크 진입점에서의 sys.path 보정(E402 예외 근거)
#   설명: ~/githubs/bin/workspace 등 심볼릭 링크나 외부 작업 디렉터리에서 직접 실행돼도
#     toolchain 패키지를 항상 찾도록 realpath 기준 scripts 디렉터리를 먼저 sys.path 에 넣는다.
#   관련: scripts/tools_audit.py, scripts/runtime/__main__.py
# 2 SIGPIPE 조기 파이프 종료 정리 및 CLI 위임
#   설명: `dev-toolchain workspace status | head -n 5` 처럼 다운스트림 파이프가 먼저 닫혀도
#     BrokenPipeError 트레이스백 없이 표준 종료 코드 141 로 종료하도록 run_with_clean_sigpipe 로 감싼다.
#   관련: scripts/toolchain/core/process.py, scripts/toolchain/workspace/cli.py (노트 1)

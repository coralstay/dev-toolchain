# ---
# title: workspace_pkg
# description: ~/githubs 저장소·심링크·실행 도구 매니페스트 관리 도메인 패키지(PEP 562 전체 공개 파사드)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 toolchain/workspace/__init__.py 가 16개 심볼만 재노출해 scripts/workspace.py 가 14개 내부 모듈에
#   직접 접근하며 FF-06(Ce=14>12 · total_imports=17>15) MUST 피트니스를 위반했다.
#   마틴 파울러(Hide Delegate · Facade), 닐 포드(Building Evolutionary Architectures FF-06),
#   PEP 562(https://peps.python.org/pep-0562/)에 따라 패키지 공개 API 전체를 지연 파사드로 노출한다.
# [동작] 입력: `from toolchain.workspace import <symbol>` → 처리: 요청된 심볼의 소속 서브모듈만 importlib 로
#   지연 로드 → 출력: Ce 팬아웃과 불필요한 eager 로드 없는 통합 공개 워크스페이스 API
# [확인] tests/test_workspace.py, tests/test_idempotency_and_properties.py,
#   tests/test_advanced_quality.py(FF-06)로 검증한다.
# [한계] Python 3.9+ 표준 라이브러리 전용(decision-26)이며 외부 패키지에 의존하지 않는다.
"""Modular workspace layout, symlink, and tool-inventory domain package with PEP 562 facade."""

from __future__ import annotations

import importlib

_EXPORT_TO_SUBMODULE: dict[str, str] = {
    "BLOCKING_PREREQS": "models",
    "BREW_SAFE_ENV": "models",
    "BUILD_PREFIX": "models",
    "CASK_PREFIX": "models",
    "CHECK_PREFIX": "models",
    "DEFAULT_GIT_TIMEOUT": "models",
    "DEFAULT_OWNER_PATTERNS": "models",
    "DEFAULT_TOOLS_TIMEOUT": "models",
    "GRADLE_NOTE": "models",
    "HOME_LINK_DIRS": "models",
    "LINKS_HEADER": "models",
    "OSS_IN_USE": "models",
    "PREREQ_CHECKS": "models",
    "PREREQ_METHODS": "models",
    "PREREQ_ORDER": "models",
    "PROBE_TIMEOUT": "models",
    "PROBE_TIMEOUT_SECONDS": "models",
    "REPOS_HEADER": "models",
    "REPO_SCAN_MAX_DEPTH": "models",
    "SCAN_EXCLUDE_NAMES": "models",
    "SCAN_EXCLUDE_TOP": "models",
    "SCOPES": "models",
    "TOOLS_HEADER": "models",
    "TOOL_PROVIDERS": "models",
    "VENV_NOTE": "models",
    "ClassifiedTool": "models",
    "LinkState": "models",
    "RepoState": "models",
    "StateCheckResult": "models",
    "Step": "models",
    "Tool": "models",
    "ToolState": "models",
    "WorkspaceContext": "models",
    "probe_homebrew_prefix": "models",
    "uv_tool_dir_for_home": "models",
    "bin_links": "manifests",
    "load_links": "manifests",
    "load_repo_owners": "manifests",
    "load_repo_rows": "manifests",
    "load_repos": "manifests",
    "load_tools": "manifests",
    "owner_of": "manifests",
    "parse_check": "manifests",
    "print_planned_action": "manifests",
    "validate_tool_row": "manifests",
    "write_manifest_file": "manifests",
    "link_state": "scanner",
    "origin_url": "scanner",
    "repo_state": "scanner",
    "scan_links": "scanner",
    "scan_repos": "scanner",
    "scandir_sorted": "scanner",
    "cmd_link": "linker",
    "run_link": "linker",
    "clone_repository": "bootstrapper",
    "cmd_bootstrap": "bootstrapper",
    "run_bootstrap": "bootstrapper",
    "env_timeout": "bootstrapper",
    "git_timeout": "bootstrapper",
    "bin_path": "tool_classifier",
    "build_note": "tool_classifier",
    "classify_executable_provider": "tool_classifier",
    "find_repo": "tool_classifier",
    "prereq_guide": "tool_classifier",
    "prereq_ok": "tool_classifier",
    "tool_state": "tool_classifier",
    "cmd_tools_install": "tool_installer",
    "run_tools_install": "tool_installer",
    "plan_install": "tool_installer",
    "cmd_capture": "capturer",
    "cmd_tools_capture": "capturer",
    "run_capture": "capturer",
    "run_tools_capture": "capturer",
    "prereq_sort_key": "capturer",
    "cmd_owner": "presenter",
    "cmd_status": "presenter",
    "cmd_tools_audit": "presenter",
    "cmd_tools_status": "presenter",
    "run_owner": "presenter",
    "run_status": "presenter",
    "run_tools_audit": "presenter",
    "run_tools_status": "presenter",
    "build_parser": "cli",
    "cmd_tools": "cli",
    "run_tools": "cli",
    "main": "cli",
}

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
    "PREREQ_CHECKS",
    "PREREQ_METHODS",
    "PREREQ_ORDER",
    "PROBE_TIMEOUT",
    "PROBE_TIMEOUT_SECONDS",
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
    "classify_executable_provider",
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
    "plan_install",
    "prereq_guide",
    "prereq_ok",
    "prereq_sort_key",
    "print_planned_action",
    "probe_homebrew_prefix",
    "repo_state",
    "run_bootstrap",
    "run_capture",
    "run_link",
    "run_owner",
    "run_status",
    "run_tools",
    "run_tools_audit",
    "run_tools_capture",
    "run_tools_install",
    "run_tools_status",
    "scan_links",
    "scan_repos",
    "scandir_sorted",
    "tool_state",
    "uv_tool_dir_for_home",
    "validate_tool_row",
    "write_manifest_file",
]


def __getattr__(name: str) -> object:
    submodule_name = _EXPORT_TO_SUBMODULE.get(name)  # ---- 1
    if submodule_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    submodule = importlib.import_module(f".{submodule_name}", __name__)
    value = getattr(submodule, name)
    globals()[name] = value
    return value


# ======== 노트 ========
# 1 PEP 562 지연 파사드(__getattr__)로 Ce 팬아웃과 불필요한 eager 로드 차단
#   설명: scripts/workspace.py 가 10여 개 내부 서브모듈에 직접 의존하지 않도록 단일 패키지 파사드로
#     심볼을 노출하되, 최초 접근 시 해당 서브모듈만 지연 로드해 startup 비용과 FF-06(Ce<=12)을 함께 지킨다.
#   관련: PEP 562(https://peps.python.org/pep-0562/), scripts/workspace.py

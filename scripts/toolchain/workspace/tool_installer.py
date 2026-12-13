# ---
# title: tool_installer
# description: workspace/tools.tsv 누락 도구 설치 계획(plan_install)·순차 실행(cmd_tools_install) 전담 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 tool_installer.py 는 무관한 캡처 책임(cmd_capture·cmd_tools_capture)과 bootstrapper 측면 결합
#   (env_timeout)을 포함하고 `cmd_tools_install`(CC=20)·`plan_install`(CC=15) 복잡도 상한(12)을 초과했다.
#   로버트 C. 마틴(클린 소프트웨어 SRP), 마틴 파울러(Split Phase · Move Function · Extract Function),
#   닐 포드(Building Evolutionary Architectures FF-03), POSIX.1-2024 Guideline 10(`--`, CWE-88)에 따라
#   캡처를 capturer.py 로 분리하고 env_timeout 을 core.process 로 이관해 응집도를 높인다.
# [동작] 입력: WorkspaceContext · dry_run → 처리: 선행 도구 분류, 누락 도구만 선별(upgrade/uninstall 금지),
#   유한 타임아웃 제어 순차 실행 후 cmd_link 호출 → 출력: 계획 로그 및 종료 코드
# [확인] tests/test_workspace.py(TASK-178 B1~B5), tests/test_round2_regressions.py,
#   tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] Xcode CLT·Homebrew 는 sudo/GUI 확인이 필요하므로 안내만 출력하고 즉시 중단한다(TASK-178 B3).
"""Cohesive split-phase installation planner and executor for workspace/tools.tsv."""

from __future__ import annotations

import os
import shutil
import sys

from toolchain.core.paths import is_path_within, resolve_confined_path
from toolchain.core.process import env_timeout, run_bounded

from .linker import run_link
from .manifests import (
    bin_links,
    is_safe_package_name,
    load_tools,
    parse_repo_build_spec,
    print_planned_action,
)
from .models import (
    BLOCKING_PREREQS,
    BREW_SAFE_ENV,
    DEFAULT_TOOLS_TIMEOUT,
    OSS_IN_USE,
    Step,
    Tool,
    WorkspaceContext,
)
from .tool_classifier import bin_path, prereq_guide, prereq_ok


def _is_brew_package_installed(brew_prefix: str | None, store_subdir: str, package_name: str) -> bool:
    if not brew_prefix or not is_safe_package_name(package_name):
        return False
    store_real = os.path.realpath(os.path.join(brew_prefix, store_subdir))
    pkg_dir = os.path.join(store_real, package_name)
    return os.path.isdir(pkg_dir) and is_path_within(
        os.path.realpath(pkg_dir), store_real, strict=True
    )


def _is_uv_tool_installed(uv_dir: str, package_name: str) -> bool:
    if not is_safe_package_name(package_name):
        return False
    uv_real = os.path.realpath(uv_dir)
    pkg_dir = os.path.join(uv_real, package_name)
    return os.path.isdir(pkg_dir) and is_path_within(
        os.path.realpath(pkg_dir), uv_real, strict=True
    )


def _resolve_repo_build_commands(
    workspace_context: WorkspaceContext,
    tool: Tool,
) -> tuple[str, tuple[tuple[str, ...], ...]] | None:
    try:
        repo_dir = resolve_confined_path(
            workspace_context.root, tool.package, allow_leaf_symlink=False
        )
    except ValueError as exc:
        print(f"  ERROR           repo     {tool.command}: {exc}", file=sys.stderr)
        return None
    if not os.path.isdir(repo_dir):
        print(
            f"  MISSING         repo     {tool.command}: 저장소 {tool.package} 가 없습니다 "
            "(먼저 'workspace bootstrap')"
        )
        return None
    parsed_build = parse_repo_build_spec(tool.note)
    if parsed_build is None:
        print(
            f"  ERROR           repo     {tool.command}: 허용되지 않은 빌드 프리셋입니다: {tool.note!r}",
            file=sys.stderr,
        )
        return None
    relative_subdir, argv_commands = parsed_build
    if relative_subdir is None:
        return repo_dir, argv_commands
    try:
        work_dir = resolve_confined_path(repo_dir, relative_subdir, allow_leaf_symlink=False)
    except ValueError as exc:
        print(f"  ERROR           repo     {tool.command}: {exc}", file=sys.stderr)
        return None
    return work_dir, argv_commands


def _plan_repo_build_steps(
    workspace_context: WorkspaceContext,
    command_tools: list[Tool],
) -> tuple[list[Step], int]:
    steps: list[Step] = []
    failed_count = 0
    seen_builds: set[tuple[str, tuple[str, ...]]] = set()
    for tool in command_tools:
        if tool.provider != "repo" or not tool.note or os.path.exists(bin_path(workspace_context, tool)):
            continue
        resolved = _resolve_repo_build_commands(workspace_context, tool)
        if resolved is None:
            failed_count += 1
            continue
        work_dir, argv_commands = resolved
        for argv_tuple in argv_commands:
            build_key = (work_dir, argv_tuple)
            if build_key not in seen_builds:
                seen_builds.add(build_key)
                cmd_display = " ".join(argv_tuple)
                steps.append(Step(f"(cd {work_dir} && {cmd_display})", list(argv_tuple), cwd=work_dir))
    return steps, failed_count


def _build_package_steps(
    formulas: list[str],
    all_casks: set[str],
    uv_tools: list[str],
    need_sync: bool,
    toolchain_install: str,
) -> list[Step]:
    brew_env = dict(os.environ, **BREW_SAFE_ENV)
    steps: list[Step] = []
    if formulas:
        steps.append(
            Step(
                "brew install --formula -- " + " ".join(formulas),
                ["brew", "install", "--formula", "--", *formulas],
                brew_env,
            )
        )
    if all_casks:
        cask_names = sorted(all_casks)
        steps.append(
            Step(
                "brew install --cask -- " + " ".join(cask_names),
                ["brew", "install", "--cask", "--", *cask_names],
                brew_env,
            )
        )
    for uv_package in uv_tools:
        steps.append(
            Step(f"uv tool install -- {uv_package}", ["uv", "tool", "install", "--", uv_package])
        )
    if need_sync:
        sync_argv = ["sh", toolchain_install, "sync"]
        steps.append(Step(" ".join(sync_argv), sync_argv))
    return steps


def _collect_missing_packages(
    workspace_context: WorkspaceContext,
    command_tools: list[Tool],
    requested_casks: set[str],
) -> tuple[list[str], set[str], list[str]]:
    brew_prefix = workspace_context.brew_prefix()  # ---- 1
    uv_dir = workspace_context.uv_tool_dir()
    formulas: set[str] = set()
    casks = set(requested_casks)
    uv_tools: set[str] = set()
    for tool in command_tools:
        if tool.provider == "brew" and not _is_brew_package_installed(brew_prefix, "Cellar", tool.package):
            formulas.add(tool.package)
        elif tool.provider == "cask" and not _is_brew_package_installed(brew_prefix, "Caskroom", tool.package):
            casks.add(tool.package)
        elif tool.provider == "uv-tool" and not _is_uv_tool_installed(uv_dir, tool.package):
            uv_tools.add(tool.package)
    return sorted(formulas), casks, sorted(uv_tools)


def _needs_oss_sync(
    workspace_context: WorkspaceContext,
    command_tools: list[Tool],
    link_targets: dict[str, str],
) -> bool:
    for tool in command_tools:
        if os.path.exists(bin_path(workspace_context, tool)):
            continue
        if tool.provider == "oss" or OSS_IN_USE in link_targets.get(tool.command, ""):
            return True
    return False


def plan_install(
    workspace_context: WorkspaceContext,
    tool_rows: list[Tool],
    requested_casks: set[str],
) -> tuple[list[Step], int]:
    """Select only missing tools and produce ordered install steps (never upgrading or uninstalling)."""
    link_targets = bin_links(workspace_context)
    command_tools = [tool for tool in tool_rows if not tool.is_prereq]
    formulas, all_casks, uv_tools = _collect_missing_packages(
        workspace_context, command_tools, requested_casks
    )
    need_sync = _needs_oss_sync(workspace_context, command_tools, link_targets)
    steps = _build_package_steps(  # ---- 2
        formulas, all_casks, uv_tools, need_sync, workspace_context.toolchain_install
    )
    repo_steps, build_failed = _plan_repo_build_steps(workspace_context, command_tools)
    steps.extend(repo_steps)
    return steps, build_failed


def _resolve_missing_prereqs(
    workspace_context: WorkspaceContext,
    tool_rows: list[Tool],
) -> tuple[list[Tool], set[str], int]:
    missing_prereqs = [
        tool for tool in tool_rows if tool.is_prereq and not prereq_ok(workspace_context, tool)
    ]
    blocking = [tool for tool in missing_prereqs if tool.command in BLOCKING_PREREQS]
    if blocking:
        return blocking, set(), 0
    requested_casks: set[str] = set()
    non_blocking_failures = 0
    for tool in missing_prereqs:
        cask_name = tool.cask_package
        if cask_name is not None:
            requested_casks.add(cask_name)
        else:
            print(f"  MISSING         prereq   {tool.command}: {prereq_guide(tool)}")
            non_blocking_failures += 1
    return [], requested_casks, non_blocking_failures


def _execute_install_steps(steps: list[Step], dry_run: bool, timeout_seconds: float) -> int:
    failed_count = 0
    for step in steps:
        print_planned_action(step.text)
        if dry_run:  # ---- 3
            continue
        failure_reason = run_bounded(step.argv, timeout_seconds, env=step.env, cwd=step.cwd)
        if failure_reason:
            print(f"  ERROR         {step.text}: {failure_reason}", file=sys.stderr)
            failed_count += 1
    return failed_count


def run_tools_install(workspace_context: WorkspaceContext, dry_run: bool) -> int:
    """Install missing tools in dependency order, halting early when blocking prereqs are absent."""
    tool_rows = load_tools(workspace_context)
    timeout_seconds = env_timeout("WORKSPACE_TOOLS_TIMEOUT", DEFAULT_TOOLS_TIMEOUT)
    blocking_prereqs, requested_casks, failed_count = _resolve_missing_prereqs(
        workspace_context, tool_rows
    )
    if blocking_prereqs:  # ---- 4
        for tool in blocking_prereqs:
            print(f"  MISSING         prereq   {tool.command}: {prereq_guide(tool)}")
        print("tools install: 선행 도구가 없어 아무것도 하지 않고 멈춥니다. 위 안내대로 설치한 뒤 다시 실행하세요")
        return 1

    steps, build_failed = plan_install(workspace_context, tool_rows, requested_casks)
    failed_count += build_failed
    if any(step.argv[0] == "brew" for step in steps) and not shutil.which("brew"):
        print("  MISSING         prereq   homebrew: dev-toolchain install (curl ... | sh) 로 설치하세요")
        print("tools install: Homebrew 가 없어 아무것도 하지 않고 멈춥니다")
        return 1
    if not steps and not failed_count:
        print("tools install: 할 일 없음 (빠진 실행 파일이 없습니다)")
    failed_count += _execute_install_steps(steps, dry_run, timeout_seconds)
    link_exit_code = run_link(workspace_context, dry_run, force=False)
    return 1 if failed_count or link_exit_code else 0


_LEGACY_EXPORTS: dict[str, object] = {"cmd_tools_install": run_tools_install}


def __getattr__(name: str) -> object:
    if name in _LEGACY_EXPORTS:
        return _LEGACY_EXPORTS[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["plan_install", "run_tools_install"]


# ======== 노트 ========
# 1 빠진 것만 설치, 업그레이드·삭제 없음(TASK-178 B1)
#   설명: Cellar·Caskroom·uv tool 폴더에 이미 있으면 설치 목록에서 뺀다. brew install 은
#     HOMEBREW_NO_INSTALL_UPGRADE 등으로 이미 있는 의존성을 올리지 않게 하고, upgrade·uninstall 은
#     어디서도 부르지 않는다.
#   관련: BREW_SAFE_ENV, TASK-178 B1
#   개념: 멱등
# 2 설치 순서(TASK-178 AC #3)
#   설명: brew formula -> cask -> uv tool -> dev-toolchain sync(oss) -> 저장소 빌드 -> link 순서다.
#     oss 의 일부는 Homebrew 실행 파일을 가리키므로 sync 는 brew 뒤에, link 는 모든 실체가 생긴 뒤에 온다.
#     같은 공급자는 한 번에 묶어 부른다.
#   관련: scripts/oss_sync.sh _populate_upstream_bins, TASK-178 AC #3
# 3 --dry-run 은 아무것도 실행하지 않음(TASK-178 B4)
#   설명: 계획 줄만 출력하고 외부 명령을 부르지 않는다. 마지막 link 단계도 같은 dry_run 값을 받는다.
#   관련: TASK-178 B4
# 4 Xcode CLT·Homebrew 가 없으면 안내만 하고 멈춤(TASK-178 B3)
#   설명: 둘 다 sudo 나 GUI 확인이 필요해 이 명령이 대신 설치하지 않는다. 설치 방법을 알려 주고
#     다른 단계는 하나도 실행하지 않은 채 1 로 끝난다. 설치는 dev-toolchain install(curl | sh) 몫이다.
#   관련: BLOCKING_PREREQS, scripts/install/01_bootstrap_asdf.sh, TASK-178 B3

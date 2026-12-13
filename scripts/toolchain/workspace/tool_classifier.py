# ---
# title: tool_classifier
# description: ~/githubs/bin 심링크 실체 경로를 공급자(brew·cask·uv-tool·oss·repo·system)로 분류·검증하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 tool_classifier.py 는 raw "cask:" 문자열 슬라이싱과 원시 상태 2-튜플에 의존해 의미·위치 결합이
#   있었다. 닐 포드(The Hard Parts Ch.3 Connascence), 마틴 파울러(Replace Primitive with Object),
#   CWE-78(https://cwe.mitre.org/data/definitions/78.html), Code Complete 2(Ch.8)에 따라 Tool.cask_package·
#   ToolState·StateCheckResult·run_captured 로 정비한다.
# [동작] 입력: WorkspaceContext 와 realpath 또는 Tool 행 → 처리: strict 경계 판정, shlex.quote 적용 빌드
#   메모 생성, 선행 도구(prereq) 프로브 → 출력: ClassifiedTool 또는 StateCheckResult
# [확인] tests/test_workspace.py, tests/test_round2_regressions.py(EC-13),
#   tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 빌드 메모 자동 추정은 Gradle(/build/install/)과 Python uv(.venv/bin/) 관례만 다룬다.
"""Executable provider classifier and prerequisite probe for workspace/tools.tsv."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess

from toolchain.core.paths import (
    is_path_within,
    relative_path_segments,
    validate_safe_relative_path,
)
from toolchain.core.process import run_captured

from .manifests import is_safe_package_name, parse_check
from .models import (
    ALLOWED_PREREQ_RUN_PROBES,
    BUILD_PREFIX,
    GRADLE_NOTE,
    OSS_IN_USE,
    PROBE_TIMEOUT,
    VENV_NOTE,
    ClassifiedTool,
    StateCheckResult,
    Tool,
    ToolState,
    WorkspaceContext,
)


def _cask_prereq_ok(workspace_context: WorkspaceContext, check_args: list[str]) -> bool:
    brew_prefix = workspace_context.brew_prefix()
    if not brew_prefix or len(check_args) != 1 or not is_safe_package_name(check_args[0]):
        return False
    caskroom_real = os.path.realpath(os.path.join(brew_prefix, "Caskroom"))
    cask_dir = os.path.join(caskroom_real, check_args[0])
    return os.path.isdir(cask_dir) and is_path_within(
        os.path.realpath(cask_dir), caskroom_real, strict=True
    )


def prereq_ok(workspace_context: WorkspaceContext, tool: Tool) -> bool:
    """Check whether a prerequisite tool is currently satisfied using allowlisted read-only probes."""
    parsed = parse_check(tool.note)
    if parsed is None:
        return False
    check_kind, check_args = parsed
    if check_kind == "which":
        return shutil.which(check_args[0]) is not None
    if check_kind == "cask":
        return _cask_prereq_ok(workspace_context, check_args)
    if tuple(check_args) not in ALLOWED_PREREQ_RUN_PROBES:
        return False
    try:
        probe_result = run_captured(check_args, timeout_seconds=PROBE_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe_result.returncode == 0


def prereq_guide(tool: Tool) -> str:
    """Return user-facing installation instruction for a missing prerequisite."""
    if tool.package == "manual":
        return "xcode-select --install 로 Xcode Command Line Tools 를 설치하세요 (GUI 확인이 필요해 직접 하지 않음)"
    if tool.package == "xcode-clt":
        return "Xcode Command Line Tools 에 들어 있습니다: xcode-select --install"
    if tool.package == "dev-toolchain":
        return "dev-toolchain install (curl ... | sh) 로 설치하세요 (Homebrew·asdf·런타임 담당)"
    cask_name = tool.cask_package
    return f"brew install --cask {cask_name if cask_name is not None else tool.package}"


def find_repo(resolved_path: str, workspace_root: str) -> str | None:
    """Walk upward from resolved_path to locate the nearest enclosing git repository under workspace_root."""
    current_dir = os.path.dirname(resolved_path)
    while is_path_within(current_dir, workspace_root, strict=True):
        if os.path.exists(os.path.join(current_dir, ".git")):
            return current_dir
        parent_dir = os.path.dirname(current_dir)
        if parent_dir == current_dir:
            break
        current_dir = parent_dir
    return None


def _format_cd_prefix(subproject_dir: str, repo_dir: str) -> str | None:
    if subproject_dir == repo_dir:
        return ""
    relative_subdir = os.path.relpath(subproject_dir, repo_dir)
    try:
        clean_subdir = validate_safe_relative_path(relative_subdir, label="서브프로젝트 경로")
    except ValueError:
        return None
    return f"cd {shlex.quote(clean_subdir)} && "  # ---- 1


def build_note(resolved_path: str, repo_dir: str) -> str:
    """Infer safe shell-quoted build command note for a repo-provided executable, or ''."""
    if "/build/install/" in resolved_path:
        project_dir = resolved_path.split("/build/install/", 1)[0]
        while is_path_within(project_dir, repo_dir):
            has_gradle = any(
                os.path.exists(os.path.join(project_dir, gradle_file))
                for gradle_file in ("build.gradle.kts", "build.gradle")
            )
            if has_gradle:
                cd_prefix = _format_cd_prefix(project_dir, repo_dir)
                return "" if cd_prefix is None else BUILD_PREFIX + cd_prefix + GRADLE_NOTE
            parent_dir = os.path.dirname(project_dir)
            if parent_dir == project_dir:
                break
            project_dir = parent_dir

    if "/.venv/bin/" in resolved_path:
        project_dir = resolved_path.split("/.venv/bin/", 1)[0]
        if is_path_within(project_dir, repo_dir):
            cd_prefix = _format_cd_prefix(project_dir, repo_dir)
            return "" if cd_prefix is None else BUILD_PREFIX + cd_prefix + VENV_NOTE
    return ""


def _classify_brew_path(brew_prefix: str | None, resolved_path: str) -> ClassifiedTool | None:
    if not brew_prefix:
        return None
    for provider, brew_subdir in (("brew", "Cellar"), ("cask", "Caskroom")):
        store_dir = os.path.join(brew_prefix, brew_subdir)
        segments = relative_path_segments(resolved_path, store_dir)
        if segments:
            version = segments[1] if len(segments) > 1 else ""
            return ClassifiedTool(provider, segments[0], version, "")
    return None


def _classify_workspace_repo_path(resolved_path: str, real_root: str) -> ClassifiedTool | None:
    repo_dir = find_repo(resolved_path, real_root)
    if repo_dir is None:
        return None
    return ClassifiedTool(
        "repo",
        os.path.relpath(repo_dir, real_root),
        "",
        build_note(resolved_path, repo_dir),
    )


def classify_executable_provider(
    workspace_context: WorkspaceContext,
    resolved_path: str,
) -> ClassifiedTool | None:
    """Classify resolved executable realpath into ClassifiedTool(provider, package, version, note)."""
    brew_match = _classify_brew_path(workspace_context.brew_prefix(), resolved_path)  # ---- 2
    if brew_match is not None:
        return brew_match

    uv_dir = workspace_context.uv_tool_dir()
    uv_segments = relative_path_segments(resolved_path, uv_dir)
    if uv_segments:
        return ClassifiedTool("uv-tool", uv_segments[0], "", "")

    real_root = os.path.realpath(workspace_context.root)
    oss_in_use_root = os.path.join(real_root, OSS_IN_USE.rstrip("/"))
    oss_segments = relative_path_segments(resolved_path, oss_in_use_root)
    if oss_segments:
        return ClassifiedTool("oss", oss_segments[0], "", "")

    if is_path_within(resolved_path, real_root, strict=True):
        return _classify_workspace_repo_path(resolved_path, real_root)

    if is_path_within(resolved_path, os.path.realpath(workspace_context.home)):
        return None
    return ClassifiedTool("system", resolved_path, "", "")


def bin_path(workspace_context: WorkspaceContext, tool: Tool) -> str:
    """Return path to ~/githubs/bin/<tool.command>."""
    return os.path.join(workspace_context.root, "bin", tool.command)


def tool_state(workspace_context: WorkspaceContext, tool: Tool) -> StateCheckResult:
    """Check one tools.tsv row against current machine state, returning StateCheckResult(state, detail)."""
    if tool.is_prereq:
        state = ToolState.OK.value if prereq_ok(workspace_context, tool) else ToolState.MISSING.value
        return StateCheckResult(state, "")
    command_link_path = bin_path(workspace_context, tool)
    if not os.path.exists(command_link_path):
        return StateCheckResult(ToolState.MISSING.value, "")
    resolved_path = os.path.realpath(command_link_path)
    classified_tool = classify_executable_provider(workspace_context, resolved_path)
    if classified_tool is None:
        return StateCheckResult(
            ToolState.WRONG_PROVIDER.value,
            f"got (분류 못 함) {workspace_context.to_manifest(resolved_path)}",
        )
    if (classified_tool.provider, classified_tool.package) != (tool.provider, tool.package):
        return StateCheckResult(
            ToolState.WRONG_PROVIDER.value,
            f"got {classified_tool.provider} {classified_tool.package}",
        )
    return StateCheckResult(ToolState.OK.value, classified_tool.version)


# ======== 노트 ========
# 1 빌드 메모 서브디렉터리 shlex.quote 적용(CWE-78 방어)
#   설명: 서브프로젝트 경로에 공백·쉘 메타문자가 있어도 나중에 `sh -c` 빌드 메모를 실행할 때
#     명령 주입이나 토큰 분리가 일어나지 않도록 `shlex.quote` 로 안전하게 감싼다.
#   관련: CWE-78, tests/test_round2_regressions.py
# 2 공급자 분류 우선순위와 HOME 내부 비저장소 경로 fail-closed
#   설명: brew/cask -> uv-tool -> @oss -> workspace repo -> system 순으로 가장 구체적인 소유자를
#     먼저 판정한다. HOME 안이지만 위 공급자 어디에도 속하지 않는 경로는 system 으로 오분류하지 않고
#     None 을 반환해 WRONG_PROVIDER 로 드러낸다.
#   관련: workspace/tools.tsv, TASK-178

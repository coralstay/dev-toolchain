# ---
# title: manifests
# description: workspace/repos·links·tools.tsv 읽기(core.tsv 위임)·검증·소유권 조회·OSError 방어 원자 저장 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 manifests.py 는 links.tsv·tools.tsv 경로 탐색(CWE-22), 비허용 `check: run`·자유 형식
#   `build:` 셸 명령 주입(CWE-78/94), 안전하지 않은 패키지명을 허용했다. 톰 홈버그(클린아키텍처 Ch.4/5),
#   닐 포드(The Hard Parts Ch.7 Shared Kernel), 톰 롱(굳코드 배드코드 Ch.4 입력 방벽), OWASP ASVS v5.0,
#   NIST SP 800-218 SSDF PW.7/PW.8, CWE-22/78/94 에 따라 화이트리스트 빌드 프리셋·경로 검증으로 보강한다.
# [동작] 입력: WorkspaceContext 와 매니페스트 내용 → 처리: core.tsv.read_tsv_records·core.ownership·
#   core.atomic_io 위임(OSError -> ManifestError 변환) → 출력: 정규화된 레코드 목록 또는 원자적 갱신 파일
# [확인] tests/test_workspace.py, tests/test_advanced_quality.py(CON-02),
#   tests/test_round2_regressions.py(test_11)로 검증한다.
# [한계] 매니페스트 쓰기는 UTF-8 LF 포맷으로 고정된다.
"""Manifest repository operations for repos.tsv, links.tsv, and tools.tsv."""

from __future__ import annotations

import os
import re
import shlex

from toolchain.core.atomic_io import atomic_write_text
from toolchain.core.errors import ManifestError
from toolchain.core.ownership import (
    load_repo_manifest_rows,
    resolve_owner,
)
from toolchain.core.ownership import (
    load_repo_owners as core_load_repo_owners,
)
from toolchain.core.ownership import (
    load_repo_rows as core_load_repo_rows,
)
from toolchain.core.paths import validate_safe_relative_path
from toolchain.core.tsv import read_tsv_records, read_tsv_rows, render_tsv_manifest

from .models import (
    ALLOWED_PREREQ_RUN_PROBES,
    BUILD_PREFIX,
    CHECK_PREFIX,
    GRADLE_NOTE,
    PREREQ_CHECKS,
    PREREQ_METHODS,
    SCOPES,
    TOOL_PROVIDERS,
    VENV_NOTE,
    Tool,
    WorkspaceContext,
)

_PREREQ_CHECK_MIN_WORDS = 2
_TOOL_ROW_WITH_NOTE_COLUMNS = 4
_SAFE_CMD_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._+-]*\Z")
_SAFE_PACKAGE_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.@+-]*\Z")
_SAFE_WHICH_BIN_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._+-]*\Z")
_MIN_PRINTABLE_ASCII = 32
_CD_PAIR_TOKENS = 2


def print_planned_action(message: str) -> None:
    """Print a planned filesystem/command action prefixed with '  + '."""
    print("  + " + message)


def load_repo_rows(workspace_context: WorkspaceContext) -> list[tuple[str, ...]]:
    """Load validated rows from workspace/repos.tsv."""
    return core_load_repo_rows(workspace_context.repos_file)


def load_repos(workspace_context: WorkspaceContext) -> list[tuple[str, str]]:
    """Return (repo_rel_path, remote_url) pairs from workspace/repos.tsv."""
    return [
        (row.rel_path, row.remote_url)
        for row in load_repo_manifest_rows(workspace_context.repos_file)
    ]


def load_repo_owners(workspace_context: WorkspaceContext) -> dict[str, str]:
    """Return {repo_rel_path: owner} mapping from workspace/repos.tsv."""
    return core_load_repo_owners(workspace_context.repos_file)


def owner_of(workspace_context: WorkspaceContext, target_path: str) -> str:
    """Resolve nearest (deepest) owning repo for target_path, honoring decision-25."""
    owners = load_repo_owners(workspace_context)
    return resolve_owner(workspace_context.root, owners, target_path)


def load_links(workspace_context: WorkspaceContext) -> list[tuple[str, str, str]]:
    """Load and validate (scope, link_rel_path, target) rows from workspace/links.tsv."""
    rows = read_tsv_rows(workspace_context.links_file, 3)
    validated: list[tuple[str, str, str]] = []
    for scope, link_rel_path, target in rows:
        if scope not in SCOPES:
            raise ManifestError(
                f"{workspace_context.links_file}: 알 수 없는 범위 {scope!r} ({link_rel_path})"
            )
        try:
            validate_safe_relative_path(
                link_rel_path, label=f"{workspace_context.links_file} 링크 경로"
            )
        except ValueError as exc:
            raise ManifestError(str(exc)) from exc
        validated.append((scope, link_rel_path, target))
    return validated


def bin_links(workspace_context: WorkspaceContext) -> dict[str, str]:
    """Return {cmd_name: target} for githubs bin/* entries in links.tsv."""
    return {
        link_rel_path[len("bin/") :]: target
        for scope, link_rel_path, target in load_links(workspace_context)
        if scope == "githubs" and link_rel_path.startswith("bin/")
    }


def parse_check(note: str) -> tuple[str, list[str]] | None:
    """Parse prereq verification note ('check: which|run|cask <args...>')."""
    if not note.startswith(CHECK_PREFIX):
        return None
    words = note[len(CHECK_PREFIX) :].split()
    if len(words) < _PREREQ_CHECK_MIN_WORDS or words[0] not in PREREQ_CHECKS:
        return None
    return words[0], words[1:]


def is_safe_package_name(package_name: str) -> bool:
    """Return True when package_name is a safe identifier without '/', '..', or leading '-'."""
    return bool(_SAFE_PACKAGE_RE.match(package_name)) and ".." not in package_name


def _split_cd_build_prefix(remaining: str) -> tuple[str | None, str] | None:
    if not remaining.startswith("cd "):
        return None, remaining
    if " && " not in remaining:
        return None
    cd_segment, tail = remaining.split(" && ", 1)
    try:
        cd_tokens = shlex.split(cd_segment)
        if len(cd_tokens) != _CD_PAIR_TOKENS or cd_tokens[0] != "cd":
            return None
        subdir = validate_safe_relative_path(cd_tokens[1], label="빌드 하위 경로")
    except ValueError:
        return None
    return subdir, tail.strip()


def parse_repo_build_spec(note: str) -> tuple[str | None, tuple[tuple[str, ...], ...]] | None:
    """Parse allowlisted `build:` note into (optional_relative_subdir, argv_commands) without sh."""
    if not note.startswith(BUILD_PREFIX):
        return None
    remaining = note[len(BUILD_PREFIX) :].strip()
    if not remaining:
        return None
    split_result = _split_cd_build_prefix(remaining)
    if split_result is None:
        return None
    relative_subdir, body = split_result
    if body == GRADLE_NOTE:
        return relative_subdir, (("./gradlew", "installDist"),)
    if body == VENV_NOTE:
        return relative_subdir, (
            ("uv", "venv", ".venv"),
            ("uv", "pip", "install", "--python", ".venv", "-e", "."),
        )
    return None


def _validate_prereq_check(location: str, tool: Tool) -> None:
    parsed = parse_check(tool.note)
    if parsed is None:
        raise ManifestError(
            f"{location}: prereq 비고는 'check: which|run|cask <인자>' 여야 합니다: {tool.line!r}"
        )
    check_kind, check_args = parsed
    if check_kind == "which" and (
        not check_args or not _SAFE_WHICH_BIN_RE.match(check_args[0])
    ):
        raise ManifestError(f"{location}: 안전하지 않은 which 프로브 인자입니다: {tool.line!r}")
    if check_kind == "cask" and (len(check_args) != 1 or not is_safe_package_name(check_args[0])):
        raise ManifestError(f"{location}: 안전하지 않은 cask 이름입니다: {tool.line!r}")
    if check_kind == "run" and tuple(check_args) not in ALLOWED_PREREQ_RUN_PROBES:
        raise ManifestError(
            f"{location}: 허용되지 않은 prereq 'check: run' 명령입니다: {tool.line!r}"
        )


def _validate_prereq_tool(location: str, tool: Tool) -> None:
    _validate_prereq_check(location, tool)
    cask_name = tool.cask_package
    if cask_name is not None:
        if not is_safe_package_name(cask_name):
            raise ManifestError(
                f"{location}: cask: 뒤에 안전한 cask 이름이 필요합니다 ({tool.command})"
            )
        return
    if tool.package not in PREREQ_METHODS:
        raise ManifestError(f"{location}: 알 수 없는 설치 방법 {tool.package!r} ({tool.command})")


def _validate_non_prereq_package(location: str, tool: Tool) -> None:
    if tool.provider in ("brew", "cask", "uv-tool", "oss"):
        if not is_safe_package_name(tool.package):
            raise ManifestError(
                f"{location}: 안전하지 않은 {tool.provider} 패키지 이름입니다: {tool.package!r}"
            )
        return
    if tool.provider == "repo":
        try:
            validate_safe_relative_path(tool.package, label=f"{location} repo 경로")
        except ValueError as exc:
            raise ManifestError(str(exc)) from exc
        if tool.note and parse_repo_build_spec(tool.note) is None:
            raise ManifestError(
                f"{location}: 허용된 repo 빌드 프리셋 형식이 아닙니다: {tool.line!r}"
            )
        return
    if tool.provider == "system" and (
        not os.path.isabs(tool.package)
        or ".." in tool.package.split("/")
        or any(ord(char) < _MIN_PRINTABLE_ASCII for char in tool.package)
    ):
        raise ManifestError(f"{location}: 안전하지 않은 system 경로입니다: {tool.package!r}")


def validate_tool_row(manifest_path: str, line_number: int, tool: Tool) -> None:
    """Validate provider, safe command/package names, prereq allowlists, and repo build presets."""
    location = f"{manifest_path}:{line_number}"
    if not tool.command.strip() or not tool.package.strip():
        raise ManifestError(
            f"{location}: 명령과 패키지 필드는 공백만으로 구성될 수 없습니다: {tool.line!r}"
        )
    if not _SAFE_CMD_RE.match(tool.command) or ".." in tool.command:
        raise ManifestError(f"{location}: 안전하지 않은 명령 이름입니다: {tool.command!r}")
    if tool.provider not in TOOL_PROVIDERS:
        raise ManifestError(f"{location}: 알 수 없는 공급자 {tool.provider!r} ({tool.command})")
    if tool.is_prereq:
        _validate_prereq_tool(location, tool)
        return
    _validate_non_prereq_package(location, tool)


def load_tools(workspace_context: WorkspaceContext) -> list[Tool]:
    """Load and validate workspace/tools.tsv via core.tsv, raising ManifestError on I/O or schema faults."""
    manifest_path = workspace_context.tools_file
    records = read_tsv_records(
        manifest_path,
        3,
        optional_columns=1,
        missing_hint="먼저 'workspace tools capture' 로 만드세요",
    )
    tools: list[Tool] = []
    seen_keys: set[tuple[bool, str]] = set()
    for record in records:
        note = record.cells[3] if len(record.cells) == _TOOL_ROW_WITH_NOTE_COLUMNS else ""
        tool = Tool(record.cells[0], record.cells[1], record.cells[2], note, record.raw_line)
        validate_tool_row(manifest_path, record.line_number, tool)
        entry_key = (tool.is_prereq, tool.command)  # ---- 1
        if entry_key in seen_keys:
            raise ManifestError(
                f"{manifest_path}:{record.line_number}: 같은 이름이 두 번 나옵니다: {tool.command}"
            )
        seen_keys.add(entry_key)
        tools.append(tool)
    return tools


def write_manifest_file(manifest_path: str, text: str, dry_run: bool) -> None:
    """Print planned write and atomically persist text when dry_run is False, wrapping OSError in ManifestError."""
    print_planned_action(f"write {manifest_path} ({text.count(chr(10))}줄)")
    if dry_run:
        return
    try:
        atomic_write_text(  # ---- 2
            manifest_path, text, follow_symlink=True, preserve_mode=True, use_lock=True
        )
    except OSError as exc:
        raise ManifestError(f"목록 파일을 쓸 수 없습니다: {manifest_path}: {exc}") from exc


__all__ = [
    "bin_links",
    "is_safe_package_name",
    "load_links",
    "load_repo_owners",
    "load_repo_rows",
    "load_repos",
    "load_tools",
    "owner_of",
    "parse_check",
    "parse_repo_build_spec",
    "print_planned_action",
    "render_tsv_manifest",
    "validate_tool_row",
    "write_manifest_file",
]

# ======== 노트 ========
# 1 prereq 행과 명령 행의 네임스페이스 분리 중복 검사
#   설명: 선행 도구(예: git/uv)와 ~/githubs/bin 명령 이름이 같아도 `(tool.is_prereq, tool.cmd)`
#   쌍으로 유일성을 검사해 각 영역 내부 중복만 ManifestError 로 차단한다.
#   관련: TASK-178, tests/test_workspace.py
#   개념: 도메인 불변식
# 2 읽기 전용 디렉터리 OSError -> ManifestError 경계 변환
#   설명: chmod 555 매니페스트 디렉터리 쓰기 실패 시 원시 PermissionError 트레이스백 대신
#   ManifestError 로 변환해 CLI 경계가 종료 코드 2 로 정리하게 한다.
#   관련: tests/test_round2_regressions.py (test_11), scripts/toolchain/workspace/cli.py
#   개념: 오류 경계, 원자적 쓰기

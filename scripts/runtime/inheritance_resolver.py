# ---
# title: inheritance_resolver
# description: WorkspacePaths 기반 RuntimeEnv 와 asdf 디렉터리 상속(local -> ancestor -> global)·repos.tsv 로딩 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 RuntimeEnv 가 WorkspacePaths 필드를 중복 정의했고, load_repo_targets 의 githubs_root 경계
#   검증 누락(CWE-22/59)과 HOME 외부 저장소의 무제한 상위 .tool-versions 탐색(CWE-427) 결함이 있었다.
#   마틴 파울러(리팩터링 2판 Duplicate Code · Change Function Declaration), 닐 포드(The Hard Parts Ch.3·7),
#   톰 롱(굳코드 배드코드 Ch.4), 실용주의 프로그래머(Design by Contract), OWASP ASVS v5.0, CWE-22/59/427,
#   clig.dev(https://clig.dev/#errors), POSIX.1-2024에 따라 경계 검증·상속 상한으로 정비한다.
# [동작] 입력: RuntimeEnv(env) · 저장소 경로 · 전역 SSOT 문서 → 처리: RepoManifestRow 기반 저장소 로드,
#   캐시된 local/상위 .tool-versions 파싱 및 I/O 오류 격리, local -> inherited -> global -> unset 해석 →
#   출력: EffectiveResolutionResult(선언·유효·무시·IO 오류)
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py
#   (test_ec07_and_ec32_chmod000_chmod555_and_invalid_utf8_no_traceback),
#   tests/test_round2_regressions.py 로 검증한다.
# [한계] 상위 디렉터리 탐색은 사용자 HOME 경계에서 멈춘다(asdf 기본 규약).
"""Effective runtime inheritance resolver (local -> ancestor -> global) and repo target loader."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from typing import NamedTuple

from toolchain.core.errors import ManifestError
from toolchain.core.ownership import load_repo_manifest_rows
from toolchain.core.paths import (
    WorkspacePaths,
    is_path_within,
    is_quarantined_bak_path,
    resolve_confined_path,
)

from .errors import ToolVersionsIOError
from .models import (
    UNSET_VERSION,
    EffectiveRuntime,
    Finding,
    FindingCode,
    FindingSeverity,
    RuntimeScope,
)
from .tool_versions import (
    ToolVersionsDoc,
    parse_tool_versions_file,
    verify_tool_versions_confinement,
)


@dataclass(frozen=True)
class RuntimeEnv(WorkspacePaths):
    """Runtime path context inheriting directly from WorkspacePaths (zero field duplication)."""

    @property
    def repos_tsv(self) -> str:
        """Return the resolved path to workspace/repos.tsv."""
        return self.repos_file


@dataclass(frozen=True)
class RepoTarget:
    """Repository entry to inspect."""

    rel_path: str
    abs_path: str
    owner: str


class EffectiveResolutionResult(NamedTuple):
    """Structured inheritance resolution result preserving 4-tuple unpacking compatibility."""

    declared: dict[str, str]
    effective: dict[str, EffectiveRuntime]
    ignored_runtimes: tuple[str, ...]
    io_findings: list[Finding]


def load_repo_targets(env: RuntimeEnv) -> list[RepoTarget]:
    """Load repositories strictly confined inside githubs_root from workspace/repos.tsv."""
    targets: list[RepoTarget] = []
    seen_real_paths: set[str] = set()
    rows = load_repo_manifest_rows(env.repos_tsv)
    githubs_real = os.path.realpath(env.githubs_root)

    for row in rows:
        owner = row.owner or "unknown"
        try:
            abs_path = resolve_confined_path(
                env.githubs_root, row.rel_path, allow_leaf_symlink=False
            )
        except ValueError as exc:
            raise ManifestError(f"{env.repos_tsv}: {exc}") from exc
        real_path = (
            os.path.realpath(abs_path) if os.path.exists(abs_path) else os.path.normpath(abs_path)
        )
        if os.path.exists(abs_path) and not is_path_within(real_path, githubs_real, strict=True):
            raise ManifestError(
                f"{env.repos_tsv}: 저장소 실경로가 워크스페이스 루트 밖으로 벗어납니다: {row.rel_path!r}"
            )
        if real_path not in seen_real_paths:
            seen_real_paths.add(real_path)
            targets.append(RepoTarget(rel_path=row.rel_path, abs_path=abs_path, owner=owner))
    return targets


def _format_source_label(path: str, env: RuntimeEnv) -> str:
    real_path = os.path.realpath(path)
    global_real = os.path.realpath(env.global_tool_versions)
    if real_path == global_real:
        return "global SSOT"
    normalized_path = os.path.normpath(path)
    if is_path_within(normalized_path, env.githubs_root, strict=True):  # ---- 1
        return os.path.relpath(normalized_path, os.path.normpath(env.githubs_root))
    if is_path_within(normalized_path, env.home, strict=True):
        return "~/" + os.path.relpath(normalized_path, os.path.normpath(env.home))
    return path


def _load_cached_doc(
    tool_versions_path: str,
    doc_cache: dict[str, ToolVersionsDoc | None],
    io_findings: list[Finding],
) -> ToolVersionsDoc | None:
    if tool_versions_path in doc_cache:
        return doc_cache[tool_versions_path]
    try:
        parsed = parse_tool_versions_file(tool_versions_path)
        doc_cache[tool_versions_path] = parsed
        return parsed
    except ToolVersionsIOError as exc:
        doc_cache[tool_versions_path] = None
        io_findings.append(
            Finding(
                severity=FindingSeverity.ERROR.value,
                code=FindingCode.IO_ERROR.value,
                runtime="*",
                message=str(exc),
            )
        )
        return None


def _is_trusted_ancestor_dir(directory_path: str) -> bool:
    try:
        dir_stat = os.stat(directory_path)
    except OSError:
        return False
    if (dir_stat.st_mode & stat.S_IWOTH) != 0:
        return False
    return not (hasattr(os, "getuid") and dir_stat.st_uid != os.getuid())


def _is_safe_ancestor_tool_versions(
    candidate_path: str,
    parent_dir: str,
    global_real: str,
) -> bool:
    if not os.path.isfile(candidate_path) or is_quarantined_bak_path(candidate_path):
        return False
    if os.path.realpath(candidate_path) == global_real:
        return False
    try:
        verify_tool_versions_confinement(candidate_path, parent_dir)
    except PermissionError:
        return False
    return True


def _collect_ancestor_tool_versions(repo_path: str, env: RuntimeEnv) -> list[str]:
    ancestors: list[str] = []
    current_dir = os.path.abspath(repo_path)
    home_real = os.path.realpath(env.home)
    githubs_real = os.path.realpath(env.githubs_root)
    global_real = os.path.realpath(env.global_tool_versions)
    stop_at_githubs = is_path_within(
        os.path.realpath(current_dir), githubs_real
    ) and not is_path_within(githubs_real, home_real)
    visited: set[str] = set()
    while True:
        parent_dir = os.path.dirname(current_dir)
        if parent_dir == current_dir or parent_dir in visited:
            break
        visited.add(parent_dir)
        parent_real = os.path.realpath(parent_dir)
        candidate_path = os.path.join(parent_dir, ".tool-versions")
        if _is_trusted_ancestor_dir(parent_dir) and _is_safe_ancestor_tool_versions(
            candidate_path, parent_dir, global_real
        ):
            ancestors.append(candidate_path)
        if parent_real == home_real or (stop_at_githubs and parent_real == githubs_real):  # ---- 2
            break
        current_dir = parent_dir
    return ancestors


def _resolve_single_runtime(
    runtime: str,
    declared: dict[str, str],
    local_tool_versions_path: str,
    ancestor_docs: list[tuple[str, ToolVersionsDoc]],
    global_doc: ToolVersionsDoc,
    env: RuntimeEnv,
) -> EffectiveRuntime:
    if runtime in declared:
        return EffectiveRuntime(
            name=runtime,
            version=declared[runtime],
            source=_format_source_label(local_tool_versions_path, env),
            scope=RuntimeScope.LOCAL.value,
        )
    for ancestor_path, ancestor_doc in ancestor_docs:
        if runtime in ancestor_doc.runtimes:
            return EffectiveRuntime(
                name=runtime,
                version=ancestor_doc.runtimes[runtime].version,
                source=_format_source_label(ancestor_path, env),
                scope=RuntimeScope.INHERITED.value,
            )
    if runtime in global_doc.runtimes:
        return EffectiveRuntime(
            name=runtime,
            version=global_doc.runtimes[runtime].version,
            source="global SSOT",
            scope=RuntimeScope.GLOBAL.value,
        )
    return EffectiveRuntime(
        name=runtime,
        version=UNSET_VERSION,
        source=UNSET_VERSION,
        scope=RuntimeScope.UNSET.value,
    )


def _load_local_declared(
    repo_path: str,
    local_tool_versions_path: str,
    doc_cache: dict[str, ToolVersionsDoc | None],
    io_findings: list[Finding],
) -> tuple[dict[str, str], tuple[str, ...]]:
    if not os.path.lexists(local_tool_versions_path):
        return {}, ()
    try:
        verify_tool_versions_confinement(local_tool_versions_path, repo_path)
    except PermissionError as exc:
        io_findings.append(
            Finding(
                severity=FindingSeverity.ERROR.value,
                code=FindingCode.IO_ERROR.value,
                runtime="*",
                message=str(exc),
            )
        )
        return {}, ()
    if not os.path.isfile(local_tool_versions_path):
        return {}, ()
    local_doc = _load_cached_doc(local_tool_versions_path, doc_cache, io_findings)
    if local_doc is None:
        return {}, ()
    declared = {
        runtime_name: entry.version for runtime_name, entry in local_doc.runtimes.items()
    }
    return declared, local_doc.ignored_runtimes


def resolve_effective_runtimes_with_errors(
    repo_path: str,
    env: RuntimeEnv,
    global_doc: ToolVersionsDoc,
    runtimes: tuple[str, ...],
    doc_cache: dict[str, ToolVersionsDoc | None],
) -> EffectiveResolutionResult:
    """Resolve declared, effective, ignored runtimes, plus any isolated I/O findings."""
    io_findings: list[Finding] = []
    local_tool_versions_path = os.path.join(repo_path, ".tool-versions")
    declared, ignored_runtimes = _load_local_declared(
        repo_path, local_tool_versions_path, doc_cache, io_findings
    )

    ancestor_docs: list[tuple[str, ToolVersionsDoc]] = []
    for ancestor_path in _collect_ancestor_tool_versions(repo_path, env):
        ancestor_doc = _load_cached_doc(ancestor_path, doc_cache, io_findings)
        if ancestor_doc is not None:
            ancestor_docs.append((ancestor_path, ancestor_doc))

    effective = {
        runtime: _resolve_single_runtime(
            runtime,
            declared,
            local_tool_versions_path,
            ancestor_docs,
            global_doc,
            env,
        )
        for runtime in runtimes
    }
    return EffectiveResolutionResult(
        declared=declared,
        effective=effective,
        ignored_runtimes=ignored_runtimes,
        io_findings=io_findings,
    )


def resolve_effective_runtimes(
    repo_path: str,
    env: RuntimeEnv,
    global_doc: ToolVersionsDoc,
    runtimes: tuple[str, ...],
    doc_cache: dict[str, ToolVersionsDoc | None],
) -> tuple[dict[str, str], dict[str, EffectiveRuntime], tuple[str, ...]]:
    """Backward-compatible wrapper returning (declared, effective, ignored_runtimes)."""
    resolution = resolve_effective_runtimes_with_errors(
        repo_path, env, global_doc, runtimes, doc_cache
    )
    return resolution.declared, resolution.effective, resolution.ignored_runtimes


# ======== 노트 ========
# 1 is_path_within 위임으로 HOME='/' 및 후행 슬래시 경계(EC-13) 처리
#   설명: 원시 `startswith(base + os.sep)` 는 `HOME="/"` 에서 `"//"` 를 만들어 매칭이 깨진다.
#   공용 `is_path_within(..., strict=True)` 에 위임해 루트·후행 슬래시 경로를 안전하게 라벨링한다.
#   관련: scripts/toolchain/core/paths.py, tests/test_round2_regressions.py (test_10 EC-13)
#   개념: 경로 경계 불변식
# 2 상위 .tool-versions 탐색의 HOME 종료 경계
#   설명: asdf 기본 해석 규약에 맞춰 저장소에서 상위 디렉터리로 올라가되 사용자 HOME 에
#   도달하면 탐색을 멈추며, 전역 SSOT 와 같은 파일은 inherited 후보에서 제외한다.
#   관련: tests/test_runtime.py
#   개념: 디렉터리 상속 규약

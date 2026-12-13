# ---
# title: candidate_discovery
# description: 저장소(git ls-files -z · OSError 안전 폴백)·pyproject.toml·@oss 번들에서 CLI 후보를 수집하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 candidate_discovery.py 는 `repo_rel_path` 경로 탐색(CWE-22), 대소문자 `.BAK`·심링크 대상
#   `.bak` 격리 우회(CWE-59), `pyproject.toml`·`@oss` 심링크 탈출을 차단하지 못했다. 닐 포드(FF-03),
#   마틴 파울러(Extract Function), 톰 롱(굳코드 배드코드 Ch.4), OWASP ASVS v5.0, CWE-22/59,
#   quarantined-context-guard, Git `git-ls-files(1)` `-z` 규약에 따라 경계 검증으로 보강한다.
# [동작] 입력: githubs 루트·저장소 상대 경로 목록 → 처리: run_captured 기반 `git ls-files -s -z` 및
#   OSError 방어 _safe_listdir 폴백·pyproject·@oss 후보 수집 → 출력: 결정론적 정렬 Candidate 목록
# [확인] tests/test_tools_audit.py, tests/test_round2_regressions.py,
#   tests/test_advanced_quality.py(FF-03)로 검증한다.
# [한계] 추적되지 않은(untracked) 파일은 실제 Git 저장소에서 의도적으로 제외하며,
#   읽기 불가 디렉터리는 안전하게 건너뛴다.
"""CLI candidate discovery across git repositories, pyproject.toml, and @oss bundles."""

from __future__ import annotations

import os
import re
import subprocess

from toolchain.core.paths import (
    is_path_within,
    is_quarantined_bak_path,
    resolve_confined_path,
)
from toolchain.core.process import run_captured

from .models import AUTO_SKIP_ROOT_FILES, Candidate, CandidateKind
from .pyproject_parser import parse_pyproject_scripts

_TEST_FILE_RE = re.compile(r"^(test_.+|.+_test)\.(py|sh)$")


def _safe_listdir(directory_path: str) -> list[str]:
    try:  # ---- 1
        return sorted(os.listdir(directory_path))
    except OSError:
        return []


def is_auto_skipped_exec(file_rel_path: str) -> bool:
    """Return True for build wrappers (gradlew) and test runner scripts automatically excluded."""
    base_name = os.path.basename(file_rel_path)
    if base_name in AUTO_SKIP_ROOT_FILES:
        return True
    return bool(_TEST_FILE_RE.match(base_name))


def _extract_git_exec_candidate(record: str, repo_path: str | None = None) -> str | None:
    if not record or "\t" not in record:
        return None
    meta_part, file_rel_path = record.split("\t", 1)
    mode_tokens = meta_part.split()
    if not mode_tokens or mode_tokens[0] != "100755":  # ---- 2
        return None
    if is_quarantined_bak_path(file_rel_path):
        return None
    if repo_path is not None and is_quarantined_bak_path(os.path.join(repo_path, file_rel_path)):
        return None
    if "/" not in file_rel_path or (
        file_rel_path.startswith("bin/") and file_rel_path.count("/") == 1
    ):
        return file_rel_path
    return None


def _list_git_exec_candidates(repo_path: str) -> list[str] | None:
    if not os.path.exists(os.path.join(repo_path, ".git")):
        return None
    try:
        process_result = run_captured(
            ["git", "-c", "core.quotepath=false", "-C", repo_path, "ls-files", "-s", "-z"],
            timeout_seconds=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if process_result.returncode != 0:
        return None

    candidates = [
        matched
        for record in process_result.stdout.split("\0")
        if (matched := _extract_git_exec_candidate(record, repo_path)) is not None
    ]
    return sorted(candidates)


def _collect_dir_exec_candidates(directory_path: str, rel_prefix: str = "") -> list[str]:
    found: list[str] = []
    for file_name in _safe_listdir(directory_path):
        full_path = os.path.join(directory_path, file_name)
        if (
            file_name.lower().endswith(".bak")
            or is_quarantined_bak_path(full_path)
            or not os.path.isfile(full_path)
            or os.path.islink(full_path)
        ):
            continue
        if os.access(full_path, os.X_OK):
            found.append(f"{rel_prefix}{file_name}")
    return found


def _list_filesystem_exec_candidates(repo_path: str) -> list[str]:
    candidates = _collect_dir_exec_candidates(repo_path)
    bin_subdir = os.path.join(repo_path, "bin")
    if os.path.isdir(bin_subdir) and not os.path.islink(bin_subdir):
        candidates.extend(_collect_dir_exec_candidates(bin_subdir, rel_prefix="bin/"))
    return sorted(candidates)


def list_repo_exec_candidates(repo_path: str) -> list[str]:
    """Return tracked executable (100755) files at repo root or `<repo>/bin/*`."""
    git_candidates = _list_git_exec_candidates(repo_path)
    if git_candidates is not None:
        return git_candidates
    return _list_filesystem_exec_candidates(repo_path)


def _discover_repo_candidates(githubs_root: str, repo_rel_path: str) -> list[Candidate]:
    try:
        repo_dir = resolve_confined_path(githubs_root, repo_rel_path, allow_leaf_symlink=False)
    except ValueError:
        return []
    if is_quarantined_bak_path(repo_dir) or not os.path.isdir(repo_dir):
        return []

    found: list[Candidate] = []
    pyproject_path = os.path.join(repo_dir, "pyproject.toml")
    if (
        os.path.isfile(pyproject_path)
        and not os.path.islink(pyproject_path)
        and not is_quarantined_bak_path(pyproject_path)
    ):
        for script_name, target_spec in sorted(parse_pyproject_scripts(pyproject_path).items()):
            found.append(
                Candidate(
                    kind=CandidateKind.PYPROJECT.value,
                    key=f"{repo_rel_path}:{script_name}",
                    repo_rel=repo_rel_path,
                    display_source=f"{repo_rel_path}/pyproject.toml ({script_name} = {target_spec})",
                    abs_path=pyproject_path,
                )
            )

    for file_rel_path in list_repo_exec_candidates(repo_dir):
        if is_auto_skipped_exec(file_rel_path):
            continue
        found.append(
            Candidate(
                kind=CandidateKind.REPO.value,
                key=f"{repo_rel_path}/{file_rel_path}",
                repo_rel=repo_rel_path,
                display_source=f"{repo_rel_path}/{file_rel_path}",
                abs_path=os.path.join(repo_dir, file_rel_path),
            )
        )
    return found


def _is_safe_oss_binary(
    full_path: str,
    package_real: str,
    githubs_real: str,
) -> bool:
    if is_quarantined_bak_path(full_path) or not os.path.isfile(full_path):
        return False
    if os.path.islink(full_path):
        target_real = os.path.realpath(full_path)
        if is_quarantined_bak_path(target_real):
            return False
        if is_path_within(target_real, githubs_real) and not is_path_within(
            target_real, package_real, strict=True
        ):
            return False
    return True


def _discover_oss_package_bins(
    oss_root_real: str,
    githubs_real: str,
    oss_package_name: str,
    seen_oss_names: set[str],
) -> list[Candidate]:
    package_dir = os.path.join(oss_root_real, oss_package_name)
    if is_quarantined_bak_path(package_dir) or not os.path.isdir(package_dir):
        return []
    package_real = os.path.realpath(package_dir)
    if not is_path_within(package_real, oss_root_real, strict=True):
        return []
    bin_dir = os.path.join(package_dir, "current", "bin")
    if not os.path.isdir(bin_dir) or not is_path_within(
        os.path.realpath(bin_dir), package_real, strict=True
    ):
        return []
    found: list[Candidate] = []
    for file_name in _safe_listdir(bin_dir):
        if (
            file_name.startswith(".")
            or file_name.lower().endswith(".bak")
            or file_name in seen_oss_names
        ):
            continue
        full_path = os.path.join(bin_dir, file_name)
        if not _is_safe_oss_binary(full_path, package_real, githubs_real):
            continue
        seen_oss_names.add(file_name)
        found.append(
            Candidate(
                kind=CandidateKind.OSS.value,
                key=file_name,
                repo_rel=f"opensource/in-use/{oss_package_name}",
                display_source=f"opensource/in-use/{oss_package_name}/current/bin/{file_name}",
                abs_path=full_path,
            )
        )
    return found


def _discover_oss_candidates(githubs_root: str) -> list[Candidate]:
    oss_root = os.path.join(githubs_root, "opensource", "in-use")
    if not os.path.isdir(oss_root):
        return []
    githubs_real = os.path.realpath(githubs_root)
    oss_root_real = os.path.realpath(oss_root)
    if not is_path_within(oss_root_real, githubs_real, strict=True):
        return []

    found: list[Candidate] = []
    seen_oss_names: set[str] = set()
    for oss_package_name in _safe_listdir(oss_root_real):
        found.extend(
            _discover_oss_package_bins(oss_root_real, githubs_real, oss_package_name, seen_oss_names)
        )
    return found


def discover_candidates(githubs_root: str, repo_rels: list[str]) -> list[Candidate]:
    """Collect CLI candidates from repos.tsv repositories and opensource/in-use/*/current/bin/*."""
    found: list[Candidate] = []
    for repo_rel_path in sorted(set(repo_rels)):
        if repo_rel_path == "bin":
            continue
        found.extend(_discover_repo_candidates(githubs_root, repo_rel_path))
    found.extend(_discover_oss_candidates(githubs_root))
    return found


# ======== 노트 ========
# 1 읽기 불가 디렉터리(chmod 000) OSError 격리
#   설명: 권한이 막힌 저장소나 하위 디렉터리에서도 감사 전체가 PermissionError 트레이스백으로
#   중단되지 않도록 빈 목록으로 안전하게 건너뛴다.
#   관련: tests/test_round2_regressions.py (test_11_workspace_cli_handles_permission_errors_cleanly_no_traceback)
#   개념: 장애 격리
# 2 git ls-files -s -z 의 100755 실행 비트 필터 및 *.bak 격리 제외
#   설명: Git 인덱스의 실행 파일 모드(`100755`)이면서 저장소 루트 또는 `<repo>/bin/*` 에 있는
#   파일만 CLI 후보로 간주하고, 백업 격리 파일(`*.bak`)과 비실행(100644) 보조 스크립트는 제외한다.
#   관련: tests/test_tools_audit.py
#   개념: Git index mode, 격리 파일 제외

# ---
# title: ownership
# description: workspace/repos.tsv 기반 소유권(decision-25) 파싱(RepoManifestRow)·최장 접두사 판정 SSOT 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-13'
# ---
# [왜] 기존 ownership.py 는 normpath 와 realpath 를 합집합(OR)으로 매칭해 저장소 내부 심링크가 외부·타담당
#   저장소를 가리켜도 원래 저장소 소유권을 돌려주는 CWE-59 우회 결함이 있었고, macOS APFS 대소문자 비구분
#   경로에서 하위 저장소 소유권 경계를 건너뛰었으며, repos.tsv 의 '../' 및 절대 경로를 검증하지 않았다.
#   톰 롱(굳코드 배드코드 Ch.4 Fail-Closed 입력 방벽), 닐 포드(The Hard Parts Ch.3·7),
#   실용주의 프로그래머(Design by Contract), Unicode UAX #15(https://unicode.org/reports/tr15/),
#   CWE-22(https://cwe.mitre.org/data/definitions/22.html), CWE-59(https://cwe.mitre.org/data/definitions/59.html),
#   OWASP ASVS v5.0, NIST SP 800-218 SSDF PW.1/PW.2, decision-25 에 근거해 정규 실경로 단일 판정으로 보강한다.
# [동작] 입력: repos.tsv 경로 및 조회 대상 경로 → 처리: rel_path 상대 경로 검증·OWNERS 검증, 깨진 심링크 fail-closed,
#   단일 realpath·대소문자 비구분 FS casefold·NFC 정규화 기반 최장 접두사 일치 판정 → 출력: 담당 또는 'unknown'
# [확인] tests/test_workspace.py(TASK-179), tests/test_advanced_quality.py,
#   tests/test_round5_regressions.py 로 검증한다.
# [한계] 담당 허용 값은 OWNERS 4종(claude · antigravity · claude-other · null)으로 고정되며,
#   미등록 경로·깨진 심링크·저장소 밖 탈출 심링크는 fail-closed 로 unknown 을 반환한다.
"""Single source of truth for workspace/repos.tsv parsing and decision-25 ownership resolution."""

from __future__ import annotations

import os
import unicodedata
from typing import NamedTuple

from .errors import ManifestError
from .paths import (
    is_case_insensitive_filesystem,
    is_path_within,
    validate_safe_relative_path,
)
from .tsv import read_tsv_rows

OWNERS: tuple[str, ...] = ("claude", "antigravity", "claude-other", "null")
NULL_OWNER = "null"
_REPO_ROW_REQUIRED_COLUMNS = 2
_REPO_ROW_WITH_OWNER_COLUMNS = 3


class RepoManifestRow(NamedTuple):
    """Typed row from workspace/repos.tsv replacing positional row[0]/row[1]/row[2] indexing."""

    rel_path: str
    remote_url: str
    owner: str = ""


def load_repo_rows(repos_file: str) -> list[tuple[str, ...]]:
    """Load and validate rows from workspace/repos.tsv (2 or 3 columns with validated rel_path/owner)."""
    rows = read_tsv_rows(repos_file, _REPO_ROW_REQUIRED_COLUMNS, optional_columns=1)
    for row in rows:
        try:
            validate_safe_relative_path(row[0], label=f"{repos_file} 저장소 경로")
        except ValueError as exc:
            raise ManifestError(str(exc)) from exc
        if len(row) == _REPO_ROW_WITH_OWNER_COLUMNS and row[2] not in OWNERS:  # ---- 1
            raise ManifestError(
                f"{repos_file}: {row[0]} 의 담당 '{row[2]}' 은 "
                f"{'/'.join(OWNERS)} 중 하나여야 합니다"
            )
    return rows


def load_repo_manifest_rows(repos_file: str) -> list[RepoManifestRow]:
    """Load validated RepoManifestRow records from workspace/repos.tsv."""
    return [
        RepoManifestRow(
            rel_path=row[0],
            remote_url=row[1],
            owner=row[2] if len(row) == _REPO_ROW_WITH_OWNER_COLUMNS else "",
        )
        for row in load_repo_rows(repos_file)
    ]


def load_repo_owners(repos_file: str) -> dict[str, str]:
    """Return mapping of repo relative path -> owner from workspace/repos.tsv."""
    return {row.rel_path: row.owner for row in load_repo_manifest_rows(repos_file) if row.owner}


def _resolve_query_path(githubs_root: str, target_path: str, cwd: str | None) -> str:
    if os.path.isabs(target_path):
        return target_path
    if target_path in (".", "..") or target_path.startswith(("./", "../")):
        base_cwd = cwd if cwd is not None else os.getcwd()
        return os.path.abspath(os.path.join(base_cwd, target_path))
    return os.path.join(githubs_root, target_path)


def _has_broken_symlink_component(raw_path: str) -> bool:
    """Return True when any existing symlink component along raw_path is dangling."""
    normalized = os.path.abspath(raw_path)
    parts = [part for part in normalized.split(os.sep) if part]
    current = os.sep
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(current) and not os.path.exists(current):
            return True
    return False


def _canonical_comparison_path(raw_path: str, *, case_insensitive: bool) -> str:
    real_path = os.path.realpath(raw_path)
    nfc_path = unicodedata.normalize("NFC", real_path)  # ---- 2
    return nfc_path.casefold() if case_insensitive else nfc_path


def resolve_owner(
    githubs_root: str,
    owners_by_rel_path: dict[str, str],
    target_path: str,
    *,
    cwd: str | None = None,
) -> str:
    """Resolve nearest enclosing owning repo strictly on canonical realpath (fail-closed unknown)."""
    if not target_path or "\x00" in target_path or "\x00" in githubs_root:
        return "unknown"
    raw_query = _resolve_query_path(githubs_root, target_path, cwd)
    if _has_broken_symlink_component(raw_query):
        return "unknown"
    case_insensitive = is_case_insensitive_filesystem(githubs_root)
    canonical_query = _canonical_comparison_path(raw_query, case_insensitive=case_insensitive)

    resolved_repos: list[tuple[str, str, str]] = []
    for repo_rel_path, owner in owners_by_rel_path.items():
        joined_repo_path = os.path.join(githubs_root, repo_rel_path)
        canonical_repo = _canonical_comparison_path(
            joined_repo_path, case_insensitive=case_insensitive
        )
        resolved_repos.append((canonical_repo, repo_rel_path, owner))

    resolved_repos.sort(  # ---- 3
        key=lambda item: (-item[0].count(os.sep), -len(item[0]), item[1])
    )
    for canonical_repo, _repo_rel_path, owner in resolved_repos:
        if is_path_within(canonical_query, canonical_repo):
            return owner
    return "unknown"  # ---- 4


__all__ = [
    "NULL_OWNER",
    "OWNERS",
    "RepoManifestRow",
    "load_repo_manifest_rows",
    "load_repo_owners",
    "load_repo_rows",
    "resolve_owner",
]

# ======== 노트 ========
# 1 담당 값 및 상대 경로 검증(TASK-179, CWE-22)
#   설명: rel_path 의 '../'·절대 경로·제어문자와 OWNERS 이외 담당 오타를 목록 로딩 경계에서
#   ManifestError(종료 2)로 즉시 차단한다.
#   관련: TASK-179, workspace/repos.tsv, dev-toolchain decision-25
#   개념: 입력 방벽, Fail-Closed
# 2 단일 realpath·F_GETPATH·NFC·대소문자 정규화(CWE-59, Unicode UAX #15)
#   설명: 미해석 normpath 와 realpath 를 OR 매칭하지 않고 오직 정규 realpath 하나만 비교해
#   외부·타담당 저장소 심링크 탈출을 차단하며, macOS APFS 의 F_GETPATH·casefold·NFC 정규화로
#   대문자 경로 변형이나 NFD/NFC 혼합에 의한 하위 저장소 소유권 우회를 막는다.
#   관련: tests/test_advanced_quality.py, tests/test_round5_regressions.py
#   개념: CWE-59, Unicode UAX #15 NFC, APFS 대소문자 정규화
# 3 가장 가까운 목록 저장소의 담당(TASK-179 B1·B3)
#   설명: 정규화된 저장소 실경로 깊이순으로 비교해 경로를 품은 가장 깊은 저장소의 담당을 낸다.
#   freeride/dev-toolchain 별칭 링크도 실경로 dev-tools/dev-toolchain 의 담당으로 정확히 풀린다.
#   관련: TASK-179, ~/githubs/freeride/dev-toolchain(별칭)
#   개념: 최장 접두사 일치
# 4 모르면 unknown 반환(TASK-179 B3)
#   설명: 목록 저장소 밖 경로·깨진 심링크·저장소 밖으로 탈출하는 심링크는 담당을 추측하지 않고
#   unknown 을 반환해 호출자가 종료 1 로 멈추고 유저에게 묻게 한다.
#   관련: TASK-179 B3, scripts/toolchain/workspace/presenter.py
#   개념: Fail-Closed

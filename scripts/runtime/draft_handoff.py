# ---
# title: draft_handoff
# description: 타 담당 저장소(decision-25)에 backlog draft 를 프로세스 그룹 안전·멱등 생성하는 어댑터 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 외부 `backlog` CLI 및 `git rev-parse` 호출을 패치 계획·적용 모듈에서 분리하고,
#   `toolchain.core.process.run_captured` 프로세스 그룹 회수 경로로 통합하며 축약 식별자를
#   정비한다. 톰 홈버그(클린아키텍처 Ch.4 Ports & Adapters),
#   마틴 파울러(PoEAA Gateway), 스티브 맥코넬(Code Complete 2 Ch.8·11), 읽기 쉬운 코드(Ch.2-3),
#   POSIX.1-2024(https://pubs.opengroup.org/onlinepubs/9799919799/),
#   CWE-78(https://cwe.mitre.org/data/definitions/78.html)에 근거한다.
# [동작] 입력: skip_owner PatchPlanItem · actor · backlog 바이너리 경로 → 처리: 활성 브랜치(main/master 외) 보호,
#   기존 중복 초안 검사, `backlog draft create` 프로세스 그룹 안전 실행 → 출력: 초안 처리 상태 문자열
# [확인] tests/test_runtime.py(test_patch_owner_guard_idempotent_drafts_and_active_branch_protection)로 검증한다.
# [한계] 활성 task/* 브랜치에서는 워킹트리를 보호하기 위해 자동 생성을 보류하고 안내만 반환한다.
"""Idempotent backlog draft handoff gateway for non-owned repositories (decision-25)."""

from __future__ import annotations

import os
import re
import subprocess

from toolchain.core.paths import is_path_within, is_quarantined_bak_path
from toolchain.core.process import run_captured

from .models import PatchPlanItem

_SUBPROCESS_TIMEOUT_SECONDS = 15


def _compile_token_boundary_pattern(token: str) -> re.Pattern[str]:
    return re.compile(  # ---- 1
        rf"(?<![A-Za-z0-9_.+-]){re.escape(token)}(?![A-Za-z0-9_.+-])",
        re.IGNORECASE,
    )


def current_git_branch(repo_path: str) -> str | None:
    """Return active git branch name, or None when not a git repo or command fails."""
    if not os.path.exists(os.path.join(repo_path, ".git")):
        return None
    try:
        process_result = run_captured(
            ["git", "-C", repo_path, "rev-parse", "--abbrev-ref", "HEAD"],
            timeout_seconds=_SUBPROCESS_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return None
    return process_result.stdout.strip() if process_result.returncode == 0 else None


def _is_safe_draft_file(full_path: str, repo_real: str) -> bool:
    if is_quarantined_bak_path(full_path):
        return False
    if os.path.islink(full_path):
        if not os.path.exists(full_path):
            return False
        if not is_path_within(os.path.realpath(full_path), repo_real, strict=True):
            return False
    return os.path.isfile(full_path)


def find_existing_runtime_draft(repo_path: str, runtime: str, target_version: str) -> str | None:
    """Return existing draft filename if a matching .tool-versions runtime draft already exists."""
    drafts_dir = os.path.join(repo_path, "backlog", "drafts")
    if not os.path.isdir(drafts_dir):
        return None
    repo_real = os.path.realpath(repo_path)
    runtime_pattern = _compile_token_boundary_pattern(runtime)
    version_pattern = _compile_token_boundary_pattern(target_version)
    try:
        draft_entries = sorted(os.listdir(drafts_dir))
    except OSError:
        return None
    for file_name in draft_entries:
        if not file_name.endswith(".md") or file_name.lower() == "readme.md":
            continue
        full_path = os.path.join(drafts_dir, file_name)
        if not _is_safe_draft_file(full_path, repo_real):
            continue
        try:
            with open(full_path, encoding="utf-8") as draft_file:
                content = draft_file.read()
        except (OSError, UnicodeDecodeError):
            continue
        if (
            ".tool-versions" in content.lower()
            and runtime_pattern.search(content)
            and version_pattern.search(content)
        ):
            return file_name
    return None


def _build_draft_description(item: PatchPlanItem, actor: str) -> str:
    return (
        f"## 배경 (Why)\n"
        f"`dev-toolchain runtime patch` 검사에서 이 저장소의 `{item.runtime}` 핀을 "
        f"`{item.old_version or '미지정'}` -> `{item.new_version}` 으로 "
        f"정렬할 필요가 확인되었다.\n\n"
        f"## 제안 동작 (How)\n"
        f"- 기존 `# @oss` 주석과 다른 런타임 핀을 보존하면서 `.tool-versions` 에 "
        f"`{item.runtime} {item.new_version}` 을 반영한다.\n\n"
        f"## 완료 판정 기준 (Verify)\n"
        f"- [ ] #1 `.tool-versions` 에 `{item.runtime} {item.new_version}` 이 기록되고 "
        f"`dev-toolchain runtime check --runtime {item.runtime}` 에서 통과한다\n"
        f"- [ ] #2 `{item.runtime} {item.new_version}` 환경에서 기존 테스트·린트가 통과한다\n\n"
        f"*(decision-25 규약에 따라 `{actor}` 가 초안만 작성하고 코드·설정은 손대지 않음 — "
        f"담당 `{item.owner}` 에이전트가 검토·반영)*"
    )


def _check_draft_preconditions(item: PatchPlanItem, backlog_bin: str | None) -> str | None:
    config_path = os.path.join(item.abs_path, "backlog", "config.yml")
    if not os.path.isfile(config_path):
        return "backlog 미사용 저장소 — 담당자에게 수동 안내 필요"
    if not backlog_bin:
        return "backlog CLI 미발견 — 초안 생성 생략"

    has_git_dir = os.path.exists(os.path.join(item.abs_path, ".git"))
    branch = current_git_branch(item.abs_path)
    if has_git_dir and not branch:
        return "git 브랜치를 확인할 수 없어 자동 초안 생성 보류 (fail-closed)"
    if branch and branch not in ("main", "master"):  # ---- 2
        return (
            f"활성 브랜치({branch}) 보호를 위해 자동 초안 생성 보류 — "
            "main worktree 에서 생성 권장"
        )

    existing_draft = find_existing_runtime_draft(item.abs_path, item.runtime, item.new_version)
    if existing_draft:
        return f"기존 초안 존재 — 중복 생성 생략 ({existing_draft})"
    return None


def try_create_draft(item: PatchPlanItem, actor: str, backlog_bin: str | None) -> str:
    """Create a backlog draft on main idempotently without disturbing active task branches."""
    skip_reason = _check_draft_preconditions(item, backlog_bin)
    if skip_reason is not None or backlog_bin is None:
        return skip_reason or "backlog CLI 미발견 — 초안 생성 생략"

    title = f".tool-versions {item.runtime} 버전을 {item.new_version}으로 고정"
    description = _build_draft_description(item, actor)
    try:
        process_result = run_captured(
            [
                backlog_bin,
                "draft",
                "create",
                title,
                "-l",
                f"runtime,{item.runtime},dev-toolchain",
                "-d",
                description,
            ],
            cwd=item.abs_path,
            timeout_seconds=_SUBPROCESS_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError) as exc:
        return f"backlog draft create 실행 오류: {exc}"
    if process_result.returncode != 0:
        detail = (process_result.stderr or process_result.stdout).strip()
        return f"backlog draft create 실패: {detail}"
    first_line = (process_result.stdout.strip().splitlines() or ["초안 생성 완료"])[0]
    return f"초안 생성됨 ({first_line})"


# ======== 노트 ========
# 1 토큰 경계 정규식으로 중복 초안 오매칭 방지
#   설명: 단순 부분 문자열 검색은 `3.14.1` 이 `3.14.11` 에 매칭되므로 영숫자·`.`·`+`·`-` 경계
#   부정 탐색을 사용해 정확한 런타임·버전 토큰만 기존 초안으로 판정한다.
#   관련: tests/test_runtime.py (test_patch_owner_guard_idempotent_drafts_and_active_branch_protection)
#   개념: 멱등성
# 2 활성 작업 브랜치 워킹트리 보호
#   설명: 담당 에이전트가 작업 중인 task/* 브랜치에 backlog draft 파일을 끼워 넣지 않도록
#   main/master 외 브랜치에서는 자동 생성을 보류하고 안내 메시지만 반환한다.
#   관련: dev-toolchain decision-25
#   개념: 저장소 소유권 경계

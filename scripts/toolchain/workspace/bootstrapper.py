# ---
# title: bootstrapper
# description: 없는 저장소를 유한 타임아웃·OSError 격리·롤백 가드로 git clone 한 뒤 심링크를 복원하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 bootstrapper.py 는 env_timeout() 을 잘못 보유해 tool_installer.py 와 측면 결합을 유발했고,
#   cmd_bootstrap 의 os.makedirs() 가 읽기 전용 WORKSPACE_ROOT(chmod 555)에서 미처리 PermissionError
#   트레이스백으로 크래시했다. 마틴 파울러(Move Function), 톰 홈버그(클린아키텍처 오류 경계),
#   POSIX.1-2024 Section 12.2 Guideline 10(`--`), CWE-88 에 따라 env_timeout 을 core.process 로 이관하고
#   저장소별 OSError 격리를 적용한다.
# [동작] 입력: WorkspaceContext · dry_run → 처리: MISSING 저장소만 부모 디렉터리 OSError 격리 생성 후
#   타임아웃 제어 clone(실패 시 dest 정리), WRONG-REMOTE 보호 후 cmd_link 호출 → 출력: 진행 로그 및 종료 코드
# [확인] tests/test_workspace.py, tests/test_round2_regressions.py 로 검증한다.
# [한계] 이미 존재하는 저장소의 pull·reset·remote 변경은 수행하지 않는다(TASK-176 B3).
"""Repository bootstrapping with bounded git clone timeout, per-repo OSError isolation, and rollback."""

from __future__ import annotations

import os
import re
import shutil
import sys

from toolchain.core.paths import redact_url_userinfo, resolve_confined_path
from toolchain.core.process import env_timeout, run_bounded

from .linker import run_link
from .manifests import load_repos, print_planned_action
from .models import DEFAULT_GIT_TIMEOUT, RepoState, WorkspaceContext
from .scanner import repo_state

_MIN_PRINTABLE_ASCII = 32
_DEL_ASCII = 127
_SCP_GIT_URL_RE = re.compile(r"\A[A-Za-z0-9._-]+@[A-Za-z0-9._-]+:[^\s]+\Z")


def git_timeout() -> float:  # ---- 1
    """Return configured wall-clock timeout for git clone operations."""
    return env_timeout("WORKSPACE_GIT_TIMEOUT", DEFAULT_GIT_TIMEOUT)


def _is_allowed_uri_scheme(cleaned: str) -> bool:
    if any(char.isspace() for char in cleaned):
        return False
    if cleaned.startswith(("https://", "ssh://")):
        return len(cleaned.split("://", 1)[1]) > 0
    return (
        cleaned.startswith("file://")
        and os.environ.get("WORKSPACE_ALLOW_FILE_URL", "").strip() == "1"
        and len(cleaned) > len("file://")
    )


def _is_allowed_remote_scheme(cleaned: str) -> bool:
    if "://" in cleaned:
        return _is_allowed_uri_scheme(cleaned)
    if "::" in cleaned:
        return False
    if cleaned.startswith("/"):
        return ".." not in cleaned.split("/")
    return bool(_SCP_GIT_URL_RE.match(cleaned))


def _validate_remote_url(remote_url: str) -> str | None:
    cleaned = remote_url.strip()
    safe_display = redact_url_userinfo(remote_url)
    if not cleaned or cleaned != remote_url:
        return f"유효하지 않은 원격 URL 입니다: {safe_display!r}"
    if cleaned.startswith("-") or any(
        ord(ch) < _MIN_PRINTABLE_ASCII or ord(ch) == _DEL_ASCII for ch in cleaned
    ):
        return f"안전하지 않은 원격 URL(옵션/제어문자 금지): {safe_display!r}"
    if not _is_allowed_remote_scheme(cleaned):
        return f"허용되지 않은 원격 URL 스킴입니다(https/ssh/git@ 만 허용): {safe_display!r}"
    return None


def _cleanup_partial_destination(destination_dir: str) -> None:
    if not os.path.lexists(destination_dir):
        return
    if os.path.islink(destination_dir) or os.path.isfile(destination_dir):
        try:
            os.unlink(destination_dir)
        except OSError:
            return
    else:
        shutil.rmtree(destination_dir, ignore_errors=True)


def clone_repository(remote_url: str, destination_dir: str, timeout_seconds: float) -> str | None:
    """Clone remote_url into destination_dir with CWE-88/scheme guard and rollback on failure."""
    url_error = _validate_remote_url(remote_url)
    if url_error:
        return url_error
    git_env = dict(
        os.environ,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https:ssh:file",
        GIT_CONFIG_COUNT="1",
        GIT_CONFIG_KEY_0="protocol.ext.allow",
        GIT_CONFIG_VALUE_0="never",
    )
    failure_reason = run_bounded(
        [
            "git",
            "clone",
            "-c",
            "protocol.ext.allow=never",
            "--quiet",
            "--",
            remote_url,
            destination_dir,
        ],
        timeout_seconds,
        env=git_env,
    )
    if failure_reason:
        _cleanup_partial_destination(destination_dir)  # ---- 2
    return failure_reason


def _clone_missing_repo(
    repo_rel_path: str,
    remote_url: str,
    destination_dir: str,
    timeout_seconds: float,
    dry_run: bool,
) -> bool:
    print_planned_action(f"git clone {redact_url_userinfo(remote_url)} {destination_dir}")
    if dry_run:
        return True
    try:
        os.makedirs(os.path.dirname(destination_dir), exist_ok=True)
    except OSError as exc:
        print(f"  ERROR         {repo_rel_path}: {exc}", file=sys.stderr)
        return False
    failure_reason = clone_repository(remote_url, destination_dir, timeout_seconds)
    if failure_reason:
        print(f"  ERROR         {repo_rel_path}: {failure_reason}", file=sys.stderr)
        return False
    return True


def run_bootstrap(workspace_context: WorkspaceContext, dry_run: bool) -> int:
    """Clone missing repositories from repos.tsv and reconcile links without touching existing repos."""
    repos = load_repos(workspace_context)
    timeout_seconds = git_timeout()
    failed_count = 0
    for repo_rel_path, remote_url in repos:
        try:
            destination_dir = resolve_confined_path(
                workspace_context.root, repo_rel_path, allow_leaf_symlink=False
            )
        except ValueError as exc:
            print(f"  ERROR         {repo_rel_path}: {exc}", file=sys.stderr)
            failed_count += 1
            continue
        check_result = repo_state(workspace_context, repo_rel_path, remote_url)
        if check_result.state == RepoState.OK:
            continue
        if check_result.state == RepoState.WRONG_REMOTE:  # ---- 3
            print(
                f"  WRONG-REMOTE  {repo_rel_path}: want {redact_url_userinfo(remote_url)} "
                f"got {redact_url_userinfo(check_result.detail)} (이미 있는 폴더라 그대로 둠)"
            )
            failed_count += 1
            continue
        if not _clone_missing_repo(
            repo_rel_path, remote_url, destination_dir, timeout_seconds, dry_run
        ):
            failed_count += 1
    link_exit_code = run_link(workspace_context, dry_run, force=False)
    return 1 if failed_count or link_exit_code else 0


_LEGACY_EXPORTS: dict[str, object] = {"cmd_bootstrap": run_bootstrap}


def __getattr__(name: str) -> object:
    if name in _LEGACY_EXPORTS:
        return _LEGACY_EXPORTS[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["clone_repository", "env_timeout", "git_timeout", "run_bootstrap"]

# ======== 노트 ========
# 1 git clone 벽시계 타임아웃
#   설명: DNS·TCP 단계에서 멈춘 clone 은 git 자체로는 끝나지 않는다. WORKSPACE_GIT_TIMEOUT
#   (기본 300초)이 지나면 run_bounded 가 새 세션의 프로세스 그룹 전체에 SIGKILL 을 보낸다.
#   관련: scripts/toolchain/core/process.py (노트 1), scripts/lib/lock_and_proc.sh (lt_run_with_timeout)
#   개념: 프로세스 그룹, 벽시계 타임아웃
# 2 실패한 clone 의 반쯤 만든 폴더 정리
#   설명: MISSING 일 때만 clone 하므로 destination_dir 는 이번 실행이 만든 것이다. 남겨 두면
#   다음 실행에서 '이미 있는 저장소'로 보여 TASK-176 B3 때문에 영영 복구하지 못한다.
#   관련: TASK-176 B3, tests/test_workspace.py (test_bootstrap_clone_timeout)
#   개념: 롤백, 멱등 복구
# 3 이미 있는 저장소는 건드리지 않음(TASK-176 B3)
#   설명: bootstrap 은 없는 저장소만 clone 한다. 원격이 다른 폴더도 pull·reset·remote 변경
#   없이 보고만 하고 실패로 센다.
#   관련: TASK-176 B3, tests/test_workspace.py (test_bootstrap_does_not_change_wrong_remote)
#   개념: 비파괴 부트스트랩

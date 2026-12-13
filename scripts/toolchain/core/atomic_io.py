# ---
# title: atomic_io
# description: fcntl.flock 직렬화·심링크/권한 보존·fsync 원자 파일 쓰기 및 POSIX 원자 심링크 교체 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 쓰기 경로의 경합·권한 강등·심링크 TOCTOU 와 `follow_symlink=False` 락 키 불일치에 더해,
#   공유 /tmp 락 디렉터리 심링크/0777 하이재킹(CWE-59/377), file_lock() 의 O_NOFOLLOW 누락,
#   follow_symlink=False 시 _existing_target_mode() 가 심링크 대상을 따라가 0777 및 특수 비트(0o7000)를
#   복제하는 권한 상승(CWE-732) 결함이 있었다. 마틴 클레프만(DDIA Ch.3·7), 톰 롱(굳코드 배드코드 Ch.4),
#   POSIX.1-2024 rename(2)·realpath(3)·open(2) O_NOFOLLOW, NIST SP 800-218 SSDF PW.1/PW.2,
#   CWE-59/367/377/732 에 근거해 Fail-Closed 락 디렉터리·O_NOFOLLOW·0o777 마스킹으로 보강한다.
# [동작] 입력: 대상 경로와 UTF-8 본문(또는 심링크 대상) 및 follow_symlink 정책 → 처리: XDG_RUNTIME_DIR
#   우선·lstat 검증 0700 락 디렉터리와 O_NOFOLLOW fstat 검증 flock 획득, follow_symlink 일치 권한 조회(0o777
#   마스크), CSPRNG 임시 파일/심링크 + flush+fsync+os.replace+디렉터리 fsync → 출력: 크래시·보안 안전 교체
# [확인] tests/test_runtime.py, tests/test_workspace.py, tests/test_advanced_quality.py(CON-01/02/04,
#   FLT-02), tests/test_round2_regressions.py, tests/test_round3_regressions.py,
#   tests/test_round5_regressions.py 로 검증한다.
# [한계] fcntl.flock 은 POSIX(macOS/Linux) 로컬 파일시스템 기준 권고 잠금이며 NFS 는 범위 밖이다.
"""Crash-safe atomic file writing, symlink swapping, and cross-process advisory locking."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import secrets
import stat
import tempfile
from collections.abc import Iterator

_DEFAULT_FILE_MODE = 0o644
_TEMP_CREATE_MAX_ATTEMPTS = 64
_SAFE_PERM_MASK = 0o777
_GROUP_OTHER_PERM_MASK = 0o077


def _is_private_owned_dir(directory_path: str, expected_uid: int) -> bool:
    try:
        dir_stat = os.lstat(directory_path)
    except OSError:
        return False
    if not stat.S_ISDIR(dir_stat.st_mode):
        return False
    if hasattr(os, "getuid") and dir_stat.st_uid != expected_uid:
        return False
    return (dir_stat.st_mode & _GROUP_OTHER_PERM_MASK) == 0


def _lock_base_directory(expected_uid: int) -> str:
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if xdg_runtime and os.path.isabs(xdg_runtime) and _is_private_owned_dir(xdg_runtime, expected_uid):
        return xdg_runtime
    configured_tmp = os.environ.get("TMPDIR", "")
    if configured_tmp and os.path.isabs(configured_tmp) and os.path.isdir(configured_tmp):
        return configured_tmp
    return tempfile.gettempdir()


def _lock_directory() -> str:  # ---- 1
    uid = os.getuid() if hasattr(os, "getuid") else 0
    lock_dir = os.path.join(_lock_base_directory(uid), f"dev-toolchain-locks-{uid}")
    with contextlib.suppress(FileExistsError):
        os.mkdir(lock_dir, 0o700)
    if not _is_private_owned_dir(lock_dir, uid):
        raise PermissionError(
            f"안전하지 않은 락 디렉터리입니다(심링크·소유자 불일치·과도한 권한 차단): {lock_dir}"
        )
    return lock_dir


def _canonical_target_path(target_path: str, *, follow_symlink: bool) -> str:
    abs_path = os.path.abspath(target_path)
    if follow_symlink:
        return os.path.realpath(abs_path)  # ---- 2
    parent_real = os.path.realpath(os.path.dirname(abs_path))
    return os.path.join(parent_real, os.path.basename(abs_path))


def _fsync_directory(directory_path: str) -> None:
    dir_fd = -1
    try:
        dir_fd = os.open(directory_path, os.O_RDONLY)
        os.fsync(dir_fd)
    except OSError:
        return
    finally:
        if dir_fd >= 0:
            os.close(dir_fd)


def _existing_target_mode(target_path: str, *, follow_symlink: bool = True) -> int | None:
    try:
        existing_stat = os.stat(target_path) if follow_symlink else os.lstat(target_path)
    except OSError:
        return None
    if not follow_symlink and stat.S_ISLNK(existing_stat.st_mode):
        return None
    return existing_stat.st_mode & _SAFE_PERM_MASK


def _open_staging_temp(parent_dir: str, base_name: str, mode: int | None) -> tuple[int, str]:
    """Create unique sibling staging file safely while preserving umask without mutating it."""
    if mode is not None:
        return tempfile.mkstemp(prefix=f".{base_name}.tmp.", dir=parent_dir)
    for _ in range(_TEMP_CREATE_MAX_ATTEMPTS):
        candidate = os.path.join(parent_dir, f".{base_name}.tmp.{secrets.token_hex(8)}")
        try:
            temp_fd = os.open(  # ---- 3
                candidate,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                _DEFAULT_FILE_MODE,
            )
            return temp_fd, candidate
        except FileExistsError:
            continue
    raise FileExistsError(f"Could not allocate unique staging file in {parent_dir}")


def _create_temp_symlink(parent_dir: str, base_name: str, target_value: str) -> str:
    """Create unique sibling symlink directly via CSPRNG retry loop (CWE-377 safe, zero TOCTOU)."""
    for _ in range(_TEMP_CREATE_MAX_ATTEMPTS):
        candidate = os.path.join(parent_dir, f".{base_name}.lnk.{secrets.token_hex(8)}")
        try:
            os.symlink(target_value, candidate)  # ---- 4
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError(f"Could not allocate unique staging symlink in {parent_dir}")


def _safe_unlink(file_path: str) -> None:
    try:
        if os.path.lexists(file_path):
            os.unlink(file_path)
    except OSError:
        return


def _lock_key_path(target_path: str, *, follow_symlink: bool = True) -> str:
    resolved = _canonical_target_path(target_path, follow_symlink=follow_symlink)
    path_digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:32]
    return os.path.join(_lock_directory(), f"{path_digest}.lock")


def _open_verified_lock_fd(lock_file_path: str) -> int:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    lock_fd = os.open(lock_file_path, open_flags, 0o600)
    try:
        lock_stat = os.fstat(lock_fd)
        is_owned = not hasattr(os, "getuid") or lock_stat.st_uid == uid
        if (
            not stat.S_ISREG(lock_stat.st_mode)
            or not is_owned
            or (lock_stat.st_mode & _GROUP_OTHER_PERM_MASK) != 0
        ):
            raise PermissionError(f"안전하지 않은 락 파일입니다: {lock_file_path}")
    except Exception:
        os.close(lock_fd)
        raise
    return lock_fd


@contextlib.contextmanager
def file_lock(target_path: str, *, follow_symlink: bool = True) -> Iterator[None]:
    """Acquire cross-process exclusive flock keyed consistently with target canonicalization."""
    lock_file_path = _lock_key_path(target_path, follow_symlink=follow_symlink)
    lock_fd = _open_verified_lock_fd(lock_file_path)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def atomic_write_text(
    target_path: str,
    content: str,
    *,
    follow_symlink: bool = True,
    preserve_mode: bool = True,
    use_lock: bool = True,
) -> None:
    """Atomically write UTF-8 text via sibling temp file, matching lock/target canonicalization."""
    resolved_target = _canonical_target_path(target_path, follow_symlink=follow_symlink)
    parent_dir = os.path.dirname(resolved_target)
    os.makedirs(parent_dir, exist_ok=True)
    base_name = os.path.basename(resolved_target) or "file"

    lock_context = (
        file_lock(resolved_target, follow_symlink=follow_symlink)
        if use_lock
        else contextlib.nullcontext()
    )
    with lock_context:
        desired_mode = (
            _existing_target_mode(resolved_target, follow_symlink=follow_symlink)
            if preserve_mode
            else 0o600
        )
        temp_fd, staging_temp_path = _open_staging_temp(parent_dir, base_name, desired_mode)
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8", newline="") as temp_handle:
                temp_handle.write(content)
                temp_handle.flush()
                os.fsync(temp_handle.fileno())
            if desired_mode is not None:
                os.chmod(staging_temp_path, desired_mode)
            os.replace(staging_temp_path, resolved_target)
            _fsync_directory(parent_dir)
        except Exception:
            _safe_unlink(staging_temp_path)
            raise


def atomic_replace_symlink(link_path: str, target_value: str) -> None:
    """Atomically create or replace a symlink via unique temp symlink + POSIX os.replace."""
    abs_link_path = os.path.abspath(link_path)
    parent_dir = os.path.dirname(abs_link_path)
    os.makedirs(parent_dir, exist_ok=True)
    base_name = os.path.basename(abs_link_path) or "link"
    temp_link_path = _create_temp_symlink(parent_dir, base_name, target_value)
    try:
        os.replace(temp_link_path, abs_link_path)
        _fsync_directory(parent_dir)
    except Exception:
        _safe_unlink(temp_link_path)
        raise


__all__ = ["atomic_replace_symlink", "atomic_write_text", "file_lock"]

# ======== 노트 ========
# 1 락 디렉터리·파일 lstat/O_NOFOLLOW/fstat 검증 및 0o777 권한 마스크(CWE-59/377/732)
#   설명: /tmp 락 디렉터리가 심링크이거나 타인 소유·0777 권한이면 PermissionError 로 중단하고,
#   락 파일은 O_NOFOLLOW + fstat(S_ISREG·uid·0600)으로 검증하며, follow_symlink=False 시
#   심링크 대상의 0777 권한이나 setuid/setgid 특수 비트를 복제하지 않도록 0o777 로 마스킹한다.
#   관련: tests/test_round5_regressions.py
#   개념: CWE-59, CWE-377, CWE-732
# 2 상위 디렉터리 심링크 정규화와 리프 심링크 분리 불변식
#   설명: follow_symlink=True 면 전체 경로에 realpath 를 적용하고, False 면 상위 디렉터리만
#   realpath 로 풀어 /tmp vs /private/tmp 에서는 같은 flock 키를 쓰되 리프 심링크 자체는
#   원본 파일과 별도 키로 잠근다.
#   관련: tests/test_round2_regressions.py (test_08), tests/test_round3_regressions.py
#   개념: POSIX realpath(3), 상호배제
# 3 프로세스 umask 를 변경하지 않는 O_EXCL 임시 파일 생성
#   설명: 신규 파일은 mkstemp(0600 고정) 대신 O_CREAT|O_EXCL + 0644 로 열어 프로세스 전역 umask
#   를 건드리지 않고 스레드·시그널 안전하게 기본 권한을 보존한다.
#   관련: tests/test_advanced_quality.py (EC-02)
#   개념: CWE-377, umask 보존
# 4 CSPRNG 임시 심링크 + os.replace 무중단 교체
#   설명: unlink 후 symlink 의 ENOENT 공백을 없애기 위해 같은 디렉터리에 난수 임시 심링크를
#   먼저 만든 뒤 POSIX rename(2) 기반 os.replace 로 원자 교체한다.
#   관련: scripts/toolchain/workspace/linker.py, tests/test_advanced_quality.py (CON-04)
#   개념: POSIX rename(2), CWE-367

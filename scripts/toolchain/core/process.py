# ---
# title: process
# description: 유한 타임아웃 검증(env_timeout)·프로세스 그룹 회수(run_bounded·run_captured)·SIGPIPE 안전 종료 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 유한 타임아웃 검증(env_timeout), 프로세스 그룹 회수(run_bounded·run_captured), SIGPIPE
#   안전 종료를 공유 커널로 통합한다. 기존 run_captured 는 `encoding="utf-8"` 및 `errors="replace"` 가
#   빠져 `LC_ALL=C` 나 비-UTF-8 서브프로세스 출력 시 미포착 UnicodeDecodeError 로 크래시했다.
#   마틴 파울러(Move Function), 스티브 맥코넬(Code Complete 2 Ch.8), 톰 롱(굳코드 배드코드 Ch.4),
#   dev-toolchain decision-26, RFC 3629(https://www.rfc-editor.org/rfc/rfc3629), POSIX.1-2024
#   (https://pubs.opengroup.org/onlinepubs/9799919799/), PEP 538(https://peps.python.org/pep-0538/),
#   PEP 597(https://peps.python.org/pep-0597/), clig.dev(https://clig.dev/#signals), Python signal
#   문서(https://docs.python.org/3/library/signal.html#note-on-sigpipe)에 근거한다.
# [동작] 입력: 환경변수 타임아웃·명령 argv·타임아웃 초·CLI main 콜백 → 처리: math.isfinite 양수 검증,
#   start_new_session 프로세스 그룹 실행·명시적 UTF-8 디코딩·초과 시 SIGKILL 회수, SIGPIPE 억제 →
#   출력: 유효한 타임아웃 초·CompletedProcess 또는 실패 사유·정규화 종료 코드
# [확인] tests/test_workspace.py, tests/test_advanced_quality.py(test_fi01_sigpipe_clean_exit_zero_stderr,
#   test_ec15_timeout_reaps_child_and_temp_dir), tests/test_round2_regressions.py,
#   tests/test_round3_regressions.py 로 검증한다.
# [한계] 프로세스 그룹 SIGKILL 은 POSIX 환경(start_new_session) 기준이며 Windows 는 지원 범위 밖이다.
"""Process utilities: finite-timeout validation, process-group reaping, and clean SIGPIPE exit."""

from __future__ import annotations

import math
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Sequence

from .errors import ManifestError

CLI_VERSION = "1.0.0"


def _validate_timeout_seconds(timeout_seconds: float, label: str = "timeout") -> float:
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError(f"{label} 은 0보다 큰 유한한 숫자여야 합니다: {timeout_seconds!r}")
    return timeout_seconds


def env_timeout(env_var_name: str, default_seconds: float) -> float:
    """Read and validate a finite positive numeric timeout in seconds from an env var."""
    raw_value = os.environ.get(env_var_name) or str(default_seconds)
    try:
        timeout_seconds = float(raw_value)
    except ValueError as exc:
        raise ManifestError(f"{env_var_name} 이 숫자가 아닙니다: {raw_value!r}") from exc
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ManifestError(
            f"{env_var_name} 은 0보다 큰 유한한 숫자여야 합니다: {raw_value!r}"
        )
    return timeout_seconds


def _kill_process_group(process_id: int) -> None:
    try:
        os.killpg(process_id, signal.SIGKILL)  # ---- 1
    except ProcessLookupError:
        return


def run_bounded(
    argv: Sequence[str],
    timeout_seconds: float,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
) -> str | None:
    """Execute argv with finite wall-clock timeout; return failure reason or None on exit 0."""
    _validate_timeout_seconds(timeout_seconds, "timeout_seconds")
    command_list = list(argv)
    try:
        child_process = subprocess.Popen(
            command_list,
            env=env,
            cwd=cwd,
            start_new_session=True,
        )
    except OSError as exc:
        return f"{command_list[0]} 실행 실패: {exc}"
    try:
        exit_code = child_process.wait(timeout=timeout_seconds)
        return None if exit_code == 0 else f"{command_list[0]} 종료 코드 {exit_code}"
    except subprocess.TimeoutExpired:
        _kill_process_group(child_process.pid)
        child_process.wait()
        return f"timeout: {timeout_seconds:g}초 안에 끝나지 않아 중단"
    except KeyboardInterrupt:
        _kill_process_group(child_process.pid)
        child_process.wait()
        raise


def run_captured(
    argv: Sequence[str],
    *,
    timeout_seconds: float,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run argv capturing UTF-8 stdout/stderr in a new session, reaping the group on timeout."""
    _validate_timeout_seconds(timeout_seconds, "timeout_seconds")
    command_list = list(argv)
    child_process = subprocess.Popen(
        command_list,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",  # ---- 2
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout_text, stderr_text = child_process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _kill_process_group(child_process.pid)
        child_process.communicate()
        raise
    except KeyboardInterrupt:
        _kill_process_group(child_process.pid)
        child_process.communicate()
        raise
    return subprocess.CompletedProcess(
        args=command_list,
        returncode=child_process.returncode,
        stdout=stdout_text,
        stderr=stderr_text,
    )


def _silence_broken_stdout() -> None:
    try:
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, sys.stdout.fileno())  # ---- 3
        finally:
            os.close(devnull_fd)
    except OSError:
        return


def _normalize_system_exit(exc: SystemExit) -> int:
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        _silence_broken_stdout()
        if isinstance(exc.code, int) and exc.code != 0:
            return exc.code
        return 141
    if exc.code is None:
        return 0
    if isinstance(exc.code, int):
        return exc.code
    try:
        print(exc.code, file=sys.stderr)
        sys.stderr.flush()
    except BrokenPipeError:
        pass
    return 1


def run_with_clean_sigpipe(main_callable: Callable[[], int]) -> int:
    """Execute a CLI entrypoint while suppressing BrokenPipeError noise on early pipe close."""
    try:
        exit_code = int(main_callable())
        try:
            sys.stdout.flush()
        except BrokenPipeError:
            _silence_broken_stdout()
            return exit_code if exit_code not in (0, 1) else 141
        return exit_code
    except SystemExit as exc:
        return _normalize_system_exit(exc)
    except BrokenPipeError:
        _silence_broken_stdout()
        return 141
    except KeyboardInterrupt:
        return 130


__all__ = [
    "CLI_VERSION",
    "env_timeout",
    "run_bounded",
    "run_captured",
    "run_with_clean_sigpipe",
]

# ======== 노트 ========
# 1 프로세스 그룹 전체 회수(start_new_session + killpg)
#   설명: git clone·asdf 등 하위 프로세스를 띄우는 명령이 타임아웃·SIGINT 로 중단될 때 고아
#   자식 프로세스가 남지 않도록 새 세션의 프로세스 그룹 전체에 SIGKILL 을 보낸다.
#   관련: scripts/lib/lock_and_proc.sh, scripts/toolchain/workspace/bootstrapper.py
#   개념: 프로세스 그룹
# 2 Python 3.9 + LC_ALL=C 및 비-UTF-8 바이트 대비 명시적 UTF-8 안전 디코딩(RFC 3629)
#   설명: text=True 만 쓰면 C 로케일에서 US-ASCII 로 디코딩해 비-ASCII 경로에서 실패하고,
#   손상된 .git/config 의 0xff 0xfe 바이트에서 UnicodeDecodeError 가 전파된다.
#   encoding="utf-8", errors="replace" 로 모든 POSIX 로케일과 비정상 바이트 출력에서 크래시를 막는다.
#   관련: tests/test_round3_regressions.py, tests/test_round5_regressions.py, RFC 3629, PEP 538, PEP 597
#   개념: 명시적 인코딩, 장애 격리
# 3 조기 파이프 종료 시 인터프리터 종료 단계 BrokenPipeError 억제
#   설명: 파이프 독자가 먼저 닫힌 뒤 파이썬 종료 시점의 stdout flush 경고를 막기 위해
#   fd 1 을 /dev/null 로 복제한다(Python signal 문서 권고 관용구).
#   관련: tests/test_advanced_quality.py (test_fi01_sigpipe_clean_exit_zero_stderr)
#   개념: SIGPIPE 안전 종료

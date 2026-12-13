# ---
# title: runtime_errors
# description: runtime 도메인 예외 계층(ToolVersionsIOError·VersionResolveError·AsdfUnavailableError·AsdfCommandError)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 toolchain/core/errors.py 가 runtime 전용 예외 4종을 품어 workspace·audit 가 쓰지 않는 예외에
#   결합되는 CRP(로버트 C. 마틴, 클린 소프트웨어 Common Reuse Principle) 위반을 일으켰다.
#   닐 포드(소프트웨어 아키텍처 The Hard Parts Ch.7 Shared Kernel), 톰 롱(굳코드 배드코드 Ch.4),
#   Python Built-in Exceptions(https://docs.python.org/3/library/exceptions.html)에 따라
#   ToolchainError 를 상속하는 runtime 전용 예외를 도메인 패키지로 분리한다.
# [동작] 입력: .tool-versions I/O·버전 스펙 해석·asdf 실행 실패 조건 → 처리: ToolchainError 하위 예외 생성 →
#   출력: runtime.cli 경계가 표준 종료 코드(2)와 stderr 오류 메시지로 변환 가능한 예외 객체
# [확인] tests/test_runtime.py, tests/test_round1_regressions.py, tests/test_round2_regressions.py 로 검증한다.
# [한계] 순수 예외 클래스 모듈이며 I/O 나 서브프로세스를 호출하지 않는다.
"""Runtime-domain exception hierarchy inheriting from toolchain.core.errors.ToolchainError."""

from __future__ import annotations

from toolchain.core.errors import ToolchainError


class ToolVersionsIOError(ToolchainError):  # ---- 1
    """Raised when reading or writing a .tool-versions file fails (EACCES, invalid UTF-8, etc.)."""


class VersionResolveError(ToolchainError):
    """Raised when a requested runtime version specification cannot be resolved."""


class AsdfUnavailableError(ToolchainError):
    """Raised when the asdf binary is not installed or not present on PATH."""


class AsdfCommandError(ToolchainError):
    """Raised when an installed asdf command fails, times out, or cannot be executed."""


__all__ = [
    "AsdfCommandError",
    "AsdfUnavailableError",
    "ToolVersionsIOError",
    "VersionResolveError",
]

# ======== 노트 ========
# 1 공통 커널(ToolchainError) 상속 및 도메인 격리(CRP)
#   설명: runtime 전용 예외를 toolchain.core 에서 분리해 workspace·audit 의 불필요한 결합을 없애되,
#   ToolchainError 를 공통 부모로 두어 runtime.cli 경계가 일괄 exit 2 로 정규화할 수 있게 한다.
#   관련: scripts/toolchain/core/errors.py, scripts/runtime/cli.py
#   개념: Common Reuse Principle(CRP)

# ---
# title: errors
# description: dev-toolchain 전 도메인이 공유하는 최상위 예외 계층(ToolchainError·ManifestError)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 core/errors.py 에 runtime 전용 예외(Asdf*·ToolVersionsIOError·VersionResolveError)가
#   혼재해 Common Reuse Principle(로버트 C. 마틴, 클린 소프트웨어 CRP)과 Shared Kernel 최소 원칙
#   (닐 포드, 소프트웨어 아키텍처 The Hard Parts Ch.7), Python Built-in Exceptions
#   (https://docs.python.org/3/library/exceptions.html)을 위반했다. 공통 커널에는 전 도메인이 실제로
#   공유하는 ToolchainError·ManifestError 만 두고 runtime 전용 예외는 runtime.errors 로 분리한다.
# [동작] 입력: 매니페스트·도메인 경계 실패 조건 → 처리: 표준 예외 계층 생성 →
#   출력: CLI 경계가 일관된 stderr 오류 메시지와 종료 코드(2)로 변환 가능한 예외 객체
# [확인] tests/test_workspace.py, tests/test_runtime.py, tests/test_advanced_quality.py 로 검증한다.
# [한계] 표준 Exception 상속만 사용하며 도메인 전용 예외는 각 도메인 패키지(runtime.errors 등)에 둔다.
"""Minimal shared exception hierarchy for the dev-toolchain shared kernel."""

from __future__ import annotations


class ToolchainError(Exception):  # ---- 1
    """Base domain exception for dev-toolchain."""


class ManifestError(ToolchainError):
    """Raised when a workspace TSV manifest is missing, unreadable, unwritable, or malformed."""


__all__ = ["ManifestError", "ToolchainError"]

# ======== 노트 ========
# 1 최소 공유 커널 예외 계층(CRP 준수)
#   설명: 모든 도메인(workspace·audit·runtime)이 공통으로 의존하는 최상위 예외 2종만
#   커널에 두고 도메인 전용 예외(asdf·tool-versions 등)는 각 도메인 패키지에 격리한다.
#   관련: scripts/runtime/errors.py, tests/test_round2_regressions.py
#   개념: Common Reuse Principle(CRP), Shared Kernel

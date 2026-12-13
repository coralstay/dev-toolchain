# ---
# title: compliance_checker
# description: 저장소 런타임 선언·상속·탐지 결과를 바탕으로 드리프트·누락·미설치 진단을 평가하는 순수 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 _evaluate_runtime_compliance 단일 함수가 McCabe 순환 복잡도 16(상한 12)을 초과하고 원시 문자열
#   센티널에 의존했다. 닐 포드(Building Evolutionary Architectures FF-03), 마틴 파울러(Extract Function),
#   블라디미르 코리코프(유닛 테스팅 Humble Object), PEP 557(https://peps.python.org/pep-0557/)에 따라
#   규칙별 순수 평가 함수 3개로 분해한다.
# [동작] 입력: ComplianceInput(런타임 목록·전역/선언/유효/탐지 상태·설치 맵·옵션) → 처리: VERSION_DRIFT ·
#   MISSING_PIN · NOT_INSTALLED 규칙 개별 평가 → 출력: Finding 리스트
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py
#   (test_ff01_ff02_ff03_function_size_params_nesting_and_mccabe_limits,
#   test_ff05_pure_domain_modules_zero_subprocess_or_io)로 검증한다.
# [한계] I/O 와 서브프로세스를 호출하지 않는 순수 판정 모듈이다.
"""Pure compliance rule evaluator producing VERSION_DRIFT, MISSING_PIN, NOT_INSTALLED findings."""

from __future__ import annotations

from dataclasses import dataclass

from .models import (
    UNSET_VERSION,
    DetectedSignal,
    EffectiveRuntime,
    Finding,
    FindingCode,
    FindingSeverity,
    RuntimeScope,
)
from .signal_detector import is_actionable_detection
from .tool_versions import ToolVersionsDoc


@dataclass(frozen=True)
class ComplianceInput:
    """Parameter object grouping inputs for pure repository compliance evaluation."""

    runtimes: tuple[str, ...]
    global_doc: ToolVersionsDoc
    declared: dict[str, str]
    effective: dict[str, EffectiveRuntime]
    detected: dict[str, DetectedSignal]
    ignored_runtimes: tuple[str, ...]
    installed_map: dict[str, tuple[str, ...]] | None = None
    allow_inherited: bool = False
    manifest_only: bool = False


def _check_version_drift(
    runtime: str,
    global_version: str | None,
    context: ComplianceInput,
) -> Finding | None:
    local_version = context.declared.get(runtime)
    if local_version is None or not global_version or local_version == global_version:
        return None
    return Finding(
        severity=FindingSeverity.ERROR.value,
        code=FindingCode.VERSION_DRIFT.value,
        runtime=runtime,
        message=f"{runtime} 로컬 핀({local_version}) != 전역 SSOT({global_version})",
    )


def _check_missing_pin(
    runtime: str,
    global_version: str | None,
    effective_runtime: EffectiveRuntime,
    context: ComplianceInput,
) -> Finding | None:
    if runtime in context.declared:
        return None
    detected_signal = context.detected.get(runtime)
    if not is_actionable_detection(
        detected_signal,
        runtime,
        context.ignored_runtimes,
        manifest_only=context.manifest_only,
    ):
        return None
    if detected_signal is None:
        return None
    inherited_matches_global = (
        context.allow_inherited
        and effective_runtime.scope == RuntimeScope.INHERITED
        and (not global_version or effective_runtime.version == global_version)
    )
    if inherited_matches_global:
        return None
    return Finding(
        severity=FindingSeverity.WARN.value,
        code=FindingCode.MISSING_PIN.value,
        runtime=runtime,
        message=(
            f"{runtime} [{detected_signal.confidence}] "
            f"파일 {detected_signal.file_count}개 감지됨 — "
            f"로컬 .tool-versions 핀 없음 (현재 {effective_runtime.scope}: "
            f"{effective_runtime.version} via {effective_runtime.source})"
        ),
    )


def _check_not_installed(
    runtime: str,
    effective_runtime: EffectiveRuntime,
    context: ComplianceInput,
) -> Finding | None:
    if context.installed_map is None or runtime not in context.installed_map:
        return None
    if effective_runtime.version in (UNSET_VERSION, "lts"):
        return None
    if effective_runtime.version in context.installed_map[runtime]:
        return None
    return Finding(
        severity=FindingSeverity.ERROR.value,
        code=FindingCode.NOT_INSTALLED.value,
        runtime=runtime,
        message=f"{runtime} {effective_runtime.version} 이(가) asdf 에 설치되어 있지 않습니다",
    )


def _evaluate_runtime_compliance(runtime: str, context: ComplianceInput) -> list[Finding]:
    global_entry = context.global_doc.runtimes.get(runtime)
    global_version = global_entry.version if global_entry is not None else None
    effective_runtime = context.effective[runtime]
    checks = (  # ---- 1
        _check_version_drift(runtime, global_version, context),
        _check_missing_pin(runtime, global_version, effective_runtime, context),
        _check_not_installed(runtime, effective_runtime, context),
    )
    return [finding for finding in checks if finding is not None]


def evaluate_repo_compliance(context: ComplianceInput) -> list[Finding]:
    """Evaluate all configured runtimes for one repository and return diagnostic findings."""
    findings: list[Finding] = []
    for runtime in context.runtimes:
        findings.extend(_evaluate_runtime_compliance(runtime, context))
    return findings


# ======== 노트 ========
# 1 3종 규정 준수 규칙의 순수 함수 분해
#   설명: VERSION_DRIFT · MISSING_PIN · NOT_INSTALLED 판정을 독립 순수 함수로 분리해
#   I/O 없이 단위 테스트 가능(Humble Object)하고 McCabe 복잡도를 12 이하로 유지한다.
#   관련: tests/test_advanced_quality.py (test_ff01_ff02_ff03_function_size_params_nesting_and_mccabe_limits)
#   개념: Humble Object, 순수 도메인

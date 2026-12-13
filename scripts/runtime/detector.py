# ---
# title: detector
# description: signal_detector·inheritance_resolver·compliance_checker·asdf_gateway 조합 런타임 검사 오케스트레이터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 cli.py 가 전역 SSOT 를 로드하기 전에 DEFAULT_RUNTIMES 로 asdf 설치 목록을 미리 조회해 비기본 런타임이
#   Fail-Open(exit 0)으로 누락됐고, inspect_workspace 가 manifest_only 를 verify_repo_execution 으로 전달하지 않았으며,
#   `env` 키워드 인자 호환성과 `__all__` 재노출이 깨져 있었다. 마틴 파울러(Split Phase · Change Function Declaration),
#   톰 홈버그(클린아키텍처 Ch.4 Ports & Adapters), ISO/IEC 25010:2023(https://www.iso.org/standard/78176.html),
#   PEP 557(https://peps.python.org/pep-0557/)에 근거해 검사 오케스트레이션을 통합한다.
# [동작] 입력: RuntimeEnv(env) 및 검사 옵션(InspectOptions) → 처리: 전역 SSOT 엄격 로드 → 실제 런타임 집합으로
#   선택적 asdf 설치 조회 → 저장소별 상속·탐지·규정 준수·실행 검증 조합 → 출력: (global_doc, list[RepoRuntimeReport])
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py, tests/test_round2_regressions.py 로 검증한다.
# [한계] 개별 탐지/상속/진단/실행 검증 로직은 하위 응집 모듈에 위임한다.
"""Workspace runtime inspection orchestrator and backward-compatible facade."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

from .asdf_gateway import AsdfGateway, list_all_installed
from .compliance_checker import ComplianceInput, evaluate_repo_compliance
from .execution_verifier import (
    ExecutionVerifyContext,
    verify_repo_execution_with_gateway,
)
from .inheritance_resolver import (
    EffectiveResolutionResult,
    RepoTarget,
    RuntimeEnv,
    load_repo_targets,
    resolve_effective_runtimes,
    resolve_effective_runtimes_with_errors,
)
from .models import (
    DetectedSignal,
    EffectiveRuntime,
    Finding,
    FindingCode,
    FindingSeverity,
    RepoRuntimeReport,
)
from .signal_detector import detect_runtimes, is_actionable_detection, list_repo_files
from .tool_versions import ToolVersionsDoc, parse_tool_versions_file

DEFAULT_RUNTIMES: tuple[str, ...] = (
    "nodejs",
    "pnpm",
    "java",
    "gradle",
    "python",
    "uv",
    "rust",
    "golang",
)

_list_repo_files = list_repo_files  # ---- 1


def _load_global_doc(global_tool_versions_path: str) -> ToolVersionsDoc:
    """Load global SSOT .tool-versions strictly, propagating ToolVersionsIOError (fail-closed)."""
    return parse_tool_versions_file(global_tool_versions_path)


def _build_missing_repo_report(target: RepoTarget) -> RepoRuntimeReport:
    return RepoRuntimeReport(
        rel_path=target.rel_path,
        abs_path=target.abs_path,
        owner=target.owner,
        exists=False,
        local_tool_versions=None,
        findings=(
            Finding(
                severity=FindingSeverity.ERROR.value,
                code=FindingCode.MISSING_REPO.value,
                runtime="*",
                message=f"저장소 디렉터리가 없습니다: {target.abs_path}",
            ),
        ),
    )


def _merge_exec_findings(findings: list[Finding], exec_findings: list[Finding]) -> None:
    existing_keys = {(finding.code, finding.runtime) for finding in findings}
    for exec_finding in exec_findings:
        finding_key = (exec_finding.code, exec_finding.runtime)
        if finding_key not in existing_keys:
            findings.append(exec_finding)
            existing_keys.add(finding_key)


@dataclass(frozen=True)
class InspectOptions:
    """Parameter object grouping workspace inspection flags (Fowler)."""

    runtime_filter: str | None = None
    installed_map: dict[str, tuple[str, ...]] | None = None
    allow_inherited: bool = False
    manifest_only: bool = False
    verify_exec: bool = False
    check_asdf: bool = False
    asdf_gateway: AsdfGateway | None = None


def _collect_repo_findings(
    target: RepoTarget,
    resolution: EffectiveResolutionResult,
    detected: dict[str, DetectedSignal],
    global_doc: ToolVersionsDoc,
    runtimes: tuple[str, ...],
    options: InspectOptions,
) -> list[Finding]:
    findings = list(resolution.io_findings)
    findings.extend(
        evaluate_repo_compliance(
            ComplianceInput(
                runtimes=runtimes,
                global_doc=global_doc,
                declared=resolution.declared,
                effective=resolution.effective,
                detected=detected,
                ignored_runtimes=resolution.ignored_runtimes,
                installed_map=options.installed_map,
                allow_inherited=options.allow_inherited,
                manifest_only=options.manifest_only,
            )
        )
    )
    if options.verify_exec:
        exec_findings = verify_repo_execution_with_gateway(
            target.abs_path,
            ExecutionVerifyContext(
                effective=resolution.effective,
                declared=resolution.declared,
                detected=detected,
                runtimes=runtimes,
                ignored_runtimes=resolution.ignored_runtimes,
                manifest_only=options.manifest_only,
            ),
            asdf_gateway=options.asdf_gateway,
        )
        _merge_exec_findings(findings, exec_findings)
    return findings


def _inspect_single_repo(
    target: RepoTarget,
    env: RuntimeEnv,
    global_doc: ToolVersionsDoc,
    runtimes: tuple[str, ...],
    doc_cache: dict[str, ToolVersionsDoc | None],
    options: InspectOptions,
) -> RepoRuntimeReport:
    if not os.path.isdir(target.abs_path):
        return _build_missing_repo_report(target)

    resolution = resolve_effective_runtimes_with_errors(
        target.abs_path, env, global_doc, runtimes, doc_cache
    )
    all_detected = detect_runtimes(target.abs_path)
    detected = (
        {
            runtime_name: signal
            for runtime_name, signal in all_detected.items()
            if runtime_name in runtimes
        }
        if options.runtime_filter
        else all_detected
    )
    findings = _collect_repo_findings(
        target, resolution, detected, global_doc, runtimes, options
    )
    local_tool_versions_path = os.path.join(target.abs_path, ".tool-versions")
    return RepoRuntimeReport(
        rel_path=target.rel_path,
        abs_path=target.abs_path,
        owner=target.owner,
        exists=True,
        local_tool_versions=(
            local_tool_versions_path if os.path.isfile(local_tool_versions_path) else None
        ),
        declared=resolution.declared,
        effective=resolution.effective,
        detected=detected,
        ignored_runtimes=resolution.ignored_runtimes,
        findings=tuple(findings),
    )


def inspect_workspace_with_options(
    env: RuntimeEnv,
    options: InspectOptions | None = None,
) -> tuple[ToolVersionsDoc, list[RepoRuntimeReport]]:
    """Scan workspace repos using InspectOptions, querying asdf against resolved SSOT."""
    resolved_options = options or InspectOptions()
    global_doc = _load_global_doc(env.global_tool_versions)
    runtimes = tuple(global_doc.runtimes.keys()) or DEFAULT_RUNTIMES
    if resolved_options.runtime_filter:
        runtimes = (resolved_options.runtime_filter,)

    if resolved_options.installed_map is None and resolved_options.check_asdf:  # ---- 2
        installed_map = list_all_installed(
            runtimes,
            require_asdf=True,
            gateway=resolved_options.asdf_gateway,
        )
        resolved_options = replace(resolved_options, installed_map=installed_map)

    targets = load_repo_targets(env)
    doc_cache: dict[str, ToolVersionsDoc | None] = {}
    reports = [
        _inspect_single_repo(target, env, global_doc, runtimes, doc_cache, resolved_options)
        for target in targets
    ]
    return global_doc, reports


def inspect_workspace(
    env: RuntimeEnv,
    *,
    runtime_filter: str | None = None,
    installed_map: dict[str, tuple[str, ...]] | None = None,
    allow_inherited: bool = False,
    manifest_only: bool = False,
    verify_exec: bool = False,
    check_asdf: bool = False,
) -> tuple[ToolVersionsDoc, list[RepoRuntimeReport]]:
    """Scan all workspace repositories and build runtime reports + diagnostic findings."""
    return inspect_workspace_with_options(
        env,
        InspectOptions(
            runtime_filter=runtime_filter,
            installed_map=installed_map,
            allow_inherited=allow_inherited,
            manifest_only=manifest_only,
            verify_exec=verify_exec,
            check_asdf=check_asdf,
        ),
    )


__all__ = [
    "DEFAULT_RUNTIMES",
    "DetectedSignal",
    "EffectiveResolutionResult",
    "EffectiveRuntime",
    "InspectOptions",
    "RepoTarget",
    "RuntimeEnv",
    "_list_repo_files",
    "detect_runtimes",
    "inspect_workspace",
    "inspect_workspace_with_options",
    "is_actionable_detection",
    "list_repo_files",
    "load_repo_targets",
    "resolve_effective_runtimes",
    "resolve_effective_runtimes_with_errors",
]

# ======== 노트 ========
# 1 기존 테스트 호환용 내부 심볼 별칭(_list_repo_files)
#   설명: signal_detector 분리 이전 `runtime.detector._list_repo_files` 를 import 하는 기존
#   테스트 호환성을 유지한다.
#   관련: scripts/runtime/signal_detector.py, tests/test_runtime.py
#   개념: 하위 호환성
# 2 전역 SSOT 해석 후 asdf 설치 목록 조회
#   설명: DEFAULT_RUNTIMES 대신 전역 .tool-versions 에서 실제 로드한 런타임 목록(예: ruby 등
#   비기본 런타임 포함)으로 list_all_installed 를 호출해 `--check-asdf` Fail-Open 누락을 방지한다.
#   관련: tests/test_round2_regressions.py (test_01_check_asdf_queries_resolved_global_ssot_custom_runtimes)
#   개념: SSOT 우선, Fail-Closed

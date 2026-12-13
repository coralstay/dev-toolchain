# ---
# title: models
# description: 저장소 런타임 선언·상속·탐지(신뢰도)·실행 검증·패치 계획에 쓰이는 불변 모델 및 열거형 상수
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 모델은 scope·confidence·severity·code·action 을 원시 문자열로 방치하고 unset 센티널(`-` vs `unset`)이
#   충돌해 의미 결합(Connascence of Meaning)과 위치 결합(Connascence of Position)이 발생했다.
#   닐 포드(소프트웨어 아키텍처 The Hard Parts Ch.3), 마틴 파울러(리팩터링 2판 Ch.3 Primitive Obsession ·
#   Introduce Parameter Object), 최범균(도메인 주도 개발 시작하기 Ch.1 Value Object),
#   PEP 435(https://peps.python.org/pep-0435/), PEP 484(https://peps.python.org/pep-0484/),
#   PEP 557(https://peps.python.org/pep-0557/)에 따라 Python 3.9 호환 (str, Enum)·불변 레코드로 정비한다.
# [동작] 입력: 각 모듈의 분석 결과·패치 옵션·검사 위반 → 처리: 불변 dataclass·열거형 정규화 및 JSON 직렬화 →
#   출력: 타입 안전한 불변 레코드(RuntimeEntry·EffectiveRuntime·DetectedSignal·Finding·
#   CheckFindingRecord·PatchPlanItem·PatchOptions)
# [확인] tests/test_runtime.py, tests/test_idempotency_and_properties.py, tests/test_round2_regressions.py 로 검증한다.
# [한계] Python 3.9+ 호환을 위해 enum.StrEnum 대신 `__str__` 이 정의된 `(str, Enum)` 을 사용한다.
"""Immutable domain models, (str, Enum) constants, and parameter objects for runtime management."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

UNSET_VERSION = "-"


class _TextEnum(str, Enum):  # ---- 1
    """Python 3.9+ str-backed Enum whose str() always yields the raw value across 3.9..3.14+."""

    def __str__(self) -> str:
        return str(self.value)


class RuntimeScope(_TextEnum):
    """Inheritance scope of an effective runtime pin."""

    LOCAL = "local"
    INHERITED = "inherited"
    GLOBAL = "global"
    UNSET = "unset"


class DetectionConfidence(_TextEnum):
    """Confidence tier of statically detected runtime evidence."""

    MANIFEST = "manifest"
    SOURCE = "source"
    FIXTURE = "fixture"


class FindingSeverity(_TextEnum):
    """Severity level of a runtime diagnostic finding."""

    ERROR = "error"
    WARN = "warn"


class FindingCode(_TextEnum):
    """Machine-readable diagnostic code emitted by compliance and execution verification."""

    MISSING_PIN = "MISSING_PIN"
    VERSION_DRIFT = "VERSION_DRIFT"
    NOT_INSTALLED = "NOT_INSTALLED"
    EXEC_MISMATCH = "EXEC_MISMATCH"
    PATH_SHADOWED = "PATH_SHADOWED"
    VENV_MISMATCH = "VENV_MISMATCH"
    MISSING_REPO = "MISSING_REPO"
    IO_ERROR = "IO_ERROR"


class PatchAction(_TextEnum):
    """Planned or resulting action for a single repository patch item."""

    ADD = "add"
    UPDATE = "update"
    NOOP = "noop"
    SKIP_OWNER = "skip_owner"
    SKIP_MISSING = "skip_missing"
    SKIP_UNUSED = "skip_unused"
    ERROR = "error"


@dataclass(frozen=True)
class RuntimeEntry:
    """Single runtime pin line parsed from a .tool-versions file."""

    name: str
    version: str
    line_no: int


@dataclass(frozen=True)
class OssEntry:
    """Structured `# @oss <domain> <name> <ref> [url]` directive from .tool-versions."""

    domain: str
    name: str
    ref: str
    url: str = ""
    raw_line: str = ""


@dataclass(frozen=True)
class EffectiveRuntime:
    """Effective runtime resolved by asdf directory-walk semantics."""

    name: str
    version: str
    source: str
    scope: str


@dataclass(frozen=True)
class DetectedSignal:
    """Static evidence that a repository uses a runtime with confidence tier."""

    runtime: str
    file_count: int
    confidence: str = DetectionConfidence.SOURCE.value
    samples: tuple[str, ...] = ()


@dataclass(frozen=True)
class Finding:
    """Diagnostic discrepancy for one runtime in one repository."""

    severity: str
    code: str
    runtime: str
    message: str


@dataclass(frozen=True)
class PatchOptions:
    """Parameter object grouping runtime patch planning flags (Fowler)."""

    actor: str = "antigravity"
    only_repos: tuple[str, ...] = ()
    force_all: bool = False
    allow_inherited: bool = False
    manifest_only: bool = False
    update_global: bool = False


@dataclass(frozen=True)
class RepoRuntimeReport:
    """Full runtime snapshot for a single repository."""

    rel_path: str
    abs_path: str
    owner: str
    exists: bool
    local_tool_versions: str | None
    declared: dict[str, str] = field(default_factory=dict)
    effective: dict[str, EffectiveRuntime] = field(default_factory=dict)
    detected: dict[str, DetectedSignal] = field(default_factory=dict)
    ignored_runtimes: tuple[str, ...] = ()
    findings: tuple[Finding, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Serialize the repository runtime snapshot into a JSON-compatible dictionary."""
        return {
            "rel_path": self.rel_path,
            "abs_path": self.abs_path,
            "owner": self.owner,
            "exists": self.exists,
            "local_tool_versions": self.local_tool_versions,
            "declared": dict(self.declared),
            "effective": {
                runtime_name: {
                    "version": effective_runtime.version,
                    "source": effective_runtime.source,
                    "scope": str(effective_runtime.scope),
                }
                for runtime_name, effective_runtime in self.effective.items()
            },
            "detected": {
                runtime_name: {
                    "file_count": signal.file_count,
                    "confidence": str(signal.confidence),
                    "samples": list(signal.samples),
                }
                for runtime_name, signal in self.detected.items()
            },
            "ignored_runtimes": list(self.ignored_runtimes),
            "findings": [
                {
                    "severity": str(finding.severity),
                    "code": str(finding.code),
                    "runtime": finding.runtime,
                    "message": finding.message,
                }
                for finding in self.findings
            ],
        }


@dataclass(frozen=True)
class CheckFindingRecord:
    """Structured (report, finding) pair eliminating positional 5-tuple Connascence."""

    report: RepoRuntimeReport
    finding: Finding


@dataclass(frozen=True)
class PatchPlanItem:
    """Planned change (or intentional skip/error) for one repository's .tool-versions."""

    rel_path: str
    abs_path: str
    tool_versions_path: str
    owner: str
    action: str
    runtime: str
    old_version: str | None
    new_version: str
    reason: str
    new_content: str | None = None
    diff: str = ""
    draft_status: str = ""

    def to_dict(self) -> dict[str, object]:
        """Serialize the patch plan item into a JSON-compatible dictionary."""
        return {
            "rel_path": self.rel_path,
            "tool_versions_path": self.tool_versions_path,
            "owner": self.owner,
            "action": str(self.action),
            "runtime": self.runtime,
            "old_version": self.old_version,
            "new_version": self.new_version,
            "reason": self.reason,
            "diff": self.diff,
            "draft_status": self.draft_status,
        }


__all__ = [
    "UNSET_VERSION",
    "CheckFindingRecord",
    "DetectedSignal",
    "DetectionConfidence",
    "EffectiveRuntime",
    "Finding",
    "FindingCode",
    "FindingSeverity",
    "OssEntry",
    "PatchAction",
    "PatchOptions",
    "PatchPlanItem",
    "RepoRuntimeReport",
    "RuntimeEntry",
    "RuntimeScope",
]

# ======== 노트 ========
# 1 Python 3.9+ StrEnum 호환 기반 클래스(_TextEnum)
#   설명: Python 3.11+ 의 enum.StrEnum 은 시스템 Python 3.9(decision-26)에 없고, 기본
#   (str, Enum) 은 Python 3.11+ 에서 `str(Member)` 가 `'Enum.Member'` 를 돌려주므로
#   `__str__` 을 명시해 3.9~3.14 전 버전에서 동일한 직렬화 문자열을 보장한다.
#   관련: PEP 435, decision-26, tests/test_advanced_quality.py (test_d3_python39_vs_active_python_json_parity)
#   개념: 버전 호환성, Value Object

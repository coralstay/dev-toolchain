# ---
# title: models
# description: 저장소 런타임 선언·상속·탐지(신뢰도)·실행 검증·패치 계획에 쓰이는 불변 데이터 모델 정의
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 파서·탐지기·실행 검증기·패처·렌더러가 딕셔너리 키 문자열을 암묵적으로 주고받으면 스키마가 어긋나고 테스트 단언이 취약해진다.
# [동작] 입력: 각 모듈의 원시 분석 결과 → 처리: frozen dataclass 로 정규화 및 JSON 직렬화 딕셔너리 변환 → 출력: 타입 안전한 불변 레코드
# [확인] tests/test_runtime.py 의 직렬화 및 전체 워크플로 테스트로 검증한다.
# [한계] 표준 라이브러리 dataclasses 만 사용하며 런타임 외부 스키마 검증기(pydantic 등)는 두지 않는다.
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RuntimeEntry:
    """Single runtime pin line parsed from a .tool-versions file."""

    name: str
    version: str
    line_no: int


@dataclass(frozen=True)
class EffectiveRuntime:
    """Effective runtime resolved by asdf directory-walk semantics."""

    name: str
    version: str
    source: str
    scope: str  # "local" | "inherited" | "global" | "unset"


@dataclass(frozen=True)
class DetectedSignal:
    """Static evidence that a repository uses a runtime with confidence tier."""

    runtime: str
    file_count: int
    confidence: str = "source"  # "manifest" | "source" | "fixture"
    samples: tuple[str, ...] = ()


@dataclass(frozen=True)
class Finding:
    """Diagnostic discrepancy for one runtime in one repository."""

    severity: str  # "error" | "warn"
    code: str  # "MISSING_PIN" | "VERSION_DRIFT" | "NOT_INSTALLED" | "EXEC_MISMATCH" | "PATH_SHADOWED" | "VENV_MISMATCH" | "MISSING_REPO"
    runtime: str
    message: str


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

    def to_dict(self) -> dict:
        return {
            "rel_path": self.rel_path,
            "abs_path": self.abs_path,
            "owner": self.owner,
            "exists": self.exists,
            "local_tool_versions": self.local_tool_versions,
            "declared": dict(self.declared),
            "effective": {
                k: {
                    "version": v.version,
                    "source": v.source,
                    "scope": v.scope,
                }
                for k, v in self.effective.items()
            },
            "detected": {
                k: {
                    "file_count": v.file_count,
                    "confidence": v.confidence,
                    "samples": list(v.samples),
                }
                for k, v in self.detected.items()
            },
            "ignored_runtimes": list(self.ignored_runtimes),
            "findings": [
                {
                    "severity": f.severity,
                    "code": f.code,
                    "runtime": f.runtime,
                    "message": f.message,
                }
                for f in self.findings
            ],
        }


@dataclass(frozen=True)
class PatchPlanItem:
    """Planned change (or intentional skip) for one repository's .tool-versions."""

    rel_path: str
    abs_path: str
    tool_versions_path: str
    owner: str
    action: str  # "add" | "update" | "noop" | "skip_owner" | "skip_missing" | "skip_unused"
    runtime: str
    old_version: str | None
    new_version: str
    reason: str
    new_content: str | None = None
    diff: str = ""
    draft_status: str = ""

    def to_dict(self) -> dict:
        return {
            "rel_path": self.rel_path,
            "tool_versions_path": self.tool_versions_path,
            "owner": self.owner,
            "action": self.action,
            "runtime": self.runtime,
            "old_version": self.old_version,
            "new_version": self.new_version,
            "reason": self.reason,
            "diff": self.diff,
            "draft_status": self.draft_status,
        }

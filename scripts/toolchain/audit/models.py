# ---
# title: models
# description: 역방향 bin 감사 도메인의 불변 값 객체(Candidate·AuditFinding·BinLinkIndex·AuditReport)·열거형 정의
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 감사 계층은 3-튜플/4-튜플 익명 반환과 원시 문자열 코드("UNREGISTERED" 등)를 산재시켜
#   위치 결합(Connascence of Position)과 의미 결합(Connascence of Meaning)을 유발했다.
#   닐 포드(소프트웨어 아키텍처 The Hard Parts Ch.3), 마틴 파울러(Introduce Parameter Object),
#   최범균(도메인 주도 개발 시작하기 Ch.1 Value Object)에 따라 NamedTuple 과 (str, Enum) 으로 승격한다.
# [동작] 입력: 탐색기·감사기 결과 필드 → 처리: 불변 dataclass·NamedTuple·(str, Enum) 인스턴스 생성 →
#   출력: 튜플 언패킹 호환을 유지하면서 이름 기반 접근을 제공하는 BinLinkIndex·AuditReport·Candidate·AuditFinding
# [확인] tests/test_tools_audit.py, tests/test_advanced_quality.py, tests/test_round2_regressions.py 로 검증한다.
# [한계] Python 3.9+ 호환을 위해 enum.StrEnum 대신 `__str__` 이 정의된 `(str, Enum)` 을 사용한다.
"""Immutable value objects, NamedTuple indexes, and (str, Enum) constants for bin auditing."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple


class _TextEnum(str, Enum):  # ---- 1
    """Python 3.9+ str-backed Enum whose str() always returns the raw string value."""

    def __str__(self) -> str:
        return str(self.value)


class CandidateKind(_TextEnum):
    """Source classification for discovered CLI entrypoint candidates."""

    PYPROJECT = "pyproject"
    REPO = "repo"
    OSS = "oss"


class AuditFindingCode(_TextEnum):
    """Machine-readable audit discrepancy codes replacing raw string literals."""

    UNREGISTERED = "UNREGISTERED"
    STALE_IGNORE = "STALE_IGNORE"
    README_MISSING = "README_MISSING"
    README_EXTRA = "README_EXTRA"
    README_UNREADABLE = "README_UNREADABLE"
    SYSTEM_SHADOW = "SYSTEM_SHADOW"


IGNORE_KINDS: tuple[str, ...] = tuple(kind.value for kind in CandidateKind)
AUTO_SKIP_ROOT_FILES: frozenset[str] = frozenset({"gradlew"})
SYSTEM_BIN_DIRS: tuple[str, ...] = ("/bin", "/usr/bin", "/sbin", "/usr/sbin")
OSS_PATH_SEGMENT = f"{os.sep}opensource{os.sep}in-use{os.sep}"

TOOLS_IGNORE_HEADER: tuple[str, ...] = (
    "# workspace/tools-ignore.tsv - ~/githubs/bin 등록 제외 사유 목록 (SSOT)",
    "# 형식: <구분><TAB><대상><TAB><제외 사유>",
    "#   구분: pyproject | repo | oss",
    "#   대상:",
    "#     pyproject : <저장소상대경로>:<스크립트명>",
    "#     repo      : <저장소상대경로>/<파일경로>",
    "#     oss       : <파일명>",
    "# 검증: dev-toolchain workspace tools audit",
)


@dataclass(frozen=True)
class Candidate:
    """Discovered CLI entrypoint candidate outside ~/githubs/bin."""

    kind: str
    key: str
    repo_rel: str
    display_source: str
    abs_path: str | None = None


@dataclass(frozen=True)
class AuditFinding:
    """Single discrepancy found by reverse bin audit."""

    code: str
    kind: str
    key: str
    detail: str


class BinLinkIndex(NamedTuple):  # ---- 2
    """Indexed ~/githubs/bin symlinks replacing 3-tuple Data Clump while preserving tuple unpacking."""

    targets_by_name: dict[str, str]
    real_target_paths: set[str]
    rel_target_paths: set[str]


class AuditReport(NamedTuple):
    """Structured reverse bin audit report preserving 4-tuple unpacking compatibility."""

    candidates: list[Candidate]
    findings: list[AuditFinding]
    registered_count: int
    ignored_count: int


# ======== 노트 ========
# 1 Python 3.9+ 호환 문자열 열거형(_TextEnum)
#   설명: 시스템 Python 3.9(decision-26) 호환을 유지하면서 Python 3.11+ 에서도 `str(enum)` 이
#   원시 코드 문자열을 돌려주도록 `__str__` 을 오버라이드한다.
#   관련: dev-toolchain decision-26, tests/test_round2_regressions.py (test_20)
#   개념: Connascence of Name, 호환성
# 2 튜플 언패킹 호환을 유지하는 NamedTuple 결과 타입
#   설명: 기존 3-튜플/4-튜플 위치 언패킹 호출자를 깨지 않으면서 신규 코드는 필드 이름으로
#   안전하게 접근할 수 있게 BinLinkIndex 와 AuditReport 를 NamedTuple 로 정의한다.
#   관련: tests/test_tools_audit.py, tests/test_round2_regressions.py (test_20)
#   개념: NamedTuple, 하위 호환성

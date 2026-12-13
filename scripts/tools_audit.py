# ---
# title: tools_audit
# description: toolchain.audit 패키지를 기존 import 계약 100% 호환으로 재노출하는 얇은 파사드 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 tests/test_tools_audit.py 와 scripts/workspace.py 의 `import tools_audit` 계약을 깨지 않으면서
#   실제 구현을 toolchain.audit 응집 모듈들로 분리하기 위해 마이클 페더스(레거시코드활용전략 Seam 패턴)와
#   켄트 벡(Tidy First) 원칙의 호환 파사드를 유지한다.
# [동작] 입력: 기존 호출자의 tools_audit 심볼 import → 처리: toolchain.audit 모듈로 투명 위임 →
#   출력: 기존과 100% 동일한 API 및 반환 타입
# [확인] tests/test_tools_audit.py, tests/test_idempotency_and_properties.py,
#   tests/test_advanced_quality.py 로 검증한다.
# [한계] 파사드 전용 모듈이며 신규 도메인 로직은 scripts/toolchain/audit/ 에 추가한다.
"""Backward-compatible re-export facade for toolchain.audit."""

from __future__ import annotations

import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)  # ---- 1

from toolchain.audit import (  # noqa: E402
    AUTO_SKIP_ROOT_FILES,
    IGNORE_KINDS,
    SYSTEM_BIN_DIRS,
    TOOLS_IGNORE_HEADER,
    AuditFinding,
    AuditFindingCode,
    AuditReport,
    BinLinkIndex,
    Candidate,
    CandidateKind,
    audit_workspace_bins,
    collect_bin_links,
    discover_candidates,
    is_auto_skipped_exec,
    is_candidate_in_bin,
    list_repo_exec_candidates,
    load_tools_ignore,
    parse_bin_readme_commands,
    parse_pyproject_scripts,
    parse_pyproject_scripts_fallback,
)

_parse_pyproject_scripts = parse_pyproject_scripts  # ---- 2
_parse_pyproject_scripts_fallback = parse_pyproject_scripts_fallback
_list_repo_exec_candidates = list_repo_exec_candidates
_is_auto_skipped_exec = is_auto_skipped_exec
_is_candidate_in_bin = is_candidate_in_bin

__all__ = [
    "AUTO_SKIP_ROOT_FILES",
    "IGNORE_KINDS",
    "SYSTEM_BIN_DIRS",
    "TOOLS_IGNORE_HEADER",
    "AuditFinding",
    "AuditFindingCode",
    "AuditReport",
    "BinLinkIndex",
    "Candidate",
    "CandidateKind",
    "_is_auto_skipped_exec",
    "_is_candidate_in_bin",
    "_list_repo_exec_candidates",
    "_parse_pyproject_scripts",
    "_parse_pyproject_scripts_fallback",
    "audit_workspace_bins",
    "collect_bin_links",
    "discover_candidates",
    "load_tools_ignore",
    "parse_bin_readme_commands",
]

# ======== 노트 ========
# 1 독립 import 진입점 sys.path 보강(E402 예외 근거)
#   설명: `tests/test_tools_audit.py` 나 외부 스크립트가 `scripts/tools_audit.py` 를 직접
#   import 할 때도 `toolchain.audit` 패키지를 찾을 수 있게 `scripts/` 경로를 먼저 보강한다.
#   관련: scripts/toolchain/audit/__init__.py
#   개념: Seam 파사드
# 2 기존 테스트 호환용 내부 심볼 별칭
#   설명: 모듈 분할 이전 언더바 접두사 함수명(`_parse_pyproject_scripts` 등)을 import 하는
#   차분·단위 테스트 호환성을 유지한다.
#   관련: tests/test_tools_audit.py, tests/test_advanced_quality.py (DIF-01)
#   개념: 하위 호환성

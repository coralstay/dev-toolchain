# ---
# title: audit
# description: ~/githubs/bin 역방향 CLI 감사(pyproject·저장소·@oss·README·OS 섀도잉) 도메인 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 tools_audit.py 단일 모듈에 TOML 파싱·Git 후보 탐색·README 파싱·감사 규칙 조합이 혼재돼
#   Python 3.9/3.11+ 파서 차분과 비ASCII 경로 회귀 검증이 어려웠다. 조영호(오브젝트 Ch.5
#   정보 전문가)와 마틴 파울러(리팩터링 2판 Extract Module) 원칙에 따라 책임별로 분할한다.
# [동작] 입력: githubs 루트·저장소 목록·tools-ignore.tsv → 처리: 후보 수집·BinLinkIndex 매칭·문서·OS 충돌 감사 →
#   출력: AuditReport(Candidate 목록·AuditFinding 목록·집계 건수)
# [확인] tests/test_tools_audit.py, tests/test_idempotency_and_properties.py,
#   tests/test_advanced_quality.py 로 검증한다.
# [한계] scripts/ 하위 비실행(0644) 보조 스크립트는 자동 CLI 후보로 추정하지 않는다.
"""Reverse audit package for ~/githubs/bin command coverage and documentation drift."""

from __future__ import annotations

from .bin_auditor import (  # ---- 1
    audit_workspace_bins,
    collect_bin_links,
    is_candidate_in_bin,
)
from .candidate_discovery import (
    discover_candidates,
    is_auto_skipped_exec,
    list_repo_exec_candidates,
)
from .models import (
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
)
from .pyproject_parser import (
    parse_pyproject_scripts,
    parse_pyproject_scripts_fallback,
)
from .readme_parser import (
    load_tools_ignore,
    parse_bin_readme_commands,
)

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
    "audit_workspace_bins",
    "collect_bin_links",
    "discover_candidates",
    "is_auto_skipped_exec",
    "is_candidate_in_bin",
    "list_repo_exec_candidates",
    "load_tools_ignore",
    "parse_bin_readme_commands",
    "parse_pyproject_scripts",
    "parse_pyproject_scripts_fallback",
]

# ======== 노트 ========
# 1 역방향 bin 감사 도메인 공개 파사드
#   설명: TOML 파서·Git 후보 탐색·README/ignore 파서·4단계 감사기를 하나의 공개 패키지로
#   묶어 workspace.presenter 와 레거시 scripts/tools_audit.py 가 내부 파일 구조에 결합되지 않게 한다.
#   관련: scripts/tools_audit.py, scripts/toolchain/workspace/presenter.py
#   개념: Facade, 정보 전문가

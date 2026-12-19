# ---
# title: toolchain.pr
# description: 다중 저장소 원격 Pull Request(병합 요청) 조회 및 소유권·검사 기반 일괄 병합 파사드 패키지
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 40여 개 저장소에 분산된 원격 Pull Request(병합 요청)의 검사 상태를 일일이 확인하고 병합하는 반복 작업을
#   repos.tsv 담당 소유권 경계와 결합된 단일 CLI 모듈로 통합한다.
# [동작] models(순수 판정), github_client(gh 호출), cli(인자 파싱·표/JSON 출력)를 파사드로 재노출한다.
# [확인] tests/test_pr.py 및 tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 원격 조작은 인증된 gh CLI와 GitHub API 접근을 전제로 한다.
"""Multi-repository Pull Request inspection and safe batch merge package."""

from __future__ import annotations

from .cli import build_parser, main
from .models import (
    MergeDecision,
    PullRequestRecord,
    RepoTarget,
    decide_pull_request_action,
    load_repo_targets,
    parse_remote_slug,
    summarize_status_checks,
)

__all__ = [
    "MergeDecision",
    "PullRequestRecord",
    "RepoTarget",
    "build_parser",
    "decide_pull_request_action",
    "load_repo_targets",
    "main",
    "parse_remote_slug",
    "summarize_status_checks",
]

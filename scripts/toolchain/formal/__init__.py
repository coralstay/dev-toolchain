# ---
# title: toolchain.formal
# description: 선택 정형·속성 검증 도구 프로파일(workspace/formal-tools.tsv) 점검·재현 설치 패키지 파사드
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-20'
# updated_date: '2026-12-20'
# ---
# [왜] scripts/formal.py와 테스트가 내부 모듈 구조에 직접 결합하지 않도록 공개 API를 패키지 경계에서 재노출한다.
# [동작] build_parser, main, FormalTool, FormalToolStatus, load_formal_tools를 노출한다.
# [확인] tests/test_formal.py 및 tests/test_advanced_quality.py(FF-04·FF-06)로 검증한다.
# [한계] 실제 설치 실행은 --apply가 지정된 경우에만 수행하며 기본값은 항상 읽기 전용/드라이런이다.
"""Public package facade for `dev-toolchain formal`."""

from __future__ import annotations

from .cli import build_parser, main
from .models import FormalTool, FormalToolStatus, load_formal_tools

__all__ = ["FormalTool", "FormalToolStatus", "build_parser", "load_formal_tools", "main"]

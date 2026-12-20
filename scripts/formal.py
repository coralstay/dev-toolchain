#!/usr/bin/env python3
# ---
# title: formal
# description: dev-toolchain formal 서브커맨드(선택 정형·속성 검증 도구 상태 점검 및 설치) CLI 진입점 파사드
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-20'
# updated_date: '2026-12-20'
# ---
# [왜] 기본 런타임 부트스트랩(install.sh)을 무겁게 만들지 않고, 도메인 리팩토링용 정형·속성 검증 도구
#   목록(workspace/formal-tools.tsv)을 선택적으로 점검·재현 설치하는 얇은 진입점을 제공한다.
# [동작] scripts/ 디렉터리를 sys.path에 추가하고 toolchain.formal.main을 run_with_clean_sigpipe로 위임 실행한다.
# [확인] tests/test_formal.py 및 tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 실제 매니페스트 파싱·상태 탐지·설치 로직은 scripts/toolchain/formal/ 패키지가 담당한다.
"""Thin CLI entrypoint facade for `dev-toolchain formal`."""

from __future__ import annotations

import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from toolchain.core.process import run_with_clean_sigpipe  # noqa: E402
from toolchain.formal import build_parser, main  # noqa: E402

__all__ = ["build_parser", "main"]


if __name__ == "__main__":
    raise SystemExit(run_with_clean_sigpipe(main))

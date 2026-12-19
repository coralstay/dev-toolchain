#!/usr/bin/env python3
# ---
# title: pr
# description: dev-toolchain pr 서브커맨드(원격 Pull Request 조회·안전 일괄 병합) CLI 진입점 파사드
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] install.sh 에서 `dev-toolchain pr` 명령을 호출할 때 workspace.py 와 동일한 얇은 파사드와
#   SIGPIPE 안전 종료 경계(run_with_clean_sigpipe)를 제공한다.
# [동작] scripts/ 디렉터리를 sys.path 에 추가하고 toolchain.pr.main 을 run_with_clean_sigpipe 로 위임 실행한다.
# [확인] tests/test_pr.py 및 tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 실제 조회·병합 로직은 scripts/toolchain/pr/ 패키지가 담당한다.
"""Thin CLI entrypoint facade for `dev-toolchain pr`."""

from __future__ import annotations

import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from toolchain.core.process import run_with_clean_sigpipe  # noqa: E402
from toolchain.pr import build_parser, main  # noqa: E402

__all__ = ["build_parser", "main"]


if __name__ == "__main__":
    raise SystemExit(run_with_clean_sigpipe(main))

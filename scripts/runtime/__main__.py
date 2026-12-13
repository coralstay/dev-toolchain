# ---
# title: runtime_main
# description: python3 scripts/runtime 실행을 SIGPIPE 안전 래퍼와 함께 cli.main으로 위임하는 패키지 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] install.sh 에서 별도 PYTHONPATH 지정 없이 `exec python3 "$SELF_DIR/scripts/runtime" "$@"` 한 줄로
#   런타임 패키지를 실행하면서 조기 파이프 종료(SIGPIPE) 시 BrokenPipeError 트레이스백을 억제해야 한다.
#   스티브 맥코넬(Code Complete 2 Ch.8), 톰 홈버그(만들면서 배우는 클린아키텍처 Ch.4 어댑터 경계),
#   clig.dev Signals(https://clig.dev/#signals), Python signal 문서
#   (https://docs.python.org/3/library/signal.html#note-on-sigpipe)에 근거한다.
# [동작] 입력: CLI 인자(sys.argv[1:]) → 처리: scripts/ 경로 보강 후 run_with_clean_sigpipe(runtime.cli.main) 호출 →
#   출력: 표준 종료 코드
# [확인] tests/test_runtime.py 및 tests/test_advanced_quality.py(test_fi01_sigpipe_clean_exit_zero_stderr)로 검증한다.
# [한계] 패키지 실행 진입점만 맡으며 비즈니스 로직은 포함하지 않는다.
"""Package entrypoint for `python3 scripts/runtime` with clean SIGPIPE handling."""

from __future__ import annotations

import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)  # ---- 1

from toolchain.core.process import run_with_clean_sigpipe  # noqa: E402

from runtime.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(run_with_clean_sigpipe(main))

# ======== 노트 ========
# 1 패키지 실행 진입점 sys.path 보강(E402 예외 근거)
#   설명: `python3 scripts/runtime` 직접 실행 시 `scripts/` 가 sys.path 에 없을 수 있으므로
#   실제 파일 기준 상위 scripts/ 디렉터리를 먼저 삽입한 뒤 내부 패키지를 import 한다.
#   관련: install.sh, tests/test_advanced_quality.py (test_fi01_sigpipe_clean_exit_zero_stderr)
#   개념: 독립 진입점, SIGPIPE 안전 종료

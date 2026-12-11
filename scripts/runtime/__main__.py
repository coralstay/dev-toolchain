# ---
# title: runtime_main
# description: python3 scripts/runtime 실행을 cli.main으로 위임하는 패키지 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] install.sh 에서 별도 PYTHONPATH 지정 없이 `exec python3 "$SELF_DIR/scripts/runtime" "$@"` 한 줄로
#   런타임 패키지를 직접 실행할 수 있어야 한다.
# [동작] 입력: CLI 인자(sys.argv[1:]) → 처리: scripts/ 경로를 sys.path 에 보강한 뒤 runtime.cli.main 호출 → 출력: 종료 코드
# [확인] tests/test_runtime.py 의 CLI 서브프로세스 테스트로 검증한다.
# [한계] 패키지 실행 진입점만 맡으며 비즈니스 로직은 포함하지 않는다.
from __future__ import annotations

import os
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from runtime.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

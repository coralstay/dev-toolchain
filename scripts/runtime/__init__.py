# ---
# title: runtime
# description: asdf 기반 워크스페이스 다중 저장소 런타임 조회·탐지·검증·패치 패키지(PEP 562 지연 진입점)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 __init__.py 가 `from .cli import main` 을 즉시 실행해 순수 리프 모듈(`runtime.version_spec`·
#   `runtime.models`) import 만으로도 cli·subprocess·fcntl·tempfile 등 29개 모듈이 연쇄 로드되고 SDP 를
#   역전시켰다. PEP 562(https://peps.python.org/pep-0562/) 및 로버트 C. 마틴(클린 소프트웨어 SDP·CRP)에 따라
#   `__getattr__` 지연 재노출로 순수 도메인 격리를 보장한다.
# [동작] 입력: `from runtime import main` 또는 하위 리프 모듈 import → 처리: `main` 요청 시에만 `.cli`
#   지연 로드 → 출력: 순수 리프 임포트 팬아웃 0건의 패키지 네임스페이스
# [확인] tests/test_runtime.py 및 tests/test_round2_regressions.py(순수 리프 import 격리)로 검증한다.
# [한계] 시스템 python3(3.9+) 표준 라이브러리만 사용한다(decision-26). 자동 git commit/push 는 하지 않는다.
"""dev-toolchain runtime inspection and patch package with PEP 562 lazy CLI export."""

from __future__ import annotations

import importlib

__all__ = ["main"]


def __getattr__(name: str) -> object:
    if name == "main":
        cli_module = importlib.import_module(".cli", __name__)  # ---- 1
        main_entrypoint = cli_module.main
        globals()["main"] = main_entrypoint
        return main_entrypoint
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ======== 노트 ========
# 1 PEP 562 지연 재노출로 순수 리프 모듈 격리
#   설명: `runtime.version_spec`·`runtime.models` 등 순수 리프 모듈만 import 할 때 cli·
#   subprocess·fcntl·argparse 가 연쇄 로드되지 않도록 `main` 접근 시점에만 `.cli` 를 로드한다.
#   관련: PEP 562, tests/test_round2_regressions.py (test_05_pure_leaf_lazy_imports_and_pure_core_paths)
#   개념: 지연 로딩, SDP/CRP

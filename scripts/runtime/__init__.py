# ---
# title: runtime
# description: asdf 기반 워크스페이스 다중 저장소 런타임 조회·탐지·검증·패치 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] dev-toolchain status(oss_sync.sh)는 4개 하위 폴더만 훑고 실사용 언어 탐지나 주석 보존 일괄 패치를 못 해,
#   저장소마다 어떤 런타임이 동작하는지 추적하고 패치 버전을 맞추는 작업이 수작업과 실수로 이어졌다.
# [동작] 입력: workspace/repos.tsv · 전역/로컬 .tool-versions · 저장소 tracked 파일 · asdf 상태 → 처리: 저장소별
#   선언/실사용/실제적용(상속 포함) 3단 분석과 owner 경계 기반 dry-run/apply 패치 → 출력: table/json/markdown 리포트 및 diff
# [확인] tests/test_runtime.py 단위 테스트 및 실제 ~/githubs 워크스페이스 matrix·inspect·check·patch --dry-run 실측.
# [한계] 시스템 python3(3.9+) 표준 라이브러리만 사용한다(decision-26). 자동 git commit/push 및 언어별 lockfile 재작성은 하지 않는다.
"""dev-toolchain runtime inspection and patch package."""

from __future__ import annotations

from .cli import main

__all__ = ["main"]

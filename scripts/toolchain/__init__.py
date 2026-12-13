# ---
# title: toolchain
# description: dev-toolchain 공통 커널 및 도메인 컴포넌트 패키지 루트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] workspace·tools_audit·runtime 이 경로 해석·원자적 파일 쓰기·TSV 파싱·소유권 판정·프로세스 실행을
#   중복 보유해 산탄총 수술(Shotgun Surgery)이 반복됐다. 마틴 파울러(리팩터링 2판, Extract Module)와
#   닐 포드(소프트웨어 아키텍처 The Hard Parts Ch.7 Shared Kernel) 원칙에 따라 공통 패키지를 도입한다.
# [동작] 입력: 하위 패키지 import → 처리: toolchain.core / toolchain.audit / toolchain.workspace 네임스페이스 제공 →
#   출력: 순환 의존 없는 단방향 계층 구조(Robert C. Martin, 클린 소프트웨어 ADP)
# [확인] tests/test_advanced_quality.py 의 아키텍처 피트니스(Tarjan SCC 순환 import 0건)로 검증한다.
# [한계] Python 3.9+ 표준 라이브러리 전용(dev-toolchain decision-26)이며 외부 패키지를 도입하지 않는다.
"""dev-toolchain modular domain and shared kernel packages."""

from __future__ import annotations

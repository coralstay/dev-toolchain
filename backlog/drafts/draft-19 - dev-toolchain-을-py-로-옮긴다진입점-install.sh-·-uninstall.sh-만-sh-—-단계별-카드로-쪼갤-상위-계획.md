---
id: DRAFT-19
title: >-
  dev-toolchain 을 py 로 옮긴다(진입점 install.sh · uninstall.sh 만 sh) — 단계별 카드로 쪼갤 상위
  계획
status: Draft
assignee: []
created_date: '2026-11-17T13:00:00Z'
updated_date: '2026-11-29T09:47:00Z'
labels:
  - python
  - migration
dependencies: []
references:
  - decision-24
  - decision-19
  - decision-26
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## 배경
유저 지시(2026-11-17): dev-toolchain 전체를 py 로 바꾼다(decision-24). 2026-11-29 경계를 모든 저장소로 넓혔다(decision-26): 원격으로 받아 처음 실행하는 진입점만 sh(E1), 셸이 source 하는 설정 조각은 셸(E2), 생성물 · 셸 템플릿 제외(E3), 나머지는 모두 py(E4).
새 명령 workspace 는 이미 py(scripts/workspace.py)다.

## dev-toolchain 에 적용한 경계(decision-26)
- sh 로 남김(E1): `install.sh`, `uninstall.sh` — python3 를 확인하고 py 로 넘기는 일만 하도록 얇게 줄인다
- py 로 옮김(E4): scripts/lib.sh(2,202줄), scripts/install/00~07 · main.sh(00_select.sh 911줄 포함), scripts/uninstall/01~06 · main.sh, scripts/oss_sync.sh(401줄), scripts/lint/check-hardcoded-paths.sh(166줄)
- 테스트: spec/*.sh(shellspec 19개 파일, 228 예제)는 옮기는 동안 블랙박스 회귀로 유지하고, 옮긴 부분은 pytest 로 덮는다. 다 옮기면 shellspec 을 정리한다
- .github/workflows/e2e-verify.yml 의 lint 잡, CLAUDE.md "순수 POSIX sh 프로젝트" 설명, docs/shell-style-guide.md 적용 범위도 단계에 맞춰 고친다

## 제약
- py 는 시스템 python3(3.9) · 표준 라이브러리로 돈다
- 기존 동작(DRY_RUN, 멱등, 타임아웃, rc 편집)을 회귀 없이 유지

## 진행 방식
이 draft 는 상위 계획이다. 단계별 카드로 쪼개고 한 번에 한 장씩 만든다: oss_sync → lint → uninstall → install(lib.sh 는 호출하는 쪽이 옮겨 가며 줄어든다). 각 카드는 기존 shellspec 을 먼저 고정하고 옮긴다.
<!-- SECTION:DESCRIPTION:END -->

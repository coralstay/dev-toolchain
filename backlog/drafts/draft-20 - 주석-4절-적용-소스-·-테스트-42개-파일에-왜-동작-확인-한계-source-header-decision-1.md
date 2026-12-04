---
id: DRAFT-20
title: '주석 4절 적용: 소스 · 테스트 42개 파일에 [왜] [동작] [확인] [한계] (source-header decision-1)'
status: Draft
assignee: []
created_date: '2026-12-04T01:37:00Z'
labels:
  - docs
  - format
dependencies: []
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## 배경
유저(2026-11-30): 모든 소스 · 테스트 파일에 네 가지(왜 만들었나 · 어떻게 동작하나 · 무엇으로 확인했나 · 어디까지이고 한계는)를 주석으로 단다. 규칙: source-header decision-1 · TASK-44(병합) — 닫는 헤더 줄 바로 다음 [왜] [동작] [확인] [한계], lint Q001 · N001(기본 경고).
첫 적용 agile-hooks TASK-79(PR #9 병합) 다음 두 번째 저장소. 유저: "적용해."
2026-12-04 이 저장소 source-header lint: Q001 42건(소스 22 = install · uninstall 진입점 · scripts/*.sh · workspace.py, 테스트 20 = spec/*.sh 19 · tests/test_workspace.py), N001 0.
source-header TASK-27(dev-toolchain lib.sh · 00_select.sh 주석 → 노트 변환, To Do, AC #4 남음)이 같은 파일을 다룬다 — 이 카드에서 함께 확인한다.
계획: ~/.claude/plans/happy-honking-bird.md 단계 B

## 비즈니스 규칙
- B1 (AC #1) 4절은 근거가 있는 사실만. 근거가 없으면 '[확인] 미검증 — <이유>', '[한계] 알려진 한계 없음(날짜 기준)'
- B2 (AC #2) 주석만 바꾼다 — sh 는 주석 아닌 줄이 그대로이고 shellcheck · dash -n 통과, py 는 ast.dump 동일

## 하지 않는 것
sh → py 전환(DRAFT-19 · decision-26), 동작 변경, md · 설정 파일
<!-- SECTION:DESCRIPTION:END -->

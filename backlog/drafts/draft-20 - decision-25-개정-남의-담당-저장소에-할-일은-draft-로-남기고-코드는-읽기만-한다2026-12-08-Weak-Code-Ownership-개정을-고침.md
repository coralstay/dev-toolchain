---
id: DRAFT-20
title: >-
  decision-25 개정: 남의 담당 저장소에 할 일은 draft 로 남기고 코드는 읽기만 한다(2026-12-08 Weak Code
  Ownership 개정을 고침)
status: Draft
assignee: []
created_date: '2026-12-08T09:51:00Z'
labels:
  - decision
  - agents
dependencies: []
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## 배경
2026-12-08 Antigravity 가 decision-25 에 '개정: 글로벌 디팩토 Weak Code Ownership' 절(9adbe06)을 더했다 — 주 담당(Steward)은 품질 책임자일 뿐이고 다른 에이전트도 worktree 로 격리해 남의 담당 저장소를 고칠 수 있다는 내용.
같은 날 유저가 Claude 세션에서 규칙을 정했다: "다른 레포에서 할일이 필요하면 드래프트로 만들고 읽기만 한다." 수정 허용 대신 draft 를 남기고 담당 에이전트가 이어받는다.

## 범위
- decision-25 에 '2026-12-08 유저 확정' 절: 남의 담당 저장소에는 draft(backlog draft create)만 만들고 코드 · 설정은 읽기만 한다. 담당(Steward)은 repos.tsv 그대로, unknown 은 묻기, 서명은 자기 키
- Antigravity 개정 절은 지우지 않고 '이 절로 대체됨'을 표시한다(기록 유지)

## 하지 않는 것
안내문 · 규칙 파일 수정(agile-hooks · upkeep 카드가 따로 한다), Antigravity 가 12-08 에 한 다른 저장소 변경 되돌리기
<!-- SECTION:DESCRIPTION:END -->

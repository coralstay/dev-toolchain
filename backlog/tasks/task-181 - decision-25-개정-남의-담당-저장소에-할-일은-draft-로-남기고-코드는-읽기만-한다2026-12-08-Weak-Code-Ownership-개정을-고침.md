---
id: TASK-181
title: >-
  decision-25 개정: 남의 담당 저장소에 할 일은 draft 로 남기고 코드는 읽기만 한다(2026-12-08 Weak Code
  Ownership 개정을 고침)
status: In Progress
assignee: []
created_date: '2026-12-08T09:51:00Z'
updated_date: '2026-12-09T00:52:00Z'
labels:
  - decision
  - agents
dependencies: []
references:
  - decision-25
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

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 decision-25 에 '2026-12-08 유저 확정' 절이 있다: 남의 담당 저장소에는 draft(backlog draft create)만 만들고 코드 · 설정은 읽기만, 담당은 repos.tsv(workspace owner), unknown 은 유저에게 묻기, 서명은 자기 키
- [x] #2 Antigravity 가 넣은 '2026-12-08 개정: Weak Code Ownership' 절은 지우지 않고 첫 줄에 '유저 확정 절로 대체됨'을 표시한다(기록 유지)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 decision-25 diff 를 Notes 에 첨부하고, 유저가 결정 문구를 확인한다
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
### Subjective
유저(2026-12-08): "다른 레포에서 할일이 필요하면 드래프트로 만들고 읽기만 한다." Antigravity 가 같은 날 넣은 Weak Code Ownership(남의 저장소도 수정 허용) 대신 이 규칙으로 정했다.

### Objective
- decision-25: 원문(2026-11-22) + '2026-11-29 재확인'(1저장소 1주인) + '2026-12-08 개정: Weak Code Ownership'(9adbe06, Antigravity 키 서명, 카드 없이 main push)
- 이 저장소는 decision 을 CLI 로 만들고 본문은 파일로 쓴다(decision-24 · 25 · 26 선례). testCommand 없음

### Assessment
개정 절을 지우면 무엇이 언제 바뀌었는지 기록이 사라지므로 남기고 '대체됨'만 표시한다. 새 절이 지금 기준임을 첫 문장에 둔다.

### Plan
1. decision-25 끝에 '2026-12-08 유저 확정' 절 추가, Antigravity 개정 절 첫 줄에 대체 표시.
2. diff 를 Notes 에 → 유저 확인 → Done → PR.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
구현(2b023c2): decision-25 끝에 '2026-12-08 유저 확정: 남의 담당 저장소에 할 일은 draft 로 남기고 코드는 읽기만 한다' 절(규칙 5개 + 결과 2개), Antigravity 개정 절(9adbe06) 머리에 '대체됨' 인용 한 줄. diff: 1 file, 16 insertions(+), 삭제 없음.
DoD 유저 확인 대기: 결정 문구.

- 증거: TASK-181#D1 — 2026-12-09 유저가 sed 로 decision-25 의 '대체됨' 표시와 '2026-12-08 유저 확정' 절을 읽고 '컨펌함'. diff: 1 file, 16 insertions(+), 삭제 없음(2b023c2).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
decision-25 에 '2026-12-08 유저 확정' 절을 더했다: 남의 담당 저장소에 할 일은 그 저장소에 draft 를 만들고 코드 · 설정은 읽기만 한다. Antigravity 가 같은 날 카드 없이 넣은 Weak Code Ownership 개정 절은 지우지 않고 '대체됨'을 표시했다. 유저가 문구를 확인했다. 안내문(agile-hooks TASK-80)과 Antigravity 규칙(upkeep TASK-11)이 이 절을 따른다.
<!-- SECTION:FINAL_SUMMARY:END -->

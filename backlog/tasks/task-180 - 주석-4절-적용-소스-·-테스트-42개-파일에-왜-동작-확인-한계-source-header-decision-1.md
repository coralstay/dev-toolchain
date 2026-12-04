---
id: TASK-180
title: '주석 4절 적용: 소스 · 테스트 42개 파일에 [왜] [동작] [확인] [한계] (source-header decision-1)'
status: In Progress
assignee: []
created_date: '2026-12-04T01:37:00Z'
updated_date: '2026-12-04T01:38:00Z'
labels:
  - docs
  - format
dependencies: []
references:
  - decision-26
documentation:
  - >-
    /Users/flynn_macpro/githubs/dev-tools/source-header/backlog/decisions/decision-1
    - 모든-소스-·-테스트-파일은-헤더-바로-아래에-왜-·-동작-·-확인-·-한계-4절을-둔다.md
  - https://github.com/coralstay/source-header/blob/main/README.md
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

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Q001 이 가리키던 42개 파일이 모두 4절을 갖고 이 저장소에서 'source-header lint --strict' 가 exit 0 이다(B1)
- [ ] #2 주석만 바뀌었다: sh 는 주석 · 빈 줄을 뺀 줄이 변경 전과 같고 shellcheck -s sh · dash -n 통과, py 는 ast.dump 동일, shellspec(sh · dash) · pytest 결과가 변경 전과 같다(B2)
- [ ] #3 source-header TASK-27 AC #4: lib.sh · 00_select.sh 에서 노트로 옮긴 주석의 내용이 노트에 있는지 단어 일치율로 검토한 결과를 Notes 에 남긴다
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 shellspec(sh · dash) · pytest · source-header lint --strict 출력을 Notes 에 첨부
- [ ] #2 '미검증' · '알려진 한계 없음'으로 적은 파일 목록을 Notes 에 남긴다
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
### Subjective
유저(2026-11-30 · 12-04): 모든 파일에 왜 · 동작 · 확인 · 한계 주석, 저장소마다 카드 한 장. agile-hooks(TASK-79) 다음 dev-toolchain. "적용해."

### Objective
- lint: Q001 42 · N001 0. 소스 22(install.sh · uninstall.sh · scripts/install 00~07 · main · scripts/uninstall 01~06 · main · lib.sh · oss_sync.sh · lint/check-hardcoded-paths.sh · workspace.py), 테스트 20(spec 19 · tests/test_workspace.py)
- 이 저장소 .claude-code-agile-hooks.json 에 testCommand · testFirst 가 없다 — 커밋 전 테스트 · Done 표식 게이트가 없으므로 검증은 직접 돌려 Notes 에 남긴다
- 검증 도구: shellcheck -s sh → dash -n → shellspec · shellspec --shell dash(228 예제), pytest(65)
- 근거: 각 파일 헤더 뒤 설명 주석 · README · docs · 카드(TASK-1xx) · decision-19 · 24 · 26

### Assessment
agile-hooks 와 같은 방식: 파일마다 설명 주석 · 카드 · 테스트를 읽어 4절을 쓰고, 코드 무변경을 기계로 확인한다. sh 는 ast 가 없으므로 '주석 · 빈 줄 뺀 줄 비교 + shellcheck · dash -n · shellspec 결과 동일'로 대신한다.

### Plan
1. 변경 전 기준: shellspec(sh · dash) · pytest 결과 저장.
2. 묶음 1 소스 22개, 묶음 2 테스트 20개에 4절 → 묶음마다 lint · 코드 비교 · 커밋.
3. TASK-27 AC #4 단어 일치율 검토.
4. 변경 후 같은 검증 → Notes → Done → PR.
<!-- SECTION:PLAN:END -->

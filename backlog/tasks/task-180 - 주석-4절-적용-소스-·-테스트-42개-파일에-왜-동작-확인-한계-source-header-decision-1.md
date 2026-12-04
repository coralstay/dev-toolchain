---
id: TASK-180
title: '주석 4절 적용: 소스 · 테스트 42개 파일에 [왜] [동작] [확인] [한계] (source-header decision-1)'
status: In Progress
assignee: []
created_date: '2026-12-04T01:37:00Z'
updated_date: '2026-12-04T01:50:00Z'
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
- [x] #1 Q001 이 가리키던 42개 파일이 모두 4절을 갖고 이 저장소에서 'source-header lint --strict' 가 exit 0 이다(B1)
- [x] #2 주석만 바뀌었다: sh 는 주석 · 빈 줄을 뺀 줄이 변경 전과 같고 shellcheck -s sh · dash -n 통과, py 는 ast.dump 동일, shellspec(sh · dash) · pytest 결과가 변경 전과 같다(B2)
- [x] #3 source-header TASK-27 AC #4: lib.sh · 00_select.sh 에서 노트로 옮긴 주석의 내용이 노트에 있는지 단어 일치율로 검토한 결과를 Notes 에 남긴다
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 shellspec(sh · dash) · pytest · source-header lint --strict 출력을 Notes 에 첨부
- [x] #2 '미검증' · '알려진 한계 없음'으로 적은 파일 목록을 Notes 에 남긴다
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

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
구현: 629acf5(소스 22) · 0dee227(테스트 20). 근거: 헤더 뒤 설명 주석 · README · 카드 · spec. 적기 전 확인해 고친 주장: 설치 전 스냅숏은 01 이 아니라 install/main.sh(lt_snapshot_prior_asdf_state, TASK-123), 02 는 기존 플러그인 checkout 도 갱신, 06 은 asdf set, dev TASK-27 은 Done, spec_helper 는 shellspec 기본 콜백뿐.
검증 2026-12-04:
- source-header lint --strict(이 저장소) exit 0, Q001 42 → 0
- 코드 무변경: 기준 1ecb6ee 대비 주석 · 빈 줄 뺀 줄 비교(py 는 ast.dump) 42개 모두 같음. shellcheck -s sh 새 경고 없음, dash -n 통과(소스 sh 전부)
- 같은 테스트를 기준 커밋 worktree(before)와 지금(after)에서 실행: shellspec sh 228 examples 0 failures / 228 · 0, shellspec --shell dash 228 · 0 / 228 · 0, pytest tests 65 passed / 65 passed
- source-header TASK-27 AC #4(4f7331d 에서 노트로 옮긴 주석): 단어 일치율 lib.sh 지운 248줄 평균 33%(50% 미만 178줄), 00_select.sh 61줄 평균 37%(45줄). 영어 주석을 한국어 노트로 다시 써서 단어 비교가 낮게 나온다 — 낮은 줄에서 뽑은 개념 9개(재시도 · backoff, 고아 프로세스, 버퍼링, 캐시, 잠금 디렉터리, raw 모드, --all, EXIT trap 의 종료 상태 보존, 비대화형 · CI)를 노트에서 찾아 9개 모두 있었다. 정보 손실은 발견하지 못했다(전수 의미 대조는 하지 않음).
'[확인] 미검증'으로 적은 파일: scripts/oss_sync.sh(spec 없음, workspace status 로 간접 확인만), scripts/lint/check-hardcoded-paths.sh(CI 가 돌리지만 자체 테스트 없음). '알려진 한계 없음': 없음.
곁가지: 처음 기준 측정을 백그라운드로 돌리는 동안 파일을 고쳐 기준이 오염될 수 있어 중단하고, 기준 커밋 worktree 로 다시 쟀다.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
dev-toolchain 의 소스 22개와 테스트 20개에 헤더 바로 아래 [왜] [동작] [확인] [한계] 4절을 달았다(source-header decision-1). 근거가 있는 사실만 썼고, 자체 테스트가 없는 oss_sync.sh · check-hardcoded-paths.sh 는 '미검증'으로 남겼다. 코드는 주석 외 무변경이고 shellspec(sh · dash 228) · pytest(65) 결과가 기준 커밋과 같다. source-header TASK-27 의 남은 확인(노트로 옮긴 주석 정보 손실)은 단어 비교 + 개념 9개 대조로 손실을 찾지 못했다.
<!-- SECTION:FINAL_SUMMARY:END -->

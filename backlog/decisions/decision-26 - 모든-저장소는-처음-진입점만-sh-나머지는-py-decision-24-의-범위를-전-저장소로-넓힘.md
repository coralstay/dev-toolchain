---
id: decision-26
title: 모든 저장소는 처음 진입점만 sh, 나머지는 py - decision-24 의 범위를 전 저장소로 넓힘
date: '2026-11-29T09:46:00Z'
status: accepted
---
## Context

decision-24(2026-11-17)는 dev-toolchain 만 py 로 옮기고 `curl | sh` 진입점만 sh 로 남기기로 했다.
2026-11-29 유저 결정: "모든 레포지토리의 처음 진입점만 sh 로 하고 모든 파일을 py 로 하고 싶어." 경계 안의 질문 세 개(uninstall.sh · git 훅 · Antigravity 저장소)는 "추천대로 해. 안티그래비티도 적용."

2026-11-29 Claude 담당 저장소의 셸 파일(51개) 조사 결과: dev-toolchain 5,926줄(lib.sh 2,202 · 00_select.sh 911, shellspec 19개 파일 228 예제), coding-agent-git-commit-tool 495줄(install.sh 383 · githooks 4개), upkeep 570줄(운영 스크립트 7개 · zshrc.snippet), agent-orchestrator 335줄(gradlew · make-sandbox.sh), claude-code-agile-hooks install.sh 110줄, source-header templates/shell.sh.

## Decision

모든 저장소(Claude · Antigravity · 다른 Claude 세션 담당 모두)에 아래 경계를 적용한다.

1. **E1 원격으로 받아 처음 실행하는 진입점만 sh 로 둔다.** 예: 각 저장소의 `install.sh`, dev-toolchain `uninstall.sh`(asdf python 까지 지우므로 python 에 기대지 않는다).
   - 진입점은 python3 를 쓸 수 있는지 확인하고(없으면 설치를 안내) py 로 넘기는 일만 한다. 그 밖의 로직은 py 로 옮겨 진입점을 얇게 유지한다.
   - POSIX sh 규칙(decision-19 의 `local` 예외 · `[[` 금지)은 이 진입점에만 적용된다.
2. **E2 셸이 읽어 들이는 설정 조각은 셸 문법으로 둔다.** 예: `.zshrc` 에서 source 하는 조각(upkeep `scripts/identity/zshrc.snippet`). 실행 스크립트가 아니라 설정 파일로 본다.
3. **E3 남이 생성한 파일과 셸용 템플릿은 대상이 아니다.** 예: Gradle wrapper `gradlew`, source-header `templates/shell.sh`.
4. **E4 그 밖의 실행 파일은 모두 py 로 쓴다.** git 이 실행하는 훅(pre-commit 등)도 py 다. 새로 쓰는 스크립트는 처음부터 py 로 쓴다.
5. py 는 시스템 python3(3.9) · 표준 라이브러리로 돌아야 하는 구간(설치 · 제거 · 운영 스크립트)과 그 밖을 나누지 않고, 기본은 3.9 표준 라이브러리다. 다른 것이 필요하면 카드에서 따로 정한다.
6. 옮기는 순서: 혼자 도는 명령부터(dev-toolchain 은 oss_sync → lint → uninstall → install, lib.sh 는 호출하는 쪽이 옮겨 가며 줄어든다). 옮기는 동안 기존 shellspec 을 블랙박스 회귀 테스트로 유지하고, 옮긴 부분은 pytest 로 덮는다.
7. 카드는 저장소마다 따로 만든다. Antigravity 담당 저장소는 Antigravity 가 자기 카드로 옮긴다(decision-25). Antigravity 전역 규칙(upkeep `agents/antigravity-repo-ownership.md`)에 이 경계를 한 줄로 알린다.

## Consequences

- decision-24 는 dev-toolchain 에 대해 그대로 유효하고, 범위만 이 결정으로 넓어진다.
- dev-toolchain CLAUDE.md 의 "순수 POSIX sh 프로젝트" 설명, docs/shell-style-guide.md 의 적용 범위는 전환 카드에서 "진입점만" 기준으로 고친다.
- 셸과 py 가 섞인 기간에는 검증 명령이 둘이다(sh: shellcheck → dash -n → shellspec, py: ruff → pytest → /usr/bin/python3 실행 확인).
- 관련: dev-toolchain DRAFT-19(py 전환, 단계별 카드로 쪼갬), decision-19, decision-24, decision-25.

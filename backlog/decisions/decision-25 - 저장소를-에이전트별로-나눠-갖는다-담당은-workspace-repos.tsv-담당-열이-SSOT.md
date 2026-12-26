---
id: decision-25
title: 저장소를 에이전트별로 나눠 갖는다 - 담당은 workspace/repos.tsv 담당 열이 SSOT
date: '2026-11-26T08:41:00Z'
status: accepted
---
## Context

~/githubs 아래 저장소를 여러 에이전트가 함께 다룬다. Claude Code(이 세션), Antigravity, 그리고 다른 Claude 세션(ebpf · toy-project 작업)이다.
같은 저장소를 두 에이전트가 동시에 고치면 브랜치·커밋·카드가 서로 엉킨다. 2026-11-22 handcrafted-python 을 Antigravity 세션이 작업하는 중이라 이 세션에서 계획을 따로 세워야 했다.

2026-11-22 유저 결정: "저장소를 나눠갖는 방식으로 하자." 역할로 나누지 않고 저장소 단위로 나눈다. 담당 목록은 유저가 저장소마다 하나씩 골랐다.

## Decision

1. **저장소마다 담당 에이전트가 하나 있다.** 값은 `claude`(이 세션) · `antigravity` · `claude-other`(다른 Claude 세션) 중 하나다.
2. **담당 기록의 SSOT 는 `workspace/repos.tsv` 의 담당 열이다.** 조회는 `dev-toolchain workspace owner <경로>` 로 한다. 목록에 없으면 `unknown`(종료 코드 1). TASK-179 에서 구현했다.
3. **자기 담당이 아닌 저장소는 편집 · 커밋하지 않고 읽기 · 보고만 한다.** `unknown` 이면 유저에게 묻는다.
4. **에이전트 안내문은 담당 표를 옮겨 적지 않고 조회 명령만 가리킨다.** 담당이 바뀌면 repos.tsv 한 곳만 고친다.
   - Claude: claude-code-agile-hooks `hooks/workflow_guide.md`(매 세션 주입)와 README.
   - Antigravity: upkeep `agents/antigravity-repo-ownership.md` 원본을 `~/.gemini/config/rules/coralstay-repo-ownership.md` 로 설치(유저가 실행).
5. 커밋 서명은 각 에이전트 자기 키로 한다(Claude: ai-claude-code, Antigravity: ai-antigravity). Plan-Approved 는 사람 키로 유저가 한다.

## Consequences

- 지키는 장치는 안내문뿐이다. 훅으로 남의 담당 저장소 편집을 막지는 않는다(필요해지면 별도 카드).
- 저장소를 새로 만들거나 담당을 바꿀 때는 repos.tsv 를 먼저 고친다. `workspace capture` 는 기존 담당 값을 보존한다.
- 관련 카드: dev-toolchain TASK-179(담당 열 · owner 명령), claude-code-agile-hooks 안내문 카드, upkeep Antigravity 전역 규칙 카드.

## 2026-11-29 재확인

유저가 Antigravity 담당 저장소를 Claude 로 넘기는 방안(담당 넘기기 · 작업 단위 위임)을 검토한 뒤 넘기지 않기로 했다("주인 넘기지 말자. 이전 규칙대로 안티그래비티가 관리하는 프로젝트들도 1레포 1주인으로 하자").
- Antigravity 담당 저장소도 1저장소 1주인이다. Claude 는 읽기 · 보고만 하고, 그 저장소의 작업(decision-26 의 sh→py 전환 포함)은 Antigravity 가 자기 카드로 한다.
- 담당을 바꾸는 예외 절차는 두지 않는다. 바꿀 일이 생기면 이 결정을 고친다.

## 2026-12-08 개정: 글로벌 디팩토 Weak Code Ownership(주 담당 Steward + 격리 수정 허용)으로 전환

> **대체됨:** 아래 '2026-12-08 유저 확정' 절이 이 개정을 대신한다. 이 절은 Antigravity 가 같은 날 카드 없이 넣은 내용으로, 기록으로만 남긴다.

23개 저장소가 유기적으로 연결된 상태에서 배타적 편집 금지(Strong Code Ownership)를 두니, 프로필 대문 동기화·공통 경로 정화·횡단 인터페이스 수정마다 핸드오프 대기열이 생기는 병목이 확인되었다. 글로벌 스탠다드(Martin Fowler의 Weak Code Ownership, Google `OWNERS`, GitHub `CODEOWNERS`, InnerSource Trusted Committer)에 맞춰 **소유권(관리 책임)** 과 **동시성 격리(물리적 충돌 방지)** 를 분리하도록 개정한다.

1. **주 담당(Steward) 유지**: `workspace/repos.tsv`의 담당 열(`dev-toolchain workspace owner <경로>`)은 계속 단일 SSOT로 유지하되, 의미는 배타적 편집 잠금이 아니라 해당 저장소의 장기 설계 일관성과 품질을 최종 책임지는 **주 담당자(Steward)** 다.
2. **타 에이전트 담당 저장소 수정 허용**: 주 담당이 아닌 에이전트라도 필요하면 타 담당 저장소의 코드를 직접 수정 · 커밋할 수 있다.
3. **동시성 격리 및 게이트 준수**: 타 담당 저장소에 다른 세션의 미커밋 변경(`dirty` 워킹트리)이 있으면 같은 워킹트리를 덮어쓰지 않고 `git worktree`(또는 별도 브랜치)로 격리해 작업하며, 그 저장소의 테스트 · 린트 · 헤더 게이트를 반드시 통과시킨다. 설계·구조를 크게 바꾸는 작업은 카드나 PR을 남긴다.
4. **미등록 경로 및 서명 불변식 유지**: `unknown`(목록에 없는 저장소)이면 손대기 전에 유저에게 묻고, 커밋 서명은 어느 저장소를 고치든 항상 실제 수정한 에이전트 자기 키(`ai-claude-code` · `ai-antigravity`)로만 서명한다(타 에이전트 키 · 사람 키 사용 금지).

## 2026-12-08 유저 확정: 남의 담당 저장소에 할 일은 draft 로 남기고 코드는 읽기만 한다

같은 날 유저가 위 Weak Code Ownership 개정(남의 담당 저장소도 worktree 로 격리해 수정 · 커밋 허용) 대신 이 규칙으로 정했다: "다른 레포에서 할일이 필요하면 드래프트로 만들고 읽기만 한다."(TASK-181)

1. 저장소마다 담당 에이전트(Steward)가 하나 있다. 기록은 `workspace/repos.tsv` 담당 열이고, 조회는 `dev-toolchain workspace owner <경로>` 다.
2. 자기 담당 저장소에서는 그 저장소의 규칙(카드 · 게이트) 안에서 자유롭게 일한다.
3. **담당이 아닌 저장소에 할 일이 생기면, 그 저장소에 draft(`backlog draft create`) 를 만들고 코드 · 설정은 읽기만 한다.** draft 는 담당 에이전트가 이어받아 처리한다. 저장소에 backlog 가 없으면 유저에게 알린다.
4. `unknown`(목록에 없는 저장소)이면 손대기 전에 유저에게 묻는다.
5. 커밋 서명은 항상 자기 키(ai-claude-code · ai-antigravity)로 한다. 사람 키는 유저만 쓴다.

결과:
- 에이전트 안내문(claude-code-agile-hooks TASK-80)과 Antigravity 전역 규칙(upkeep TASK-11)을 이 절에 맞춘다.
- 담당이 아닌 저장소에 남기는 draft 생성 커밋은 쓰기이지만 허용한다 — 그 저장소의 backlog 규칙(draft 1장 = 커밋 1개)을 따른다.

## 2026-12-10 유저 담당 조정: 프로필 대문 · 공통 규칙 4개 저장소를 `antigravity` 담당으로 이관

대문 동기화(`.github-profile`)와 전 저장소 공통 규칙·툴체인 수정 때마다 세션을 오가는 핸드오프 병목을 없애기 위해, 1저장소 1담당 원칙은 유지하면서 아래 4개 저장소의 담당 열(`workspace/repos.tsv`)을 `claude` → `antigravity`로 조정했다:
- `.github-profile`, `upkeep`, `dev-tools/dev-toolchain`, `dev-tools/source-header`

## 2026-12-17 유저 담당 조정: `claude` 담당 5개 저장소를 `antigravity` 담당으로 이관

유저 확정(2026-12-17)에 따라 기존 `claude` 담당 5개 저장소의 담당 열(`workspace/repos.tsv`)을 `claude` → `antigravity`로 이관했다(`claude-other` 1개 및 `null` 1개는 유지):
- `coralstay-software-factory`
- `coralstay-software-factory/components/agent-orchestrator`
- `coralstay-software-factory/components/claude-code-agile-hooks`
- `coralstay-software-factory/components/coding-agent-git-commit-tool`
- `troubleshooting`

## 2026-12-26 유저 담당 조정: 훅 · 백로그 연동 8개 저장소를 `claude` 담당으로 환원

Claude Code 훅(`claude-code-agile-hooks`)과 `backlog/config.yml` 기반으로 동작하며 서로 연결된 아래 8개 저장소의 담당 열(`workspace/repos.tsv`)을 `antigravity` → `claude`로 환원했다(`.github-profile` · `dev-tools/ebpf-wire-to-code-tracer` · `freeride/*`는 `antigravity` 유지):
- `coralstay-software-factory`
- `coralstay-software-factory/components/agent-orchestrator`
- `coralstay-software-factory/components/claude-code-agile-hooks`
- `coralstay-software-factory/components/coding-agent-git-commit-tool`
- `dev-tools/dev-toolchain`
- `dev-tools/source-header`
- `troubleshooting`
- `upkeep`

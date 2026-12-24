---
title: dev-toolchain 기술 스택 — 01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본
description: 'POSIX sh 설치/제거 스크립트(install.sh/uninstall.sh), Python 3.9+ workspace/tools_audit/pr/formal CLI, asdf .tool-versions, Homebrew 및 workspace/*.tsv 정본'
authors: [coralstay, ai-antigravity]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-24'
updated_date: '2026-12-24'
---
<!--
[왜] 01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본 영역의 기술 근거·코드·공식 문서 참조를 고정한다.
[동작] docs/tech-stack/catalog.json에서 영역별 기술 카드를 렌더링한다.
[확인] python3 docs/tech-stack/generate_tech_stack_docs.py --check 실행으로 1:1 일치를 검증한다.
[한계] 외부 문서 URL 도달 가능성은 오프라인 --check 범위 밖이다.
-->

# 01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본

> 상위 허브: [dev-toolchain 기술 스택 추적 허브](README.md) · 단일 정본: [`catalog.json`](catalog.json)

POSIX sh 설치/제거 스크립트(install.sh/uninstall.sh), Python 3.9+ workspace/tools_audit/pr/formal CLI, asdf .tool-versions, Homebrew 및 workspace/*.tsv 정본

---

## POSIX sh Bootstrap Installer & Uninstaller (`POSIX.1-2024 · Google Shell Style Guide`)

- **분류**: 원격 진입점 · 셸 부트스트랩
- **역할**: 원격 curl | sh 첫 진입점(install.sh)과 안전한 prior-state 역순 제거(uninstall.sh)를 이식성 높은 POSIX sh로 구현
- **공식 문서 루트**: [https://pubs.opengroup.org/onlinepubs/9799919799/utilities/V3_chap02.html](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/V3_chap02.html)
- **소스 공개 경계**: `standard` (공식 표준·규격 또는 플랫폼 내장 — 공식 문서 참조)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`install.sh`](../../install.sh) | 원격 1회 실행 부트스트랩 진입점 |
| [`uninstall.sh`](../../uninstall.sh) | prior-state 안전장치 기반 비파괴 제거기 |
| [`scripts/lib.sh`](../../scripts/lib.sh) | 공용 경로·환경 변수·셸 감지 헬퍼 |
| [`docs/posix-sh-vs-bash-research.md`](../../docs/posix-sh-vs-bash-research.md) | POSIX sh 유지 결정(decision-19) 조사 원자료 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| POSIX Shell Command Language | [링크](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/V3_chap02.html) | bash/zsh 종속 확장 없이 기본 /bin/sh에서 안전하게 동작 |

---

## Python 3.9+ Standard Library CLI (workspace · audit · pr · formal) (`Python 3.9+ (외부 의존성 0개)`)

- **분류**: 워크스페이스 정본 관리 CLI
- **역할**: 저장소 소유권 조회(workspace owner), 도구 드리프트 감사(tools_audit.py), PR·정형 검증 보조를 Python 표준 라이브러리로 구현
- **공식 문서 루트**: [https://docs.python.org/3/library/index.html](https://docs.python.org/3/library/index.html)
- **오픈소스 · 표준 저장소**: [https://github.com/python/cpython](https://github.com/python/cpython) (`v3.12.8`)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`scripts/workspace.py`](../../scripts/workspace.py) | repos.tsv 기반 소유권 조회·동기화 CLI |
| [`scripts/tools_audit.py`](../../scripts/tools_audit.py) | tools.tsv 대 ~/githubs/bin 드리프트 감사기 |
| [`scripts/pr.py`](../../scripts/pr.py) | PR 워크플로 보조 명령 |
| [`scripts/formal.py`](../../scripts/formal.py) | 정형 검증 보조 스크립트 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| Python Standard Library | [링크](https://docs.python.org/3/library/index.html) | macOS 기본 Python 3.9에서 설치 직후 즉시 실행되는 워크스페이스 제어 도구 |

---

## asdf Runtime Version Manager & .tool-versions (`asdf · .tool-versions SSOT`)

- **분류**: 다언어 런타임 버전 고정
- **역할**: node·java·python·rustc·go 등 다언어 런타임과 shim 우선순위를 .tool-versions 단일 정본으로 고정
- **공식 문서 루트**: [https://asdf-vm.com/guide/getting-started.html](https://asdf-vm.com/guide/getting-started.html)
- **오픈소스 · 표준 저장소**: [https://github.com/asdf-vm/asdf](https://github.com/asdf-vm/asdf) (`v0.16.0`)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`.tool-versions`](../../.tool-versions) | 워크스페이스 전역 언어 런타임 고정 정본 |
| [`scripts/install/01_bootstrap_asdf.sh`](../../scripts/install/01_bootstrap_asdf.sh) | asdf 부트스트랩 설치 단계 |
| [`scripts/install/02_install_plugins.sh`](../../scripts/install/02_install_plugins.sh) | 언어 플러그인 등록 단계 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| asdf .tool-versions & Shims | [링크](https://asdf-vm.com/manage/configuration.html) | 로그인 셸 PATH에서 .asdf/shims 우선 해석으로 프로젝트별 런타임 일관성 유지 |

### 3. 표준 · 오픈소스 고정 참조

| 항목 | 고정 참조 | 근거 |
| :--- | :--- | :--- |
| asdf-vm/asdf v0.16.0 태그 | [참조](https://github.com/asdf-vm/asdf/releases/tag/v0.16.0) | asdf 런타임 관리자 기준 릴리스 |

---

## Homebrew & Workspace TSV Single Source of Truth (`Homebrew (macOS) · repos.tsv · tools.tsv`)

- **분류**: 시스템 패키지 · 저장소/도구 정본
- **역할**: macOS 시스템 의존성 설치와 44개 저장소 담당 표(repos.tsv)·통합 CLI 도구 목록(tools.tsv) 단일 정본 유지
- **공식 문서 루트**: [https://docs.brew.sh/](https://docs.brew.sh/)
- **오픈소스 · 표준 저장소**: [https://github.com/Homebrew/brew](https://github.com/Homebrew/brew) (`4.4.15`)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`workspace/repos.tsv`](../../workspace/repos.tsv) | 44개 저장소 경로·원격 URL·담당 에이전트 단일 정본 |
| [`workspace/tools.tsv`](../../workspace/tools.tsv) | ~/githubs/bin 통합 CLI 목록 정본 |
| [`scripts/install/03_install_system_deps.sh`](../../scripts/install/03_install_system_deps.sh) | Homebrew 시스템 의존성 설치 단계 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| Homebrew Documentation | [링크](https://docs.brew.sh/) | macOS arm64/Intel 환경의 표준 시스템 패키지 공급 |

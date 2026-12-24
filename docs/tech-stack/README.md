---
title: dev-toolchain 기술 스택 · 공식 문서 · 표준·오픈소스 추적 허브
description: 'dev-toolchain의 POSIX sh 부트스트랩 설치·제거기, Python 3.9+ 워크스페이스·소유권·도구 감사 CLI, asdf·Homebrew 단일 정본, ShellSpec·실기기 macOS-15 E2E 검증 전 기술 스택 추적 지도'
authors: [coralstay, ai-antigravity]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-24'
updated_date: '2026-12-24'
---
<!--
[왜] dev-toolchain 기술 스택을 코드·공식 문서·표준/오픈소스로 1:1 추적한다.
[동작] catalog.json에서 영역별 문서와 전체 기술 표를 결정론적으로 렌더링한다.
[확인] python3 docs/tech-stack/generate_tech_stack_docs.py --check 및 python3 -m unittest docs/tech-stack/test_tech_stack_docs.py -v 실행으로 검증한다.
[한계] 오프라인 정합성만 검증하며 외부 URL 응답 코드는 별도 점검 대상이다.
-->

# dev-toolchain 기술 스택 · 공식 문서 · 표준·오픈소스 추적 허브

이 디렉터리는 `dev-toolchain` 저장소에 적용된 전체 기술 스택을 **우리 코드 → 공식 문서 루트 → 공식 문서 세부 절 → 표준·오픈소스 고정 참조** 4단계로 추적하는 단일 정본 허브입니다.

- **단일 정본 데이터**: [`catalog.json`](catalog.json) (총 **8종 기술** · 공식 문서 세부 절 **8건** · 표준/오픈소스 고정 참조 **2건**)
- **자동 무결성 검증**: `python3 docs/tech-stack/generate_tech_stack_docs.py --check` (로컬 경로 실존 · 움직이는 브랜치 금지 · 워크플로 커버리지 · 마크다운 일치)
- **연계 문서**: [명령줄 계약 · 가이드 (docs/GUIDE.md)](../GUIDE.md)
- **연계 문서**: [아키텍처 (docs/architecture.md)](../architecture.md)
- **연계 문서**: [보안 · 신뢰 경계 (docs/download-points-inventory.md)](../download-points-inventory.md)
- **연계 문서**: [표준 검증 리포트 (VERIFICATION.md)](../docsync/VERIFICATION.md)

---

## 1. 영역별 상세 추적 문서

| 영역 문서 | 포함 기술 수 | 다루는 범위 |
| :--- | ---: | :--- |
| [01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본](01-posix-bootstrap-and-python-cli.md) | 4 | POSIX sh 설치/제거 스크립트(install.sh/uninstall.sh), Python 3.9+ workspace/tools_audit/pr/formal CLI, asdf .tool-versions, Homebrew 및 workspace/*.tsv 정본 |
| [02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성](02-testing-ci-and-governance.md) | 4 | ShellSpec BDD 셸 테스트, Python unittest·속성/변이 스위트·Ruff, GitHub Actions macOS-15 ARM64/Intel 실기기 E2E, docsync v2·source-header 계층 |

---

## 2. 전체 기술 스택 한눈에 보기

| 영역 | 기술 | 버전 / 고정 기준 | 역할 요약 | 공식 문서 | 상세 추적 카드 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본 | **POSIX sh Bootstrap Installer & Uninstaller** | `POSIX.1-2024 · Google Shell Style Guide` | 원격 curl \| sh 첫 진입점(install.sh)과 안전한 prior-state 역순 제거(uninstall.sh)를 이식성 높은 POSIX sh로 구현 | [공식 문서](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/V3_chap02.html) | [상세 추적](01-posix-bootstrap-and-python-cli.md#posix-sh-bootstrap-installer--uninstaller-posix1-2024--google-shell-style-guide) |
| 01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본 | **Python 3.9+ Standard Library CLI (workspace · audit · pr · formal)** | `Python 3.9+ (외부 의존성 0개)` | 저장소 소유권 조회(workspace owner), 도구 드리프트 감사(tools_audit.py), PR·정형 검증 보조를 Python 표준 라이브러리로 구현 | [공식 문서](https://docs.python.org/3/library/index.html) | [상세 추적](01-posix-bootstrap-and-python-cli.md#python-39-standard-library-cli-workspace--audit--pr--formal-python-39-외부-의존성-0개) |
| 01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본 | **asdf Runtime Version Manager & .tool-versions** | `asdf · .tool-versions SSOT` | node·java·python·rustc·go 등 다언어 런타임과 shim 우선순위를 .tool-versions 단일 정본으로 고정 | [공식 문서](https://asdf-vm.com/guide/getting-started.html) | [상세 추적](01-posix-bootstrap-and-python-cli.md#asdf-runtime-version-manager--tool-versions-asdf--tool-versions-ssot) |
| 01. POSIX sh 부트스트랩 · Python CLI · asdf · Homebrew 단일 정본 | **Homebrew & Workspace TSV Single Source of Truth** | `Homebrew (macOS) · repos.tsv · tools.tsv` | macOS 시스템 의존성 설치와 44개 저장소 담당 표(repos.tsv)·통합 CLI 도구 목록(tools.tsv) 단일 정본 유지 | [공식 문서](https://docs.brew.sh/) | [상세 추적](01-posix-bootstrap-and-python-cli.md#homebrew--workspace-tsv-single-source-of-truth-homebrew-macos--repostsv--toolstsv) |
| 02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성 | **ShellSpec (POSIX Shell BDD Test Framework)** | `ShellSpec (.shellspec · spec/)` | 모킹·드라이런 기반 ShellSpec 스위트로 install.sh/uninstall.sh 분기와 오류 복구 동작을 오프라인 검증 | [공식 문서](https://shellspec.info/) | [상세 추적](02-testing-ci-and-governance.md#shellspec-posix-shell-bdd-test-framework-shellspec-shellspec--spec) |
| 02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성 | **Python unittest · Quality Suites · Ruff** | `unittest · mutation/stateful/fitness · Ruff` | Python CLI 모듈의 적합성·변이·상태 전이 품질 스위트와 Ruff 정적 규칙 검증 | [공식 문서](https://docs.astral.sh/ruff/) | [상세 추적](02-testing-ci-and-governance.md#python-unittest--quality-suites--ruff-unittest--mutationstatefulfitness--ruff) |
| 02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성 | **GitHub Actions (macOS-15 ARM64/Intel E2E & Hardcoded-Path Lint)** | `macos-15 & macos-15-intel · ubuntu-latest` | 실제 macOS arm64·Intel 러너에서 전체 설치→shim 검증→제거 사이클과 하드코딩 경로 린트를 자동 실행 | [공식 문서](https://docs.github.com/en/actions) | [상세 추적](02-testing-ci-and-governance.md#github-actions-macos-15-arm64intel-e2e--hardcoded-path-lint-macos-15--macos-15-intel--ubuntu-latest) |
| 02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성 | **docsync v2 & source-header** | `docsync v2 · source-header` | cli_engine 문서 매트릭스(max_readme_lines=210) 및 소스·문서 4절 주석 정합성 검증 | [공식 문서](https://github.com/coralstay/docsync) | [상세 추적](02-testing-ci-and-governance.md#docsync-v2--source-header-docsync-v2--source-header) |

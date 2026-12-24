---
title: dev-toolchain 기술 스택 — 02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성
description: 'ShellSpec BDD 셸 테스트, Python unittest·속성/변이 스위트·Ruff, GitHub Actions macOS-15 ARM64/Intel 실기기 E2E, docsync v2·source-header 계층'
authors: [coralstay, ai-antigravity]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-24'
updated_date: '2026-12-24'
---
<!--
[왜] 02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성 영역의 기술 근거·코드·공식 문서 참조를 고정한다.
[동작] docs/tech-stack/catalog.json에서 영역별 기술 카드를 렌더링한다.
[확인] python3 docs/tech-stack/generate_tech_stack_docs.py --check 실행으로 1:1 일치를 검증한다.
[한계] 외부 문서 URL 도달 가능성은 오프라인 --check 범위 밖이다.
-->

# 02. ShellSpec · 품질 스위트 · macOS-15 E2E CI · 문서 일관성

> 상위 허브: [dev-toolchain 기술 스택 추적 허브](README.md) · 단일 정본: [`catalog.json`](catalog.json)

ShellSpec BDD 셸 테스트, Python unittest·속성/변이 스위트·Ruff, GitHub Actions macOS-15 ARM64/Intel 실기기 E2E, docsync v2·source-header 계층

---

## ShellSpec (POSIX Shell BDD Test Framework) (`ShellSpec (.shellspec · spec/)`)

- **분류**: 셸 스크립트 BDD 테스트
- **역할**: 모킹·드라이런 기반 ShellSpec 스위트로 install.sh/uninstall.sh 분기와 오류 복구 동작을 오프라인 검증
- **공식 문서 루트**: [https://shellspec.info/](https://shellspec.info/)
- **오픈소스 · 표준 저장소**: [https://github.com/shellspec/shellspec](https://github.com/shellspec/shellspec) (`0.28.1`)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`.shellspec`](../../.shellspec) | ShellSpec 테스트 러너 구성 파일 |
| [`spec`](../../spec) | POSIX sh 설치·제거 BDD 스펙 스위트 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| ShellSpec Documentation | [링크](https://shellspec.info/) | POSIX sh 호환 단위·행위 테스트로 셸 스크립트 회귀 차단 |

### 3. 표준 · 오픈소스 고정 참조

| 항목 | 고정 참조 | 근거 |
| :--- | :--- | :--- |
| shellspec/shellspec 0.28.1 태그 | [참조](https://github.com/shellspec/shellspec/releases/tag/0.28.1) | ShellSpec 기준 릴리스 |

---

## Python unittest · Quality Suites · Ruff (`unittest · mutation/stateful/fitness · Ruff`)

- **분류**: 품질 · 변이 · 정적 린트
- **역할**: Python CLI 모듈의 적합성·변이·상태 전이 품질 스위트와 Ruff 정적 규칙 검증
- **공식 문서 루트**: [https://docs.astral.sh/ruff/](https://docs.astral.sh/ruff/)
- **오픈소스 · 표준 저장소**: [https://github.com/astral-sh/ruff](https://github.com/astral-sh/ruff) (`0.14.10`)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`tests/test_advanced_quality.py`](../../tests/test_advanced_quality.py) | 적합성·변이·상태 전이 고급 품질 스위트 |
| [`tests/test_formal.py`](../../tests/test_formal.py) | 정형 검증 보조 모듈 테스트 |
| [`ruff.toml`](../../ruff.toml) | Ruff 린터 설정 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| Python unittest & Ruff | [링크](https://docs.python.org/3/library/unittest.html) | 표준 라이브러리 테스트 스위트와 정적 린트 병행 |

---

## GitHub Actions (macOS-15 ARM64/Intel E2E & Hardcoded-Path Lint) (`macos-15 & macos-15-intel · ubuntu-latest`)

- **분류**: 실기기 종단 통합 검증
- **역할**: 실제 macOS arm64·Intel 러너에서 전체 설치→shim 검증→제거 사이클과 하드코딩 경로 린트를 자동 실행
- **공식 문서 루트**: [https://docs.github.com/en/actions](https://docs.github.com/en/actions)
- **오픈소스 · 표준 저장소**: [https://github.com/actions/checkout](https://github.com/actions/checkout) (`v4.2.2`)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`.github/workflows/e2e-verify.yml`](../../.github/workflows/e2e-verify.yml) | hardcoded-paths 린트 및 macOS-15 arm64/Intel 전체 설치·제거 E2E |
| [`docs/hardcoded-paths-patterns.md`](../../docs/hardcoded-paths-patterns.md) | 경로 하드코딩 회귀 5건 감사 기록 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| GitHub-Hosted macOS Runners | [링크](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) | 클린 임시 macOS 가상 머신에서 실제 Homebrew·asdf 설치 사이클 실증 |

---

## docsync v2 & source-header (`docsync v2 · source-header`)

- **분류**: 문서 일관성 · 4절 주석 정적 린트
- **역할**: cli_engine 문서 매트릭스(max_readme_lines=210) 및 소스·문서 4절 주석 정합성 검증
- **공식 문서 루트**: [https://github.com/coralstay/docsync](https://github.com/coralstay/docsync)
- **오픈소스 · 표준 저장소**: [https://github.com/coralstay/docsync](https://github.com/coralstay/docsync) (`72af3e40225236dafcda09ea668db8650ca8585f`)

### 1. 우리 코드 적용 지점

| 경로 | 적용 내용 |
| :--- | :--- |
| [`.docsync.json`](../../.docsync.json) | cli_engine 문서 매트릭스 및 포맷 검증 설정 |
| [`.source-header.json`](../../.source-header.json) | 4절 주석 헤더 검사 설정 |

### 2. 공식 문서 세부 절 · 동작 원리

| 주제 | 공식 문서 | 동작 원리 |
| :--- | :--- | :--- |
| docsync v2 Documentation Matrix | [링크](https://github.com/coralstay/docsync) | 아키텍처·가이드·보안·검증 리포트 연결 무결성 유지 |

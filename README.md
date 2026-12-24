# dev-toolchain

- **소개**: macOS 환경에서 단일 `.tool-versions` 규격으로 언어 런타임(`asdf`), 오픈소스 도구(`@oss`), `~/githubs` 저장소 배치·심볼릭 링크·도구 설치·런타임 드리프트를 통합 관리하는 명령줄 도구입니다.
- **실측 · 특징**: 글로벌 `.tool-versions` 단일 정본(언어·동반 도구 8종, 오픈소스 46종)과 `workspace/*.tsv`(저장소 39개, 심볼릭 링크 122개, 도구 65개)를 관리하며, POSIX sh 원격 진입점과 표준 라이브러리 전용 Python 3.9+ 제어 엔진으로 동작합니다. macOS 전용 개인 도구체인으로 Linux·Windows는 미지원입니다.
- **설치 · CLI**: 원격 `curl | sh` 부트스트랩 또는 `~/githubs/bin/dev-toolchain` (`status` · `current` · `project` · `sync` · `workspace` · `runtime` · `pr`) 및 `dev-toolchain-uninstall` · 전체 명령 계약은 [상세 가이드](docs/GUIDE.md) 참고
- **설계 · 운영 문서**: [아키텍처](docs/architecture.md) · [명령줄 계약 · 가이드](docs/GUIDE.md) · [보안 · 신뢰 경계](docs/download-points-inventory.md) · [지속적 통합 검증 워크플로](.github/workflows/e2e-verify.yml) · [전체 문서](docs/) · [기술 스택 8종 추적 허브](docs/tech-stack/README.md)
- **실측 · 근거**: [실측 리포트](docs/docsync/VERIFICATION.md) · [다운로드 무결성 조사](docs/download-integrity-techniques.md) · [백로그 · 의사결정](backlog/readme.md)

---

## 1. 핵심 구조

```mermaid
flowchart LR
    SSOT1[".tool-versions (글로벌·로컬)"] --> Entry["install.sh / uninstall.sh"]
    SSOT2["workspace/*.tsv (저장소·링크·도구)"] --> Entry
    Entry --> Boot["scripts/install · uninstall (POSIX sh)"]
    Entry --> Oss["scripts/oss_sync.sh (@oss 번들·워크트리)"]
    Entry --> Ws["scripts/workspace.py · toolchain/ (배치·감사)"]
    Entry --> Rt["scripts/runtime/ (매트릭스·검증·패치)"]
```

| 계층 | 구성 요소 | 책임 및 입출력 |
| :--- | :--- | :--- |
| **진입점 · 부트스트랩** | `install.sh`, `uninstall.sh`, `scripts/install/`, `scripts/uninstall/` | 고정 커밋 SHA self-clone, Homebrew 체크섬 검증 부트스트랩, `asdf` 런타임 8종 설치 및 설치 시점 스냅샷(`prior-state`) 기반 안전 제거 |
| **통합 버전 · `@oss` 동기화** | `.tool-versions`, `scripts/oss_sync.sh` | 글로벌 단일 정본과 프로젝트 로컬 `.tool-versions` 2계층 파싱, `opensource/in-use/<이름>` 번들·워크트리·`.opensource/` 심볼릭 링크 생성 |
| **워크스페이스 · 도구 감사** | `scripts/workspace.py`, `scripts/toolchain/`, `workspace/*.tsv` | 저장소 배치(`repos.tsv`)·심볼릭 링크(`links.tsv`)·실행 도구(`tools.tsv`)·제외 목록(`tools-ignore.tsv`) 대조·복원·담당 조회 및 역방향 감사 |
| **전 저장소 런타임 제어** | `scripts/runtime/` | `workspace/repos.tsv` 기준 `matrix` · `inspect` · `check` · `patch` 실행, `PATH` 섀도잉·실제 실행 검증 및 담당자 경계(`decision-25`) 준수 패치 |

---

## 2. 저장소 구조

```text
dev-toolchain/
├── install.sh                 # dev-toolchain 진입점 및 원격 핀 고정 self-clone
├── uninstall.sh               # dev-toolchain-uninstall 진입점 및 안전 제거 위임
├── .tool-versions             # 글로벌 언어 런타임 8종 + @oss 46종 단일 정본
├── workspace/                 # repos.tsv · links.tsv · tools.tsv · tools-ignore.tsv
├── scripts/
│   ├── install/               # 00~07 단계별 설치 phase 스크립트 및 main.sh
│   ├── uninstall/             # 01~06 단계별 제거 phase 스크립트 및 main.sh
│   ├── lib.sh, lib/           # 버전 조회·캐시·잠금·타임아웃·rc 처리 공유 라이브러리
│   ├── lint/                  # 하드코딩 경로·환경 변수 정적 검사 스크립트
│   ├── oss_sync.sh            # status · current · project · sync 구현
│   ├── workspace.py           # workspace 하위 명령 진입점 (표준 라이브러리 전용)
│   ├── toolchain/             # workspace 배치·도구 설치·역방향 감사 도메인 패키지
│   └── runtime/               # runtime matrix · inspect · check · patch 패키지
├── spec/                      # shellspec 셸 테스트 스위트 (18개 파일)
├── tests/                     # pytest / unittest Python 테스트 스위트 (14개 파일)
├── docs/                      # 설계·보안·조사·감사 문서 및 docsync 실측 산출물
├── backlog/                   # 로컬 전용 Backlog.md 태스크·의사결정·마일스톤 기록
└── .github/workflows/         # 실기기 macOS(arm64 · Intel) 종단 간 검증 워크플로
```

---

## 3. 빠른 시작

```zsh
# 원격 한 줄 부트스트랩 (Homebrew · asdf · 언어 런타임)
curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 \
  https://raw.githubusercontent.com/coralstay/dev-toolchain/main/install.sh | sh

# 로컬 드라이런 미리보기 및 현황·워크스페이스·런타임 점검
./install.sh --dry-run --all --yes
dev-toolchain status
dev-toolchain workspace status && dev-toolchain workspace tools audit
dev-toolchain runtime check --runtime python --verify-exec
```

| 대표 명령 | 용도 |
| :--- | :--- |
| `dev-toolchain [--all] [--yes] [--dry-run] [--local[=DIR]]` | 언어 런타임 대화형 또는 비대화형 설치 및 전역/로컬 버전 고정 |
| `dev-toolchain status \| current \| project <이름> \| sync` | `.tool-versions` 현황 조회 및 `opensource/in-use` 번들·심볼릭 링크 동기화 |
| `dev-toolchain workspace status \| link \| bootstrap \| capture \| owner` | `~/githubs` 저장소 배치·심볼릭 링크·담당자 단일 정본 검증 및 복원 |
| `dev-toolchain workspace tools status \| install \| capture \| audit` | `~/githubs/bin` 명령 설치 및 전 저장소 명령줄 후보 역방향 감사 |
| `dev-toolchain runtime matrix \| inspect \| check \| patch` | 전 저장소 `asdf` 런타임 매트릭스 조회, 실행 검증 및 담당자 경계 준수 패치 |
| `dev-toolchain pr list \| merge [--dry-run \| --apply]` | `repos.tsv` 담당 저장소 전체의 원격 Pull Request 조회 및 스쿼시·`--auto` 일괄 병합 |
| `dev-toolchain formal status \| install [--dry-run \| --apply]` | 도메인 리팩토링용 선택 정형·속성 검증 도구(`workspace/formal-tools.tsv`) 설치 현황 조회 및 누락 도구 선택 설치 |
| `dev-toolchain-uninstall [--dry-run] [--yes]` | 설치 시점 스냅샷 기준으로 본 도구가 설치한 런타임·플러그인·설정 안전 제거 |

대화형 설치 화면, `.tool-versions`·`workspace/*.tsv` 전체 명세, 새 Mac 6단계 구축 및 기여·검증 절차는 [docs/GUIDE.md](docs/GUIDE.md)에 수록되어 있습니다.

---

## 4. 문서 지도

| 문서 | 분류 | 역할 |
| :--- | :--- | :--- |
| [docs/GUIDE.md](docs/GUIDE.md) | 명령줄 계약 · 가이드 | 전체 명령어·옵션·종료 코드, `.tool-versions`·`workspace/*.tsv` 규격, 설치/제거 및 기여 절차 정본 |
| [docs/architecture.md](docs/architecture.md) | 아키텍처 | `install.sh` · `uninstall.sh` 단계별 흐름과 `prior-state` 안전장치 게이트 다이어그램 |
| [docs/download-points-inventory.md](docs/download-points-inventory.md) | 보안 · 신뢰 경계 | 저장소 내 원격 다운로드·설치·shim 검증 지점 9곳 전수 매핑 및 통제 경계 |
| [.github/workflows/e2e-verify.yml](.github/workflows/e2e-verify.yml) | 지속적 통합 검증 | 하드코딩 린트 및 GitHub 호스팅 macOS(`arm64` · `Intel`) 실기기 설치·제거 종단 간 워크플로 |
| [docs/docsync/VERIFICATION.md](docs/docsync/VERIFICATION.md) | 실측 리포트 | `docsync` 기계 실측 검증 및 문서일치 리포트 |
| [docs/](docs/) | 문서 색인 | 프로덕트 설계·보안·감사·조사 문서 전체 디렉터리 |
| [docs/download-integrity-techniques.md](docs/download-integrity-techniques.md) | 보안 조사 | 셸 설치 스크립트용 다운로드 무결성·진위 검증 기법 10종 적용성 평가 |
| [docs/hardcoded-paths-patterns.md](docs/hardcoded-paths-patterns.md) | 품질 감사 | 경로·환경 변수 하드코딩 회귀 5건 분석 및 정적 린트 대상 패턴 |
| [docs/sed-portability-audit.md](docs/sed-portability-audit.md) | 품질 감사 | 저장소 내 `sed` 호출 지점의 BSD/GNU 이식성 전수 감사 |
| [docs/posix-sh-vs-bash-research.md](docs/posix-sh-vs-bash-research.md) | 설계 조사 | POSIX sh 유지 결정(`decision-19`) 및 SonarCloud `S7688` 조사 원자료 |
| [docs/shell-style-guide.md](docs/shell-style-guide.md) | 스타일 규격 | Google Shell Style Guide 기반 POSIX sh 스타일 규칙 (CC BY 3.0 2차 저작물) |
| [backlog/readme.md](backlog/readme.md) | 작업 이력 | 로컬 전용 `Backlog.md` 태스크·의사결정·마일스톤 구조 안내 |
| [docs/tech-stack/README.md](docs/tech-stack/README.md) | 기술 스택 추적 허브 | 8종 기술 스택·공식 문서·표준/오픈소스 추적 지도 |

---

## 5. 적용 경계 및 라이선스

- **지원 환경 및 범위**: macOS 전용 개인 도구체인이며 Linux·Windows(WSL 포함)는 지원하지 않습니다. 기본 설치 언어는 Node.js·Java·Python·Rust·Go 5종과 동반 도구 `pnpm`·`gradle`·`uv` 3종으로 고정됩니다.
- **책임 분리 (결합 `0`)**: 사람·에이전트 GitHub 인증과 커밋 서명 키 관리는 독립 모듈 [`enclave-ssh-queue`](https://github.com/coralstay/enclave-ssh-queue)에 분리되어 있으며, 본 저장소는 런타임·`@oss`·`~/githubs/bin`과 저장소 배치만 관리합니다.
- **신뢰 및 검증 한계**: GitHub 계정·저장소 탈취, Homebrew bottle 및 `asdf` 플러그인 내부 검증, 경쟁 도구체인(MacPorts·`mise`) 자동 감지는 범위 밖입니다. 로컬 `shellspec` 스위트는 모킹·드라이런 기반이며 실기기 설치 검증은 [.github/workflows/e2e-verify.yml](.github/workflows/e2e-verify.yml)이 담당합니다. 세부 항목은 [상세 가이드](docs/GUIDE.md)를 참고하십시오.
- **라이선스**: [GNU AGPL-3.0-only](LICENSE) — 2026-10-31 저작권자 단독 결정으로 MIT에서 변경했으며, 변경 전 커밋까지의 사본은 MIT 라이선스를 유지합니다. [docs/shell-style-guide.md](docs/shell-style-guide.md)는 Google Shell Style Guide 2차 저작물로 CC BY 3.0을 따릅니다.

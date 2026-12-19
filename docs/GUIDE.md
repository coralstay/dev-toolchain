---
title: guide
description: dev-toolchain 명령줄 계약, 통합 .tool-versions 명세, 워크스페이스 관리, 설치·제거 절차 및 신뢰 경계 상세 가이드
authors: [coralstay, ai-antigravity]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# dev-toolchain 상세 가이드

<!-- [왜] 루트 README.md를 간결한 요약 규격으로 유지하면서도, 명령줄 계약·옵션·.tool-versions 명세·워크스페이스 절차·신뢰 경계·검증 한계를 무손실로 보존하기 위한 상세 참조 정본이 필요하다. -->
<!-- [동작] dev-toolchain과 dev-toolchain-uninstall의 전체 하위 명령어·종료 코드·.tool-versions 2계층 규격·workspace/*.tsv 계약·대화형 설치/제거 흐름·신뢰 경계·로컬 검증 절차를 기술한다. -->
<!-- [확인] ~/githubs/bin/docsync check --strict . 및 ~/githubs/bin/source-header lint --strict docs/GUIDE.md 실행으로 포맷·상대 링크·헤더 준수를 검증한다. -->
<!-- [한계] macOS 전용 개인 도구체인 기준이며 Linux·Windows 환경 및 경쟁 도구체인(MacPorts·mise) 자동 감지는 지원 범위 밖이다. -->

> 주의: macOS 전용 개인 도구체인입니다. Linux·Windows(WSL 포함) 지원 계획이 없으며, 개인 Mac 워크플로우에 맞춰 제작되었으므로 다른 환경에서의 동작이나 범용 사용 사례를 보장하지 않습니다.

---

## 1. 배경 및 설계 특징

새 Mac을 세팅할 때마다 Homebrew·asdf 설치, 플러그인 추가, `.zshrc` 구성, 그리고 언어마다 결합되는 오픈소스 도구(`ruff`, `shellspec`, `bats`, `googletest`, `terraform`, `trivy`, `yq` 등) 버전 정합을 반복하는 작업을 자동화하기 위해 제작되었습니다.

- **Homebrew 자동 부트스트랩**: Homebrew가 없으면 공식 설치 스크립트로 자동 설치합니다(관리자 `sudo` 비밀번호는 직접 입력 필요).
- **대화형 선택 설치**: 언어별로 설치 여부와 버전을 확인하고 선택적으로 설치합니다.
- **언어 + 오픈소스(`@oss`) 단일 파일 통합**: `.tool-versions` 파일 하나에 언어 런타임 버전과 오픈소스 브랜치·태그 종속성을 함께 선언합니다.
- **글로벌 단일 정본(Single Source of Truth) + 프로젝트별 로컬 오버라이드**: 전역 기본값(`dev-tools/dev-toolchain/.tool-versions`)과 프로젝트별 로컬(`.tool-versions`) 2계층으로 관리합니다.
- **안전한 제거**: 설치 시점 스냅샷을 기준으로 본 도구가 설치한 항목만 되돌리며, 셸 설정 파일 수정 전 백업 사본을 함께 보존합니다.
- **POSIX sh 호환 진입점**: macOS 기본 셸(`/bin/sh`)에서 bash 특수 문법 없이 그대로 동작합니다.

---

## 2. 명령줄 인터페이스(Command-Line Interface) 계약 및 사용법

`~/githubs/bin/dev-toolchain` 심볼릭 링크를 통해 어느 디렉터리에서든 바로 실행할 수 있습니다.

### 2.1 공통 옵션 · 환경 변수 · 종료 코드

| 항목 | 규격 |
| :--- | :--- |
| **버전 조회** | `dev-toolchain -V` 또는 `--version` (`dev-toolchain 1.0.0` 한 줄 출력 후 종료 코드 0) |
| **도움말** | `dev-toolchain -h` 또는 `--help` (원격 클론 전 즉시 출력 후 종료 코드 0) |
| **구조화 출력** | 지원 하위 명령어(`workspace`, `runtime`)에서 `--format text\|json` 또는 `--json`(RFC 8259 JSON 파이프 봉투 단축) 지원 |
| **미리보기** | `--dry-run` 또는 `DRY_RUN=true` 지정 시 실제 변경 없이 예정 동작만 출력 |
| **색상 비활성화** | `NO_COLOR` 환경 변수가 비어 있지 않으면 ANSI 제어 문자를 출력하지 않음 |
| **종료 코드 `0`** | 정상 완료 또는 모든 검증 통과 |
| **종료 코드 `1`** | 드리프트 검출 · 검증 실패 · 실행 오류 |
| **종료 코드 `2`** | 알 수 없는 옵션 또는 인자 문법 오류 · 매니페스트/권한 오류 |

### 2.2 오픈소스(`@oss`) · 언어(`.tool-versions`) · 워크스페이스 · 런타임 조회 및 동기화

```zsh
# 글로벌 단일 정본(언어 8종 + 오픈소스 46종) 및 모든 프로젝트의 로컬 .tool-versions 현황 출력
dev-toolchain status

# 현재 작업 디렉터리($PWD)에 적용된 로컬 .tool-versions 규칙 확인
dev-toolchain current

# 특정 프로젝트(이름 부분 일치)의 로컬 언어·오픈소스 종속성 조회
dev-toolchain project handcrafted-cpp
dev-toolchain project react-next

# 글로벌 .tool-versions의 @oss 카탈로그 기준으로 ~/githubs/opensource/in-use 동기화
dev-toolchain sync

# ~/githubs 저장소 배치·심볼릭 링크를 workspace/*.tsv 목록과 비교 (어긋나면 종료 코드 1)
dev-toolchain workspace status

# 목록 기준으로 없는 링크 만들기 / 없는 저장소 clone 후 링크까지 (--dry-run으로 미리보기)
dev-toolchain workspace link --dry-run
dev-toolchain workspace bootstrap

# 지금 머신 상태를 목록 파일로 다시 기록
dev-toolchain workspace capture

# 특정 경로의 담당 에이전트 조회 (claude · antigravity · null, 미등록 시 unknown · 종료 코드 1)
dev-toolchain workspace owner dev-tools/dev-toolchain

# 전 저장소·@oss의 명령줄 후보를 역방향 감사 (bin/ 등록 누락 · 낡은 제외 · bin/README 일치 검사)
dev-toolchain workspace tools audit

# 전체 저장소 × asdf 런타임 매트릭스 조회 (workspace/repos.tsv 단일 정본 기준)
dev-toolchain runtime matrix
dev-toolchain runtime matrix --format markdown
dev-toolchain runtime matrix --json

# 특정 저장소 1곳의 런타임 상속 경로·감지 파일 상세 진단
dev-toolchain runtime inspect freeride/databases

# 런타임 핀 누락·전역 단일 정본 불일치 + 실제 실행 환경(asdf current·PATH 섀도잉·.venv) 게이트 검사
dev-toolchain runtime check --runtime python --verify-exec

# 패치 버전 지정 (기본 dry-run 미리보기; 실제 수정은 --apply, # @oss·# @runtime-ignore 보존 + decision-25 경계)
dev-toolchain runtime patch python 3.14.11
dev-toolchain runtime patch python 3.14.11 --apply --actor antigravity
dev-toolchain runtime patch python 3.14.x --update-global --apply
dev-toolchain runtime patch java temurin-25.0.x --only agent-orchestrator

# 전체 명령어 및 옵션 도움말 출력
dev-toolchain --help
```

### 2.3 언어 런타임(`asdf`) 부트스트랩 및 설치 · 제거

```zsh
# 대화형 언어·버전 선택 설치기 실행
dev-toolchain

# 선택 화면 없이 기본 언어·버전 전체 자동 설치
dev-toolchain --all --yes

# 실제 변경 없이 실행 계획만 미리보기 (Dry-run)
dev-toolchain --dry-run --all --yes

# 전역(~/.tool-versions) 대신 특정 프로젝트 폴더에만 버전 고정
dev-toolchain --local=/path/to/project

# dev-toolchain이 설치한 런타임·플러그인·셸 설정 제거
dev-toolchain-uninstall
dev-toolchain-uninstall --dry-run --yes
```

---

## 3. 글로벌 / 로컬 `.tool-versions` 통합 명세 규격

`asdf`는 `#`으로 시작하는 줄을 주석으로 무시하므로, 표준 `.tool-versions` 파일 안에 `# @oss` 지시자를 함께 적어 언어와 오픈소스 종속성을 단일 파일로 관리합니다.

### 3.1 1계층: 글로벌 단일 정본 (`~/githubs/dev-tools/dev-toolchain/.tool-versions` == `~/.tool-versions`)

```text
# [1] Global Language Runtimes (asdf)
nodejs lts
pnpm 10.33.0
java temurin-25.0.2+10.0.LTS
gradle 9.4.1
python 3.14.11
uv 0.12.9
rust 1.94.0
golang 1.26.1

# [2] Global Coupled Open-Source Tooling (# @oss <소속언어> <저장소> <기본태그/브랜치> <원본URL>)
# @oss core    Backlog.md   v1.55.3     https://github.com/MrLesk/Backlog.md.git
# @oss core    fzf          v0.74.5     https://github.com/junegunn/fzf.git
# @oss core    yq           v4.54.1     https://github.com/mikefarah/yq.git
# @oss sh      shellspec    0.29.0-dev  https://github.com/shellspec/shellspec.git
# @oss python  ruff         0.16.5      https://github.com/astral-sh/ruff.git
# @oss cpp     googletest   v1.15.2     https://github.com/google/googletest.git
# @oss infra   terraform    v1.16.0     https://github.com/hashicorp/terraform.git
```

### 3.2 2계층: 프로젝트별 로컬 오버라이드 (`<project>/.tool-versions`)

```text
# 예: freeride/doctree/.tool-versions
python 3.14.11
uv 0.12.9
# @oss python  ruff             0.16.5
# @oss python  vulture          v2.16
# @oss core    Backlog.md       v1.55.3
```

### 3.3 오픈소스 버전 컨테이너 + Git Bundle 구조 (`opensource/in-use/<이름>/`)

다른 프로젝트가 오픈소스를 심볼릭 링크로 참조할 때 특정 버전을 가져올 수 있도록 아래 구조로 관리합니다.

```text
opensource/in-use/<오픈소스명>/
├── upstream/               # 원본 upstream git clone (fetch/업데이트 모체)
├── bundles/
│   └── <버전태그>.bundle   # 특정 버전의 git bundle 아카이브 파일
├── <버전태그>/             # git worktree로 풀려 있는 버전 폴더 (심볼릭 링크 타겟)
└── current -> <버전태그>   # 전역 기본 버전 심볼릭 링크
```

`dev-toolchain sync`를 실행하면 다음 두 단계를 수행합니다.

1. 글로벌 및 로컬 `.tool-versions`에 선언된 모든 `<버전태그>`에 대해 `bundles/<버전태그>.bundle`과 `<버전태그>/` 디렉터리를 생성합니다.
2. 각 프로젝트 폴더 안에 `.opensource/<오픈소스명> -> ~/githubs/opensource/in-use/<오픈소스명>/<버전태그>` 심볼릭 링크를 자동 연결합니다.

---

## 4. 워크스페이스 배치 · 심볼릭 링크 · 실행 파일 목록 (`workspace/`)

오픈소스는 `.tool-versions`(`@oss`)가 관리하고, 그 밖의 `~/githubs` 저장소 배치(경로 → 원격 URL · 담당)와 워크스페이스가 기대는 심볼릭 링크(`~/githubs/bin/*`, 워크스페이스 별칭, `~/.local/bin/*` 등)는 `workspace/` 아래 탭 구분 파일(`TSV`)이 단일 정본입니다. 새 Mac에서는 `dev-toolchain workspace bootstrap` 한 번으로 저장소와 링크를 복원합니다.

```text
# workspace/repos.tsv — <경로><TAB><원격 URL>[<TAB><담당>]   (경로는 githubs 루트 기준, 경로순 정렬)
dev-tools/dev-toolchain     git@github.com:coralstay/dev-toolchain.git

# workspace/links.tsv — <범위><TAB><링크><TAB><대상>   ((범위, 링크) 순 정렬)
githubs   bin/dev-toolchain   ../dev-tools/dev-toolchain/install.sh
home      .tool-versions      ~/githubs/dev-tools/dev-toolchain/.tool-versions
```

- 범위 `githubs`의 링크는 `~/githubs` 루트 기준, `home`은 `$HOME` 기준 상대 경로입니다. 대상은 `readlink` 값 그대로 적되, `$HOME`으로 시작하는 절대 경로는 `~`로 치환해 목록에 사용자 홈 절대 경로(`/Users/<이름>`)가 남지 않게 합니다.
- `capture` 탐색 범위: 저장소는 깊이 1~3의 실제 디렉터리 중 원격이 `coralstay` 소유인 것(`opensource/`와 심볼릭 링크 너머는 제외), 링크는 `~/githubs` 루트 깊이 1·2(`bin/*` 포함)와 `~`, `~/.local/bin`, `~/.oh-my-zsh/custom/plugins` 바로 아래 링크 중 `~/githubs` 루트 내부를 가리키는 것입니다.

| 명령 | 하는 일 |
| :--- | :--- |
| `workspace status` (기본) | 저장소 `OK`/`MISSING`/`WRONG-REMOTE`, 링크 `OK`/`MISSING`/`WRONG-TARGET`/`NOT-A-LINK`/`DANGLING`, 목록 밖 `UNTRACKED`를 출력. 하나라도 어긋나면 종료 코드 1 |
| `workspace link [--force]` | 없는 링크만 생성(멱등). 실제 파일·디렉터리는 덮어쓰지 않고, 대상이 다른 링크는 `--force`일 때만 변경 |
| `workspace bootstrap` | 없는 저장소만 `git clone`(타임아웃 `WORKSPACE_GIT_TIMEOUT`, 기본 300초)한 뒤 `link`. 이미 있는 저장소는 pull·reset·remote 변경 없이 보존 |
| `workspace capture` | 현재 머신 상태를 훑어 두 목록 파일을 다시 기록. 동일 상태에서 두 번 실행하면 바이트 단위까지 동일 |
| `workspace owner <경로>` | `workspace/repos.tsv` 담당 열 기준으로 대상 저장소 담당 에이전트(`claude`·`antigravity`·`null`) 출력, 미등록 경로는 `unknown` 및 종료 코드 1 |

모든 `workspace` 명령은 `--dry-run`(또는 `DRY_RUN=true`)을 받으면 수행 예정 작업만 `  + ` 줄로 출력하고 아무것도 변경하지 않습니다. `scripts/workspace.py`는 Python 표준 라이브러리만 사용하므로 asdf 설치 전 macOS 시스템 `python3`(3.9)에서도 동작합니다.

### 4.1 실행 파일 설치 목록 (`workspace/tools.tsv`)

`~/githubs/bin/*` 명령은 진입점이며 실체는 Homebrew·uv·opensource·내부 저장소에 있습니다. 각 명령의 공급자와 선행 도구를 `workspace/tools.tsv`가 단일 정본으로 선언합니다(업스트림 소스 빌드는 수행하지 않습니다).

```text
# workspace/tools.tsv — <명령><TAB><공급자><TAB><패키지>[<TAB><비고>]
homebrew            prereq   dev-toolchain           check: which brew
gh                  brew     gh
tflint              cask     tflint
vulture             uv-tool  vulture
backlog             oss      Backlog.md
agent-orchestrator  repo     coralstay-software-factory/components/agent-orchestrator   build: ./gradlew installDist
jq                  system   /usr/bin/jq
```

> **SSH · 서명 키 관리 분리 (결합 `0`)**: 사람·기계(AI) GitHub 인증과 커밋 서명 키 관리는 `dev-toolchain` 범위에서 분리되어 독립 모듈인 [`enclave-ssh-queue`](https://github.com/coralstay/enclave-ssh-queue)(`enclave-ssh-queue identity`, [`coralstay/homebrew-tap`](https://github.com/coralstay/homebrew-tap) 배포)가 전담합니다. `dev-toolchain`은 언어 런타임·`@oss`·`~/githubs/bin`과 저장소 배치만 관리합니다.

| 명령 | 하는 일 |
| :--- | :--- |
| `workspace tools status` (기본) | 행마다 `OK`/`MISSING`/`WRONG-PROVIDER`, `links.tsv`의 `bin/*`과 명령 집합 대조. 하나라도 어긋나면 종료 코드 1 |
| `workspace tools install [--dry-run]` | 빠진 항목만 설치: 선행 도구 확인 → `brew install` → `brew install --cask` → `uv tool install` → `dev-toolchain sync` → 저장소 빌드 → `workspace link`. 업그레이드·삭제는 수행하지 않음. Xcode CLT·Homebrew가 없으면 안내 후 중단 |
| `workspace tools capture` | `~/githubs/bin/*`의 실체 기준으로 명령 행을 다시 기록. 선행 도구(`prereq`) 행은 보존 |
| `workspace tools audit` | 전 저장소·`@oss`의 명령줄 후보를 역방향 감사해 미등록 후보, `workspace/tools-ignore.tsv` 낡은 제외 항목, `bin/README.md` 불일치, OS 경로 섀도잉 검사 |

### 4.2 새 Mac 초기 구축 절차

1. `xcode-select --install` — Xcode Command Line Tools(`git`·`python3`)
2. 아래 원격 설치 명령 한 줄 실행 — Homebrew·asdf·언어 런타임 설치
3. `dev-toolchain workspace bootstrap` — 저장소 클론과 심볼릭 링크 생성
4. `dev-toolchain sync` — `opensource/in-use` 버전 폴더 및 `.opensource/` 링크 동기화
5. `dev-toolchain workspace tools install` — brew·cask·uv tool·저장소 빌드·링크 설치
6. `dev-toolchain workspace status && dev-toolchain workspace tools status` — 두 명령 모두 종료 코드 0 확인

---

## 5. 대화형 설치 · 제거 절차 및 옵션 플래그

### 5.1 원격 및 로컬 실행

```zsh
curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 \
  https://raw.githubusercontent.com/coralstay/dev-toolchain/main/install.sh | sh
```

로컬에 이미 클론한 경우:

```zsh
git clone https://github.com/coralstay/dev-toolchain.git && cd dev-toolchain
./install.sh
```

언어별 설치 여부(`↑`/`↓`로 이동하고 `Enter`로 확정, 숫자 키 직접 선택 가능)와 버전을 확인한 뒤 마지막 확인을 거쳐 설치를 시작합니다. 각 질문에 답하면 한 줄로 접혀 다음 질문으로 넘어갑니다.

```text
== Select languages to install ==

✔ Install nodejs (node)? Yes
✔ Version: lts (default)
✔ Also install pnpm (companion to nodejs)? Yes
✔ Version: 10.33.0 (default)

✔ Install java (java)? No
...
== Install list ==
  nodejs  lts
  pnpm    10.33.0
  python  3.14.11
  rust    1.94.0
  golang  1.26.1

✔ Pin these versions: Globally
✔ Install? Yes
```

- 마지막 프롬프트는 이번에 설치한 버전을 전역(`~/.tool-versions`)에 고정할지, 현재 디렉터리에만 로컬로 고정할지 선택합니다(`asdf` 표준 메커니즘).
- 동반 도구(`pnpm`/`gradle`/`uv`) 질문은 해당 부모 언어(`nodejs`/`java`/`python`) 설치를 수락했을 때만 표시됩니다. 위 예시에서 `java`를 거절하면 `gradle` 질문은 표시되지 않습니다.

### 5.2 설치 · 제거 옵션 플래그

`curl | sh -s -- <옵션>` 형태로 여러 플래그를 조합해 전달할 수 있습니다(예: `curl ... | sh -s -- --all --yes --dry-run`). 터미널(`tty`)이 없는 비대화형 환경(지속적 통합 러너 등)에서는 자동으로 `--all`처럼 동작해 입력 대기로 멈추지 않습니다.

| 플래그 | 대상 | 동작 |
| :--- | :--- | :--- |
| `--all` | install | 언어 선택 화면 없이 `.tool-versions` 정의 항목 전체 선택 |
| `--yes` | install / uninstall | 마지막 확인 프롬프트 생략 (비대화형 제거 시 필수) |
| `--dry-run` | install / uninstall | 실제 변경 없이 실행 계획만 출력 |
| `--local` / `--local=<dir>` | install | 전역 대신 현재(또는 지정한) 디렉터리에만 버전 고정 |

### 5.3 사전 요구사항

| 필요한 것 | 없으면 |
| :--- | :--- |
| macOS | macOS 전용 도구 |
| `git` (원격 설치 시) | Xcode Command Line Tools에 기본 포함 |
| Homebrew (자동 설치) | 미설치 시 설치기가 공식 스크립트로 자동 설치(`sudo` 비밀번호 직접 입력 필요) |
| `asdf` (자동 설치) | 미설치 시 `brew install asdf`로 자동 설치 |

### 5.4 설치 · 제거 대상 및 안전 삭제 정책

`.tool-versions`에 정의된 기본 언어·동반 도구 버전이며, 설치 화면에서 개별 선택·버전 변경이 가능합니다. 동반 도구는 부모 언어를 설치할 때만 선택 항목으로 나타납니다.

| 언어 / 동반 도구 | 기본 버전 |
| :--- | :--- |
| Node.js | `lts` |
| Node.js 동반: `pnpm` | `10.33.0` |
| Java (Temurin) | `temurin-25.0.2+10.0.LTS` |
| Java 동반: `gradle` | `9.4.1` |
| Python | `3.14.11` |
| Python 동반: `uv` | `0.12.9` |
| Rust | `1.94.0` |
| Go | `1.26.1` |

Python 컴파일에 필요한 Homebrew 패키지 6개(`openssl`, `readline`, `sqlite3`, `xz`, `zlib`, `tcl-tk`)도 함께 설치됩니다.

이 도구는 위 언어·동반 도구와 빌드 의존 Homebrew 패키지 6개만 관리하며, 사용자가 별도로 설치한 `brew` 패키지나 다른 `asdf` 플러그인은 설치·제거 어느 쪽에서도 건드리지 않습니다. 제거 스크립트는 개별 `asdf` 플러그인, `asdf` 바이너리 자체, `~/.asdf/` 데이터 디렉터리 삭제 여부를 모두 **설치 시점 스냅샷(`$HOME/.langtoolchain-prior-asdf-state`)** 기준으로 판단합니다. 설치 시점에 이미 있었거나 판단 근거(스냅샷)가 없으면 삭제를 건너뛰고 경고만 남깁니다. 제거 phase 전체가 오류 없이 끝나면 설치 시점 스냅샷도 함께 정리해 다음 설치가 새 기준선을 잡도록 합니다.

> **동작 변경 안내 (m-13)**: 스냅샷 도입 이전 버전으로 설치한 환경에서 업그레이드만 한 경우 설치 시점 스냅샷이 존재하지 않으므로, 안전 기본값("모르면 지우지 않는다")에 따라 `asdf` 플러그인 개별 삭제와 `~/.asdf/` 전체 삭제를 건너뜁니다. 본 도구가 설치한 런타임까지 완전히 삭제하려면 제거 실행 후 화면 안내에 따라 `rm -rf ~/.asdf`를 직접 실행하십시오.

```zsh
curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 \
  https://raw.githubusercontent.com/coralstay/dev-toolchain/main/uninstall.sh | sh
```

실행 전 확인 프롬프트를 한 번 물으며(`--yes`로 생략 가능), `--dry-run`을 동일하게 지원합니다. 설치·제거 완료 후에는 `exec $SHELL`로 새 셸 세션을 열어 `PATH`와 해시 캐시를 갱신하십시오.

---

## 6. 아키텍처 · 저장소 구성 및 백로그 안내

`install.sh`와 `uninstall.sh`의 단계별 실행 흐름 및 `prior-state` 안전장치가 개입하는 정확한 분기점은 [아키텍처 개요](architecture.md)의 Mermaid 다이어그램에 정리되어 있습니다.

| 경로 | 역할 |
| :--- | :--- |
| `install.sh` / `uninstall.sh` | `dev-toolchain` · `dev-toolchain-uninstall` 명령줄 및 `curl \| sh` 진입점 |
| `.tool-versions` | 글로벌 언어 런타임(`asdf`) 8종 + 오픈소스 카탈로그(`# @oss`) 46종 단일 정본 |
| `scripts/oss_sync.sh` | 글로벌/로컬 `.tool-versions` 파싱 및 `opensource/in-use` 조회·동기화(`status`/`current`/`project`/`sync`) |
| `scripts/workspace.py` · `scripts/toolchain/` | `~/githubs` 저장소 배치·심볼릭 링크·도구 설치·역방향 감사(표준 라이브러리 전용) |
| `scripts/runtime/` | 전 저장소 `asdf` 런타임 매트릭스·진단·검증·패치(`runtime matrix`/`inspect`/`check`/`patch`) |
| `workspace/` | `repos.tsv` · `links.tsv` · `tools.tsv` · `tools-ignore.tsv` 단일 정본 목록 |
| `scripts/install/` · `scripts/uninstall/` | 번호가 매겨진 phase 스크립트(`00`, `01`, `02`, ...) 및 각 `main.sh` |
| `scripts/lib.sh` · `scripts/lib/` | 설치·제거 공유 함수 라이브러리(버전 조회·캐시·잠금·타임아웃·환경 rc 처리) |
| `scripts/lint/` | 저장소 자체 정적 검사 스크립트(`check-hardcoded-paths.sh` 등) |
| `spec/` | `shellspec` 셸 테스트 스위트 |
| `tests/` | `pytest` / `unittest` Python 테스트 스위트 (`uvx --with pytest pytest -q -p no:cacheprovider tests`) |
| `docs/` | 프로덕트 설계·보안·조사·감사 문서 및 `docsync` 검증 산출물 |
| `backlog/` | `Backlog.md` 로컬 태스크·의사결정·마일스톤 기록 ([backlog/readme.md](../backlog/readme.md)) |

이 저장소의 `backlog/config.yml`은 `filesystem_only: true`, `remote_operations: false`로 설정되어 원격 동기화 없이 로컬 git 저장소 안에서만 동작합니다. 의사결정과 태스크 상세 이력은 `backlog decision list`와 `backlog task view <ID>`로 조회합니다.

---

## 7. 알려진 한계 및 신뢰 경계

### 7.1 범위상 한계

- **macOS 전용**: Linux와 Windows는 지원하지 않습니다.
- **언어 5개 고정**: Node.js·Java·Python·Rust·Go 외 언어를 추가하려면 코드를 직접 수정해야 합니다. 순수 `asdf`처럼 임의 플러그인을 자유롭게 추가하는 기능은 제공하지 않습니다.
- **동반 도구 3종 제한**: `pnpm`(Node.js), `gradle`(Java), `uv`(Python, `poetry` 대신 채택 — `decision-5`)만 동반 도구로 제안합니다. Rust·Go는 `cargo`와 내장 모듈 체계가 있어 동반 도구 개념을 두지 않습니다. 언어당 동반 도구는 1개만 제안하므로 `poetry` 등을 사용하려면 직접 입력 경로로 고정하거나 저장소 밖에서 별도 관리해야 합니다.
- **부가 기능 유지 결정**: 전역·로컬 버전 고정과 대화형 선택기는 컴파일러 설치 범위를 넘는 `asdf` 래핑 기능이지만, 검토를 거쳐 유지하기로 결정했습니다.
- **경쟁 도구체인 미감지**: Homebrew·`asdf` 외 도구체인은 지원 대상이 아닙니다. MacPorts(`/opt/local`)는 경로가 겹치지 않으나 동일 이름 바이너리는 셸 설정 파일에서 나중에 로드되는 쪽이 우선합니다. `mise`처럼 `.tool-versions`를 직접 읽고 자체 `PATH` 훅을 활성화하는 도구는 나중에 로드될 경우 `asdf` shim을 조용히 가릴 수 있으며, 자동 감지·경고 로직은 아직 없습니다.
- **동적 기본값과 asdf 플러그인 지원 시차**: 언어 공식 메타데이터 소스(예: CPython 태그)에서 기본값을 조회하므로(`m-12`), `asdf` 플러그인이 해당 버전을 아직 지원하지 않으면 `version not installable`로 실패할 수 있습니다(`decision-12`). 실제 설치 가능한 버전 목록 기반 선택 화면(`m-15`) 완료 시 구조적으로 해소됩니다.

### 7.2 다운로드 · 설치 체인 신뢰 경계 (`m-11`)

이 저장소가 직접 무결성을 검증하는 지점과 상위 도구에 신뢰를 위임하거나 통제할 수 없는 지점을 구분합니다. 지점별 상세(파일·줄 번호·검증 수준)는 [다운로드 지점 전수 매핑](download-points-inventory.md), 검증 기법 조사는 [다운로드 무결성 검증 기법](download-integrity-techniques.md)을 참고하십시오.

직접 검증 지점:

| 지점 | 검증 방식 |
| :--- | :--- |
| `install.sh` · `uninstall.sh`의 self-clone | 플로팅 브랜치 대신 고정 커밋 SHA로 핀 고정 — 브랜치가 강제 푸시되어도 고정 커밋만 내려받음 |
| Homebrew 공식 설치 스크립트(`curl \| bash`) | 고정 커밋 핀 + 본 프로젝트가 직접 계산한 SHA-256 체크섬을 내려받은 직후 대조, 불일치 시 실행 거부 |

위임 및 통제 밖 지점:

| 지점 | 위임 대상 및 통제 밖 사유 |
| :--- | :--- |
| `brew install asdf` · `brew install <시스템 의존성 6개>` | Homebrew 자체의 bottle 서명·체크섬 체계에 위임 |
| `asdf plugin add` (`asdf-nodejs` · `asdf-python` 등) | `asdf` 명령줄(0.20.0)이 커밋 고정을 지원하지 않아 미고정 결정(`decision-2`), 매 설치 실행 시 각 플러그인 저장소 최신 HEAD 참조 |
| `asdf install` (실제 언어 런타임 다운로드) | 각 `asdf` 플러그인 내부 다운로드 로직에 위임, 본 저장소가 직접 관여 불가 |

**명시적 범위 밖**: GitHub 저장소 또는 메인테이너 계정 자체의 탈취. 공격자가 저장소나 계정을 장악하면 `install.sh` 내부의 고정 커밋 SHA 자체도 함께 바꿀 수 있어 스크립트 수준 핀으로는 방어할 수 없습니다. 이는 GitHub 계정 보안 통제(브랜치 보호 규칙, 서명 커밋 요구, 2단계 인증)의 영역이며 본 도구의 위협 모델 범위 밖으로 둡니다(`decision-1`).

### 7.3 테스트 검증의 한계

- **로컬 `shellspec` 모킹 한계**: `spec/`의 183개 예제는 개발 머신 오염과 긴 컴파일 시간을 피하기 위해 실제 `brew`·`asdf` 호출을 모킹하거나 `DRY_RUN=true`로 실행합니다. 실제 설치 가능 여부는 GitHub 호스팅 macOS 러너(`arm64` + `Intel`)에서 실행되는 [e2e-verify.yml](../.github/workflows/e2e-verify.yml)이 유일한 실기기 검증 경로입니다(`main` 브랜치에서 `scripts/**`, `install.sh`, `uninstall.sh`, `.tool-versions`, 워크플로 파일 변경 시 push/PR 자동 실행, 그 외에는 `workflow_dispatch` 수동 실행).
- **화살표 키 TUI 터미널 범위**: `stty`/`dd`로 raw 모드를 읽는 `lt_arrow_menu()`는 `expect` 기반 의사 터미널(pty)과 일반 터미널에서 검증했으나, 모든 터미널 에뮬레이터·멀티플렉서(`tmux`/`screen`)·SSH 경유 조합까지 검증하지는 않았습니다. 표준 3바이트 ANSI 이스케이프(`ESC [ A/B`)를 벗어나는 키 시퀀스에서는 다르게 동작할 수 있습니다.
- **`curl | sh` 기본 원격 경로**: `LANGTOOLCHAIN_REPO_URL`·`LANGTOOLCHAIN_BRANCH` 환경 변수 오버라이드 경로(고정 커밋 exact-ref fetch 포함)는 `spec/repo_override_spec.sh`가 로컬 bare 저장소(`file://`)로 검증합니다. 오버라이드 없이 실제 GitHub 원격을 당기는 기본 경로는 로컬 스위트 대상이 아니며, 실환경 `curl | sh` 실행과 [e2e-verify.yml](../.github/workflows/e2e-verify.yml)의 `no-git-curl-pipe` 잡이 검증 경로입니다.

### 7.4 향후 검토 과제

- MacPorts·`mise` 등 경쟁 도구체인 자동 감지 및 경고 로직 추가(현재는 문서화만 수행).
- Linux 지원 검토 시 Homebrew macOS 전용 경로 판단 로직과 셸 rc 파일 목록 재설계 필요.

---

## 8. 기여 및 로컬 검증 절차

- 언어·도구 버전을 변경할 때는 루트 `.tool-versions`의 해당 줄을 수정합니다.
- 각 설치·제거 단계는 `scripts/install/`, `scripts/uninstall/` 아래 번호별 파일로 분리되어 단독 드라이런 검증이 가능합니다:
  ```zsh
  DRY_RUN=true sh scripts/install/05_install_runtimes.sh
  ```
- 셸 스크립트 수정 후 검증 순서:
  1. `shellcheck -s sh`
  2. `dash -n` (macOS 기본 `/bin/sh`는 POSIX 모드 bash이므로 실제 POSIX 위반 탐지에 `dash` 사용)
  3. `shellspec` 및 `shellspec --shell dash`
  4. `sh scripts/lint/check-hardcoded-paths.sh`
- Python 모듈(`scripts/workspace.py`, `scripts/toolchain/`, `scripts/runtime/`) 수정 후 검증:
  ```zsh
  uvx --with pytest pytest -q -p no:cacheprovider tests
  ```
- 전체 흐름 드라이런 확인:
  ```zsh
  ./install.sh --dry-run --all --yes
  ./uninstall.sh --dry-run --yes
  ```
- 스타일 및 감사 참고 문서:
  - [셸 스타일 가이드](shell-style-guide.md) — Google Shell Style Guide 기반 POSIX sh 규칙
  - [경로 · 환경 변수 하드코딩 회귀 패턴](hardcoded-paths-patterns.md) — `scripts/lint/check-hardcoded-paths.sh` 근거
  - [sed BSD/GNU 이식성 감사](sed-portability-audit.md) — `scripts/lib.sh` · `03_clean_env_vars.sh` 감사 기록
  - [POSIX sh vs bash 리서치 기록](posix-sh-vs-bash-research.md) — `decision-19` 조사 원자료
- 실기기 검증(Homebrew 부트스트랩, `arm64`·`Intel` macOS 러너): [e2e-verify.yml](../.github/workflows/e2e-verify.yml)

---

## 9. 라이선스 이력 및 2차 저작물 표기

- 이 저장소는 [GNU AGPL-3.0-only](../LICENSE) 라이선스를 따릅니다. 2026-10-31 저작권자 단독 결정으로 MIT에서 변경했으며, 변경 전 커밋까지의 사본은 계속 MIT 라이선스를 유지합니다.
- [docs/shell-style-guide.md](shell-style-guide.md)는 [Google Shell Style Guide](https://google.github.io/styleguide/shellguide.html)를 바탕으로 작성한 2차 저작물로, 원문 라이선스인 CC BY 3.0을 따릅니다.

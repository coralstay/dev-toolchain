#!/usr/bin/env sh
# ---
# title: main
# description: 설치 0~7단계를 별도 프로세스로 실행하는 설치 오케스트레이터(선인자 검증·POSIX -- ·--version)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 install/main.sh 는 옵션 검증보다 acquire_lock 을 먼저 실행해 오타 플래그에도 잠금 충돌이
#   발생했고(--help/--version/-- 미지원, EC-13/14/15/22/31), SELECT_OPTS 분할에 set -f 가 빠져
#   글로빙 위험이 있었다(EC-18). 마틴 파울러(리팩터링 2판 Split Phase: Parse -> Lock -> Execute),
#   POSIX.1-2024 Ch.12 Guideline 10, clig.dev Arguments 규약에 따라 개선한다.
# [동작] 입력: --dry-run · --all · --yes · --local[=DIR] · --help · --version → 처리: 순수 인자 검증 후
#   배타 잠금 획득 → 여유 공간 점검 → 00_select → 스냅숏 → 01~07 단계 순차 실행 → 출력: 단계 로그 및 종료 코드
# [확인] spec/main_entrypoints_spec.sh · repo_override_spec.sh 및 tests/test_advanced_quality.py(EC-15/18/31)로 검증한다.
# [한계] 단계 사이 상태는 파일(선택 파일 · 스냅숏)로만 넘긴다 — 프로세스 환경은 공유하지 않는다.
# shellcheck shell=dash
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
# shellcheck disable=SC1091
. "$SCRIPT_DIR/../lib.sh"

readonly INSTALL_CLI_VERSION="1.0.0"

print_install_usage() {
  printf '%s\n' "사용법 (Usage): dev-toolchain [--dry-run] [--all] [--yes] [--local[=DIR]] [-h|--help] [--version]"
  printf '%s\n' "  --dry-run      실제 변경 없이 설치 예정 동작만 미리보기"
  printf '%s\n' "  --all          언어 선택 화면 건너뛰고 .tool-versions 전체 선택"
  printf '%s\n' "  --yes          최종 설치 확인 프롬프트 생략"
  printf '%s\n' "  --local[=DIR]  전역(~/.tool-versions) 대신 DIR 에 버전 고정"
  printf '%s\n' "  -h, --help     이 도움말 출력"
  printf '%s\n' "  --version      버전 정보 출력"
}

# Phase 1 (Split Phase): parse & validate all flags BEFORE acquiring the lock (EC-31, POSIX G10).
DRY_RUN=false
SELECT_OPTS=""
end_of_options=false
for arg in "$@"; do
  if [ "$end_of_options" = "true" ]; then
    printf '%s\n' "Unknown option: $arg" >&2
    exit 2
  fi
  case "$arg" in
    --) end_of_options=true ;;
    -h|--help)
      print_install_usage
      exit 0
      ;;
    --version|-V)
      printf '%s\n' "dev-toolchain $INSTALL_CLI_VERSION"
      exit 0
      ;;
    --dry-run) DRY_RUN=true ;;
    --all|--yes|--local|--local=*) SELECT_OPTS="${SELECT_OPTS}${arg}
" ;;
    *)
      printf '%s\n' "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done
export DRY_RUN

# Phase 2: acquire exclusive lock only after CLI arguments are validated.
acquire_lock  # ---- 1
trap 'release_lock' EXIT
trap 'handle_interrupt INT' INT  # ---- 2
trap 'handle_interrupt TERM' TERM

printf '%s\n' "langtoolchain installer"

if [ "$DRY_RUN" != "true" ]; then
  ensure_disk_space 5  # ---- 3
fi

run_language_selection() {
  # Guard unquoted newline-only split with noglob (EC-18).
  set -f
  IFS="
"
  # shellcheck disable=SC2086
  set -- $SELECT_OPTS
  unset IFS
  set +f
  if SELECTION_FILE="$(sh "$SCRIPT_DIR/00_select.sh" "$@")"; then  # ---- 4
    export TOOL_VERSIONS_FILE="$SELECTION_FILE"
    trap 'rm -f "$SELECTION_FILE"; release_lock' EXIT  # ---- 5
  else
    exit 1
  fi
}

run_language_selection
lt_snapshot_prior_asdf_state  # ---- 6

for phase in \
  01_bootstrap_asdf.sh \
  02_install_plugins.sh \
  03_install_system_deps.sh \
  04_configure_shell_env.sh \
  05_install_runtimes.sh \
  06_set_globals.sh \
  07_validate.sh
do
  run_phase "$SCRIPT_DIR/$phase"  # ---- 7
done

printf '\n'
if [ "$DRY_RUN" = "true" ]; then
  printf '%s\n' "Dry run complete. Nothing was actually installed or changed."
else
  printf '%s%s\n' "Done. Run 'source ~/.zshrc' (or open a new terminal)" \
    " to pick up the PATH changes."
fi

# ======== 노트 ========
# 1 인자 검증 후 배타 잠금 획득(Split Phase)
#   설명: --help/--version/오타 플래그는 잠금을 잡지 않고 즉시 응답해 진행 중인 다른 설치와 충돌하지 않는다(EC-31).
#   관련: acquire_lock (scripts/lib/lock_and_proc.sh), TASK-84
# 2 INT/TERM은 EXIT와 별도 trap 슬롯
#   설명: Ctrl-C에 handle_interrupt가 exit 130을 호출하고 EXIT trap이 잠금과 임시 파일을 정리한다.
#   관련: TASK-90, handle_interrupt (scripts/lib/lock_and_proc.sh)
# 3 최소 여유 공간 5GB 사전 점검
#   설명: 컴파일 도중 ENOSPC 를 막기 위해 dry-run 이 아닐 때 사전 확인한다.
# 4 언어 선택 결과는 stdout의 파일 경로 하나
#   설명: 00_select.sh는 stdout에 경로만 쓰므로 if 명령 치환으로 안전하게 받는다.
#   관련: scripts/install/00_select.sh
# 5 EXIT trap 합치기
#   설명: 어느 phase에서 실패해도 선택 임시 파일 삭제와 release_lock 이 함께 실행된다.
# 6 스냅샷은 phase 루프 시작 전에
#   설명: 01_bootstrap_asdf.sh가 asdf를 설치하기 전에 기존 상태를 기록해야 제거 단계가 안전하게 판단한다.
#   관련: TASK-123, decision-6
# 7 phase마다 별도 프로세스
#   설명: run_phase 로 백그라운드+wait 실행해야 INT/TERM trap이 phase 도중에도 즉시 동작한다.
#   관련: run_phase (scripts/lib/lock_and_proc.sh)

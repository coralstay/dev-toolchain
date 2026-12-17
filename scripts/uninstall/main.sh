#!/usr/bin/env sh
# ---
# title: main
# description: 제거 1~6단계를 별도 프로세스로 실행하는 제거 오케스트레이터(P0 비-TTY fail-closed·--version·POSIX --)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 uninstall/main.sh 는 비-TTY 무인자 실행 시 확인 프롬프트를 건너뛰고 asdf·런타임·셸 설정을
#   파괴적으로 전체 제거하는 P0 결함(횡단 CLI 감사 EC-01), 잠금 선점 후 인자 검증(EC-31), `-- --help`
#   가로채기(EC-15), `--version` 미지원(EC-14)이 존재했다. 톰 롱(굳코드 배드코드 Ch.2 Fail-Fast),
#   마틴 파울러(리팩터링 2판 Split Phase), POSIX.1-2024 Ch.12 Guideline 10, clig.dev Interactivity 규약에 따라 수정한다.
# [동작] 입력: --yes · --dry-run · -h/--help · --version → 처리: 잠금 획득 전 인자 파싱 → 비-TTY 무--yes 시
#   즉시 exit 2 거부(Fail-Closed) → 확인 후 01~06 단계 순차 실행 → 출력: 단계 로그 및 표준 종료 코드(0/1/2)
# [확인] spec/main_entrypoints_spec.sh · repo_override_spec.sh 및 tests/test_advanced_quality.py(P0 비-TTY 차단/MU-08)로 검증한다.
# [한계] 단계 사이 상태는 파일로만 넘기며, 파괴적 제거는 명시적 --yes 또는 대화형 터미널 y/yes 응답이 필수다.
# shellcheck shell=dash
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
# shellcheck disable=SC1091
. "$SCRIPT_DIR/../lib.sh"

readonly UNINSTALL_CLI_VERSION="1.0.0"

print_uninstall_usage() {
  cat <<'EOF'
dev-toolchain-uninstall — dev-toolchain 관리 심볼릭 링크 및 런타임 정리 도구

Usage:
  dev-toolchain-uninstall [--yes] [--dry-run] [--format text|json] [--json]

Examples:
  dev-toolchain-uninstall --dry-run --yes --json
  dev-toolchain-uninstall --dry-run --yes --json | jq '.summary'

Options:
  -h, --help          이 도움말을 출력하고 종료
  -V, --version       도구 이름과 버전(SemVer)을 한 줄로 출력
  --yes               확인 프롬프트 없이 즉시 제거 실행 (비대화형 환경 필수)
  --dry-run           실제 변경 없이 제거 예정 항목만 미리보기
  --format text|json  출력 형식 지정 (기본값: text)
  --json              RFC 8259 JSON 파이프 봉투 출력 (--format json 단축)

Exit Codes:
  0    정상 완료 또는 미리보기 성공
  1    제거 단계 실행 오류
  2    알 수 없는 옵션 또는 비대화형 환경에서 --yes 누락

Environment:
  NO_COLOR   비어 있지 않은 값 설정 시 ANSI 제어문자 출력 금지
EOF
}

# Phase 1 (Split Phase): parse & validate ALL options BEFORE acquiring the lock (EC-15/31, POSIX G10).
DRY_RUN=false
AUTO_YES=false
OUTPUT_FORMAT="text"
end_of_options=false
while [ "$#" -gt 0 ]; do
  arg="$1"
  shift
  if [ "$end_of_options" = "true" ]; then
    printf '%s\n' "Unknown option: $arg" >&2
    exit 2
  fi
  case "$arg" in
    --) end_of_options=true ;;
    -h|--help|help)
      print_uninstall_usage
      exit 0
      ;;
    --version|-V)
      printf '%s\n' "dev-toolchain-uninstall $UNINSTALL_CLI_VERSION"
      exit 0
      ;;
    --dry-run) DRY_RUN=true ;;
    --yes) AUTO_YES=true ;;
    --json) OUTPUT_FORMAT="json" ;;
    --format)
      if [ "$#" -eq 0 ]; then
        printf '%s\n' "Missing value for --format (expected: text or json)" >&2
        exit 2
      fi
      OUTPUT_FORMAT="$1"
      shift
      case "$OUTPUT_FORMAT" in
        text|json) ;;
        *) printf '%s\n' "Invalid --format value: $OUTPUT_FORMAT (expected: text or json)" >&2; exit 2 ;;
      esac
      ;;
    --format=*)
      OUTPUT_FORMAT="${arg#--format=}"
      case "$OUTPUT_FORMAT" in
        text|json) ;;
        *) printf '%s\n' "Invalid --format value: $OUTPUT_FORMAT (expected: text or json)" >&2; exit 2 ;;
      esac
      ;;
    *)
      printf '%s\n' "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done
export DRY_RUN

#######################################
# Confirm destructive uninstall: FAIL-CLOSED (exit 2) on non-TTY without --yes (P0 EC-01).
#######################################
confirm_uninstall() {
  local interactive=true reply=""
  { true < /dev/tty; } 2>/dev/null || interactive=false  # ---- 1

  if $AUTO_YES; then  # ---- 2
    return 0
  fi

  # Fail-closed when no controlling tty OR stdin is redirected without curl|sh tty opt-in.
  if ! $interactive || { [ ! -t 0 ] && [ "${LT_ALLOW_TTY_PROMPT:-0}" != "1" ]; }; then
    printf '%s\n' \
      "ERROR: 비대화형 환경(비-TTY)에서는 확인 없이 제거할 수 없습니다. 명시적으로 --yes 를 지정하세요." >&2
    exit 2
  fi

  printf "Continue? [y/N] > "
  read -r reply < /dev/tty || reply=""
  case "$reply" in
    y|Y|yes|YES) ;;  # ---- 3
    *) printf '%s\n' "Cancelled."; exit 1 ;;
  esac
}

# Verify interactive confirmation / non-TTY fail-closed BEFORE acquiring the shared lock.
if ! $AUTO_YES; then
  # Only print intro before confirmation when we can actually interact; fail-closed immediately otherwise.
  _has_tty=true
  { true < /dev/tty; } 2>/dev/null || _has_tty=false
  if ! $_has_tty || { [ ! -t 0 ] && [ "${LT_ALLOW_TTY_PROMPT:-0}" != "1" ]; }; then
    printf '%s\n' \
      "ERROR: 비대화형 환경(비-TTY)에서는 확인 없이 제거할 수 없습니다. 명시적으로 --yes 를 지정하세요." >&2
    exit 2
  fi
fi

# Phase 2: acquire exclusive lock shared with install/main.sh (skip lock on read-only --dry-run).
if [ "$DRY_RUN" != "true" ]; then
  acquire_lock  # ---- 4
  trap 'release_lock' EXIT
fi
trap 'handle_interrupt INT' INT  # ---- 5
trap 'handle_interrupt TERM' TERM

if [ "$OUTPUT_FORMAT" = "json" ]; then
  printf '%s\n' "langtoolchain uninstaller" >&2
  printf '%s%s\n' "This will remove asdf, every asdf-managed runtime," \
    " the related Homebrew packages, and the shell config this tool added." >&2
else
  printf '%s\n' "langtoolchain uninstaller"
  printf '%s%s\n' "This will remove asdf, every asdf-managed runtime," \
    " the related Homebrew packages, and the shell config this tool added."
fi

confirm_uninstall

for phase in \
  01_uninstall_runtimes.sh \
  02_remove_plugins.sh \
  03_clean_env_vars.sh \
  04_remove_system_deps.sh \
  05_purge_asdf_core.sh  # ---- 6
do
  if [ "$OUTPUT_FORMAT" = "json" ]; then
    run_phase "$SCRIPT_DIR/$phase" >&2
  else
    run_phase "$SCRIPT_DIR/$phase"
  fi
done

if [ "$OUTPUT_FORMAT" != "json" ]; then
  printf '\n'
fi
set +e  # ---- 7
if [ "$OUTPUT_FORMAT" = "json" ]; then
  sh "$SCRIPT_DIR/06_validate_teardown.sh" >&2
else
  sh "$SCRIPT_DIR/06_validate_teardown.sh"
fi
readonly VALIDATION_EXIT_CODE=$?  # ---- 8
set -e

if [ "$OUTPUT_FORMAT" = "json" ]; then
  _verdict="PASS"
  if [ "$DRY_RUN" != "true" ] && [ "$VALIDATION_EXIT_CODE" -ne 0 ]; then
    _verdict="FAIL"
  fi
  printf '%s\n' "{\"schema_version\":1,\"tool\":\"dev-toolchain-uninstall\",\"command\":\"uninstall\",\"verdict\":\"${_verdict}\",\"summary\":{\"dry_run\":${DRY_RUN},\"phases\":6,\"validation_exit_code\":${VALIDATION_EXIT_CODE}},\"items\":[{\"phase\":\"01_uninstall_runtimes.sh\",\"status\":\"completed\"},{\"phase\":\"02_remove_plugins.sh\",\"status\":\"completed\"},{\"phase\":\"03_clean_env_vars.sh\",\"status\":\"completed\"},{\"phase\":\"04_remove_system_deps.sh\",\"status\":\"completed\"},{\"phase\":\"05_purge_asdf_core.sh\",\"status\":\"completed\"},{\"phase\":\"06_validate_teardown.sh\",\"status\":\"completed\",\"exit_code\":${VALIDATION_EXIT_CODE}}]}"
  if [ "$DRY_RUN" != "true" ] && [ "$VALIDATION_EXIT_CODE" -ne 0 ]; then
    exit "$VALIDATION_EXIT_CODE"
  fi
elif [ "$DRY_RUN" = "true" ]; then
  printf '%s\n' "Dry run complete. Nothing was actually removed or changed."
elif [ "$VALIDATION_EXIT_CODE" -eq 0 ]; then
  printf '%s\n' "Removal complete. Run 'exec \$SHELL' to start a fresh session."
else
  printf '%s\n' "Removal finished, but check the warnings above."
  exit "$VALIDATION_EXIT_CODE"
fi

# ======== 노트 ========
# 1 비-TTY 환경 Fail-Closed 안전장치(P0)
#   설명: 제어 터미널이 없거나 stdin 이 리다이렉트된 비대화형 호출에서 --yes 없이 파괴적 제거가 실행되는 사고를 exit 2 로 원천 차단한다(clig.dev Interactivity, 굳코드 배드코드 Ch.2).
#   관련: 횡단 CLI 감사 EC-01, MU-08
# 2 if를 쓰는 이유: set -e와 A && B
#   설명: set -e 아래에서 단독 A && B 가 거짓일 때 스크립트가 조용히 중단되는 회귀를 피한다.
#   개념: set -e 예외 규칙
# 3 확인 응답은 y/yes만 통과
#   설명: 그 밖의 입력은 모두 취소(exit 1)다. 기본값이 N인 파괴적 작업의 안전장치다.
# 4 인자 검증·비-TTY 안전 검사 후 배타 잠금 획득
#   설명: install/main.sh와 같은 LT_LOCK_DIR 잠금을 공유하되, 도움말·오타·비-TTY 거부는 잠금을 잡지 않고 즉시 종료한다.
#   관련: acquire_lock (scripts/lib/lock_and_proc.sh), TASK-84
# 5 INT/TERM trap은 EXIT와 별도
#   설명: Ctrl-C로 handle_interrupt가 exit 130을 호출하면 EXIT trap이 잠금을 해제한다.
#   관련: TASK-90
# 6 제거 phase 순서
#   설명: 런타임 → 플러그인 → rc 환경변수 → 시스템 의존성 → asdf 본체 순서를 유지한다.
#   관련: scripts/uninstall/02_remove_plugins.sh, TASK-130
# 7 검증 phase만 실패를 허용
#   설명: 06의 종료 코드(0 깨끗함, 1 세션 상태 잔재)에 의미가 있어 직접 받아 보고한다.
#   관련: scripts/uninstall/06_validate_teardown.sh
# 8 검증 종료 코드를 즉시 캡처
#   설명: 다른 명령이 끼면 $?가 바뀌므로 sh 호출 바로 다음 줄에서 읽는다.

# ---
# title: remove_system_deps_spec
# description: 04_remove_system_deps.sh의 brew 제거·정리 동작을 mock으로 검증하는 shellspec 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] scripts/uninstall/04_remove_system_deps.sh 을 바꿀 때 기존 동작(멱등 · DRY_RUN · 실패 처리)이 깨지지 않았는지 POSIX sh 와 dash
#   양쪽에서 지키려고. 대상을 만든 이유는 그 파일의 [왜] 에 있다.
# [동작] 준비: 임시 HOME, 필요하면 가짜 brew · asdf 명령을 PATH 앞에 둠 → 실행: 대상 스크립트 · 함수를 shellspec 으로 실행 → 단언: 종료 코드 · stdout ·
#   만들어지거나 바뀐 파일
# [확인] 이 파일 자체 — 예제 3개(It). 2026-12-04 shellspec(sh) · shellspec --shell dash 통과(TASK-180 Notes).
# [한계] 실제 brew · asdf · 네트워크를 쓰지 않는다 — 실제 설치 실패 종류는 덮지 않는다(실제 설치는 CI e2e-verify.yml 이 macOS 러너에서 본다).
# shellcheck shell=bash
# Regression tests for scripts/uninstall/04_remove_system_deps.sh (also the
# file at the center of TASK-78: missing ensure_brew_on_path caused brew
# cleanup to silently no-op when brew wasn't already on this process's
# PATH). `brew` is always Mocked here - never left to resolve for real, per
# the TASK-81 lesson (PATH restriction alone isn't a safe enough guard,
# since ensure_brew_on_path re-adds Homebrew's fixed prefix regardless).
Describe 'scripts/uninstall/04_remove_system_deps.sh'
  SCRIPT='./scripts/uninstall/04_remove_system_deps.sh'

  setup() {
    # LT_REPORT_FILE: redirect away from the real $HOME/.langtoolchain-
    # report.log - this spec doesn't override HOME, and DRY_RUN=false here
    # means lt_report() would otherwise write there for real.
    report_file="$(mktemp)"
    export DRY_RUN=false LT_REPORT_FILE="$report_file"
  }
  cleanup() { rm -f "$report_file"; }
  BeforeEach 'setup'
  AfterEach 'cleanup'

  It 'uninstalls every installed LT_BUILD_DEPS formula'
    Mock brew
      case "$1 $2" in
        "list openssl@3") exit 0 ;;
        "list readline") exit 0 ;;
        "list sqlite3") exit 0 ;;
        "list xz") exit 0 ;;
        "list zlib") exit 0 ;;
        "list tcl-tk") exit 0 ;;
        "uninstall openssl@3") echo "UNINSTALLED: $2" ;;
        "uninstall readline") echo "UNINSTALLED: $2" ;;
        "uninstall sqlite3") echo "UNINSTALLED: $2" ;;
        "uninstall xz") echo "UNINSTALLED: $2" ;;
        "uninstall zlib") echo "UNINSTALLED: $2" ;;
        "uninstall tcl-tk") echo "UNINSTALLED: $2" ;;
      esac
    End
    When run "$SCRIPT"
    The output should include 'UNINSTALLED: openssl@3'
    The output should include 'UNINSTALLED: tcl-tk'
  End

  It 'skips a formula that is not installed, without erroring'
    Mock brew
      case "$1 $2" in
        "list openssl@3") exit 1 ;;
        "list readline") exit 1 ;;
        "list sqlite3") exit 1 ;;
        "list xz") exit 1 ;;
        "list zlib") exit 1 ;;
        "list tcl-tk") exit 1 ;;
        uninstall*) echo "UNEXPECTED UNINSTALL: $2" ;;
      esac
    End
    When run "$SCRIPT"
    The status should be success
    The output should not include 'UNEXPECTED'
  End

  It 'treats "required by another package" as informational, not fatal'  # ---- 1
    Mock brew
      case "$1 $2" in
        "list openssl@3") exit 0 ;;
        "list readline") exit 1 ;;
        "list sqlite3") exit 1 ;;
        "list xz") exit 1 ;;
        "list zlib") exit 1 ;;
        "list tcl-tk") exit 1 ;;
        "uninstall openssl@3") exit 1 ;;
      esac
    End
    When run "$SCRIPT"
    The status should be success
    The output should include 'Skipped openssl@3'
  End
End

# ======== 노트 ========
# 1 의존 거부는 치명적이지 않음
#   설명: 다른 포뮬러가 의존해 brew가 제거를 거부해도 phase가 계속되어야 한다.
#   관련: scripts/uninstall/04_remove_system_deps.sh

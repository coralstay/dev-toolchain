# ---
# title: remove_plugins_spec
# description: 02_remove_plugins.sh의 플러그인 제거 범위와 기존 플러그인 보존을 검증하는 shellspec 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] scripts/uninstall/02_remove_plugins.sh 을 바꿀 때 기존 동작(멱등 · DRY_RUN · 실패 처리)이 깨지지 않았는지 POSIX sh 와 dash 양쪽에서
#   지키려고. 대상을 만든 이유는 그 파일의 [왜] 에 있다.
# [동작] 준비: 임시 HOME, 필요하면 가짜 brew · asdf 명령을 PATH 앞에 둠 → 실행: 대상 스크립트 · 함수를 shellspec 으로 실행 → 단언: 종료 코드 · stdout ·
#   만들어지거나 바뀐 파일
# [확인] 이 파일 자체 — 예제 7개(It). 2026-12-04 shellspec(sh) · shellspec --shell dash 통과(TASK-180 Notes).
# [한계] 실제 brew · asdf · 네트워크를 쓰지 않는다 — 실제 설치 실패 종류는 덮지 않는다(실제 설치는 CI e2e-verify.yml 이 macOS 러너에서 본다).
# shellcheck shell=bash
# Regression tests for scripts/uninstall/02_remove_plugins.sh - removes
# EVERY installed asdf plugin this tool is responsible for (not just this
# repo's own 5 languages), the TASK-77 trailing-newline fix for `asdf
# plugin list`'s output, and (TASK-130) skips any plugin the install-time
# snapshot says pre-existed langtoolchain, same safety guarantee
# 05_purge_asdf_core.sh already has for the asdf data dir.
# `asdf` is always Mocked, not left to resolve for real.
Describe 'scripts/uninstall/02_remove_plugins.sh'  # ---- 1
  SCRIPT='./scripts/uninstall/02_remove_plugins.sh'

  setup() {
    # LT_REPORT_FILE: redirect away from the real $HOME/.langtoolchain-
    # report.log - this spec doesn't override HOME, and DRY_RUN=false here
    # means lt_report() would otherwise write there for real.
    report_file="$(mktemp)"
    # LT_PRIOR_STATE_FILE: isolated from the real $HOME/.langtoolchain-
    # prior-asdf-state (this dev machine may well have one, e.g. from
    # earlier purge_asdf_core_spec.sh runs) - defaults every example below
    # to an explicit "nothing pre-existed" snapshot, matching this file's
    # pre-TASK-130 behavior (remove every plugin unconditionally). Examples
    # that actually test the TASK-130 prior-state logic overwrite this
    # file's content themselves.
    prior_state_file="$(mktemp)"
    printf 'asdf_plugins_preexisting=\n' > "$prior_state_file"
    export DRY_RUN=false LT_REPORT_FILE="$report_file" \
      LT_PRIOR_STATE_FILE="$prior_state_file"
  }
  cleanup() { rm -f "$report_file" "$prior_state_file"; }
  BeforeEach 'setup'
  AfterEach 'cleanup'

  It 'removes every plugin asdf plugin list reports, not just this'\
' repo languages'
    Mock asdf
      case "$1 $2" in
        "plugin list") printf 'nodejs\nsome-other-tool\n' ;;
        "plugin remove") echo "REMOVED: $3" ;;
      esac
    End
    When run "$SCRIPT"
    The output should include 'REMOVED: nodejs'
    The output should include 'REMOVED: some-other-tool'
  End

  It 'still removes the last plugin when asdf plugin list has no'\
' trailing newline (TASK-77)'
    Mock asdf
      case "$1 $2" in
        # deliberately no trailing \n
        "plugin list") printf 'nodejs\npython' ;;
        "plugin remove") echo "REMOVED: $3" ;;
      esac
    End
    When run "$SCRIPT"
    The output should include 'REMOVED: nodejs'
    The output should include 'REMOVED: python'
  End

  It 'does not fail the whole script when one plugin remove fails'  # ---- 2
    Mock asdf
      case "$1 $2" in
        "plugin list") printf 'nodejs\npython\n' ;;
        "plugin remove")
          case "$3" in
            nodejs) exit 1 ;;
            python) echo "REMOVED: $3" ;;
          esac
          ;;
      esac
    End
    When run "$SCRIPT"
    The status should be success
    The output should include 'REMOVED: python'
  End

  It 'handles an empty plugin list without error (fresh asdf install)'
    Mock asdf
      case "$1 $2" in
        "plugin list") : ;;
      esac
    End
    When run "$SCRIPT"
    The status should be success
    The output should include 'Phase 2'
  End

  It 'skips a pre-existing plugin but removes a newly-installed one'\
' (TASK-130, mixed)'
    Mock asdf
      case "$1 $2" in
        "plugin list") printf 'nodejs\npython\n' ;;
        "plugin remove") echo "REMOVED: $3" ;;
      esac
    End
    printf 'asdf_plugins_preexisting=nodejs\n' > "$prior_state_file"
    When run "$SCRIPT"
    The output should include 'Skipping plugin (existed before'\
' langtoolchain): nodejs'
    The output should not include 'REMOVED: nodejs'
    The output should include 'REMOVED: python'
  End

  It 'skips every plugin when the prior-state snapshot file is'\
' entirely missing (TASK-130, safe default)'
    Mock asdf
      case "$1 $2" in
        "plugin list") printf 'nodejs\npython\n' ;;
        "plugin remove") echo "REMOVED: $3" ;;
      esac
    End
    # simulates install before this feature existed, or --dry-run
    rm -f "$prior_state_file"
    When run "$SCRIPT"
    The output should include 'Skipping plugin (existed before'\
' langtoolchain): nodejs'
    The output should include 'Skipping plugin (existed before'\
' langtoolchain): python'
    The output should not include 'REMOVED:'
  End

  It 'skips every plugin when the snapshot exists but has no'\
' asdf_plugins_preexisting key (TASK-130, safe default)'
    Mock asdf
      case "$1 $2" in
        "plugin list") printf 'nodejs\n' ;;
        "plugin remove") echo "REMOVED: $3" ;;
      esac
    End
    printf 'asdf_preexisting=false\n' > "$prior_state_file"   # no plugins key
    When run "$SCRIPT"
    The output should include 'Skipping plugin (existed before'\
' langtoolchain): nodejs'
    The output should not include 'REMOVED:'
  End
End

# ======== 노트 ========
# 1 이 도구가 책임지는 플러그인만 제거
#   설명: 전체 플러그인 제거, 마지막 줄 개행 누락, 설치 전부터 있던 플러그인 보존을 확인한다.
#   관련: TASK-77, TASK-130
# 2 개별 실패는 전체를 막지 않음
#   설명: 한 플러그인 제거가 실패해도 나머지를 계속 처리한다.

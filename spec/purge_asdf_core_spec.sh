# ---
# title: purge_asdf_core_spec
# description: 05_purge_asdf_core.sh가 ASDF_DATA_DIR 재정의와 사전 상태 스냅샷을 지키는지 검증하는 shellspec 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] scripts/uninstall/05_purge_asdf_core.sh 을 바꿀 때 기존 동작(멱등 · DRY_RUN · 실패 처리)이 깨지지 않았는지 POSIX sh 와 dash 양쪽에서
#   지키려고. 대상을 만든 이유는 그 파일의 [왜] 에 있다.
# [동작] 준비: 임시 HOME, 필요하면 가짜 brew · asdf 명령을 PATH 앞에 둠 → 실행: 대상 스크립트 · 함수를 shellspec 으로 실행 → 단언: 종료 코드 · stdout ·
#   만들어지거나 바뀐 파일
# [확인] 이 파일 자체 — 예제 11개(It). 2026-12-04 shellspec(sh) · shellspec --shell dash 통과(TASK-180 Notes).
# [한계] 실제 brew · asdf · 네트워크를 쓰지 않는다 — 실제 설치 실패 종류는 덮지 않는다(실제 설치는 CI e2e-verify.yml 이 macOS 러너에서 본다).
# shellcheck shell=bash
# Regression tests for scripts/uninstall/05_purge_asdf_core.sh:
# - TASK-70: must respect a live ASDF_DATA_DIR override, same as
#   ensure_asdf_on_path() does, instead of always deleting the default
#   $HOME/.asdf regardless of where asdf's data actually lives.
# - m-13/TASK-124/decision-6: must NOT blindly rm -rf the asdf data dir if
#   the install-time snapshot (TASK-123) says it existed before
#   langtoolchain ever ran, or if that snapshot is missing entirely (safe
#   default: skip + warn, never "assume safe to delete").
# - TASK-144: `brew uninstall asdf` itself must be gated by the
#   asdf_preexisting snapshot key the exact same way — confirmed by real UAT
#   that an earlier version deleted a pre-existing Homebrew-installed asdf
#   for real, even though the data dir/plugins were correctly kept.
Describe 'scripts/uninstall/05_purge_asdf_core.sh'  # ---- 1
  SCRIPT='./scripts/uninstall/05_purge_asdf_core.sh'

  # `brew` is always Mocked below, never left to resolve for real - this dev
  # machine has a real asdf installed via real Homebrew, and DRY_RUN=false
  # below would otherwise make `run brew uninstall asdf` execute for real.
  # A PATH restriction alone is NOT enough to prevent that: the script now
  # calls ensure_brew_on_path() (TASK-78), which re-adds Homebrew's fixed
  # install prefix (e.g. /opt/homebrew/bin) unconditionally, regardless of
  # what PATH already contains - an earlier version of this file relied on
  # PATH restriction only, and a real `brew uninstall asdf` slipped through
  # against this actual dev machine once TASK-78 started calling
  # ensure_brew_on_path() here. Mock is what actually shadows `brew`
  # regardless of PATH tricks, since it wins by being resolved first.
  setup() {
    fake_home="$(mktemp -d)"
    # Isolated from the real $HOME/.langtoolchain-prior-asdf-state (this
    # dev machine may well have one) - every example below sets this
    # explicitly to a snapshot state it actually intends to test, instead
    # of accidentally inheriting whatever real prior-state file exists.
    LT_PRIOR_STATE_FILE="$fake_home/.langtoolchain-prior-asdf-state"
  }
  cleanup() { rm -rf "$fake_home"; }
  BeforeEach 'setup'
  AfterEach 'cleanup'

  # Hoisted (TASK-134): identical across every example below - each one
  # only cares that `brew list asdf`/`brew uninstall asdf` are shadowed, not
  # about per-example variation.
  Mock brew
    case "$1 $2" in
      "list asdf") exit 0 ;;
      "uninstall asdf") echo "MOCK: brew uninstall asdf" ;;
    esac
  End

  It 'removes the default $HOME/.asdf when the snapshot says it did'\
' NOT pre-exist'
    mkdir -p "$fake_home/.asdf/shims"
    printf 'asdf_preexisting=false\nasdf_data_dir_preexisting=false\n' \
      > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Removing'
    The output should include 'MOCK: brew uninstall asdf'
    The path "$fake_home/.asdf" should not be exist
  End

  It 'removes the custom ASDF_DATA_DIR instead of the default (TASK-70),'\
' snapshot says not pre-existing'
    custom_dir="$(mktemp -d)/custom-asdf-data"
    mkdir -p "$custom_dir/shims"
    mkdir -p "$fake_home/.asdf/shims"   # decoy default dir - must survive
    printf 'asdf_preexisting=false\nasdf_data_dir_preexisting=false\n' \
      > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" ASDF_DATA_DIR="$custom_dir" DRY_RUN=false
    When run "$SCRIPT"
    The output should include 'Removing'
    The path "$custom_dir" should not be exist
    The path "$fake_home/.asdf" should be exist
    rm -rf "$(dirname "$custom_dir")"
  End

  It 'does DRY_RUN without deleting anything'  # ---- 2
    mkdir -p "$fake_home/.asdf/shims"
    printf 'asdf_preexisting=false\nasdf_data_dir_preexisting=false\n' \
      > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=true
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include '+ rm -rf'
    The path "$fake_home/.asdf" should be exist
  End

  It 'skips the data dir when the snapshot says it pre-existed'\
' langtoolchain (TASK-124.1 AC #1)'
    mkdir -p "$fake_home/.asdf/shims"
    printf 'asdf_data_dir_preexisting=true\n' > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Skipping'
    The path "$fake_home/.asdf" should be exist
  End

  It 'skips the data dir when the snapshot file is entirely missing'\
' (TASK-124.1 AC #2, safe default)'
    mkdir -p "$fake_home/.asdf/shims"
    # No LT_PRIOR_STATE_FILE written at all - simulates a machine that
    # installed before this feature existed, or via --dry-run (which never
    # writes one).
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Skipping'
    The path "$fake_home/.asdf" should be exist
  End

  It 'skips the data dir when the snapshot exists but has no'\
' asdf_data_dir_preexisting key (safe default)'
    mkdir -p "$fake_home/.asdf/shims"
    # no data-dir key
    printf 'asdf_preexisting=false\n' > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Skipping'
    The path "$fake_home/.asdf" should be exist
  End

  # TASK-144: `brew uninstall asdf` must be gated by asdf_preexisting
  # independently from the data-dir gate above (asdf_data_dir_preexisting) -
  # each snapshot key governs only its own deletion, same pattern as the
  # data dir block.
  It 'skips brew uninstall asdf when the snapshot says asdf pre-existed'\
' (TASK-144)'
    mkdir -p "$fake_home/.asdf/shims"
    printf 'asdf_preexisting=true\nasdf_data_dir_preexisting=false\n' \
      > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Skipping brew uninstall asdf'
    The output should not include 'MOCK: brew uninstall asdf'
  End

  It 'actually attempts brew uninstall asdf when the snapshot says asdf'\
' did NOT pre-exist (TASK-144)'
    mkdir -p "$fake_home/.asdf/shims"
    printf 'asdf_preexisting=false\nasdf_data_dir_preexisting=true\n' \
      > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Uninstalling asdf'
    The output should include 'MOCK: brew uninstall asdf'
    # Independent gate: the data dir must still be skipped here even though
    # the asdf formula itself was removed.
    The output should include 'Skipping'
    The path "$fake_home/.asdf" should be exist
  End

  It 'skips brew uninstall asdf when the snapshot file is entirely'\
' missing (safe default, TASK-144)'
    mkdir -p "$fake_home/.asdf/shims"
    # No LT_PRIOR_STATE_FILE written at all - same "installed before this
    # feature existed, or via --dry-run" case as the data-dir default above.
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Skipping brew uninstall asdf'
    The output should not include 'MOCK: brew uninstall asdf'
  End

  # m-16/TASK-139/decision-8: this phase is the last one in the phase list
  # and the only reader of LT_PRIOR_STATE_FILE, so once it finishes without
  # error the snapshot has done its job for this run and should be cleared
  # so the next install re-baselines from the machine's actual state.
  It 'removes LT_PRIOR_STATE_FILE once the whole phase succeeds (decision-8)'  # ---- 3
    mkdir -p "$fake_home/.asdf/shims"
    printf 'asdf_data_dir_preexisting=false\n' > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=false
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include 'Removing'
    The path "$LT_PRIOR_STATE_FILE" should not be exist
  End

  It 'leaves LT_PRIOR_STATE_FILE in place under DRY_RUN (decision-8,'\
' same guard as lt_snapshot_prior_asdf_state())'
    mkdir -p "$fake_home/.asdf/shims"
    printf 'asdf_data_dir_preexisting=false\n' > "$LT_PRIOR_STATE_FILE"
    export HOME="$fake_home" DRY_RUN=true
    unset -v ASDF_DATA_DIR
    When run "$SCRIPT"
    The output should include '+ rm -rf'
    The path "$LT_PRIOR_STATE_FILE" should be exist
  End
End

# ======== 노트 ========
# 1 가장 파괴적인 phase의 안전장치 시험
#   설명: 스냅샷이 "원래 없었다"고 할 때만 삭제하고, 모호하면 건너뛰는지를 여러 경우로 시험한다.
#   관련: decision-6, TASK-124
# 2 dry-run은 삭제하지 않는다
#   설명: 미리보기 모드가 실제 상태를 건드리지 않는지 확인한다.
# 3 성공 시에만 스냅샷 삭제
#   설명: 전체 phase가 성공해야 스냅샷을 비워 다음 설치가 재기준선을 잡는다.
#   관련: decision-8, TASK-139

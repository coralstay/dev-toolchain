#!/usr/bin/env sh
# ---
# title: main
# description: 설치 1~7단계를 각각 별도 프로세스로 순서대로 실행하는 설치 오케스트레이터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] 단계를 하나씩 손으로 돌리기 번거로웠다. 각 단계는 따로 돌 수 있게 두고, 한 번에 돌리는 편의만 맡긴다.
# [동작] 입력: --dry-run 등 플래그 → 처리: 단계 실행 전에 설치 전 asdf 상태 스냅숏(lt_snapshot_prior_asdf_state, TASK-123)을 남기고, 00~07
#   단계를 각자 별도 프로세스로 순서대로 실행 → 출력: 단계별 로그, 실패한 단계의 종료 코드
# [확인] spec/main_entrypoints_spec.sh 4개 · repo_override_spec.sh 5개(shellspec, sh · dash).
# [한계] 단계 사이 상태는 파일(선택 파일 · 스냅숏)로만 넘긴다 — 프로세스 환경은 공유하지 않는다(의도). 스냅숏은 제거 2 · 5단계가 무엇을 지울지 판단하는 근거다.
# Orchestrator: runs each install phase in its own process, in order.
# Each phase is independently correct and independently runnable — this
# script exists only for the convenience of running all of them at once.
#
# Flags:
#   --dry-run     print what would happen, change nothing
#   --all         skip the language picker, install everything in .tool-versions
#   --yes         skip the final "install these?" confirmation
#   --local[=DIR] pin versions to DIR (default: current directory) instead
#                 of globally; also skips the interactive global/local prompt
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
. "$SCRIPT_DIR/../lib.sh"

# Exclusive lock (TASK-84): must be first, before anything else runs, so the
# whole pipeline below (including 00_select.sh) is protected — not just the
# phases. Shared with uninstall/main.sh, so install can't race an uninstall
# either. Combined with the SELECTION_FILE cleanup into one trap below once
# SELECTION_FILE is known, since a second `trap ... EXIT` would silently
# replace this one rather than add to it.
acquire_lock  # ---- 1
trap 'release_lock' EXIT
# INT/TERM (TASK-90): a separate trap slot from EXIT above, so registering
# this doesn't replace the lock-release trap — both fire on Ctrl-C (INT
# trap runs handle_interrupt's `exit 130`, which then triggers the EXIT
# trap for the actual cleanup).
trap 'handle_interrupt' INT TERM  # ---- 2

DRY_RUN=false
# Flags meant for 00_select.sh get collected here, one per line, instead of
# a bash array (POSIX sh has none) — a --local=<dir with spaces> still
# survives the trip intact, since the split below only breaks on newline.
SELECT_OPTS=""
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=true ;;
    # These four all forward verbatim to 00_select.sh — $arg already IS the
    # exact flag text in each case, so one arm covers all of them.
    --all|--yes|--local|--local=*) SELECT_OPTS="${SELECT_OPTS}${arg}
" ;;
    *) printf '%s\n' "Unknown option: $arg" >&2; exit 1 ;;
  esac
done
# Exported so every phase script (each launched as its own `sh` process
# below) can see it via lib.sh's `DRY_RUN="${DRY_RUN:-false}"`.
export DRY_RUN

printf '%s\n' "langtoolchain installer"

# TASK-91: fail fast on insufficient disk space, before asking the user
# anything below — better than getting through the whole language picker
# only to have a compile die from ENOSPC partway through phase 5. Skipped
# under DRY_RUN, matching every other DRY_RUN-gated check in this codebase:
# this is a precondition for a REAL run, not something a preview needs.
if [ "$DRY_RUN" != "true" ]; then
  ensure_disk_space 5  # ---- 3
fi

# run_language_selection (m-8): extracted so main.sh's own top-level flow
# reads as named steps (see the call right below this function) instead of
# this whole block sitting inline between the disk-space check and the
# phase loop.
#######################################
# Run 00_select.sh, capture its selection file, and export it for later phases.
# Globals:
#   SCRIPT_DIR (read)
#   SELECT_OPTS (read)
#   SELECTION_FILE (written — not declared local, so it becomes a script
#     global; read by the EXIT trap this function registers)
#   TOOL_VERSIONS_FILE (written/exported)
# Arguments:
#   None
# Outputs:
#   None of its own — 00_select.sh's own /dev/tty prompts happen as a side
#   effect; only its final selection-file path is captured, not printed.
# Returns:
#   Does not return on failure — exits with status 1 (00_select.sh already
#   explained why on STDOUT/STDERR/tty).
#######################################
run_language_selection() {
  # IFS=newline turns $SELECT_OPTS back into separate positional parameters
  # (splitting only on the newlines added above, not on spaces inside a
  # --local=<dir with spaces> value); an empty $SELECT_OPTS splits into zero
  # parameters, matching the "no extra flags" case.
  IFS="
"
  # shellcheck disable=SC2086
  set -- $SELECT_OPTS
  unset IFS
  # 00_select.sh writes prompts to /dev/tty and its actual result (a file
  # path) to stdout, so command substitution here captures just that path.
  # If the user backs out (answers "n" to everything, or declines the final
  # confirmation), it exits non-zero and prints nothing — the `if` catches
  # that instead of letting `set -e` kill this script with a confusing error.
  if SELECTION_FILE="$(sh "$SCRIPT_DIR/00_select.sh" "$@")"; then  # ---- 4
    # Every later phase reads $TOOL_VERSIONS_FILE instead of the repo's own
    # .tool-versions, so they only touch what the user actually picked.
    export TOOL_VERSIONS_FILE="$SELECTION_FILE"
    # Clean up this temp file on ANY exit from here on, not just the
    # success path at the bottom of this script — otherwise a phase failing
    # partway through (network blip during 05_install_runtimes.sh, etc.)
    # leaves it behind, since `set -eu` kills the script before it ever
    # reaches the unconditional `rm -f` that used to be the only cleanup.
    # Replaces (not adds to) the lock-only trap set above — folds
    # release_lock in too, since a script has only one EXIT trap at a time.
    trap 'rm -f "$SELECTION_FILE"; release_lock' EXIT  # ---- 5
  else
    # No message here - 00_select.sh already explained why it exited
    # non-zero (a die() error like an invalid --local directory, or its own
    # "No languages selected"/"Cancelled" message on a genuine user
    # decline). Printing a blanket "Installation cancelled." on top used to
    # make a real error read as if the user had backed out voluntarily
    # (found during a UX pass, m-6/TASK-96.1).
    exit 1
  fi
}

run_language_selection

# lt_snapshot_prior_asdf_state (m-13/TASK-123): must run before the phase
# loop below ever starts - specifically before 01_bootstrap_asdf.sh, the
# first phase able to install asdf or create its data dir. Any later point
# would risk recording state THIS run itself already created as if it had
# pre-existed, which is exactly what uninstall (TASK-124) relies on this
# NOT doing.
lt_snapshot_prior_asdf_state  # ---- 6

# Each phase runs as its OWN `sh` process (not sourced) — this is what
# makes them independent: none of them can accidentally rely on a variable
# or exported PATH change that only happened in a sibling phase's process.
# run_phase (not a plain `sh "$SCRIPT_DIR/$phase"` call), so the INT/TERM
# trap above can actually interrupt a phase mid-flight — see run_phase's
# own comment in lib.sh for why a synchronous call can't be.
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
# DRY_RUN-aware (found during a UX pass, m-6/TASK-94.3): every write below
# this point was only ever previewed under --dry-run, so a plain "Done" here
# would misreport a no-op run as a real completed install.
if [ "$DRY_RUN" = "true" ]; then
  printf '%s\n' "Dry run complete. Nothing was actually installed or changed."
else
  printf '%s%s\n' "Done. Run 'source ~/.zshrc' (or open a new terminal)" \
    " to pick up the PATH changes."
fi

# ======== 노트 ========
# 1 실행 시작 전에 배타 잠금
#   설명: install과 uninstall이 같은 asdf/Homebrew 상태를 바꾸므로 같은 잠금을 공유해 서로 경합하지 않게 한다. EXIT trap은 한 개뿐이라 아래에서 SELECTION_FILE 정리와 합쳐 다시 건다.
#   관련: acquire_lock (scripts/lib.sh), TASK-84
# 2 INT/TERM은 EXIT와 별도 trap 슬롯
#   설명: Ctrl-C에 handle_interrupt가 exit 130을 호출하고, 그러면 EXIT trap이 정리와 잠금 해제를 한다. 둘이 서로 덮어쓰지 않는다.
#   관련: TASK-90, handle_interrupt (scripts/lib.sh)
# 3 최소 여유 공간 5GB 사전 점검
#   설명: Homebrew와 런타임 컴파일 도중 디스크가 차서 반쯤 설치된 상태로 끝나는 일을 막는다. dry-run에서는 건너뛴다.
# 4 언어 선택 결과는 stdout의 파일 경로 하나
#   설명: 00_select.sh는 stdout에 경로만 쓰므로 명령 치환으로 받는다. if 안에 넣어 실패를 set -e가 아닌 명시적 분기로 처리한다.
#   관련: scripts/install/00_select.sh
# 5 EXIT trap 합치기
#   설명: 어느 phase에서 실패해도 선택 임시 파일이 남지 않게 한다. 앞서 건 잠금 해제 trap을 교체하므로 release_lock도 함께 넣는다.
# 6 스냅샷은 phase 루프 시작 전에
#   설명: 01_bootstrap_asdf.sh가 asdf를 설치하기 전이어야 이 실행이 만든 상태를 "원래 있던 것"으로 잘못 기록하지 않는다. 제거(TASK-124)가 이 기록에 의존한다.
#   관련: TASK-123, decision-6
# 7 phase마다 별도 프로세스
#   설명: source하지 않고 각자 sh 프로세스로 실행해 서로의 변수·PATH 변경에 기대지 못하게 한다. run_phase를 써야 INT/TERM trap이 phase 도중에도 동작한다.
#   관련: run_phase (scripts/lib.sh)

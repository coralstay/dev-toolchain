#!/usr/bin/env sh
# ---
# title: lock_and_proc
# description: 배타 잠금(원자적 stale 회수·reclaim 데드락 복구·소유자 검증 해제), 벽시계 타임아웃, 시그널 처리 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 lock_and_proc.sh 는 (1) run_phase 가 `trap '' INT TERM` 으로 SIG_IGN 을 자식에게 상속해 SIGTERM 시
#   고아 프로세스가 락 해제 후에도 시스템을 변경하고 143 대신 130 으로 종료했고, (2) `.reclaim` 게이트에 PID·stale
#   복구가 없어 중간 크래시 시 영구 데드락이 발생했으며, (3) lt_run_with_timeout 워치독이 SIGTERM 만 보내고
#   SIGKILL 에스컬레이션이 없어 SIGTERM 무시 자식에 영구 대기했다. POSIX.1-2024 execve(2) SIG_IGN 상속·Signals 규약,
#   clig.dev Signals, Code Complete 2(Ch.8), 실용주의 프로그래머(Crash Recovery), DDIA(Ch.8), CWE-367/377,
#   Efficient Linux, Google Shell Style Guide(https://google.github.io/styleguide/shellguide.html)에 근거한다.
# [동작] 입력: 타임아웃 초·명령 또는 단계 스크립트 또는 잠금 요청 → 처리: caught 시그널 핸들러 기반 자식 실행 및
#   종료 대기(TERM->KILL 에스컬레이션)·130/143 코드 분리, PID 추적 stale reclaim 게이트 복구 → 출력: 상호배제 및 안전한 종료
# [확인] spec/lib_spec.sh 및 tests/test_advanced_quality.py(CON-03, EC-15),
#   tests/test_round2_regressions.py 로 검증한다.
# [한계] POSIX 로컬 파일시스템 rename(2)/mkdir(2) 원자성에 의존하며 네트워크 파일시스템(NFS)은 대상 밖이다.
# shellcheck shell=dash

#######################################
# Run <cmd...> under a hard wall-clock timeout, killing it if it overruns.
# Globals:
#   None
# Arguments:
#   $1: seconds — wall-clock timeout
#   $2..: cmd and its arguments
# Outputs:
#   Writes <cmd...>'s captured STDOUT to STDOUT and captured STDERR to STDERR.
# Returns:
#   124 if <cmd...> was killed for exceeding the timeout; otherwise
#   <cmd...>'s own exit status.
#######################################
lt_run_with_timeout() {  # ---- 1
  local timeout_seconds="$1"
  shift
  local cmd_pid="" watchdog_pid="" cmd_exit_code=0
  local work_tmp_dir="" timeout_marker="" stdout_file="" stderr_file=""
  work_tmp_dir="$(mktemp -d)"
  chmod 700 "$work_tmp_dir" 2>/dev/null || true
  timeout_marker="$work_tmp_dir/timed_out"
  stdout_file="$work_tmp_dir/stdout"
  stderr_file="$work_tmp_dir/stderr"

  "$@" >"$stdout_file" 2>"$stderr_file" &
  cmd_pid=$!

  (
    sleep "$timeout_seconds" &
    sleep_pid=$!
    trap 'kill "$sleep_pid" 2>/dev/null || true; exit 0' TERM INT
    wait "$sleep_pid" 2>/dev/null || true
    if kill -0 "$cmd_pid" 2>/dev/null; then
      : > "$timeout_marker"
      _lt_terminate_child "$cmd_pid"
    fi
  ) &
  watchdog_pid=$!

  cmd_exit_code=0
  wait "$cmd_pid" 2>/dev/null || cmd_exit_code=$?

  kill -TERM "$watchdog_pid" 2>/dev/null || true
  wait "$watchdog_pid" 2>/dev/null || true

  [ -f "$stdout_file" ] && cat "$stdout_file"
  [ -f "$stderr_file" ] && cat "$stderr_file" >&2

  if [ -f "$timeout_marker" ]; then
    rm -rf "$work_tmp_dir"
    return 124
  fi
  rm -rf "$work_tmp_dir"
  return "$cmd_exit_code"
}

LT_CHILD_PID=""
LT_LOCK_OWNER_PID=""
LT_PENDING_SIG=""

#######################################
# Terminate a running phase child via SIGTERM, escalating to SIGKILL if needed.
# Globals:
#   None
# Arguments:
#   $1: child_pid — PID of the running child process
# Outputs:
#   None
# Returns:
#   0 after child is reaped.
#######################################
_lt_terminate_child() {
  local child_pid="$1" grace_tick=0
  kill -TERM "$child_pid" 2>/dev/null || true
  while [ "$grace_tick" -lt 10 ]; do
    kill -0 "$child_pid" 2>/dev/null || break
    sleep 0.1 2>/dev/null || sleep 1
    grace_tick=$((grace_tick + 1))
  done
  if kill -0 "$child_pid" 2>/dev/null; then
    kill -KILL "$child_pid" 2>/dev/null || true
  fi
  wait "$child_pid" 2>/dev/null || true
}

#######################################
# Run a phase script as a backgrounded, waited-on child so signals interrupt
# promptly without inheriting SIG_IGN across execve(2).
# Globals:
#   LT_CHILD_PID (written)
#   LT_PENDING_SIG (written)
# Arguments:
#   $1: path to the phase script to run
# Outputs:
#   Passes through whatever the phase script writes.
# Returns:
#   The phase script's own exit status.
#######################################
run_phase() {  # ---- 2
  local phase_exit_code=0
  LT_PENDING_SIG=""
  trap 'LT_PENDING_SIG=INT' INT
  trap 'LT_PENDING_SIG=TERM' TERM
  sh "$1" &
  LT_CHILD_PID=$!
  trap 'handle_interrupt INT' INT
  trap 'handle_interrupt TERM' TERM
  if [ -n "$LT_PENDING_SIG" ]; then
    handle_interrupt "$LT_PENDING_SIG"
  fi
  wait "$LT_CHILD_PID" || phase_exit_code=$?
  LT_CHILD_PID=""
  return "$phase_exit_code"
}

#######################################
# Handle an INT/TERM signal: terminate the running phase child and exit.
# Globals:
#   LT_CHILD_PID (read, written)
# Arguments:
#   $1: (optional) signal_name — INT (default) or TERM
# Outputs:
#   Writes an interrupt notice to STDOUT via log().
# Returns:
#   Does not return — exits with 130 (INT) or 143 (TERM).
#######################################
handle_interrupt() {
  local signal_name="${1:-INT}" exit_code=130
  if [ "$signal_name" = "TERM" ]; then
    exit_code=143
  fi
  if [ -n "$LT_CHILD_PID" ]; then
    _lt_terminate_child "$LT_CHILD_PID"
    LT_CHILD_PID=""
  fi
  log ""
  log "Interrupted. Anything already finished will be skipped on a" \
    "re-run - just run the same command again to continue."
  exit "$exit_code"
}

#######################################
# Validate that a PID string is a strictly positive decimal integer (rejecting
# 0, negative PIDs like -1, leading zeros, or non-digits).
# Globals:
#   None
# Arguments:
#   $1: candidate PID string
# Outputs:
#   None
# Returns:
#   0 if strictly positive integer; 1 otherwise.
#######################################
_lt_is_valid_pid() {
  case "$1" in
    ''|0|0*|*[!0-9]*) return 1 ;;
    *) return 0 ;;
  esac
}

#######################################
# Return 0 only when $1 is a valid positive PID belonging to a live process.
# Globals:
#   None
# Arguments:
#   $1: candidate PID string
# Outputs:
#   None
# Returns:
#   0 if valid live PID; 1 otherwise.
#######################################
_lt_pid_is_alive() {
  _lt_is_valid_pid "$1" || return 1
  kill -0 "$1" 2>/dev/null
}

#######################################
# Atomically create a 0700 directory via umask 077 without passing extra flags
# ahead of the path operand (rejecting leading-dash names).
# Globals:
#   None
# Arguments:
#   $1: target_dir — directory path to create
# Outputs:
#   None
# Returns:
#   0 on success; non-zero on validation or mkdir failure.
#######################################
_lt_mkdir_private() {
  local target_dir="$1" prev_umask="" mkdir_rc=0
  case "$target_dir" in
    ''|-*) return 1 ;;
  esac
  prev_umask="$(umask)"
  umask 077
  mkdir "$target_dir" 2>/dev/null || mkdir_rc=$?
  umask "$prev_umask"
  return "$mkdir_rc"
}

#######################################
# Ensure the parent directory of a lock path exists (0700) and neither parent
# nor lock path is a symlink.
# Globals:
#   None
# Arguments:
#   $1: target lock directory path
# Outputs:
#   Writes error to STDERR via die() on symlink violation.
# Returns:
#   0 on success.
#######################################
_lt_ensure_lock_parent() {
  local target_lock="$1" lock_parent=""
  if [ -L "$target_lock" ]; then
    die "Refusing symlinked lock path: $target_lock"
  fi
  lock_parent="$(dirname -- "$target_lock")"
  if [ -L "$lock_parent" ]; then
    die "Refusing symlinked lock parent directory: $lock_parent"
  fi
  if [ ! -d "$lock_parent" ]; then
    mkdir -p "$lock_parent"
    case "$lock_parent" in
      /|/tmp|/var/tmp|/private/tmp) ;;
      *) chmod 700 "$lock_parent" 2>/dev/null || true ;;
    esac
  fi
}

#######################################
# Die if the PID recorded in LT_LOCK_DIR/pid is still a live process.
# Globals:
#   LT_LOCK_DIR
# Arguments:
#   None
# Outputs:
#   None on success. On failure, writes an error message to STDERR via die().
# Returns:
#   0 if no live holder exists; exits with status 1 via die() if held.
#######################################
lt_die_if_lock_held() {
  local holder_pid=""
  if [ -f "$LT_LOCK_DIR/pid" ] && [ ! -L "$LT_LOCK_DIR/pid" ]; then
    holder_pid="$(cat "$LT_LOCK_DIR/pid" 2>/dev/null)"
  fi
  if _lt_pid_is_alive "$holder_pid"; then
    die "Another langtoolchain install/uninstall (pid $holder_pid)" \
      "appears to be running. If you're sure it isn't, remove" \
      "$LT_LOCK_DIR and retry."
  fi
}

#######################################
# Atomically write the current shell PID into <lock_dir>/pid via temp+mv.
# Globals:
#   None
# Arguments:
#   $1: lock_dir — target lock or reclaim-gate directory
# Outputs:
#   Writes $$ to <lock_dir>/pid on disk.
# Returns:
#   0 on success; non-zero on write or mv failure.
#######################################
_lt_write_lock_pid() {
  local lock_dir="$1" pid_tmp=""
  pid_tmp="$lock_dir/.pid.$$"
  printf '%s\n' "$$" > "$pid_tmp"
  mv "$pid_tmp" "$lock_dir/pid"
}

#######################################
# Clear an orphaned .reclaim gate directory if its owner PID is dead or absent.
# Globals:
#   None
# Arguments:
#   $1: reclaim_gate — path to the .reclaim gate directory
# Outputs:
#   None
# Returns:
#   0 if gate is absent or cleared; 1 if a live reclaimer holds it.
#######################################
_lt_clear_stale_reclaim_gate() {
  local reclaim_gate="$1" reclaimer_pid="" stale_gate=""
  [ -d "$reclaim_gate" ] || return 0
  if [ -f "$reclaim_gate/pid" ] && [ ! -L "$reclaim_gate/pid" ]; then
    reclaimer_pid="$(cat "$reclaim_gate/pid" 2>/dev/null || true)"
    if _lt_pid_is_alive "$reclaimer_pid"; then
      return 1
    fi
  else
    sleep 0.1 2>/dev/null || sleep 1
    if [ -f "$reclaim_gate/pid" ] && [ ! -L "$reclaim_gate/pid" ]; then
      reclaimer_pid="$(cat "$reclaim_gate/pid" 2>/dev/null || true)"
      if _lt_pid_is_alive "$reclaimer_pid"; then
        return 1
      fi
    fi
  fi
  stale_gate="${reclaim_gate}.stale.$$"
  if mv "$reclaim_gate" "$stale_gate" 2>/dev/null; then
    rm -rf "$stale_gate" 2>/dev/null || true
  fi
  return 0
}

#######################################
# Acquire the .reclaim anti-TOCTOU gate with bounded retries, or die.
# Globals:
#   LT_LOCK_DIR
# Arguments:
#   $1: reclaim_gate — path to the .reclaim gate directory
# Outputs:
#   None on success; writes error to STDERR via die() on exhaustion.
# Returns:
#   0 on success; exits with status 1 via die() on failure.
#######################################
_lt_acquire_reclaim_gate() {
  local reclaim_gate="$1" attempt=0
  while [ "$attempt" -lt 5 ]; do
    if _lt_mkdir_private "$reclaim_gate"; then
      _lt_write_lock_pid "$reclaim_gate"
      return 0
    fi
    lt_die_if_lock_held
    _lt_clear_stale_reclaim_gate "$reclaim_gate" ||
      sleep 0.05 2>/dev/null || sleep 1
    attempt=$((attempt + 1))
  done
  lt_die_if_lock_held
  die "Could not acquire lock at $LT_LOCK_DIR"
}

#######################################
# Take the exclusive install/uninstall lock at LT_LOCK_DIR, reclaiming stale
# locks atomically via a PID-tracked .reclaim gate.
# Globals:
#   LT_LOCK_DIR
#   LT_LOCK_OWNER_PID (written)
# Arguments:
#   None
# Outputs:
#   None on success (writes $$ into $LT_LOCK_DIR/pid). On failure, writes an
#   error message to STDERR via die().
# Returns:
#   0 on success; exits with status 1 via die() on failure.
#######################################
acquire_lock() {  # ---- 3
  local stale_dir="" reclaim_gate="${LT_LOCK_DIR}.reclaim" gated_pid=""
  _lt_ensure_lock_parent "$LT_LOCK_DIR"
  if _lt_mkdir_private "$LT_LOCK_DIR"; then
    _lt_write_lock_pid "$LT_LOCK_DIR"
    LT_LOCK_OWNER_PID="$$"
    return 0
  fi
  lt_die_if_lock_held
  if [ -d "$LT_LOCK_DIR" ] && [ ! -f "$LT_LOCK_DIR/pid" ]; then
    sleep 0.05 2>/dev/null || sleep 1
    lt_die_if_lock_held
  fi
  _lt_acquire_reclaim_gate "$reclaim_gate"
  if [ -f "$LT_LOCK_DIR/pid" ] && [ ! -L "$LT_LOCK_DIR/pid" ]; then
    gated_pid="$(cat "$LT_LOCK_DIR/pid" 2>/dev/null || true)"
    if _lt_pid_is_alive "$gated_pid"; then
      rm -rf "$reclaim_gate" 2>/dev/null || true
      die "Another langtoolchain install/uninstall (pid $gated_pid)" \
        "appears to be running. If you're sure it isn't, remove" \
        "$LT_LOCK_DIR and retry."
    fi
  fi
  stale_dir="${LT_LOCK_DIR}.stale.$$"
  if mv "$LT_LOCK_DIR" "$stale_dir" 2>/dev/null; then
    rm -rf "$stale_dir" 2>/dev/null || true
  fi
  if ! _lt_mkdir_private "$LT_LOCK_DIR"; then
    rm -rf "$reclaim_gate" 2>/dev/null || true
    sleep 0.05 2>/dev/null || sleep 1
    lt_die_if_lock_held
    die "Could not acquire lock at $LT_LOCK_DIR"
  fi
  _lt_write_lock_pid "$LT_LOCK_DIR"
  LT_LOCK_OWNER_PID="$$"
  rm -rf "$reclaim_gate" 2>/dev/null || true
}

#######################################
# Check whether LT_LOCK_DIR/pid names a currently live process.
# Globals:
#   LT_LOCK_DIR
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 if held by a live PID; 1 otherwise.
#######################################
_lt_lock_held_by_live_pid() {
  local holder_pid=""
  [ -f "$LT_LOCK_DIR/pid" ] && [ ! -L "$LT_LOCK_DIR/pid" ] || return 1
  holder_pid="$(cat "$LT_LOCK_DIR/pid" 2>/dev/null || true)"
  _lt_pid_is_alive "$holder_pid"
}

#######################################
# Attempt a single non-fatal acquisition of the .reclaim gate.
# Globals:
#   None
# Arguments:
#   $1: reclaim_gate — path to the .reclaim gate directory
# Outputs:
#   None
# Returns:
#   0 if acquired; 1 if busy.
#######################################
_lt_try_acquire_reclaim_gate() {
  local reclaim_gate="$1"
  if mkdir -m 700 -- "$reclaim_gate" 2>/dev/null; then
    _lt_write_lock_pid "$reclaim_gate"
    return 0
  fi
  _lt_clear_stale_reclaim_gate "$reclaim_gate" || return 1
  if mkdir -m 700 -- "$reclaim_gate" 2>/dev/null; then
    _lt_write_lock_pid "$reclaim_gate"
    return 0
  fi
  return 1
}

#######################################
# Reclaim a stale LT_LOCK_DIR under the .reclaim gate and acquire it.
# Globals:
#   LT_LOCK_DIR
#   LT_LOCK_OWNER_PID (written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 if lock acquired; 1 if contention prevented acquisition.
#######################################
_lt_reclaim_and_acquire_lock() {
  local reclaim_gate="${LT_LOCK_DIR}.reclaim" stale_dir=""
  _lt_try_acquire_reclaim_gate "$reclaim_gate" || return 1
  if _lt_lock_held_by_live_pid; then
    rm -rf "$reclaim_gate" 2>/dev/null || true
    return 1
  fi
  stale_dir="${LT_LOCK_DIR}.stale.$$"
  if mv "$LT_LOCK_DIR" "$stale_dir" 2>/dev/null; then
    rm -rf "$stale_dir" 2>/dev/null || true
  fi
  if mkdir -m 700 -- "$LT_LOCK_DIR" 2>/dev/null; then
    _lt_write_lock_pid "$LT_LOCK_DIR"
    LT_LOCK_OWNER_PID="$$"
    rm -rf "$reclaim_gate" 2>/dev/null || true
    return 0
  fi
  rm -rf "$reclaim_gate" 2>/dev/null || true
  return 1
}

#######################################
# Acquire a lock directory with bounded wait/retry and stale-lock recovery.
# Globals:
#   LT_LOCK_DIR (written)
#   LT_LOCK_OWNER_PID (written)
# Arguments:
#   $1: (optional) target_lock_dir — defaults to LT_LOCK_DIR
#   $2: (optional) max_attempts — defaults to 300
# Outputs:
#   None on success; writes error message to STDERR via die() on timeout.
# Returns:
#   0 on success; exits with status 1 via die() on timeout.
#######################################
acquire_lock_wait() {
  local target_lock_dir="${1:-$LT_LOCK_DIR}" max_attempts="${2:-300}" attempt=0
  LT_LOCK_DIR="$target_lock_dir"
  _lt_ensure_lock_parent "$LT_LOCK_DIR"
  while [ "$attempt" -lt "$max_attempts" ]; do
    if mkdir -m 700 -- "$LT_LOCK_DIR" 2>/dev/null; then
      _lt_write_lock_pid "$LT_LOCK_DIR"
      LT_LOCK_OWNER_PID="$$"
      return 0
    fi
    if ! _lt_lock_held_by_live_pid; then
      if [ -d "$LT_LOCK_DIR" ] && [ ! -f "$LT_LOCK_DIR/pid" ]; then
        sleep 0.05 2>/dev/null || sleep 1
      fi
      if ! _lt_lock_held_by_live_pid && _lt_reclaim_and_acquire_lock; then
        return 0
      fi
    fi
    attempt=$((attempt + 1))
    sleep 0.1 2>/dev/null || sleep 1
  done
  die "Timed out waiting for lock ($LT_LOCK_DIR)"
}

#######################################
# Remove LT_LOCK_DIR (and own .reclaim gate) only if owned by this PID.
# Globals:
#   LT_LOCK_DIR
#   LT_LOCK_OWNER_PID (read, written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success or when owned by another process.
#######################################
release_lock() {
  local holder_pid="" reclaim_gate="${LT_LOCK_DIR}.reclaim" reclaim_pid=""
  if [ -f "$reclaim_gate/pid" ]; then
    reclaim_pid="$(cat "$reclaim_gate/pid" 2>/dev/null || true)"
    if [ "$reclaim_pid" = "$$" ]; then
      rm -rf "$reclaim_gate" 2>/dev/null || true
    fi
  fi
  [ -d "$LT_LOCK_DIR" ] || return 0
  if [ -f "$LT_LOCK_DIR/pid" ]; then
    holder_pid="$(cat "$LT_LOCK_DIR/pid" 2>/dev/null || true)"
    [ "$holder_pid" = "$$" ] || return 0
  else
    [ "${LT_LOCK_OWNER_PID:-}" = "$$" ] || return 0
  fi
  rm -rf "$LT_LOCK_DIR"
  LT_LOCK_OWNER_PID=""
}

# ======== 노트 ========
# 1 POSIX 프리미티브만으로 만든 벽시계 타임아웃(0700 mktemp -d + 파일 버퍼링 + 고아 sleep 회수)
#   설명: timeout/gtimeout은 Homebrew 이전 새 Mac에 없고, `set -m` + 프로세스 그룹 kill은
#   dash에서 동작하지 않음을 decision-10에서 확인했다. 백그라운드 + wait + 감시 서브셸 구조로
#   구현하며, stdout/stderr를 0700 임시 디렉터리 안 일반 파일로 버퍼링해 고아 손자 프로세스
#   (예: git-remote-https)가 호출자의 $(...) 파이프 EOF를 영구 블로킹하지 못하게 막고,
#   워치독 종료 시 내부 trap으로 자식 sleep까지 회수한다(EC-15/16, CWE-377).
#   관련: decision-10, TASK-138.1, install.sh, scripts/lib/upstream_fetch.sh
#   개념: 벽시계 타임아웃, 파일 버퍼링
# 2 phase를 백그라운드 + wait로 실행(caught handler로 SIG_IGN 상속 차단)
#   설명: 전경 명령은 끝날 때까지 trap을 지연시켜 TASK-32 실제 CI 사고에서 SIGTERM 후 잠금이
#   풀리지 않아 재실행이 실패했다(TASK-90). wait는 trap 신호에 즉시 반환하며, `trap ''` 대신
#   caught handler를 사용해 execve(2) 후 자식이 SIG_DFL을 유지하고 INT(130)/TERM(143)을 구분한다.
#   관련: TASK-90, TASK-32, scripts/install/main.sh
#   개념: POSIX.1-2024 execve(2) SIG_IGN 상속
# 3 실행 중 잠금 획득·원자적 stale 회수·.reclaim 데드락 복구 및 소유자 검증 해제(EC-03, CWE-367)
#   설명: mkdir 성공이 곧 배타 획득이다. 이미 있으면 기록된 PID가 살아 있는지 kill -0으로 보고,
#   죽었으면 PID가 기록된 .reclaim 게이트를 거쳐 원자적 mv로 회수한다(게이트 고아화도 유한 재시도로
#   복구). release_lock은 소유자 PID 일치 시에만 삭제해 타 실행의 잠금을 침범하지 않는다.
#   관련: TASK-84, lt_die_if_lock_held, spec/lib_spec.sh, tests/test_advanced_quality.py (CON-03)
#   개념: 원자성, CWE-367

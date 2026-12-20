#!/usr/bin/env sh
# ---
# title: install
# description: curl로 받아 실행하는 한 줄 설치 진입점으로, 서브커맨드 위임 및 핀 고정 원격 클론을 담당하는 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-19'
# ---
# [왜] 새 Mac 에서 언어 런타임을 깔 때 저장소를 먼저 받아 두지 않아도 한 줄로 시작할 진입점이 필요했다.
#   python3 가 아직 없을 수 있어 순수 POSIX sh 로 남기며(decision-19·24·26), 심링크 순환 무한루프(EC-04),
#   mktemp -u TOCTOU(EC-15, CWE-377), zsh 읽기전용 $status 충돌(EC-16), --help/--version 원격 클론 전 처리,
#   dash SIGINT/SIGTERM 시 $WORKDIR 누수, 원격 URL/BRANCH 옵션 주입(CWE-88), SIGTERM 무시 자식 행을
#   POSIX.1-2024 trap·Guideline 10(`--`)·Signals·clig.dev·Code Complete 2(Ch.8)·Efficient Linux·
#   Google Shell Style Guide(https://google.github.io/styleguide/shellguide.html) 기준으로 보강한다.
# [동작] 입력: curl | sh 실행 또는 로컬 CLI 서브커맨드(status/sync/workspace/runtime/--version) → 처리:
#   SYMLOOP_MAX=40 가드 심링크 해석 후 로컬 위임 또는 0700 임시 디렉터리 타임아웃 제어 핀 클론 →
#   출력: 위임 대상의 출력 및 종료 코드
# [확인] spec/entrypoints_spec.sh · main_entrypoints_spec.sh · repo_override_spec.sh 및
#   tests/test_advanced_quality.py(EC-04/EC-15/EC-16/DIF-02)로 검증한다.
# [한계] 내려받기 · 위임만 한다(실제 로직은 scripts/install/ · scripts/toolchain/ · scripts/runtime/).
set -eu

readonly REPO_URL="${LANGTOOLCHAIN_REPO_URL:-https://github.com/coralstay/dev-toolchain.git}"
_lt_default_branch="108188739d7cf493981a1cdb89789612d2790b5a"  # ---- 1
readonly BRANCH="${LANGTOOLCHAIN_BRANCH:-$_lt_default_branch}"
readonly CLI_VERSION="1.0.0"

# Resolve $0 symlinks with POSIX SYMLOOP_MAX guard (EC-04) and broken-link check.
SELF_PATH="$0"
SELF_DIR=""
if [ -n "$SELF_PATH" ] &&
   { [ -f "$SELF_PATH" ] || [ -h "$SELF_PATH" ]; }; then  # ---- 2
  _lt_hop_count=0
  _lt_prev_parent=""
  _lt_link_dir=""
  while [ -h "$SELF_PATH" ]; do
    _lt_hop_count=$((_lt_hop_count + 1))
    if [ "$_lt_hop_count" -gt 40 ]; then
      printf '%s\n' "ERROR: symlink loop detected while resolving $0" >&2
      exit 1
    fi
    _lt_link_val="$(readlink -- "$SELF_PATH")"
    case "$_lt_link_val" in
      /*)
        SELF_PATH="$_lt_link_val"
        ;;
      *)
        case "$SELF_PATH" in
          */*) _lt_parent="${SELF_PATH%/*}" ;;
          *)   _lt_parent="." ;;
        esac
        [ -n "$_lt_parent" ] || _lt_parent="/"
        if [ "$_lt_parent" != "$_lt_prev_parent" ]; then
          if [ ! -d "$_lt_parent" ]; then
            printf '%s\n' \
              "ERROR: broken symlink parent directory: $_lt_parent" >&2
            exit 1
          fi
          _lt_link_dir="$(cd -P -- "$_lt_parent" && pwd)"
          _lt_prev_parent="$_lt_parent"
        fi
        SELF_PATH="$_lt_link_dir/$_lt_link_val"
        ;;
    esac
  done
  if [ ! -f "$SELF_PATH" ]; then
    printf '%s\n' "ERROR: broken symlink target does not exist: $SELF_PATH" >&2
    exit 1
  fi
  SELF_DIR="$(cd -P -- "$(dirname -- "$SELF_PATH")" && pwd)"
fi
readonly SELF_PATH
readonly SELF_DIR

if [ -n "$SELF_DIR" ] && [ -d "$SELF_DIR/scripts/install" ]; then
  case "${1:-}" in
    --version|-V)
      printf '%s\n' "dev-toolchain $CLI_VERSION"
      exit 0
      ;;
    status|--status|current|--current|project|--project|sync|--sync| \
    help|--help|-h)
      exec sh "$SELF_DIR/scripts/oss_sync.sh" "$@"
      ;;
    workspace|--workspace)
      shift
      exec python3 "$SELF_DIR/scripts/workspace.py" "$@"
      ;;
    runtime|--runtime)
      shift
      exec python3 "$SELF_DIR/scripts/runtime" "$@"
      ;;
    pr|--pr)
      shift
      exec python3 "$SELF_DIR/scripts/pr.py" "$@"
      ;;
    formal|--formal)
      shift
      exec python3 "$SELF_DIR/scripts/formal.py" "$@"
      ;;
  esac
  exec sh "$SELF_DIR/scripts/install/main.sh" "$@"  # ---- 3
fi

# Support --help and --version before remote git clone (clig.dev Help Precedence).
_lt_end_opts=false
for _lt_arg in "$@"; do
  if [ "$_lt_end_opts" = "true" ]; then
    break
  fi
  case "$_lt_arg" in
    --) _lt_end_opts=true ;;
    -h|--help|help)
      printf '%s%s\n' \
        "사용법 (Usage): dev-toolchain [--dry-run] [--all] [--yes] " \
        "[--local[=DIR]] [-h|--help] [-V|--version]"
      printf '%s\n' "  --dry-run      실제 변경 없이 설치 예정 동작만 미리보기"
      printf '%s\n' "  --all          언어 선택 화면 건너뛰고 .tool-versions 전체 선택"
      printf '%s\n' "  --yes          최종 설치 확인 프롬프트 생략"
      printf '%s\n' "  --local[=DIR]  전역(~/.tool-versions) 대신 DIR 에 버전 고정"
      printf '%s\n' "  -h, --help     이 도움말 출력"
      printf '%s\n' "  -V, --version  버전 정보 출력"
      exit 0
      ;;
    -V|--version)
      printf '%s\n' "dev-toolchain $CLI_VERSION"
      exit 0
      ;;
  esac
done

#######################################
# Redact URI userinfo credentials (`scheme://user:pass@host/...` -> `scheme://***@host/...`)
# per RFC 3986 §3.2.1 before logging URLs to STDERR (CWE-532).
# Globals:
#   None
# Arguments:
#   $1: candidate URL string
# Outputs:
#   Writes the redacted URL to STDOUT.
# Returns:
#   0 on success.
#######################################
_lt_redact_url() {
  case "$1" in
    *://*/*)
      _lt_r_scheme="${1%%://*}://"
      _lt_r_rest="${1#*://}"
      _lt_r_auth="${_lt_r_rest%%/*}"
      _lt_r_path="/${_lt_r_rest#*/}"
      case "$_lt_r_auth" in
        *@*)
          printf '%s***@%s%s\n' \
            "$_lt_r_scheme" "${_lt_r_auth##*@}" "$_lt_r_path"
          ;;
        *)   printf '%s\n' "$1" ;;
      esac
      ;;
    *://*)
      _lt_r_scheme="${1%%://*}://"
      _lt_r_auth="${1#*://}"
      case "$_lt_r_auth" in
        *@*) printf '%s***@%s\n' "$_lt_r_scheme" "${_lt_r_auth##*@}" ;;
        *)   printf '%s\n' "$1" ;;
      esac
      ;;
    *)
      printf '%s\n' "$1"
      ;;
  esac
}

#######################################
# Validate REPO_URL against CWE-88 option injection and cleartext/unsafe schemes.
# Globals:
#   None
# Arguments:
#   $1: candidate remote repository URL
# Outputs:
#   Writes a redacted error message to STDERR on violation.
# Returns:
#   0 if safe and supported; 1 otherwise.
#######################################
_lt_validate_repo_url() {
  _lt_safe_url="$(_lt_redact_url "$1")"
  case "$1" in
    ''|-*|*[[:space:]]*|*[[:cntrl:]]*|*::*)
      printf '%s\n' "ERROR: unsafe LANGTOOLCHAIN_REPO_URL: $_lt_safe_url" >&2
      return 1
      ;;
    https://*|ssh://*|git@*:*|file://*)
      return 0
      ;;
    /*)
      case "/$1/" in
        */../*)
          printf '%s\n' \
            "ERROR: unsafe LANGTOOLCHAIN_REPO_URL traversal: $_lt_safe_url" >&2
          return 1
          ;;
      esac
      return 0
      ;;
    *)
      printf '%s\n' \
        "ERROR: unsupported LANGTOOLCHAIN_REPO_URL scheme: $_lt_safe_url" >&2
      return 1
      ;;
  esac
}

#######################################
# Validate BRANCH ref against CWE-88 option injection, traversal, and git
# refspec metacharacters (`:`, `+`, `*`, `?`, `[`, `^`, `~`, `\`, `@{`).
# Globals:
#   None
# Arguments:
#   $1: candidate git commit SHA, tag, or branch ref
# Outputs:
#   Writes an error message to STDERR on violation.
# Returns:
#   0 if safe; 1 otherwise.
#######################################
_lt_validate_branch() {
  case "$1" in
    ''|-*|+*|*..*|*:*|*\**|*\?*|*\[*|*^*|*~*|*\\*|*"@{"*)
      printf '%s\n' "ERROR: unsafe LANGTOOLCHAIN_BRANCH: $1" >&2
      return 1
      ;;
    /*|*/|*//*|*.lock|*[[:space:]]*|*[[:cntrl:]]*)
      printf '%s\n' "ERROR: unsafe LANGTOOLCHAIN_BRANCH: $1" >&2
      return 1
      ;;
    *)
      return 0
      ;;
  esac
}

_lt_validate_repo_url "$REPO_URL" || exit 1
_lt_validate_branch "$BRANCH" || exit 1

command -v git >/dev/null 2>&1 || {
  printf '%s%s\n' "ERROR: git is required for the one-line installer (macOS " \
    "ships it with Xcode Command Line Tools)." >&2
  exit 1
}

if [ -n "${LANGTOOLCHAIN_REPO_URL:-}" ] ||
   [ -n "${LANGTOOLCHAIN_BRANCH:-}" ]; then
  _lt_redacted_repo_url="$(_lt_redact_url "$REPO_URL")"
  printf '%s%s%s%s%s\n' \
    "WARNING: LANGTOOLCHAIN_REPO_URL/LANGTOOLCHAIN_BRANCH override detected " \
    "(REPO_URL=$_lt_redacted_repo_url, BRANCH=$BRANCH) — this source " \
    "has not been reviewed or pinned by this tool. Only use this to test " \
    "your own fork/branch." "" >&2
fi

WORKDIR="$(mktemp -d)"
chmod 700 "$WORKDIR" 2>/dev/null || true
readonly WORKDIR
_lt_clone_pid=""
_lt_fetch_pid=""
_lt_watchdog_pid=""

#######################################
# Terminate any active child/watchdog processes and delete WORKDIR on exit.
# Globals:
#   WORKDIR
#   _lt_clone_pid (read, written)
#   _lt_fetch_pid
#   _lt_watchdog_pid
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
# shellcheck disable=SC2329
_lt_cleanup_workdir() {
  if [ -n "${_lt_clone_pid:-}" ]; then
    kill -TERM "$_lt_clone_pid" 2>/dev/null || true
    wait "$_lt_clone_pid" 2>/dev/null || true
    _lt_clone_pid=""
  fi
  if [ -n "${_lt_fetch_pid:-}" ]; then
    kill -TERM "$_lt_fetch_pid" 2>/dev/null || true
  fi
  if [ -n "${_lt_watchdog_pid:-}" ]; then
    kill -TERM "$_lt_watchdog_pid" 2>/dev/null || true
  fi
  rm -rf "$WORKDIR"
}

trap '_lt_cleanup_workdir' EXIT  # ---- 4
trap '_lt_cleanup_workdir; exit 130' INT
trap '_lt_cleanup_workdir; exit 143' TERM

readonly CLONE_FETCH_TIMEOUT="${LANGTOOLCHAIN_CLONE_TIMEOUT:-30}"  # ---- 5

#######################################
# Kill active git fetch and watchdog processes and remove the timeout dir.
# Globals:
#   _lt_fetch_pid
#   _lt_watchdog_pid
#   _lt_timeout_dir
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
# shellcheck disable=SC2329
_lt_abort_fetch() {
  kill "${_lt_fetch_pid:-}" "${_lt_watchdog_pid:-}" 2>/dev/null || true
  rm -rf "${_lt_timeout_dir:-}"
}

#######################################
# Run `git fetch --depth 1 origin <ref>` under a hard wall-clock timeout.
# Pure POSIX sh (no `local`, no `$status`, 0700 mktemp -d inside WORKDIR).
# Globals:
#   WORKDIR
#   CLONE_FETCH_TIMEOUT
#   _lt_fetch_pid (written)
#   _lt_watchdog_pid (written)
# Arguments:
#   $1: git commit SHA, tag, or branch ref to fetch
# Outputs:
#   Passes through git fetch output.
# Returns:
#   124 if timed out; otherwise git fetch's own exit status.
#######################################
clone_fetch_with_timeout() {
  _lt_ref="$1"
  _lt_timeout_dir="$(mktemp -d "$WORKDIR/timeout.XXXXXX")"
  chmod 700 "$_lt_timeout_dir" 2>/dev/null || true
  _lt_timeout_marker="$_lt_timeout_dir/timed_out"
  trap '_lt_abort_fetch; exit 130' INT
  trap '_lt_abort_fetch; exit 143' TERM
  GIT_ALLOW_PROTOCOL="https:ssh:file" \
    GIT_CONFIG_COUNT=1 \
    GIT_CONFIG_KEY_0="protocol.ext.allow" \
    GIT_CONFIG_VALUE_0="never" \
    git fetch -q --depth 1 -- origin "$_lt_ref" &
  _lt_fetch_pid=$!
  (
    sleep "$CLONE_FETCH_TIMEOUT" &
    _lt_sleep_pid=$!
    trap 'kill "$_lt_sleep_pid" 2>/dev/null || true; exit 0' TERM INT
    wait "$_lt_sleep_pid" 2>/dev/null || true
    if kill -0 "$_lt_fetch_pid" 2>/dev/null; then
      : > "$_lt_timeout_marker"
      kill -TERM "$_lt_fetch_pid" 2>/dev/null || true
      _lt_grace_tick=0
      while [ "$_lt_grace_tick" -lt 10 ]; do
        kill -0 "$_lt_fetch_pid" 2>/dev/null || break
        sleep 0.1 2>/dev/null || sleep 1
        _lt_grace_tick=$((_lt_grace_tick + 1))
      done
      if kill -0 "$_lt_fetch_pid" 2>/dev/null; then
        kill -KILL "$_lt_fetch_pid" 2>/dev/null || true
      fi
    fi
  ) &
  _lt_watchdog_pid=$!
  _lt_fetch_exit_code=0
  wait "$_lt_fetch_pid" || _lt_fetch_exit_code=$?
  kill -TERM "$_lt_watchdog_pid" 2>/dev/null || true
  wait "$_lt_watchdog_pid" 2>/dev/null || true
  _lt_fetch_pid=""
  _lt_watchdog_pid=""
  if [ -f "$_lt_timeout_marker" ]; then
    rm -rf "$_lt_timeout_dir"
    return 124
  fi
  rm -rf "$_lt_timeout_dir"
  return "$_lt_fetch_exit_code"
}

#######################################
# Shallow-fetch and checkout a pinned ref into WORKDIR/langtoolchain.
# Globals:
#   WORKDIR
#   REPO_URL
# Arguments:
#   $1: git commit SHA, tag, or branch ref to check out
# Outputs:
#   None (quiet git commands).
# Returns:
#   0 on success; non-zero on git or timeout failure.
#######################################
clone_pinned() {
  rm -rf "$WORKDIR/langtoolchain"
  mkdir -p "$WORKDIR/langtoolchain"
  cd "$WORKDIR/langtoolchain" &&
  git init -q &&
  git remote add -- origin "$REPO_URL" &&
  clone_fetch_with_timeout "$1" &&
  git checkout -q FETCH_HEAD  # ---- 6
}

#######################################
# Run one backgrounded clone_pinned attempt so INT/TERM traps fire promptly.
# Globals:
#   _lt_clone_pid (written)
# Arguments:
#   $1: git commit SHA, tag, or branch ref to clone
# Outputs:
#   Suppresses clone output.
# Returns:
#   Exit status of clone_pinned.
#######################################
run_clone_attempt() {
  _lt_clone_rc=0
  clone_pinned "$1" >/dev/null 2>&1 &
  _lt_clone_pid=$!
  wait "$_lt_clone_pid" || _lt_clone_rc=$?
  _lt_clone_pid=""
  return "$_lt_clone_rc"
}

CLONE_ATTEMPT=1
until run_clone_attempt "$BRANCH"; do  # ---- 7
  if [ "$CLONE_ATTEMPT" -ge 3 ]; then
    printf '%s\n' "ERROR: git clone failed after $CLONE_ATTEMPT attempts." >&2
    exit 1
  fi
  printf '%s\n' "git clone failed (attempt $CLONE_ATTEMPT/3) — retrying..." >&2
  sleep $((CLONE_ATTEMPT * 5)) &
  _lt_clone_pid=$!
  wait "$_lt_clone_pid" || true
  _lt_clone_pid=""
  CLONE_ATTEMPT=$((CLONE_ATTEMPT + 1))
done
_lt_main_rc=0
sh "$WORKDIR/langtoolchain/scripts/install/main.sh" "$@" &  # ---- 8
_lt_clone_pid=$!
wait "$_lt_clone_pid" || _lt_main_rc=$?
_lt_clone_pid=""
exit "$_lt_main_rc"

# ======== 노트 ========
# 1 실행할 커밋 SHA를 상수로 고정
#   설명: curl|sh가 부동 브랜치(main)가 아니라 특정 커밋을 실행하도록 BRANCH 기본값을 SHA로 못 박는다.
#   관련: decision-1, TASK-117.1, docs/download-integrity-techniques.md
#   개념: 핀(pin), 재현성
# 2 로컬 클론 실행과 curl|sh 실행 판별 + SYMLOOP_MAX 가드
#   설명: POSIX sh에는 BASH_SOURCE가 없어 $0이 실제 파일/심링크인지로 구분하며, 최대 40홉 카운터로 순환 심링크 무한루프를 차단한다(POSIX.1-2024 ELOOP, EC-04).
#   관련: scripts/install/main.sh
# 3 로컬 클론이면 네트워크 없이 바로 위임
#   설명: 이미 디스크에 저장소가 있으면 exec로 프로세스를 대체해 남는 셸 없이 실행한다.
# 4 임시 디렉터리 정리 trap
#   설명: 성공·오류·Ctrl-C 어느 경로로 끝나도 임시 clone을 지운다.
# 5 git fetch 벽시계 타임아웃(0700 mktemp -d + 고아 sleep 회수)
#   설명: mktemp -u(CWE-377) 대신 전용 0700 디렉터리 마커를 쓰고, 워치독 종료 시 자식 sleep 까지 회수한다(EC-15, EC-16).
#   관련: decision-10, TASK-145.3, scripts/lib/lock_and_proc.sh
# 6 SHA 고정 가져오기 관용구의 마지막 단계
#   설명: init, remote add, fetch <ref>, checkout FETCH_HEAD 순서는 SHA·태그·브랜치를 동일하게 다룬다.
#   관련: TASK-117.1
# 7 clone 재시도 루프
#   설명: 일시적 네트워크 오류를 최대 3회 재시도하고 5초 단위로 늘려 쉰다.
#   관련: TASK-88
# 8 exec 대신 백그라운드 + wait 로 호출하는 이유
#   설명: trap EXIT·INT·TERM 이 즉시 동작해 $WORKDIR 와 자식을 정리하도록 exec 대신
#   `sh ... &` 로 실행한 뒤 `wait "$_lt_clone_pid" || _lt_main_rc=$?` 로 종료 코드를 포착해
#   `exit "$_lt_main_rc"` 로 그대로 전달한다.

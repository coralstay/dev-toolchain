#!/usr/bin/env sh
# ---
# title: core
# description: 설치·제거 단계가 공유하는 기본 상수·로깅·재시도·여유공간·경로·버전 유틸리티 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 2,221줄 모놀리스 scripts/lib.sh 를 켄트 벡(Tidy First)과 마틴 파울러(리팩터링 2판 Extract Module)
#   원칙으로 5개 응집 모듈로 분할하며, CRLF 입력, dash 미초기화 local, set -f 누락 글로빙,
#   고정 문자열 키 조회, df -Pk 공백 마운트 경로 처리(POSIX.1-2024 df -P), XDG 상태 경로 준수
#   (https://specifications.freedesktop.org/basedir-spec/latest/), 공유 /tmp 대신 XDG 상태 디렉터리 기본 락,
#   lt_report 0700/0600 권한·심링크 차단(CWE-59/732, 굳코드 배드코드 Ch.4)을 일괄 정비한다
#   (Code Complete 2 Ch.8, Efficient Linux, Google Shell Style Guide
#   https://google.github.io/styleguide/shellguide.html, docs/shell-style-guide.md).
# [동작] 입력: scripts/lib.sh 를 통한 source → 처리: 부작용 없는 공용 상수·핵심 POSIX 함수 정의 →
#   출력: 각 단계 스크립트에서 호출 가능한 공용 함수 집합
# [확인] spec/lib_spec.sh(sh · dash) 및 tests/test_advanced_quality.py(DIF-02 다중 셸 차분)로 검증한다.
# [한계] POSIX sh + local(dash/bash/zsh 지원, decision-19) 기반이며 Python 이관(DRAFT-19) 과도기 모듈이다.
# shellcheck shell=dash

DRY_RUN="${DRY_RUN:-false}"

# shellcheck disable=SC2034
readonly LT_BUILD_DEPS="openssl@3 readline sqlite3 xz zlib tcl-tk"  # ---- 1

#######################################
# Print Homebrew's install prefix for the current CPU architecture.
# Globals:
#   None
# Arguments:
#   None
# Outputs:
#   Writes the Homebrew prefix path to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_homebrew_prefix() {  # ---- 2
  case "$(uname -m)" in
    arm64) echo "/opt/homebrew" ;;  # Apple Silicon
    *)     echo "/usr/local" ;;     # Intel
  esac
}

readonly LT_ASDF_DATA_DIR_NAME=".asdf"
readonly LT_ASDF_DATA_DIR_DEFAULT="${HOME:-}/$LT_ASDF_DATA_DIR_NAME"

#######################################
# Print the effective asdf data directory without modifying PATH.
# Globals:
#   ASDF_DATA_DIR
#   LT_ASDF_DATA_DIR_DEFAULT
# Arguments:
#   None
# Outputs:
#   Writes the effective asdf data directory path to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_asdf_data_dir() {  # ---- 3
  echo "${ASDF_DATA_DIR:-$LT_ASDF_DATA_DIR_DEFAULT}"
}

readonly LT_RC_FILE_ZSH=".zshrc"
readonly LT_RC_FILE_BASH=".bash_profile"
readonly LT_RC_FILE_BASH_INTERACTIVE=".bashrc"
# shellcheck disable=SC2034
readonly LT_KNOWN_RC_FILES="$LT_RC_FILE_ZSH $LT_RC_FILE_BASH \
$LT_RC_FILE_BASH_INTERACTIVE"

# shellcheck disable=SC2034
readonly LT_LOCAL_PINS_FILE_NAME="langtoolchain-local-pins"

#######################################
# Print the XDG-compliant state directory for dev-toolchain.
# Globals:
#   XDG_STATE_HOME
#   HOME
#   TMPDIR
# Arguments:
#   None
# Outputs:
#   Writes the state directory path to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_xdg_state_dir() {
  case "${XDG_STATE_HOME:-}" in
    /*) printf '%s/dev-toolchain\n' "$XDG_STATE_HOME" ;;
    *)  printf '%s/.local/state/dev-toolchain\n' "${HOME:-${TMPDIR:-/tmp}}" ;;
  esac
}

#######################################
# Print the XDG-compliant cache directory for dev-toolchain.
# Globals:
#   XDG_CACHE_HOME
#   HOME
#   TMPDIR
# Arguments:
#   None
# Outputs:
#   Writes the cache directory path to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_xdg_cache_dir() {
  case "${XDG_CACHE_HOME:-}" in
    /*) printf '%s/dev-toolchain\n' "$XDG_CACHE_HOME" ;;
    *)  printf '%s/.cache/dev-toolchain\n' "${HOME:-${TMPDIR:-/tmp}}" ;;
  esac
}

LT_LOCK_DIR="${LT_LOCK_DIR:-$(lt_xdg_state_dir)/langtoolchain.lock}"  # ---- 4
_LT_DEFAULT_REPORT_FILE="$(lt_xdg_state_dir)/report.log"
_LT_DEFAULT_PRIOR_STATE_FILE="$(lt_xdg_state_dir)/prior-asdf-state"
LT_REPORT_FILE="${LT_REPORT_FILE:-$_LT_DEFAULT_REPORT_FILE}"  # ---- 5
LT_PRIOR_STATE_FILE="${LT_PRIOR_STATE_FILE:-\
$_LT_DEFAULT_PRIOR_STATE_FILE}"  # ---- 6

#######################################
# Append one timestamped audit-trail line to LT_REPORT_FILE with 0700 dir /
# 0600 file permissions and symlink protection (CWE-59/732).
# Globals:
#   DRY_RUN
#   LT_REPORT_FILE
# Arguments:
#   $1: action label
#   $2: detail text
# Outputs:
#   None to STDOUT/STDERR. Appends "<timestamp> [<action>] <detail>" to
#   LT_REPORT_FILE (skipped entirely under DRY_RUN).
# Returns:
#   0 on success; 1 if target or parent directory is a symlink.
#######################################
lt_report() {
  [ "$DRY_RUN" = "true" ] && return 0
  local report_dir=""
  report_dir="$(dirname -- "$LT_REPORT_FILE")"
  if [ -L "$report_dir" ] || [ -L "$LT_REPORT_FILE" ]; then
    return 1
  fi
  mkdir -p "$report_dir"
  case "$report_dir" in
    /|/tmp|/var/tmp|/private/tmp) ;;
    *) chmod 700 "$report_dir" 2>/dev/null || true ;;
  esac
  if [ ! -e "$LT_REPORT_FILE" ]; then
    (
      umask 077
      : > "$LT_REPORT_FILE"
    )
  else
    chmod 600 "$LT_REPORT_FILE" 2>/dev/null || true
  fi
  [ -L "$LT_REPORT_FILE" ] && return 1
  printf '%s [%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" "$2" \
    >> "$LT_REPORT_FILE"
}

#######################################
# Snapshot whether asdf/its data dir/plugins pre-existed before this tool.
# Globals:
#   DRY_RUN
#   LT_PRIOR_STATE_FILE
# Arguments:
#   None
# Outputs:
#   None to STDOUT. Atomically writes key=value baseline lines to
#   LT_PRIOR_STATE_FILE (skipped under DRY_RUN or if already present).
# Returns:
#   0 on success or skip; 1 on write failure.
#######################################
lt_snapshot_prior_asdf_state() {  # ---- 7
  [ "$DRY_RUN" = "true" ] && return
  [ -f "$LT_PRIOR_STATE_FILE" ] && return

  ensure_brew_on_path

  local asdf_preexisting=false data_dir_preexisting=false
  local plugins="" data_dir="" state_dir="" tmp_state_file=""
  data_dir="$(lt_asdf_data_dir)"

  brew list asdf >/dev/null 2>&1 && asdf_preexisting=true
  [ -d "$data_dir" ] && data_dir_preexisting=true

  if command -v asdf >/dev/null 2>&1; then
    plugins="$(asdf plugin list 2>/dev/null | tr '\n' ' ' | sed 's/ *$//')"
  fi

  state_dir="$(dirname "$LT_PRIOR_STATE_FILE")"
  mkdir -p "$state_dir"
  tmp_state_file="$(mktemp "$state_dir/.prior-state.XXXXXX")" || return 1
  if {
    printf 'asdf_preexisting=%s\n' "$asdf_preexisting"
    printf 'asdf_data_dir=%s\n' "$data_dir"
    printf 'asdf_data_dir_preexisting=%s\n' "$data_dir_preexisting"
    printf 'asdf_plugins_preexisting=%s\n' "$plugins"
  } > "$tmp_state_file" && mv "$tmp_state_file" "$LT_PRIOR_STATE_FILE"; then
    return 0
  fi
  rm -f "$tmp_state_file"
  return 1
}

#######################################
# Remove the recorded prior asdf state snapshot (and legacy $HOME fallback).
# Globals:
#   DRY_RUN
#   HOME
#   LT_PRIOR_STATE_FILE
#   _LT_DEFAULT_PRIOR_STATE_FILE
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
lt_clear_prior_asdf_state() {
  [ "$DRY_RUN" = "true" ] && return 0
  rm -f "$LT_PRIOR_STATE_FILE"
  if [ "$LT_PRIOR_STATE_FILE" = "$_LT_DEFAULT_PRIOR_STATE_FILE" ] &&
     [ -n "${HOME:-}" ]; then
    rm -f "$HOME/.langtoolchain-prior-asdf-state"
  fi
}

#######################################
# Print the value for <key> from LT_PRIOR_STATE_FILE (fixed-string, CRLF-safe).
# Globals:
#   HOME
#   LT_PRIOR_STATE_FILE
#   _LT_DEFAULT_PRIOR_STATE_FILE
# Arguments:
#   $1: key to look up
# Outputs:
#   Writes the value to STDOUT on success; nothing on a miss.
# Returns:
#   0 if found; 1 if file or key is absent.
#######################################
lt_prior_state_get() {
  local key="$1" matched_value="" state_file="$LT_PRIOR_STATE_FILE"
  if [ ! -f "$state_file" ] &&
     [ "$state_file" = "$_LT_DEFAULT_PRIOR_STATE_FILE" ] &&
     [ -n "${HOME:-}" ] &&
     [ -f "$HOME/.langtoolchain-prior-asdf-state" ]; then
    state_file="$HOME/.langtoolchain-prior-asdf-state"
  fi
  [ -f "$state_file" ] || return 1
  matched_value="$(awk -v prefix="${key}=" '
    { sub(/\r$/, "") }
    substr($0, 1, length(prefix)) == prefix {
      print substr($0, length(prefix) + 1)
      found = 1
      exit
    }
    END { exit !found }
  ' "$state_file" 2>/dev/null)" || return 1
  printf '%s\n' "$matched_value"
}

#######################################
# Print a plain status line.
# Globals:
#   None
# Arguments:
#   $*: message to print
# Outputs:
#   Writes <msg> to STDOUT.
# Returns:
#   0 on success.
#######################################
log()  { printf '%s\n' "$*"; }

#######################################
# Print a visually separated section header.
# Globals:
#   None
# Arguments:
#   $*: section header text
# Outputs:
#   Writes a blank line then "== <msg> ==" to STDOUT.
# Returns:
#   0 on success.
#######################################
step() { printf '\n== %s ==\n' "$*"; }

#######################################
# Print an error message and terminate the script.
# Globals:
#   None
# Arguments:
#   $*: error message
# Outputs:
#   Writes "ERROR: <msg>" to STDERR.
# Returns:
#   Does not return — exits the calling script with status 1.
#######################################
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

#######################################
# Run <cmd...>, or describe it instead when DRY_RUN is set.
# Globals:
#   DRY_RUN
# Arguments:
#   $@: command and arguments to execute
# Outputs:
#   Under DRY_RUN, writes the command line (prefixed "  + ") to STDOUT.
#   Otherwise passes through whatever "$@" writes.
# Returns:
#   Exit status of "$@" when not under DRY_RUN; 0 under DRY_RUN.
#######################################
run() {  # ---- 8
  if [ "$DRY_RUN" = "true" ]; then
    printf '  + %s\n' "$*"
  else
    "$@"
  fi
}

#######################################
# Run <cmd...>, retrying with exponential backoff on failure.
# Globals:
#   None
# Arguments:
#   $1: max_attempts
#   $2: delay_seconds (doubles after each failed attempt)
#   $3..: cmd and its arguments
# Outputs:
#   Writes retry progress lines to STDOUT (via log()) between attempts.
# Returns:
#   0 as soon as <cmd...> succeeds; 1 once <max_attempts> is exhausted.
#######################################
retry() {  # ---- 9
  local max_attempts="$1" delay="$2" attempt=1
  shift 2
  while true; do
    if "$@"; then
      return 0
    fi
    if [ "$attempt" -ge "$max_attempts" ]; then
      return 1
    fi
    log "  (attempt $attempt/$max_attempts failed, retrying in ${delay}s...)"
    sleep "$delay"
    attempt=$((attempt + 1))
    delay=$((delay * 2))
  done
}

#######################################
# Die with a clear message if $HOME's filesystem has too little free space.
# Globals:
#   HOME
# Arguments:
#   $1: min_gb — minimum free GB required
# Outputs:
#   None on success. On failure, writes an error message to STDERR via die().
# Returns:
#   0 on success; exits with status 1 via die() on failure.
#######################################
ensure_disk_space() {
  local min_gb="$1" df_output="" available_kb="" available_gb=0
  df_output="$(df -Pk "$HOME" 2>/dev/null)" ||
    die "Could not inspect free disk space for \$HOME ($HOME)."
  available_kb="$(printf '%s\n' "$df_output" | awk '
    NR == 2 {
      for (i = 5; i <= NF; i++) {
        if ($i ~ /^[0-9]+%$/ &&
            $(i - 1) ~ /^[0-9]+$/ &&
            $(i - 2) ~ /^[0-9]+$/ &&
            $(i - 3) ~ /^[0-9]+$/) {
          print $(i - 1)
          exit
        }
      }
    }
  ')"
  case "$available_kb" in
    ''|*[!0-9]*)
      die "Could not parse free disk space from df output for \$HOME ($HOME)."
      ;;
  esac
  available_gb=$((available_kb / 1024 / 1024))
  if [ "$available_gb" -lt "$min_gb" ]; then
    die "Only ${available_gb}GB free on the filesystem containing \$HOME" \
      "(need at least ${min_gb}GB for Homebrew + asdf runtime compiles)." \
      "Free up space and try again."
  fi
}

#######################################
# Print the repository root given a script path inside scripts/install or
# scripts/uninstall.
# Globals:
#   None
# Arguments:
#   $1: path to a file inside scripts/install or scripts/uninstall
# Outputs:
#   Writes the repository root absolute path to STDOUT.
# Returns:
#   0 on success.
#######################################
repo_root_from() {
  ( cd "$(dirname "$1")/../.." && pwd )
}

#######################################
# Print "plugin version" pairs from a .tool-versions-style file (CRLF-safe).
# Globals:
#   None
# Arguments:
#   $1: path to the .tool-versions-style config file
# Outputs:
#   Writes one "<plugin> <version>" line per entry to STDOUT.
# Returns:
#   Exit status of awk.
#######################################
each_tool() {
  awk '{ sub(/\r$/, "") } /^[^# \t]/ {print $1, $2}' "$1"
}

#######################################
# Print the scope ("global" or "local:<dir>") recorded in a config file.
# Globals:
#   None
# Arguments:
#   $1: config_file to read the scope line from
# Outputs:
#   Writes "global" or "local:<dir>" to STDOUT.
# Returns:
#   0 on success.
#######################################
read_scope() {
  local config_file="$1" first_line=""
  first_line="$(head -n 1 "$config_file" 2>/dev/null | tr -d '\r')"
  case "$first_line" in
    "# scope: local "*) echo "local:${first_line#"# scope: local "}" ;;
    *)                  echo "global" ;;
  esac
}

#######################################
# Export ASDF_DATA_DIR and put its shims directory on PATH for this process.
# Globals:
#   ASDF_DATA_DIR (written)
#   PATH (read, written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
ensure_asdf_on_path() {  # ---- 10
  ASDF_DATA_DIR="$(lt_asdf_data_dir)"
  export ASDF_DATA_DIR
  case ":$PATH:" in
    *":$ASDF_DATA_DIR/shims:"*) ;;
    *) export PATH="$ASDF_DATA_DIR/shims:$PATH" ;;
  esac
}

#######################################
# Make `brew` callable from this process, even if just installed.
# Globals:
#   PATH (read, written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
ensure_brew_on_path() {  # ---- 11
  if command -v brew >/dev/null 2>&1; then
    return
  fi
  local brew_bin=""
  brew_bin="$(lt_homebrew_prefix)/bin"
  if [ -x "$brew_bin/brew" ]; then
    export PATH="$brew_bin:$PATH"
  fi
}

#######################################
# Re-export Homebrew build flags needed to compile against keg-only deps.
# Globals:
#   PATH (written)
#   LDFLAGS (written)
#   CPPFLAGS (written)
#   PKG_CONFIG_PATH (written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
ensure_build_flags() {  # ---- 12
  ensure_brew_on_path
  local homebrew_prefix="" openssl_prefix="" readline_prefix=""
  local sqlite_prefix="" zlib_prefix="" prefixes=""
  homebrew_prefix="$(lt_homebrew_prefix)"
  case ":$PATH:" in
    *":$homebrew_prefix/opt/sqlite/bin:"*) ;;
    *) export PATH="$homebrew_prefix/opt/sqlite/bin:$PATH" ;;
  esac
  prefixes="$(brew --prefix openssl@3 readline sqlite3 zlib)"
  set -f
  IFS="
"
  # shellcheck disable=SC2086
  set -- $prefixes
  unset IFS
  set +f
  openssl_prefix="$1" readline_prefix="$2" sqlite_prefix="$3" zlib_prefix="$4"
  export LDFLAGS="-L$openssl_prefix/lib -L$readline_prefix/lib \
-L$sqlite_prefix/lib -L$zlib_prefix/lib"
  export CPPFLAGS="-I$openssl_prefix/include -I$readline_prefix/include \
-I$sqlite_prefix/include -I$zlib_prefix/include"
  export PKG_CONFIG_PATH="$openssl_prefix/lib/pkgconfig:\
$readline_prefix/lib/pkgconfig:$sqlite_prefix/lib/pkgconfig"
}

#######################################
# Print the primary CLI binary an asdf plugin installs.
# Globals:
#   None
# Arguments:
#   $1: asdf plugin name
# Outputs:
#   Writes the binary name to STDOUT.
# Returns:
#   0 on success.
#######################################
binary_for_plugin() {
  case "$1" in
    nodejs) echo node ;;
    java)   echo java ;;
    python) echo python ;;
    rust)   echo rustc ;;
    golang) echo go ;;
    *)      echo "$1" ;;
  esac
}

#######################################
# Print the companion plugin commonly needed alongside a base plugin.
# Globals:
#   None
# Arguments:
#   $1: asdf plugin name
# Outputs:
#   Writes the companion plugin name to STDOUT, or empty line if none.
# Returns:
#   0 on success.
#######################################
lt_companion_for_plugin() {
  case "$1" in
    nodejs) echo pnpm ;;
    java)   echo gradle ;;
    python) echo uv ;;
    *)      echo "" ;;
  esac
}

#######################################
# Print the flag a binary uses to print its own version.
# Globals:
#   None
# Arguments:
#   $1: binary name
# Outputs:
#   Writes the version flag to STDOUT.
# Returns:
#   0 on success.
#######################################
flag_for_binary() {
  case "$1" in
    node)   echo -v ;;
    java)   echo -version ;;
    python) echo --version ;;
    rustc)  echo --version ;;
    go)     echo version ;;
    *)      echo --version ;;
  esac
}

#######################################
# Extract the first X.Y[.Z] numeric version substring from a string.
# Globals:
#   None
# Arguments:
#   $1: version string to extract from
# Outputs:
#   Writes the extracted X.Y[.Z] substring to STDOUT on success; nothing on
#   no match.
# Returns:
#   0 on match; 1 if no numeric version substring is found.
#######################################
version_core() {
  local result=""
  result="$(printf '%s\n' "$1" |
    sed -n 's/[^0-9]*\([0-9][0-9]*\.[0-9][0-9]*\(\.[0-9][0-9]*\)*\).*/\1/p')"
  [ -n "$result" ] || return 1
  printf '%s\n' "$result"
}

LT_VERSION_MENU_MAX="${LT_VERSION_MENU_MAX:-15}"

#######################################
# Build the capped, deduped list of version-menu option labels.
# Globals:
#   LT_VERSION_MENU_MAX
# Arguments:
#   $1: default — the version to pin as the first, highlighted option
# Outputs:
#   Reads newline-delimited versions from STDIN and writes one menu option
#   label per line to STDOUT.
# Returns:
#   Always 0.
#######################################
lt_version_menu_options() {
  local default="$1" candidate_version="" count=1
  printf '%s (default)\n' "$default"
  while [ "$count" -lt "$LT_VERSION_MENU_MAX" ] &&
        IFS= read -r candidate_version; do
    if [ "$candidate_version" != "$default" ]; then
      printf '%s\n' "$candidate_version"
      count=$((count + 1))
    fi
  done
  return 0
}

#######################################
# Check whether a string is a valid 1-based menu selection.
# Globals:
#   None
# Arguments:
#   $1: input — the raw string to validate
#   $2: n — the valid option count
# Outputs:
#   None
# Returns:
#   0 if <input> is all-digits and within 1..<n>; 1 otherwise.
#######################################
lt_valid_menu_choice() {
  case "$1" in
    ''|*[!0-9]*) return 1 ;;
  esac
  [ "$1" -ge 1 ] && [ "$1" -le "$2" ]
}

#######################################
# Print the n-th (1-based, bounds-checked) of the remaining arguments.
# Globals:
#   None
# Arguments:
#   $1: n — 1-based index
#   $2..: the list to index into
# Outputs:
#   Writes the n-th argument to STDOUT on success.
# Returns:
#   0 if n is a valid index within 1..$#; 1 otherwise.
#######################################
lt_nth_arg() {
  local target_index="$1"
  shift
  case "$target_index" in
    ''|*[!0-9]*) return 1 ;;
  esac
  if [ "$target_index" -lt 1 ] || [ "$target_index" -gt "$#" ]; then
    return 1
  fi
  while [ "$target_index" -gt 1 ]; do
    shift
    target_index=$((target_index - 1))
  done
  printf '%s\n' "$1"
}

#######################################
# Render a numbered version table from one label per line on STDIN.
# Globals:
#   None
# Arguments:
#   None
# Outputs:
#   Writes a header row, separator line, and numbered rows to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_render_version_table() {
  local row_number=1 line=""
  printf '  %-4s%s\n' '#' '버전'
  printf '  %-4s%s\n' '---' '----------------'
  while IFS= read -r line; do
    printf '  %-4s%s\n' "$row_number)" "$line"
    row_number=$((row_number + 1))
  done
}

# ======== 노트 ========
# 1 빌드 의존 Homebrew 포뮬러의 단일 출처
#   설명: Python(과 관련 런타임)의 C 확장 컴파일에 필요한 Homebrew 포뮬러 목록. 설치 3단계,
#   제거 4단계, ensure_build_flags()가 모두 이 값 하나를 읽으므로 양쪽이 어긋나지 않는다.
#   단 ensure_build_flags()는 이 중 openssl/readline/sqlite3/zlib 부분집합만 쓴다(노트 12).
#   관련: scripts/install/03_install_system_deps.sh, scripts/uninstall/04_remove_system_deps.sh
#   개념: SSOT
# 2 Homebrew 접두사는 CPU 아키텍처별로 한 곳에서 계산
#   설명: Apple Silicon과 Intel의 Homebrew 경로가 다르다. 각 스크립트가 uname -m case를 다시 쓰다
#   sqlite PATH 줄이 Intel Mac에서 Apple Silicon 전용 경로로 낡았던 사고(TASK-61)를 막으려고
#   이 함수만 쓰며 check-hardcoded-paths 허용 목록으로 보호한다.
#   관련: TASK-61, scripts/lint/check-hardcoded-paths.sh
# 3 실제 asdf 데이터 디렉터리 값만 출력
#   설명: ASDF_DATA_DIR 재정의가 있으면 그것, 없으면 기본 ~/.asdf. ensure_asdf_on_path()와 달리
#   PATH를 건드리지 않아 제거(teardown) 검증처럼 값만 필요한 호출자가 안전하게 쓴다.
#   관련: TASK-65, TASK-70, scripts/lint/check-hardcoded-paths.sh
# 4 mkdir 기반 배타 잠금 경로
#   설명: macOS에 flock이 없고 파일시스템 디렉터리 생성은 원자적이라 mkdir를 잠금 기본형으로 쓴다.
#   install/main.sh와 uninstall/main.sh가 같은 잠금을 공유하며 환경변수로 테스트 격리가 가능하다.
#   관련: scripts/lib/lock_and_proc.sh (acquire_lock), TASK-84
#   개념: 원자성
# 5 감사 로그는 $ASDF_DATA_DIR 밖(XDG state)에 둔다
#   설명: 제거 중 rm -rf $ASDF_DATA_DIR가 감사 기록까지 지우지 않도록 데이터 디렉터리 밖에 둔다.
#   환경변수(LT_REPORT_FILE)로 재정의할 수 있어 테스트가 실제 사용자 홈을 건드리지 않는다.
#   관련: TASK-107, m-10
# 6 설치 전 상태 스냅샷 파일 위치
#   설명: 제거(TASK-124)가 이 도구가 만들지 않은 상태를 지우지 않도록 삭제 여부를 판단할 때 읽는
#   파싱 전용 key=value 파일이라 rm -rf $ASDF_DATA_DIR 대상 밖에 둔다(레거시 $HOME 읽기 폴백 포함).
#   관련: decision-6, TASK-123, TASK-124, m-13
# 7 스냅샷은 한 번만, 어떤 설치 단계보다 먼저
#   설명: asdf·데이터 디렉터리·플러그인이 이 도구 이전부터 있었는지 1회만 기록한다. 이미 파일이
#   있으면 설치 재실행(Ctrl-C 복구, 언어 추가)이므로 덮어쓰지 않아 기준선 오염을 막는다.
#   관련: decision-6, TASK-124.1, scripts/install/main.sh
# 8 변경 명령은 모두 run을 거친다(dry-run 게이트)
#   설명: brew install, asdf install, rm -rf 등 시스템을 바꾸는 명령은 직접 부르지 않고 run으로
#   감싼다. DRY_RUN이면 출력만 하고 "$@"로 인자 경계를 보존한다.
# 9 지수 백오프 재시도
#   설명: 일시적 네트워크 실패만 대상으로 하며 소진되면 실패를 그대로 돌려줘 호출자가 판단한다.
#   run()과 겹쳐 쓰면 DRY_RUN에서 첫 호출에 끝나 출력이 반복되지 않는다.
#   관련: TASK-88
# 10 phase 프로세스마다 asdf를 PATH에 보장
#   설명: main.sh가 각 phase를 별도 자식 프로세스로 실행하므로 앞 phase의 export가 이어지지 않는다.
#   콜론으로 감싼 case 비교로 이미 있는 경우를 건너뛰며 $ASDF_DATA_DIR/shims를 PATH에 보장한다.
#   관련: scripts/install/main.sh
# 11 방금 설치된 brew도 이 프로세스에서 호출 가능하게
#   설명: Homebrew 설치기는 PATH를 고치지 않고 phase 01의 export도 다음 phase로 이어지지 않는다.
#   아키텍처별 고정 경로(lt_homebrew_prefix)로 직접 폴백해 현재 프로세스에서 brew를 찾는다.
#   관련: TASK-78, scripts/install/04_configure_shell_env.sh
# 12 LDFLAGS 등 빌드 플래그 생성
#   설명: export 안에서 명령 치환을 하면 실패가 가려지므로 prefixes를 먼저 대입하고 set -f + IFS로
#   안전 분리한다. brew --prefix는 1회만 호출해 Ruby 기동 비용을 줄이며 keg-only 4종만 설정한다.
#   관련: LT_BUILD_DEPS

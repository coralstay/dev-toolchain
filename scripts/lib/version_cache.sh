#!/usr/bin/env sh
# ---
# title: version_cache
# description: XDG 준수 단일 버전·버전 목록 TTL 디스크 캐시(동일 FS 원자 mv) 및 안전 서킷브레이커 관리 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 version_cache.sh 는 upstream_fetch.sh 와 숨은 순환 의존성이 있었고, `LT_VERSION_LIST_UNREACHABLE_FILE`
#   미설정 상태에서 `$(lt_resolve_version_list ...)` 서브셸 호출 시 mktemp -d 변경이 부모 셸로 전파되지 않아
#   서킷브레이커가 우회되고 0700 임시 디렉터리가 디스크에 누수됐다. 로버트 C. 마틴(클린 소프트웨어 ADP),
#   XDG Base Directory Spec(https://specifications.freedesktop.org/basedir-spec/latest/), POSIX.1-2024 `$$` 상속 규약,
#   CWE-377, Google Shell Style Guide(https://google.github.io/styleguide/shellguide.html)에 따라 uv 목록 캐시
#   재사용을 이 모듈로 모으고 0700 XDG 캐시 디렉터리 기반 `$$` 세션 센티널과 명시적 `lt_init_version_cache_session` 을 제공한다.
# [동작] 입력: 플러그인 이름 · 정적 기본값 또는 버전 목록 → 처리: XDG 캐시 디렉터리(레거시 읽기 폴백 포함)
#   고정 접두사 TTL 검사, 0700 서킷브레이커 확인, 동일 FS mktemp+mv 갱신 → 출력: 해석된 버전 또는 목록
# [확인] spec/lib_spec.sh(캐시·TTL·클록 역전·서킷브레이커 단위 테스트) 및 tests/test_round2_regressions.py(test_13)로 검증한다.
# [한계] 캐시 파일은 단순 구분자(`|||`) 텍스트 형식이며 다중 프로세스 동시 캐시 갱신 시 마지막 쓰기가 유지된다.
# shellcheck shell=dash

_LT_DEFAULT_VERSION_CACHE_FILE="$(lt_xdg_cache_dir)/version-cache"
LT_VERSION_CACHE_FILE="${LT_VERSION_CACHE_FILE:-\
$_LT_DEFAULT_VERSION_CACHE_FILE}"
LT_VERSION_CACHE_TTL="${LT_VERSION_CACHE_TTL:-86400}"

#######################################
# Validate cache plugin name against delimiter/option injection.
# Globals:
#   None
# Arguments:
#   $1: plugin name
# Outputs:
#   None
# Returns:
#   0 if safe; 1 otherwise.
#######################################
_lt_is_safe_cache_plugin() {
  case "$1" in
    ''|-*|.*|*..*|*[!A-Za-z0-9_.-]*) return 1 ;;
    *) return 0 ;;
  esac
}

#######################################
# Validate cached/fetched version token against whitespace, newlines, '|||',
# commas, leading '-', or shell metacharacters.
# Globals:
#   None
# Arguments:
#   $1: version token
# Outputs:
#   None
# Returns:
#   0 if safe; 1 otherwise.
#######################################
_lt_is_safe_cache_version() {
  case "$1" in
    ''|-*|.*|*..*|*[!A-Za-z0-9._+-]*) return 1 ;;
    *) return 0 ;;
  esac
}

#######################################
# Print a plugin's cached version if it is still within TTL.
# Globals:
#   HOME
#   LT_VERSION_CACHE_FILE
#   LT_VERSION_CACHE_TTL
#   _LT_DEFAULT_VERSION_CACHE_FILE
# Arguments:
#   $1: plugin name
# Outputs:
#   Writes the cached version to STDOUT on a fresh cache hit; nothing on miss.
# Returns:
#   0 on fresh hit; 1 on miss, expired TTL, invalid token, or clock skew.
#######################################
lt_cached_version_lookup() {
  local plugin="$1" line="" cached_epoch_sec="" version="" now=""
  local cache_file="$LT_VERSION_CACHE_FILE"
  _lt_is_safe_cache_plugin "$plugin" || return 1
  if [ ! -f "$cache_file" ] &&
     [ "$cache_file" = "$_LT_DEFAULT_VERSION_CACHE_FILE" ] &&
     [ -n "${HOME:-}" ] &&
     [ -f "$HOME/.langtoolchain-version-cache" ]; then
    cache_file="$HOME/.langtoolchain-version-cache"
  fi
  [ -f "$cache_file" ] && [ ! -L "$cache_file" ] || return 1
  line="$(awk -v prefix="${plugin}|||" '
    substr($0, 1, length(prefix)) == prefix { last = $0 }
    END { if (last != "") print last }
  ' "$cache_file" 2>/dev/null)" || true
  [ -n "$line" ] || return 1
  cached_epoch_sec="$(printf '%s\n' "$line" | awk -F'\\|\\|\\|' '{print $2}')"
  version="$(printf '%s\n' "$line" | awk -F'\\|\\|\\|' '{print $3}')"
  _lt_is_safe_cache_version "$version" || return 1
  case "$cached_epoch_sec" in
    '' | *[!0-9]*) return 1 ;;
  esac
  now="$(date +%s)"
  [ "$cached_epoch_sec" -le "$now" ] || return 1
  [ $((now - cached_epoch_sec)) -lt "$LT_VERSION_CACHE_TTL" ] || return 1
  printf '%s\n' "$version"
}

#######################################
# Atomically (over)write a plugin's cached version line in
# LT_VERSION_CACHE_FILE.
# Globals:
#   LT_VERSION_CACHE_FILE
# Arguments:
#   $1: plugin name
#   $2: version string to cache
# Outputs:
#   None to STDOUT (atomically rewrites LT_VERSION_CACHE_FILE on disk).
# Returns:
#   0 on success; 1 on validation, symlink, temp-file, or mv failure.
#######################################
lt_cache_version() {
  local plugin="$1" version="$2" cache_dir="" tmp_file=""
  _lt_is_safe_cache_plugin "$plugin" || return 1
  _lt_is_safe_cache_version "$version" || return 1
  cache_dir="$(dirname -- "$LT_VERSION_CACHE_FILE")"
  if [ -L "$cache_dir" ] || [ -L "$LT_VERSION_CACHE_FILE" ]; then
    return 1
  fi
  mkdir -p "$cache_dir"
  chmod 700 "$cache_dir" 2>/dev/null || true
  tmp_file="$(mktemp "$cache_dir/.version-cache.XXXXXX")" || return 1
  if [ -f "$LT_VERSION_CACHE_FILE" ]; then
    awk -v prefix="${plugin}|||" \
      'substr($0, 1, length(prefix)) != prefix { print }' \
      "$LT_VERSION_CACHE_FILE" > "$tmp_file" 2>/dev/null || true
  else
    : > "$tmp_file"
  fi
  if printf '%s|||%s|||%s\n' "$plugin" "$(date +%s)" "$version" \
       >> "$tmp_file" &&
     mv "$tmp_file" "$LT_VERSION_CACHE_FILE"; then
    return 0
  fi
  rm -f "$tmp_file"
  return 1
}

#######################################
# Resolve a plugin's default version: fresh cache, else live fetch, else the
# caller's static default.
# Globals:
#   None
# Arguments:
#   $1: plugin name
#   $2: static_default — fallback version if no cached/live value is found
# Outputs:
#   Writes the resolved version string to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_resolve_default_version() {
  local plugin="$1" static_default="$2" cached="" fetched="" uv_list=""
  cached="$(lt_cached_version_lookup "$plugin" 2>/dev/null)" || cached=""
  if [ -n "$cached" ]; then
    printf '%s\n' "$cached"
    return 0
  fi
  if [ "$plugin" = "uv" ]; then
    uv_list="$(lt_resolve_version_list uv 2>/dev/null)" || uv_list=""
    fetched="$(printf '%s\n' "$uv_list" | head -1)"
  else
    fetched="$(lt_upstream_latest_version "$plugin" 2>/dev/null)" || fetched=""
  fi
  if _lt_is_safe_cache_version "$fetched"; then
    lt_cache_version "$plugin" "$fetched" || true
    printf '%s\n' "$fetched"
    return 0
  fi
  printf '%s\n' "$static_default"
}

_LT_DEFAULT_VERSION_LIST_CACHE_FILE="$(lt_xdg_cache_dir)/version-list-cache"
LT_VERSION_LIST_CACHE_FILE="${LT_VERSION_LIST_CACHE_FILE:-\
$_LT_DEFAULT_VERSION_LIST_CACHE_FILE}"
LT_VERSION_LIST_CACHE_TTL="${LT_VERSION_LIST_CACHE_TTL:-86400}"

#######################################
# Print a plugin's cached version list if it is still within TTL.
# Globals:
#   HOME
#   LT_VERSION_LIST_CACHE_FILE
#   LT_VERSION_LIST_CACHE_TTL
#   _LT_DEFAULT_VERSION_LIST_CACHE_FILE
# Arguments:
#   $1: plugin name
# Outputs:
#   Writes the cached version list (one version per line) to STDOUT on a fresh
#   hit; nothing on a miss.
# Returns:
#   0 on fresh hit; 1 on miss, expired TTL, invalid entry, or clock skew.
#######################################
lt_cached_version_list_lookup() {
  local plugin="$1" line="" cached_epoch_sec="" joined="" now=""
  local cache_file="$LT_VERSION_LIST_CACHE_FILE" token="" valid_lines=""
  _lt_is_safe_cache_plugin "$plugin" || return 1
  if [ ! -f "$cache_file" ] &&
     [ "$cache_file" = "$_LT_DEFAULT_VERSION_LIST_CACHE_FILE" ] &&
     [ -n "${HOME:-}" ] &&
     [ -f "$HOME/.langtoolchain-version-list-cache" ]; then
    cache_file="$HOME/.langtoolchain-version-list-cache"
  fi
  [ -f "$cache_file" ] && [ ! -L "$cache_file" ] || return 1
  line="$(awk -v prefix="${plugin}|||" '
    substr($0, 1, length(prefix)) == prefix { last = $0 }
    END { if (last != "") print last }
  ' "$cache_file" 2>/dev/null)" || true
  [ -n "$line" ] || return 1
  cached_epoch_sec="$(printf '%s\n' "$line" | awk -F'\\|\\|\\|' '{print $2}')"
  joined="$(printf '%s\n' "$line" | awk -F'\\|\\|\\|' '{print $3}')"
  [ -n "$joined" ] || return 1
  case "$cached_epoch_sec" in
    '' | *[!0-9]*) return 1 ;;
  esac
  now="$(date +%s)"
  [ "$cached_epoch_sec" -le "$now" ] || return 1
  [ $((now - cached_epoch_sec)) -lt "$LT_VERSION_LIST_CACHE_TTL" ] || return 1
  valid_lines="$(
    printf '%s\n' "$joined" | tr ',' '\n' | while IFS= read -r token; do
      _lt_is_safe_cache_version "$token" && printf '%s\n' "$token"
    done
  )"
  [ -n "$valid_lines" ] || return 1
  printf '%s\n' "$valid_lines"
}

#######################################
# Atomically (over)write a plugin's cached version list line in
# LT_VERSION_LIST_CACHE_FILE.
# Globals:
#   LT_VERSION_LIST_CACHE_FILE
# Arguments:
#   $1: plugin name
#   $2: versions — newline-delimited version list
# Outputs:
#   None to STDOUT (atomically rewrites LT_VERSION_LIST_CACHE_FILE on disk).
# Returns:
#   0 on success; 1 on validation, symlink, temp-file, or mv failure.
#######################################
lt_cache_version_list() {
  local plugin="$1" versions="$2" cache_dir="" tmp_file="" joined=""
  local ver_line=""
  _lt_is_safe_cache_plugin "$plugin" || return 1
  joined=""
  while IFS= read -r ver_line; do
    [ -n "$ver_line" ] || continue
    _lt_is_safe_cache_version "$ver_line" || return 1
    if [ -z "$joined" ]; then
      joined="$ver_line"
    else
      joined="${joined},${ver_line}"
    fi
  done <<EOF
$versions
EOF
  [ -n "$joined" ] || return 1
  cache_dir="$(dirname -- "$LT_VERSION_LIST_CACHE_FILE")"
  if [ -L "$cache_dir" ] || [ -L "$LT_VERSION_LIST_CACHE_FILE" ]; then
    return 1
  fi
  mkdir -p "$cache_dir"
  chmod 700 "$cache_dir" 2>/dev/null || true
  tmp_file="$(mktemp "$cache_dir/.version-list-cache.XXXXXX")" || return 1
  if [ -f "$LT_VERSION_LIST_CACHE_FILE" ]; then
    awk -v prefix="${plugin}|||" \
      'substr($0, 1, length(prefix)) != prefix { print }' \
      "$LT_VERSION_LIST_CACHE_FILE" > "$tmp_file" 2>/dev/null || true
  else
    : > "$tmp_file"
  fi
  if printf '%s|||%s|||%s\n' "$plugin" "$(date +%s)" "$joined" \
       >> "$tmp_file" &&
     mv "$tmp_file" "$LT_VERSION_LIST_CACHE_FILE"; then
    return 0
  fi
  rm -f "$tmp_file"
  return 1
}

_LT_UNREACHABLE_SENTINEL_DIR=""
LT_VERSION_LIST_UNREACHABLE_FILE="${LT_VERSION_LIST_UNREACHABLE_FILE:-}"

#######################################
# Print the per-session PID-keyed default unreachable sentinel path in XDG
# cache dir (shared across subshells via POSIX $$ inheritance).
# Globals:
#   None
# Arguments:
#   None
# Outputs:
#   Writes the sentinel file path to STDOUT.
# Returns:
#   0 on success.
#######################################
_lt_default_unreachable_file() {  # ---- 1
  printf '%s/.unreachable-%s\n' "$(lt_xdg_cache_dir)" "$$"
}

#######################################
# Print the active circuit-breaker sentinel file path.
# Globals:
#   LT_VERSION_LIST_UNREACHABLE_FILE
# Arguments:
#   None
# Outputs:
#   Writes LT_VERSION_LIST_UNREACHABLE_FILE if set, else the default path.
# Returns:
#   0 on success.
#######################################
_lt_effective_unreachable_file() {
  if [ -n "${LT_VERSION_LIST_UNREACHABLE_FILE:-}" ]; then
    printf '%s\n' "$LT_VERSION_LIST_UNREACHABLE_FILE"
    return 0
  fi
  _lt_default_unreachable_file
}

#######################################
# Initialize an isolated 0700 session directory for the offline circuit
# breaker when LT_VERSION_LIST_UNREACHABLE_FILE is unset.
# Globals:
#   _LT_UNREACHABLE_SENTINEL_DIR (written)
#   LT_VERSION_LIST_UNREACHABLE_FILE (read, written, exported)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
lt_init_version_cache_session() {
  if [ -z "${LT_VERSION_LIST_UNREACHABLE_FILE:-}" ]; then
    _LT_UNREACHABLE_SENTINEL_DIR="$(mktemp -d)"
    chmod 700 "$_LT_UNREACHABLE_SENTINEL_DIR" 2>/dev/null || true
    LT_VERSION_LIST_UNREACHABLE_FILE="$_LT_UNREACHABLE_SENTINEL_DIR/unreachable"
    export LT_VERSION_LIST_UNREACHABLE_FILE
  fi
}

#######################################
# Remove any session circuit-breaker sentinel file or temporary directory.
# Globals:
#   _LT_UNREACHABLE_SENTINEL_DIR (read, written)
#   LT_VERSION_LIST_UNREACHABLE_FILE (read, written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
lt_cleanup_version_cache_session() {
  local default_sentinel=""
  default_sentinel="$(_lt_default_unreachable_file)"
  rm -f "$default_sentinel" 2>/dev/null || true
  if [ -n "${_LT_UNREACHABLE_SENTINEL_DIR:-}" ] &&
     [ -d "$_LT_UNREACHABLE_SENTINEL_DIR" ]; then
    rm -rf "$_LT_UNREACHABLE_SENTINEL_DIR"
    _LT_UNREACHABLE_SENTINEL_DIR=""
    LT_VERSION_LIST_UNREACHABLE_FILE=""
  elif [ -n "${LT_VERSION_LIST_UNREACHABLE_FILE:-}" ]; then
    rm -f "$LT_VERSION_LIST_UNREACHABLE_FILE"
  fi
}

#######################################
# Resolve a plugin's full version list: fresh cache, else live fetch (guarded
# by the per-session offline circuit breaker).
# Globals:
#   LT_VERSION_LIST_UNREACHABLE_FILE
# Arguments:
#   $1: plugin name
# Outputs:
#   Writes the version list, one per line (newest first), to STDOUT on
#   success; nothing on failure.
# Returns:
#   0 on success (cache hit or live fetch); 1 if both missed or tripped.
#######################################
lt_resolve_version_list() {  # ---- 2
  local plugin="$1" cached="" fetched="" sentinel_file="" sentinel_dir=""
  local clean_fetched="" ver_line=""
  cached="$(lt_cached_version_list_lookup "$plugin" 2>/dev/null)" || cached=""
  if [ -n "$cached" ]; then
    printf '%s\n' "$cached"
    return 0
  fi
  sentinel_file="$(_lt_effective_unreachable_file)"
  if [ -f "$sentinel_file" ] && [ ! -L "$sentinel_file" ]; then
    return 1
  fi
  fetched="$(lt_upstream_version_list "$plugin" 2>/dev/null)" || fetched=""
  if [ -n "$fetched" ]; then
    clean_fetched="$(printf '%s\n' "$fetched" | while IFS= read -r ver_line; do
      _lt_is_safe_cache_version "$ver_line" && printf '%s\n' "$ver_line"
    done)"
    if [ -n "$clean_fetched" ]; then
      lt_cache_version_list "$plugin" "$clean_fetched" || true
      printf '%s\n' "$clean_fetched"
      return 0
    fi
  fi
  sentinel_dir="$(dirname -- "$sentinel_file")"
  if [ -L "$sentinel_dir" ] || [ -L "$sentinel_file" ]; then
    return 1
  fi
  mkdir -p "$sentinel_dir"
  if [ -z "${LT_VERSION_LIST_UNREACHABLE_FILE:-}" ]; then
    chmod 700 "$sentinel_dir" 2>/dev/null || true
  fi
  if [ ! -L "$sentinel_file" ]; then
    (
      umask 077
      : > "$sentinel_file"
    )
  fi
  return 1
}

# ======== 노트 ========
# 1 서브셸 `$$` 상속 기반 세션 서킷브레이커 센티널
#   설명: 호출자가 `$(lt_resolve_version_list ...)` 서브셸에서 실행하면 셸 변수 변경은 부모로
#   전파되지 않지만 POSIX `$$`는 부모 셸 PID를 유지한다. XDG 캐시 디렉터리(0700)의 `.unreachable-$$`
#   파일을 센티널로 공유해 오프라인 환경에서 mktemp -d 누수 없이 즉시 1회 실패 후 단락한다.
#   관련: tests/test_round2_regressions.py (test_13), decision-17
#   개념: 서킷브레이커, POSIX `$$` 상속
# 2 버전 목록: 신선한 캐시, 아니면 실시간 조회(정적 폴백 없음)
#   설명: lt_resolve_default_version()의 목록판(m-15/TASK-129.1, decision-17)이다. .tool-versions에는
#   플러그인당 단일 버전만 있어 정적 "전체 목록" 폴백이 없으므로 캐시·실시간 모두 실패하면
#   무출력 1을 반환하며, 호출자(scripts/install/00_select.sh)가 단일 옵션 메뉴로 처리한다.
#   관련: decision-17, TASK-129.1, m-15, scripts/install/00_select.sh
#   개념: Fail-Fast, 단일 옵션 폴백 위임

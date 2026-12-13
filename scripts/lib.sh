#!/usr/bin/env sh
# ---
# title: lib
# description: scripts/lib/{core,lock_and_proc,env_rc,upstream_fetch,version_cache}.sh 를 순서대로 불러오는 호환 로더
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 2,221줄 단일 scripts/lib.sh 에 로깅·잠금·rc 편집·업스트림 API·캐시 5개 도메인이 집중되어 있었고,
#   CWD 상대 `./scripts/lib` 폴백과 검증된 SCRIPT_DIR 보다 앞선 LT_LIB_DIR 우선순위가 CWE-427 경로 하이재킹을
#   허용했다. 켄트 벡(Tidy First Ch.1~3), 마이클 페더스(레거시코드활용전략 Ch.9), POSIX.1-2024 dot builtin,
#   Code Complete 2(Ch.8), 실용주의 프로그래머(Crash Early), NIST SP 800-218 SSDF PW.7,
#   CWE-427(https://cwe.mitre.org/data/definitions/427.html), Google Shell Style Guide
#   (https://google.github.io/styleguide/shellguide.html)에 따라 5개 응집 모듈로 분할하고 검증된 스크립트
#   디렉터리 우선·상대 CWD 폴백 제거·탐색 실패 시 fail-fast 하도록 보강한다.
# [동작] 입력: 단계 스크립트 또는 shellspec 의 source/Include → 처리: 셸별(sh/bash/dash/zsh) 안전 경로 해석으로
#   scripts/lib/*.sh 5개 모듈을 순서대로 로드 → 출력: 기존과 동일한 공용 함수·상수 네임스페이스
# [확인] spec/lib_spec.sh(sh · dash) 및 tests/test_advanced_quality.py(DIF-02 다중 셸 차분)로 검증한다.
# [한계] 향후 DRAFT-19 완료 시 Python toolchain.installer 로 점진 이관할 과도기 호환 계층이다(decision-24·26).
# shellcheck shell=dash

#######################################
# Locate the scripts/lib directory across sh, bash, dash, zsh, and shellspec.
# Globals:
#   LT_LIB_DIR
#   SCRIPT_DIR
#   BASH_SOURCE
#   SHELLSPEC_PROJECT_ROOT
# Arguments:
#   None
# Outputs:
#   Writes the resolved scripts/lib absolute path to STDOUT on success, or an
#   error message to STDERR on failure.
# Returns:
#   0 if found; 1 otherwise.
#######################################
_lt_resolve_lib_dir() {
  if [ -n "${SCRIPT_DIR:-}" ] && [ -d "$SCRIPT_DIR/../lib" ]; then
    ( cd -P -- "$SCRIPT_DIR/../lib" && pwd )
    return 0
  fi
  if [ -n "${SCRIPT_DIR:-}" ] && [ -d "$SCRIPT_DIR/lib" ]; then
    ( cd -P -- "$SCRIPT_DIR/lib" && pwd )
    return 0
  fi
  if [ -n "${BASH_SOURCE:-}" ] && [ -f "$BASH_SOURCE" ]; then
    _lt_bs_dir="$(cd -P -- "$(dirname -- "$BASH_SOURCE")" && pwd)"
    if [ -d "$_lt_bs_dir/lib" ]; then
      printf '%s\n' "$_lt_bs_dir/lib"
      return 0
    fi
  fi
  if [ -f "$0" ]; then
    _lt_zero_dir="$(cd -P -- "$(dirname -- "$0")" && pwd)"
    if [ -d "$_lt_zero_dir/lib" ]; then
      printf '%s\n' "$_lt_zero_dir/lib"
      return 0
    fi
  fi
  if [ -n "${SHELLSPEC_PROJECT_ROOT:-}" ] &&
     [ -d "$SHELLSPEC_PROJECT_ROOT/scripts/lib" ]; then
    printf '%s\n' "$SHELLSPEC_PROJECT_ROOT/scripts/lib"
    return 0
  fi
  if [ -n "${LT_LIB_DIR:-}" ] && [ -d "$LT_LIB_DIR" ]; then
    ( cd -P -- "$LT_LIB_DIR" && pwd )
    return 0
  fi
  printf '%s\n' "ERROR: could not locate scripts/lib directory" >&2
  return 1
}

if ! _LT_LIB_MODULES_DIR="$(_lt_resolve_lib_dir)" ||
   [ -z "$_LT_LIB_MODULES_DIR" ] ||
   [ ! -d "$_LT_LIB_MODULES_DIR" ]; then
  # shellcheck disable=SC2317
  return 1 2>/dev/null || exit 1
fi

# shellcheck disable=SC1091
. "$_LT_LIB_MODULES_DIR/core.sh"
# shellcheck disable=SC1091
. "$_LT_LIB_MODULES_DIR/lock_and_proc.sh"
# shellcheck disable=SC1091
. "$_LT_LIB_MODULES_DIR/env_rc.sh"
# shellcheck disable=SC1091
. "$_LT_LIB_MODULES_DIR/upstream_fetch.sh"
# shellcheck disable=SC1091
. "$_LT_LIB_MODULES_DIR/version_cache.sh"

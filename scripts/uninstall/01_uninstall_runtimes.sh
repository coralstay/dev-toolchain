#!/usr/bin/env sh
# ---
# title: 01_uninstall_runtimes
# description: .tool-versions와 로컬 핀 기록에 있는 asdf 런타임을 제거하는 제거 1단계 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-12'
# ---
# [왜] 설치한 런타임을 지울 때 이 도구가 깐 것과 사용자가 원래 갖고 있던 것을 구분하지 않으면 남의 런타임까지 지울 수 있었다.
#   참고: POSIX.1-2024(trap EXIT 임시 디렉터리 정리 · dash local 초기화), Release It! 2e.
# [동작] 입력: .tool-versions · 로컬 핀 기록 → 처리: asdf 를 스스로 PATH 에 넣고 목록의 런타임을 asdf uninstall → 출력: 단계 로그와 종료 코드
# [확인] spec/uninstall_runtimes_spec.sh 4개(shellspec, sh · dash).
# [한계] 목록에 없는 런타임은 지우지 않는다(의도).
# shellcheck shell=dash
# Uninstalls each asdf-managed language runtime listed in .tool-versions.
# Ensures asdf/shims are on PATH itself, same reasoning as every other
# phase script — main.sh runs each phase as its own process.
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
# shellcheck disable=SC1091
. "$SCRIPT_DIR/../lib.sh"
ensure_asdf_on_path

REPO_ROOT="$(repo_root_from "$0")"
readonly REPO_ROOT
# Same TOOL_VERSIONS_FILE convention as the install side, though the
# uninstaller's main.sh doesn't currently set it — this just keeps the two
# sides consistent and lets someone wire up a selective uninstall later.
#
# Absent that, prefer $HOME/.tool-versions (where 06_set_globals.sh actually
# wrote versions for a GLOBAL-scope install, via `asdf set -u`) over this
# repo's own default .tool-versions. Falling back to the repo default here
# unconditionally meant a version chosen interactively at install time
# (e.g. the TASK-28 override flow) was never what got checked/uninstalled
# below — this phase would compare against the wrong version string and
# report a still-installed runtime as "already absent".
if [ -n "${TOOL_VERSIONS_FILE:-}" ]; then  # ---- 1
  readonly CONFIG_FILE="$TOOL_VERSIONS_FILE"
elif [ -f "$HOME/.tool-versions" ]; then
  readonly CONFIG_FILE="$HOME/.tool-versions"
else
  readonly CONFIG_FILE="$REPO_ROOT/.tool-versions"
fi

step "Phase 1: Uninstalling language runtimes"

PHASE_TMP_DIR="$(mktemp -d)"
readonly PHASE_TMP_DIR
trap 'rm -rf "$PHASE_TMP_DIR"' EXIT

# uninstall_from_config_file <file>: asdf-uninstalls every plugin/version
# pair listed in <file>. Shared by the global config below and, per
# directory, by the LOCAL-scope pins loop further down (TASK-83) — same
# logic either way, just a different .tool-versions-style file to read.
#######################################
# asdf-uninstall every plugin/version pair listed in a config file.
# Globals:
#   None
# Arguments:
#   $1: path to a .tool-versions-style config file
# Outputs:
#   Writes progress lines ("Uninstalling ...", "Already absent: ...") to
#   STDOUT (via log()).
# Returns:
#   None
#######################################
uninstall_from_config_file() {  # ---- 2
  # fd 3, not stdin — see scripts/install/02_install_plugins.sh for why.
  # POSIX sh has no process substitution, so each_tool's output goes to a
  # temp file first.
  local each_tool_tmp="" plugin="" version=""
  each_tool_tmp="$(mktemp "$PHASE_TMP_DIR/each_tool.XXXXXX")"
  each_tool "$1" > "$each_tool_tmp"
  while read -r plugin version <&3; do
    # Check before uninstalling so re-running this script on a partially
    # torn-down machine doesn't error out on versions already gone.
    if asdf list "$plugin" "$version" >/dev/null 2>&1; then
      log "Uninstalling $plugin $version ..."
      # `|| true`: don't let one stubborn uninstall abort the whole loop.
      if run asdf uninstall "$plugin" "$version"; then  # ---- 3
        lt_report removed "$plugin $version (asdf)"
      fi
    else
      log "Already absent: $plugin $version"
    fi
  done 3< "$each_tool_tmp"
  rm -f "$each_tool_tmp"
}

if [ -f "$CONFIG_FILE" ]; then
  uninstall_from_config_file "$CONFIG_FILE"
else
  # Nothing to read means nothing we know how to remove from here — not an
  # error; the LOCAL-scope pins below might still have something to do.
  log "No .tool-versions found — assuming global runtimes are already gone."
fi

# LOCAL-scope pins (TASK-83): every directory 06_set_globals.sh ever pinned
# versions into locally, recorded in LT_LOCAL_PINS_FILE_NAME under
# $ASDF_DATA_DIR. A version only ever pinned inside a project directory
# never appears in $CONFIG_FILE above, so without this it would silently
# survive uninstall. A directory that's since been deleted, or had its
# .tool-versions removed by hand, is skipped rather than treated as an error.
readonly LOCAL_PINS_FILE="$ASDF_DATA_DIR/$LT_LOCAL_PINS_FILE_NAME"  # ---- 4
if [ -f "$LOCAL_PINS_FILE" ]; then
  # fd 4 (not 3, not stdin): uninstall_from_config_file's own inner loop
  # already owns fd 3 for its each_tool read, and this loop calls that
  # function from inside its own body — fd 4 keeps the two from colliding.
  while read -r pin_dir <&4; do
    [ -n "$pin_dir" ] || continue
    if [ -f "$pin_dir/.tool-versions" ]; then
      log "Uninstalling local pins from: $pin_dir"
      uninstall_from_config_file "$pin_dir/.tool-versions"
    fi
  done 4< "$LOCAL_PINS_FILE"
fi

# ======== 노트 ========
# 1 대상 설정 파일 우선순위
#   설명: TOOL_VERSIONS_FILE, 그다음 $HOME/.tool-versions, 마지막으로 저장소 기본 순이다. 저장소 기본을 먼저 쓰면 설치 때 대화형으로 바꾼 버전과 어긋나 설치된 런타임을 이미 없다고 보고했다.
#   관련: TASK-28
# 2 설정 파일 하나의 런타임 제거
#   설명: 전역 설정과 로컬 핀 설정 양쪽에서 재사용한다. 이미 없는 항목은 건너뛰므로 재실행이 안전하다.
# 3 제거도 run을 거친다
#   설명: dry-run에서는 출력만 하고, 성공했을 때만 감사 로그에 남긴다.
# 4 로컬 핀 기록의 읽기 쪽
#   설명: 06_set_globals.sh가 기록한 디렉터리 목록이다. 로컬에만 고정된 버전은 전역 설정에 없어서 이 기록이 없으면 제거 대상을 알 수 없다.
#   관련: TASK-83, scripts/install/06_set_globals.sh

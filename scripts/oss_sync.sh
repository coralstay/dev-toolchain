#!/usr/bin/env sh
# ---
# title: oss_sync
# description: 전역·로컬 .tool-versions와 오픈소스(@oss) 컨테이너·워크트리 제외 규칙을 동기화하는 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 oss_sync.sh 는 (1) cmd_sync INT/TERM trap 이 exit 없이 락을 지워 무잠금 계속 실행됐고,
#   (2) git clone/ln -sfn 옵션 주입(CWE-88)과 느슨한 validate_oss_identifier 가 있었으며,
#   (3) --version 미지원·알 수 없는 플래그 무음 통과(`sync --dry-run` 디스크 변경)·`--` 및 `--help` 우선순위
#   결함·도움말 드리프트가 존재했고, (4) 오프라인 로컬 `v$ref` 태그 누락·uv-tool/system 바이너리 폴백 누락·
#   `_populate_upstream_bins` 5단 중첩(FF-03 위반)이 있었으며, 자체 락 구현이 lock_and_proc.sh 를 우회했다.
#   POSIX.1-2024 Ch.12 Guideline 10/trap, CWE-22/88/367, clig.dev, Code Complete 2(Ch.7·8·19),
#   켄트 벡(Tidy First Ch.1 Guard Clauses), 읽기 쉬운 코드(Ch.5·7.5), Google Shell Style Guide
#   (https://google.github.io/styleguide/shellguide.html), 마틴 파울러(Duplicate Code),
#   실용주의 프로그래머(SSOT·Idempotency), RFC 2119/8174 에 근거해 통합·보강한다.
# [동작] 입력: CLI 서브커맨드(status|current|project|sync|help|--version) 및 전역·로컬 .tool-versions →
#   처리: 엄격 플래그 검증, CWE-88/22 가드, 오프라인 우선 태그 해석, 배타 잠금·시그널 안전 동기화 →
#   출력: opensource/in-use 번들·워크트리·심링크 및 표준 종료 코드(0/1/2/130/143)
# [확인] tests/test_idempotency_and_properties.py, tests/test_advanced_quality.py,
#   tests/test_round2_regressions.py, tests/test_round3_regressions.py 로 검증한다.
# [한계] sh 과도기 구현이며 추후 toolchain.oss Python 전환(DRAFT-19) 시 동일 계약으로 대체한다.
# shellcheck shell=dash
set -eu

readonly OSS_CLI_VERSION="1.0.0"

# Resolve $0 symlinks with POSIX SYMLOOP_MAX=40 guard (EC-04).
SOURCE="$0"
_oss_hop_count=0
_oss_prev_parent=""
DIR=""
while [ -h "$SOURCE" ]; do
  _oss_hop_count=$((_oss_hop_count + 1))
  if [ "$_oss_hop_count" -gt 40 ]; then
    printf '%s\n' "ERROR: symlink loop detected while resolving $0" >&2
    exit 1
  fi
  _oss_link_val="$(readlink -- "$SOURCE")"
  case "$_oss_link_val" in
    /*)
      SOURCE="$_oss_link_val"
      ;;
    *)
      case "$SOURCE" in
        */*) _oss_parent="${SOURCE%/*}" ;;
        *)   _oss_parent="." ;;
      esac
      [ -n "$_oss_parent" ] || _oss_parent="/"
      if [ "$_oss_parent" != "$_oss_prev_parent" ]; then
        DIR="$(cd -P -- "$_oss_parent" && pwd)"
        _oss_prev_parent="$_oss_parent"
      fi
      SOURCE="$DIR/$_oss_link_val"
      ;;
  esac
done
if [ ! -f "$SOURCE" ]; then
  printf '%s\n' "ERROR: broken symlink target does not exist: $SOURCE" >&2
  exit 1
fi
SCRIPT_DIR="$(cd -P -- "$(dirname -- "$SOURCE")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
GITHUBS_ROOT="${WORKSPACE_ROOT:-$(cd "$REPO_ROOT/../.." && pwd)}"  # ---- 1
GLOBAL_FILE="${TOOL_VERSIONS_FILE:-$REPO_ROOT/.tool-versions}"
OPENSOURCE_DIR="$GITHUBS_ROOT/opensource"
MANIFEST_DIR="${WORKSPACE_MANIFEST_DIR:-$REPO_ROOT/workspace}"

# shellcheck disable=SC1091
. "$SCRIPT_DIR/lib.sh"

#######################################
# Ensure GLOBAL_FILE exists on disk or terminate with exit status 1.
# Globals:
#   GLOBAL_FILE
# Arguments:
#   None
# Outputs:
#   Writes an error message to STDERR if GLOBAL_FILE is missing.
# Returns:
#   0 if GLOBAL_FILE exists; exits with status 1 otherwise.
#######################################
_oss_redact_url() {
  local raw_url="$1" scheme="" rest="" auth="" path=""
  case "$raw_url" in
    *://*/*)
      scheme="${raw_url%%://*}://"
      rest="${raw_url#*://}"
      auth="${rest%%/*}"
      path="/${rest#*/}"
      case "$auth" in
        *@*) printf '%s***@%s%s\n' "$scheme" "${auth##*@}" "$path" ;;
        *)   printf '%s\n' "$raw_url" ;;
      esac
      ;;
    *://*)
      scheme="${raw_url%%://*}://"
      auth="${raw_url#*://}"
      case "$auth" in
        *@*) printf '%s***@%s\n' "$scheme" "${auth##*@}" ;;
        *)   printf '%s\n' "$raw_url" ;;
      esac
      ;;
    *)
      printf '%s\n' "$raw_url"
      ;;
  esac
}

#######################################
# Return 0 when any path segment ends with .bak (case-insensitive).
# Globals:
#   None
# Arguments:
#   $1: candidate path string
# Outputs:
#   None
# Returns:
#   0 if quarantined *.bak segment is present; 1 otherwise.
#######################################
_oss_has_bak_segment() {
  local lower_path=""
  lower_path="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
  case "/$lower_path/" in
    *.bak/*) return 0 ;;
  esac
  return 1
}

#######################################
# Return 0 when a path or its symlink target references quarantined *.bak.
# Globals:
#   None
# Arguments:
#   $1: candidate file or directory path
# Outputs:
#   None
# Returns:
#   0 if quarantined; 1 otherwise.
#######################################
_oss_is_bak_path() {
  local candidate="$1" link_target="" resolved=""
  _oss_has_bak_segment "$candidate" && return 0
  if [ -L "$candidate" ]; then
    link_target="$(readlink -- "$candidate" 2>/dev/null || true)"
    _oss_has_bak_segment "$link_target" && return 0
    resolved="$(lt_resolve_symlink_target "$candidate" 2>/dev/null || true)"
    [ -n "$resolved" ] && _oss_has_bak_segment "$resolved" && return 0
  fi
  return 1
}

#######################################
# Validate that a manifest relative repo path has no traversal, flags, or .bak.
# Globals:
#   None
# Arguments:
#   $1: relative repository path from repos.tsv
# Outputs:
#   None
# Returns:
#   0 if safe; 1 otherwise.
#######################################
_oss_is_safe_rel_path() {
  local rel_path="$1"
  case "$rel_path" in
    ''|/*|-*|*\\*|*[[:space:]]*|*[[:cntrl:]]*)
      return 1
      ;;
  esac
  case "/$rel_path/" in
    */../*|*/./*|*//*)
      return 1
      ;;
  esac
  _oss_has_bak_segment "$rel_path" && return 1
  return 0
}

#######################################
# Resolve an existing directory to its physical canonical path via cd -P.
# Globals:
#   None
# Arguments:
#   $1: directory path
# Outputs:
#   Writes canonical physical directory path to STDOUT.
# Returns:
#   0 if resolved; non-zero otherwise.
#######################################
_oss_resolve_real_dir() {
  ( cd -P -- "$1" 2>/dev/null && pwd -P )
}

#######################################
# Return 0 when canonical child_real lies strictly beneath root_real.
# Globals:
#   None
# Arguments:
#   $1: canonical child path
#   $2: canonical root directory path
# Outputs:
#   None
# Returns:
#   0 if strictly within root_real; 1 otherwise.
#######################################
_oss_is_strictly_within() {
  local child_real="$1" root_real="$2"
  [ -n "$child_real" ] && [ -n "$root_real" ] || return 1
  case "$child_real" in
    "$root_real"/*) return 0 ;;
    *) return 1 ;;
  esac
}

#######################################
# Verify GLOBAL_FILE exists and is not a quarantined *.bak file.
# Globals:
#   GLOBAL_FILE
# Arguments:
#   None
# Outputs:
#   Writes error diagnostics to STDERR on failure.
# Returns:
#   0 if valid; exits 1 otherwise.
#######################################
require_global_file() {
  if _oss_is_bak_path "$GLOBAL_FILE"; then
    printf 'ERROR: Refusing quarantined *.bak global .tool-versions: %s\n' \
      "$GLOBAL_FILE" >&2
    exit 1
  fi
  [ -f "$GLOBAL_FILE" ] || {
    printf '%s\n' "ERROR: Global .tool-versions not found: $GLOBAL_FILE" >&2
    exit 1
  }
}

#######################################
# Resolve the active Homebrew bin directory for external tool discovery.
# Globals:
#   HOMEBREW_PREFIX
# Arguments:
#   None
# Outputs:
#   Writes "<prefix>/bin" to STDOUT.
# Returns:
#   0 on success.
#######################################
resolve_brew_bin_dir() {
  local prefix=""
  if [ -n "${HOMEBREW_PREFIX:-}" ]; then
    prefix="$HOMEBREW_PREFIX"
  elif command -v brew >/dev/null 2>&1; then
    prefix="$(brew --prefix 2>/dev/null || true)"
  fi
  if [ -z "$prefix" ]; then
    prefix="$(lt_homebrew_prefix)"
  fi
  printf '%s/bin\n' "$prefix"
}

#######################################
# Print "<plugin> <version>" pairs from a .tool-versions file (CRLF-safe).
# Globals:
#   None
# Arguments:
#   $1: path to a .tool-versions file
# Outputs:
#   Writes one "<plugin> <version>" line per non-comment entry to STDOUT.
# Returns:
#   Exit status of awk.
#######################################
each_lang() {
  awk '{ sub(/\r$/, "") } /^[^# \t]/ {print $1, $2}' "$1"
}

#######################################
# Print "<domain> <name> <ref> <url>" tuples from `# @oss` directives.
# Globals:
#   None
# Arguments:
#   $1: path to a .tool-versions file
# Outputs:
#   Writes one directive tuple per `# @oss` line to STDOUT.
# Returns:
#   Exit status of awk.
#######################################
each_oss() {
  awk '
    { sub(/\r$/, "") }
    /^# @oss / {
      url = $0
      sub(/^[[:space:]]*#[[:space:]]+@oss[[:space:]]+/, "", url)
      sub(/^[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+/, "", url)
      sub(/^[^[:space:]]+[[:space:]]*/, "", url)
      print $3, $4, $5, url
    }
  ' "$1"
}

#######################################
# Validate an @oss name or ref against CWE-22 traversal and CWE-88 flags.
# Globals:
#   None
# Arguments:
#   $1: label — "name" or "ref"
#   $2: value — identifier string to check
# Outputs:
#   Writes an error message to STDERR on violation.
# Returns:
#   0 if safe; 1 if invalid or unsafe.
#######################################
validate_oss_identifier() {
  local label="$1" value="$2"
  case "$value" in
    ''|.|..|-*|.*|*..*|*/*|*\\*)
      printf 'ERROR: unsafe %s in @oss directive: %s\n' "$label" "$value" >&2
      return 1
      ;;
  esac
  if [ "$label" = "ref" ]; then
    case "$value" in
      *[!A-Za-z0-9._:+-]*)
        printf 'ERROR: unsafe %s in @oss directive: %s\n' \
          "$label" "$value" >&2
        return 1
        ;;
    esac
  else
    case "$value" in
      *[!A-Za-z0-9._-]*)
        printf 'ERROR: unsafe %s in @oss directive: %s\n' \
          "$label" "$value" >&2
        return 1
        ;;
    esac
  fi
  return 0
}

#######################################
# Validate an @oss git remote URL against option injection and bad schemes.
# Globals:
#   None
# Arguments:
#   $1: url — remote repository URL
# Outputs:
#   Writes an error message to STDERR on violation.
# Returns:
#   0 if supported and safe; 1 otherwise.
#######################################
validate_oss_url() {
  local url="$1" safe_url=""
  safe_url="$(_oss_redact_url "$url")"
  case "$url" in
    ''|-*|*[[:cntrl:]]*|*::*)
      printf 'ERROR: unsafe URL in @oss directive: %s\n' "$safe_url" >&2
      return 1
      ;;
    https://*|ssh://*|git@*:*|file://*)
      case "$url" in
        *[[:space:]]*)
          printf 'ERROR: unsafe URL in @oss directive: %s\n' "$safe_url" >&2
          return 1
          ;;
      esac
      return 0
      ;;
    /*)
      case "/$url/" in
        */../*)
          printf 'ERROR: unsafe traversal path in @oss directive: %s\n' \
            "$safe_url" >&2
          return 1
          ;;
      esac
      return 0
      ;;
    *)
      printf 'ERROR: unsupported or cleartext @oss URL scheme: %s\n' \
        "$safe_url" >&2
      return 1
      ;;
  esac
}

#######################################
# Emit a project's .tool-versions path only if confined and non-quarantined.
# Globals:
#   GLOBAL_FILE
# Arguments:
#   $1: project_dir — candidate repository directory
#   $2: real_root — canonical physical GITHUBS_ROOT directory
#   $3: global_real — canonical physical GLOBAL_FILE path (or empty)
# Outputs:
#   Writes the validated .tool-versions path to STDOUT when eligible.
# Returns:
#   Always 0.
#######################################
_oss_emit_safe_local_tv() {
  local project_dir="$1" real_root="$2" global_real="$3"
  local real_project_dir="" tv_file="" tv_real=""
  [ -d "$project_dir" ] || return 0
  [ -L "$project_dir" ] && return 0
  _oss_is_bak_path "$project_dir" && return 0
  real_project_dir="$(_oss_resolve_real_dir "$project_dir" || true)"
  _oss_is_strictly_within "$real_project_dir" "$real_root" || return 0
  _oss_has_bak_segment "$real_project_dir" && return 0
  tv_file="$project_dir/.tool-versions"
  [ -f "$tv_file" ] || return 0
  [ -L "$tv_file" ] && return 0
  _oss_is_bak_path "$tv_file" && return 0
  [ "$tv_file" = "$GLOBAL_FILE" ] && return 0
  tv_real="$real_project_dir/.tool-versions"
  [ -n "$global_real" ] && [ "$tv_real" = "$global_real" ] && return 0
  printf '%s\n' "$tv_file"
}

#######################################
# List deduplicated local project .tool-versions files combining repos.tsv
# SSOT and standard workspace groups (EC-25, CWE-22/59 confined).
# Globals:
#   MANIFEST_DIR
#   GITHUBS_ROOT
#   GLOBAL_FILE
# Arguments:
#   None
# Outputs:
#   Writes sorted, deduplicated absolute paths to local .tool-versions files.
# Returns:
#   0 on success.
#######################################
find_local_files() {  # ---- 2
  local real_root="" global_dir_real="" global_real=""
  real_root="$(_oss_resolve_real_dir "$GITHUBS_ROOT" || true)"
  [ -n "$real_root" ] || return 0
  if [ -e "$GLOBAL_FILE" ]; then
    global_dir_real="$(
      _oss_resolve_real_dir "$(dirname -- "$GLOBAL_FILE")" || true
    )"
    if [ -n "$global_dir_real" ]; then
      global_real="$global_dir_real/$(basename -- "$GLOBAL_FILE")"
    fi
  fi
  {
    if [ -f "$MANIFEST_DIR/repos.tsv" ] &&
       [ ! -L "$MANIFEST_DIR/repos.tsv" ] &&
       ! _oss_is_bak_path "$MANIFEST_DIR/repos.tsv"; then
      awk -F '\t' \
        '{ sub(/\r$/, "") } !/^[[:space:]]*(#|$)/ && NF >= 2 { print $1 }' \
        "$MANIFEST_DIR/repos.tsv" | while IFS= read -r repo_rel_path; do
        _oss_is_safe_rel_path "$repo_rel_path" || continue
        _oss_emit_safe_local_tv \
          "$GITHUBS_ROOT/$repo_rel_path" "$real_root" "$global_real"
      done
    fi
    for project_dir in \
      "$GITHUBS_ROOT/dev-tools"/* \
      "$GITHUBS_ROOT/freeride"/* \
      "$GITHUBS_ROOT/coralstay-software-factory/components"/* \
      "$GITHUBS_ROOT/toy-project"/*; do
      _oss_emit_safe_local_tv "$project_dir" "$real_root" "$global_real"
    done
  } | sort -u
}

#######################################
# Print the uv tools installation directory honoring UV_TOOL_DIR / XDG.
# Globals:
#   UV_TOOL_DIR
#   XDG_DATA_HOME
#   HOME
# Arguments:
#   None
# Outputs:
#   Writes the uv tools directory path to STDOUT.
# Returns:
#   0 on success.
#######################################
_resolve_uv_tool_dir() {
  if [ -n "${UV_TOOL_DIR:-}" ]; then
    printf '%s\n' "$UV_TOOL_DIR"
    return 0
  fi
  case "${XDG_DATA_HOME:-}" in
    /*) printf '%s/uv/tools\n' "$XDG_DATA_HOME" ;;
    *)  printf '%s/.local/share/uv/tools\n' "$HOME" ;;
  esac
}

#######################################
# Resolve an external binary for an @oss package across brew, uv, and /usr/bin.
# Globals:
#   None
# Arguments:
#   $1: pkg_name — @oss package directory name
#   $2: bin_name — executable filename to locate
#   $3: brew_bin_dir — resolved Homebrew bin directory
# Outputs:
#   Writes the resolved executable path to STDOUT on success.
# Returns:
#   0 if found; 1 if not found.
#######################################
_resolve_external_tool_bin() {
  local pkg_name="$1" bin_name="$2" brew_bin_dir="$3" uv_tools_dir=""
  if [ -x "$brew_bin_dir/$bin_name" ]; then
    printf '%s\n' "$brew_bin_dir/$bin_name"
    return 0
  fi
  uv_tools_dir="$(_resolve_uv_tool_dir)"
  if [ -x "$uv_tools_dir/$pkg_name/bin/$bin_name" ]; then
    printf '%s\n' "$uv_tools_dir/$pkg_name/bin/$bin_name"
    return 0
  fi
  if [ -x "/usr/bin/$bin_name" ]; then
    printf '%s\n' "/usr/bin/$bin_name"
    return 0
  fi
  return 1
}

#######################################
# Copy or link pre-existing binaries from <oss_pkg_dir>/upstream/bin into
# <oss_pkg_dir>/<ref>/bin without overwriting existing entries (max depth 2).
# Globals:
#   None
# Arguments:
#   $1: oss_pkg_dir — package container directory under opensource/
#   $2: ref — materialized tag/branch directory name
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
_populate_upstream_bins() {
  local oss_pkg_dir="$1" ref="$2"
  local item="" bin_filename="" dest_path="" resolved_item=""
  local real_upstream="" lower_name="" resolved_dir="" resolved_real=""
  [ -d "$oss_pkg_dir/upstream/bin" ] || return 0
  [ -L "$oss_pkg_dir/upstream/bin" ] && return 0
  real_upstream="$(
    cd -P -- "$oss_pkg_dir/upstream" 2>/dev/null && pwd -P
  )" || true
  [ -n "$real_upstream" ] || return 0
  mkdir -p "$oss_pkg_dir/$ref/bin"
  for item in "$oss_pkg_dir/upstream/bin"/*; do
    [ -e "$item" ] || [ -L "$item" ] || continue
    bin_filename="$(basename -- "$item")"
    lower_name="$(printf '%s' "$bin_filename" | tr '[:upper:]' '[:lower:]')"
    case "$lower_name" in
      *.bak) continue ;;
    esac
    dest_path="$oss_pkg_dir/$ref/bin/$bin_filename"
    if [ -e "$dest_path" ] || [ -L "$dest_path" ]; then
      continue
    fi
    if [ ! -L "$item" ]; then
      cp -R -- "$item" "$dest_path"
      continue
    fi
    resolved_item="$(lt_resolve_symlink_target "$item" 2>/dev/null || true)"
    [ -n "$resolved_item" ] && [ -e "$resolved_item" ] || continue
    resolved_dir="$(
      cd -P -- "$(dirname -- "$resolved_item")" 2>/dev/null && pwd -P
    )" || true
    [ -n "$resolved_dir" ] || continue
    resolved_real="$resolved_dir/$(basename -- "$resolved_item")"
    lower_name="$(printf '%s' "$resolved_real" | tr '[:upper:]' '[:lower:]')"
    case "/$lower_name/" in
      *.bak/*) continue ;;
    esac
    case "$resolved_real" in
      "$real_upstream"/*) ln -sfn -- "$resolved_real" "$dest_path" ;;
    esac
  done
}

#######################################
# Populate <oss_pkg_dir>/<ref>/bin (and Backlog.md dist/node_modules) from
# upstream binaries and external brew/uv/system tool binaries.
# Globals:
#   None
# Arguments:
#   $1: oss_pkg_dir — package container directory under opensource/
#   $2: ref — materialized tag/branch directory name
# Outputs:
#   None
# Returns:
#   Always 0.
#######################################
populate_ref_bins() {
  local oss_pkg_dir="$1" ref="$2" pkg_name="" brew_bin_dir=""
  local external_binary_name="" resolved_ext_bin="" ref_bin_dir=""
  pkg_name="$(basename "$oss_pkg_dir")"
  brew_bin_dir="$(resolve_brew_bin_dir)"
  ref_bin_dir="$oss_pkg_dir/$ref/bin"
  _populate_upstream_bins "$oss_pkg_dir" "$ref"

  if [ "$pkg_name" = "tmuxinator" ] && [ -x "$brew_bin_dir/tmuxinator" ]; then
    mkdir -p "$ref_bin_dir"
    ln -sfn -- "$brew_bin_dir/tmuxinator" "$ref_bin_dir/tmuxinator"
  fi
  if [ "$pkg_name" = "checkov" ] && [ -x "$brew_bin_dir/checkov" ]; then
    mkdir -p "$ref_bin_dir"
    ln -sfn -- "$brew_bin_dir/checkov" "$ref_bin_dir/checkov"
  fi

  case "$pkg_name" in
    neovim)   external_binary_name="nvim" ;;
    ripgrep)  external_binary_name="rg" ;;
    tlrc)     external_binary_name="tldr" ;;
    vim|tmux|bat|gh|btop|tig|tokei|jq|yq|shellcheck|shfmt|actionlint| \
    hyperfine|ruff|vulture|sqlfluff|terraform|tflint|terraform-docs| \
    trivy|gitleaks|infracost|conftest|kubeconform|k3d|k6|podman| \
    docker-compose)
      external_binary_name="$pkg_name"
      ;;
  esac
  if [ -n "$external_binary_name" ] &&
     [ ! -e "$ref_bin_dir/$external_binary_name" ]; then
    if resolved_ext_bin="$(
      _resolve_external_tool_bin \
        "$pkg_name" "$external_binary_name" "$brew_bin_dir"
    )"; then
      mkdir -p "$ref_bin_dir"
      ln -sfn -- "$resolved_ext_bin" "$ref_bin_dir/$external_binary_name"
    fi
  fi

  if [ "$pkg_name" = "Backlog.md" ]; then
    if [ -d "$oss_pkg_dir/upstream/dist" ] &&
       [ ! -e "$oss_pkg_dir/$ref/dist" ]; then
      ln -sfn -- "../upstream/dist" "$oss_pkg_dir/$ref/dist"
    fi
    if [ -d "$oss_pkg_dir/upstream/node_modules" ] &&
       [ ! -e "$oss_pkg_dir/$ref/node_modules" ]; then
      ln -sfn -- "../upstream/node_modules" "$oss_pkg_dir/$ref/node_modules"
    fi
  fi
  return 0
}

#######################################
# Materialize a pinned @oss ref into a git bundle and detached worktree
# using offline-first tag resolution and fail-closed missing-tag handling.
# Globals:
#   None
# Arguments:
#   $1: oss_pkg_dir — package container directory under opensource/
#   $2: ref — tag or branch reference to materialize
# Outputs:
#   Writes error messages to STDERR on invalid ref or unresolvable tag.
# Returns:
#   0 on success; 1 on validation or tag-resolution failure.
#######################################
materialize_ref() {  # ---- 3
  local oss_pkg_dir="$1" ref="$2" target_commit=""
  local upstream_dir="$oss_pkg_dir/upstream"
  local bundle_file="$oss_pkg_dir/bundles/${ref}.bundle"
  validate_oss_identifier "ref" "$ref" || return 1
  mkdir -p "$oss_pkg_dir/bundles"
  if [ -f "$bundle_file" ] && [ -d "$oss_pkg_dir/$ref" ]; then
    populate_ref_bins "$oss_pkg_dir" "$ref"
    return 0
  fi

  case "$ref" in
    main|master|trunk|0.29.0-dev|branch:*)
      target_commit="HEAD"
      ;;
    *)
      if git -C "$upstream_dir" rev-parse -q --verify \
           "refs/tags/$ref" >/dev/null 2>&1; then
        target_commit="refs/tags/$ref"
      elif git -C "$upstream_dir" rev-parse -q --verify \
           "refs/tags/v$ref" >/dev/null 2>&1; then
        target_commit="refs/tags/v$ref"
      elif git -C "$upstream_dir" fetch --depth 1 --quiet origin \
           "refs/tags/$ref:refs/tags/$ref" 2>/dev/null; then
        target_commit="refs/tags/$ref"
      elif git -C "$upstream_dir" fetch --depth 1 --quiet origin \
           "refs/tags/v$ref:refs/tags/v$ref" 2>/dev/null; then
        target_commit="refs/tags/v$ref"
      else
        printf 'ERROR: @oss tag %s not found in %s ' "$ref" "$upstream_dir" >&2
        printf '%s\n' "(refusing silent HEAD fallback)" >&2
        return 1
      fi
      ;;
  esac

  if [ ! -f "$bundle_file" ]; then
    git -C "$upstream_dir" bundle create "$bundle_file" "$target_commit" \
      >/dev/null 2>&1  # ---- 4
  fi
  if [ ! -d "$oss_pkg_dir/$ref" ]; then
    git -C "$upstream_dir" worktree add --quiet --detach \
      "$oss_pkg_dir/$ref" "$target_commit" 2>/dev/null ||
    git -C "$upstream_dir" worktree add --force --quiet --detach \
      "$oss_pkg_dir/$ref" "$target_commit"  # ---- 5
  fi
  populate_ref_bins "$oss_pkg_dir" "$ref"
}

#######################################
# Remove legacy main/master/trunk worktrees and bundles once pinned to a tag.
# Globals:
#   None
# Arguments:
#   $1: oss_pkg_dir — package container directory under opensource/
#   $2: active_ref — currently active pinned ref
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
cleanup_stale_branch_refs() {  # ---- 6
  local oss_pkg_dir="$1" active_ref="$2" old_ref=""
  case "$active_ref" in
    main|master|trunk) return 0 ;;
  esac
  for old_ref in main master trunk; do
    if [ -d "$oss_pkg_dir/$old_ref" ]; then
      git -C "$oss_pkg_dir/upstream" worktree remove --force \
        "$oss_pkg_dir/$old_ref" 2>/dev/null ||
        rm -rf "${oss_pkg_dir:?}/${old_ref:?}"  # ---- 7
    fi
    rm -f "$oss_pkg_dir/bundles/${old_ref}.bundle"
  done
}

#######################################
# Idempotently add <pattern> to a repository's git info/exclude (worktree-safe).
# Globals:
#   None
# Arguments:
#   $1: project_dir — repository root directory
#   $2: pattern — gitignore pattern line to ensure
# Outputs:
#   None
# Returns:
#   0 on success or if not a git repository.
#######################################
ensure_git_exclude() {
  local project_dir="$1" pattern="$2" exclude_file="" exclude_dir=""
  local git_common_dir="" git_common_real="" exclude_dir_real=""
  [ -e "$project_dir/.git" ] || return 0
  exclude_file="$(
    git -C "$project_dir" rev-parse --git-path info/exclude 2>/dev/null ||
    true
  )"
  [ -n "$exclude_file" ] || return 0
  case "$exclude_file" in
    /*) ;;
    *) exclude_file="$project_dir/$exclude_file" ;;
  esac
  if [ -L "$exclude_file" ] || _oss_is_bak_path "$exclude_file"; then
    printf 'ERROR: refusing symlinked or quarantined git exclude file: %s\n' \
      "$exclude_file" >&2
    return 1
  fi
  exclude_dir="$(dirname -- "$exclude_file")"
  if [ -L "$exclude_dir" ]; then
    printf 'ERROR: refusing symlinked git exclude dir: %s\n' "$exclude_dir" >&2
    return 1
  fi
  mkdir -p "$exclude_dir"
  git_common_dir="$(
    git -C "$project_dir" rev-parse --git-common-dir 2>/dev/null || true
  )"
  if [ -n "$git_common_dir" ]; then
    case "$git_common_dir" in
      /*) ;;
      *) git_common_dir="$project_dir/$git_common_dir" ;;
    esac
    git_common_real="$(_oss_resolve_real_dir "$git_common_dir" || true)"
    exclude_dir_real="$(_oss_resolve_real_dir "$exclude_dir" || true)"
    if [ -n "$git_common_real" ] &&
       ! _oss_is_strictly_within "$exclude_dir_real" "$git_common_real"; then
      printf 'ERROR: git exclude path escapes git dir: %s\n' \
        "$exclude_file" >&2
      return 1
    fi
  fi
  if ! grep -qxF -- "$pattern" "$exclude_file" 2>/dev/null; then
    if [ -s "$exclude_file" ] && [ -n "$(tail -c 1 -- "$exclude_file")" ]; then
      printf '\n' >> "$exclude_file"
    fi
    printf '%s\n' "$pattern" >> "$exclude_file"
  fi
}

#######################################
# Render global SSOT runtimes, @oss catalog state, and local overrides.
# Globals:
#   GLOBAL_FILE
#   OPENSOURCE_DIR
#   GITHUBS_ROOT
# Arguments:
#   None
# Outputs:
#   Writes the formatted status report to STDOUT.
# Returns:
#   0 on success.
#######################################
cmd_status() {
  require_global_file
  local lang="" runtime_version="" domain="" name="" ref="" _url=""
  local dir="" state="" local_tv_file="" relative_tv_path=""
  local project_rel_path="" lang_name="" lang_version=""
  local oss_domain="" oss_name="" oss_ref=""
  echo "========================================================"
  echo " [Global SSOT] $GLOBAL_FILE"
  echo "========================================================"
  echo ""
  echo "[1] Global Language Runtimes (asdf)"
  each_lang "$GLOBAL_FILE" | while read -r lang runtime_version; do
    printf "  %-12s : %s\n" "$lang" "$runtime_version"
  done

  echo ""
  echo "[2] Global Open-Source Catalog (@oss)"
  each_oss "$GLOBAL_FILE" | while read -r domain name ref _url; do
    if [ "$domain" = "study" ]; then
      dir="$OPENSOURCE_DIR/to-study/$name"
    else
      dir="$OPENSOURCE_DIR/in-use/$name"
    fi
    state="MISSING"
    if [ -d "$dir/upstream/.git" ] &&
       [ -f "$dir/bundles/${ref}.bundle" ] &&
       [ -d "$dir/$ref" ]; then
      state="OK:bundle+ref"
    elif [ -d "$dir/upstream/.git" ] || [ -d "$dir/.git" ]; then
      state="PARTIAL"
    fi
    printf "  [%-6s] %-24s %-12s (%s)\n" "$domain" "$name" "$ref" "$state"
  done

  echo ""
  echo "[3] Local Project Overrides (<project>/.tool-versions & .opensource/)"
  find_local_files | while IFS= read -r local_tv_file; do
    relative_tv_path="${local_tv_file#"$GITHUBS_ROOT"/}"
    project_rel_path="${relative_tv_path%/.tool-versions}"
    echo "  * $project_rel_path"
    each_lang "$local_tv_file" | while read -r lang_name lang_version; do
      printf "      [lang] %-22s : %s\n" "$lang_name" "$lang_version"
    done
    each_oss "$local_tv_file" | while read -r oss_domain oss_name oss_ref _; do
      printf "      [oss:%-5s] %-17s : %s\n" \
        "$oss_domain" "$oss_name" "$oss_ref"
    done
  done
}

#######################################
# Display the local .tool-versions in $PWD or the inherited global SSOT.
# Globals:
#   PWD
#   GLOBAL_FILE
# Arguments:
#   None
# Outputs:
#   Writes the active .tool-versions contents to STDOUT.
# Returns:
#   0 on success.
#######################################
cmd_current() {
  require_global_file
  local local_tv="$PWD/.tool-versions"
  if [ -L "$local_tv" ] || _oss_is_bak_path "$local_tv"; then
    printf 'ERROR: refusing symlinked or quarantined .tool-versions: %s\n' \
      "$local_tv" >&2
    exit 1
  fi
  if [ -f "$local_tv" ] && [ "$local_tv" != "$GLOBAL_FILE" ]; then
    echo "=== Local .tool-versions ($local_tv) ==="
    cat -- "$local_tv"
  else
    echo "=== No local .tool-versions in $PWD (inheriting Global SSOT) ==="
    each_lang "$GLOBAL_FILE"
  fi
}

_OSS_PROJECT_TMP=""

#######################################
# Remove temporary filter results file allocated by cmd_project.
# Globals:
#   _OSS_PROJECT_TMP (read, written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
_oss_project_cleanup() {
  if [ -n "${_OSS_PROJECT_TMP:-}" ]; then
    rm -f "$_OSS_PROJECT_TMP"
    _OSS_PROJECT_TMP=""
  fi
}

#######################################
# Print local .tool-versions files matching a case-insensitive substring filter.
# Globals:
#   GITHUBS_ROOT
#   _OSS_PROJECT_TMP (written)
# Arguments:
#   $@: [--] <project-name> (or -h/--help)
# Outputs:
#   Writes matching .tool-versions files to STDOUT or info/errors to STDERR.
# Returns:
#   0 on success; exits with 2 on invalid/missing arguments.
#######################################
cmd_project() {
  local filter="" end_opts=false arg="" matched_count=0
  local local_tv_file="" relative_tv_path=""
  if _has_help_flag "$@"; then
    cmd_help
    return 0
  fi
  for arg in "$@"; do
    if [ "$end_opts" = "false" ] && [ "$arg" = "--" ]; then
      end_opts=true
      continue
    fi
    if [ "$end_opts" = "false" ]; then
      case "$arg" in
        -*)
          printf 'ERROR: unknown option for project: %s\n' "$arg" >&2
          exit 2
          ;;
      esac
    fi
    if [ -n "$filter" ]; then
      printf 'ERROR: unexpected extra argument for project: %s\n' "$arg" >&2
      exit 2
    fi
    filter="$arg"
  done
  if [ -z "$filter" ]; then
    printf '%s\n' "Usage: dev-toolchain project [--] <project-name>" >&2
    exit 2
  fi
  require_global_file
  _OSS_PROJECT_TMP="$(mktemp)"
  trap '_oss_project_cleanup' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  find_local_files | grep -iF -- "$filter" > "$_OSS_PROJECT_TMP" || true
  while IFS= read -r local_tv_file; do
    [ -n "$local_tv_file" ] || continue
    [ -L "$local_tv_file" ] && continue
    _oss_is_bak_path "$local_tv_file" && continue
    matched_count=$((matched_count + 1))
    relative_tv_path="${local_tv_file#"$GITHUBS_ROOT"/}"
    echo "=== ${relative_tv_path%/.tool-versions} ($relative_tv_path) ==="
    cat -- "$local_tv_file"
    echo ""
  done < "$_OSS_PROJECT_TMP"
  _oss_project_cleanup
  trap - EXIT INT TERM
  if [ "$matched_count" -eq 0 ]; then
    printf 'INFO: no local .tool-versions matched filter: %s\n' "$filter" >&2
  fi
}

_OSS_SYNC_TMP_DIR=""

#######################################
# Remove temporary sync staging directory and release the exclusive sync lock.
# Globals:
#   _OSS_SYNC_TMP_DIR (read, written)
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   0 on success.
#######################################
_oss_sync_cleanup() {
  if [ -n "${_OSS_SYNC_TMP_DIR:-}" ] && [ -d "$_OSS_SYNC_TMP_DIR" ]; then
    rm -rf "$_OSS_SYNC_TMP_DIR"
    _OSS_SYNC_TMP_DIR=""
  fi
  release_lock
}

#######################################
# Clone, materialize, and link global @oss entries from GLOBAL_FILE.
# Globals:
#   GLOBAL_FILE
#   OPENSOURCE_DIR
# Arguments:
#   $1: global_oss_tmp — temporary file path for parsed global @oss directives
# Outputs:
#   Writes sync progress lines to STDOUT.
# Returns:
#   0 on success; non-zero on validation, clone, or materialize failure.
#######################################
_sync_global_oss() {
  local global_oss_tmp="$1"
  local oss_domain="" oss_name="" oss_ref="" oss_url="" oss_pkg_dir=""
  echo "==> Syncing global @oss repositories & bundles from $GLOBAL_FILE ..."
  each_oss "$GLOBAL_FILE" > "$global_oss_tmp"
  while read -r oss_domain oss_name oss_ref oss_url; do
    [ -n "$oss_name" ] || continue
    validate_oss_identifier "name" "$oss_name"
    validate_oss_identifier "ref" "$oss_ref"
    if [ "$oss_domain" = "study" ]; then
      oss_pkg_dir="$OPENSOURCE_DIR/to-study/$oss_name"
    else
      oss_pkg_dir="$OPENSOURCE_DIR/in-use/$oss_name"
    fi
    mkdir -p "$oss_pkg_dir/bundles"
    if [ ! -d "$oss_pkg_dir/upstream/.git" ]; then
      validate_oss_url "$oss_url"
      echo "  [CLONE]  $oss_name -> $oss_pkg_dir/upstream"
      GIT_ALLOW_PROTOCOL="https:ssh:file" \
        GIT_CONFIG_COUNT=1 \
        GIT_CONFIG_KEY_0="protocol.ext.allow" \
        GIT_CONFIG_VALUE_0="never" \
        git clone -c protocol.ext.allow=never --depth 1 --quiet -- \
        "$oss_url" "$oss_pkg_dir/upstream"  # ---- 8
    fi
    materialize_ref "$oss_pkg_dir" "$oss_ref"
    cleanup_stale_branch_refs "$oss_pkg_dir" "$oss_ref"
    ln -sfn -- "$oss_ref" "$oss_pkg_dir/current"
    if [ -d "$oss_pkg_dir/$oss_ref/bin" ]; then
      ln -sfn -- "current/bin" "$oss_pkg_dir/bin"
    fi
    if [ -d "$oss_pkg_dir/$oss_ref/dist" ]; then
      ln -sfn -- "current/dist" "$oss_pkg_dir/dist"
    fi
    echo "  [OK]     $oss_name (bundles/${oss_ref}.bundle + ${oss_ref}/)"
  done < "$global_oss_tmp"
}

#######################################
# Materialize project-specific @oss refs and wire .opensource/<name> symlinks.
# Globals:
#   GITHUBS_ROOT
#   OPENSOURCE_DIR
# Arguments:
#   $1: local_files_tmp — temporary file listing local .tool-versions paths
#   $2: proj_oss_tmp — temporary scratch file for per-project @oss lines
# Outputs:
#   Writes link progress lines to STDOUT.
# Returns:
#   0 on success; non-zero on validation or materialize failure.
#######################################
_sync_project_oss() {
  local local_files_tmp="$1" proj_oss_tmp="$2"
  local local_tv_file="" project_dir="" project_rel_path="" oss_entry_count=0
  local oss_domain="" oss_name="" oss_ref="" oss_pkg_dir="" oss_bucket=""
  echo "==> Syncing project-specific @oss refs & .opensource/ symlinks ..."
  find_local_files > "$local_files_tmp"
  while IFS= read -r local_tv_file; do
    [ -n "$local_tv_file" ] || continue
    [ -L "$local_tv_file" ] && continue
    _oss_is_bak_path "$local_tv_file" && continue
    project_dir="$(dirname -- "$local_tv_file")"
    project_rel_path="${project_dir#"$GITHUBS_ROOT"/}"
    each_oss "$local_tv_file" > "$proj_oss_tmp"
    oss_entry_count="$(wc -l < "$proj_oss_tmp" | tr -d ' ')"
    if [ "$oss_entry_count" -gt 0 ]; then
      if [ -L "$project_dir/.opensource" ]; then
        printf 'ERROR: refusing symlinked .opensource directory: %s\n' \
          "$project_dir/.opensource" >&2
        return 1
      fi
      mkdir -p "$project_dir/.opensource"
      ensure_git_exclude "$project_dir" ".opensource/"  # ---- 9
    fi
    while read -r oss_domain oss_name oss_ref _; do
      [ -n "$oss_name" ] || continue
      validate_oss_identifier "name" "$oss_name"
      validate_oss_identifier "ref" "$oss_ref"
      if [ "$oss_domain" = "study" ]; then
        oss_pkg_dir="$OPENSOURCE_DIR/to-study/$oss_name"
      else
        oss_pkg_dir="$OPENSOURCE_DIR/in-use/$oss_name"
      fi
      if [ -d "$oss_pkg_dir/upstream/.git" ]; then
        materialize_ref "$oss_pkg_dir" "$oss_ref"
        ln -sfn -- "$oss_pkg_dir/$oss_ref" \
          "$project_dir/.opensource/$oss_name"
        oss_bucket="$(basename "$(dirname "$oss_pkg_dir")")"
        printf '  [LINK]   %s/.opensource/%s -> opensource/%s/%s/%s\n' \
          "$project_rel_path" "$oss_name" "$oss_bucket" "$oss_name" "$oss_ref"
      fi
    done < "$proj_oss_tmp"
  done < "$local_files_tmp"
}

#######################################
# Serialize concurrent `dev-toolchain sync` runs via lock_and_proc.sh and
# synchronize global and project-local @oss repositories.
# Globals:
#   OPENSOURCE_DIR
#   _OSS_SYNC_TMP_DIR (written)
# Arguments:
#   None
# Outputs:
#   Writes sync progress to STDOUT.
# Returns:
#   0 on success; non-zero on lock timeout or sync failure.
#######################################
cmd_sync() {  # ---- 10
  require_global_file
  mkdir -p "$OPENSOURCE_DIR/in-use"
  trap '_oss_sync_cleanup' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  acquire_lock_wait "$OPENSOURCE_DIR/.sync.lock" 300
  _OSS_SYNC_TMP_DIR="$(mktemp -d)"
  chmod 700 "$_OSS_SYNC_TMP_DIR" 2>/dev/null || true

  _sync_global_oss "$_OSS_SYNC_TMP_DIR/global_oss"
  _sync_project_oss \
    "$_OSS_SYNC_TMP_DIR/local_files" "$_OSS_SYNC_TMP_DIR/proj_oss"

  _oss_sync_cleanup
  trap - EXIT INT TERM
}

#######################################
# Print CLI usage help with dynamically counted language and @oss totals.
# Globals:
#   GLOBAL_FILE
# Arguments:
#   None
# Outputs:
#   Writes the full help banner to STDOUT.
# Returns:
#   0 on success.
#######################################
cmd_help() {
  local lang_count="0" oss_count="0"
  if [ -f "$GLOBAL_FILE" ]; then
    lang_count="$(each_lang "$GLOBAL_FILE" | wc -l | tr -d ' ')"
    oss_count="$(each_oss "$GLOBAL_FILE" | wc -l | tr -d ' ')"
  fi
  cat <<EOF
==============================================================================
 🧰 dev-toolchain — macOS 언어 런타임(asdf) & 오픈소스(@oss) 통합 버전 매니저
==============================================================================

사용법 (Usage):
  dev-toolchain [명령어 또는 설치 플래그]

1. 오픈소스(@oss) & 언어(.tool-versions) 조회·동기화 명령어:
  dev-toolchain status           글로벌 SSOT(.tool-versions)의 언어 ${lang_count}종,
                                 오픈소스 ${oss_count}종(@oss), 프로젝트별 로컬 규칙 전체 출력
  dev-toolchain current          현재 디렉터리(\$PWD)에 적용되는 로컬 .tool-versions 확인
  dev-toolchain project <이름>   이름이 일치하는 프로젝트의 로컬 .tool-versions 조회
  dev-toolchain sync             글로벌/로컬 .tool-versions의 @oss 목록 기준으로
                                 upstream/ 클론, bundles/<태그>.bundle, <태그>/ 폴더 및
                                 프로젝트별 .opensource/<이름> 심볼릭 링크 일괄 동기화
  dev-toolchain workspace [status|link|bootstrap|capture|owner|tools] [--dry-run]
                                 ~/githubs 저장소 배치·심볼릭 링크·담당(owner)·도구(tools)
                                 상태 비교(status)·복원(link, bootstrap)·기록(capture)·감사(tools audit)
  dev-toolchain runtime [matrix|inspect|check|patch]
                                 전 저장소의 asdf 런타임 선언·상속·실사용 탐지 매트릭스 조회,
                                 드리프트 검사(check), 주석(# @oss) 보존 패치 지정(patch)
  dev-toolchain help (-h|--help) 이 도움말 출력
  dev-toolchain -V (--version)   버전 정보 출력

2. 언어 런타임(asdf) 부트스트랩 & 설치 명령어:
  dev-toolchain                  대화형 언어/버전 선택 설치기 실행
  dev-toolchain --all --yes      선택 화면 없이 기본 언어/버전 일괄 설치
  dev-toolchain --dry-run        실제 변경 없이 설치 예정 동작만 미리보기
  dev-toolchain --local[=<dir>]  전역(~/.tool-versions) 대신 로컬 디렉터리에만 버전 고정

3. 제거 명령어:
  dev-toolchain-uninstall [--yes] [--dry-run]
                                 dev-toolchain이 설치한 런타임·플러그인·셸 설정 복원

4. 오픈소스 디렉터리 구조 (opensource/in-use/<이름>/):
  ├── upstream/                  원본 git clone (fetch/업데이트 모체)
  ├── bundles/<버전>.bundle      특정 버전 git bundle 아카이브
  ├── <버전>/                    다른 프로젝트가 심볼릭 링크로 참조하는 버전별 폴더
  └── current -> <버전>          전역 기본 버전 심볼릭 링크
==============================================================================
EOF
}

#######################################
# Check whether -h or --help appears before `--` in the argument list.
# Globals:
#   None
# Arguments:
#   $@: command arguments to scan
# Outputs:
#   None
# Returns:
#   0 if a help flag precedes `--`; 1 otherwise.
#######################################
_has_help_flag() {
  local arg=""
  for arg in "$@"; do
    case "$arg" in
      --) return 1 ;;
      -h|--help) return 0 ;;
    esac
  done
  return 1
}

#######################################
# Reject unexpected extra arguments for zero-argument subcommands (honoring
# --help precedence).
# Globals:
#   None
# Arguments:
#   $1: subcmd — subcommand name for diagnostics
#   $2..: remaining CLI arguments
# Outputs:
#   Writes help to STDOUT if -h/--help is present, else an error to STDERR.
# Returns:
#   0 if no extra args; exits with 0 on help or 2 on unexpected arguments.
#######################################
_reject_extra_args() {
  local subcmd="$1"
  shift
  if _has_help_flag "$@"; then
    cmd_help
    exit 0
  fi
  if [ "$#" -gt 0 ]; then
    printf 'ERROR: unknown option or unexpected argument for %s: %s\n' \
      "$subcmd" "$1" >&2
    exit 2
  fi
}

if [ "$#" -eq 0 ]; then
  cmd_status
  exit 0
fi

subcommand="$1"
shift
case "$subcommand" in  # ---- 11
  status|--status)
    _reject_extra_args status "$@"
    cmd_status
    ;;
  current|--current)
    _reject_extra_args current "$@"
    cmd_current
    ;;
  project|--project)
    cmd_project "$@"
    ;;
  sync|--sync)
    _reject_extra_args sync "$@"
    cmd_sync
    ;;
  help|--help|-h)
    _reject_extra_args help "$@"
    cmd_help
    ;;
  --version|-V)
    _reject_extra_args version "$@"
    printf '%s\n' "dev-toolchain $OSS_CLI_VERSION"
    ;;
  *)
    if _has_help_flag "$@"; then
      cmd_help
      exit 0
    fi
    printf 'ERROR: unknown command or option: %s\n' "$subcommand" >&2
    cmd_help >&2
    exit 2
    ;;
esac

# ======== 노트 ========
# 1 저장소 위치 가정: ~/githubs/<그룹>/<저장소>
#   설명: 심볼릭 링크를 SYMLOOP_MAX=40 가드로 따라가 SCRIPT_DIR을 구하고 두 단계 위를 githubs 루트로 본다.
#   관련: ~/githubs/opensource, install.sh
# 2 로컬 .tool-versions 탐색 범위(repos.tsv SSOT + 4개 그룹 병합)
#   설명: workspace/repos.tsv 를 우선 읽어 루트 레벨 저장소를 포함하고, 테스트 샌드박스 호환을 위해 4개 그룹 글롭과 중복 제거·정렬한다(EC-25).
# 3 엄격한 태그 구체화(오프라인 우선 · Fail-Closed, EC-23)
#   설명: 로컬 refs/tags/$ref 와 refs/tags/v$ref 를 먼저 확인하고, 미매칭 시 HEAD 로 무음 폴백하지 않고 즉시 오류를 반환한다.
# 4 git 번들로 해당 ref를 보관
#   설명: upstream이 사라지거나 바뀌어도 그 시점을 복원할 수 있게 번들 아카이브를 만든다.
# 5 worktree 생성 재시도(--force)
#   설명: 첫 시도 실패 시 --force로 재시도한다.
# 6 브랜치성 ref 정리
#   설명: 활성 ref가 main/master/trunk가 아닐 때 이전 브랜치성 worktree와 번들을 치운다.
# 7 빈 변수로 인한 광범위 삭제 방지
#   설명: ${var:?}는 변수가 비면 즉시 중단시킨다.
# 8 외부 저장소 clone(CWE-88 `--` 가드)
#   설명: URL 스킴을 검증하고 `--` 옵션 종료 구분자를 붙여 옵션 주입을 차단한다.
# 9 git worktree 호환 info/exclude 갱신(EC-11)
#   설명: .git 이 디렉터리이든 worktree 파일이든 `git rev-parse --git-path info/exclude` 로 정확한 제외 파일에 기록한다.
# 10 배타 잠금 및 시그널 안전 전역·프로젝트 동기화(EC-25b, CON-06)
#   설명: .sync.lock 으로 직렬화하고 EXIT trap 에서만 정리하며 INT(130)/TERM(143) 은 즉시 종료한다.
# 11 서브커맨드 디스패치
#   설명: 인자가 없으면 status이며, `--version`/`--help`/`--` 와 미등록 플래그 exit 2 를 일관 처리한다(EC-22).

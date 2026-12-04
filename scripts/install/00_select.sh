#!/usr/bin/env sh
# ---
# title: 00_select
# description: 설치할 언어와 버전을 대화형 또는 플래그로 고르고 선택 파일 경로를 출력하는 단계 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] 설치할 언어 · 버전을 고르는 일을 매번 손으로 .tool-versions 에 적어야 했다. 대화형 선택과 플래그 선택을 한 곳에 모았다.
# [동작] 입력: 대화형(/dev/tty) 또는 플래그 → 처리: 언어 · 버전 목록을 미리 받아 고르게 하고 범위(전역 · 로컬)를 정함 → 출력: 선택 파일 경로 한 줄만 stdout(메뉴 ·
#   질문은 /dev/tty 로)
# [확인] spec/select_spec.sh 5개(shellspec, sh · dash). 사람이 터미널에서 직접 치는 대화형 흐름은 TASK-27(Done)에서 따로 확인했다.
# [한계] raw 터미널 · 뒤로가기 조합 검증이 남아 있다(DRAFT-4). 뒤로가기는 언어 단위로만 된다(decision-21). 911줄로 커서 py 전환 대상이다(decision-26).
# Interactive language/version picker.
#
# Prints nothing but a single file path to stdout on success (the resulting
# .tool-versions-style selection file) — every prompt and menu line goes to
# /dev/tty instead, so this script is safe to call via command substitution
# (`SELECTION_FILE="$(sh 00_select.sh)"`).
#
# Flags:
#   --all         skip the menu, select every language at its default version
#   --yes         skip the final "install these?" confirmation
#   --local[=DIR] pin to DIR (default: current directory) instead of asking;
#                 skips the interactive global/local prompt too
#
# If there is no controlling terminal at all (CI, fully non-interactive
# pipes), falls back to --all behavior automatically instead of hanging on
# a `read` that can never return. Pin scope likewise defaults to global
# when there's no tty to ask.

# -e: any unhandled non-zero exit kills the script. -u: referencing an
# unset variable is an error. (No pipefail — that's a bash/ksh/zsh
# extension, not POSIX; dash doesn't have it. This script avoids relying on
# it — see the fd-3 process-substitution replacement below for why piping
# straight into a loop was already avoided regardless.)
set -eu

# Resolve this script's own directory, regardless of the caller's cwd, so
# `. lib.sh` below always finds the right file. $0 (not ${BASH_SOURCE[0]}
# — POSIX sh has no BASH_SOURCE) works here because every caller always
# invokes this script by path (never a bare name looked up on PATH).
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
# Pull in log/step/die/run/each_tool/binary_for_plugin/etc.
. "$SCRIPT_DIR/../lib.sh"

# Two directories up from scripts/install/ is the repo root.
REPO_ROOT="$(repo_root_from "$0")"
readonly REPO_ROOT
# The shipped, default list of languages/versions this repo installs.
readonly DEFAULT_CONFIG="$REPO_ROOT/.tool-versions"
# Bail out early with a clear message if the repo is somehow missing it.
[ -f "$DEFAULT_CONFIG" ] || die "Config file not found: $DEFAULT_CONFIG"

# Flags default to off; the loop below flips them on if passed.
SELECT_ALL=false
AUTO_YES=false
# SCOPE is empty until either a --local flag or the interactive prompt
# (further below) sets it to "global" or "local".
SCOPE=""
SCOPE_DIR=""
for arg in "$@"; do
  case "$arg" in
    --all) SELECT_ALL=true ;;
    --yes) AUTO_YES=true ;;
    --local) SCOPE="local"; SCOPE_DIR="$(pwd)" ;;
    --local=*) SCOPE="local"; SCOPE_DIR="${arg#--local=}" ;;
    # (unrecognized flags are silently ignored here — main.sh validates them)
  esac
done

# resolve_scope_dir <dir>: validates <dir> exists, then prints its absolute
# path — resolved now, once, so 06_set_globals.sh (running later, as its own
# process, possibly with a different cwd) gets an unambiguous path
# regardless of where it happens to be invoked from. Shared by both the
# --local=DIR flag path here and the interactive local-scope prompt below.
#######################################
# Validate <dir> exists and print its resolved absolute path.
# Globals:
#   None
# Arguments:
#   $1: dir — directory path to validate
# Outputs:
#   Writes the absolute, resolved directory path to STDOUT. On failure,
#   writes an error message to STDERR (via die()).
# Returns:
#   Does not return on failure — exits (via die()) with status 1.
#######################################
resolve_scope_dir() {
  [ -d "$1" ] || die "Directory not found: $1"
  ( cd "$1" && pwd )
}

if [ "$SCOPE" = "local" ]; then
  SCOPE_DIR="$(resolve_scope_dir "$SCOPE_DIR")"
fi

# scope_line: the "# scope: ..." line written as the first line of the
# output file — a comment, so each_tool's plugin/version parsing (which
# skips lines starting with '#') never has to know this exists.
#######################################
# Print the "# scope: ..." comment line for the selection file.
# Globals:
#   SCOPE
#   SCOPE_DIR
# Arguments:
#   None
# Outputs:
#   Writes "# scope: local <dir>" or "# scope: global" to STDOUT.
# Returns:
#   None
#######################################
scope_line() {
  if [ "$SCOPE" = "local" ]; then
    printf '# scope: local %s\n' "$SCOPE_DIR"
  else
    printf '# scope: global\n'
  fi
}

# write_with_scope <source-file> <dest-file>: prepends the scope line
# ahead of <source-file>'s content into <dest-file>.
#######################################
# Write <source-file>'s content into <dest-file>, prefixed by the scope line.
# Globals:
#   None
# Arguments:
#   $1: source file to read
#   $2: dest file to write
# Outputs:
#   None to STDOUT. Writes the scope line followed by <source-file>'s
#   content to <dest-file>.
# Returns:
#   None
#######################################
write_with_scope() {
  { scope_line; cat "$1"; } > "$2"
}

INTERACTIVE=true
{ true < /dev/tty; } 2>/dev/null || INTERACTIVE=false  # ---- 1

# tty_out/tty_prompt: write straight to the terminal device, bypassing this
# script's own stdout. That keeps stdout free to carry only the final
# result (the selection file path) back to whoever called this script via
# `$(...)`, even while stdin is something else entirely (a curl pipe).
#######################################
# Print a line straight to the controlling terminal.
# Globals:
#   None
# Arguments:
#   $*: message to print
# Outputs:
#   Writes <msg> to /dev/tty (not STDOUT).
# Returns:
#   None
#######################################
tty_out() { printf '%s\n' "$*" > /dev/tty; }  # ---- 2
#######################################
# Print a prompt straight to the controlling terminal, no trailing newline.
# Globals:
#   None
# Arguments:
#   $*: prompt text to print
# Outputs:
#   Writes <text> to /dev/tty (not STDOUT), with no trailing newline.
# Returns:
#   None
#######################################
# No trailing newline: prompt stays on the input line.
tty_prompt() { printf '%s' "$*" > /dev/tty; }

# ANSI escape building blocks for lt_arrow_menu below, and the raw-mode
# safety net: _LT_RAW_STTY holds the terminal's pre-raw-mode settings
# whenever a menu is actually mid-read, so the EXIT trap (registered after
# OUT_FILE below) can restore it even if a signal interrupts mid-keypress -
# without this, Ctrl-C during a menu would leave the terminal stuck in raw/
# no-echo mode (typing invisible, no line editing) for the rest of the
# session. `printf '\033[...'` (not `tput`) - this repo has no other tput
# dependency and printf's escapes are simpler to reason about here.
_LT_ESC="$(printf '\033')"
_LT_CYAN="$(printf '\033[36m')"
_LT_GREEN="$(printf '\033[32m')"
_LT_DIM="$(printf '\033[2m')"
_LT_BOLD="$(printf '\033[1m')"
_LT_RESET="$(printf '\033[0m')"
_LT_RAW_STTY=""
# _LT_RAW_STTY_FILE (TASK-166): _LT_RAW_STTY alone can't reach the EXIT trap
# below when lt_arrow_menu() runs inside a `$(...)` command substitution -
# every call site does exactly that to capture its return value, and POSIX
# forks a subshell for command substitution, so the assignment lt_arrow_menu
# makes when entering raw mode never propagates back to this process. A
# Ctrl-C during any menu left the terminal raw/no-echo forever as a result.
# Persist the pre-raw-mode stty settings to a $$-scoped file instead - same
# pattern as LT_VERSION_LIST_UNREACHABLE_FILE below, which crosses the exact
# same subshell boundary for the same reason.
_LT_RAW_STTY_FILE="${TMPDIR:-/tmp}/langtoolchain-raw-stty.$$"
#######################################
# Restore the terminal's pre-raw-mode stty settings, if any were saved.
# Globals:
#   _LT_RAW_STTY
# Arguments:
#   None
# Outputs:
#   None
# Returns:
#   Always 0 (see prose above — this runs from the EXIT trap and must never
#   override the script's actual exit status).
#######################################
lt_restore_raw_stty() {  # ---- 3
  if [ -n "$_LT_RAW_STTY" ]; then
    stty "$_LT_RAW_STTY" < /dev/tty 2>/dev/null || true
  elif [ -f "$_LT_RAW_STTY_FILE" ]; then
    # The common case in practice (TASK-166): _LT_RAW_STTY is always empty
    # here because it was only ever set inside lt_arrow_menu()'s command-
    # substitution subshell, never in this process - the file is what
    # actually crossed that boundary.
    stty "$(cat "$_LT_RAW_STTY_FILE")" < /dev/tty 2>/dev/null || true
  fi
  rm -f "$_LT_RAW_STTY_FILE"
}

# lt_arrow_menu <question> <default-index 1-based> <option...> (m-10/
# TASK-106 v2): a real arrow-key-navigable menu, drawn and read straight
# against /dev/tty — Up/Down moves the highlighted option, Enter confirms,
# a bare digit jumps straight to that option. Redraws the whole block in
# place (cursor-up + reprint) on every keypress, clack-prompts-style, then
# collapses it to a single "✔ <question> <chosen>" summary line once
# confirmed. Prints the chosen option's 1-based index to stdout.
#
# Reads one raw keypress at a time via `stty -icanon -echo` (put the tty in
# non-canonical mode) + `dd bs=1 count=1` (read exactly one byte) — NOT
# bash's `read -n1`, which POSIX sh has no equivalent of and dash flatly
# rejects ("Illegal option -n"). `stty`/`dd` are ordinary external commands
# with no such gap, so this works identically under dash — verified against
# a real dash process over an actual pty (not just bash) before landing.
# Escape sequences for arrow keys are 3 bytes (ESC, `[`, `A`/`B`); a lone
# byte that isn't ESC is either Enter (empty read) or a digit shortcut.
#
# lt_draw_arrow_menu <question> <option...>: prints one frame of the menu
# lt_arrow_menu below draws/redraws. Reads $selected as a shell dynamic-
# scope variable rather than taking it as a parameter — every caller is
# lt_arrow_menu itself, which always has `selected` set as a local right
# before calling this, and POSIX sh functions see their caller's locals
# (there's no lexical closure to fake otherwise). Split out to a top-level
# function instead of nested inside lt_arrow_menu purely so it's defined
# once, not redefined on every single lt_arrow_menu call.
#######################################
# Print one frame of the arrow-key menu, highlighting the selected option.
# Globals:
#   _LT_CYAN, _LT_BOLD, _LT_DIM, _LT_RESET (read)
#   selected (read — not a true global; a caller-set local visible here via
#     POSIX dynamic scoping, see prose above)
# Arguments:
#   $1: question text
#   $2..: option labels
# Outputs:
#   Writes the question line and each option line (highlighted if selected)
#   to /dev/tty.
# Returns:
#   None
#######################################
lt_draw_arrow_menu() {
  local i opt
  tty_out "${_LT_CYAN}?${_LT_RESET} $1"
  shift
  i=1
  for opt in "$@"; do
    if [ "$i" -eq "$selected" ]; then
      tty_out "  ${_LT_CYAN}>${_LT_RESET} ${_LT_BOLD}$opt${_LT_RESET}"
    else
      tty_out "    ${_LT_DIM}$opt${_LT_RESET}"
    fi
    i=$((i + 1))
  done
}

# lt_read_menu_key <option-count> (m-8): reads exactly one raw keypress
# from /dev/tty (caller must already have put the tty in raw mode - this
# just does the read) and classifies it: UP/DOWN for an arrow escape
# sequence, ENTER for a bare Enter, a digit string for a valid 1..n
# shortcut, or OTHER for anything else (caller ignores it and reads again).
# Split out of lt_arrow_menu (m-8, extracted 2026 refactor pass) so "what
# does this keypress mean" has its own name, separate from "what do I do
# about it" (still lt_arrow_menu's job) and "how do I redraw" (already its
# own lt_draw_arrow_menu).
#######################################
# Read and classify exactly one raw keypress from /dev/tty.
# Globals:
#   _LT_ESC
# Arguments:
#   $1: n — valid option count, for classifying digit shortcuts
# Outputs:
#   Writes UP, DOWN, ENTER, a digit string (1..n), or OTHER to STDOUT.
# Returns:
#   None
#######################################
lt_read_menu_key() {
  local n="$1" key1 key2 key3
  key1="$(dd if=/dev/tty bs=1 count=1 2>/dev/null)"
  if [ "$key1" = "$_LT_ESC" ]; then
    key2="$(dd if=/dev/tty bs=1 count=1 2>/dev/null)"
    key3="$(dd if=/dev/tty bs=1 count=1 2>/dev/null)"
    case "$key2$key3" in
      '[A') echo UP ;;
      '[B') echo DOWN ;;
      *) echo OTHER ;;
    esac
  elif [ -z "$key1" ]; then
    echo ENTER
  else
    case "$key1" in
      [1-9]) if [ "$key1" -le "$n" ]; then echo "$key1"; else echo OTHER; fi ;;
      *) echo OTHER ;;
    esac
  fi
}

# lt_collapse_menu <question> <chosen-label> <option-count> (m-8): clears
# the question+options block lt_draw_arrow_menu drew (option-count + 1
# lines) and replaces it with a single confirmed "✔ <question> <chosen>"
# summary line. Split out of lt_arrow_menu for the same reason as
# lt_read_menu_key above - "how do I finalize" is a distinct concern from
# "how do I read input" and "how do I redraw".
#######################################
# Clear the drawn menu block and print a single confirmed summary line.
# Globals:
#   _LT_ESC, _LT_GREEN, _LT_DIM, _LT_RESET (read)
# Arguments:
#   $1: question text
#   $2: chosen — the chosen option's label
#   $3: n — option count (how many lines to clear)
# Outputs:
#   Writes cursor-movement/clear escape sequences, then "✔ <question>
#   <chosen>", to /dev/tty.
# Returns:
#   None
#######################################
lt_collapse_menu() {
  local question="$1" chosen="$2" n="$3" j=0
  printf '%s[%dA' "$_LT_ESC" "$((n + 1))" > /dev/tty
  while [ "$j" -le "$n" ]; do
    printf '%s[2K\n' "$_LT_ESC" > /dev/tty
    j=$((j + 1))
  done
  printf '%s[%dA' "$_LT_ESC" "$((n + 1))" > /dev/tty
  tty_out "${_LT_GREEN}✔${_LT_RESET} $question ${_LT_DIM}$chosen${_LT_RESET}"
}

# Falls back to the plain always-worked numbered prompt if raw mode isn't
# available at all (`stty -g` failing to read the tty's own attributes —
# some unusual terminal) - still fully interactive, just no arrow keys.
#######################################
# Run an arrow-key (or numbered-prompt fallback) menu and return the choice.
# Globals:
#   _LT_ESC (read)
#   _LT_RAW_STTY (written)
# Arguments:
#   $1: question text
#   $2: default 1-based selected index
#   $3..: option labels
# Outputs:
#   Draws/redraws the menu and the final collapsed summary line to
#   /dev/tty. Writes the chosen option's 1-based index to STDOUT.
# Returns:
#   None
#######################################
lt_arrow_menu() {
  local question="$1" selected="$2" n old_stty action i opt chosen
  shift 2
  n=$#

  old_stty="$(stty -g < /dev/tty 2>/dev/null)" || {
    tty_out "$question"
    i=1
    for opt in "$@"; do
      if [ "$i" -eq "$selected" ]; then
        tty_out "  $i) $opt (default)"
      else
        tty_out "  $i) $opt"
      fi
      i=$((i + 1))
    done
    tty_prompt "  > "
    read -r action < /dev/tty || action=""
    lt_valid_menu_choice "$action" "$n" && selected="$action"
    printf '%s\n' "$selected"
    return
  }

  lt_draw_arrow_menu "$question" "$@"
  # Tracked globally so the safety-net EXIT trap (see below) can restore
  # the terminal even if this function never reaches its own restore below
  # - a signal arriving mid-read would otherwise leave the tty stuck in
  # raw/no-echo mode (invisible typing) for the rest of the session.
  _LT_RAW_STTY="$old_stty"
  # TASK-166: also persist to the $$-scoped file - this assignment above
  # only lives in this command-substitution subshell (see _LT_RAW_STTY_FILE's
  # own comment), so the parent's EXIT trap needs the file to recover it.
  printf '%s\n' "$old_stty" > "$_LT_RAW_STTY_FILE"
  stty -icanon -echo min 1 time 0 < /dev/tty  # ---- 4

  while :; do
    action="$(lt_read_menu_key "$n")"
    case "$action" in
      UP)
        if [ "$selected" -gt 1 ]; then
          selected=$((selected - 1))
        else
          selected=$n
        fi
        ;;
      DOWN)
        if [ "$selected" -lt "$n" ]; then
          selected=$((selected + 1))
        else
          selected=1
        fi
        ;;
      ENTER)
        stty "$old_stty" < /dev/tty
        _LT_RAW_STTY=""
        rm -f "$_LT_RAW_STTY_FILE"
        break
        ;;
      [1-9])
        selected="$action"
        stty "$old_stty" < /dev/tty
        _LT_RAW_STTY=""
        rm -f "$_LT_RAW_STTY_FILE"
        break
        ;;
    esac
    printf '%s[%dA' "$_LT_ESC" "$((n + 1))" > /dev/tty
    lt_draw_arrow_menu "$question" "$@"
  done

  i=1
  chosen=""
  for opt in "$@"; do
    [ "$i" -eq "$selected" ] && chosen="$opt"
    i=$((i + 1))
  done
  lt_collapse_menu "$question" "$chosen" "$n"

  printf '%s\n' "$selected"
}

# ask_yes_no <label> (m-10/TASK-106): arrow-key Yes/No menu. Returns success
# for yes, failure for no.
#######################################
# Ask a Yes/No question via the arrow-key menu.
# Globals:
#   None
# Arguments:
#   $1: label — the question text
# Outputs:
#   Draws the menu to /dev/tty (via lt_arrow_menu); nothing to this
#   function's own STDOUT.
# Returns:
#   0 if the user chose "Yes"; 1 if "No".
#######################################
ask_yes_no() {
  [ "$(lt_arrow_menu "$1" 1 "Yes" "No")" = "1" ]
}

# ask_version <plugin> <default> (m-15/TASK-129.1, decision-17): arrow-key
# menu over the plugin's actual installable version list. Replaces m-10/
# TASK-106's default-vs-free-text-input menu entirely - that comment used
# to explain why a live version browser wasn't reliable from phase 0 (asdf/
# the plugin not guaranteed to exist yet); decision-15 already established
# every source this repo fetches from (language-official APIs/indexes) is
# reachable from phase 0 without asdf at all, which is exactly what makes
# a real list-based menu possible here now.
#
# lt_resolve_version_list() (fresh cache -> live fetch -> failure, with a
# session-wide circuit breaker so one offline plugin doesn't make every
# later one pay its own full LT_VERSION_FETCH_TIMEOUT) and
# lt_version_menu_options() (caps/dedupes the fetched list against
# <default> into the menu's option labels) both live in lib.sh, not here -
# unlike this function, neither touches /dev/tty, so lib.sh's Include-based
# shellspec pattern (see spec/lib_spec.sh) can unit-test them directly; no
# other scripts/install/*.sh script is tested that way (they all run with
# top-level side effects, so specs only ever exec them as a subprocess -
# see spec/select_spec.sh's own comment on why the interactive parts of
# this exact script aren't covered).
#
# <default> is the same fully-resolved value callers already had before
# this task (lt_resolve_default_version() in lib.sh, unchanged) - it's
# always shown as the first, highlighted option, never re-derived from the
# list fetched here (see decision-17: merging that into a single fetch was
# considered and rejected, since nodejs's default is the "lts" alias,
# which never appears as a member of its own version list).
#
# If the list can't be resolved at all (offline, cache miss + live fetch
# failure, unmapped plugin), <default> is still the only option ever
# offered - decision-17's replacement for the old free-text path is a
# single-option confirm through this exact same widget, not a separate
# manual-entry prompt. Installation is never blocked by a list-fetch
# failure either way.
#######################################
# Ask for a version via the real-version-list arrow-key menu.
# Globals:
#   None
# Arguments:
#   $1: plugin — asdf plugin name (used to fetch the version list)
#   $2: default — the already-resolved default version string to offer
# Outputs:
#   Draws the menu to /dev/tty (via lt_arrow_menu). Writes the chosen
#   version string to STDOUT.
# Returns:
#   None
#######################################
# lt_version_walkthrough <default> (TASK-168): reads option labels one per
# line on stdin (lt_version_menu_options()'s output - same list ask_version
# always builds) and walks through them in order against /dev/tty: bare
# Enter picks the current candidate, anything else + Enter moves to the
# next one. This is ask_version()'s no-raw-mode counterpart to
# lt_arrow_menu() - no number or version string is ever typed, only Enter
# vs. not-Enter, so it needs no lt_valid_menu_choice()-style validation.
# Exhausting every candidate without an Enter (the user skipped all of
# them) falls back to <default>, same "installation is never blocked"
# guarantee decision-17 already established for the arrow-menu's own
# failure path.
#######################################
# Walk through version candidates one at a time; bare Enter selects.
# Globals:
#   None
# Arguments:
#   $1: default — the already-resolved default version string
# Outputs:
#   Draws each "<label> 사용?" prompt to /dev/tty. Writes the chosen
#   version string to STDOUT.
# Returns:
#   None
#######################################
lt_version_walkthrough() {
  local default="$1" label i=1 reply
  while IFS= read -r label; do
    tty_prompt "  ${label} 사용? [Enter=예, 다른 키+Enter=다음] > "
    read -r reply < /dev/tty || reply=""
    if [ -z "$reply" ]; then
      # Option 1 always carries the "(default)" suffix cosmetically added
      # by lt_version_menu_options() - print the bare $default instead of
      # that decorated label, same convention as the arrow-menu path below.
      if [ "$i" -eq 1 ]; then
        printf '%s\n' "$default"
      else
        printf '%s\n' "$label"
      fi
      return
    fi
    i=$((i + 1))
  done
  printf '%s\n' "$default"
}

ask_version() {  # ---- 5
  local plugin="$1" default="$2" list_tmp options_tmp opt chosen i
  list_tmp="$(mktemp)"
  if ! lt_resolve_version_list "$plugin" > "$list_tmp"; then
    tty_out "  (couldn't fetch $plugin's version list - offering $default only)"
  fi

  options_tmp="$(mktemp)"
  lt_version_menu_options "$default" < "$list_tmp" > "$options_tmp"
  rm -f "$list_tmp"

  # TASK-168: probe raw-mode capability ourselves, ahead of lt_arrow_menu -
  # when it's not available, skip that widget entirely (rather than letting
  # it degrade into its own generic numbered-prompt fallback, which is
  # shared with ask_yes_no()/the scope prompt and still requires typing a
  # digit) and walk the candidates one at a time instead, never typing a
  # number or version string.
  if stty -g < /dev/tty > /dev/null 2>&1; then
    # Load the option labels into this function's own positional params
    # (fd redirection, not a pipe, so this loop runs in the current shell -
    # same reasoning as the EACH_TOOL_TMP/fd-3 loop further below).
    set --
    while IFS= read -r opt; do
      set -- "$@" "$opt"
    done < "$options_tmp"
    rm -f "$options_tmp"

    chosen="$(lt_arrow_menu "Version:" 1 "$@")"
    i=1
    for opt in "$@"; do
      if [ "$i" -eq "$chosen" ]; then
        # Option 1 always carries the "(default)" suffix cosmetically added
        # by lt_version_menu_options() above - print the bare $default
        # instead of that decorated label.
        if [ "$i" -eq 1 ]; then
          printf '%s\n' "$default"
        else
          printf '%s\n' "$opt"
        fi
        break
      fi
      i=$((i + 1))
    done
  else
    tty_out "  Version candidates:"
    lt_render_version_table < "$options_tmp" > /dev/tty
    lt_version_walkthrough "$default" < "$options_tmp"
    rm -f "$options_tmp"
  fi
}

# Create the file the selection will be written to. `-t` gives it a
# predictable prefix under the system temp dir (e.g. /tmp on Linux,
# $TMPDIR on macOS) with a random unique suffix.
OUT_FILE="$(mktemp -t langtoolchain-selection)"
readonly OUT_FILE
SUCCESS=false  # ---- 6
trap 'lt_restore_raw_stty; $SUCCESS || rm -f "$OUT_FILE"; \
  rm -f "$LT_VERSION_LIST_UNREACHABLE_FILE"' EXIT  # ---- 7

if ! $INTERACTIVE || $SELECT_ALL; then  # ---- 8
  if ! $INTERACTIVE && ! $SELECT_ALL; then
    echo "No controlling terminal detected - installing every language" \
      "in $DEFAULT_CONFIG (same as --all)." >&2
  fi
  write_with_scope "$DEFAULT_CONFIG" "$OUT_FILE"
  SUCCESS=true
  echo "$OUT_FILE"   # the one line of "real" stdout output
  exit 0
fi

# Interactive path: start the selection file empty and build it up below.
: > "$OUT_FILE"

tty_out ""
tty_out "== Select languages to install (Enter = yes) =="

# fd 3, not stdin — see scripts/install/02_install_plugins.sh for why
# (the /dev/tty reads below are already redirected per-command so they're
# safe either way, but fd 3 keeps every loop in this codebase consistent).
# `each_tool` prints "plugin version" pairs for every language in the
# default config; POSIX sh has no process substitution (`<(...)` is a
# bash/ksh/zsh extension), so this writes each_tool's output to a temp
# file first and reads that on fd 3 instead of the loop's own stdin (fd 0).
EACH_TOOL_TMP="$(mktemp)"
readonly EACH_TOOL_TMP
each_tool "$DEFAULT_CONFIG" > "$EACH_TOOL_TMP"

# Companion plugins (m-7/TASK-100, e.g. pnpm for nodejs, gradle for java —
# see lt_companion_for_plugin() in lib.sh) don't get their own top-level
# "Install X?" question here: asked alone, out of context, "Install pnpm
# (pnpm)? [Y/n]" gives no hint it's tied to nodejs. Instead they're offered
# as a follow-up right after their parent is accepted, below. Precomputed
# once here (plain stdin, not fd 3 - this small loop doesn't touch
# /dev/tty) so the main loop can skip them on sight.
ALL_COMPANIONS=""
while read -r each_plugin _each_version; do
  companion="$(lt_companion_for_plugin "$each_plugin")"
  [ -n "$companion" ] && ALL_COMPANIONS="$ALL_COMPANIONS $companion"
done < "$EACH_TOOL_TMP"

# Sequential prefetch (TASK-169, decision-22): warm LT_VERSION_LIST_CACHE_
# FILE for every plugin - languages and their companions alike - before
# any "Install X?" question is asked, instead of the original lazy-at-
# selection-time-only approach (decision-16/m-12's TASK-119.2). Reverses
# that stance deliberately (see decision-22): a companion asked later in
# the walk used to inherit whatever timeout/rate-limit failure its parent
# (or an earlier plugin) already tripped the session-wide circuit breaker
# with (decision-17), invisibly, deep in the interactive flow. Fetching
# everything up front doesn't change that a single failure still poisons
# the rest of the run - it only moves the moment that failure becomes
# visible to before the first question, instead of appearing as a
# mysteriously empty companion menu partway through. Failures are silent
# here on purpose: ask_version() already prints its own per-plugin
# "couldn't fetch" notice if a list didn't end up warm by the time it's
# actually needed - this loop's job is only to populate the cache early.
tty_out "  버전 정보 가져오는 중..."
while read -r each_plugin _each_version; do
  lt_resolve_version_list "$each_plugin" > /dev/null 2>&1
done < "$EACH_TOOL_TMP"
for each_plugin in $ALL_COMPANIONS; do
  lt_resolve_version_list "$each_plugin" > /dev/null 2>&1
done

#######################################
# Remove a plugin's (and its companion's) recorded line from $OUT_FILE.
# Globals:
#   OUT_FILE (read, written)
# Arguments:
#   $1: plugin — asdf plugin name whose line(s) to drop
# Outputs:
#   None
# Returns:
#   None
#######################################
lt_forget_language_lines() {  # ---- 9
  local plugin="$1" forget forget_tmp p v keep sp
  forget="$plugin $(lt_companion_for_plugin "$plugin")"
  forget_tmp="$(mktemp)"
  : > "$forget_tmp"
  while read -r p v; do
    keep=true
    for sp in $forget; do
      [ "$p" = "$sp" ] && keep=false
    done
    $keep && printf '%s %s\n' "$p" "$v" >> "$forget_tmp"
  done < "$OUT_FILE"
  mv "$forget_tmp" "$OUT_FILE"
}

# lt_offer_language <plugin> <default-version> <allow-back> (m-8, TASK-165/
# decision-21): asks whether to install one language, its version, then
# loops through that language's companion tool(s) (if any). Extracted from
# the loop below so the loop itself reads as "for each candidate language,
# offer it" instead of carrying the full per-language interaction inline.
#
# <allow-back> ("true"/"false") controls whether a third "◀ 뒤로" option is
# offered on the language's own yes/no question - only when there is a
# previous language to go back to (decision-21 scopes back-navigation to
# whole languages, not the finer version/companion sub-steps within one).
#######################################
# Offer to install one language (and its companion tool(s), if accepted).
# Globals:
#   OUT_FILE (written)
#   EACH_TOOL_TMP (read)
# Arguments:
#   $1: plugin — asdf plugin name
#   $2: default_version — this plugin's static default version
#   $3: allow_back — "true" to offer a back option, "false" to omit it
# Outputs:
#   Draws prompts to /dev/tty (via tty_out/lt_arrow_menu/ask_version).
#   Appends one "<plugin> <version>" line to $OUT_FILE per accepted
#   language or companion.
# Returns:
#   0 to move forward (whether or not the language was accepted); 1 if the
#   user chose to go back to the previous language instead
#######################################
lt_offer_language() {
  local plugin="$1" default_version="$2" allow_back="$3"
  local cmd version companion choice
  local companion_default companion_version
  # Just for a friendlier prompt line, e.g. "nodejs (node)".
  cmd="$(binary_for_plugin "$plugin")"
  tty_out ""
  if [ "$allow_back" = "true" ]; then
    choice="$(lt_arrow_menu "Install $plugin ($cmd)?" 1 \
      "Yes" "No" "◀ 뒤로 (이전 언어 다시 선택)")"
  else
    choice="$(lt_arrow_menu "Install $plugin ($cmd)?" 1 "Yes" "No")"
  fi
  [ "$choice" = "3" ] && return 1

  if [ "$choice" = "1" ]; then
    # Fetched here, lazily - only for a language the user just said yes to,
    # never eagerly for all of them up front (m-12/TASK-119.2's fetch-timing
    # decision: waiting on this alongside a prompt the user is already
    # answering is imperceptible; fetching for languages they end up
    # declining would just be wasted network calls).
    version="$(ask_version "$plugin" \
      "$(lt_resolve_default_version "$plugin" "$default_version")")"

    # Record this language/version as one line of the selection file.
    printf '%s %s\n' "$plugin" "$version" >> "$OUT_FILE"

    # Offer this language's companion(s), if it has any AND the config file
    # actually carries a default version for it (a config file with no
    # companion line - e.g. this repo's own custom TOOL_VERSIONS_FILE users
    # can pass - has nothing to offer, so silently skip rather than
    # prompting for a version with no default).
    for companion in $(lt_companion_for_plugin "$plugin"); do
      companion_default="$(awk -v p="$companion" \
        '$1 == p { print $2; exit }' "$EACH_TOOL_TMP")"
      [ -n "$companion_default" ] || continue
      if ask_yes_no "  Also install $companion (companion to $plugin)?"; then
        companion_version="$(ask_version "$companion" \
          "$(lt_resolve_default_version "$companion" "$companion_default")")"
        printf '%s %s\n' "$companion" "$companion_version" >> "$OUT_FILE"
      fi
    done
  fi
  return 0
}

#######################################
# Walk the candidate language list, offering each in turn; supports going
# back to the previous language (decision-21).
# Globals:
#   EACH_TOOL_TMP (read), ALL_COMPANIONS (read), OUT_FILE (read/written via
#   lt_offer_language/lt_forget_language_lines)
# Arguments:
#   None
# Outputs:
#   See lt_offer_language.
# Returns:
#   None
#######################################
lt_run_language_loop() {  # ---- 10
  local total i plugin default_version allow_back prev_plugin
  set --
  while read -r plugin default_version; do
    # Companion plugin: handled as a follow-up to its parent, not here.
    case " $ALL_COMPANIONS " in *" $plugin "*) continue ;; esac
    set -- "$@" "$plugin" "$default_version"
  done < "$EACH_TOOL_TMP"
  total=$(($# / 2))

  i=1
  while [ "$i" -le "$total" ]; do
    plugin="$(lt_nth_arg $(((i - 1) * 2 + 1)) "$@")"
    default_version="$(lt_nth_arg $(((i - 1) * 2 + 2)) "$@")"
    if [ "$i" -gt 1 ]; then allow_back=true; else allow_back=false; fi

    if lt_offer_language "$plugin" "$default_version" "$allow_back"; then
      i=$((i + 1))
    else
      # Went back: the language being left behind never got as far as
      # writing to $OUT_FILE (BACK only fires on its own first question),
      # but the previous language it's returning to already did - forget
      # that so it can be answered again without leaving a stale duplicate.
      prev_plugin="$(lt_nth_arg $(((i - 2) * 2 + 1)) "$@")"
      lt_forget_language_lines "$prev_plugin"
      i=$((i - 1))
    fi
  done
}

lt_run_language_loop
rm -f "$EACH_TOOL_TMP"

# `-s` = file exists and is non-empty. If the user answered "n" to every
# single language, there's nothing to install — stop here instead of
# silently proceeding with an empty plan.
if [ ! -s "$OUT_FILE" ]; then
  tty_out ""
  tty_out "No languages selected. Cancelling installation."
  exit 1
fi

# Recap what was selected before asking for final confirmation. Companion
# tools (TASK-171) get extra indentation so the list visually mirrors the
# parent/companion relationship the interactive questions already show
# ("  Also install $companion (companion to $plugin)?") - $ALL_COMPANIONS
# is still the same space-separated companion-plugin-name list built
# earlier for the main selection loop above.
tty_out ""
tty_out "== Install list =="
while read -r plugin version; do
  case " $ALL_COMPANIONS " in
    *" $plugin "*) tty_out "    $plugin  $version" ;;
    *) tty_out "  $plugin  $version" ;;
  esac
done < "$OUT_FILE"
tty_out ""

if [ -z "$SCOPE" ]; then  # ---- 11
  if [ "$(lt_arrow_menu "Pin these versions:" 1 "Globally" \
    "Only in this directory")" = "2" ]; then
    tty_prompt "  Which directory? [default: current directory] > "
    read -r scope_dir_answer < /dev/tty || scope_dir_answer=""
    SCOPE_DIR="$(resolve_scope_dir "${scope_dir_answer:-$(pwd)}")"
    SCOPE="local"
  else
    SCOPE="global"
  fi
fi

if ! $AUTO_YES; then
  tty_out ""
  if ! ask_yes_no "Install?"; then
    tty_out "Cancelled."
    exit 1
  fi
fi

# Prepend the scope line now that it's finally settled (flag or prompt).
SCOPE_TMP="$(mktemp)"
readonly SCOPE_TMP
write_with_scope "$OUT_FILE" "$SCOPE_TMP"
mv "$SCOPE_TMP" "$OUT_FILE"

# The ONLY thing written to real stdout: the path main.sh should read the
# final selection from.
SUCCESS=true
echo "$OUT_FILE"

# ======== 노트 ========
# 1 제어 터미널 탐지
#   설명: `true < /dev/tty`로 /dev/tty를 읽기용으로 열어만 보고 아무것도 하지 않는다. 열기가 실패하면(터미널 없음 — 예: cron, CI, 터미널 없는 곳을 거친 파이프) `||`가 INTERACTIVE=false로 만들고, 그러면 비대화형 경로로 간다. :(특수 내장)가 아니라 true를 쓰는 이유는, POSIX상 특수 내장의 리다이렉션 오류는 비대화형 셸 스크립트를 set -e나 ||와 무관하게 무조건 죽이는 반면 true는 일반 명령이라 리다이렉션 실패가 그냥 0이 아닌 상태값이 되어 ||가 잡을 수 있기 때문이다.
# 2 대화 출력은 stdout이 아니라 /dev/tty로
#   설명: 이 스크립트의 stdout에는 최종 선택 파일 경로 한 줄만 나와야 한다. 메뉴·프롬프트를 tty로 보내야 호출자가 $(...)로 안전하게 받는다.
#   관련: scripts/install/main.sh (SELECTION_FILE)
# 3 raw 모드 복원
#   설명: 방향키 메뉴가 터미널을 raw로 바꾼 채 종료되면 사용자 쉘이 망가진다. EXIT trap이 이 함수를 불러 항상 원래 설정으로 되돌린다. 항상 0으로 끝나야 한다: EXIT trap 안에서 실패하는 명령은 스크립트의 실제 종료 상태를 덮어쓰는데, 바로 뒤의 `$SUCCESS || rm -f "$OUT_FILE"`이 보존하려는 것이 그 상태이기 때문이다. raw 모드에 들어간 적이 없는 흔한 경우는 오류가 아니라 아무 일도 안 하는 no-op이다.
# 4 방향키 메뉴용 raw 모드 진입
#   설명: 한 글자씩 키를 읽기 위해 canonical·echo를 끈다. 진입 전에 stty -g로 원래 상태를 저장해 두며, 어떤 종료 경로에서도 복원돼야 한다.
#   관련: lt_arrow_menu, lt_restore_raw_stty
#   개념: raw 모드
# 5 버전 선택: 목록 메뉴 또는 후보 순회
#   설명: raw 모드가 가능하면 방향키 메뉴를, 아니면 숫자·버전 문자열을 타이핑하지 않는 후보 순회(walkthrough)로 내려간다. 첫 항목은 (default) 장식이 붙어 있어 실제 값으로 되돌려 출력한다.
#   관련: TASK-168, decision-17, decision-22
# 6 성공 경로에서만 선택 파일을 남긴다
#   설명: 선택 파일이 비어 있는지가 아니라 이 플래그로 성공을 판정한다. 범위 입력 오류 등 언어 선택 후 die되는 경로에서 파일이 새는 것을 막는다. 비어 있는지 여부는 믿을 수 없다: 대화형 스코프 프롬프트가 잘못된 --local 디렉터리 등으로 언어 선택이 $OUT_FILE에 이미 쓰인 뒤 die할 수 있어, 비어 있는지만 보면 성공으로 보이고 파일이 샌다. 그래서 정상 종료 경로를 제외한 모든 종료 경로에서 지우며, SUCCESS는 실제 `echo "$OUT_FILE"` 핸드오프 두 곳 직전에서만 true가 된다.
# 7 EXIT trap: 선택 파일과 서킷브레이커 마커 정리
#   설명: 버전 목록 서킷브레이커 마커(m-15)는 $OUT_FILE과 달리 무조건 지운다. 이 프로세스($$ 이름) 전용이라 실행이 성공하든 말든 어느 종료 경로에서도 보존할 것이 없기 때문이다. ask_version()이 한 번도 불리지 않았거나(--all/비대화형) 목록 가져오기 실패가 없었다면 `rm -f`는 no-op이다. trap 본문이 여러 줄이라 이 줄이 trap의 끝이다.
#   관련: decision-17, TASK-129.2, m-15, LT_VERSION_LIST_UNREACHABLE_FILE (scripts/lib.sh)
# 8 비대화형 또는 --all이면 메뉴 없이 기본 설정 사용
#   설명: 비대화형이거나 호출자가 --all로 전부 달라고 했으면 언어 메뉴를 건너뛰고 기본 설정을 그대로 쓴다. 스코프는 --local이 있으면 그대로 따르고, 없으면 물어볼 tty가 없으므로 global이 된다(SCOPE=""일 때 scope_line()이 이미 그렇게 한다). 터미널이 없으면 .tool-versions의 모든 언어를 그대로 설치하며, 플래그 없이 그렇게 된 조용한 폴백(tty 없음, --all 아님)만 안내한다. --all을 직접 준 호출자는 이미 알고 있기 때문이며, 안내가 없으면 플래그 없는 CI 실행이 모든 언어를 설치하고도 아무 표시가 없다(UX 점검 중 발견, m-6). 안내는 tty_out이 아니라 stderr로 보낸다: 이 분기에서는 /dev/tty 자체가 없을 수 있고 stdout은 OUT_FILE 경로 핸드오프 전용이기 때문이다.
#   관련: TASK-95.1, m-6
# 9 뒤로가기: 이전 언어 선택 지우기
#   설명: 선택 파일($OUT_FILE)에서 해당 언어와 그 동반 도구 줄을 걸러 낸다. 사용자가 이미 답한 언어로 뒤로 돌아갔을 때만 쓰이며, lt_offer_language()가 다시 기록할 때 되짚는 이전 답의 낡은 중복 줄이 남지 않게 한다. 뒤로가기는 언어 단위로만 지원한다.
#   관련: decision-21, TASK-165
# 10 언어별 질의 루프(뒤로가기 포함)
#   설명: 동반 도구는 주 언어 질의에 포함시키고 목록에서는 건너뛴다. 거절 코드가 돌아오면 인덱스를 하나 줄여 이전 언어를 다시 묻는다. 언어 목록은 스트림을 제자리에서 읽는 방식(m-8의 원래 `while read <&3` 루프)이 아니라 평평한 위치 인자 목록("plugin1" "ver1" "plugin2" "ver2" ...)으로 만든다: 뒤로가기는 인덱스를 거꾸로 움직여야 하는데 앞으로만 가는 스트림 읽기로는 못 하기 때문이다. 함수 안에서 만들어 `set --`가 이 함수의 "$@"만 건드리고 스크립트 자신의 CLI 인자는 건드리지 않게 한다.
#   관련: decision-21, TASK-165, m-8
# 11 스코프를 아직 모르면 대화형으로 묻는다
#   설명: 이 버전들을 어디에 고정할지 묻되, --local[=DIR]로 이미 정했다면 건너뛴다. 로컬이면 디렉터리를 확인하며, 존재하지 않는 경로는 die한다.

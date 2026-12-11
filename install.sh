#!/usr/bin/env sh
# ---
# title: install
# description: curl로 받아 실행하는 한 줄 설치 진입점으로, 실제 설치기를 내려받아 scripts/install/main.sh에 넘기는 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] 새 Mac 에서 언어 런타임을 깔 때 저장소를 먼저 받아 두지 않아도 한 줄로 시작할 진입점이 필요했다. python3 가 아직 없을 수 있어 sh 로 남긴다(decision-19 · 24
#   · 26).
# [동작] 입력: curl | sh 실행(필요하면 저장소 · 브랜치 지정 환경 변수) → 처리: 실제 설치기를 내려받아 디스크에 두고 scripts/install/main.sh 에 넘김 → 출력:
#   설치 단계 진행 로그와 main.sh 의 종료 코드
# [확인] spec/entrypoints_spec.sh 4개 · main_entrypoints_spec.sh 4개 · repo_override_spec.sh 5개(shellspec, sh ·
#   dash). CI e2e-verify.yml 의 lint 잡이 check-hardcoded-paths.sh 로 훑는다.
# [한계] 내려받기 · 넘기기만 한다(실제 로직은 scripts/install/). 네트워크 · GitHub 가 안 되면 시작하지 못한다.
# langtoolchain — one-line installer
#
#   curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 \
#     https://raw.githubusercontent.com/coralstay/langtoolchain/main/install.sh | sh
#
# This file only gets the real installer onto disk and runs it. The actual
# logic lives in scripts/install/*.sh (one file per responsibility) so it's
# easy to read, test, and modify one phase at a time — see readme.md.
#
# Any flags you pass are forwarded, e.g.:
#   curl -fsSL .../install.sh | sh -s -- --all --yes
set -eu

# Where to fetch a fresh checkout from, when there isn't one on disk already.
# NOTE: kept in sync by hand with uninstall.sh's copy of these same two
# lines. This file runs via `curl | bash` before any repo is on disk, so it
# can't `source` lib.sh for a shared constant (chicken-and-egg: lib.sh lives
# inside the very repo this script's job is to fetch). If you change the
# defaults here, change uninstall.sh too.
#
# Pinned to a specific commit, not a floating branch name (TASK-117.1,
# decision-1). Before this, `--branch main` trusted whatever `main`
# happened to point to at the exact instant curl|sh ran - a force-pushed
# bad commit landing in that window would get executed sight unseen. This
# defends against unintended branch drift, a leaked-but-limited push token,
# and gives every curl|sh run a reproducible, auditable exact commit (see
# docs/download-integrity-techniques.md #8 and decision-1 for what this
# does and does NOT defend against - a full repo/account takeover can
# rewrite this very constant too, which decision-1 explicitly puts outside
# this script's threat model).
#
# Bump the BRANCH default by hand whenever you want curl|sh to pick up work
# merged to main since the last pin: `git rev-parse origin/main` on a fresh
# checkout, paste the result here (and into uninstall.sh's copy).
#
# LANGTOOLCHAIN_REPO_URL / LANGTOOLCHAIN_BRANCH (TASK-117.6): explicit
# opt-in overrides for testing against a fork or a different ref, without
# touching the trusted default path above - decision-1's scope already
# rules out a self-referential pin defending against a full account
# takeover, so accepting an override here doesn't weaken anything the
# default path actually promised. Only fires the warning below when one of
# these is actually set, so the default (no env vars) path stays silent.
readonly REPO_URL="${LANGTOOLCHAIN_REPO_URL:-https://github.com/coralstay/dev-toolchain.git}"
readonly BRANCH="${LANGTOOLCHAIN_BRANCH:-108188739d7cf493981a1cdb89789612d2790b5a}"  # ---- 1

# $0 is this file's own path when it was executed from an actual file on
# disk — but POSIX sh has no BASH_SOURCE, and unlike bash, $0 is USUALLY
# non-empty even when the script's content was streamed straight into sh's
# stdin (curl | sh sets it to something like "sh", not empty). The `-f`
# check below is what actually does the discrimination: a real on-disk
# invocation gives a $0 that resolves to an existing file, while the
# piped-stdin case gives a bare interpreter name with no such file in the
# current directory. Verified empirically for both cases.
SELF_PATH="$0"
if [ -n "$SELF_PATH" ] && { [ -f "$SELF_PATH" ] || [ -h "$SELF_PATH" ]; }; then  # ---- 2
  while [ -h "$SELF_PATH" ]; do
    _LINK_DIR="$(cd -P "$(dirname "$SELF_PATH")" && pwd)"
    SELF_PATH="$(readlink "$SELF_PATH")"
    case "$SELF_PATH" in
      /*) ;;
      *) SELF_PATH="$_LINK_DIR/$SELF_PATH" ;;
    esac
  done
  SELF_DIR="$(cd -P "$(dirname "$SELF_PATH")" && pwd)"
  readonly SELF_DIR
fi
readonly SELF_PATH

if [ -n "${SELF_DIR:-}" ] && [ -d "$SELF_DIR/scripts/install" ]; then
  # Subcommands for Global/Local .tool-versions & Open-Source (@oss) management
  case "${1:-}" in
    status|--status|current|--current|project|--project|sync|--sync|help|--help|-h)
      exec sh "$SELF_DIR/scripts/oss_sync.sh" "$@"
      ;;
    workspace|--workspace)
      # Repo layout + symlink manifests (workspace/*.tsv, TASK-176)
      shift
      exec python3 "$SELF_DIR/scripts/workspace.py" "$@"
      ;;
    runtime|--runtime)
      # Multi-repo runtime matrix, inspect, check, and comment-preserving patcher
      shift
      exec python3 "$SELF_DIR/scripts/runtime" "$@"
      ;;
  esac
  # Running from an existing local clone — use it as-is, no network needed.
  # `exec` replaces this process instead of spawning a child, so there's no
  # extra shell left dangling once the real installer takes over.
  exec sh "$SELF_DIR/scripts/install/main.sh" "$@"  # ---- 3
fi

# Running via `curl | bash` — there is no local checkout, so fetch one.
command -v git >/dev/null 2>&1 || {
  printf '%s%s\n' "ERROR: git is required for the one-line installer (macOS " \
    "ships it with Xcode Command Line Tools)." >&2
  exit 1
}

# Only reachable once we're actually about to fetch over the network, so
# this never fires on the local-clone shortcut above (which doesn't use
# REPO_URL/BRANCH at all).
if [ -n "${LANGTOOLCHAIN_REPO_URL:-}" ] ||
   [ -n "${LANGTOOLCHAIN_BRANCH:-}" ]; then
  printf '%s%s%s%s\n' "WARNING: LANGTOOLCHAIN_REPO_URL/LANGTOOLCHAIN_BRANCH " \
    "override detected (REPO_URL=$REPO_URL, BRANCH=$BRANCH) — this source " \
    "has not been reviewed or pinned by this tool. Only use this to test " \
    "your own fork/branch." >&2
fi

# A scratch directory for the throwaway clone.
WORKDIR="$(mktemp -d)"
readonly WORKDIR
# Clean it up no matter how this script exits (success, error, Ctrl-C).
#
# Deliberately NOT `exec`d below: exec replaces this process image outright
# (execve), which skips the shell's own exit sequence entirely — so a trap
# registered here would never fire on the common (successful) path, only
# on an early failure before we ever get there. Confirmed empirically.
# Plain invocation + explicit exit lets this trap actually run every time.
trap 'rm -rf "$WORKDIR"' EXIT  # ---- 4

# CLONE_FETCH_TIMEOUT (TASK-145.3): wall-clock timeout, in seconds, for the
# `git fetch` inside clone_pinned() below. Same DNS/TCP/TLS-handshake-
# blackhole exposure lt_run_with_timeout() (scripts/lib.sh, TASK-138.1)
# exists to close — `git fetch` alone has no wall-clock cap, only a
# connect-then-stall guard (which never engages if the connection
# blackholes before any byte moves, decision-10) — but this file can't
# `source` lib.sh (see the note above: no repo on disk yet, chicken-and-
# egg) and can't rely on `timeout(1)`/`gtimeout(1)` either (decision-10:
# neither ships pre-Homebrew, and this file runs at the very first entry
# point, before Homebrew is guaranteed to exist). So this is a small
# inline duplicate of lt_run_with_timeout()'s wall-clock-kill idea instead
# of a shared call — same reasoning as REPO_URL/BRANCH/clone_pinned()
# itself already being duplicated rather than shared with uninstall.sh.
# Deliberately simpler than lt_run_with_timeout() though: no stdout/stderr
# tempfile capture, since every caller here already discards
# clone_pinned()'s output wholesale (`>/dev/null 2>&1` in the retry loop
# below) rather than needing it back as a string.
readonly CLONE_FETCH_TIMEOUT="${LANGTOOLCHAIN_CLONE_TIMEOUT:-30}"  # ---- 5

# clone_fetch_with_timeout <ref>: runs the actual network step of
# clone_pinned() below (`git fetch`) under CLONE_FETCH_TIMEOUT, killing it
# if it hasn't finished in time. `kill -0` only tests whether the
# background job is still alive — a fetch that finishes before the
# watchdog wakes never gets signaled at all.
#######################################
# Run `git fetch --depth 1 origin <ref>` under a hard wall-clock timeout.
# Globals:
#   CLONE_FETCH_TIMEOUT
# Arguments:
#   $1: ref — commit SHA, tag, or branch name to fetch
# Outputs:
#   git's own (-q-quieted) output, same as any other step in clone_pinned().
# Returns:
#   124 if the fetch was killed for exceeding CLONE_FETCH_TIMEOUT;
#   otherwise git fetch's own exit status.
#######################################
clone_fetch_with_timeout() {
  local ref="$1" fetch_pid watchdog_pid status timeout_marker
  timeout_marker="$(mktemp -u)"
  git fetch -q --depth 1 origin "$ref" &
  fetch_pid=$!
  (
    sleep "$CLONE_FETCH_TIMEOUT"
    if kill -0 "$fetch_pid" 2>/dev/null; then
      : > "$timeout_marker"
      kill -TERM "$fetch_pid" 2>/dev/null
    fi
  ) &
  watchdog_pid=$!
  status=0
  wait "$fetch_pid" || status=$?
  kill "$watchdog_pid" 2>/dev/null
  wait "$watchdog_pid" 2>/dev/null
  if [ -f "$timeout_marker" ]; then
    rm -f "$timeout_marker"
    return 124
  fi
  rm -f "$timeout_marker"
  return "$status"
}

# clone_pinned <ref>: fetches exactly <ref> (a commit SHA, a tag, or a
# branch name all work the same way here) into $WORKDIR/langtoolchain -
# pinned to that ref regardless of what a same-named branch is doing right
# now. `git clone --branch` only reliably resolves refs GitHub advertises
# (branches/tags); it does not reliably accept an arbitrary commit SHA. The
# `init` + `remote add` + `fetch <ref>` + `checkout FETCH_HEAD` idiom below
# works uniformly for all three ref kinds against GitHub (which enables
# fetch-by-SHA for public repos) - verified by hand against a local bare
# repo for all three cases before adopting this (TASK-117.1).
#######################################
# Clone exactly <ref> (SHA/tag/branch) into $WORKDIR/langtoolchain.
# Globals:
#   WORKDIR
#   REPO_URL
# Arguments:
#   $1: ref — commit SHA, tag, or branch name to fetch and check out
# Outputs:
#   None of its own — git's own (-q-quieted) output passes through unless
#   the caller redirects it (the retry loop below sends it to /dev/null).
# Returns:
#   0 if every git step succeeds; non-zero (the subshell's status) if any
#   step in the init/remote/fetch/checkout chain fails (including 124 if
#   the fetch step specifically timed out).
#######################################
clone_pinned() {
  rm -rf "$WORKDIR/langtoolchain"
  mkdir -p "$WORKDIR/langtoolchain"
  (
    cd "$WORKDIR/langtoolchain" &&
    git init -q &&
    git remote add origin "$REPO_URL" &&
    clone_fetch_with_timeout "$1" &&
    git checkout -q FETCH_HEAD  # ---- 6
  )
}

# --depth 1: only the latest commit, not the full history — this clone is
# thrown away right after, so there's no reason to download more than
# necessary.
#
# Retries a transient clone failure (network blip) a few times before
# giving up entirely (TASK-88). lib.sh's retry() isn't available here — see
# the note above on why this file can't source it — so this is a small
# inline equivalent, same idea as REPO_URL/BRANCH already being duplicated
# rather than shared.
CLONE_ATTEMPT=1
until clone_pinned "$BRANCH" >/dev/null 2>&1; do  # ---- 7
  if [ "$CLONE_ATTEMPT" -ge 3 ]; then
    printf '%s\n' "ERROR: git clone failed after $CLONE_ATTEMPT attempts." >&2
    exit 1
  fi
  printf '%s\n' "git clone failed (attempt $CLONE_ATTEMPT/3) — retrying..." >&2
  # No explicit rm -rf here — clone_pinned() removes $WORKDIR/langtoolchain
  # itself at the start of every attempt, including the next one this loop
  # triggers.
  sleep $((CLONE_ATTEMPT * 5))
  CLONE_ATTEMPT=$((CLONE_ATTEMPT + 1))
done
sh "$WORKDIR/langtoolchain/scripts/install/main.sh" "$@"  # ---- 8
exit $?

# ======== 노트 ========
# 1 실행할 커밋 SHA를 상수로 고정
#   설명: curl|sh가 부동 브랜치(main)가 아니라 특정 커밋을 실행하도록 BRANCH 기본값을 SHA로 못 박는다. 브랜치 드리프트·강제 푸시된 나쁜 커밋을 막고, 매 실행이 재현·감사 가능하다. 갱신은 사람이 직접 한다(origin/main의 SHA를 붙여 넣기). install.sh와 uninstall.sh의 값이 같아야 한다.
#   관련: decision-1, TASK-117.1, docs/download-integrity-techniques.md, uninstall.sh
#   개념: 핀(pin), 재현성
# 2 로컬 클론 실행과 curl|sh 실행 판별
#   설명: POSIX sh에는 BASH_SOURCE가 없고 curl|sh에서도 $0이 비지 않는다. $0이 실제 존재하는 파일인지(-f/-h)로 구분한다. 심볼릭 링크는 끝까지 따라가 SELF_DIR을 구한다.
#   관련: scripts/install/main.sh
# 3 로컬 클론이면 네트워크 없이 바로 위임
#   설명: 이미 디스크에 저장소가 있으면 그것을 그대로 쓴다. exec로 프로세스를 대체해 남는 셸이 없다.
# 4 임시 디렉터리 정리 trap
#   설명: 성공·오류·Ctrl-C 어느 경로로 끝나도 임시 clone을 지운다. 그래서 아래 마지막 호출은 exec가 아니라 일반 호출이어야 한다(exec는 셸 종료 절차를 건너뛰어 trap이 실행되지 않는다).
# 5 git fetch 벽시계 타임아웃
#   설명: DNS·TCP·TLS 블랙홀로 git fetch가 무기한 멈추는 것을 막는 상한(초). 저장소가 아직 없어 lib.sh를 source할 수 없고 timeout(1)도 Homebrew 이전엔 없어 인라인으로 구현한다.
#   관련: decision-10, TASK-145.3, scripts/lib.sh (lt_run_with_timeout)
# 6 SHA 고정 가져오기 관용구의 마지막 단계
#   설명: init, remote add, fetch <ref>, checkout FETCH_HEAD 순서는 SHA·태그·브랜치를 똑같이 다룬다. git clone --branch는 임의 SHA를 안정적으로 받지 못한다. 순서가 바뀌면 핀이 깨진다.
#   관련: TASK-117.1
# 7 clone 재시도 루프
#   설명: 일시적 네트워크 오류를 최대 3회 재시도하고 5초 단위로 늘려 쉰다. 출력은 버리고 실패 시에만 안내한다. lib.sh의 retry()를 쓸 수 없어 인라인이다.
#   관련: TASK-88
# 8 exec 없이 호출하는 이유
#   설명: trap EXIT가 실행되도록 exec를 쓰지 않고, 바로 아래 exit $?로 종료 코드를 그대로 전달한다.

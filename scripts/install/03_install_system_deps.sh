#!/usr/bin/env sh
# ---
# title: 03_install_system_deps
# description: Python 확장 빌드에 필요한 Homebrew 시스템 패키지를 설치하는 설치 3단계 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-12'
# ---
# [왜] Python C 확장(ssl · sqlite · zlib 등) 빌드에 필요한 시스템 패키지가 없으면 런타임 설치가 중간에 깨졌다.
# [동작] 입력: 없음 → 처리: lib.sh 의 LT_BUILD_DEPS 를 brew install(멱등) → 출력: 단계 로그와 종료 코드
# [확인] spec/install_system_deps_spec.sh 2개(shellspec, sh · dash).
# [한계] 선택한 언어와 상관없이 항상 깐다(작고 멱등이라 감수). Homebrew 전용이다.
# shellcheck shell=dash
# System-level Homebrew packages needed to compile Python's C extensions
# (ssl, sqlite, zlib, ...). Installed unconditionally since they're small
# and brew install is idempotent regardless of which languages were
# selected in phase 00.
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
# shellcheck disable=SC1091
. "$SCRIPT_DIR/../lib.sh"
# Phase 1 may have installed Homebrew moments ago in a different process —
# make sure `brew` is resolvable in THIS one too.
ensure_brew_on_path

step "Phase 3: Installing system build dependencies (Homebrew)"

# One brew call for all six — brew skips anything already installed, so
# this is safe (and fast) to re-run. retry (TASK-88): worth a couple of
# attempts before giving up on a network blip.
set -f
# shellcheck disable=SC2086
retry 3 5 run brew install $LT_BUILD_DEPS  # ---- 1
set +f
# Reports the whole batch, not just the subset actually newly-installed
# this run (unlike 02_install_plugins.sh) - brew install is idempotent
# per-package but this is one combined call, and splitting it just to get
# a precise per-package "already had this one" distinction isn't worth the
# extra `brew list` round-trips for an audit log entry.
lt_report installed "Homebrew packages: $LT_BUILD_DEPS"

# ======== 노트 ========
# 1 포뮬러 목록은 따옴표 없이 단어 분리
#   설명: $LT_BUILD_DEPS를 의도적으로 따옴표 없이 펼쳐 포뮬러별 인자로 넘긴다. brew install은 멱등이라 다시 실행해도 안전하다.
#   관련: LT_BUILD_DEPS (scripts/lib.sh), TASK-88

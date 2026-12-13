#!/usr/bin/env sh
# ---
# title: check-hardcoded-paths
# description: 공용 헬퍼 대신 경로·환경변수를 하드코딩한 코드를 grep으로 찾아내는 린트 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-12'
# ---
# [왜] lib.sh 헬퍼 대신 .asdf · /opt/homebrew · /usr/local 을 그대로 적은 코드가 실제 버그로 반복됐다
#   (TASK-57·61·65·70·148). 기존 린트는 scripts/oss_sync.sh 를 기본 스캔에서 누락했고(EC-24),
#   is_allowlisted 의 비인용 $list 순회에 set -f 가 없어 리터럴 `*` 글로빙 위험이 있었다(EC-18).
# [동작] 입력: 파일 목록(없으면 진입점 · lib · oss_sync · toolchain · runtime · 단계 스크립트 전부) →
#   처리: set -f 글로빙 차단 하 허용 목록 대조 및 3종 패턴 grep → 출력: 위반 줄 및 종료 코드(0/1)
# [확인] CI e2e-verify.yml lint 잡 및 tests/test_idempotency_and_properties.py · test_advanced_quality.py 로 검증한다.
# [한계] grep 패턴 기반 정적 검사이며 변수로 동적 조립한 경로는 검사하지 않는다.
# shellcheck shell=dash
set -eu

readonly ASDF_LITERAL_ALLOWLIST='
scripts/lib/core.sh:LT_ASDF_DATA_DIR_NAME=
'
readonly HOMEBREW_PREFIX_ALLOWLIST='
scripts/lib/core.sh:arm64) echo "/opt/homebrew"
scripts/lib/core.sh:*)     echo "/usr/local"
'

violations=0

is_allowlisted() {  # ---- 1
  local file="$1" line="$2" list="$3" old_ifs="$IFS"
  local entry="" entry_file="" entry_substr=""
  set -f
  IFS='
'
  for entry in $list; do
    IFS="$old_ifs"
    [ -z "$entry" ] && continue
    entry_file="${entry%%:*}"
    entry_substr="${entry#*:}"
    if [ "$file" = "$entry_file" ]; then
      case "$line" in
        *"$entry_substr"*)
          set +f
          return 0
          ;;
      esac
    fi
  done
  IFS="$old_ifs"
  set +f
  return 1
}

check() {
  local label="$1" pattern="$2" allowlist="$3"
  local file="" lineno="" content="" trimmed=""
  shift 3
  for file in "$@"; do
    [ -f "$file" ] || continue
    while IFS=: read -r lineno content; do
      [ -z "${lineno:-}" ] && continue
      trimmed="${content#"${content%%[! ]*}"}"
      case "$trimmed" in
        \#*) continue ;;  # ---- 2
      esac
      if is_allowlisted "$file" "$content" "$allowlist"; then
        continue
      fi
      printf '%s:%s: %s\n  %s\n' "$file" "$lineno" "$label" "$content" >&2
      violations=$((violations + 1))
    done <<EOF
$(grep -nE "$pattern" "$file" 2>/dev/null || true)
EOF
  done
}

if [ "$#" -eq 0 ]; then  # ---- 3
  set -- install.sh uninstall.sh scripts/lib.sh scripts/oss_sync.sh \
    scripts/workspace.py scripts/tools_audit.py
  for script_file in \
    scripts/lib/*.sh \
    scripts/install/*.sh \
    scripts/uninstall/*.sh \
    scripts/runtime/*.py \
    scripts/toolchain/*.py \
    scripts/toolchain/*/*.py
  do
    [ -f "$script_file" ] && set -- "$@" "$script_file"
  done
fi

# shellcheck disable=SC2016
check '하드코딩된 .asdf 리터럴 — $ASDF_DATA_DIR/lt_asdf_data_dir()/'\
'$LT_ASDF_DATA_DIR_DEFAULT를 대신 사용하세요 (TASK-57/65 재발 패턴)' \
  '(^|[^A-Za-z0-9_/.])\.asdf(/|["'"'"']|$)' \
  "$ASDF_LITERAL_ALLOWLIST" "$@"  # ---- 4

check '하드코딩된 /opt/homebrew 또는 /usr/local — lt_homebrew_prefix()를 대신 사용하세요'\
' (TASK-61/148 재발 패턴, Apple Silicon·Intel Mac 중 한쪽에서 깨짐)' \
  '(/opt/homebrew|/usr/local)' \
  "$HOMEBREW_PREFIX_ALLOWLIST" "$@"

# shellcheck disable=SC2016
check '하드코딩된 $HOME/.asdf 또는 ~/.asdf — ASDF_DATA_DIR 헬퍼를 대신 사용하세요' \
  '(\$HOME/\.asdf|~/\.asdf)' \
  '' "$@"

if [ "$violations" -gt 0 ]; then  # ---- 5
  echo "" >&2
  echo "check-hardcoded-paths.sh: ${violations}건 위반 발견." >&2
  exit 1
fi

echo "check-hardcoded-paths.sh: OK — 하드코딩된 경로/환경변수 리터럴 없음."

# ======== 노트 ========
# 1 허용 목록 대조 + set -f 글로빙 차단(EC-18)
#   설명: 허용 목록에 리터럴 `*` 가 포함되어 있으므로 비인용 순회 중 pathname expansion 을 set -f 로 차단한다.
# 2 주석만 있는 줄은 검사 제외
#   설명: 설명 주석과 노트 구역에 경로 예시를 적어도 오탐으로 잡지 않는다.
# 3 기본 스캔 대상에 oss_sync.sh · scripts/lib/*.sh · scripts/toolchain 포함(EC-24)
#   설명: 모든 실행 스크립트와 Python 패키지를 빠짐없이 검사한다.
# 4 .asdf 리터럴을 찾는 정규식
#   설명: 경로 구성요소로서의 .asdf만 잡도록 앞뒤 문자를 제한한다.
#   관련: docs/hardcoded-paths-patterns.md
# 5 위반이 있으면 실패 종료
#   설명: CI가 이 종료 코드로 회귀를 막는다.

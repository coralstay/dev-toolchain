#!/usr/bin/env sh
# ---
# title: 03_clean_env_vars
# description: 설치 4단계가 rc 파일에 쓴 줄을 심링크·권한 보존 및 BSD/GNU 이식성으로 제거하는 제거 3단계 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 03_clean_env_vars.sh 는 BSD 전용 `sed -i '.bak'` 로 dotfiles 심링크(~/.zshrc -> ~/dotfiles/.zshrc)를
#   절단하고 GNU sed 에서 실패했으며(EC-08), `set -- $SED_ARGS` 에 `set -f` 가 빠져 리터럴 `*` 패턴이
#   글로빙될 위험(EC-18)과 EXIT 트랩 누락으로 임시 파일 누수(EC-22)가 있었다. POSIX.1-2024·Efficient Linux 기준으로 수정한다.
# [동작] 입력: 알려진 rc 파일 전부(LT_KNOWN_RC_FILES) → 처리: 심링크 타깃 해석 후 백업(${rc}.bak) 보존 및
#   POSIX sed -E 출력으로 인플레이스 갱신(심링크·권한 유지), 단일 임시 디렉터리 EXIT 트랩 정리 → 출력: 정리된 rc 파일
# [확인] spec/clean_env_vars_spec.sh · tests/test_idempotency_and_properties.py · tests/test_advanced_quality.py(EC-08/18)로 검증한다.
# [한계] lt_env_var_defs 패턴에 일치하는 줄만 제거하며 사용자가 직접 편집한 커스텀 줄은 보존한다.
# shellcheck shell=dash
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
# shellcheck disable=SC1091
. "$SCRIPT_DIR/../lib.sh"

PHASE_TMP_DIR="$(mktemp -d)"
readonly PHASE_TMP_DIR
trap 'rm -rf "$PHASE_TMP_DIR"' EXIT

step "Phase 3: Cleaning shell environment variables"

for rc_name in $LT_KNOWN_RC_FILES; do  # ---- 1
  rc_file_path="$HOME/$rc_name"
  [ -f "$rc_file_path" ] || continue
  log "Cleaning $rc_file_path ..."
  if [ "$DRY_RUN" = "true" ]; then
    log "  + remove asdf/build-flag lines (backup: ${rc_file_path}.bak) from $rc_file_path"
    continue
  fi

  ENV_DEFS_TMP="$PHASE_TMP_DIR/env-defs"
  lt_env_var_defs > "$ENV_DEFS_TMP"  # ---- 2
  SED_ARGS=""
  while IFS= read -r env_var_def; do
    pattern="${env_var_def%%|||*}"
    SED_ARGS="${SED_ARGS}-e
\\#${pattern}#d
"
  done < "$ENV_DEFS_TMP"
  rm -f "$ENV_DEFS_TMP"

  # Prevent globbing on patterns containing `*` such as `LDFLAGS.*openssl` (EC-18).
  set -f
  IFS="
"
  # shellcheck disable=SC2086
  set -- $SED_ARGS
  unset IFS
  set +f

  CLEANED_TMP="$PHASE_TMP_DIR/cleaned"
  sed -E "$@" "$rc_file_path" > "$CLEANED_TMP"
  if cmp -s "$CLEANED_TMP" "$rc_file_path"; then
    rm -f "$CLEANED_TMP"
    log "  Already clean (no changes)"
    continue
  fi

  # Symlink- & permission-preserving update portable across BSD and GNU sed (EC-08).
  resolved_rc_path="$(lt_resolve_symlink_target "$rc_file_path")"
  cp -p "$resolved_rc_path" "${rc_file_path}.bak"  # ---- 3
  cat "$CLEANED_TMP" > "$resolved_rc_path"
  rm -f "$CLEANED_TMP"
  log "  Backup preserved at ${rc_file_path}.bak"
  lt_report modified "$rc_file_path (removed asdf/build-flag lines, backup: ${rc_file_path}.bak)"
done

# ======== 노트 ========
# 1 알려진 rc 파일을 모두 훑는다
#   설명: 설치 때와 다른 셸로 제거를 실행할 수 있으므로 LT_KNOWN_RC_FILES 전체를 점검한다.
#   관련: TASK-66, LT_KNOWN_RC_FILES (scripts/lib/core.sh)
# 2 지울 패턴은 설치 쪽과 같은 정의에서
#   설명: lt_env_var_defs 단일 출처(SSOT)에서 패턴을 읽어 설치와 제거가 어긋나지 않게 한다(TASK-56/64).
# 3 심링크·권한 보존 + BSD/GNU 이식 편집(EC-08)
#   설명: BSD 전용 `sed -i '.bak'` 대신 원본을 `${rc}.bak` 로 보존한 뒤 해석된 타깃 파일에 인플레이스 기록해 dotfiles 심링크와 파일 권한을 100% 유지한다.

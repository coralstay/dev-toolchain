#!/usr/bin/env sh
# ---
# title: env_rc
# description: rc 파일 정의 단일 출처(lt_env_var_defs) 및 심링크·권한 보존 append/prepend 편집 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 prepend_env_var 는 `cat "$tmp" > "$resolved_rc"` 인플레이스 트렁케이트로 ENOSPC·시그널 중단 시
#   RC 파일이 0바이트로 손상될 위험이 있었고, lt_resolve_symlink_target 은 깨진 상대 심링크 부모 검사 누락(EC-08)·
#   40홉 지연·`-` 선행 경로 옵션 주입(CWE-88) 문제가 있었다. POSIX.1-2024 rename(2)·SYMLOOP_MAX/ELOOP,
#   실용주의 프로그래머, Code Complete 2(Ch.8), Efficient Linux(Ch.7), CWE-88/OWASP ASVS v5.0,
#   Google Shell Style Guide(https://google.github.io/styleguide/shellguide.html)에 따라
#   동일 FS 원자 교체·권한 보존·`--` 옵션 경계 분리를 적용한다.
# [동작] 입력: rc 파일 경로 · 검색 패턴 · 추가할 줄 → 처리: SYMLOOP_MAX·부모 디렉터리 가드로 실제 대상 해석 후
#   대상 디렉터리 내 임시 파일 작성·권한 복제·원자적 mv 교체 → 출력: 크래시 안전 갱신된 rc 파일(심링크·권한 보존)
# [확인] spec/lib_spec.sh · configure_shell_env_spec.sh · clean_env_vars_spec.sh 및
#   tests/test_advanced_quality.py(EC-08 심링크 rc 보존)로 검증한다.
# [한계] rc 파일의 수동 커스텀 줄은 보존하며, lt_env_var_defs 에 정의된 항목만 관리한다.
# shellcheck shell=dash

#######################################
# Print the rc-file entries this tool's installer manages, as data lines.
# Globals:
#   LT_ASDF_DATA_DIR_NAME
# Arguments:
#   $1: (optional) java hook filename to embed in the java-hook rc line
# Outputs:
#   Writes one "<search-pattern>|||<placement>|||<line-to-write>" line per
#   rc-file entry to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_env_var_defs() {  # ---- 1
  local java_hook_file="${1:-}"
  local homebrew_prefix=""
  homebrew_prefix="$(lt_homebrew_prefix)"
  printf '%s\n' \
    "brew shellenv|||prepend|||eval \
\"\$($homebrew_prefix/bin/brew shellenv)\"" \
    "export ASDF_DATA_DIR=|||append|||export \
ASDF_DATA_DIR=\"\$HOME/$LT_ASDF_DATA_DIR_NAME\"" \
    "ASDF_DATA_DIR/shims|||append|||export \
PATH=\"\$ASDF_DATA_DIR/shims:\$PATH\"" \
    "set-java-home\.|||append|||. \
\$HOME/$LT_ASDF_DATA_DIR_NAME/plugins/java/$java_hook_file" \
    "opt/sqlite/bin|||append|||export \
PATH=\"$homebrew_prefix/opt/sqlite/bin:\$PATH\"" \
    "LDFLAGS.*openssl|||append|||export LDFLAGS=\"-L\$(brew --prefix \
openssl@3)/lib -L\$(brew --prefix readline)/lib -L\$(brew --prefix \
sqlite3)/lib -L\$(brew --prefix zlib)/lib\"" \
    "CPPFLAGS.*openssl|||append|||export CPPFLAGS=\"-I\$(brew --prefix \
openssl@3)/include -I\$(brew --prefix readline)/include -I\$(brew --prefix \
sqlite3)/include -I\$(brew --prefix zlib)/include\"" \
    "PKG_CONFIG_PATH.*openssl|||append|||export PKG_CONFIG_PATH=\"\$(brew \
--prefix openssl@3)/lib/pkgconfig:\$(brew --prefix \
readline)/lib/pkgconfig:\$(brew --prefix sqlite3)/lib/pkgconfig\""
}

#######################################
# Print the shell rc file the installer should edit.
# Globals:
#   SHELL
#   HOME
#   LT_RC_FILE_ZSH
#   LT_RC_FILE_BASH
# Arguments:
#   None
# Outputs:
#   Writes the chosen rc file's absolute path to STDOUT.
# Returns:
#   0 on success.
#######################################
detect_rc_file() {
  case "$(basename "${SHELL:-}")" in
    zsh)  echo "$HOME/$LT_RC_FILE_ZSH" ;;
    bash) echo "$HOME/$LT_RC_FILE_BASH" ;;
    *)    echo "$HOME/$LT_RC_FILE_ZSH" ;;
  esac
}

#######################################
# Resolve a symlink target safely with SYMLOOP_MAX=40 and broken-parent guard.
# Globals:
#   None
# Arguments:
#   $1: target_path — file or symlink path to resolve
# Outputs:
#   Writes the final resolved target path to STDOUT.
# Returns:
#   0 on success; exits with status 1 via die() on loop or missing parent dir.
#######################################
lt_resolve_symlink_target() {
  local target_path="$1" hop_count=0 link_parent="" prev_parent=""
  local link_dir="" link_val=""
  while [ -h "$target_path" ]; do
    hop_count=$((hop_count + 1))
    if [ "$hop_count" -gt 40 ]; then
      die "Symlink loop detected while resolving $1"
    fi
    link_val="$(readlink -- "$target_path")"
    case "$link_val" in
      /*)
        target_path="$link_val"
        ;;
      *)
        case "$target_path" in
          */*) link_parent="${target_path%/*}" ;;
          *)   link_parent="." ;;
        esac
        [ -n "$link_parent" ] || link_parent="/"
        if [ "$link_parent" != "$prev_parent" ]; then
          link_dir="$(cd -P -- "$link_parent" && pwd)"
          prev_parent="$link_parent"
        fi
        target_path="$link_dir/$link_val"
        ;;
    esac
  done
  if [ "$hop_count" -gt 0 ]; then
    case "$target_path" in
      */*) link_parent="${target_path%/*}" ;;
      *)   link_parent="." ;;
    esac
    [ -n "$link_parent" ] || link_parent="/"
    if [ ! -d "$link_parent" ]; then
      die "Broken symlink parent directory while resolving $1: $link_parent"
    fi
  fi
  printf '%s\n' "$target_path"
}

#######################################
# Append <line> to <rc_file>, unless <search> already matches something in it.
# Globals:
#   DRY_RUN
# Arguments:
#   $1: rc_file — path to the rc file to edit
#   $2: search — grep pattern that marks the line as already present
#   $3: line — the line to append
# Outputs:
#   Under DRY_RUN, writes a description of the pending write to STDOUT.
#   Otherwise appends <line> to <rc_file> on disk when not already present.
# Returns:
#   0 on success.
#######################################
append_env_var() {
  local rc_file="$1" search="$2" line="$3"
  if [ "$DRY_RUN" = "true" ]; then
    printf '  + append to %s if missing: %s\n' "$rc_file" "$line"
    return
  fi
  if ! grep -q -- "$search" "$rc_file" 2>/dev/null; then
    if [ -s "$rc_file" ] && [ -n "$(tail -c 1 -- "$rc_file")" ]; then
      printf '\n' >> "$rc_file"
    fi
    printf '%s\n' "$line" >> "$rc_file"
  fi
}

#######################################
# Atomically prepend <line> to <rc_file> preserving symlink target and mode.
# Globals:
#   DRY_RUN
# Arguments:
#   $1: rc_file — path to the rc file to edit
#   $2: search — grep pattern that marks the line as already present
#   $3: line — the line to prepend
# Outputs:
#   Under DRY_RUN, writes a description of the pending write to STDOUT.
#   Otherwise atomically rewrites resolved <rc_file> with <line> at the top.
# Returns:
#   0 on success or no-op; 1 on temp-file creation, write, or mv failure.
#######################################
prepend_env_var() {  # ---- 2
  local rc_file="$1" search="$2" line="$3"
  local resolved_rc="" rc_dir="" tmp_file="" existing_mode=""
  if [ "$DRY_RUN" = "true" ]; then
    printf '  + prepend to %s if missing: %s\n' "$rc_file" "$line"
    return
  fi
  grep -q -- "$search" "$rc_file" 2>/dev/null && return
  resolved_rc="$(lt_resolve_symlink_target "$rc_file")"
  rc_dir="$(dirname -- "$resolved_rc")"
  mkdir -p "$rc_dir"
  tmp_file="$(mktemp "$rc_dir/.rc.tmp.XXXXXX")" || return 1
  if ! {
    printf '%s\n' "$line"
    if [ -f "$resolved_rc" ]; then
      cat "$resolved_rc"
    fi
  } > "$tmp_file"; then
    rm -f "$tmp_file"
    return 1
  fi
  if [ -e "$resolved_rc" ]; then
    existing_mode="$(
      stat -f '%Lp' "$resolved_rc" 2>/dev/null ||
      stat -c '%a' "$resolved_rc" 2>/dev/null ||
      true
    )"
    if [ -n "$existing_mode" ]; then
      chmod "$existing_mode" "$tmp_file" 2>/dev/null || true
    fi
  else
    chmod 644 "$tmp_file" 2>/dev/null || true
  fi
  if ! mv "$tmp_file" "$resolved_rc"; then
    rm -f "$tmp_file"
    return 1
  fi
}

# ======== 노트 ========
# 1 rc 파일 줄 정의의 단일 출처
#   설명: 설치(04)는 쓸 줄을, 제거(03)는 지울 패턴을 모두 여기서 읽는다. 두 곳이 따로 패턴을
#   들고 있다가 제거 쪽 패턴이 GNU 전용 정규식 확장을 써서 BSD sed가 java-hook 줄을 못 지운
#   사고(TASK-56)를 막는다. POSIX sh 호환을 위해 연관 배열 대신 `|||` 구분자 데이터 목록으로
#   두며, brew shellenv만 asdf shim PATH보다 먼저 평가되도록 유일하게 prepend로 배치한다.
#   관련: scripts/install/04_configure_shell_env.sh, scripts/uninstall/03_clean_env_vars.sh, TASK-56, TASK-64
#   개념: SSOT
# 2 동일 FS 원자적 심링크·권한 보존 prepend(EC-08)
#   설명: 심링크 rc(예: dotfiles 저장소 링크)의 실제 대상 디렉터리에 임시 파일을 만들어 기존
#   파일 권한을 복제한 뒤 POSIX rename(2) 기반 mv 로 교체해 0바이트 손상과 심링크 절단을 막는다.
#   관련: tests/test_advanced_quality.py (test_ec08_shell_rc_symlink_preserved_across_configure_and_clean)
#   개념: POSIX rename(2), 원자성

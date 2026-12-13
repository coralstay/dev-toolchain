#!/usr/bin/env sh
# ---
# title: upstream_fetch
# description: 8개 언어·도구 공식 업스트림 인덱스/API 에서 최신 버전과 설치 가능 버전 목록을 조회하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 upstream_fetch.sh 의 `_lt_latest_uv` 가 상위 모듈인 version_cache.sh 를 역호출해 ADP 위반이 생겼고,
#   sed 기반 lt_json_field 의 `/` 구분자 오류와 미검증 업스트림 버전 토큰 주입(CWE-94, RFC 8259) 위험이 있었다.
#   로버트 C. 마틴(클린 소프트웨어 ADP), 톰 홈버그(만들면서 배우는 클린아키텍처 Dependency Rule),
#   닐 포드(The Hard Parts Ch.3), 톰 롱(굳코드 배드코드 Ch.4), Code Complete 2(Ch.7·11), OWASP ASVS v5.0,
#   Google Shell Style Guide(https://google.github.io/styleguide/shellguide.html)에 따라 순수 하위 계층으로
#   고정하고 awk 리터럴 JSON 필드 추출과 엄격 버전 토큰 검증을 적용한다.
# [동작] 입력: asdf 플러그인 이름 → 처리: 생태계별 curl(--max-time)/git ls-remote 조회 및 awk/sed 파싱 →
#   출력: 최신 안정 버전 또는 최신순 버전 목록(실패 시 exit 1 무출력)
# [확인] spec/lib_spec.sh(lt_upstream_latest_version · lt_upstream_version_list 단위 테스트) 및
#   tests/test_round2_regressions.py(test_13)로 검증한다.
# [한계] 오프라인 환경에서는 1 을 반환하며 호출자(version_cache.sh)가 캐시·정적 기본값으로 폴백한다.
# shellcheck shell=dash

LT_VERSION_FETCH_TIMEOUT="${LT_VERSION_FETCH_TIMEOUT:-5}"
LT_PYTHON_TAGS_TIMEOUT="${LT_PYTHON_TAGS_TIMEOUT:-20}"
LT_LARGE_LIST_TIMEOUT="${LT_LARGE_LIST_TIMEOUT:-20}"

#######################################
# Print the CPU architecture name Adoptium's API expects.
# Globals:
#   None
# Arguments:
#   None
# Outputs:
#   Writes the Adoptium architecture name ("aarch64" or "x64") to STDOUT.
# Returns:
#   0 on success.
#######################################
lt_adoptium_arch() {
  case "$(uname -m)" in
    arm64) echo aarch64 ;;  # Apple Silicon
    *)     echo x64 ;;      # Intel
  esac
}

#######################################
# Print the string value of the first "<key>":"<value>" pair in a JSON body
# using literal awk substring matching (immune to sed '/' or regex injection).
# Globals:
#   None
# Arguments:
#   $1: key — JSON key name to search for
#   $2: (optional) value_prefix the matched value must start with (stripped)
# Outputs:
#   Reads a JSON body from STDIN. Writes the matched field's value to
#   STDOUT, or nothing if no match.
# Returns:
#   Exit status of awk.
#######################################
lt_json_field() {
  local key="$1" prefix="${2:-}"
  awk -v key="$key" -v prefix="$prefix" '
    BEGIN { pattern = "\"" key "\"" }
    { buf = buf $0 "\n" }
    END {
      pos = 1
      plen = length(pattern)
      prlen = length(prefix)
      while ((idx = index(substr(buf, pos), pattern)) > 0) {
        after = pos + idx + plen - 1
        rest = substr(buf, after)
        if (match(rest, /^[ \t\r\n]*:[ \t\r\n]*"/)) {
          vrest = substr(rest, RLENGTH + 1)
          val = ""
          esc = 0
          closed = 0
          for (i = 1; i <= length(vrest); i++) {
            ch = substr(vrest, i, 1)
            if (esc) {
              val = val ch
              esc = 0
            } else if (ch == "\\") {
              esc = 1
            } else if (ch == "\"") {
              closed = 1
              break
            } else {
              val = val ch
            }
          }
          if (closed && (prlen == 0 || substr(val, 1, prlen) == prefix)) {
            print substr(val, prlen + 1)
            exit 0
          }
        }
        pos = after
      }
    }
  '
}

#######################################
# Validate that an upstream version string matches the strict safe token format
# (alphanumeric start, no whitespace, newlines, '|||', ',', ';', or '..').
# Globals:
#   None
# Arguments:
#   $1: candidate version token
# Outputs:
#   None
# Returns:
#   0 if valid; 1 otherwise.
#######################################
_lt_is_valid_version_token() {
  case "$1" in
    ''|-*|.*|*..*|*[!A-Za-z0-9._+-]*) return 1 ;;
    *) return 0 ;;
  esac
}

#######################################
# Fetch a JSON document from <url> and extract a single validated version field.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
# Arguments:
#   $1: url — HTTP(S) endpoint returning JSON
#   $2: key — JSON field name to extract
#   $3: (optional) prefix to strip from the matched value
# Outputs:
#   Writes the extracted string value to STDOUT on success.
# Returns:
#   0 on success; 1 if curl fails or extracted token is unsafe.
#######################################
_lt_latest_from_json_url() {
  local url="$1" key="$2" prefix="${3:-}" body="" value=""
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    "$url" 2>/dev/null)" || return 1
  value="$(printf '%s\n' "$body" | lt_json_field "$key" "$prefix")"
  _lt_is_valid_version_token "$value" || return 1
  printf '%s\n' "$value"
}

#######################################
# Fetch the latest stable Rust version from static.rust-lang.org.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes the latest stable Rust X.Y.Z version to STDOUT on success.
# Returns:
#   0 on success; 1 if curl fails.
#######################################
_lt_latest_rust() {
  local body=""
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    'https://static.rust-lang.org/dist/channel-rust-stable.toml' 2>/dev/null)" || return 1
  printf '%s\n' "$body" |
    awk '
      /^\[pkg\.rust\]/ { in_rust_pkg_section = 1; next }
      in_rust_pkg_section && /^version/ { print; exit }
    ' |
    sed -E 's/version = "([0-9.]+).*/\1/'
}

#######################################
# Fetch the latest stable Python X.Y.Z version from CPython git tags.
# Globals:
#   LT_PYTHON_TAGS_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes the latest Python X.Y.Z version to STDOUT on success.
# Returns:
#   0 on success; 1 if git ls-remote fails or times out.
#######################################
_lt_latest_python() {
  local body=""
  body="$(lt_run_with_timeout "$LT_PYTHON_TAGS_TIMEOUT" git \
    -c http.lowSpeedLimit=1000 \
    -c http.lowSpeedTime="$LT_PYTHON_TAGS_TIMEOUT" \
    ls-remote --tags --refs https://github.com/python/cpython.git \
    2>/dev/null)" || return 1
  printf '%s\n' "$body" |
    awk '{print $2}' |
    sed -n 's#^refs/tags/v##p' |
    grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' |
    sort -t. -k1,1n -k2,2n -k3,3n |
    tail -1
}

#######################################
# Fetch the latest Eclipse Temurin LTS Java version from Adoptium's API.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes "temurin-<semver>" to STDOUT on success.
# Returns:
#   0 on success; 1 on network or parse failure.
#######################################
_lt_latest_java() {
  local body="" lts_major="" semver=""
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    'https://api.adoptium.net/v3/info/available_releases' 2>/dev/null)" || return 1
  lts_major="$(printf '%s\n' "$body" |
    grep -o '"most_recent_lts"[[:space:]]*:[[:space:]]*[0-9]*' |
    grep -o '[0-9]*$')"
  [ -n "$lts_major" ] || return 1
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    "https://api.adoptium.net/v3/assets/latest/$lts_major/hotspot?vendor=eclipse&os=mac&image_type=jdk&architecture=$(lt_adoptium_arch)" \
    2>/dev/null)" || return 1
  semver="$(printf '%s\n' "$body" | lt_json_field semver)"
  _lt_is_valid_version_token "$semver" || return 1
  printf 'temurin-%s\n' "$semver"
}

#######################################
# Fetch the latest stable uv release directly from upstream release list.
# Globals:
#   LT_LARGE_LIST_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes the newest uv version string to STDOUT on success.
# Returns:
#   0 on success; 1 on failure or empty result.
#######################################
_lt_latest_uv() {
  local body=""
  body="$(lt_upstream_version_list uv 2>/dev/null)" || return 1
  [ -n "$body" ] || return 1
  printf '%s\n' "$body" | head -1
}

#######################################
# Fetch a plugin's latest stable version from its official upstream index.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
#   LT_PYTHON_TAGS_TIMEOUT
#   LT_LARGE_LIST_TIMEOUT
# Arguments:
#   $1: asdf plugin name
# Outputs:
#   Writes the fetched version string to STDOUT on success; nothing on
#   failure.
# Returns:
#   0 on success; 1 for unknown plugins or fetch failures.
#######################################
lt_upstream_latest_version() {  # ---- 1
  local plugin="$1"
  case "$plugin" in
    nodejs) echo lts ;;
    pnpm)   _lt_latest_from_json_url 'https://registry.npmjs.org/pnpm/latest' version ;;
    gradle) _lt_latest_from_json_url 'https://services.gradle.org/versions/current' version ;;
    golang) _lt_latest_from_json_url 'https://go.dev/dl/?mode=json' version go ;;
    rust)   _lt_latest_rust ;;
    python) _lt_latest_python ;;
    java)   _lt_latest_java ;;
    uv)     _lt_latest_uv ;;
    *)      return 1 ;;
  esac
}

#######################################
# Print every non-draft, non-prerelease tag_name from a GitHub Releases API
# JSON body.
# Globals:
#   None
# Arguments:
#   None
# Outputs:
#   Reads a GitHub Releases API JSON array from STDIN and writes one tag_name
#   per line to STDOUT for each non-draft, non-prerelease entry.
# Returns:
#   Exit status of awk.
#######################################
lt_github_release_tags() {
  awk '
    /"tag_name"[ \t]*:/ {
      tag = $0
      sub(/.*"tag_name"[ \t]*:[ \t]*"/, "", tag)
      sub(/".*/, "", tag)
      next
    }
    /"draft"[ \t]*:/ {
      draft = $0
      sub(/.*"draft"[ \t]*:[ \t]*/, "", draft)
      sub(/,.*/, "", draft)
      next
    }
    /"prerelease"[ \t]*:/ {
      pre = $0
      sub(/.*"prerelease"[ \t]*:[ \t]*/, "", pre)
      sub(/,.*/, "", pre)
      if (tag != "" && draft == "false" && pre == "false" &&
          tag ~ /^[A-Za-z0-9][A-Za-z0-9._+-]*$/ && index(tag, "..") == 0) {
        print tag
      }
      tag = ""; draft = ""; pre = ""
      next
    }
  '
}

#######################################
# Fetch all installable Node.js versions from nodejs.org/dist/index.json.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes one X.Y.Z version per line (newest first) to STDOUT.
# Returns:
#   0 on success; 1 if curl fails.
#######################################
_lt_list_nodejs() {
  local body=""
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    'https://nodejs.org/dist/index.json' 2>/dev/null)" || return 1
  printf '%s\n' "$body" |
    grep -o '"version":"v[0-9][0-9.]*"' |
    sed -E 's/.*"v([0-9.]*)"/\1/'
}

#######################################
# Fetch all installable pnpm versions from registry.npmjs.org (newest first).
# Globals:
#   LT_LARGE_LIST_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes one X.Y.Z version per line sorted descending to STDOUT.
# Returns:
#   0 on success; 1 if curl fails.
#######################################
_lt_list_pnpm() {
  local body=""
  body="$(curl -fsS --max-time "$LT_LARGE_LIST_TIMEOUT" \
    -H 'Accept: application/vnd.npm.install-v1+json' \
    'https://registry.npmjs.org/pnpm' 2>/dev/null)" || return 1
  printf '%s\n' "$body" |
    grep -oE '"[0-9]+\.[0-9]+\.[0-9]+":\{"name":"pnpm"' |
    sed -E 's/^"([^"]*)".*/\1/' |
    sort -t. -k1,1nr -k2,2nr -k3,3nr
}

#######################################
# Fetch all stable Gradle versions from services.gradle.org (newest first).
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes non-snapshot, non-RC, non-milestone Gradle versions to STDOUT.
# Returns:
#   0 on success; 1 if curl fails.
#######################################
_lt_list_gradle() {
  local body=""
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    'https://services.gradle.org/versions/all' 2>/dev/null)" || return 1
  printf '%s\n' "$body" | awk '
    function flush() {
      if (version != "" && is_snapshot == "false" &&
          rc_for == "" && milestone_for == "") {
        print version
      }
    }
    /"version"[ \t]*:/ {
      flush()
      version = $0
      sub(/.*"version"[ \t]*:[ \t]*"/, "", version)
      sub(/".*/, "", version)
      is_snapshot = ""; rc_for = ""; milestone_for = ""
      next
    }
    /"snapshot"[ \t]*:/ {
      is_snapshot = $0
      sub(/.*"snapshot"[ \t]*:[ \t]*/, "", is_snapshot)
      sub(/,.*/, "", is_snapshot)
      next
    }
    /"rcFor"[ \t]*:/ {
      rc_for = $0
      sub(/.*"rcFor"[ \t]*:[ \t]*"/, "", rc_for)
      sub(/".*/, "", rc_for)
      next
    }
    /"milestoneFor"[ \t]*:/ {
      milestone_for = $0
      sub(/.*"milestoneFor"[ \t]*:[ \t]*"/, "", milestone_for)
      sub(/".*/, "", milestone_for)
      next
    }
    END { flush() }
  ' | sort -t. -k1,1nr -k2,2nr -k3,3nr
}

#######################################
# Fetch all stable Go versions from go.dev/dl/?mode=json&include=all.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes one stable Go version per line (newest first) to STDOUT.
# Returns:
#   0 on success; 1 if curl fails.
#######################################
_lt_list_golang() {
  local body=""
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    'https://go.dev/dl/?mode=json&include=all' 2>/dev/null)" || return 1
  printf '%s\n' "$body" | awk '
    /^  "version":/ {
      go_version = $0
      sub(/^  "version": "go/, "", go_version)
      sub(/".*/, "", go_version)
      pending = go_version
      next
    }
    /^  "stable": true/ {
      if (pending != "") print pending
      pending = ""
      next
    }
    /^  "stable": false/ { pending = ""; next }
  '
}

#######################################
# Fetch stable release tags from a GitHub Releases API endpoint.
# Globals:
#   None
# Arguments:
#   $1: url — GitHub Releases API URL
#   $2: timeout_sec — curl --max-time timeout in seconds
# Outputs:
#   Writes non-draft, non-prerelease tag names to STDOUT.
# Returns:
#   0 on success; 1 if curl fails.
#######################################
_lt_list_github_repo() {
  local url="$1" timeout_sec="$2" body=""
  body="$(curl -fsS --max-time "$timeout_sec" "$url" 2>/dev/null)" || return 1
  printf '%s\n' "$body" | lt_github_release_tags
}

#######################################
# Fetch all stable Python X.Y.Z tags from CPython (newest first).
# Globals:
#   LT_PYTHON_TAGS_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes one Python X.Y.Z version per line sorted descending to STDOUT.
# Returns:
#   0 on success; 1 if git ls-remote fails or times out.
#######################################
_lt_list_python() {
  local body=""
  body="$(lt_run_with_timeout "$LT_PYTHON_TAGS_TIMEOUT" git \
    -c http.lowSpeedLimit=1000 \
    -c http.lowSpeedTime="$LT_PYTHON_TAGS_TIMEOUT" \
    ls-remote --tags --refs https://github.com/python/cpython.git \
    2>/dev/null)" || return 1
  printf '%s\n' "$body" |
    awk '{print $2}' |
    sed -n 's#^refs/tags/v##p' |
    grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' |
    sort -t. -k1,1nr -k2,2nr -k3,3nr
}

#######################################
# Fetch latest Eclipse Temurin JDK versions across all available LTS majors.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
# Arguments:
#   None
# Outputs:
#   Writes one "temurin-<semver>" per LTS major (newest first) to STDOUT.
# Returns:
#   0 if at least one LTS version was resolved; 1 otherwise.
#######################################
_lt_list_java() {
  local body="" lts_majors="" major="" semver="" found="false"
  body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
    'https://api.adoptium.net/v3/info/available_releases' 2>/dev/null)" || return 1
  lts_majors="$(printf '%s\n' "$body" | awk '
    /"available_lts_releases"/ { grab = 1 }
    grab && /[0-9]/ {
      line = $0
      gsub(/[^0-9]/, " ", line)
      gsub(/^ +| +$/, "", line)
      if (line != "") print line
    }
    grab && /\]/ { exit }
  ')"
  [ -n "$lts_majors" ] || return 1
  lts_majors="$(printf '%s\n' "$lts_majors" | sed '1!G;h;$!d')"
  for major in $lts_majors; do
    body="$(curl -fsS --max-time "$LT_VERSION_FETCH_TIMEOUT" \
      "https://api.adoptium.net/v3/assets/latest/$major/hotspot?vendor=eclipse&os=mac&image_type=jdk&architecture=$(lt_adoptium_arch)" \
      2>/dev/null)" || continue
    semver="$(printf '%s\n' "$body" | lt_json_field semver)"
    if _lt_is_valid_version_token "$semver"; then
      printf 'temurin-%s\n' "$semver"
      found=true
    fi
  done
  [ "$found" = true ] || return 1
}

#######################################
# Fetch every version a plugin's official upstream index/API lists as
# installable.
# Globals:
#   LT_VERSION_FETCH_TIMEOUT
#   LT_PYTHON_TAGS_TIMEOUT
#   LT_LARGE_LIST_TIMEOUT
# Arguments:
#   $1: asdf plugin name
# Outputs:
#   Writes one version per line (newest first) to STDOUT on success; nothing
#   on failure.
# Returns:
#   0 on success; 1 for unknown plugins or fetch failures.
#######################################
lt_upstream_version_list() {
  local plugin="$1"
  case "$plugin" in
    nodejs) _lt_list_nodejs ;;
    pnpm)   _lt_list_pnpm ;;
    gradle) _lt_list_gradle ;;
    golang) _lt_list_golang ;;
    rust)
      _lt_list_github_repo \
        'https://api.github.com/repos/rust-lang/rust/releases?per_page=100' \
        "$LT_VERSION_FETCH_TIMEOUT"
      ;;
    python) _lt_list_python ;;
    java)   _lt_list_java ;;
    uv)
      _lt_list_github_repo \
        'https://api.github.com/repos/astral-sh/uv/releases?per_page=100' \
        "$LT_LARGE_LIST_TIMEOUT"
      ;;
    *)      return 1 ;;
  esac
}

# ======== 노트 ========
# 1 기본 버전은 각 언어 공식 소스에서 직접 조회(ADP 단방향 의존)
#   설명: asdf latest/list all 은 플러그인이 이미 추가돼 있어야 해서 phase 0(00_select.sh)에서
#   쓸 수 없다(decision-4/15, m-12/TASK-118). 언어별 공식 배포 인덱스/API를 curl(--max-time)이나
#   git ls-remote로 직접 조회하며 실패 시 무출력 exit 1을 반환해 상위 계층(version_cache.sh)이
#   캐시·정적 폴백을 결정하도록 단방향 의존성(ADP)을 유지한다.
#   관련: decision-4, decision-15, TASK-118, m-12, scripts/lib/version_cache.sh
#   개념: ADP, phase 0 독립성

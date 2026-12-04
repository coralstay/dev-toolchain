# ---
# title: validate_spec
# description: 07_validate.sh의 shim 경로 점검과 버전 불일치 점검을 검증하는 shellspec 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] scripts/install/07_validate.sh 을 바꿀 때 기존 동작(멱등 · DRY_RUN · 실패 처리)이 깨지지 않았는지 POSIX sh 와 dash 양쪽에서 지키려고. 대상을
#   만든 이유는 그 파일의 [왜] 에 있다.
# [동작] 준비: 임시 HOME, 필요하면 가짜 brew · asdf 명령을 PATH 앞에 둠 → 실행: 대상 스크립트 · 함수를 shellspec 으로 실행 → 단언: 종료 코드 · stdout ·
#   만들어지거나 바뀐 파일
# [확인] 이 파일 자체 — 예제 9개(It). 2026-12-04 shellspec(sh) · shellspec --shell dash 통과(TASK-180 Notes).
# [한계] 실제 brew · asdf · 네트워크를 쓰지 않는다 — 실제 설치 실패 종류는 덮지 않는다(실제 설치는 CI e2e-verify.yml 이 macOS 러너에서 본다).
# shellcheck shell=bash
# Regression tests for scripts/install/07_validate.sh, covering the two
# logic bugs fixed this session (TASK-53, TASK-57). No command mocking:
# the script's own shim-path check inspects $ASDF_DATA_DIR directly, so a
# real fake executable placed at $ASDF_DATA_DIR/shims/<cmd> is simpler and
# more faithful than shellspec's Mock (which always lands in shellspec's
# own mock bin dir, not an arbitrary path).
Describe 'scripts/install/07_validate.sh'
  SCRIPT='./scripts/install/07_validate.sh'

  setup() {
    data_dir="$(mktemp -d)/toolchain-data"
    mkdir -p "$data_dir/shims"
    tool_versions="$(mktemp)"
  }
  cleanup() {
    rm -rf "$(dirname "$data_dir")"
    rm -f "$tool_versions"
  }
  BeforeEach 'setup'
  AfterEach 'cleanup'

  # fake_cmd <name> <version-output>: drops an executable stub at
  # $data_dir/shims/<name> that just echoes <version-output>, mimicking
  # e.g. `rustc --version`.
  fake_cmd() {
    cat > "$data_dir/shims/$1" <<EOF
#!/usr/bin/env bash
echo "$2"
EOF
    chmod +x "$data_dir/shims/$1"
  }

  # fake_banner_cmd <name> <banner-first-line> <banner-version-line>: like
  # fake_cmd, but for tools (gradle) whose --version output opens with a
  # non-version banner line before the actual version line.
  fake_banner_cmd() {
    cat > "$data_dir/shims/$1" <<EOF
#!/usr/bin/env bash
echo "$2"
echo "$3"
EOF
    chmod +x "$data_dir/shims/$1"
  }

  Describe 'shim-path check (TASK-57 regression)'  # ---- 1
    It 'reports OK when the binary resolves under a custom'\
' (non-".asdf") ASDF_DATA_DIR'
      fake_cmd rustc 'rustc 1.94.0 (abc 2026-01-01)'
      printf 'rust 1.94.0\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      When run "$SCRIPT"
      The status should be success
      The output should include 'OK:   rustc ->'
      The output should not include 'WARN: rustc resolves outside asdf shims'
    End

    It 'WARNs (but still exits success) when the binary resolves'\
' outside asdf shims'
      # A system-wide install shadowing the asdf shim - real regression this
      # check exists to catch (see the WARN branch in 07_validate.sh's own
      # case statement), never exercised by any existing test until now.
      outside_dir="$(mktemp -d)"
      printf '#!/usr/bin/env bash\necho "rustc 1.94.0 (abc 2026-01-01)"\n' \
        > "$outside_dir/rustc"
      chmod +x "$outside_dir/rustc"
      printf 'rust 1.94.0\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      export PATH="$outside_dir:$PATH"
      When run "$SCRIPT"
      The status should be success
      The output should include 'WARN: rustc resolves outside asdf shims'
      rm -rf "$outside_dir"
    End
  End

  Describe 'version-mismatch check (TASK-53 regression)'  # ---- 2
    It 'WARNs when the installed version differs from .tool-versions'
      fake_cmd go 'go version go1.20.0 darwin/arm64'
      printf 'golang 1.26.1\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      When run "$SCRIPT"
      The output should include "WARN: go reports 'go version go1.20.0 \
darwin/arm64', expected version matching '1.26.1'"
    End

    It 'stays quiet (no WARN) when the installed version matches'
      fake_cmd rustc 'rustc 1.94.0 (abc 2026-01-01)'
      printf 'rust 1.94.0\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      When run "$SCRIPT"
      The output should not include 'WARN: rustc reports'
      The output should include 'rustc 1.94.0 (abc 2026-01-01)'
    End

    It 'skips the version comparison for a non-numeric alias like'\
' "lts" (no false WARN)'
      fake_cmd node 'v24.14.0'
      printf 'nodejs lts\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      When run "$SCRIPT"
      The output should not include 'WARN: node reports'
      The output should include 'v24.14.0'
    End
  End

  Describe 'multi-line version banner (m-7/TASK-101 regression)'
    It 'finds the version on a later line when the first line has no'\
' digits (gradle-style banner)'
      fake_banner_cmd gradle '------------------------------------------------------------' 'Gradle 9.4.1'
      printf 'gradle 9.4.1\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      When run "$SCRIPT"
      The status should be success
      The output should not include 'WARN: gradle reports'
      The output should include 'Gradle 9.4.1'
    End
  End

  Describe 'command not found'
    It 'reports FAIL instead of erroring out'
      printf 'rust 1.94.0\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      # This dev machine has a real rustc on PATH via its own real asdf
      # install - strip PATH down to just enough to run the script itself
      # (bash builtins, awk, mktemp, head, grep) so "not found" is genuine.
      export PATH="/usr/bin:/bin:/usr/sbin:/sbin"
      When run "$SCRIPT"
      The status should be failure
      The output should include "FAIL: 'rustc' not found in PATH."
    End
  End

  Describe 'multiple tools (m-8 validate_one_tool() extraction regression)'
    It 'still fails overall when an earlier tool fails even if a'\
' later tool succeeds'
      # validate_one_tool() now returns per-tool status and the loop does
      # `validate_one_tool ... || OK=false` - this pins down that a later
      # successful call can't accidentally clear an earlier failure's
      # OK=false (nothing in the loop or the function ever sets OK back to
      # true). golang listed first (fails: `go` isn't on the restricted
      # PATH), rust listed second (succeeds: rustc is faked into shims).
      fake_cmd rustc 'rustc 1.94.0 (abc 2026-01-01)'
      printf 'golang 1.26.1\nrust 1.94.0\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=false
      export PATH="$data_dir/shims:/usr/bin:/bin:/usr/sbin:/sbin"
      When run "$SCRIPT"
      The status should be failure
      The output should include "FAIL: 'go' not found in PATH."
      The output should include 'OK:   rustc ->'
    End
  End

  Describe 'DRY_RUN=true'
    It 'skips all validation instead of reporting false failures'
      printf 'rust 1.94.0\n' > "$tool_versions"
      export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
        DRY_RUN=true
      When run "$SCRIPT"
      The output should include 'dry-run: no runtimes were actually'\
' installed, skipping validation'
      The output should not include 'FAIL'
      The status should be success
    End
  End
End

# ======== 노트 ========
# 1 shim 경로 점검 회귀
#   설명: 사용자 지정 ASDF_DATA_DIR에서도 shim을 올바르게 인식하는지 확인한다.
#   관련: TASK-57
# 2 버전 불일치 경고 회귀
#   설명: 설치된 버전이 .tool-versions와 다를 때만 WARN이 나오는지 확인한다.
#   관련: TASK-53

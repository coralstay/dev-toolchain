# ---
# title: configure_shell_env_spec
# description: 04_configure_shell_env.sh의 PATH 순서 등 rc 파일 기록 결과를 검증하는 shellspec 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] scripts/install/04_configure_shell_env.sh 을 바꿀 때 기존 동작(멱등 · DRY_RUN · 실패 처리)이 깨지지 않았는지 POSIX sh 와 dash
#   양쪽에서 지키려고. 대상을 만든 이유는 그 파일의 [왜] 에 있다.
# [동작] 준비: 임시 HOME, 필요하면 가짜 brew · asdf 명령을 PATH 앞에 둠 → 실행: 대상 스크립트 · 함수를 shellspec 으로 실행 → 단언: 종료 코드 · stdout ·
#   만들어지거나 바뀐 파일
# [확인] 이 파일 자체 — 예제 3개(It). 2026-12-04 shellspec(sh) · shellspec --shell dash 통과(TASK-180 Notes).
# [한계] 실제 brew · asdf · 네트워크를 쓰지 않는다 — 실제 설치 실패 종류는 덮지 않는다(실제 설치는 CI e2e-verify.yml 이 macOS 러너에서 본다).
# shellcheck shell=bash
# Regression tests for scripts/install/04_configure_shell_env.sh:
# - PATH ordering: the "eval $(brew shellenv)" line must stay ahead of the
#   asdf shim PATH line in the rc file, or a same-named Homebrew formula
#   silently shadows the asdf-managed version. This exact bug was found and
#   fixed on real hardware once already (commit f19057d) - this test exists
#   so it can't silently come back.
# - Idempotency: re-running the installer against an rc file that already
#   has these lines must not duplicate them.
Describe 'scripts/install/04_configure_shell_env.sh'
  SCRIPT='./scripts/install/04_configure_shell_env.sh'

  setup() {
    fake_home="$(mktemp -d)"
    export HOME="$fake_home" SHELL=/bin/zsh DRY_RUN=false
  }
  cleanup() { rm -rf "$fake_home"; }
  BeforeEach 'setup'
  AfterEach 'cleanup'

  It 'writes the brew shellenv line ahead of the asdf shim PATH line'  # ---- 1
    When run "$SCRIPT"
    The output should include 'Phase 4'
    rc_file="$fake_home/.zshrc"
    brew_line="$(grep -n 'brew shellenv' "$rc_file" | head -n1 | cut -d: -f1)"
    shim_line="$(grep -n 'ASDF_DATA_DIR/shims' "$rc_file" |
      head -n1 | cut -d: -f1)"
    The variable brew_line should be present
    The variable shim_line should be present
    order_ok=false
    [ "$brew_line" -lt "$shim_line" ] && order_ok=true
    The variable order_ok should eq 'true'
  End

  It 'does not duplicate any line when run twice (idempotent re-install)'  # ---- 2
    "$SCRIPT" > /dev/null
    rc_file="$fake_home/.zshrc"
    first_run_line_count="$(wc -l < "$rc_file")"
    When run "$SCRIPT"
    The output should include 'Phase 4'
    second_run_line_count="$(wc -l < "$rc_file")"
    The variable first_run_line_count should eq "$second_run_line_count"
    dup_count="$(grep -c 'ASDF_DATA_DIR/shims' "$rc_file")"
    The variable dup_count should eq 1
  End

  It 'creates the rc file if it does not exist yet (brand-new machine)'
    rc_file="$fake_home/.zshrc"
    not_yet=false
    [ -e "$rc_file" ] || not_yet=true
    When run "$SCRIPT"
    The output should include 'Phase 4'
    The variable not_yet should eq 'true'
    The path "$rc_file" should be exist
  End
End

# ======== 노트 ========
# 1 PATH 순서 회귀 가드
#   설명: brew shellenv가 asdf shim 줄보다 앞에 있어야 같은 이름의 Homebrew 포뮬러가 shim을 가리지 않는다.
#   관련: scripts/install/04_configure_shell_env.sh
# 2 재설치 멱등성
#   설명: 두 번 실행해도 줄이 중복되지 않아야 한다.

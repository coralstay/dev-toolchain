# ---
# title: select_spec
# description: 00_select.sh의 비대화형 경로(--all, --local)를 검증하는 shellspec 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] scripts/install/00_select.sh 을 바꿀 때 기존 동작(멱등 · DRY_RUN · 실패 처리)이 깨지지 않았는지 POSIX sh 와 dash 양쪽에서 지키려고. 대상을
#   만든 이유는 그 파일의 [왜] 에 있다.
# [동작] 준비: 임시 HOME, 필요하면 가짜 brew · asdf 명령을 PATH 앞에 둠 → 실행: 대상 스크립트 · 함수를 shellspec 으로 실행 → 단언: 종료 코드 · stdout ·
#   만들어지거나 바뀐 파일
# [확인] 이 파일 자체 — 예제 5개(It). 2026-12-04 shellspec(sh) · shellspec --shell dash 통과(TASK-180 Notes).
# [한계] 실제 brew · asdf · 네트워크를 쓰지 않는다 — 실제 설치 실패 종류는 덮지 않는다(실제 설치는 CI e2e-verify.yml 이 macOS 러너에서 본다).
# shellcheck shell=bash
# Tests for scripts/install/00_select.sh's non-interactive paths (--all,
# --local[=DIR]). The interactive /dev/tty prompt path isn't covered here -
# it genuinely needs a real terminal (see backlog TASK-27/39/47) - but
# every non-interactive branch (the one `curl | bash` actually takes in a
# script/CI context, since there's no controlling tty) is deterministic and
# exercised here.
Describe 'scripts/install/00_select.sh'  # ---- 1
  SCRIPT='./scripts/install/00_select.sh'

  It 'writes the default .tool-versions languages with a global scope'\
' line under --all'
    When run "$SCRIPT" --all
    out_file="$(tail -n1 "$SHELLSPEC_STDOUT_FILE")"
    The status should be success
    The output should include "$out_file"
    The contents of file "$out_file" should include '# scope: global'
    The contents of file "$out_file" should include 'nodejs lts'
    The contents of file "$out_file" should include 'golang 1.26.1'
    # Companion tools (m-7/TASK-100) ride along under --all same as any
    # other .tool-versions line - no special-casing needed for that path.
    The contents of file "$out_file" should include 'pnpm 10.33.0'
    The contents of file "$out_file" should include 'gradle 9.4.1'
    rm -f "$out_file"
  End

  It 'writes a local scope line pointing at the given directory under'\
' --local=DIR'
    target_dir="$(mktemp -d)"
    When run "$SCRIPT" --all --local="$target_dir"
    out_file="$(tail -n1 "$SHELLSPEC_STDOUT_FILE")"
    The status should be success
    The output should include "$out_file"
    The contents of file "$out_file" should include "# scope: local $target_dir"
    rm -f "$out_file"
    rmdir "$target_dir"
  End

  It 'fails with a clear error when --local points at a directory that'\
' does not exist'
    When run "$SCRIPT" --all --local=/no/such/directory/anywhere
    The status should be failure
    The error should include 'Directory not found'
  End

  It 'has no controlling tty in this test process, so a bare run also'\
' takes the non-interactive path'
    When run "$SCRIPT"
    out_file="$(tail -n1 "$SHELLSPEC_STDOUT_FILE")"
    The status should be success
    The output should include "$out_file"
    The contents of file "$out_file" should include '# scope: global'
    # The silent-fallback case must say so (TASK-95.1 regression) - unlike
    # explicit --all above, nothing here told this run to install everything.
    The error should include 'No controlling terminal detected'
    rm -f "$out_file"
  End

  It 'does not announce the fallback when --all was explicitly given'\
' (the user already knows)'
    When run "$SCRIPT" --all
    out_file="$(tail -n1 "$SHELLSPEC_STDOUT_FILE")"
    The status should be success
    The output should include "$out_file"
    The error should not include 'No controlling terminal detected'
    rm -f "$out_file"
  End
End

# ======== 노트 ========
# 1 비대화형 경로만 시험
#   설명: /dev/tty가 필요한 대화형 경로는 이 테스트로 덮을 수 없고 --all, --local 같은 분기만 확인한다.
#   관련: scripts/install/00_select.sh, TASK-27

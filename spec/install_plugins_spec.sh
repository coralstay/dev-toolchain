# ---
# title: install_plugins_spec
# description: 02_install_plugins.sh의 플러그인 설치 여부 정확 일치 판정을 검증하는 shellspec 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] scripts/install/02_install_plugins.sh 을 바꿀 때 기존 동작(멱등 · DRY_RUN · 실패 처리)이 깨지지 않았는지 POSIX sh 와 dash 양쪽에서
#   지키려고. 대상을 만든 이유는 그 파일의 [왜] 에 있다.
# [동작] 준비: 임시 HOME, 필요하면 가짜 brew · asdf 명령을 PATH 앞에 둠 → 실행: 대상 스크립트 · 함수를 shellspec 으로 실행 → 단언: 종료 코드 · stdout ·
#   만들어지거나 바뀐 파일
# [확인] 이 파일 자체 — 예제 4개(It). 2026-12-04 shellspec(sh) · shellspec --shell dash 통과(TASK-180 Notes).
# [한계] 실제 brew · asdf · 네트워크를 쓰지 않는다 — 실제 설치 실패 종류는 덮지 않는다(실제 설치는 CI e2e-verify.yml 이 macOS 러너에서 본다).
# shellcheck shell=bash
# Regression test for scripts/install/02_install_plugins.sh's exact-match
# plugin-presence check (`grep -qx`) - guards against a plugin named e.g.
# "python" being mistaken for already-installed just because a
# differently-named plugin like "python-build" happens to share the prefix.
Describe 'scripts/install/02_install_plugins.sh'
  SCRIPT='./scripts/install/02_install_plugins.sh'

  setup() {
    data_dir="$(mktemp -d)/toolchain-data"
    mkdir -p "$data_dir/shims"
    tool_versions="$(mktemp)"
    printf 'python 3.12.13\n' > "$tool_versions"
    # LT_REPORT_FILE: without this, DRY_RUN=false below means the script's
    # own lt_report() calls default to $HOME/.langtoolchain-report.log -
    # the REAL one, since this spec doesn't override HOME. Redirect to a
    # scratch file so running this test suite doesn't pollute it.
    report_file="$(mktemp)"
    export ASDF_DATA_DIR="$data_dir" TOOL_VERSIONS_FILE="$tool_versions" \
      DRY_RUN=false LT_REPORT_FILE="$report_file" LT_PLUGIN_TIMEOUT=1
  }
  cleanup() { rm -rf "$(dirname "$data_dir")" "$tool_versions" "$report_file"; }
  BeforeEach 'setup'
  AfterEach 'cleanup'

  Describe 'plugin already installed'
    It 'recognizes an exact-name match and does not re-add it'
      Mock asdf
        case "$1 $2" in
          "plugin update") exit 0 ;;
          "plugin list") printf 'python\n' ;;
          "plugin add") echo "UNEXPECTED ADD: $3" ;;
        esac
      End
      When run "$SCRIPT"
      The output should include 'Plugin already present: python'
      The output should not include 'UNEXPECTED ADD'
    End
  End

  Describe 'plugin not installed (prefix false-positive guard)'  # ---- 1
    It 'does not mistake "python-build" for an installed "python" plugin'
      Mock asdf
        case "$1 $2" in
          "plugin update") exit 0 ;;
          "plugin list") printf 'python-build\n' ;;
          "plugin add") echo "ADDED: $3" ;;
        esac
      End
      When run "$SCRIPT"
      The output should include 'Adding plugin: python'
      The output should include 'ADDED: python'
      The output should not include 'Plugin already present: python'
    End
  End

  Describe 'no plugins installed yet'
    It 'adds the plugin when `asdf plugin list` is empty (fresh asdf install)'
      Mock asdf
        case "$1 $2" in
          "plugin update") exit 0 ;;
          "plugin list") : ;;
          "plugin add") echo "ADDED: $3" ;;
        esac
      End
      When run "$SCRIPT"
      The output should include 'ADDED: python'
    End
  End

  Describe 'partial failure isolation (TASK-89)'  # ---- 2
    It 'still attempts every plugin even after one fails, then fails overall'
      printf 'nodejs lts\npython 3.12.13\n' > "$tool_versions"
      # sleep Mocked so retry()'s backoff between nodejs's 3 failing
      # attempts doesn't actually wait in this test.
      Mock sleep
        :
      End
      Mock asdf
        case "$1 $2" in
          "plugin update") exit 0 ;;
          "plugin list") : ;;
          "plugin add")
            case "$3" in
              nodejs) exit 1 ;;
              python) echo "ADDED: $3" ;;
            esac
            ;;
        esac
      End
      When run "$SCRIPT"
      The status should be failure
      The output should include 'ADDED: python'
      The error should include 'Failed to add plugin(s): nodejs'
    End
  End
End

# ======== 노트 ========
# 1 접두사 오탐 방지
#   설명: python-build가 있다고 python이 설치된 것으로 오판하면 안 된다. grep -qx의 정확 일치를 검증한다.
#   관련: scripts/install/02_install_plugins.sh
# 2 부분 실패 격리
#   설명: 한 플러그인이 실패해도 나머지를 시도하고 마지막에 전체를 실패시킨다.
#   관련: TASK-89

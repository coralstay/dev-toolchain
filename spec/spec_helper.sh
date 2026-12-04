# ---
# title: spec_helper
# description: 모든 shellspec 스펙이 공유하는 전역 설정과 헬퍼를 두는 파일
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-11-06'
# updated_date: '2026-11-06'
# ---
# [왜] 모든 spec 에 공통으로 걸 shellspec 설정(최소 버전 확인 등)을 한곳에 두려고. shellspec --init 이 만든 기본 틀을 따른다.
# [동작] 입력: shellspec 이 spec 을 불러오기 전 · 후 · 끝에 부르는 콜백 → 처리: precheck 에서 최소 버전(0.28.1) 확인, 나머지 콜백은 비어 있음 → 출력: 없음
# [확인] 이 파일을 쓰는 spec 전체(19개 파일, 228 예제)가 2026-12-04 sh · dash 에서 통과(TASK-180 Notes).
# [한계] 검사는 하지 않는다 — 각 spec 이 한다. 전역 셸 옵션(set -eu)은 켜지 않았다.
# shellcheck shell=sh

# Defining variables and functions here will affect all specfiles.
# Change shell options inside a function may cause different behavior,
# so it is better to set them here.
# set -eu

# This callback function will be invoked only once before loading specfiles.
spec_helper_precheck() {
  # Available functions: info, warn, error, abort, setenv, unsetenv
  # Available variables: VERSION, SHELL_TYPE, SHELL_VERSION
  : minimum_version "0.28.1"
}

# This callback function will be invoked after a specfile has been loaded.
spec_helper_loaded() {
  :
}

# This callback function will be invoked after core modules has been loaded.
spec_helper_configure() {
  # Available functions: import, before_each, after_each, before_all, after_all
  : import 'support/custom_matcher'
}

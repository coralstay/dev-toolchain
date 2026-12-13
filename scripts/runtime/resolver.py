# ---
# title: resolver
# description: version_spec·asdf_gateway·execution_verifier 를 기존 import 계약 100% 호환으로 재노출하는 파사드 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] 순수 버전 정렬 엔진(version_spec)·asdf 게이트웨이(asdf_gateway)·실행 검증기(execution_verifier)를
#   Humble Object(블라디미르 코리코프, 유닛 테스팅 단위 테스트 Ch.7)와 DIP(로버트 C. 마틴, 클린 소프트웨어),
#   PEP 484(https://peps.python.org/pep-0484/), PEP 544(https://peps.python.org/pep-0544/)로 분리하면서
#   기존 테스트의 `from runtime.resolver import ...` 호환성을 100% 유지한다.
# [동작] 입력: 기존 resolver 심볼 import → 처리: 하위 응집 모듈로 투명 재노출 → 출력: 동일 API 계약
# [확인] tests/test_runtime.py, tests/test_idempotency_and_properties.py, tests/test_advanced_quality.py 로 검증한다.
# [한계] 파사드 전용 모듈이며 신규 로직은 version_spec/asdf_gateway/execution_verifier 에 추가한다.
"""Backward-compatible facade re-exporting version_spec, asdf_gateway, and execution_verifier."""

from __future__ import annotations

from .asdf_gateway import (
    DEFAULT_ASDF_GATEWAY,
    AsdfCurrentEntry,
    AsdfGateway,
    SubprocessAsdfGateway,
    _run_asdf,
    asdf_current_in_dir,
    asdf_which_in_dir,
    ensure_runtime_installed,
    find_asdf_bin,
    list_all_installed,
    list_installed_versions,
    list_installed_versions_strict,
    resolve_version_spec,
)
from .errors import (
    AsdfCommandError,
    AsdfUnavailableError,
    VersionResolveError,
)
from .execution_verifier import (
    RUNTIME_PRIMARY_BIN,
    ExecutionVerifyContext,
    _resolve_user_path_bin,
    read_venv_python_version,
    verify_repo_execution,
    verify_repo_execution_with_gateway,
)
from .models import DetectedSignal, EffectiveRuntime
from .version_spec import (
    ParsedVersion,
    is_prerelease_suffix,
    parse_sortable_version,
    parse_version_spec_intent,
    select_latest_patch,
)

_parse_sortable_version = parse_sortable_version  # ---- 1

__all__ = [
    "DEFAULT_ASDF_GATEWAY",
    "RUNTIME_PRIMARY_BIN",
    "AsdfCommandError",
    "AsdfCurrentEntry",
    "AsdfGateway",
    "AsdfUnavailableError",
    "DetectedSignal",
    "EffectiveRuntime",
    "ExecutionVerifyContext",
    "ParsedVersion",
    "SubprocessAsdfGateway",
    "VersionResolveError",
    "_parse_sortable_version",
    "_resolve_user_path_bin",
    "_run_asdf",
    "asdf_current_in_dir",
    "asdf_which_in_dir",
    "ensure_runtime_installed",
    "find_asdf_bin",
    "is_prerelease_suffix",
    "list_all_installed",
    "list_installed_versions",
    "list_installed_versions_strict",
    "parse_sortable_version",
    "parse_version_spec_intent",
    "read_venv_python_version",
    "resolve_version_spec",
    "select_latest_patch",
    "verify_repo_execution",
    "verify_repo_execution_with_gateway",
]

# ======== 노트 ========
# 1 기존 속성 기반 테스트 호환용 내부 심볼 별칭(_parse_sortable_version)
#   설명: version_spec 분리 이전 `runtime.resolver._parse_sortable_version` 을 직접 참조하는
#   tests/test_idempotency_and_properties.py 호환 계약을 유지한다.
#   관련: scripts/runtime/version_spec.py, tests/test_idempotency_and_properties.py
#   개념: 하위 호환성, Facade

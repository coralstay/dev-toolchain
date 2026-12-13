# ---
# title: core
# description: dev-toolchain 전 도메인이 공유하는 제로-의존성 공통 커널(PEP 562 지연 재노출로 순수 리프 격리)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 __init__.py 가 모든 하위 모듈(atomic_io·process·paths)을 즉시 import 해 순수 리프 모듈
#   (`toolchain.core.errors`·`toolchain.core.paths`)을 import 할 때도 subprocess·fcntl·tempfile·signal 등
#   14개 모듈이 연쇄 로드됐다. PEP 562(https://peps.python.org/pep-0562/), 로버트 C. 마틴(클린 소프트웨어 CRP·SDP),
#   닐 포드(The Hard Parts Ch.7 Shared Kernel)에 따라 지연 재노출(__getattr__)로 순수 격리를 보장한다.
# [동작] 입력: `from toolchain.core import <symbol>` 또는 리프 서브모듈 import → 처리: 요청된 심볼이 속한
#   하위 모듈만 importlib 로 지연 로드 → 출력: 불필요한 I/O·subprocess 로드 없는 안정적 공통 커널 API
# [확인] tests/test_advanced_quality.py(test_ff04_zero_runtime_circular_imports_tarjan_scc,
#   test_ff06_shared_kernel_and_module_fan_out_limits) 및 tests/test_round2_regressions.py
#   (test_05_pure_leaf_lazy_imports_and_pure_core_paths)로 검증한다.
# [한계] core 계층은 workspace·runtime·audit 등 상위 도메인을 절대 역참조하지 않는다.
"""Zero-dependency shared kernel for dev-toolchain with PEP 562 lazy re-exports."""

from __future__ import annotations

import importlib

_EXPORT_TO_SUBMODULE: dict[str, str] = {
    "CLI_VERSION": "process",
    "DEFAULT_OWNER_PATTERNS": "paths",
    "OWNERS": "ownership",
    "ManifestError": "errors",
    "RepoManifestRow": "ownership",
    "ToolchainError": "errors",
    "TsvRecord": "tsv",
    "WorkspacePaths": "paths",
    "atomic_replace_symlink": "atomic_io",
    "atomic_write_text": "atomic_io",
    "env_timeout": "process",
    "file_lock": "atomic_io",
    "is_case_insensitive_filesystem": "paths",
    "is_path_within": "paths",
    "is_quarantined_bak_path": "paths",
    "load_repo_manifest_rows": "ownership",
    "load_repo_owners": "ownership",
    "load_repo_rows": "ownership",
    "read_tsv_records": "tsv",
    "read_tsv_rows": "tsv",
    "redact_url_userinfo": "paths",
    "relative_path_segments": "paths",
    "render_tsv_manifest": "tsv",
    "resolve_confined_path": "paths",
    "resolve_default_repo_root": "paths",
    "resolve_owner": "ownership",
    "resolve_xdg_dir": "paths",
    "run_bounded": "process",
    "run_captured": "process",
    "run_with_clean_sigpipe": "process",
    "validate_safe_relative_path": "paths",
    "validate_tsv_cell": "tsv",
}

__all__ = [
    "CLI_VERSION",
    "DEFAULT_OWNER_PATTERNS",
    "OWNERS",
    "ManifestError",
    "RepoManifestRow",
    "ToolchainError",
    "TsvRecord",
    "WorkspacePaths",
    "atomic_replace_symlink",
    "atomic_write_text",
    "env_timeout",
    "file_lock",
    "is_case_insensitive_filesystem",
    "is_path_within",
    "is_quarantined_bak_path",
    "load_repo_manifest_rows",
    "load_repo_owners",
    "load_repo_rows",
    "read_tsv_records",
    "read_tsv_rows",
    "redact_url_userinfo",
    "relative_path_segments",
    "render_tsv_manifest",
    "resolve_confined_path",
    "resolve_default_repo_root",
    "resolve_owner",
    "resolve_xdg_dir",
    "run_bounded",
    "run_captured",
    "run_with_clean_sigpipe",
    "validate_safe_relative_path",
    "validate_tsv_cell",
]


def __getattr__(name: str) -> object:
    submodule_name = _EXPORT_TO_SUBMODULE.get(name)
    if submodule_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    submodule = importlib.import_module(f".{submodule_name}", __name__)  # ---- 1
    value = getattr(submodule, name)
    globals()[name] = value
    return value


# ======== 노트 ========
# 1 PEP 562 지연 재노출로 순수 리프 모듈 격리
#   설명: `toolchain.core.errors` 나 `toolchain.core.paths` 같은 순수 리프 import 시
#   subprocess·fcntl·tempfile·signal 이 연쇄 로드되지 않도록 요청된 심볼의 서브모듈만 로드한다.
#   관련: PEP 562, tests/test_round2_regressions.py (test_05_pure_leaf_lazy_imports_and_pure_core_paths)
#   개념: 지연 로딩, Shared Kernel 격리

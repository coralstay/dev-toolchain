# ---
# title: patcher
# description: patch_planner·patch_applier·draft_handoff 를 기존 import·키워드 계약 100% 호환으로 노출하는 파사드 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 파사드가 `env` 키워드 파라미터를 `runtime_env` 로 변경해 호출자 호환을 깨뜨렸고,
#   `_coerce_patch_options` 가 `only_repos=None` 크래시·단일 문자열 `'app'` 문자 분할·`actor=None` -> `'None'`
#   무검증 강제 변환 결함을 가졌으며 `__all__` 에서 공개 초안 함수를 누락했다.
#   마틴 파울러(리팩터링 2판 Ch.6 Change Function Declaration · Introduce Parameter Object),
#   ISO/IEC 25010:2023(https://www.iso.org/standard/78176.html), PEP 484(https://peps.python.org/pep-0484/),
#   읽기 쉬운 코드(Ch.2-3), 스티브 맥코넬(Code Complete 2 Ch.8 입력 방벽)에 따라 보강한다.
# [동작] 입력: 기존 plan_runtime_patches(reports, env, ...) / apply_patch_plan 호출 → 처리: actor·only_repos
#   엄격 검증·정규화 후 하위 모듈 위임 → 출력: PatchPlanItem 목록
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py, tests/test_round2_regressions.py 로 검증한다.
# [한계] 파사드 모듈 전용이며 실제 계획·잠금 병합·초안 생성은 하위 모듈에 위임한다.
"""Backward-compatible facade for patch_planner, patch_applier, and draft_handoff."""

from __future__ import annotations

from collections.abc import Iterable

from .draft_handoff import (
    current_git_branch,
    find_existing_runtime_draft,
    try_create_draft,
)
from .inheritance_resolver import RuntimeEnv
from .models import PatchOptions, PatchPlanItem, RepoRuntimeReport
from .patch_applier import apply_patch_plan
from .patch_planner import (
    VALID_ACTORS,
    matches_only_filter,
    plan_multi_runtime_patches,
)

_LEGACY_OPTION_KEYS = frozenset(
    {"actor", "only_repos", "force_all", "allow_inherited", "manifest_only", "update_global"}
)


def _validate_actor(raw_actor: object) -> str:
    if not isinstance(raw_actor, str):
        raise TypeError(
            f"actor must be a str in {VALID_ACTORS}, got {type(raw_actor).__name__}"
        )
    if raw_actor not in VALID_ACTORS:
        raise ValueError(
            f"유효하지 않은 actor 입니다: {raw_actor!r} (허용: {', '.join(VALID_ACTORS)})"
        )
    return raw_actor


def _normalize_only_repos(raw_only: object) -> tuple[str, ...]:
    if raw_only is None:
        return ()
    if isinstance(raw_only, (str, bytes)):
        raise TypeError(
            "only_repos must be an iterable of repository paths, not a bare str or bytes"
        )
    if not isinstance(raw_only, Iterable):
        raise TypeError(
            f"only_repos must be an iterable of str or None, got {type(raw_only).__name__}"
        )
    normalized: list[str] = []
    for entry in raw_only:
        if not isinstance(entry, str):
            raise TypeError(f"only_repos items must be str, got {type(entry).__name__}")
        normalized.append(entry)
    return tuple(normalized)


def _coerce_patch_options(
    options: PatchOptions | None,
    legacy_kwargs: dict[str, object],
) -> PatchOptions:
    unknown_keys = set(legacy_kwargs) - _LEGACY_OPTION_KEYS
    if unknown_keys:
        unknown_names = ", ".join(sorted(unknown_keys))
        raise TypeError(
            f"plan_runtime_patches() got unexpected keyword argument(s): {unknown_names}"
        )
    base = options or PatchOptions()
    raw_actor = legacy_kwargs.get("actor", base.actor)
    raw_only = legacy_kwargs.get("only_repos", base.only_repos)
    return PatchOptions(  # ---- 1
        actor=_validate_actor(raw_actor),
        only_repos=_normalize_only_repos(raw_only),
        force_all=bool(legacy_kwargs.get("force_all", base.force_all)),
        allow_inherited=bool(legacy_kwargs.get("allow_inherited", base.allow_inherited)),
        manifest_only=bool(legacy_kwargs.get("manifest_only", base.manifest_only)),
        update_global=bool(legacy_kwargs.get("update_global", base.update_global)),
    )


def plan_runtime_patches(
    reports: list[RepoRuntimeReport],
    env: RuntimeEnv,
    runtime: str,
    target_version: str,
    options: PatchOptions | None = None,
    **legacy_kwargs: object,
) -> list[PatchPlanItem]:
    """Compute deterministic patch plan honoring decision-25 ownership boundaries."""
    resolved_options = _coerce_patch_options(options, legacy_kwargs)
    return plan_multi_runtime_patches(
        reports,
        env,
        [(runtime, target_version)],
        resolved_options,
    )


_matches_only = matches_only_filter
_current_git_branch = current_git_branch
_find_existing_runtime_draft = find_existing_runtime_draft
_try_create_draft = try_create_draft

__all__ = [
    "VALID_ACTORS",
    "PatchOptions",
    "_current_git_branch",
    "_find_existing_runtime_draft",
    "_matches_only",
    "_try_create_draft",
    "apply_patch_plan",
    "current_git_branch",
    "find_existing_runtime_draft",
    "matches_only_filter",
    "plan_multi_runtime_patches",
    "plan_runtime_patches",
    "try_create_draft",
]

# ======== 노트 ========
# 1 레거시 키워드 인자 엄격 방벽 검증
#   설명: `only_repos="app"` 이 `('a', 'p', 'p')` 로 쪼개지거나 `actor=None` 이 `'None'` 으로
#   변환되는 무음 버그를 막기 위해 타입과 허용 actor 집합을 경계에서 즉시 검증한다.
#   관련: tests/test_round2_regressions.py (test_06_facade_env_keyword_safe_coercion_and_complete_all)
#   개념: 입력 방벽, 하위 호환성

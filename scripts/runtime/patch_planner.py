# ---
# title: patch_planner
# description: 저장소 .tool-versions 패치 계획 수립·엄격 --only 필터·다중 런타임 누적 병합·decision-25 담당 경계 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 patch_planner.py 는 전역 SSOT 담당자를 `"antigravity"` 로 Fail-Open 폴백해 ManifestError 나
#   미등록 경로에서 decision-25 를 우회했고, .tool-versions 심링크 경계를 검증하지 않아 드라이런 비밀 유출(CWE-59)을
#   허용했다. 닐 포드(The Hard Parts Ch.3·7 SSOT), 톰 롱(굳코드 배드코드 Ch.4 Fail-Closed), OWASP ASVS v5.0,
#   NIST SP 800-218 SSDF PW.1/PW.2, CWE-59, clig.dev Safety, decision-25 에 따라 Fail-Closed 로 보강한다.
# [동작] 입력: RepoRuntimeReport 목록 · RuntimeEnv · (런타임, 목표 버전) 목록 · PatchOptions → 처리: 엄격
#   --only 매칭, 저장소별 가상 버퍼 누적 변환, ownership SSOT 기반 decision-25 담당 경계 판정 → 출력: PatchPlanItem 목록
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py(MT-06/EC-30),
#   tests/test_round2_regressions.py 로 검증한다.
# [한계] 계획 수립 전용 계층이며 파일시스템 쓰기나 backlog CLI 호출은 patch_applier/draft_handoff 에 위임한다.
"""Deterministic runtime patch planner with strict --only filtering and cumulative diffs."""

from __future__ import annotations

import os

from toolchain.core.errors import ManifestError
from toolchain.core.ownership import NULL_OWNER, OWNERS, load_repo_owners, resolve_owner

from .inheritance_resolver import RuntimeEnv
from .models import (
    PatchAction,
    PatchOptions,
    PatchPlanItem,
    RepoRuntimeReport,
    RuntimeScope,
)
from .signal_detector import is_actionable_detection
from .tool_versions import (
    build_unified_diff,
    set_runtime_version,
    verify_tool_versions_confinement,
)

VALID_ACTORS: tuple[str, ...] = (
    *(owner for owner in OWNERS if owner != NULL_OWNER),
    "all",
)


def matches_only_filter(report: RepoRuntimeReport, only_filters: tuple[str, ...]) -> bool:
    """Strict --only matching: exact rel_path, exact basename, or exact abs/realpath (EC-30)."""
    if not only_filters:
        return True
    report_real = os.path.realpath(report.abs_path)
    report_basename = os.path.basename(report.rel_path)
    for repo_filter in only_filters:
        normalized_filter = repo_filter.rstrip("/")
        if normalized_filter in (report.rel_path, report_basename):
            return True
        filter_abs_path = os.path.abspath(os.path.expanduser(repo_filter))
        if report.abs_path == filter_abs_path or report_real == os.path.realpath(filter_abs_path):
            return True
    return False


def _resolve_global_ssot_owner(env: RuntimeEnv) -> str:
    """Resolve owner of global SSOT .tool-versions from workspace/repos.tsv (fail-closed unknown)."""
    try:
        owners = load_repo_owners(env.repos_tsv)
    except ManifestError:
        return "unknown"
    return resolve_owner(env.githubs_root, owners, env.global_tool_versions)  # ---- 1


def _read_text_with_overlay(
    tool_versions_path: str,
    virtual_contents: dict[str, str],
    *,
    allowed_root: str | None = None,
) -> tuple[str | None, str | None]:
    """Return (content, error_message) after verifying symlink/.bak confinement, overlay, then disk."""
    effective_root = allowed_root or os.path.dirname(os.path.abspath(tool_versions_path))
    try:
        canonical = verify_tool_versions_confinement(tool_versions_path, effective_root)
    except PermissionError as exc:
        return None, str(exc)
    if canonical in virtual_contents:  # ---- 2
        return virtual_contents[canonical], None
    if not os.path.isfile(canonical):
        return "", None
    try:
        with open(canonical, encoding="utf-8") as tool_versions_file:
            return tool_versions_file.read(), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f".tool-versions 읽기 실패: {exc}"


def _store_virtual_content(
    tool_versions_path: str,
    new_content: str,
    virtual_contents: dict[str, str],
    *,
    allowed_root: str | None = None,
) -> None:
    effective_root = allowed_root or os.path.dirname(os.path.abspath(tool_versions_path))
    canonical = verify_tool_versions_confinement(tool_versions_path, effective_root)
    virtual_contents[canonical] = new_content


def _make_global_plan_item(
    global_path: str,
    owner: str,
    action: str,
    runtime_version: tuple[str, str | None, str],
    reason: str,
    *,
    new_content: str | None = None,
    diff: str = "",
) -> PatchPlanItem:
    runtime, old_version, target_version = runtime_version
    return PatchPlanItem(
        rel_path="(global SSOT)",
        abs_path=os.path.dirname(os.path.abspath(global_path)),
        tool_versions_path=global_path,
        owner=owner,
        action=action,
        runtime=runtime,
        old_version=old_version,
        new_version=target_version,
        reason=reason,
        new_content=new_content,
        diff=diff,
    )


def _plan_global_ssot_item(
    env: RuntimeEnv,
    runtime: str,
    target_version: str,
    actor: str,
    virtual_contents: dict[str, str],
) -> PatchPlanItem:
    global_path = env.global_tool_versions
    global_dir = os.path.dirname(os.path.abspath(global_path))
    global_owner = _resolve_global_ssot_owner(env)
    if global_owner in ("unknown", NULL_OWNER) and actor != "all":
        return _make_global_plan_item(
            global_path,
            "unknown",
            PatchAction.SKIP_OWNER.value,
            (runtime, None, target_version),
            f"전역 SSOT 소유권 미확인(unknown, actor={actor}) — decision-25 fail-closed 차단",
        )
    old_text, read_error = _read_text_with_overlay(
        global_path, virtual_contents, allowed_root=global_dir
    )
    if read_error is not None or old_text is None:
        return _make_global_plan_item(
            global_path,
            global_owner,
            PatchAction.ERROR.value,
            (runtime, None, target_version),
            read_error or "전역 SSOT 읽기 실패",
        )
    new_text, old_version = set_runtime_version(old_text, runtime, target_version)
    if old_version == target_version:
        return _make_global_plan_item(
            global_path,
            global_owner,
            PatchAction.NOOP.value,
            (runtime, old_version, target_version),
            "전역 SSOT 가 이미 목표 버전으로 고정됨",
        )
    diff = build_unified_diff(old_text, new_text, "dev-toolchain/.tool-versions")
    if actor not in (global_owner, "all"):
        return _make_global_plan_item(
            global_path,
            global_owner,
            PatchAction.SKIP_OWNER.value,
            (runtime, old_version, target_version),
            f"전역 SSOT 담당은 {global_owner} (actor={actor}) — 직접 수정 차단",
            diff=diff,
        )
    _store_virtual_content(global_path, new_text, virtual_contents, allowed_root=global_dir)
    action = PatchAction.UPDATE.value if old_version is not None else PatchAction.ADD.value
    return _make_global_plan_item(
        global_path,
        global_owner,
        action,
        (runtime, old_version, target_version),
        "전역 SSOT .tool-versions 갱신",
        new_content=new_text,
        diff=diff,
    )


def _make_repo_plan_item(
    report: RepoRuntimeReport,
    tool_versions_path: str,
    action: str,
    runtime: str,
    old_version: str | None,
    target_version: str,
    reason: str,
) -> PatchPlanItem:
    return PatchPlanItem(
        rel_path=report.rel_path,
        abs_path=report.abs_path,
        tool_versions_path=tool_versions_path,
        owner=report.owner,
        action=action,
        runtime=runtime,
        old_version=old_version,
        new_version=target_version,
        reason=reason,
    )


def _evaluate_repo_skip_or_noop(
    report: RepoRuntimeReport,
    tool_versions_path: str,
    runtime: str,
    target_version: str,
    options: PatchOptions,
) -> PatchPlanItem | None:
    if not report.exists:
        return _make_repo_plan_item(
            report,
            tool_versions_path,
            PatchAction.SKIP_MISSING.value,
            runtime,
            None,
            target_version,
            "저장소 디렉터리 없음",
        )
    is_declared = runtime in report.declared
    is_detected = is_actionable_detection(
        report.detected.get(runtime),
        runtime,
        report.ignored_runtimes,
        manifest_only=options.manifest_only,
    )
    if not options.force_all and not is_declared and not is_detected:
        return _make_repo_plan_item(
            report,
            tool_versions_path,
            PatchAction.SKIP_UNUSED.value,
            runtime,
            None,
            target_version,
            f"{runtime} 미사용/무시 및 미선언",
        )
    effective_runtime = report.effective.get(runtime)
    if (
        options.allow_inherited
        and not is_declared
        and effective_runtime is not None
        and effective_runtime.scope == RuntimeScope.INHERITED
        and effective_runtime.version == target_version
    ):
        return _make_repo_plan_item(
            report,
            tool_versions_path,
            PatchAction.NOOP.value,
            runtime,
            effective_runtime.version,
            target_version,
            f"상위 상속 일치 ({effective_runtime.source})",
        )
    old_declared = report.declared.get(runtime)
    if old_declared == target_version:
        return _make_repo_plan_item(
            report,
            tool_versions_path,
            PatchAction.NOOP.value,
            runtime,
            old_declared,
            target_version,
            "이미 목표 버전으로 고정됨",
        )
    return None


def _plan_repo_content_change(
    report: RepoRuntimeReport,
    tool_versions_path: str,
    runtime: str,
    target_version: str,
    old_text: str,
    actor: str,
) -> PatchPlanItem:
    new_text, old_version = set_runtime_version(old_text, runtime, target_version)
    diff = build_unified_diff(old_text, new_text, f"{report.rel_path}/.tool-versions")
    if actor not in ("all", report.owner):
        owner_reason = (
            f"타 담당({report.owner}) — decision-25 에 따라 직접 수정 차단, "
            "backlog draft 대상"
        )
        return PatchPlanItem(
            rel_path=report.rel_path,
            abs_path=report.abs_path,
            tool_versions_path=tool_versions_path,
            owner=report.owner,
            action=PatchAction.SKIP_OWNER.value,
            runtime=runtime,
            old_version=old_version,
            new_version=target_version,
            reason=owner_reason,
            diff=diff,
        )
    action = PatchAction.UPDATE.value if old_version is not None else PatchAction.ADD.value
    reason = (
        f"로컬 핀 변경 ({old_version} -> {target_version})"
        if old_version is not None
        else f"{runtime} 감지/요청 — 로컬 핀 신규 추가 ({target_version})"
    )
    return PatchPlanItem(
        rel_path=report.rel_path,
        abs_path=report.abs_path,
        tool_versions_path=tool_versions_path,
        owner=report.owner,
        action=action,
        runtime=runtime,
        old_version=old_version,
        new_version=target_version,
        reason=reason,
        new_content=new_text,
        diff=diff,
    )


def _plan_single_repo_item(
    report: RepoRuntimeReport,
    runtime: str,
    target_version: str,
    options: PatchOptions,
    virtual_contents: dict[str, str],
) -> PatchPlanItem:
    tool_versions_path = os.path.join(report.abs_path, ".tool-versions")
    shortcut = _evaluate_repo_skip_or_noop(
        report, tool_versions_path, runtime, target_version, options
    )
    if shortcut is not None:
        return shortcut

    old_text, read_error = _read_text_with_overlay(
        tool_versions_path, virtual_contents, allowed_root=report.abs_path
    )
    if read_error is not None or old_text is None:
        return _make_repo_plan_item(
            report,
            tool_versions_path,
            PatchAction.ERROR.value,
            runtime,
            report.declared.get(runtime),
            target_version,
            read_error or ".tool-versions 읽기 실패",
        )

    plan_item = _plan_repo_content_change(
        report, tool_versions_path, runtime, target_version, old_text, options.actor
    )
    if plan_item.new_content is not None:
        _store_virtual_content(
            tool_versions_path,
            plan_item.new_content,
            virtual_contents,
            allowed_root=report.abs_path,
        )
    return plan_item


def plan_multi_runtime_patches(
    reports: list[RepoRuntimeReport],
    env: RuntimeEnv,
    runtime_targets: list[tuple[str, str]],
    options: PatchOptions,
) -> list[PatchPlanItem]:
    """Plan patches for runtimes while accumulating virtual file contents across steps."""
    items: list[PatchPlanItem] = []
    virtual_contents: dict[str, str] = {}
    global_real = os.path.realpath(env.global_tool_versions)

    for runtime, target_version in runtime_targets:
        if options.update_global:
            items.append(
                _plan_global_ssot_item(
                    env, runtime, target_version, options.actor, virtual_contents
                )
            )
        for report in reports:
            if not matches_only_filter(report, options.only_repos):
                continue
            tool_versions_path = os.path.join(report.abs_path, ".tool-versions")
            if os.path.realpath(tool_versions_path) == global_real:
                continue
            items.append(
                _plan_single_repo_item(
                    report, runtime, target_version, options, virtual_contents
                )
            )
    return items


# ======== 노트 ========
# 1 전역 SSOT 담당 동적 판정(decision-25 SSOT)
#   설명: 전역 .tool-versions 의 소유자를 `"antigravity"` 로 하드코딩하지 않고 workspace/repos.tsv
#   소유권 SSOT 에서 실시간 조회해 담당 변경 시에도 decision-25 경계가 유지된다.
#   관련: scripts/toolchain/core/ownership.py, tests/test_round2_regressions.py (test_09)
#   개념: SSOT, 소유권 경계
# 2 다중 런타임 패치용 누적 가상 버퍼(overlay)
#   설명: `--sync-global` 처럼 한 저장소에서 여러 런타임을 연속 갱신할 때 디스크를 바꾸지 않고
#   직전 패치 결과를 메모리 버퍼에 누적해 dry-run diff 와 실제 apply 결과가 일치하도록 한다.
#   관련: tests/test_advanced_quality.py (test_mt06_sync_global_dry_run_diff_equals_actual_apply_diff)
#   개념: 누적 오버레이, Dry-Run 동치

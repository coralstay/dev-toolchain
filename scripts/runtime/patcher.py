# ---
# title: patcher
# description: 저장소별 .tool-versions 패치 계획 수립, decision-25 담당 경계 차단, 원자적 적용 및 선택적 초안 생성 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 여러 저장소의 런타임 패치를 일괄 올릴 때, 미리보기 없이 덮어쓰거나 타 에이전트 담당 저장소(decision-25)를
#   실수로 수정하면 충돌과 주석 유실이 발생한다. 계획(dry-run)과 적용(apply)을 분리하고 담당 경계를 코드로 강제해야 한다.
# [동작] 입력: RepoRuntimeReport 목록 · (런타임, 목표 버전) · actor · 옵션 → 처리: 대상 선별, owner 일치 검증,
#   # @oss 주석 보존 diff 생성, --apply 시 원자적 쓰기, 선택적 --create-drafts 시 backlog draft 생성 → 출력: PatchPlanItem 목록
# [확인] tests/test_runtime.py 에서 dry-run 무변경, apply 주석 보존, owner 차단, --create-drafts 안전 분기를 검증한다.
# [한계] 자동 git commit/push 는 의도적으로 수행하지 않으며, 타 담당 저장소가 task/* 브랜치에 머물러 있을 때는
#   활성 브랜치를 보호하기 위해 자동 draft 생성을 건너뛰고 worktree 수동 안내를 출력한다.
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import replace

from .detector import RuntimeEnv
from .models import PatchPlanItem, RepoRuntimeReport
from .tool_versions import atomic_write_text, build_unified_diff, set_runtime_version

VALID_ACTORS = ("antigravity", "claude", "claude-other", "all")


def _matches_only(report: RepoRuntimeReport, only_filters: tuple[str, ...]) -> bool:
    if not only_filters:
        return True
    rep_real = os.path.realpath(report.abs_path)
    for flt in only_filters:
        if flt == report.rel_path or flt in report.rel_path:
            return True
        flt_abs = os.path.abspath(os.path.expanduser(flt))
        if report.abs_path == flt_abs or rep_real == os.path.realpath(flt_abs):
            return True
    return False


def plan_runtime_patches(
    reports: list[RepoRuntimeReport],
    env: RuntimeEnv,
    runtime: str,
    target_version: str,
    *,
    actor: str = "antigravity",
    only_repos: tuple[str, ...] = (),
    force_all: bool = False,
    allow_inherited: bool = False,
    update_global: bool = False,
) -> list[PatchPlanItem]:
    """Compute deterministic patch plan honoring decision-25 ownership boundaries."""
    items: list[PatchPlanItem] = []

    if update_global:
        global_path = env.global_tool_versions
        old_text = ""
        if os.path.isfile(global_path):
            with open(global_path, encoding="utf-8") as fh:
                old_text = fh.read()
        new_text, old_ver = set_runtime_version(old_text, runtime, target_version)
        if old_ver == target_version:
            items.append(
                PatchPlanItem(
                    rel_path="(global SSOT)",
                    abs_path=os.path.dirname(global_path),
                    tool_versions_path=global_path,
                    owner="antigravity",
                    action="noop",
                    runtime=runtime,
                    old_version=old_ver,
                    new_version=target_version,
                    reason="전역 SSOT 가 이미 목표 버전으로 고정됨",
                )
            )
        elif actor not in ("antigravity", "all"):
            items.append(
                PatchPlanItem(
                    rel_path="(global SSOT)",
                    abs_path=os.path.dirname(global_path),
                    tool_versions_path=global_path,
                    owner="antigravity",
                    action="skip_owner",
                    runtime=runtime,
                    old_version=old_ver,
                    new_version=target_version,
                    reason=f"전역 SSOT 담당은 antigravity (actor={actor}) — 직접 수정 차단",
                    diff=build_unified_diff(old_text, new_text, "dev-toolchain/.tool-versions"),
                )
            )
        else:
            items.append(
                PatchPlanItem(
                    rel_path="(global SSOT)",
                    abs_path=os.path.dirname(global_path),
                    tool_versions_path=global_path,
                    owner="antigravity",
                    action="update" if old_ver is not None else "add",
                    runtime=runtime,
                    old_version=old_ver,
                    new_version=target_version,
                    reason="전역 SSOT .tool-versions 갱신",
                    new_content=new_text,
                    diff=build_unified_diff(old_text, new_text, "dev-toolchain/.tool-versions"),
                )
            )

    global_real = os.path.realpath(env.global_tool_versions)
    for report in reports:
        if not _matches_only(report, only_repos):
            continue

        tv_path = os.path.join(report.abs_path, ".tool-versions")
        if update_global and os.path.realpath(tv_path) == global_real:
            # Avoid duplicating the global SSOT row when --update-global already planned it.
            continue

        if not report.exists:
            items.append(
                PatchPlanItem(
                    rel_path=report.rel_path,
                    abs_path=report.abs_path,
                    tool_versions_path=tv_path,
                    owner=report.owner,
                    action="skip_missing",
                    runtime=runtime,
                    old_version=None,
                    new_version=target_version,
                    reason="저장소 디렉터리 없음",
                )
            )
            continue

        is_declared = runtime in report.declared
        is_detected = runtime in report.detected
        if not force_all and not is_declared and not is_detected:
            items.append(
                PatchPlanItem(
                    rel_path=report.rel_path,
                    abs_path=report.abs_path,
                    tool_versions_path=tv_path,
                    owner=report.owner,
                    action="skip_unused",
                    runtime=runtime,
                    old_version=None,
                    new_version=target_version,
                    reason=f"{runtime} 미사용 및 미선언",
                )
            )
            continue

        eff = report.effective.get(runtime)
        if (
            allow_inherited
            and not is_declared
            and eff is not None
            and eff.scope == "inherited"
            and eff.version == target_version
        ):
            items.append(
                PatchPlanItem(
                    rel_path=report.rel_path,
                    abs_path=report.abs_path,
                    tool_versions_path=tv_path,
                    owner=report.owner,
                    action="noop",
                    runtime=runtime,
                    old_version=eff.version,
                    new_version=target_version,
                    reason=f"상위 상속 일치 ({eff.source})",
                )
            )
            continue

        old_declared = report.declared.get(runtime)
        if old_declared == target_version:
            items.append(
                PatchPlanItem(
                    rel_path=report.rel_path,
                    abs_path=report.abs_path,
                    tool_versions_path=tv_path,
                    owner=report.owner,
                    action="noop",
                    runtime=runtime,
                    old_version=old_declared,
                    new_version=target_version,
                    reason="이미 목표 버전으로 고정됨",
                )
            )
            continue

        old_text = ""
        if os.path.isfile(tv_path):
            with open(tv_path, encoding="utf-8") as fh:
                old_text = fh.read()
        new_text, old_ver = set_runtime_version(old_text, runtime, target_version)
        diff = build_unified_diff(old_text, new_text, f"{report.rel_path}/.tool-versions")

        owner_allowed = actor == "all" or report.owner in (actor, "external")
        if not owner_allowed:
            items.append(
                PatchPlanItem(
                    rel_path=report.rel_path,
                    abs_path=report.abs_path,
                    tool_versions_path=tv_path,
                    owner=report.owner,
                    action="skip_owner",
                    runtime=runtime,
                    old_version=old_ver,
                    new_version=target_version,
                    reason=f"타 담당({report.owner}) — decision-25 에 따라 직접 수정 차단, backlog draft 대상",
                    diff=diff,
                )
            )
            continue

        action = "update" if old_ver is not None else "add"
        reason = (
            f"로컬 핀 변경 ({old_ver} -> {target_version})"
            if old_ver is not None
            else f"{runtime} 감지/요청 — 로컬 핀 신규 추가 ({target_version})"
        )
        items.append(
            PatchPlanItem(
                rel_path=report.rel_path,
                abs_path=report.abs_path,
                tool_versions_path=tv_path,
                owner=report.owner,
                action=action,
                runtime=runtime,
                old_version=old_ver,
                new_version=target_version,
                reason=reason,
                new_content=new_text,
                diff=diff,
            )
        )

    return items


def _current_git_branch(repo_path: str) -> str | None:
    if not os.path.exists(os.path.join(repo_path, ".git")):
        return None
    proc = subprocess.run(
        ["git", "-C", repo_path, "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def _try_create_draft(item: PatchPlanItem, actor: str, backlog_bin: str | None) -> str:
    """Create a backlog draft on main for a non-owned repo without touching active task branches."""
    config_path = os.path.join(item.abs_path, "backlog", "config.yml")
    if not os.path.isfile(config_path):
        return "backlog 미사용 저장소 — 담당자에게 수동 안내 필요"
    if not backlog_bin:
        return "backlog CLI 미발견 — 초안 생성 생략"

    branch = _current_git_branch(item.abs_path)
    if branch and branch not in ("main", "master"):
        return f"활성 브랜치({branch}) 보호를 위해 자동 초안 생성 보류 — main worktree 에서 생성 권장"

    title = f".tool-versions {item.runtime} 버전을 {item.new_version}으로 고정"
    desc = (
        f"## 배경 (Why)\n"
        f"`dev-toolchain runtime patch` 검사에서 이 저장소의 `{item.runtime}` 핀을 "
        f"`{item.old_version or '미지정'}` -> `{item.new_version}` 으로 정렬할 필요가 확인되었다.\n\n"
        f"## 제안 동작 (How)\n"
        f"- 기존 `# @oss` 주석과 다른 런타임 핀을 보존하면서 `.tool-versions` 에 "
        f"`{item.runtime} {item.new_version}` 을 반영한다.\n\n"
        f"## 완료 판정 기준 (Verify)\n"
        f"- [ ] #1 `.tool-versions` 에 `{item.runtime} {item.new_version}` 이 기록되고 "
        f"`dev-toolchain runtime check --runtime {item.runtime}` 에서 통과한다\n"
        f"- [ ] #2 `{item.runtime} {item.new_version}` 환경에서 기존 테스트·린트가 통과한다\n\n"
        f"*(decision-25 규약에 따라 `{actor}` 가 초안만 작성하고 코드·설정은 손대지 않음 — "
        f"담당 `{item.owner}` 에이전트가 검토·반영)*"
    )
    proc = subprocess.run(
        [
            backlog_bin,
            "draft",
            "create",
            title,
            "-l",
            f"runtime,{item.runtime},dev-toolchain",
            "-d",
            desc,
        ],
        cwd=item.abs_path,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return f"backlog draft create 실패: {(proc.stderr or proc.stdout).strip()}"
    first_line = (proc.stdout.strip().splitlines() or ["초안 생성 완료"])[0]
    return f"초안 생성됨 ({first_line})"


def apply_patch_plan(
    items: list[PatchPlanItem],
    *,
    dry_run: bool = True,
    actor: str = "antigravity",
    create_drafts: bool = False,
    backlog_bin: str | None = None,
) -> list[PatchPlanItem]:
    """Execute planned atomic writes (when dry_run=False) and optional backlog draft handoffs."""
    if dry_run:
        return list(items)

    resolved_backlog = backlog_bin or os.environ.get("DEV_TOOLCHAIN_BACKLOG_BIN") or shutil.which("backlog")
    results: list[PatchPlanItem] = []
    for item in items:
        if item.action in ("add", "update") and item.new_content is not None:
            atomic_write_text(item.tool_versions_path, item.new_content)
            results.append(item)
        elif item.action == "skip_owner" and create_drafts:
            status = _try_create_draft(item, actor, resolved_backlog)
            results.append(replace(item, draft_status=status))
        else:
            results.append(item)
    return results

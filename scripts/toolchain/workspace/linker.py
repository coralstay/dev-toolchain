# ---
# title: linker
# description: workspace/links.tsv 기준으로 심볼릭 링크를 POSIX 원자적으로 생성·교체하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 cmd_link --force 는 os.unlink() 후 os.symlink() 2단계 비원자 교체를 수행해 동시 명령 호출 시
#   ENOENT 공백과 SIGINT 시 영구 삭제 위험이 있었고(EC-06, CWE-367), 원시 문자열 상태로 분기했다.
#   POSIX.1-2024 rename(2) (https://pubs.opengroup.org/onlinepubs/9799919799/functions/rename.html),
#   닐 포드(The Hard Parts Ch.3 Connascence of Name)에 따라 LinkState 열거형과 무중단 교체로 유지한다.
# [동작] 입력: WorkspaceContext · dry_run · force → 처리: NOT-A-LINK 보호, WRONG-TARGET --force 게이트,
#   부모 디렉터리 생성 및 atomic_replace_symlink 적용 → 출력: 변경 계획 및 종료 코드(실패 시 1)
# [확인] tests/test_workspace.py, tests/test_advanced_quality.py(CON-04/PW-02)로 검증한다.
# [한계] 실제 파일·디렉터리(NOT-A-LINK)는 --force 에서도 절대 덮어쓰지 않고 오류로 보고한다(TASK-176 B1).
"""Atomic symlink reconciliation for workspace/links.tsv."""

from __future__ import annotations

import os
import sys

from toolchain.core.atomic_io import atomic_replace_symlink
from toolchain.core.paths import resolve_confined_path

from .manifests import load_links, print_planned_action
from .models import LinkState, WorkspaceContext
from .scanner import link_state


def _apply_single_link(
    link_path: str,
    desired_target: str,
    state: str,
    dry_run: bool,
) -> None:
    if state == LinkState.WRONG_TARGET:
        print_planned_action(f"rm {link_path}")
    parent_dir = os.path.dirname(link_path)
    if not os.path.isdir(parent_dir):
        print_planned_action(f"mkdir -p {parent_dir}")
        if not dry_run:
            os.makedirs(parent_dir, exist_ok=True)
    print_planned_action(f"ln -s {desired_target} {link_path}")
    if not dry_run:
        atomic_replace_symlink(link_path, desired_target)


def run_link(workspace_context: WorkspaceContext, dry_run: bool, force: bool) -> int:
    """Create missing links and atomically replace wrong targets when force=True."""
    failed_count = 0
    for scope, link_rel_path, manifest_target in load_links(workspace_context):
        scope_root = workspace_context.scope_root_dir(scope)
        try:
            link_path = resolve_confined_path(scope_root, link_rel_path, allow_leaf_symlink=True)
        except ValueError as exc:
            print(f"  ERROR         {scope} {link_rel_path}: {exc}", file=sys.stderr)
            failed_count += 1
            continue
        check_result = link_state(workspace_context, scope, link_rel_path, manifest_target)
        desired_target = workspace_context.from_manifest(manifest_target)
        if check_result.state == LinkState.OK:
            continue
        if check_result.state == LinkState.DANGLING:
            print(
                f"  DANGLING      {scope} {link_rel_path} -> {manifest_target} (링크는 맞음, 대상이 없음)"
            )
            continue
        if check_result.state == LinkState.NOT_A_LINK:  # ---- 1
            print(f"  NOT-A-LINK    {scope} {link_rel_path} (실제 파일·폴더라 그대로 둠)")
            failed_count += 1
            continue
        if check_result.state == LinkState.WRONG_TARGET and not force:  # ---- 2
            print(
                f"  WRONG-TARGET  {scope} {link_rel_path}: want {manifest_target} "
                f"got {check_result.detail} (--force 로 교체)"
            )
            failed_count += 1
            continue
        try:
            _apply_single_link(link_path, desired_target, check_result.state, dry_run)
        except OSError as exc:
            print(f"  ERROR         {scope} {link_rel_path}: {exc}", file=sys.stderr)
            failed_count += 1
    if failed_count:
        print(f"link: {failed_count}건을 고치지 못했습니다")
    return 1 if failed_count else 0


_LEGACY_EXPORTS: dict[str, object] = {"cmd_link": run_link}


def __getattr__(name: str) -> object:
    if name in _LEGACY_EXPORTS:
        return _LEGACY_EXPORTS[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["run_link"]


# ======== 노트 ========
# 1 실제 파일·폴더는 덮어쓰지 않음(TASK-176 B1)
#   설명: 링크 자리에 진짜 파일·폴더가 있으면 --force 여도 보고만 하고 실패로 센다.
#   사람이 만든 내용을 잃는 것보다 손으로 정리하게 두는 편이 안전하다.
#   관련: TASK-176 B1, tests/test_workspace.py (test_link_never_overwrites_real_file_even_with_force)
#   개념: 안전 경계, 비파괴 복원
# 2 대상이 다른 링크는 --force 일 때만 원자적 교체(TASK-176 B2)
#   설명: 다른 대상은 의도한 로컬 변경일 수 있으므로 기본은 보고만 하고, --force 일 때만
#   atomic_replace_symlink(임시 심링크 + POSIX os.replace)로 ENOENT 공백 없이 교체한다.
#   관련: TASK-176 B2, scripts/toolchain/core/atomic_io.py, tests/test_advanced_quality.py (CON-04)
#   개념: POSIX rename(2), 무중단 교체

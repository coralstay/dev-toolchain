# ---
# title: patch_applier
# description: fcntl.flock 잠금 하 재읽기·병합으로 Lost Update 를 방지하고 저장소별 오류를 격리해 패치를 적용하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 apply_patch_plan 은 계획 시점에 읽어 둔 본문을 잠금 없이 os.replace 해 두 프로세스가 서로 다른
#   런타임을 동시 패치할 때 선행 변경을 무음 덮어쓰기(Lost Update, CON-01)했고, 1개 저장소 쓰기 권한 오류에서
#   전체 배치가 원시 예외로 중단됐다(EC-07). 또한 _apply_locked_merge_write 가 target_path 를 3회 별도
#   realpath 해석해 CWE-367 심링크 교체 TOCTOU 창을 남겼고 저장소 밖 심링크·actor 소유권 불일치를
#   차단하지 않았다. 마틴 클레프만(DDIA Ch.7), 톰 롱(굳코드 배드코드 Ch.4 심층 방어), OWASP ASVS v5.0,
#   POSIX.1-2024 rename(2)/open(2) O_NOFOLLOW, CWE-59/367, decision-25 에 따라 보강한다.
# [동작] 입력: PatchPlanItem 목록 · dry_run · actor · create_drafts · backlog_bin → 처리: actor-owner
#   소유권 재검증, 배타 flock 하 단일 심링크/경계 검증 및 O_NOFOLLOW 재읽기 → set_runtime_version 병합 →
#   follow_symlink=False 단일 경로 원자 교체 → 출력: 적용 결과 PatchPlanItem 목록(오류 시 해당 항목만 error)
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py, tests/test_round5_regressions.py 로 검증한다.
# [한계] 동시성 병합은 동일 파일의 서로 다른 런타임 핀 변경을 100% 보존하며,
#   동일 런타임 동시 쓰기는 마지막 획득 프로세스가 최종 확정한다.
"""Lock-serialized, Lost-Update-free, fault-isolated patch applier for .tool-versions files."""

from __future__ import annotations

import os
import shutil
import stat
from dataclasses import replace

from toolchain.core.atomic_io import atomic_write_text as core_atomic_write_text
from toolchain.core.atomic_io import file_lock
from toolchain.core.ownership import NULL_OWNER

from .draft_handoff import try_create_draft
from .models import PatchAction, PatchPlanItem
from .tool_versions import set_runtime_version, verify_tool_versions_confinement


def _read_regular_nofollow(file_path: str) -> str:
    """Read UTF-8 text via O_NOFOLLOW so a symlink swap cannot redirect reads (CWE-367)."""
    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        file_descriptor = os.open(file_path, open_flags)
    except FileNotFoundError:
        return ""
    try:
        file_stat = os.fstat(file_descriptor)
        if not stat.S_ISREG(file_stat.st_mode):
            raise PermissionError(f"일반 파일이 아닌 대상은 패치할 수 없습니다: {file_path}")
    except Exception:
        os.close(file_descriptor)
        raise
    with os.fdopen(file_descriptor, "r", encoding="utf-8") as existing_file:
        return existing_file.read()


def _verify_actor_authorized(item: PatchPlanItem, actor: str) -> None:
    if actor == "all":
        return
    if item.owner in ("unknown", NULL_OWNER) or actor != item.owner:
        raise PermissionError(
            f"소유권 불일치로 쓰기 차단 (actor={actor}, owner={item.owner}, path={item.rel_path})"
        )


def _apply_locked_merge_write(item: PatchPlanItem, actor: str = "all") -> None:
    """Serialize read-modify-write under exclusive flock with single confined target path (CWE-59/367)."""
    _verify_actor_authorized(item, actor)
    target_path = item.tool_versions_path
    with file_lock(target_path, follow_symlink=False):  # ---- 1
        verified_path = verify_tool_versions_confinement(target_path, item.abs_path)
        current_text = _read_regular_nofollow(verified_path)
        if item.runtime and item.new_version:
            merged_content, _ = set_runtime_version(current_text, item.runtime, item.new_version)
        elif item.new_content is not None:
            merged_content = item.new_content
        else:
            return
        core_atomic_write_text(
            verified_path,
            merged_content,
            follow_symlink=False,
            preserve_mode=True,
            use_lock=False,
        )


def apply_patch_plan(
    items: list[PatchPlanItem],
    *,
    dry_run: bool = True,
    actor: str = "antigravity",
    create_drafts: bool = False,
    backlog_bin: str | None = None,
) -> list[PatchPlanItem]:
    """Execute planned atomic writes with ownership enforcement, fault isolation, and draft handoffs."""
    if dry_run:
        return list(items)

    resolved_backlog = (
        backlog_bin or os.environ.get("DEV_TOOLCHAIN_BACKLOG_BIN") or shutil.which("backlog")
    )
    results: list[PatchPlanItem] = []
    for plan_item in items:
        if (
            plan_item.action in (PatchAction.ADD, PatchAction.UPDATE)
            and plan_item.new_content is not None
        ):
            try:
                _apply_locked_merge_write(plan_item, actor=actor)
                results.append(plan_item)
            except (OSError, UnicodeDecodeError, ValueError) as exc:  # ---- 2
                results.append(
                    replace(
                        plan_item,
                        action=PatchAction.ERROR.value,
                        reason=f"적용 실패 ({plan_item.tool_versions_path}): {exc}",
                    )
                )
        elif plan_item.action == PatchAction.SKIP_OWNER and create_drafts:
            draft_status = try_create_draft(plan_item, actor, resolved_backlog)
            results.append(replace(plan_item, draft_status=draft_status))
        else:
            results.append(plan_item)
    return results


# ======== 노트 ========
# 1 배타 잠금 하 단일 경계 검증·O_NOFOLLOW 재읽기·follow_symlink=False 교체(CON-01, CWE-59/367)
#   설명: actor 소유권 재검증 후 잠금 안에서 .tool-versions 의 저장소 경계와 *.bak 차단을 1회만
#   해석·검증하고 O_NOFOLLOW 로 읽은 뒤 동일 verified_path 에 follow_symlink=False 로 원자 교체해
#   Lost Update 와 심링크 교체 TOCTOU 창을 함께 제거한다.
#   관련: scripts/toolchain/core/atomic_io.py, tests/test_advanced_quality.py (CON-01),
#         tests/test_round5_regressions.py
#   개념: Lost Update 방지, CWE-59, CWE-367
# 2 저장소 단위 I/O·보안 오류 격리(EC-07)
#   설명: 특정 저장소가 chmod 555·외부 탈출 심링크·소유권 불일치여도 전체 배치를 중단하지 않고 해당
#   항목만 PatchAction.ERROR 로 마킹해 나머지 저장소 반영과 요약 보고를 완료한다.
#   관련: tests/test_advanced_quality.py (test_ec07_and_ec32_chmod000_chmod555_and_invalid_utf8_no_traceback)
#   개념: 장애 격리

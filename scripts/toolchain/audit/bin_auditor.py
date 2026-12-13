# ---
# title: bin_auditor
# description: ~/githubs/bin 심링크 인덱스(BinLinkIndex) 수집 및 미등록·낡은 제외·README·OS 섀도잉 4단계 감사 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 bin_auditor.py 는 `_is_target_within_repo` 의 OR 판정과 `_audit_system_shadowing` 의 부분문자열
#   검사(`opensource/in-use in target_path`)로 심링크 탈출·섀도잉 탐지가 우회됐고(CWE-59), `bin/README.md`
#   손상 시 빈 목록으로 Fail-Open 했으며 `bin/*.bak` 을 포함했다. 닐 포드(The Hard Parts Ch.3·7, FF-03),
#   톰 롱(굳코드 배드코드 Ch.4), OWASP ASVS v5.0, CWE-22/59, quarantined-context-guard 에 따라 정비한다.
# [동작] 입력: githubs 루트·저장소 목록·tools-ignore.tsv 경로 → 처리: OSError 안전 BinLinkIndex 수집 →
#   후보 유형별(pyproject/repo/oss) 등록 판정 → 낡은 제외·README·OS 섀도잉 감사 → 출력: AuditReport
# [확인] tests/test_tools_audit.py, tests/test_advanced_quality.py
#   (test_mutation_tools_audit_ge_85_percent, test_mt07_audit_ignore_monotonicity),
#   tests/test_round2_regressions.py 로 검증한다.
# [한계] 읽기 전용 감사 모듈이며 파일시스템을 수정하지 않는다.
"""Four-phase reverse auditor for ~/githubs/bin hub coverage and hygiene."""

from __future__ import annotations

import os

from toolchain.core.paths import is_path_within, is_quarantined_bak_path

from .candidate_discovery import discover_candidates
from .models import (
    SYSTEM_BIN_DIRS,
    AuditFinding,
    AuditFindingCode,
    AuditReport,
    BinLinkIndex,
    Candidate,
    CandidateKind,
)
from .readme_parser import load_tools_ignore, parse_bin_readme_commands


def collect_bin_links(githubs_root: str) -> BinLinkIndex:
    """Return BinLinkIndex(targets_by_name, real_target_paths, rel_target_paths)."""
    bin_dir = os.path.join(githubs_root, "bin")
    bin_targets_by_name: dict[str, str] = {}
    bin_real_target_paths: set[str] = set()
    bin_rel_target_paths: set[str] = set()
    if not os.path.isdir(bin_dir):
        return BinLinkIndex(bin_targets_by_name, bin_real_target_paths, bin_rel_target_paths)

    try:
        entries = sorted(os.listdir(bin_dir))
    except OSError:
        return BinLinkIndex(bin_targets_by_name, bin_real_target_paths, bin_rel_target_paths)

    root_norm = os.path.normpath(githubs_root)
    root_real = os.path.realpath(githubs_root)
    for file_name in entries:
        full_path = os.path.join(bin_dir, file_name)
        if not os.path.islink(full_path) or is_quarantined_bak_path(full_path):
            continue
        try:
            raw_target = os.readlink(full_path)
        except OSError:
            continue
        joined_target = (
            raw_target
            if os.path.isabs(raw_target)
            else os.path.normpath(os.path.join(bin_dir, raw_target))
        )
        bin_targets_by_name[file_name] = joined_target
        if os.path.exists(full_path):
            bin_real_target_paths.add(os.path.realpath(full_path))
        norm_target = os.path.normpath(joined_target)
        if is_path_within(norm_target, root_norm, strict=True):
            bin_rel_target_paths.add(os.path.relpath(norm_target, root_norm))
        elif is_path_within(norm_target, root_real, strict=True):
            bin_rel_target_paths.add(os.path.relpath(norm_target, root_real))
    return BinLinkIndex(bin_targets_by_name, bin_real_target_paths, bin_rel_target_paths)


def _is_target_within_repo(target: str, githubs_root: str, repo_rel_path: str) -> bool:
    repo_abs = os.path.normpath(os.path.join(githubs_root, repo_rel_path))
    repo_real = os.path.realpath(repo_abs)
    if os.path.lexists(target):
        if not os.path.exists(target):
            return False
        target_real = os.path.realpath(target)
        return is_path_within(target_real, repo_real, strict=True)  # ---- 1
    return is_path_within(os.path.normpath(target), repo_abs, strict=True)


def _coerce_bin_link_index(
    bin_index_or_targets: BinLinkIndex | dict[str, str],
    bin_real_target_paths: set[str] | None,
    bin_rel_target_paths: set[str] | None,
) -> BinLinkIndex:
    if isinstance(bin_index_or_targets, BinLinkIndex):
        return bin_index_or_targets
    return BinLinkIndex(
        targets_by_name=bin_index_or_targets,
        real_target_paths=bin_real_target_paths if bin_real_target_paths is not None else set(),
        rel_target_paths=bin_rel_target_paths if bin_rel_target_paths is not None else set(),
    )


def _is_pyproject_in_bin(candidate: Candidate, githubs_root: str, bin_index: BinLinkIndex) -> bool:
    script_name = candidate.key.split(":", 1)[1]
    target = bin_index.targets_by_name.get(script_name)
    if target is None:
        return False
    return _is_target_within_repo(target, githubs_root, candidate.repo_rel)


def _is_repo_in_bin(candidate: Candidate, bin_index: BinLinkIndex) -> bool:
    if candidate.key in bin_index.rel_target_paths:
        return True
    if candidate.abs_path and os.path.exists(candidate.abs_path):
        return os.path.realpath(candidate.abs_path) in bin_index.real_target_paths
    return False


def _is_oss_in_bin(candidate: Candidate, githubs_root: str, bin_index: BinLinkIndex) -> bool:
    target = bin_index.targets_by_name.get(candidate.key)
    if (
        target is not None
        and candidate.repo_rel
        and _is_target_within_repo(target, githubs_root, candidate.repo_rel)
    ):
        return True
    if candidate.abs_path and os.path.exists(candidate.abs_path):
        return os.path.realpath(candidate.abs_path) in bin_index.real_target_paths
    return False


def is_candidate_in_bin(
    candidate: Candidate,
    githubs_root: str,
    bin_index: BinLinkIndex | dict[str, str],
    bin_real_target_paths: set[str] | None = None,
    bin_rel_target_paths: set[str] | None = None,
) -> bool:
    """Return True if candidate is exposed via ~/githubs/bin (BinLinkIndex or legacy 5-arg)."""
    resolved_index = _coerce_bin_link_index(bin_index, bin_real_target_paths, bin_rel_target_paths)
    if candidate.kind == CandidateKind.PYPROJECT:
        return _is_pyproject_in_bin(candidate, githubs_root, resolved_index)
    if candidate.kind == CandidateKind.REPO:
        return _is_repo_in_bin(candidate, resolved_index)
    if candidate.kind == CandidateKind.OSS:
        return _is_oss_in_bin(candidate, githubs_root, resolved_index)
    return False


def _audit_stale_ignores(
    ignores: dict[tuple[str, str], str],
    registered_keys: set[tuple[str, str]],
    seen_candidate_keys: set[tuple[str, str]],
) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    for (ignore_kind, ignore_key), reason in sorted(ignores.items()):
        entry_key = (ignore_kind, ignore_key)
        if entry_key in registered_keys:
            findings.append(
                AuditFinding(
                    code=AuditFindingCode.STALE_IGNORE.value,
                    kind=ignore_kind,
                    key=ignore_key,
                    detail=f"이미 ~/githubs/bin 에 등록된 항목이 tools-ignore.tsv 에 남아 있음 ({reason})",
                )
            )
        elif entry_key not in seen_candidate_keys:
            findings.append(
                AuditFinding(
                    code=AuditFindingCode.STALE_IGNORE.value,
                    kind=ignore_kind,
                    key=ignore_key,
                    detail=f"원본 후보가 더 이상 존재하지 않음 — tools-ignore.tsv 에서 제거하세요 ({reason})",
                )
            )
    return findings


def _audit_readme_sync(githubs_root: str, bin_targets_by_name: dict[str, str]) -> list[AuditFinding]:
    readme_path = os.path.join(githubs_root, "bin", "README.md")
    if not os.path.lexists(readme_path):
        return []
    documented_commands = parse_bin_readme_commands(readme_path)
    if documented_commands is None:
        return [
            AuditFinding(
                code=AuditFindingCode.README_UNREADABLE.value,
                kind="readme",
                key="bin/README.md",
                detail="bin/README.md 가 존재하지만 손상·비UTF-8·심링크·격리 경로(*.bak)로 읽을 수 없음",
            )
        ]
    findings: list[AuditFinding] = []
    actual_commands = set(bin_targets_by_name)
    for missing_command in sorted(actual_commands - documented_commands):
        findings.append(
            AuditFinding(
                code=AuditFindingCode.README_MISSING.value,
                kind="readme",
                key=missing_command,
                detail="~/githubs/bin 에 링크가 있으나 bin/README.md 목록에 빠져 있음",
            )
        )
    for extra_command in sorted(documented_commands - actual_commands):
        findings.append(
            AuditFinding(
                code=AuditFindingCode.README_EXTRA.value,
                kind="readme",
                key=extra_command,
                detail="bin/README.md 에 적혀 있으나 ~/githubs/bin 에 실제 심볼릭 링크가 없음",
            )
        )
    return findings


def _infer_oss_workspace_root(target_path: str) -> str | None:
    parent_real = os.path.realpath(os.path.dirname(target_path))
    marker = f"{os.sep}opensource{os.sep}in-use{os.sep}"
    marker_index = parent_real.find(marker)
    if marker_index == -1:
        return None
    candidate_root = parent_real[:marker_index] or os.sep
    if os.path.isdir(os.path.join(candidate_root, "bin")):
        return candidate_root
    return None


def _is_canonical_oss_target(target_path: str, githubs_root: str | None) -> bool:
    effective_root = githubs_root if githubs_root is not None else _infer_oss_workspace_root(target_path)
    if effective_root is None:
        return False
    root_real = os.path.realpath(effective_root)
    oss_in_use_real = os.path.join(root_real, "opensource", "in-use")
    parent_real = os.path.realpath(os.path.dirname(target_path))
    if not is_path_within(parent_real, oss_in_use_real, strict=True):
        return False
    if os.path.exists(target_path):
        target_real = os.path.realpath(target_path)
        if is_path_within(target_real, root_real, strict=True) and not is_path_within(
            target_real, oss_in_use_real, strict=True
        ):
            return False
    return True


def _audit_system_shadowing(
    bin_targets_by_name: dict[str, str],
    system_bin_dirs: tuple[str, ...],
    *,
    githubs_root: str | None = None,
) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    for command_name, target_path in sorted(bin_targets_by_name.items()):
        if _is_canonical_oss_target(target_path, githubs_root):  # ---- 2
            continue
        for system_dir in system_bin_dirs:
            system_command_path = os.path.join(system_dir, command_name)
            if os.path.exists(system_command_path):
                findings.append(
                    AuditFinding(
                        code=AuditFindingCode.SYSTEM_SHADOW.value,
                        kind="system",
                        key=command_name,
                        detail=(
                            f"자체 명령 {command_name} 이(가) OS 기본 명령({system_command_path})과 "
                            "전역 PATH 에서 충돌함"
                        ),
                    )
                )
                break
    return findings


def audit_workspace_bins(
    githubs_root: str,
    repo_rels: list[str],
    ignore_file: str,
    *,
    system_bin_dirs: tuple[str, ...] = SYSTEM_BIN_DIRS,
) -> AuditReport:
    """Run full reverse bin audit and return AuditReport(candidates, findings, registered_count, ignored_count)."""
    candidates = discover_candidates(githubs_root, repo_rels)
    ignores = load_tools_ignore(ignore_file)
    bin_index = collect_bin_links(githubs_root)

    findings: list[AuditFinding] = []
    registered_count = 0
    ignored_count = 0
    seen_candidate_keys: set[tuple[str, str]] = set()
    registered_keys: set[tuple[str, str]] = set()

    for candidate in candidates:
        candidate_key = (candidate.kind, candidate.key)
        seen_candidate_keys.add(candidate_key)
        if is_candidate_in_bin(candidate, githubs_root, bin_index):
            registered_count += 1
            registered_keys.add(candidate_key)
            continue
        if candidate_key in ignores:
            ignored_count += 1
            continue
        findings.append(
            AuditFinding(
                code=AuditFindingCode.UNREGISTERED.value,
                kind=candidate.kind,
                key=candidate.key,
                detail=(
                    f"~/githubs/bin 에 미등록 ({candidate.display_source}) — "
                    "bin/ 에 링크하거나 workspace/tools-ignore.tsv 에 제외 사유를 적으세요"
                ),
            )
        )

    findings.extend(_audit_stale_ignores(ignores, registered_keys, seen_candidate_keys))
    findings.extend(_audit_readme_sync(githubs_root, bin_index.targets_by_name))
    findings.extend(
        _audit_system_shadowing(
            bin_index.targets_by_name, system_bin_dirs, githubs_root=githubs_root
        )
    )
    return AuditReport(
        candidates=candidates,
        findings=findings,
        registered_count=registered_count,
        ignored_count=ignored_count,
    )


# ======== 노트 ========
# 1 심링크 대상의 strict 저장소 경계 검증
#   설명: ~/githubs/bin/<script> 가 같은 이름의 엉뚱한 저장소나 접두사가 비슷한 형제 저장소를
#   가리키지 않도록 is_path_within(..., strict=True) 으로 원본·실경로 양쪽의 소속을 확인한다.
#   관련: scripts/toolchain/core/paths.py, tests/test_tools_audit.py
#   개념: 경로 경계 불변식
# 2 SYSTEM_SHADOW 감사의 @oss 번들 예외
#   설명: `opensource/in-use/` 의 핀 고정 오픈소스 도구(예: vim)는 의도적으로 OS 기본
#   바이너리(/usr/bin/vim)를 대체하므로 자체 제작 명령만 OS 충돌(SYSTEM_SHADOW)로 경고한다.
#   관련: scripts/toolchain/audit/models.py (OSS_PATH_SEGMENT), tests/test_tools_audit.py
#   개념: 의도적 섀도잉 예외

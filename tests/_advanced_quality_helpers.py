# ---
# title: _advanced_quality_helpers
# description: test_advanced_quality 스위트 공용 격리 샌드박스·Git·Pairwise 생성 도우미
# authors: [coralstay, antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] test_advanced_quality.py 단일 모듈의 FF-06 임포트 팬아웃(>15)과 FF-03 중첩(>3)을 해소하기 위해
#   공용 경로·서브프로세스·Pairwise 생성 도우미를 응집된 내부 모듈로 분리한다.
#   참고: Building Evolutionary Architectures(Neal Ford 외, FF-03/FF-06), NIST SP 800-142.
# [동작] 입력: 격리 임시 디렉터리·요인 도메인 목록 → 처리: 스텁 실행 파일·클린 Git 환경·2-way Pairwise 커버링 배열 생성 →
#   출력: 재사용 가능한 경로·환경·조합 목록
# [확인] tests/test_advanced_quality.py 전체 스위트 및 arch-fitness.py 통과로 검증한다.
# [한계] 언더스코어 접두사 내부 모듈이므로 단독 unittest 수집 대상이 아니며 test_advanced_quality.py 를 통해 실행된다.
"""Shared sandbox, git, and 2-way pairwise test helpers for test_advanced_quality."""

from __future__ import annotations

import hashlib
import os
import random
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
INSTALL_SH = REPO_ROOT / "install.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall.sh"
OSS_SYNC_SH = SCRIPTS_DIR / "oss_sync.sh"
CONFIGURE_ENV_SH = SCRIPTS_DIR / "install" / "04_configure_shell_env.sh"
CLEAN_ENV_SH = SCRIPTS_DIR / "uninstall" / "03_clean_env_vars.sh"
LIB_SH = SCRIPTS_DIR / "lib.sh"
SYSTEM_PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from runtime.detector import RuntimeEnv  # noqa: E402

import workspace  # noqa: E402


def _make_exec(path: Path, body: str = "#!/bin/sh\necho ok\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _clean_git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "DRY_RUN"):
        env.pop(key, None)
    env.update(
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_TERMINAL_PROMPT="0",
    )
    if extra:
        env.update(extra)
    return env


def _git_run(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        env=_clean_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {repo_dir}: {completed.stderr}")
    return completed


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_runtime_env(root: Path, manifest: Path) -> RuntimeEnv:
    repo_root = root / "dev-tools" / "dev-toolchain"
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    return RuntimeEnv(
        repo_root=str(repo_root),
        githubs_root=str(root),
        home=str(home),
        manifest_dir=str(manifest),
        global_tool_versions=str(repo_root / ".tool-versions"),
    )


def _make_workspace_context(root: Path, home: Path, manifest: Path) -> workspace.WorkspaceContext:
    context = workspace.WorkspaceContext()
    context.root = str(root)
    context.home = str(home)
    context.manifest_dir = str(manifest)
    return context


def _collect_required_pairs(factors: list[list[Any]]) -> set[tuple[int, Any, int, Any]]:
    required_pairs: set[tuple[int, Any, int, Any]] = set()
    for first_index, first_domain in enumerate(factors):
        for second_index in range(first_index + 1, len(factors)):
            second_domain = factors[second_index]
            required_pairs.update(
                (first_index, first_val, second_index, second_val)
                for first_val in first_domain
                for second_val in second_domain
            )
    return required_pairs


def _row_pairs(candidate: tuple[Any, ...]) -> list[tuple[int, Any, int, Any]]:
    return [
        (first_index, candidate[first_index], second_index, candidate[second_index])
        for first_index in range(len(candidate))
        for second_index in range(first_index + 1, len(candidate))
    ]


def _pick_best_candidate(
    factors: list[list[Any]],
    required_pairs: set[tuple[int, Any, int, Any]],
    rng: random.Random,
) -> tuple[Any, ...]:
    seed_pairs = sorted(required_pairs, key=lambda item: (item[0], str(item[1]), item[2], str(item[3])))
    first_idx, first_val, second_idx, second_val = seed_pairs[0]
    best_row: tuple[Any, ...] | None = None
    best_gain = -1
    for _ in range(40):
        row = [rng.choice(domain) for domain in factors]
        row[first_idx] = first_val
        row[second_idx] = second_val
        candidate = tuple(row)
        gain = sum(1 for pair in _row_pairs(candidate) if pair in required_pairs)
        if gain > best_gain:
            best_gain = gain
            best_row = candidate
    assert best_row is not None
    return best_row


def _generate_pairwise(factors: list[list[Any]]) -> list[tuple[Any, ...]]:  # ---- 1
    """Deterministic greedy 2-way pairwise covering array generator (pure stdlib)."""
    required_pairs = _collect_required_pairs(factors)
    rows: list[tuple[Any, ...]] = []
    rng = random.Random(20261212)
    while required_pairs:
        best_row = _pick_best_candidate(factors, required_pairs, rng)
        rows.append(best_row)
        for pair in _row_pairs(best_row):
            required_pairs.discard(pair)
    return rows


# ======== 노트 ========
# 1 2-way Pairwise 생성기는 NIST SP 800-142 의 greedy 커버링 배열 생성 알고리즘을 순수 stdlib 로 구현한다.
#   참고: NIST SP 800-142 (Practical Combinatorial Testing), Building Evolutionary Architectures(FF-03).

# ---
# title: signal_detector
# description: git ls-files -z(core.quotepath=false) 및 폴백으로 저장소 런타임 신뢰도를 탐지하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 signal_detector.py 는 CC=13·축약어(FF-05)·위치 결합뿐 아니라 대소문자 변형(*.BAK/*.Bak)과
#   *.bak 대상 심링크를 통과시키는 격리 규칙 우회(CWE-59) 결함이 있었다. 닐 포드(Building Evolutionary
#   Architectures FF-03 · The Hard Parts Ch.3), 마틴 파울러(Extract Function), 톰 롱(굳코드 배드코드),
#   OWASP ASVS v5.0, CWE-59, quarantined-context-guard, Git `git-ls-files(1)` `-z` 규약에 따라 정비한다.
# [동작] 입력: 저장소 경로 및 max_samples → 처리: run_captured 기반 `git ls-files -z` 또는 제한 os.walk 후
#   DetectionBuckets 에 manifest > source > fixture 신뢰도 집계 → 출력: {런타임: DetectedSignal}
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py
#   (test_dif04_git_vs_nongit_non_ascii_paths, test_mt04_fixture_isolation_invariance)로 검증한다.
# [한계] 정적 파일명·확장자 기반 탐지라 확장자 없는 스크립트 본문의 런타임 호출은 추정하지 않는다.
"""Git NUL-safe and filesystem runtime signal detector with 3-tier confidence classification."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field

from toolchain.core.paths import is_quarantined_bak_path
from toolchain.core.process import run_captured

from .models import DetectedSignal, DetectionConfidence

SKIP_DIRS: frozenset[str] = frozenset(
    {".git", ".venv", "venv", "node_modules", "__pycache__", ".opensource", "target", "build"}
)
FIXTURE_DIRS: frozenset[str] = frozenset({"templates", "fixtures", "testdata"})

EXACT_MANIFEST_NAMES: dict[str, tuple[str, ...]] = {
    "pyproject.toml": ("python",),
    "requirements.txt": ("python",),
    "setup.py": ("python",),
    "setup.cfg": ("python",),
    "Pipfile": ("python",),
    "uv.lock": ("uv", "python"),
    "package.json": ("nodejs",),
    "tsconfig.json": ("nodejs",),
    "pnpm-lock.yaml": ("pnpm", "nodejs"),
    "pnpm-workspace.yaml": ("pnpm", "nodejs"),
    "pom.xml": ("java",),
    "build.gradle": ("java", "gradle"),
    "build.gradle.kts": ("java", "gradle"),
    "settings.gradle": ("gradle",),
    "settings.gradle.kts": ("gradle",),
    "gradlew": ("gradle",),
    "Cargo.toml": ("rust",),
    "go.mod": ("golang",),
}

SOURCE_EXT_RULES: dict[str, tuple[str, ...]] = {
    ".py": ("python",),
    ".java": ("java",),
    ".rs": ("rust",),
    ".go": ("golang",),
    ".ts": ("nodejs",),
    ".tsx": ("nodejs",),
    ".mjs": ("nodejs",),
    ".cjs": ("nodejs",),
}


@dataclass
class DetectionBuckets:
    """Named accumulator buckets replacing positional 3-tuple of identical dicts."""

    manifest: dict[str, list[str]] = field(default_factory=dict)
    source: dict[str, list[str]] = field(default_factory=dict)
    fixture: dict[str, list[str]] = field(default_factory=dict)

    def all_runtimes(self) -> list[str]:
        """Return sorted union of all runtimes seen across manifest, source, and fixture tiers."""
        return sorted(set(self.manifest) | set(self.source) | set(self.fixture))


def is_actionable_detection(
    signal: DetectedSignal | None,
    runtime: str,
    ignored_runtimes: tuple[str, ...],
    *,
    manifest_only: bool = False,
) -> bool:
    """Return True if a detected runtime signal should trigger findings or patching."""
    if signal is None or runtime in ignored_runtimes:
        return False
    if signal.confidence == DetectionConfidence.FIXTURE:
        return False
    if manifest_only:
        return signal.confidence == DetectionConfidence.MANIFEST
    return True


def _is_skipped_repo_path(file_rel_path: str, repo_path: str | None = None) -> bool:
    if not file_rel_path:
        return True
    path_parts = file_rel_path.replace("\\", "/").split("/")
    if any(part.lower().endswith(".bak") for part in path_parts):  # ---- 1
        return True
    dir_parts = path_parts[:-1]
    if any(part in SKIP_DIRS for part in dir_parts):
        return True
    return repo_path is not None and is_quarantined_bak_path(os.path.join(repo_path, file_rel_path))


def _list_git_tracked_files(repo_path: str) -> list[str] | None:
    if not os.path.exists(os.path.join(repo_path, ".git")):
        return None
    try:
        process_result = run_captured(  # ---- 2
            ["git", "-c", "core.quotepath=false", "-C", repo_path, "ls-files", "-z"],
            timeout_seconds=15,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return None
    if process_result.returncode != 0:
        return None
    return [
        entry
        for entry in process_result.stdout.split("\0")
        if not _is_skipped_repo_path(entry, repo_path)
    ]


def _walk_repo_files(repo_path: str) -> list[str]:
    found_files: list[str] = []
    for current_root, dir_names, file_names in os.walk(repo_path):
        dir_names[:] = [
            dir_name
            for dir_name in dir_names
            if dir_name not in SKIP_DIRS
            and not dir_name.lower().endswith(".bak")
            and not is_quarantined_bak_path(os.path.join(current_root, dir_name))
        ]
        rel_root = os.path.relpath(current_root, repo_path)
        for file_name in file_names:
            full_path = os.path.join(current_root, file_name)
            if file_name.lower().endswith(".bak") or is_quarantined_bak_path(full_path):
                continue
            file_rel_path = file_name if rel_root == "." else os.path.join(rel_root, file_name)
            found_files.append(file_rel_path)
    return found_files


def list_repo_files(repo_path: str) -> list[str]:
    """Return tracked files via NUL-delimited `git ls-files -z`, falling back to bounded os.walk."""
    git_files = _list_git_tracked_files(repo_path)
    if git_files is not None:
        return git_files
    return _walk_repo_files(repo_path)


def _classify_file_matches(base_name: str) -> tuple[set[str], set[str]]:
    manifest_matched: set[str] = set()
    source_matched: set[str] = set()
    if base_name in EXACT_MANIFEST_NAMES:
        manifest_matched.update(EXACT_MANIFEST_NAMES[base_name])
    elif base_name.startswith("requirements-") and base_name.endswith(".txt"):
        manifest_matched.add("python")
    else:
        _, extension = os.path.splitext(base_name)
        if extension in SOURCE_EXT_RULES:
            source_matched.update(SOURCE_EXT_RULES[extension])
    return manifest_matched, source_matched


def _record_runtime_hits(
    file_rel_path: str,
    in_fixture: bool,
    manifest_matched: set[str],
    source_matched: set[str],
    buckets: DetectionBuckets,
) -> None:
    for runtime in manifest_matched:
        target_bucket = buckets.fixture if in_fixture else buckets.manifest
        target_bucket.setdefault(runtime, []).append(file_rel_path)
    for runtime in source_matched:
        target_bucket = buckets.fixture if in_fixture else buckets.source
        target_bucket.setdefault(runtime, []).append(file_rel_path)


def _build_signal(
    runtime: str,
    buckets: DetectionBuckets,
    max_samples: int,
) -> DetectedSignal:
    manifest_files = sorted(buckets.manifest.get(runtime, ()))
    source_files = sorted(buckets.source.get(runtime, ()))
    fixture_files = sorted(buckets.fixture.get(runtime, ()))
    if manifest_files:
        combined = manifest_files + source_files
        return DetectedSignal(
            runtime=runtime,
            file_count=len(combined),
            confidence=DetectionConfidence.MANIFEST.value,
            samples=tuple(combined[:max_samples]),
        )
    if source_files:
        return DetectedSignal(
            runtime=runtime,
            file_count=len(source_files),
            confidence=DetectionConfidence.SOURCE.value,
            samples=tuple(source_files[:max_samples]),
        )
    return DetectedSignal(
        runtime=runtime,
        file_count=len(fixture_files),
        confidence=DetectionConfidence.FIXTURE.value,
        samples=tuple(fixture_files[:max_samples]),
    )


def detect_runtimes(repo_path: str, max_samples: int = 3) -> dict[str, DetectedSignal]:
    """Detect runtimes with confidence tier: manifest > source > fixture."""
    buckets = DetectionBuckets()
    for file_rel_path in list_repo_files(repo_path):
        if _is_skipped_repo_path(file_rel_path):
            continue
        path_parts = file_rel_path.replace("\\", "/").split("/")
        dir_parts = path_parts[:-1]
        in_fixture = any(part in FIXTURE_DIRS for part in dir_parts)
        manifest_matched, source_matched = _classify_file_matches(path_parts[-1])
        _record_runtime_hits(
            file_rel_path,
            in_fixture,
            manifest_matched,
            source_matched,
            buckets,
        )

    return {
        runtime: _build_signal(runtime, buckets, max_samples)
        for runtime in buckets.all_runtimes()
    }


# ======== 노트 ========
# 1 격리 백업(*.bak) 및 빌드 산출물 경로 제외
#   설명: 문맥 오염 방지용 *.bak 파일과 .venv/node_modules/build 디렉터리는 런타임 사용
#   증거로 오탐되지 않도록 git 추적·os.walk 양쪽 경로에서 동일하게 건너뛴다.
#   관련: tests/test_runtime.py
#   개념: 격리 파일 제외
# 2 core.quotepath=false + NUL(-z) 기반 비-ASCII 파일명 안전 수집
#   설명: 기본 git ls-files 는 한글·공백 경로를 8진 이스케이프하고 개행으로 자른다.
#   `-c core.quotepath=false ls-files -z` 로 os.walk 폴백과 100% 동치인 경로 목록을 얻는다.
#   관련: tests/test_advanced_quality.py (test_dif04_git_vs_nongit_non_ascii_paths)
#   개념: 차분 동치(DIF-04)

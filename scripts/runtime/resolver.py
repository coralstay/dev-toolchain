# ---
# title: resolver
# description: asdf 바이너리를 통해 설치된 런타임 조회, 패치 버전(3.14.x 등) 해석, 선택적 설치를 담당하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 패치 버전을 지정할 때 `3.14.11` 같은 정확한 문자열뿐 아니라 `3.14.x`(최신 패치 자동 선택)나
#   `global`(전역 SSOT)을 안전하게 해석하고, 로컬 asdf 에 실제로 설치됐는지 사전 검증할 수 있어야 한다.
# [동작] 입력: 런타임 이름 · 버전 스펙 · 전역 SSOT 맵 → 처리: PATH/환경변수로 asdf 탐색, `asdf list`/`list all`
#   호출 및 숫자 튜플 정렬로 최신 안정 패치 선택, 필요 시 `asdf install` 실행 → 출력: 확정 버전 문자열 또는 설치 목록
# [확인] tests/test_runtime.py 에서 가짜 asdf 스텁 바이너리를 사용한 버전 해석·설치 확인 테스트로 검증한다.
# [한계] asdf 바이너리가 없거나 네트워크가 막힌 환경에서는 `3.14.x` 원격 최신 패치 조회를 수행할 수 없으며,
#   이 경우 명확한 오류 메시지로 정확한 버전을 지정하도록 안내한다.
from __future__ import annotations

import os
import re
import shutil
import subprocess

_STABLE_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class VersionResolveError(Exception):
    """Raised when a requested runtime version spec cannot be resolved."""


def find_asdf_bin() -> str | None:
    """Locate asdf executable via override env var or PATH (never hardcoded paths)."""
    override = os.environ.get("DEV_TOOLCHAIN_ASDF_BIN")
    if override:
        return override if os.path.exists(override) else None
    return shutil.which("asdf")


def _run_asdf(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    asdf_bin = find_asdf_bin()
    if not asdf_bin:
        raise VersionResolveError("PATH 에서 asdf 실행 파일을 찾을 수 없습니다")
    return subprocess.run(
        [asdf_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def list_installed_versions(runtime: str) -> tuple[str, ...] | None:
    """Return installed versions for a runtime, or None if asdf/plugin is unavailable."""
    if not find_asdf_bin():
        return None
    try:
        proc = _run_asdf(["list", runtime], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return ()
    versions: list[str] = []
    for raw in proc.stdout.splitlines():
        token = raw.strip().lstrip("*").strip()
        if token and not token.startswith("No versions installed"):
            versions.append(token)
    return tuple(versions)


def list_all_installed(runtimes: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    """Collect installed asdf versions for each requested runtime."""
    result: dict[str, tuple[str, ...]] = {}
    if not find_asdf_bin():
        return result
    for rt in runtimes:
        installed = list_installed_versions(rt)
        if installed is not None:
            result[rt] = installed
    return result


def select_latest_patch(candidates: list[str], major_minor_prefix: str) -> str | None:
    """Select the highest stable X.Y.Z version matching prefix 'X.Y.'."""
    prefix = major_minor_prefix if major_minor_prefix.endswith(".") else major_minor_prefix + "."
    matched: list[tuple[tuple[int, int, int], str]] = []
    for raw in candidates:
        ver = raw.strip()
        if not ver.startswith(prefix):
            continue
        m = _STABLE_SEMVER_RE.match(ver)
        if not m:
            continue
        key = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        matched.append((key, ver))
    if not matched:
        return None
    matched.sort(key=lambda pair: pair[0])
    return matched[-1][1]


def resolve_version_spec(runtime: str, spec: str, global_versions: dict[str, str]) -> str:
    """Resolve an exact version, 'global'/'ssot', or minor wildcard ('3.14.x' / 'latest:3.14')."""
    cleaned = spec.strip()
    if not cleaned:
        raise VersionResolveError("목표 버전 스펙이 비어 있습니다")

    if cleaned in ("global", "ssot"):
        if runtime not in global_versions:
            raise VersionResolveError(f"전역 SSOT .tool-versions 에 '{runtime}' 항목이 없습니다")
        return global_versions[runtime]

    prefix: str | None = None
    if cleaned.endswith((".x", ".*")):
        prefix = cleaned[:-1]  # keep trailing dot, e.g. "3.14."
    elif cleaned.startswith("latest:"):
        tail = cleaned[len("latest:") :].strip()
        if tail:
            prefix = tail if tail.endswith(".") else tail + "."

    if prefix is not None:
        proc = _run_asdf(["list", "all", runtime], timeout=30)
        if proc.returncode != 0:
            raise VersionResolveError(
                f"`asdf list all {runtime}` 실행 실패 (exit {proc.returncode}): {proc.stderr.strip()}"
            )
        chosen = select_latest_patch(proc.stdout.splitlines(), prefix)
        if not chosen:
            raise VersionResolveError(
                f"'{runtime}' 에서 '{prefix}Z' 패턴의 안정 패치 버전을 찾지 못했습니다"
            )
        return chosen

    return cleaned


def ensure_runtime_installed(
    runtime: str,
    version: str,
    *,
    auto_install: bool = False,
) -> tuple[bool, str]:
    """Verify target version is installed in asdf, optionally installing it."""
    installed = list_installed_versions(runtime)
    if installed is None:
        return True, "asdf 미감지 — 설치 확인 생략"
    if version == "lts" or version in installed:
        return True, f"asdf 설치 확인됨 ({runtime} {version})"
    if not auto_install:
        msg = (
            f"{runtime} {version} 이(가) asdf 에 설치되어 있지 않습니다 "
            f"(먼저 `asdf install {runtime} {version}` 실행 또는 --install 옵션 추가)"
        )
        return (False, msg)
    proc = _run_asdf(["install", runtime, version], timeout=1800)
    if proc.returncode != 0:
        return False, f"`asdf install {runtime} {version}` 실패: {proc.stderr.strip()}"
    return True, f"asdf install 완료 ({runtime} {version})"

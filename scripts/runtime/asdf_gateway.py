# ---
# title: asdf_gateway
# description: asdf CLI 호출 포트(AsdfGateway Protocol)·프로세스 그룹 회수 및 Fail-Closed 어댑터 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] asdf CLI 호출 포트(AsdfGateway Protocol)와 Fail-Closed 어댑터를 정의한다.
#   기존에는 DIP 우회와 더불어 `--help`/NUL 옵션 주입(CWE-88)과 비정상 종료 시 빈 파싱 결과를
#   Fail-Open 으로 삼키는 결함이 있었다. 로버트 C. 마틴(클린 소프트웨어 DIP·LSP), 톰 홈버그(클린아키텍처 Ch.4),
#   마틴 파울러(PoEAA Gateway), 톰 롱(굳코드 배드코드 Ch.4·5), OWASP ASVS v5.0, NIST SP 800-218 SSDF PW.2,
#   CWE-88(https://cwe.mitre.org/data/definitions/88.html), RFC 3629, PEP 544에 근거해 보강한다.
# [동작] 입력: 런타임명·디렉터리·실행 파일명·버전 스펙·선택적 AsdfGateway → 처리:
#   toolchain.core.process.run_captured 프로세스 그룹 안전 실행, AsdfUnavailableError vs
#   AsdfCommandError 엄격 분리, active_gateway.install DIP 위임 → 출력: 설치 목록·AsdfCurrentEntry
#   맵·which 경로 또는 Fail-Closed 예외
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py(test_ec28_asdf_fail_closed_and_pyvenv_non_utf8),
#   tests/test_round2_regressions.py, tests/test_round3_regressions.py 로 검증한다.
# [한계] asdf plugin 자체 원격 목록 갱신(`asdf plugin update`)은 자동 수행하지 않는다.
"""Port and fail-closed subprocess adapter for asdf CLI interactions."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import NamedTuple, Protocol

from toolchain.core.process import run_captured

from .errors import AsdfCommandError, AsdfUnavailableError, VersionResolveError
from .models import RuntimeScope
from .tool_versions import validate_runtime_name, validate_version_value
from .version_spec import parse_version_spec_intent, select_latest_patch

_MIN_CURRENT_ROW_FIELDS = 2
_INSTALLED_FLAG_ROW_FIELDS = 4
_VALID_EXECUTABLE_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]*\Z")


def _validate_asdf_runtime(runtime: str) -> None:
    try:
        validate_runtime_name(runtime)
    except ValueError as exc:
        raise AsdfCommandError(f"안전하지 않은 asdf 런타임 인자입니다: {exc}") from exc


def _validate_asdf_version(version: str) -> None:
    try:
        validate_version_value(version)
    except ValueError as exc:
        raise AsdfCommandError(f"안전하지 않은 asdf 버전 인자입니다: {exc}") from exc


def _validate_executable_name(executable_name: str) -> None:
    if not _VALID_EXECUTABLE_NAME_RE.match(executable_name) or ".." in executable_name:
        raise AsdfCommandError(f"안전하지 않은 실행 파일 이름입니다: {executable_name!r}")


class AsdfCurrentEntry(NamedTuple):
    """Structured `asdf current` row preserving 3-tuple unpacking compatibility."""

    version: str
    source: str
    installed: bool


class AsdfGateway(Protocol):
    """Low-level port abstracting asdf CLI operations for DIP and isolated testing."""

    def find_binary(self) -> str | None:
        """Return the resolved path to the asdf executable, or None if unavailable."""
        ...

    def list_installed(self, runtime: str) -> tuple[str, ...]:
        """Return installed versions for runtime, raising AsdfUnavailableError/AsdfCommandError."""
        ...

    def list_all(self, runtime: str) -> list[str]:
        """Return all remote/available versions for runtime, failing closed on command errors."""
        ...

    def install(self, runtime: str, version: str) -> tuple[bool, str]:  # ---- 1
        """Directly invoke `asdf install <runtime> <version>` and return (succeeded, message)."""
        ...

    def current_in_dir(self, cwd: str) -> dict[str, AsdfCurrentEntry] | None:
        """Run `asdf current` in cwd; return None only when asdf is absent, else raise on error."""
        ...

    def which_in_dir(self, executable_name: str, cwd: str) -> str | None:
        """Resolve executable path via `asdf which` in cwd; return None if absent or unresolved."""
        ...


def find_asdf_bin() -> str | None:
    """Locate asdf executable via override env var or PATH (never hardcoded paths)."""
    override = os.environ.get("DEV_TOOLCHAIN_ASDF_BIN")
    if override:
        return override if os.path.exists(override) else None
    return shutil.which("asdf")


def _run_asdf(
    args: list[str],
    *,
    cwd: str | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    if any("\x00" in arg for arg in args):
        raise AsdfCommandError(f"`asdf` 인자에 NUL 바이트를 포함할 수 없습니다: {args!r}")
    asdf_bin = find_asdf_bin()
    if not asdf_bin:
        raise AsdfUnavailableError("PATH 에서 asdf 실행 파일을 찾을 수 없습니다")
    try:
        return run_captured([asdf_bin, *args], timeout_seconds=timeout, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired, ValueError, UnicodeDecodeError) as exc:
        raise AsdfCommandError(f"`asdf {' '.join(args)}` 실행 오류: {exc}") from exc


def list_installed_versions_strict(runtime: str) -> tuple[str, ...]:
    """Return installed versions for runtime, propagating AsdfUnavailableError/AsdfCommandError."""
    _validate_asdf_runtime(runtime)
    process_result = _run_asdf(["list", runtime], timeout=15)
    if process_result.returncode != 0:
        return ()
    versions: list[str] = []
    for raw_line in process_result.stdout.splitlines():
        token = raw_line.strip().lstrip("*").strip()
        if token and not token.startswith("No versions installed"):
            versions.append(token)
    return tuple(versions)


def list_installed_versions(runtime: str) -> tuple[str, ...] | None:
    """Return installed versions tuple, or None only when asdf binary itself is unavailable."""
    try:
        return list_installed_versions_strict(runtime)
    except AsdfUnavailableError:
        return None


def _list_all_available_versions(runtime: str) -> list[str]:
    _validate_asdf_runtime(runtime)
    process_result = _run_asdf(["list", "all", runtime], timeout=30)
    if process_result.returncode != 0:
        raise AsdfCommandError(
            f"`asdf list all {runtime}` 실행 실패 (exit {process_result.returncode}): "
            f"{process_result.stderr.strip()}"
        )
    return process_result.stdout.splitlines()


def _install_runtime_version(runtime: str, version: str) -> tuple[bool, str]:
    try:
        _validate_asdf_runtime(runtime)
        _validate_asdf_version(version)
        process_result = _run_asdf(["install", runtime, version], timeout=1800)
    except (AsdfUnavailableError, AsdfCommandError) as exc:
        return False, f"`asdf install {runtime} {version}` 실행 오류: {exc}"
    if process_result.returncode != 0:
        stderr_summary = process_result.stderr.strip()
        return False, f"`asdf install {runtime} {version}` 실패: {stderr_summary}"
    return True, f"asdf install 완료 ({runtime} {version})"


def _parse_asdf_current_line(raw_line: str) -> tuple[str, AsdfCurrentEntry] | None:
    line = raw_line.strip()
    if not line or line.startswith(("Name ", "No plugins")):
        return None
    parts = line.split()
    if len(parts) < _MIN_CURRENT_ROW_FIELDS:
        return None
    runtime_name, current_version = parts[0], parts[1]
    if current_version.startswith("___"):
        return runtime_name, AsdfCurrentEntry(RuntimeScope.UNSET.value, " ".join(parts[2:]), True)
    if len(parts) >= _INSTALLED_FLAG_ROW_FIELDS and parts[-1] in ("true", "false"):
        return runtime_name, AsdfCurrentEntry(
            current_version, " ".join(parts[2:-1]), parts[-1] == "true"
        )
    rest = " ".join(parts[2:])
    return runtime_name, AsdfCurrentEntry(
        current_version, rest, "not installed" not in rest.lower()
    )


def asdf_current_in_dir(cwd: str) -> dict[str, AsdfCurrentEntry] | None:
    """Run `asdf current` in cwd; return None only when asdf is unavailable (fail-closed)."""
    try:
        process_result = _run_asdf(["current"], cwd=cwd, timeout=15)
    except AsdfUnavailableError:
        return None

    result: dict[str, AsdfCurrentEntry] = {}
    for raw_line in process_result.stdout.splitlines():
        parsed = _parse_asdf_current_line(raw_line)
        if parsed is not None:
            runtime_name, entry = parsed
            result[runtime_name] = entry
    if process_result.returncode != 0 and not result:  # ---- 2
        detail = (process_result.stderr or process_result.stdout).strip()
        raise AsdfCommandError(
            f"`asdf current` 실행 실패 (exit {process_result.returncode}): {detail}"
        )
    return result


def asdf_which_in_dir(executable_name: str, cwd: str) -> str | None:
    """Resolve executable via `asdf which`; return None if absent/unresolved, raising on error."""
    _validate_executable_name(executable_name)
    try:
        process_result = _run_asdf(["which", executable_name], cwd=cwd, timeout=10)
    except AsdfUnavailableError:
        return None
    resolved_bin_path = process_result.stdout.strip()
    return resolved_bin_path if process_result.returncode == 0 and resolved_bin_path else None


class SubprocessAsdfGateway:
    """Fail-closed subprocess adapter implementing the low-level AsdfGateway port."""

    def find_binary(self) -> str | None:
        """Return the resolved asdf binary path from env override or PATH."""
        return find_asdf_bin()

    def list_installed(self, runtime: str) -> tuple[str, ...]:
        """Return installed versions for runtime via `asdf list <runtime>`."""
        return list_installed_versions_strict(runtime)

    def list_all(self, runtime: str) -> list[str]:
        """Return available versions for runtime via `asdf list all <runtime>`."""
        return _list_all_available_versions(runtime)

    def install(self, runtime: str, version: str) -> tuple[bool, str]:
        """Invoke `asdf install <runtime> <version>` directly via subprocess."""
        return _install_runtime_version(runtime, version)

    def current_in_dir(self, cwd: str) -> dict[str, AsdfCurrentEntry] | None:
        """Query `asdf current` in cwd, propagating AsdfCommandError on failures."""
        return asdf_current_in_dir(cwd)

    def which_in_dir(self, executable_name: str, cwd: str) -> str | None:
        """Query `asdf which <executable_name>` in cwd."""
        return asdf_which_in_dir(executable_name, cwd)


DEFAULT_ASDF_GATEWAY: AsdfGateway = SubprocessAsdfGateway()


def list_all_installed(
    runtimes: tuple[str, ...],
    *,
    require_asdf: bool = False,
    gateway: AsdfGateway | None = None,
) -> dict[str, tuple[str, ...]]:
    """Collect installed asdf versions for each runtime, propagating AsdfCommandError."""
    active_gateway = gateway or DEFAULT_ASDF_GATEWAY
    result: dict[str, tuple[str, ...]] = {}
    if not active_gateway.find_binary():
        if require_asdf:
            raise AsdfUnavailableError("PATH 에서 asdf 실행 파일을 찾을 수 없습니다")
        return result
    for runtime in runtimes:
        try:
            result[runtime] = active_gateway.list_installed(runtime)
        except AsdfUnavailableError:
            if require_asdf:
                raise
    return result


def resolve_version_spec(
    runtime: str,
    spec: str,
    global_versions: dict[str, str],
    *,
    gateway: AsdfGateway | None = None,
) -> str:
    """Resolve exact, 'global'/'ssot', or wildcard ('3.14.x', 'temurin-25.0.x', 'latest:3.14')."""
    intent, value = parse_version_spec_intent(spec)
    if intent == "global":
        if runtime not in global_versions:
            raise VersionResolveError(f"전역 SSOT .tool-versions 에 '{runtime}' 항목이 없습니다")
        return global_versions[runtime]

    if intent == "wildcard":
        active_gateway = gateway or DEFAULT_ASDF_GATEWAY
        try:
            available_versions = active_gateway.list_all(runtime)
        except (AsdfUnavailableError, AsdfCommandError) as exc:
            raise VersionResolveError(str(exc)) from exc
        chosen = select_latest_patch(available_versions, value)
        if not chosen:
            raise VersionResolveError(
                f"'{runtime}' 에서 '{value}*' 패턴의 안정 패치 버전을 찾지 못했습니다"
            )
        return chosen

    return value


def _query_installed_for_ensure(
    runtime: str,
    auto_install: bool,
    active_gateway: AsdfGateway,
) -> tuple[tuple[str, ...] | None, tuple[bool, str] | None]:
    try:
        return active_gateway.list_installed(runtime), None
    except AsdfUnavailableError:
        if auto_install:
            return None, (
                False,
                "PATH 에서 asdf 실행 파일을 찾을 수 없습니다 — 설치를 수행할 수 없습니다",
            )
        return None, (True, "asdf 미감지 — 설치 확인 생략")
    except AsdfCommandError as exc:
        return None, (False, f"asdf 실행 확인 실패(fail-closed): {exc}")


def ensure_runtime_installed(
    runtime: str,
    version: str,
    *,
    auto_install: bool = False,
    gateway: AsdfGateway | None = None,
) -> tuple[bool, str]:
    """Ensure target version is installed via gateway; fail-closed on errors or missing asdf."""
    try:
        validate_runtime_name(runtime)
        validate_version_value(version)
    except ValueError as exc:
        return False, f"유효하지 않은 런타임/버전 인자(fail-closed): {exc}"
    active_gateway = gateway or DEFAULT_ASDF_GATEWAY
    installed, early_outcome = _query_installed_for_ensure(runtime, auto_install, active_gateway)
    if early_outcome is not None or installed is None:
        return early_outcome or (False, "asdf 설치 상태 확인 실패")
    if version == "lts" or version in installed:
        return True, f"asdf 설치 확인됨 ({runtime} {version})"
    if not auto_install:
        message = (
            f"{runtime} {version} 이(가) asdf 에 설치되어 있지 않습니다 "
            f"(먼저 `asdf install {runtime} {version}` 실행 또는 --install 옵션 추가)"
        )
        return False, message

    return active_gateway.install(runtime, version)  # ---- 3


__all__ = [
    "DEFAULT_ASDF_GATEWAY",
    "AsdfCommandError",
    "AsdfCurrentEntry",
    "AsdfGateway",
    "AsdfUnavailableError",
    "SubprocessAsdfGateway",
    "VersionResolveError",
    "asdf_current_in_dir",
    "asdf_which_in_dir",
    "ensure_runtime_installed",
    "find_asdf_bin",
    "list_all_installed",
    "list_installed_versions",
    "list_installed_versions_strict",
    "resolve_version_spec",
]

# ======== 노트 ========
# 1 AsdfGateway.install 저수준 포트 계약(DIP)
#   설명: install 은 사전 설치 여부 확인 없이 `asdf install <runtime> <version>` 실행만 맡는
#   저수준 포트이며, 확인 후 조건부 설치 오케스트레이션은 ensure_runtime_installed 가 담당한다.
#   관련: scripts/runtime/asdf_gateway.py (노트 3), tests/test_round3_regressions.py
#   개념: DIP, Ports & Adapters
# 2 asdf current 비정상 종료·빈 stdout Fail-Closed 처리
#   설명: stdout 에 미설치 행이 출력된 비-0 종료는 파싱하되, 빈 stdout + 비-0 종료는 asdf 미설치(None)와
#   구분해 AsdfCommandError 를 발생시켜 execution_verifier 의 Fail-Open 누락을 막는다.
#   관련: scripts/runtime/execution_verifier.py, tests/test_round3_regressions.py
#   개념: Fail-Closed
# 3 active_gateway.install 위임
#   설명: _install_runtime_version 직접 호출을 금지하고 주입된 AsdfGateway 포트를 거쳐 테스트·대체
#   구현이 실제 서브프로세스를 우회하지 않도록 보장한다.
#   관련: tests/test_round3_regressions.py
#   개념: 의존성 역전(DIP)

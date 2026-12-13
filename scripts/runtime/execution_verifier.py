# ---
# title: execution_verifier
# description: 저장소별 실제 실행 환경(.venv/pyvenv.cfg · asdf current · PATH 섀도잉)을 검증하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 verify_repo_execution 이 actionability 조건을 중복 구현했고, `_check_path_shadow_finding` 이
#   디렉터리 이름 `shims` 만 비교해 타 관리자(`.pyenv/shims`) 섀도잉을 놓치는 Fail-Open 결함이 있었다.
#   마틴 파울러(리팩터링 2판 Duplicate Code · Extract Function), 조영호(오브젝트 Information Expert),
#   톰 롱(굳코드 배드코드 Ch.4), OWASP ASVS v5.0, NIST SP 800-218 SSDF PW.2, PEP 405,
#   POSIX.1-2024 PATH 규약에 따라 실제 asdf shims 경로 비교로 보강한다.
# [동작] 입력: 저장소 경로 · 유효/선언/탐지 런타임 맵 · manifest_only · 선택적 AsdfGateway → 처리:
#   is_actionable_detection 위임, .venv 버전 일치, asdf current 일치·설치 검증(AsdfCommandError 전파),
#   is_path_within 기반 shim 우선순위 PATH 섀도잉 검사 → 출력: Finding 목록
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py
#   (test_ec28_asdf_fail_closed_and_pyvenv_non_utf8), tests/test_round2_regressions.py 로 검증한다.
# [한계] asdf 바이너리가 PATH 에 없을 때는 .venv/pyvenv.cfg 검사만 수행하며, asdf 실행 오류는 Fail-Closed 로 전파한다.
"""Live runtime execution verifier (.venv/pyvenv.cfg, asdf current, and PATH shim priority)."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

from toolchain.core.paths import is_path_within

from .asdf_gateway import DEFAULT_ASDF_GATEWAY, AsdfCurrentEntry, AsdfGateway
from .models import (
    UNSET_VERSION,
    DetectedSignal,
    EffectiveRuntime,
    Finding,
    FindingCode,
    FindingSeverity,
    RuntimeScope,
)
from .signal_detector import is_actionable_detection

_PYVENV_VERSION_PARTS = 3

RUNTIME_PRIMARY_BIN: dict[str, str] = {
    "python": "python3",
    "nodejs": "node",
    "pnpm": "pnpm",
    "java": "java",
    "gradle": "gradle",
    "uv": "uv",
    "rust": "rustc",
    "golang": "go",
}


@dataclass(frozen=True)
class ExecutionVerifyContext:
    """Parameter object grouping live execution verification inputs."""

    effective: dict[str, EffectiveRuntime]
    declared: dict[str, str]
    detected: dict[str, DetectedSignal]
    runtimes: tuple[str, ...]
    ignored_runtimes: tuple[str, ...] = ()
    manifest_only: bool = False


def _parse_pyvenv_version_line(raw_line: str) -> str | None:
    if "=" not in raw_line:
        return None
    key, value = (part.strip() for part in raw_line.split("=", 1))
    if key == "version" and value:
        return value.split()[0]
    if key == "version_info" and value:
        parts = value.split(".")
        if len(parts) >= _PYVENV_VERSION_PARTS and all(
            version_part.isdigit() for version_part in parts[:_PYVENV_VERSION_PARTS]
        ):
            return ".".join(parts[:_PYVENV_VERSION_PARTS])
    return None


def read_venv_python_version(repo_path: str) -> str | None:
    """Read Python X.Y.Z version recorded in `<repo>/.venv/pyvenv.cfg` if readable UTF-8."""
    pyvenv_config_path = os.path.join(repo_path, ".venv", "pyvenv.cfg")  # ---- 1
    if not os.path.isfile(pyvenv_config_path):
        return None
    try:
        with open(pyvenv_config_path, encoding="utf-8") as pyvenv_config_file:
            raw_lines = pyvenv_config_file.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return None

    for raw_line in raw_lines:
        parsed_version = _parse_pyvenv_version_line(raw_line)
        if parsed_version is not None:
            return parsed_version
    return None


def _resolve_user_path_bin(executable_name: str, asdf_target: str) -> str | None:
    """Resolve executable on PATH while stripping transient asdf shim `installs/.../bin`."""
    raw_path = os.environ.get("PATH", "")
    target_real = os.path.realpath(asdf_target)
    target_bin_dir = os.path.dirname(target_real)
    runtime_installs_root = os.path.dirname(os.path.dirname(target_bin_dir))
    is_installs_layout = os.path.basename(os.path.dirname(runtime_installs_root)) == "installs"

    cleaned_entries: list[str] = []
    for entry in raw_path.split(os.pathsep):
        if not entry:
            continue
        entry_real = os.path.realpath(entry) if os.path.exists(entry) else entry
        if is_installs_layout and is_path_within(  # ---- 2
            entry_real, runtime_installs_root, strict=True
        ):
            continue
        cleaned_entries.append(entry)
    return shutil.which(executable_name, path=os.pathsep.join(cleaned_entries))


def _check_venv_finding(
    repo_path: str,
    effective: dict[str, EffectiveRuntime],
) -> Finding | None:
    effective_python = effective.get("python")
    venv_version = read_venv_python_version(repo_path)
    if not venv_version or effective_python is None:
        return None
    if effective_python.version in (UNSET_VERSION, venv_version):
        return None
    return Finding(
        severity=FindingSeverity.ERROR.value,
        code=FindingCode.VENV_MISMATCH.value,
        runtime="python",
        message=(
            f".venv Python({venv_version}) != 목표({effective_python.version}) — "
            ".venv 재구축 필요"
        ),
    )


def _check_current_version_finding(
    runtime: str,
    effective_runtime: EffectiveRuntime,
    current_entry: AsdfCurrentEntry | None,
) -> Finding | None:
    if current_entry is None or current_entry.version == RuntimeScope.UNSET:
        return None
    if not current_entry.installed:
        return Finding(
            severity=FindingSeverity.ERROR.value,
            code=FindingCode.NOT_INSTALLED.value,
            runtime=runtime,
            message=f"asdf current 기준 {runtime} {current_entry.version} 미설치",
        )
    if current_entry.version != effective_runtime.version:
        return Finding(
            severity=FindingSeverity.ERROR.value,
            code=FindingCode.EXEC_MISMATCH.value,
            runtime=runtime,
            message=(
                f"asdf current({current_entry.version}) != "
                f".tool-versions 해석값({effective_runtime.version})"
            ),
        )
    return None


def _expected_asdf_shims_dirs(asdf_target: str) -> set[str]:
    """Return canonical realpaths of actual asdf shims directories (never arbitrary 'shims' dirs)."""
    shims_dirs: set[str] = set()
    configured_data_dir = os.environ.get("ASDF_DATA_DIR")
    if configured_data_dir:
        shims_dirs.add(os.path.realpath(os.path.join(configured_data_dir, "shims")))
    target_real = os.path.realpath(asdf_target)
    target_bin_dir = os.path.dirname(target_real)
    runtime_installs_root = os.path.dirname(os.path.dirname(target_bin_dir))
    installs_dir = os.path.dirname(runtime_installs_root)
    if os.path.basename(installs_dir) == "installs":
        asdf_root = os.path.dirname(installs_dir)
        shims_dirs.add(os.path.realpath(os.path.join(asdf_root, "shims")))
    return shims_dirs


def _check_path_shadow_finding(
    repo_path: str,
    runtime: str,
    gateway: AsdfGateway,
) -> Finding | None:
    executable_name = RUNTIME_PRIMARY_BIN.get(runtime)
    if not executable_name:
        return None
    asdf_target = gateway.which_in_dir(executable_name, repo_path)
    path_bin = (
        _resolve_user_path_bin(executable_name, asdf_target)
        if asdf_target
        else shutil.which(executable_name)
    )
    if not (path_bin and asdf_target):
        return None
    path_bin_dir_real = os.path.realpath(os.path.dirname(path_bin))
    is_shim = path_bin_dir_real in _expected_asdf_shims_dirs(asdf_target)
    same_real = os.path.realpath(path_bin) == os.path.realpath(asdf_target)
    if is_shim or same_real:
        return None
    return Finding(
        severity=FindingSeverity.WARN.value,
        code=FindingCode.PATH_SHADOWED.value,
        runtime=runtime,
        message=f"PATH 의 {executable_name}({path_bin})가 asdf({asdf_target})를 가림",
    )


def _check_asdf_and_shadow_for_runtime(
    repo_path: str,
    runtime: str,
    effective_runtime: EffectiveRuntime,
    current_map: dict[str, AsdfCurrentEntry],
    gateway: AsdfGateway,
) -> list[Finding]:
    findings: list[Finding] = []
    version_finding = _check_current_version_finding(
        runtime, effective_runtime, current_map.get(runtime)
    )
    if version_finding is not None:
        findings.append(version_finding)
    shadow_finding = _check_path_shadow_finding(repo_path, runtime, gateway)
    if shadow_finding is not None:
        findings.append(shadow_finding)
    return findings


def _collect_active_runtimes(context: ExecutionVerifyContext) -> list[str]:
    return [
        runtime
        for runtime in context.runtimes
        if runtime in context.declared
        or is_actionable_detection(
            context.detected.get(runtime),
            runtime,
            context.ignored_runtimes,
            manifest_only=context.manifest_only,
        )
    ]


def verify_repo_execution_with_gateway(
    repo_path: str,
    context: ExecutionVerifyContext,
    *,
    asdf_gateway: AsdfGateway | None = None,
) -> list[Finding]:
    """Verify live execution state (.venv, asdf current, PATH shims) with an AsdfGateway."""
    active_runtimes = _collect_active_runtimes(context)
    if not active_runtimes:
        return []

    findings: list[Finding] = []
    if "python" in active_runtimes:
        venv_finding = _check_venv_finding(repo_path, context.effective)
        if venv_finding is not None:
            findings.append(venv_finding)

    gateway = asdf_gateway or DEFAULT_ASDF_GATEWAY
    current_map = gateway.current_in_dir(repo_path)
    if current_map is None:
        return findings

    for runtime in active_runtimes:
        effective_runtime = context.effective.get(runtime)
        if not effective_runtime or effective_runtime.version == UNSET_VERSION:
            continue
        findings.extend(
            _check_asdf_and_shadow_for_runtime(
                repo_path, runtime, effective_runtime, current_map, gateway
            )
        )
    return findings


def verify_repo_execution(
    repo_path: str,
    effective: dict[str, EffectiveRuntime],
    declared: dict[str, str],
    detected: dict[str, DetectedSignal],
    runtimes: tuple[str, ...],
    *,
    ignored_runtimes: tuple[str, ...] = (),
    manifest_only: bool = False,
) -> list[Finding]:
    """Verify actual runtime execution state honoring manifest_only and fail-closed asdf errors."""
    return verify_repo_execution_with_gateway(
        repo_path,
        ExecutionVerifyContext(
            effective=effective,
            declared=declared,
            detected=detected,
            runtimes=runtimes,
            ignored_runtimes=ignored_runtimes,
            manifest_only=manifest_only,
        ),
    )


# ======== 노트 ========
# 1 PEP 405 pyvenv.cfg 파싱 및 비-UTF-8 방어
#   설명: uv·venv 가 생성하는 `version` 또는 `version_info` 키를 PEP 405 규격으로 읽되,
#   손상·비-UTF-8 파일에서는 트레이스백 없이 None 을 반환해 검사가 중단되지 않게 한다.
#   관련: PEP 405, tests/test_advanced_quality.py (test_ec28_asdf_fail_closed_and_pyvenv_non_utf8)
#   개념: PEP 405, 방어적 파싱
# 2 asdf shim 이 일시 주입한 installs/<runtime>/<ver>/bin 경로 제거
#   설명: `dev-toolchain` 자체가 asdf shim Python 으로 실행되면 자식 프로세스 PATH 선두에
#   `.../installs/python/<ver>/bin` 이 일시 삽입되므로 이를 제외한 사용자 PATH 로 섀도잉을 판정한다.
#   관련: scripts/toolchain/core/paths.py (is_path_within), tests/test_runtime.py
#   개념: PATH 섀도잉 판정

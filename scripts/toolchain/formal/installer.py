# ---
# title: toolchain.formal.installer
# description: 정형·속성 검증 도구 호스트 탐지(probe) 및 SHA-256 검증 포함 선택 설치 실행기(명령형 셸)
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-20'
# updated_date: '2026-12-20'
# ---
# [왜] workspace/formal-tools.tsv에 선언된 도구의 설치 여부를 결정론적으로 점검하고,
#   --apply 시에만 누락된 도구를 비파괴적으로 설치하며 원격 JAR은 SHA-256 일치 시에만 배치한다.
# [동작] PATH와 사용자 로컬 bin(.local/bin · .elan/bin)에서 바이너리·파이썬 모듈을 탐지하고,
#   누락된 항목에 대해 brew/elan/uv/pip 실행 또는 HTTPS 다운로드+SHA-256 검증+tlc Python 3 래퍼를 배치한다.
# [확인] tests/test_formal.py(모의 실행 및 SHA-256 일치/불일치 차단 테스트)와 실환경 status로 검증한다.
# [한계] Homebrew·elan·uv 상위 패키지 관리자의 내부 아티팩트 서명은 해당 도구 체인에 위임한다.
"""Host status probing and SHA-256 verified installer for `dev-toolchain formal`."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path

from toolchain.core.process import run_bounded, run_captured

from .models import FormalInstallAction, FormalTool, FormalToolStatus

DEFAULT_FORMAL_TIMEOUT = 300.0
_BREW_SAFE_ENV = {
    "HOMEBREW_NO_AUTO_UPDATE": "1",
    "HOMEBREW_NO_INSTALL_UPGRADE": "1",
    "HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK": "1",
}
_TLC_WRAPPER_TEMPLATE = """#!/usr/bin/env python3
\"\"\"Launcher for TLA+ TLC model checker JAR managed by dev-toolchain formal.\"\"\"

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

JAR_PATH = Path.home() / ".local" / "share" / "tlaplus" / "tla2tools.jar"


def main() -> int:
    java_bin = shutil.which("java")
    if not java_bin:
        sys.stderr.write("tlc: java runtime not found in PATH\\n")
        return 1
    if not JAR_PATH.is_file():
        sys.stderr.write(f"tlc: JAR not found: {JAR_PATH}\\n")
        return 1
    os.execv(java_bin, [java_bin, "-XX:+UseParallelGC", "-cp", str(JAR_PATH), "tlc2.TLC", *sys.argv[1:]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def _build_search_path(home_dir: Path) -> str:
    extra_dirs = [
        str(home_dir / ".local" / "bin"),
        str(home_dir / ".elan" / "bin"),
    ]
    current_path = os.environ.get("PATH", "")
    return os.pathsep.join([*extra_dirs, current_path]) if current_path else os.pathsep.join(extra_dirs)


def _check_python_import(module_name: str, python_executable: str) -> tuple[bool, str]:
    try:
        completed = run_captured(
            [python_executable, "-c", f"import {module_name}"],
            timeout_seconds=10.0,
        )
    except OSError as exc:
        return False, f"python probe failed: {exc}"
    if completed.returncode == 0:
        return True, f"import {module_name} ok ({python_executable})"
    return False, f"module {module_name} not importable in {python_executable}"


def probe_formal_tool(
    entry: FormalTool,
    *,
    home_dir: Path | None = None,
    python_executable: str | None = None,
) -> FormalToolStatus:
    """Check whether a single formal tool is available on the current machine."""
    resolved_home = home_dir or Path.home()
    resolved_python = python_executable or sys.executable
    if entry.provider == "pip-pkg" and entry.import_module:
        ok, detail = _check_python_import(entry.import_module, resolved_python)
        return FormalToolStatus(entry, ok, resolved_python if ok else None, detail)

    search_path = _build_search_path(resolved_home)
    binary_path = shutil.which(entry.binary, path=search_path)
    if entry.provider == "jar":
        jar_file = resolved_home / ".local" / "share" / "tlaplus" / "tla2tools.jar"
        if binary_path and jar_file.is_file():
            return FormalToolStatus(entry, True, binary_path, f"jar={jar_file}")
        return FormalToolStatus(entry, False, None, f"missing tlc launcher or {jar_file}")

    if binary_path:
        return FormalToolStatus(entry, True, binary_path, "installed")
    return FormalToolStatus(entry, False, None, f"binary {entry.binary} not found")


def probe_all_formal_tools(
    tools: Sequence[FormalTool],
    *,
    home_dir: Path | None = None,
    python_executable: str | None = None,
) -> list[FormalToolStatus]:
    """Probe installation status for every FormalTool entry."""
    return [
        probe_formal_tool(entry, home_dir=home_dir, python_executable=python_executable)
        for entry in tools
    ]


def _write_tlc_launcher(launcher_path: Path) -> None:
    launcher_path.parent.mkdir(parents=True, exist_ok=True)
    temp_file = launcher_path.with_name(f".{launcher_path.name}.tmp.{os.getpid()}")
    temp_file.write_text(_TLC_WRAPPER_TEMPLATE, encoding="utf-8")
    os.chmod(temp_file, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    os.replace(temp_file, launcher_path)


def install_verified_tlc_jar(
    download_url: str,
    expected_sha256: str,
    *,
    home_dir: Path | None = None,
    timeout_seconds: float = 60.0,
) -> str | None:
    """Download tla2tools.jar over HTTPS, enforce SHA-256 match, and install ~/.local/bin/tlc."""
    if not download_url.startswith("https://"):
        return f"HTTPS URL만 허용됩니다: {download_url}"
    resolved_home = home_dir or Path.home()
    jar_target = resolved_home / ".local" / "share" / "tlaplus" / "tla2tools.jar"
    launcher_target = resolved_home / ".local" / "bin" / "tlc"
    jar_target.parent.mkdir(parents=True, exist_ok=True)
    temp_jar = jar_target.with_name(f".tla2tools.jar.tmp.{os.getpid()}")
    try:
        with urllib.request.urlopen(download_url, timeout=timeout_seconds) as response:
            payload = response.read()
    except (urllib.error.URLError, OSError) as exc:
        return f"tla2tools.jar 다운로드 실패: {exc}"

    actual_sha256 = hashlib.sha256(payload).hexdigest()
    if actual_sha256 != expected_sha256:
        return f"SHA-256 불일치(기대 {expected_sha256}, 실제 {actual_sha256})"

    temp_jar.write_bytes(payload)
    os.replace(temp_jar, jar_target)
    _write_tlc_launcher(launcher_target)
    return None


def execute_install_action(
    action: FormalInstallAction,
    *,
    home_dir: Path | None = None,
    timeout_seconds: float = DEFAULT_FORMAL_TIMEOUT,
) -> str | None:
    """Execute one planned FormalInstallAction; return error string or None on success."""
    if action.provider == "jar":
        if not action.expected_sha256:
            return "jar 항목에 기대 SHA-256 체크섬이 없습니다"
        return install_verified_tlc_jar(
            action.package,
            action.expected_sha256,
            home_dir=home_dir,
            timeout_seconds=min(timeout_seconds, 120.0),
        )
    env_map = dict(os.environ)
    if action.provider == "brew":
        env_map.update(_BREW_SAFE_ENV)
    if home_dir is not None:
        env_map["PATH"] = _build_search_path(home_dir)
    return run_bounded(action.argv, timeout_seconds, env=env_map)


__all__ = [
    "DEFAULT_FORMAL_TIMEOUT",
    "execute_install_action",
    "install_verified_tlc_jar",
    "probe_all_formal_tools",
    "probe_formal_tool",
]

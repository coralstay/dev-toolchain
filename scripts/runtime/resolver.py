# ---
# title: resolver
# description: asdf 조회·SemVer/벤더(Java Temurin 등) 패치 해석·실제 실행 환경(asdf current·PATH 섀도잉·.venv) 검증 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 순수 X.Y.Z 정규식만으로는 Java(temurin-25.0.5+8.0.LTS) 패치 해석이 실패하고, .tool-versions 검사만으로는
#   실제 PATH 섀도잉(Homebrew 등이 asdf shim 을 가리는 현상)이나 구버전 .venv 잔존을 잡을 수 없었다.
# [동작] 입력: 런타임 이름 · 버전 스펙 · 저장소 경로 → 처리: SemVer 및 벤더 접두사+빌드번호 숫자 튜플 정렬로 최신 패치 선택,
#   asdf current · asdf which vs PATH · .venv/pyvenv.cfg 실측 검증 → 출력: 확정 버전 또는 실행 환경 불일치 Finding 목록
# [확인] tests/test_runtime.py 의 SemVer/Temurin 해석, PATH 섀도잉, .venv 불일치, asdf current 스텁 테스트로 검증한다.
# [한계] asdf plugin 자체의 원격 목록 갱신(`asdf plugin update`)은 자동 실행하지 않으므로, 플러그인이 오래됐으면
#   최신 패치가 목록에 없을 수 있다.
from __future__ import annotations

import os
import re
import shutil
import subprocess

from .models import DetectedSignal, EffectiveRuntime, Finding

_VERSION_TOKEN_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9_-]*-)?(\d+)\.(\d+)(?:\.(\d+))?(?:\+([0-9]+(?:\.[0-9]+)*)(?:\.([A-Za-z0-9_-]+))?)?$"
)
_PRERELEASE_TAGS = frozenset({"a", "b", "rc", "alpha", "beta", "ea", "dev", "snapshot", "nightly"})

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


class VersionResolveError(Exception):
    """Raised when a requested runtime version spec cannot be resolved."""


def find_asdf_bin() -> str | None:
    """Locate asdf executable via override env var or PATH (never hardcoded paths)."""
    override = os.environ.get("DEV_TOOLCHAIN_ASDF_BIN")
    if override:
        return override if os.path.exists(override) else None
    return shutil.which("asdf")


def _run_asdf(args: list[str], *, cwd: str | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    asdf_bin = find_asdf_bin()
    if not asdf_bin:
        raise VersionResolveError("PATH 에서 asdf 실행 파일을 찾을 수 없습니다")
    return subprocess.run(
        [asdf_bin, *args],
        cwd=cwd,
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


def _parse_sortable_version(raw: str) -> tuple[str, tuple[int, ...], tuple[int, ...]] | None:
    """Parse SemVer or vendor-prefixed build version (e.g. temurin-25.0.5+8.0.LTS)."""
    m = _VERSION_TOKEN_RE.match(raw.strip())
    if not m:
        return None
    vendor = m.group(1) or ""
    major = int(m.group(2))
    minor = int(m.group(3))
    patch = int(m.group(4)) if m.group(4) is not None else 0
    build_raw = m.group(5) or ""
    suffix = (m.group(6) or "").lower()
    if suffix and suffix in _PRERELEASE_TAGS:
        return None
    build_nums = tuple(int(p) for p in build_raw.split(".")) if build_raw else ()
    return vendor, (major, minor, patch), build_nums


def select_latest_patch(candidates: list[str], prefix_spec: str) -> str | None:
    """Select highest stable patch matching SemVer ('3.14') or vendor prefix ('temurin-25.0')."""
    cleaned_prefix = prefix_spec.strip()
    if not cleaned_prefix:
        return None
    prefix = cleaned_prefix if cleaned_prefix.endswith(".") else cleaned_prefix + "."
    req_vendor = ""
    if "-" in prefix:
        idx = prefix.rfind("-")
        req_vendor = prefix[: idx + 1]

    matched: list[tuple[tuple[int, ...], tuple[int, ...], str]] = []
    for raw in candidates:
        ver = raw.strip()
        if not ver.startswith(prefix):
            continue
        parsed = _parse_sortable_version(ver)
        if not parsed:
            continue
        vendor, core_nums, build_nums = parsed
        if vendor != req_vendor:
            continue
        matched.append((core_nums, build_nums, ver))
    if not matched:
        return None
    matched.sort(key=lambda item: (item[0], item[1], item[2]))
    return matched[-1][2]


def resolve_version_spec(runtime: str, spec: str, global_versions: dict[str, str]) -> str:
    """Resolve exact version, 'global'/'ssot', or wildcard ('3.14.x', 'temurin-25.0.x', 'latest:3.14')."""
    cleaned = spec.strip()
    if not cleaned:
        raise VersionResolveError("목표 버전 스펙이 비어 있습니다")

    if cleaned in ("global", "ssot"):
        if runtime not in global_versions:
            raise VersionResolveError(f"전역 SSOT .tool-versions 에 '{runtime}' 항목이 없습니다")
        return global_versions[runtime]

    prefix: str | None = None
    if cleaned.endswith((".x", ".*")):
        prefix = cleaned[:-1]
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
                f"'{runtime}' 에서 '{prefix}*' 패턴의 안정 패치 버전을 찾지 못했습니다"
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


def asdf_current_in_dir(cwd: str) -> dict[str, tuple[str, str, bool]] | None:
    """Run `asdf current` in cwd and parse {runtime: (version, source, installed)}."""
    if not find_asdf_bin():
        return None
    try:
        proc = _run_asdf(["current"], cwd=cwd, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 and not proc.stdout.strip():
        return None

    result: dict[str, tuple[str, str, bool]] = {}
    for raw in proc.stdout.splitlines():
        line = raw.strip()
        if not line or line.startswith(("Name ", "No plugins")):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name, ver = parts[0], parts[1]
        if len(parts) >= 4 and parts[-1] in ("true", "false"):
            installed = parts[-1] == "true"
            source = " ".join(parts[2:-1])
        else:
            rest = " ".join(parts[2:])
            installed = "not installed" not in rest.lower() and "______" not in ver
            source = rest
        result[name] = (ver, source, installed)
    return result


def asdf_which_in_dir(cmd: str, cwd: str) -> str | None:
    """Resolve executable path as seen by `asdf which <cmd>` inside cwd."""
    if not find_asdf_bin():
        return None
    try:
        proc = _run_asdf(["which", cmd], cwd=cwd, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = proc.stdout.strip()
    return out if proc.returncode == 0 and out else None


def read_venv_python_version(repo_path: str) -> str | None:
    """Read Python X.Y.Z version recorded in `<repo>/.venv/pyvenv.cfg` if present."""
    cfg = os.path.join(repo_path, ".venv", "pyvenv.cfg")
    if not os.path.isfile(cfg):
        return None
    try:
        with open(cfg, encoding="utf-8") as fh:
            for raw in fh:
                if "=" not in raw:
                    continue
                key, val = (p.strip() for p in raw.split("=", 1))
                if key == "version" and val:
                    return val.split()[0]
                if key == "version_info" and val:
                    parts = val.split(".")
                    if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]):
                        return ".".join(parts[:3])
    except OSError:
        return None
    return None


def _resolve_user_path_bin(cmd: str, asdf_target: str) -> str | None:
    """Resolve `cmd` on PATH while stripping transient `installs/<rt>/<ver>/bin` injected by an asdf shim."""
    raw_path = os.environ.get("PATH", "")
    # asdf_target shape: <data_dir>/installs/<runtime>/<version>/bin/<cmd>
    target_real = os.path.realpath(asdf_target)
    target_bin_dir = os.path.dirname(target_real)
    runtime_installs_root = os.path.dirname(os.path.dirname(target_bin_dir))
    cleaned_entries: list[str] = []
    for entry in raw_path.split(os.pathsep):
        if not entry:
            continue
        entry_real = os.path.realpath(entry) if os.path.exists(entry) else entry
        if (
            os.path.basename(os.path.dirname(runtime_installs_root)) == "installs"
            and entry_real.startswith(runtime_installs_root + os.sep)
        ):
            continue
        cleaned_entries.append(entry)
    return shutil.which(cmd, path=os.pathsep.join(cleaned_entries))


def verify_repo_execution(
    repo_path: str,
    effective: dict[str, EffectiveRuntime],
    declared: dict[str, str],
    detected: dict[str, DetectedSignal],
    runtimes: tuple[str, ...],
    *,
    ignored_runtimes: tuple[str, ...] = (),
) -> list[Finding]:
    """Verify actual runtime execution state (.venv version, asdf current, PATH shim priority)."""
    findings: list[Finding] = []
    active = [
        rt
        for rt in runtimes
        if rt in declared
        or (rt in detected and detected[rt].confidence != "fixture" and rt not in ignored_runtimes)
    ]
    if not active:
        return findings

    # 1) Stale .venv check (works even without asdf)
    if "python" in active:
        eff_py = effective.get("python")
        venv_ver = read_venv_python_version(repo_path)
        if venv_ver and eff_py and eff_py.version != "-" and venv_ver != eff_py.version:
            findings.append(
                Finding(
                    severity="error",
                    code="VENV_MISMATCH",
                    runtime="python",
                    message=f".venv Python({venv_ver}) != 목표({eff_py.version}) — .venv 재구축 필요",
                )
            )

    # 2) Live `asdf current` check + PATH shadowing check
    current_map = asdf_current_in_dir(repo_path)
    if current_map is None:
        return findings

    for rt in active:
        eff = effective.get(rt)
        if not eff or eff.version == "-":
            continue
        if rt in current_map:
            cur_ver, _cur_src, installed = current_map[rt]
            if not installed:
                findings.append(
                    Finding(
                        severity="error",
                        code="NOT_INSTALLED",
                        runtime=rt,
                        message=f"asdf current 기준 {rt} {cur_ver} 미설치",
                    )
                )
            elif cur_ver != eff.version:
                findings.append(
                    Finding(
                        severity="error",
                        code="EXEC_MISMATCH",
                        runtime=rt,
                        message=f"asdf current({cur_ver}) != .tool-versions 해석값({eff.version})",
                    )
                )

        cmd = RUNTIME_PRIMARY_BIN.get(rt)
        if cmd:
            asdf_target = asdf_which_in_dir(cmd, repo_path)
            path_bin = _resolve_user_path_bin(cmd, asdf_target) if asdf_target else shutil.which(cmd)
            if path_bin and asdf_target:
                is_shim = os.path.basename(os.path.dirname(path_bin)) == "shims"
                same_real = os.path.realpath(path_bin) == os.path.realpath(asdf_target)
                if not is_shim and not same_real:
                    findings.append(
                        Finding(
                            severity="warn",
                            code="PATH_SHADOWED",
                            runtime=rt,
                            message=f"PATH 의 {cmd}({path_bin})가 asdf({asdf_target})를 가림",
                        )
                    )

    return findings

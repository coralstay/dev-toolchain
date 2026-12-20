# ---
# title: toolchain.formal.models
# description: workspace/formal-tools.tsv 순수 데이터 모델 · 스키마 검증 · 설치 계획 생성(함수형 코어)
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-20'
# updated_date: '2026-12-20'
# ---
# [왜] 정형·속성 검증 도구 매니페스트 파싱과 누락 도구 설치 계획을 순수 함수형 코어로 분리해
#   네트워크·서브프로세스 없이도 결정론적으로 검증할 수 있게 한다.
# [동작] formal-tools.tsv 행의 공급자·패키지 안전성·SHA-256 핀 형식을 검증하고,
#   누락된 도구만 선별해 공급자별 설치 단계 목록을 생성한다.
# [확인] tests/test_formal.py 및 tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 실제 바이너리 탐지와 다운로드·설치 실행은 toolchain.formal.installer가 담당한다.
"""Pure data models, manifest validation, and installation planner for `dev-toolchain formal`."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from toolchain.core.errors import ManifestError
from toolchain.core.tsv import read_tsv_records

VALID_PROVIDERS = frozenset({"brew", "elan", "jar", "uv-tool", "pip-pkg"})
_REQUIRED_COLUMNS = 5
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]*$")
_SHA256_NOTE_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
_IMPORT_NOTE_RE = re.compile(r"^check-import:([A-Za-z_][A-Za-z0-9_.]*)$")


@dataclass(frozen=True)
class FormalTool:
    """Declarative specification for one optional formal or property verification tool."""

    tool_id: str
    category: str
    provider: str
    package: str
    binary: str
    note: str

    @property
    def expected_sha256(self) -> str | None:
        """Return pinned 64-hex SHA-256 checksum for jar entries, or None."""
        match = _SHA256_NOTE_RE.match(self.note)
        return match.group(1) if match else None

    @property
    def import_module(self) -> str | None:
        """Return target Python import module name for pip-pkg entries, or None."""
        match = _IMPORT_NOTE_RE.match(self.note)
        return match.group(1) if match else None


@dataclass(frozen=True)
class FormalToolStatus:
    """Observed installation status of a single formal tool on the host."""

    tool: FormalTool
    installed: bool
    resolved_path: str | None
    detail: str


@dataclass(frozen=True)
class FormalInstallAction:
    """Declarative planned installation action for a missing formal tool."""

    tool_id: str
    provider: str
    display: str
    argv: tuple[str, ...]
    package: str
    expected_sha256: str | None = None


def _validate_provider_contract(
    provider: str,
    package: str,
    note: str,
    location: str,
) -> None:
    if provider not in VALID_PROVIDERS:
        raise ManifestError(f"{location} 지원하지 않는 provider: {provider!r}")
    if provider == "jar":
        if not package.startswith("https://") or not _SHA256_NOTE_RE.match(note):
            raise ManifestError(
                f"{location} jar 항목은 https:// URL과 sha256:<64hex> 비고가 필수입니다"
            )
        return
    if not _SAFE_TOKEN_RE.match(package):
        raise ManifestError(f"{location} 안전하지 않은 package 이름: {package!r}")
    if provider == "pip-pkg" and not _IMPORT_NOTE_RE.match(note):
        raise ManifestError(f"{location} pip-pkg 항목은 check-import:<모듈명> 비고가 필수입니다")


def _validate_formal_row(
    row_fields: Sequence[str],
    source_label: str,
    line_number: int,
) -> FormalTool:
    location = f"{source_label}:{line_number}"
    tool_id, category, provider, package, binary = (
        field.strip() for field in row_fields[:_REQUIRED_COLUMNS]
    )
    note = row_fields[_REQUIRED_COLUMNS].strip() if len(row_fields) > _REQUIRED_COLUMNS else ""
    _validate_provider_contract(provider, package, note, location)
    if not _SAFE_TOKEN_RE.match(tool_id) or not _SAFE_TOKEN_RE.match(binary):
        raise ManifestError(f"{location} 안전하지 않은 id 또는 binary 이름입니다")
    return FormalTool(tool_id, category, provider, package, binary, note)


def load_formal_tools(manifest_path: str | Path) -> list[FormalTool]:
    """Read and validate workspace/formal-tools.tsv into FormalTool entries."""
    path = Path(manifest_path)
    records = read_tsv_records(
        str(path),
        _REQUIRED_COLUMNS,
        optional_columns=1,
        missing_hint="workspace/formal-tools.tsv 경로를 확인하십시오",
    )
    tools: list[FormalTool] = []
    seen_ids: set[str] = set()
    for record in records:
        entry = _validate_formal_row(record.cells, path.name, record.line_number)
        if entry.tool_id in seen_ids:
            raise ManifestError(f"{path.name}: 중복된 도구 id입니다: {entry.tool_id}")
        seen_ids.add(entry.tool_id)
        tools.append(entry)
    return tools


def filter_formal_tools(
    tools: Sequence[FormalTool],
    category: str | None = None,
) -> list[FormalTool]:
    """Filter manifest entries by optional category."""
    if not category:
        return list(tools)
    return [entry for entry in tools if entry.category == category]


def _build_single_install_action(entry: FormalTool, python_executable: str) -> FormalInstallAction:
    if entry.provider == "brew":
        argv = ("brew", "install", "--formula", "--", entry.package)
        return FormalInstallAction(entry.tool_id, entry.provider, " ".join(argv), argv, entry.package)
    if entry.provider == "elan":
        argv = ("elan", "toolchain", "install", entry.package)
        return FormalInstallAction(entry.tool_id, entry.provider, " ".join(argv), argv, entry.package)
    if entry.provider == "uv-tool":
        argv = ("uv", "tool", "install", "--", entry.package)
        return FormalInstallAction(entry.tool_id, entry.provider, " ".join(argv), argv, entry.package)
    if entry.provider == "pip-pkg":
        argv = (python_executable, "-m", "pip", "install", "--", entry.package)
        return FormalInstallAction(entry.tool_id, entry.provider, " ".join(argv), argv, entry.package)
    return FormalInstallAction(
        entry.tool_id,
        entry.provider,
        f"download-jar-verified {entry.package} -> tlc",
        (),
        entry.package,
        expected_sha256=entry.expected_sha256,
    )


def plan_formal_installs(
    statuses: Sequence[FormalToolStatus],
    python_executable: str = "python3",
) -> list[FormalInstallAction]:
    """Build ordered, missing-only install actions (never upgrading or removing installed tools)."""
    order_rank = {"brew": 0, "elan": 1, "jar": 2, "uv-tool": 3, "pip-pkg": 4}
    missing_entries = [item.tool for item in statuses if not item.installed]
    sorted_entries = sorted(missing_entries, key=lambda item: (order_rank.get(item.provider, 9), item.tool_id))
    return [_build_single_install_action(entry, python_executable) for entry in sorted_entries]


__all__ = [
    "VALID_PROVIDERS",
    "FormalInstallAction",
    "FormalTool",
    "FormalToolStatus",
    "filter_formal_tools",
    "load_formal_tools",
    "plan_formal_installs",
]

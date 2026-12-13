# ---
# title: readme_parser
# description: bin/README.md 문서 목록 및 toolchain.core.tsv 위임 기반 workspace/tools-ignore.tsv 파서 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 readme_parser.py 는 심링크로 `*.bak` 을 가리키는 `bin/README.md` 를 그대로 열람해 격리 규칙을
#   우회했고(CWE-59), 공백 전용 셀·정수 센티널 결함이 있었다. 닐 포드(The Hard Parts Ch.7 Shared Kernel),
#   톰 롱(굳코드 배드코드 Ch.4), OWASP ASVS v5.0, CWE-59, quarantined-context-guard,
#   Papadakis et al. Mutation Testing Advances(DOI: 10.1016/bs.adcom.2018.03.015)에 따라
#   공통 TSV 코덱·ManifestError·심링크/격리 차단·명시적 Enum 섹션 상태로 정비한다.
# [동작] 입력: bin/README.md 또는 tools-ignore.tsv 경로 → 처리: core.tsv.read_tsv_records 위임으로 3열·비공백 검증,
#   구분값·중복 키 검증 및 README 2·3절 백틱 명령 추출 → 출력: 문서화 명령 집합 또는 {(구분, 대상): 사유} 딕셔너리
# [확인] tests/test_tools_audit.py, tests/test_round2_regressions.py
#   (test_17_load_tools_ignore_rejects_whitespace_only_cell_with_manifest_error)로 검증한다.
# [한계] bin/README.md 는 `## 2.` 표와 `## 3.` 백틱 목록 섹션 규약을 따른다고 가정한다.
"""Parsers for bin/README.md command inventory and workspace/tools-ignore.tsv."""

from __future__ import annotations

import os
import re
from enum import Enum

from toolchain.core.errors import ManifestError
from toolchain.core.paths import is_quarantined_bak_path
from toolchain.core.tsv import read_tsv_records

from .models import IGNORE_KINDS

_TABLE_COMMAND_RE = re.compile(r"^\|\s*`([^`]+)`\s*\|")
_BACKTICK_RE = re.compile(r"`([^`]+)`")


class _ReadmeSection(Enum):
    NONE = "none"
    TABLE = "table"
    BACKTICK = "backtick"


def load_tools_ignore(ignore_file_path: str) -> dict[tuple[str, str], str]:
    """Read workspace/tools-ignore.tsv via core.tsv into {(kind, key): reason}, raising ManifestError on faults."""
    ignores: dict[tuple[str, str], str] = {}
    if not os.path.lexists(ignore_file_path):
        return ignores

    records = read_tsv_records(ignore_file_path, 3)  # ---- 1
    for record in records:
        ignore_kind, ignore_key, reason = (cell.strip() for cell in record.cells)
        if ignore_kind not in IGNORE_KINDS:
            raise ManifestError(
                f"{ignore_file_path}:{record.line_number}: "
                f"알 수 없는 구분 {ignore_kind!r} ({'/'.join(IGNORE_KINDS)} 중 하나)"
            )
        entry_key = (ignore_kind, ignore_key)
        if entry_key in ignores:
            raise ManifestError(
                f"{ignore_file_path}:{record.line_number}: "
                f"중복된 제외 항목입니다: {ignore_kind} {ignore_key}"
            )
        ignores[entry_key] = reason
    return ignores


def _is_readable_readme_file(readme_path: str) -> bool:
    return (
        not is_quarantined_bak_path(readme_path)
        and not os.path.islink(readme_path)
        and os.path.isfile(readme_path)
    )


def parse_bin_readme_commands(readme_path: str) -> set[str] | None:
    """Extract documented command names from bin/README.md sections 2 (table) and 3 (backtick list)."""
    if not _is_readable_readme_file(readme_path):
        return None
    commands: set[str] = set()
    section = _ReadmeSection.NONE
    try:
        with open(readme_path, encoding="utf-8") as readme_file:
            raw_lines = readme_file.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return None

    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if stripped.startswith("## 2."):  # ---- 2
            section = _ReadmeSection.TABLE
            continue
        if stripped.startswith("## 3."):
            section = _ReadmeSection.BACKTICK
            continue
        if stripped.startswith("## "):
            section = _ReadmeSection.NONE
            continue
        if section is _ReadmeSection.TABLE:
            table_command_match = _TABLE_COMMAND_RE.match(stripped)
            if table_command_match:
                commands.add(table_command_match.group(1))
        elif section is _ReadmeSection.BACKTICK and stripped.startswith("`"):
            commands.update(_BACKTICK_RE.findall(stripped))
    return commands


# ======== 노트 ========
# 1 공유 TSV 파서(core.tsv) 위임으로 공백 전용 셀·중복 키 차단
#   설명: 3열·비공백 검증을 read_tsv_records 에 위임해 `pyproject\t   \treason` 같은 공백 전용
#   셀과 중복 제외 항목을 모두 ManifestError 로 일관되게 거부한다.
#   관련: scripts/toolchain/core/tsv.py, tests/test_round2_regressions.py (test_17)
#   개념: SSOT 파서, Fail-Closed
# 2 bin/README.md 2절 표·3절 백틱 목록 섹션 규약 파싱
#   설명: 자체 제작 도구는 2절 마크다운 표 첫 열에서, `@oss` 핀 도구는 3절 백틱 목록에서
#   추출해 실제 ~/githubs/bin 심링크 집합과 문서 드리프트를 대조한다.
#   관련: tests/test_tools_audit.py
#   개념: 문서-구현 정합성 감사

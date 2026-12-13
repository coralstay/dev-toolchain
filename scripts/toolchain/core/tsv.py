# ---
# title: tsv
# description: 워크스페이스 TSV 매니페스트 읽기(TsvRecord)·검증·결정적 직렬화를 담당하는 공용 코덱 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 read_tsv_rows 는 행번호와 원문을 반환하지 않아 load_tools·load_tools_ignore 가 파일 읽기·공백 검증을
#   이중 구현했고, str.splitlines() 의 유니코드 줄분리(U+2028/U+2029/NEL) 분할, NUL 바이트 통과,
#   render_tsv_manifest() 의 개행·탭·'#' 주입, *.bak 직접 읽기 무방비 결함이 있었다. 마틴 파울러(리팩터링 2판
#   Extract Module), 닐 포드(The Hard Parts Ch.7 Shared Kernel), 스티브 맥코넬(Code Complete 2 Ch.8),
#   마틴 클레프만(DDIA 데이터 인코딩 무결성), 톰 롱(굳코드 배드코드 Ch.4 왕복 불변식),
#   RFC 3629(https://www.rfc-editor.org/rfc/rfc3629),
#   IANA TSV(https://www.iana.org/assignments/media-types/text/tab-separated-values)에 따라
#   엄격한 LF/CRLF 분리·셀 직렬화 방벽·*.bak 격리를 통합한다.
# [동작] 입력: TSV 경로·필수/선택 열 개수 또는 직렬화 행 목록 → 처리: *.bak 격리 차단, 엄격 LF/CRLF 분리,
#   주석·빈줄 제외, 열 수·공백·제어문자·NUL·유니코드 줄바꿈·'#' 접두 거부, 결정적 정렬 직렬화 →
#   출력: TsvRecord 목록·행 튜플 목록 또는 왕복 불변식을 만족하는 TSV 문자열
# [확인] tests/test_workspace.py, tests/test_tools_audit.py, tests/test_round2_regressions.py,
#   tests/test_round5_regressions.py 로 검증한다.
# [한계] 탭·개행·제어문자를 필드 값 안에 포함하는 이스케이프 TSV 는 지원하지 않는다(매니페스트 형식 규약).
"""Shared TSV manifest reader (TsvRecord), validator, and deterministic serializer."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import NamedTuple

from .errors import ManifestError
from .paths import is_quarantined_bak_path

_FORBIDDEN_TSV_CELL_CHARS: frozenset[str] = frozenset(
    {
        "\t",
        "\n",
        "\r",
        "\x00",
        "\x0b",
        "\x0c",
        "\x1c",
        "\x1d",
        "\x1e",
        "\x85",
        "\u2028",
        "\u2029",
    }
)
_FORBIDDEN_HEADER_LINE_CHARS: frozenset[str] = _FORBIDDEN_TSV_CELL_CHARS - {"\t"}


class TsvRecord(NamedTuple):
    """Single validated TSV manifest line retaining source line number and raw line text."""

    line_number: int
    cells: tuple[str, ...]
    raw_line: str


def validate_tsv_cell(cell: str, *, is_first_column: bool = False) -> None:  # ---- 1
    """Reject empty/whitespace-only cells, NUL/tab/newline/Unicode line breaks, or leading '#' in col 0."""
    if not cell.strip():
        raise ManifestError(f"TSV 필드는 비어 있거나 공백만 포함할 수 없습니다: {cell!r}")
    if any(char in _FORBIDDEN_TSV_CELL_CHARS for char in cell):
        raise ManifestError(f"TSV 필드에 탭·개행·NUL·유니코드 줄분리 문자를 포함할 수 없습니다: {cell!r}")
    if is_first_column and cell.lstrip().startswith("#"):
        raise ManifestError(f"TSV 첫 번째 필드는 주석 접두사 '#' 으로 시작할 수 없습니다: {cell!r}")


def _split_strict_lf_lines(raw_text: str) -> list[str]:
    normalized = raw_text.replace("\r\n", "\n")
    if normalized.endswith("\n"):
        normalized = normalized[:-1]
    return normalized.split("\n") if normalized else []


def read_tsv_records(
    manifest_path: str,
    required_columns: int,
    optional_columns: int = 0,
    *,
    missing_hint: str = "먼저 'workspace capture' 로 만드세요",
) -> list[TsvRecord]:
    """Read and validate a tab-separated manifest into TsvRecord items, raising ManifestError."""
    if is_quarantined_bak_path(manifest_path):
        raise ManifestError(f"격리 파일(*.bak)은 매니페스트로 읽을 수 없습니다: {manifest_path}")
    try:
        with open(manifest_path, encoding="utf-8", newline="") as manifest_file:
            lines = _split_strict_lf_lines(manifest_file.read())
    except FileNotFoundError as exc:
        raise ManifestError(f"목록 파일이 없습니다: {manifest_path} ({missing_hint})") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestError(f"목록 파일을 읽을 수 없습니다: {manifest_path}: {exc}") from exc

    records: list[TsvRecord] = []
    max_columns = required_columns + optional_columns
    column_spec = (
        f"{required_columns}~{max_columns}개" if optional_columns else f"{required_columns}개"
    )
    for line_number, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if not (required_columns <= len(parts) <= max_columns) or not all(  # ---- 2
            part.strip() for part in parts
        ):
            raise ManifestError(
                f"{manifest_path}:{line_number}: 탭으로 나뉜 값 "
                f"{column_spec}가 필요합니다: {line!r}"
            )
        for column_index, part in enumerate(parts):
            validate_tsv_cell(part, is_first_column=(column_index == 0))
        records.append(TsvRecord(line_number=line_number, cells=tuple(parts), raw_line=line))
    return records


def read_tsv_rows(
    manifest_path: str,
    required_columns: int,
    optional_columns: int = 0,
    *,
    missing_hint: str = "먼저 'workspace capture' 로 만드세요",
) -> list[tuple[str, ...]]:
    """Read and validate a tab-separated manifest into cell tuples, raising ManifestError."""
    return [
        record.cells
        for record in read_tsv_records(
            manifest_path,
            required_columns,
            optional_columns=optional_columns,
            missing_hint=missing_hint,
        )
    ]


def render_tsv_manifest(header_lines: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    """Deterministically serialize validated header comments and sorted TSV rows with trailing LF."""
    for header_line in header_lines:
        if any(char in _FORBIDDEN_HEADER_LINE_CHARS for char in header_line):
            raise ManifestError(f"TSV 헤더 줄에 개행·제어문자를 포함할 수 없습니다: {header_line!r}")
    validated_rows: list[tuple[str, ...]] = []
    for row in rows:
        row_tuple = tuple(row)
        if not row_tuple:
            raise ManifestError("TSV 행은 비어 있을 수 없습니다")
        for column_index, cell in enumerate(row_tuple):
            validate_tsv_cell(cell, is_first_column=(column_index == 0))
        validated_rows.append(row_tuple)
    sorted_rows = sorted(validated_rows)  # ---- 3
    lines = list(header_lines) + ["\t".join(row) for row in sorted_rows]
    return "\n".join(lines) + "\n"


__all__ = [
    "TsvRecord",
    "read_tsv_records",
    "read_tsv_rows",
    "render_tsv_manifest",
    "validate_tsv_cell",
]

# ======== 노트 ========
# 1 TSV 왕복 불변식 직렬화 방벽(RFC 3629, IANA TSV)
#   설명: validate_tsv_cell 과 render_tsv_manifest 는 직렬화 전 모든 셀의 탭·개행·NUL·유니코드
#   줄바꿈·1열 '#' 접두사를 거부해 `read_tsv_records(render_tsv_manifest(rows)) == rows` 왕복 불변식을 보장한다.
#   관련: tests/test_round5_regressions.py
#   개념: 왕복 불변식, 레코드 주입 방어
# 2 공백 전용 셀·제어문자 거부 및 엄격 LF/CRLF 파싱(Fail-Closed)
#   설명: `all(parts)` 만 검사하거나 `str.splitlines()` 를 쓰면 공백 전용 셀·NUL·U+2028 줄분리
#   문자가 통과·분할되므로 엄격 LF/CRLF 분리와 셀별 validate_tsv_cell 검증으로 즉시 차단한다.
#   관련: tests/test_round2_regressions.py, tests/test_round5_regressions.py
#   개념: 입력 방벽, Fail-Closed
# 3 결정적 출력(TASK-176 B5)
#   설명: 행을 사전순 정렬하고 고정 머리 주석과 LF 로 직렬화해 같은 머신 상태에서 capture 를
#   두 번 돌리면 바이트 단위까지 동일하다.
#   관련: TASK-176 B5, tests/test_workspace.py (test_capture_is_deterministic)
#   개념: 결정성, 멱등성

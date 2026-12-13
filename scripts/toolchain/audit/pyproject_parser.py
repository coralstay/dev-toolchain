# ---
# title: pyproject_parser
# description: PEP 621 pyproject.toml [project.scripts] 추출기(tomllib + 삼중따옴표 동치 Python 3.9 폴백 전략)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 Python 3.9 폴백 파서가 `[project.scripts]` 의 단일행·멀티라인 삼중따옴표 문자열(`"""..."""`·
#   `'''...'''`)을 무음 폐기해 Python 3.11+ `tomllib` 과 차분 동치가 깨졌고, `_parse_header_segments` 가
#   McCabe CC=15(상한 12)를 초과했으며 프로덕션 호출자 없는 데드 코드 2건(`_parse_section_header`·
#   `_parse_key_value_line`)이 남아 있었다. 마틴 파울러(Remove Dead Code · Extract Function), 닐 포드(FF-03),
#   PEP 621(https://peps.python.org/pep-0621/), TOML v1.0.0(https://toml.io/en/v1.0.0)에 따라 정비한다.
# [동작] 입력: pyproject.toml 경로 → 처리: 3.11+ tomllib 우선, 3.9/3.10 은 삼중따옴표(단일행·멀티라인)·
#   중첩 배열·따옴표 도트 헤더·인라인 테이블·비문자열 값 제외를 지원하는 상태 머신 폴백 → 출력: {스크립트명: 진입점}
# [확인] tests/test_tools_audit.py, tests/test_advanced_quality.py
#   (test_dif01_pyproject_tomllib_vs_py39_fallback_parity), tests/test_round2_regressions.py 로 검증한다.
# [한계] 폴백 파서는 `[project.scripts]` 문자열 진입점 추출에 특화되며 일반 TOML 전체 문법 검증기는 아니다.
"""PEP 621 [project.scripts] parser with tomllib (3.11+) and TOML-aware Python 3.9 fallback."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_BARE_KEY_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]+")
_NON_STRING_LITERAL_RE = re.compile(
    r"^(?:true|false|[+-]?(?:0x[0-9A-Fa-f_]+|0o[0-7_]+|0b[01_]+|\d[\d_.:eE+-]*|inf|nan))$",
    re.IGNORECASE,
)
_ESCAPED_CHAR_MAP: dict[str, str] = {
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "f": "\f",
    "r": "\r",
    '"': '"',
    "\\": "\\",
}


@dataclass
class _PendingMultilineScript:
    """Accumulator for a multi-line triple-quoted string inside [project.scripts]."""

    key_name: str
    delim: str
    chunks: list[str] = field(default_factory=list)


@dataclass
class _FallbackParserState:
    """Mutable line-by-line state for the Python 3.9 TOML fallback parser."""

    scripts: dict[str, str] = field(default_factory=dict)
    current_section: tuple[str, ...] = ()
    multiline_delim: str | None = None
    pending_script: _PendingMultilineScript | None = None
    bracket_depth: int = 0


def _strip_toml_comment(raw_line: str) -> str:
    """Remove trailing `# ...` comment outside single, double, or triple-quoted TOML strings."""
    skip_until = 0
    for index, char in enumerate(raw_line):
        if index < skip_until:
            continue
        if raw_line.startswith(('"""', "'''"), index):
            close_index = _find_multiline_close(raw_line, index + 3, raw_line[index : index + 3])
            if close_index is None:
                return raw_line.strip()
            skip_until = close_index
        elif char in ('"', "'"):
            skip_until = _find_inline_string_end(raw_line, index)
        elif char == "#":
            return raw_line[:index].strip()
    return raw_line.strip()


def _unescape_double_quoted(raw_inner: str) -> str:
    chars: list[str] = []
    escaped = False
    for char in raw_inner:
        if escaped:
            chars.append(_ESCAPED_CHAR_MAP.get(char, char))
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        chars.append(char)
    if escaped:
        chars.append("\\")
    return "".join(chars)


def _decode_multiline_basic(raw_body: str) -> str:
    """Decode TOML v1.0.0 multi-line basic string body (line-ending backslash + escapes)."""
    collapsed = re.sub(r"\\[ \t]*\r?\n[ \t\r\n]*", "", raw_body)  # ---- 1
    return _unescape_double_quoted(collapsed)


def _parse_quoted_token(text: str) -> tuple[str, str] | None:
    """Parse leading TOML single- or double-quoted string, returning (value, remaining_text)."""
    if not text:
        return None
    quote = text[0]
    if quote == "'":
        end_index = text.find("'", 1)
        if end_index == -1:
            return None
        return text[1:end_index], text[end_index + 1 :]
    if quote == '"':
        escaped = False
        for index in range(1, len(text)):
            char = text[index]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                return _unescape_double_quoted(text[1:index]), text[index + 1 :]
        return None
    return None


def _parse_triple_quoted_inline(raw_value: str) -> tuple[str, str] | None:
    """Parse single-line triple-quoted TOML string returning (decoded_value, trailing_text)."""
    delim = raw_value[:3]
    if delim not in ('"""', "'''"):
        return None
    close_index = _find_multiline_close(raw_value, 3, delim)
    if close_index is None:
        return None
    raw_body = raw_value[3 : close_index - 3]
    decoded = _decode_multiline_basic(raw_body) if delim == '"""' else raw_body
    return decoded, raw_value[close_index:]


def _unwrap_header_brackets(cleaned_line: str) -> str | None:
    if not cleaned_line.startswith("[") or not cleaned_line.endswith("]"):
        return None
    inner = cleaned_line[1:-1].strip()
    if inner.startswith("[") or inner.endswith("]"):
        if not (inner.startswith("[") and inner.endswith("]")):
            return None
        inner = inner[1:-1].strip()
    return inner or None


def _parse_next_header_segment(remaining: str) -> tuple[str, str] | None:
    if remaining[0] in ('"', "'"):
        parsed = _parse_quoted_token(remaining)
        if parsed is None:
            return None
        return parsed[0], parsed[1].lstrip()
    bare_match = _BARE_KEY_PREFIX_RE.match(remaining)
    if bare_match is None:
        return None
    return bare_match.group(0), remaining[bare_match.end() :].lstrip()


def _parse_header_segments(cleaned_line: str) -> tuple[str, ...] | None:
    """Parse quote-aware dotted TOML table header segments from `[table]` or `[[table]]`."""
    inner = _unwrap_header_brackets(cleaned_line)
    if inner is None:
        return None

    segments: list[str] = []
    remaining = inner
    for _ in range(len(inner) + 1):
        parsed_segment = _parse_next_header_segment(remaining)
        if parsed_segment is None:
            return None
        segment, remaining = parsed_segment
        segments.append(segment)
        if not remaining:
            return tuple(segments)
        if not remaining.startswith("."):
            return None
        remaining = remaining[1:].lstrip()
        if not remaining:
            return None
    return None


def _split_key_assignment(cleaned_line: str) -> tuple[str, str] | None:
    """Split `key = value` supporting quoted or bare TOML keys."""
    if not cleaned_line:
        return None
    if cleaned_line[0] in ('"', "'"):
        parsed_key = _parse_quoted_token(cleaned_line)
        if parsed_key is None:
            return None
        key_name, remainder = parsed_key
        remainder = remainder.lstrip()
        if not remainder.startswith("="):
            return None
        raw_value = remainder[1:].strip()
    else:
        if "=" not in cleaned_line:
            return None
        raw_key, raw_value = cleaned_line.split("=", 1)
        key_name = raw_key.strip()
        if not _BARE_KEY_RE.match(key_name):
            return None
        raw_value = raw_value.strip()
    return (key_name, raw_value) if raw_value else None


def _find_multiline_close(line: str, start: int, delim: str) -> int | None:
    """Return index right after closing `\"\"\"`/`'''`, or None if still open."""
    if delim == "'''":
        found_index = line.find("'''", start)
        return found_index + 3 if found_index != -1 else None
    escaped = False
    for index in range(start, len(line)):
        if escaped:
            escaped = False
            continue
        if line[index] == "\\":
            escaped = True
            continue
        if line.startswith('"""', index):
            return index + 3
    return None


def _find_inline_string_end(line: str, start: int) -> int:
    """Return index right after a single-line TOML string starting at `start`."""
    quote = line[start]
    if quote == "'":
        found_index = line.find("'", start + 1)
        return found_index + 1 if found_index != -1 else len(line)
    escaped = False
    for index in range(start + 1, len(line)):
        if escaped:
            escaped = False
            continue
        if line[index] == "\\":
            escaped = True
            continue
        if line[index] == '"':
            return index + 1
    return len(line)


def _advance_toml_state(
    raw_line: str,
    multiline_delim: str | None,
    bracket_depth: int,
) -> tuple[str | None, int]:
    """Track multiline string delimiters and bracket/brace nesting using bounded iteration."""
    skip_until = 0
    for index, char in enumerate(raw_line):
        if index < skip_until:
            continue
        if multiline_delim is not None:
            close_index = _find_multiline_close(raw_line, index, multiline_delim)
            if close_index is None:
                return multiline_delim, bracket_depth
            multiline_delim = None
            skip_until = close_index
            continue
        if char == "#":
            break
        if raw_line.startswith('"""', index) or raw_line.startswith("'''", index):
            multiline_delim = raw_line[index : index + 3]
            skip_until = index + 3
        elif char in ('"', "'"):
            skip_until = _find_inline_string_end(raw_line, index)
        elif char in ("[", "{"):
            bracket_depth += 1
        elif char in ("]", "}"):
            bracket_depth = max(0, bracket_depth - 1)
    return multiline_delim, bracket_depth


def _split_top_level_commas(text: str) -> list[str]:
    """Split inline-table body on top-level commas outside quotes and nested delimiters."""
    entries: list[str] = []
    start = 0
    depth = 0
    skip_until = 0
    for index, char in enumerate(text):
        if index < skip_until:
            continue
        if text.startswith('"""', index) or text.startswith("'''", index):
            close_index = _find_multiline_close(text, index + 3, text[index : index + 3])
            skip_until = close_index if close_index is not None else len(text)
        elif char in ('"', "'"):
            skip_until = _find_inline_string_end(text, index)
        elif char in ("[", "{"):
            depth += 1
        elif char in ("]", "}"):
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            entries.append(text[start:index].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail:
        entries.append(tail)
    return entries


def _parse_inline_string_value(raw_value: str) -> str | None:
    if raw_value.startswith(('"""', "'''")):
        triple = _parse_triple_quoted_inline(raw_value)
        return triple[0] if triple is not None and not triple[1].strip() else None
    quoted = _parse_quoted_token(raw_value)
    return quoted[0] if quoted is not None and not quoted[1].strip() else None


def _parse_inline_scripts_table(raw_table: str) -> dict[str, str] | None:
    """Parse single-line inline `scripts = { ... }` table, ignoring non-string values."""
    stripped = raw_table.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    body = stripped[1:-1].strip()
    if not body:
        return {}
    parsed: dict[str, str] = {}
    for entry in _split_top_level_commas(body):
        split_pair = _split_key_assignment(entry)
        if split_pair is None:
            return None
        key_name, raw_value = split_pair
        if raw_value[0] in ('"', "'"):
            decoded_value = _parse_inline_string_value(raw_value)
            if decoded_value is None:
                return None
            parsed[key_name] = decoded_value
    return parsed


def _handle_triple_quoted_script_value(
    key_name: str,
    raw_value: str,
    scripts: dict[str, str],
) -> tuple[bool, _PendingMultilineScript | None]:
    triple = _parse_triple_quoted_inline(raw_value)
    if triple is not None:
        decoded_value, trailing = triple
        if trailing.strip():
            return False, None
        scripts[key_name] = decoded_value
        return True, None
    delim = raw_value[:3]
    first_chunk = raw_value[3:]
    initial_chunks = [first_chunk] if first_chunk else []
    return True, _PendingMultilineScript(  # ---- 2
        key_name=key_name, delim=delim, chunks=initial_chunks
    )


def _handle_scripts_section_line(
    cleaned: str,
    scripts: dict[str, str],
) -> tuple[bool, _PendingMultilineScript | None]:
    """Parse one line inside [project.scripts]; return (ok, optional pending multiline capture)."""
    split_pair = _split_key_assignment(cleaned)
    if split_pair is None:
        return False, None
    key_name, raw_value = split_pair
    if raw_value.startswith(('"""', "'''")):
        return _handle_triple_quoted_script_value(key_name, raw_value, scripts)
    if raw_value[0] in ('"', "'"):
        quoted = _parse_quoted_token(raw_value)
        if quoted is None or quoted[1].strip():
            return False, None
        scripts[key_name] = quoted[0]
        return True, None
    return bool(raw_value[0] in ("[", "{") or _NON_STRING_LITERAL_RE.match(raw_value)), None


def _consume_pending_multiline_line(
    raw_line: str,
    pending: _PendingMultilineScript,
    scripts: dict[str, str],
) -> tuple[bool, _PendingMultilineScript | None]:
    close_index = _find_multiline_close(raw_line, 0, pending.delim)
    if close_index is None:
        pending.chunks.append(raw_line)
        return True, pending
    trailing = _strip_toml_comment(raw_line[close_index:])
    if trailing:
        return False, None
    pending.chunks.append(raw_line[: close_index - 3])
    raw_body = "\n".join(pending.chunks)
    scripts[pending.key_name] = (
        _decode_multiline_basic(raw_body) if pending.delim == '"""' else raw_body
    )
    return True, None


def _handle_project_section_line(cleaned: str, scripts: dict[str, str]) -> bool:
    """Capture inline `scripts = { ... }` under [project]; return False on syntax error."""
    split_pair = _split_key_assignment(cleaned)
    if split_pair is None or split_pair[0] != "scripts" or not split_pair[1].startswith("{"):
        return True
    inline_scripts = _parse_inline_scripts_table(split_pair[1])
    if inline_scripts is None:
        return False
    scripts.update(inline_scripts)
    return True


def _process_fallback_line(raw_line: str, state: _FallbackParserState) -> bool:
    if state.pending_script is not None:
        ok, state.pending_script = _consume_pending_multiline_line(
            raw_line, state.pending_script, state.scripts
        )
        if state.pending_script is None:
            state.multiline_delim = None
        return ok
    if state.multiline_delim is not None or state.bracket_depth > 0:
        state.multiline_delim, state.bracket_depth = _advance_toml_state(
            raw_line, state.multiline_delim, state.bracket_depth
        )
        return True
    cleaned = _strip_toml_comment(raw_line)
    if not cleaned:
        return True
    if cleaned.startswith("["):
        section_segments = _parse_header_segments(cleaned)
        if section_segments is None:
            return False
        state.current_section = section_segments
        return True
    return _process_section_entry(raw_line, cleaned, state)


def _process_section_entry(raw_line: str, cleaned: str, state: _FallbackParserState) -> bool:
    if state.current_section == ("project", "scripts"):
        ok, pending = _handle_scripts_section_line(cleaned, state.scripts)
        if not ok:
            return False
        if pending is not None:
            state.pending_script = pending
            state.multiline_delim = pending.delim
            return True
    elif state.current_section == ("project",) and not _handle_project_section_line(
        cleaned, state.scripts
    ):
        return False
    state.multiline_delim, state.bracket_depth = _advance_toml_state(
        raw_line, state.multiline_delim, state.bracket_depth
    )
    return True


def parse_pyproject_scripts_fallback(pyproject_path: str) -> dict[str, str]:
    """Extract [project.scripts] using pure Python 3.9 stdlib without tomllib."""
    try:
        with open(pyproject_path, encoding="utf-8") as pyproject_file:
            raw_lines = pyproject_file.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return {}

    state = _FallbackParserState()
    for raw_line in raw_lines:
        if not _process_fallback_line(raw_line, state):
            return {}
    return {} if state.pending_script is not None else state.scripts


def parse_pyproject_scripts(pyproject_path: str) -> dict[str, str]:
    """Extract [project.scripts] from pyproject.toml using tomllib when available, else fallback."""
    try:  # ---- 3
        import tomllib  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError:
        tomllib = None

    if tomllib is None:
        return parse_pyproject_scripts_fallback(pyproject_path)

    try:
        with open(pyproject_path, "rb") as pyproject_file:
            document = tomllib.load(pyproject_file)
    except (OSError, ValueError):
        return {}

    project_table = document.get("project", {})
    if not isinstance(project_table, dict):
        return {}
    scripts_table = project_table.get("scripts", {})
    if not isinstance(scripts_table, dict):
        return {}
    return {
        str(script_name): entrypoint_spec
        for script_name, entrypoint_spec in scripts_table.items()
        if isinstance(entrypoint_spec, str)
    }


# ======== 노트 ========
# 1 TOML v1.0.0 줄 끝 백슬래시 트리밍 규칙
#   설명: 멀티라인 기본 문자열(`"""..."""`) 안의 줄 끝 `\` 와 뒤따르는 공백·개행은 TOML v1.0.0
#   규격대로 제거한 뒤 일반 이스케이프를 복원해 Python 3.11+ `tomllib` 과 동치 결과를 낸다.
#   관련: https://toml.io/en/v1.0.0, tests/test_advanced_quality.py (DIF-01)
#   개념: TOML v1.0.0, 차분 동치
# 2 Python 3.9 폴백의 삼중따옴표 멀티라인 상태 누적
#   설명: `[project.scripts]` 안에 여러 줄 `"""..."""`/`'''...'''` 값이 나오면 닫는 구분자를
#   만날 때까지 청크를 누적해 단일행·멀티라인 모두 `tomllib` 과 동일한 매핑을 반환한다.
#   관련: tests/test_round2_regressions.py (test_18_pyproject_parser_triple_quoted_parity_with_tomllib)
#   개념: 상태 머신 파서
# 3 Python 3.9+ 호환을 위한 가드된 tomllib 지연 import(FF-07)
#   설명: 시스템 Python 3.9(decision-26)에는 stdlib `tomllib` 이 없으므로 모듈 최상단에 두지
#   않고 `try/except ImportError` 내부에서 로드해 3.9/3.10 에서는 폴백 파서로 자동 전환한다.
#   관련: dev-toolchain decision-26, tests/test_advanced_quality.py (test_ff07_python39_stdlib_compatibility_guard)
#   개념: Python 3.9 호환성, 점진적 폴백

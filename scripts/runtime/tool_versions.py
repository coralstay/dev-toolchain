# ---
# title: tool_versions
# description: .tool-versions 의 # @oss·# @runtime-ignore 주석과 포맷을 보존하며 파싱·갱신·원자 저장하는 코덱
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 atomic_write_text 는 mkstemp 0600 권한 강등·심링크 절단·fsync 누락(EC-02)과 동시 쓰기
#   경합(Lost Update, CON-01)이 있었고, validate_runtime_name/validate_version_value 가 '--help' 옵션
#   주입(CWE-88)·NUL·ANSI 제어문자를 통과시켰으며, parse_tool_versions_file·atomic_write_text 가
#   *.bak 격리 파일과 저장소 탈출 심링크를 차단하지 못했다. 실용주의 프로그래머(DRY SSOT · Design by Contract),
#   스티브 맥코넬(Code Complete 2 Ch.8 입력 방벽), 마틴 클레프만(DDIA Ch.3·7), 톰 롱(굳코드 배드코드 Ch.4),
#   OWASP ASVS v5.0, POSIX.1-2024 rename(2), CWE-59/88/367 에 따라 보강한다.
# [동작] 입력: .tool-versions 원문·경로 및 (런타임, 목표 버전) → 처리: 엄격한 런타임/버전 토큰 검증,
#   *.bak 격리·저장소 경계 심링크 검증, 주석·@oss·@runtime-ignore·CRLF 보존 갱신 및 atomic_io 쓰기 →
#   출력: ToolVersionsDoc · 검증 경로 · 갱신 본문 · unified diff
# [확인] tests/test_runtime.py, tests/test_idempotency_and_properties.py, tests/test_advanced_quality.py,
#   tests/test_round5_regressions.py 로 검증한다.
# [한계] asdf 다중 버전 공백 나열(`python 3.14.11 3.12.13`)은 첫 번째 버전 토큰을 주 버전으로 다룬다.
"""Single source of truth codec for parsing, updating, diffing, and writing .tool-versions."""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass

from toolchain.core.atomic_io import (
    atomic_write_text as core_atomic_write_text,
)
from toolchain.core.paths import is_path_within, is_quarantined_bak_path

from .errors import ToolVersionsIOError
from .models import OssEntry, RuntimeEntry

_RUNTIME_LINE_RE = re.compile(r"^([ \t]*)([A-Za-z0-9_.-]+)([ \t]+)([^\s#]+)(.*)$")
_VALID_RUNTIME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_VALID_VERSION_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:+-]*\Z")
_RESERVED_RUNTIME_NAMES: frozenset[str] = frozenset({"all"})
_IGNORE_DIRECTIVE_PREFIX = "# @runtime-ignore "
_OSS_DIRECTIVE_PREFIX = "# @oss "
_OSS_MIN_TOKENS = 3
_OSS_WITH_URL_TOKENS = 4


def validate_runtime_name(runtime: str) -> None:
    """Reject empty, option-like ('--help'), traversal ('..'), reserved ('all'), or malformed names."""
    if not _VALID_RUNTIME_RE.match(runtime) or runtime in _RESERVED_RUNTIME_NAMES or ".." in runtime:
        raise ValueError(f"유효하지 않은 런타임 이름입니다: {runtime!r}")


def validate_version_value(version: str) -> None:
    """Reject empty, option-like, NUL/ANSI control chars, or shell/markdown metachars in versions."""
    if not _VALID_VERSION_RE.match(version) or ".." in version:
        raise ValueError(f"유효하지 않은 버전 값입니다(영숫자 시작·안전 문자만 허용): {version!r}")


def verify_tool_versions_confinement(tool_versions_path: str, allowed_root: str) -> str:  # ---- 1
    """Verify .tool-versions is non-.bak and stays within allowed_root; return single canonical path."""
    if not tool_versions_path or "\x00" in tool_versions_path:
        raise PermissionError(f"유효하지 않은 .tool-versions 경로입니다: {tool_versions_path!r}")
    if is_quarantined_bak_path(tool_versions_path):
        raise PermissionError(f"격리 파일(*.bak) .tool-versions 접근을 차단합니다: {tool_versions_path}")
    allowed_root_real = os.path.realpath(allowed_root)
    abs_path = os.path.abspath(tool_versions_path)
    parent_real = os.path.realpath(os.path.dirname(abs_path))
    if not is_path_within(parent_real, allowed_root_real, strict=False):
        raise PermissionError(f"허용된 저장소 경계를 벗어난 .tool-versions 경로입니다: {tool_versions_path}")
    if os.path.islink(abs_path):
        if not os.path.exists(abs_path):
            raise PermissionError(f"깨진 .tool-versions 심볼릭 링크를 차단합니다: {tool_versions_path}")
        resolved_target = os.path.realpath(abs_path)
        if is_quarantined_bak_path(resolved_target) or not is_path_within(
            resolved_target, allowed_root_real, strict=True
        ):
            raise PermissionError(
                f"저장소 밖 또는 격리 경로를 가리키는 .tool-versions 심볼릭 링크를 차단합니다: "
                f"{tool_versions_path}"
            )
        return resolved_target
    return os.path.join(parent_real, os.path.basename(abs_path))


@dataclass(frozen=True)
class ToolVersionsDoc:
    """Parsed view of a .tool-versions file preserving raw text and structured directives."""

    path: str
    raw_text: str
    runtimes: dict[str, RuntimeEntry]
    oss_lines: tuple[str, ...]
    ignored_runtimes: tuple[str, ...] = ()
    oss_entries: tuple[OssEntry, ...] = ()


def _parse_oss_directive(stripped_line: str) -> OssEntry | None:
    tail = stripped_line[len(_OSS_DIRECTIVE_PREFIX) :].strip()
    tokens = tail.split(None, _OSS_MIN_TOKENS)
    if len(tokens) < _OSS_MIN_TOKENS:
        return None
    url = tokens[3].strip() if len(tokens) == _OSS_WITH_URL_TOKENS else ""
    return OssEntry(
        domain=tokens[0],
        name=tokens[1],
        ref=tokens[2],
        url=url,
        raw_line=stripped_line,
    )


def _extract_ignored_tokens(stripped_line: str, ignored: list[str]) -> None:
    directive_tail = stripped_line[len(_IGNORE_DIRECTIVE_PREFIX) :].split("#", 1)[0]
    for token in directive_tail.replace(",", " ").split():
        if token and token not in ignored:
            ignored.append(token)


def _collect_comment_directive(
    stripped: str,
    oss_lines: list[str],
    oss_entries: list[OssEntry],
    ignored: list[str],
) -> None:
    if stripped.startswith(_OSS_DIRECTIVE_PREFIX):
        oss_lines.append(stripped)
        parsed_oss = _parse_oss_directive(stripped)
        if parsed_oss is not None:
            oss_entries.append(parsed_oss)
    elif stripped.startswith(_IGNORE_DIRECTIVE_PREFIX):
        _extract_ignored_tokens(stripped, ignored)


def parse_tool_versions_text(text: str, path: str = "<memory>") -> ToolVersionsDoc:
    """Parse runtime pins, # @oss directives, and # @runtime-ignore directives."""
    runtimes: dict[str, RuntimeEntry] = {}
    oss_lines: list[str] = []
    oss_entries: list[OssEntry] = []
    ignored: list[str] = []

    for line_number, raw_line in enumerate(text.splitlines(), 1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            _collect_comment_directive(stripped, oss_lines, oss_entries, ignored)
            continue
        runtime_match = _RUNTIME_LINE_RE.match(raw_line)
        if not runtime_match:
            continue
        runtime_name = runtime_match.group(2)
        version = runtime_match.group(4)
        runtimes[runtime_name] = RuntimeEntry(
            name=runtime_name, version=version, line_no=line_number
        )

    return ToolVersionsDoc(
        path=path,
        raw_text=text,
        runtimes=runtimes,
        oss_lines=tuple(oss_lines),
        ignored_runtimes=tuple(ignored),
        oss_entries=tuple(oss_entries),
    )


def parse_tool_versions_file(path: str) -> ToolVersionsDoc:
    """Read and parse .tool-versions, rejecting *.bak paths and wrapping OS/UTF-8 errors."""
    if is_quarantined_bak_path(path):
        raise ToolVersionsIOError(f"격리 파일(*.bak)은 읽을 수 없습니다 ({path})")
    try:
        with open(path, encoding="utf-8") as tool_versions_file:
            text = tool_versions_file.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise ToolVersionsIOError(f".tool-versions 를 읽을 수 없습니다 ({path}): {exc}") from exc
    return parse_tool_versions_text(text, path=path)


def _find_matching_runtime_lines(
    lines: list[str],
    runtime: str,
) -> list[tuple[int, re.Match[str]]]:
    matched_indices: list[tuple[int, re.Match[str]]] = []
    for line_index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        runtime_match = _RUNTIME_LINE_RE.match(line.rstrip("\r\n"))
        if runtime_match and runtime_match.group(2) == runtime:
            matched_indices.append((line_index, runtime_match))
    return matched_indices


def _locate_insertion_anchors(lines: list[str]) -> tuple[int, int]:
    last_runtime_index = -1
    first_directive_index = -1
    for line_index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            if first_directive_index == -1 and stripped.startswith(
                (_OSS_DIRECTIVE_PREFIX, _IGNORE_DIRECTIVE_PREFIX)
            ):
                first_directive_index = line_index
            continue
        if _RUNTIME_LINE_RE.match(line.rstrip("\r\n")):
            last_runtime_index = line_index
    return last_runtime_index, first_directive_index


def set_runtime_version(text: str, runtime: str, version: str) -> tuple[str, str | None]:
    """Return (updated_text, old_version), preserving comments, CRLF, and single-pin invariant."""
    validate_runtime_name(runtime)
    validate_version_value(version)
    if not text:
        return f"{runtime} {version}\n", None

    lines = text.splitlines(keepends=True)
    matched_indices = _find_matching_runtime_lines(lines, runtime)
    if matched_indices:
        first_index, first_match = matched_indices[0]
        _, last_match = matched_indices[-1]
        original_line = lines[first_index]
        line_ending = original_line[len(original_line.rstrip("\r\n")) :] or "\n"
        old_version = last_match.group(4)
        updated_line = (
            f"{first_match.group(1)}{first_match.group(2)}"
            f"{first_match.group(3)}{version}{first_match.group(5)}{line_ending}"
        )
        lines[first_index] = updated_line
        for duplicate_index, _ in reversed(matched_indices[1:]):  # ---- 2
            del lines[duplicate_index]
        return "".join(lines), old_version

    last_runtime_index, first_directive_index = _locate_insertion_anchors(lines)
    preferred_line_ending = (  # ---- 3
        "\r\n" if any(line.endswith("\r\n") for line in lines) else "\n"
    )
    new_entry = f"{runtime} {version}{preferred_line_ending}"
    if last_runtime_index != -1:
        if not lines[last_runtime_index].endswith("\n"):
            lines[last_runtime_index] += preferred_line_ending
        lines.insert(last_runtime_index + 1, new_entry)
    elif first_directive_index != -1:
        lines.insert(first_directive_index, new_entry)
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += preferred_line_ending
        lines.append(new_entry)

    return "".join(lines), None


def build_unified_diff(old_text: str, new_text: str, label: str) -> str:
    """Build a readable unified diff between old and new .tool-versions contents."""
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{label}",
        tofile=f"b/{label}",
        n=2,
    )
    return "".join(diff)


def atomic_write_text(path: str, content: str) -> None:
    """Atomically write UTF-8 text rejecting *.bak targets and preserving symlink, mode, flock, fsync."""
    if is_quarantined_bak_path(path):
        raise ToolVersionsIOError(f"격리 파일(*.bak)에는 쓸 수 없습니다 ({path})")
    try:
        core_atomic_write_text(
            path, content, follow_symlink=True, preserve_mode=True, use_lock=True
        )
    except OSError as exc:
        raise ToolVersionsIOError(f".tool-versions 를 쓸 수 없습니다 ({path}): {exc}") from exc


# ======== 노트 ========
# 1 .tool-versions 저장소 경계 및 *.bak 심링크 격리 검증(CWE-59)
#   설명: 저장소 밖·타담당 저장소·격리 파일(*.bak)을 가리키는 .tool-versions 심링크를
#   dry-run 읽기와 실제 쓰기 양쪽에서 단일 정규 경로로 차단해 비밀 누출과 교차 소유 덮어쓰기를 막는다.
#   관련: scripts/runtime/patch_planner.py, scripts/runtime/patch_applier.py, tests/test_round5_regressions.py
#   개념: 심층 방어, CWE-59
# 2 중복 런타임 핀 단일화(멱등 수렴)
#   설명: 동일 런타임이 여러 줄 선언된 파일은 마지막 줄의 값을 old_version 으로 보고하면서
#   첫 번째 선언 위치에 인라인 주석을 보존해 갱신하고 나머지 중복 줄은 제거한다.
#   관련: tests/test_idempotency_and_properties.py (test_duplicate_runtime_lines_converge_and_stay_idempotent)
#   개념: 단일 핀 불변식, 멱등성
# 3 기존 개행 스타일(CRLF/LF) 보존
#   설명: 기존 .tool-versions 가 CRLF 를 쓰고 있으면 신규 삽입 줄도 CRLF 를 유지해 불필요한
#   개행 혼합 diff 를 만들지 않는다.
#   관련: tests/test_advanced_quality.py (test_pw03_tool_versions_pairwise)
#   개념: 포맷 보존

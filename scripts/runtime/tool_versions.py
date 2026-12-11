# ---
# title: tool_versions
# description: .tool-versions 파일의 # @oss 주석과 기존 포맷을 100% 보존하며 런타임 핀을 파싱·갱신·원자적 저장하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] `asdf set` 명령은 .tool-versions 를 다시 쓸 때 `# @oss` 주석과 헤더 주석을 모두 삭제하는 문제가 실제 작업
#   (databases · handcrafted-cpp, 2026-12-11)에서 확인되었다. 주석 무손실 파서·라이터가 필수다.
# [동작] 입력: .tool-versions 원문 또는 경로, (런타임, 목표 버전) → 처리: 줄 단위 정규식으로 기존 런타임 버전 토큰만
#   치환하거나 적절한 위치에 삽입하고 unified diff 생성 및 임시파일+os.replace 원자적 저장 → 출력: 파싱 결과 · 갱신 본문 · diff
# [확인] tests/test_runtime.py 에서 주석 보존, 인라인 주석 유지, 신규 파일 생성, 원자적 쓰기 테스트로 검증한다.
# [한계] asdf 의 다중 버전 공백 나열(`python 3.14.11 3.12.13`)은 첫 번째 버전 토큰을 주 버전으로 다루며,
#   `# @oss` 라인 수정은 이 모듈 범위 밖(추후 oss_sync.py 책임)이다.
from __future__ import annotations

import difflib
import os
import re
import tempfile
from dataclasses import dataclass

from .models import RuntimeEntry

_RUNTIME_LINE_RE = re.compile(r"^([ \t]*)([A-Za-z0-9_.-]+)([ \t]+)([^\s#]+)(.*)$")


@dataclass(frozen=True)
class ToolVersionsDoc:
    """Parsed view of a .tool-versions file preserving raw text."""

    path: str
    raw_text: str
    runtimes: dict[str, RuntimeEntry]
    oss_lines: tuple[str, ...]


def parse_tool_versions_text(text: str, path: str = "<memory>") -> ToolVersionsDoc:
    """Parse runtime pins and # @oss directives without modifying the text."""
    runtimes: dict[str, RuntimeEntry] = {}
    oss_lines: list[str] = []
    for idx, raw_line in enumerate(text.splitlines(), 1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            if stripped.startswith("# @oss "):
                oss_lines.append(stripped)
            continue
        match = _RUNTIME_LINE_RE.match(raw_line)
        if not match:
            continue
        name = match.group(2)
        version = match.group(4)
        runtimes[name] = RuntimeEntry(name=name, version=version, line_no=idx)
    return ToolVersionsDoc(
        path=path,
        raw_text=text,
        runtimes=runtimes,
        oss_lines=tuple(oss_lines),
    )


def parse_tool_versions_file(path: str) -> ToolVersionsDoc:
    """Read and parse an existing .tool-versions file."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return parse_tool_versions_text(text, path=path)


def set_runtime_version(text: str, runtime: str, version: str) -> tuple[str, str | None]:
    """Return (updated_text, old_version) while preserving all comments and formatting."""
    if not text:
        return f"{runtime} {version}\n", None

    lines = text.splitlines(keepends=True)
    # 1) Replace existing runtime line in-place, preserving indentation and trailing comments.
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _RUNTIME_LINE_RE.match(line.rstrip("\r\n"))
        if match and match.group(2) == runtime:
            eol = line[len(line.rstrip("\r\n")) :] or "\n"
            old_version = match.group(4)
            new_line = f"{match.group(1)}{match.group(2)}{match.group(3)}{version}{match.group(5)}{eol}"
            lines[i] = new_line
            return "".join(lines), old_version

    # 2) Not present yet: insert after the last existing runtime line,
    #    or right before the first `# @oss ` block (keeping leading header comments above it).
    last_runtime_idx = -1
    first_oss_idx = -1
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            if first_oss_idx == -1 and stripped.startswith("# @oss "):
                first_oss_idx = i
            continue
        if _RUNTIME_LINE_RE.match(line.rstrip("\r\n")):
            last_runtime_idx = i

    new_entry = f"{runtime} {version}\n"
    if last_runtime_idx != -1:
        if not lines[last_runtime_idx].endswith("\n"):
            lines[last_runtime_idx] += "\n"
        lines.insert(last_runtime_idx + 1, new_entry)
    elif first_oss_idx != -1:
        lines.insert(first_oss_idx, new_entry)
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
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
    """Atomically write UTF-8 text via a sibling temporary file + os.replace."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tool-versions.tmp.", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

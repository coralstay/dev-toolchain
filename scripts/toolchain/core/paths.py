# ---
# title: paths
# description: I/O 없는 순수 워크스페이스 경로 SSOT Value Object(WorkspacePaths) 및 XDG·경로 경계 유틸리티
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 core/paths.py 가 workspace 전용 `brew --prefix` subprocess 호출과 `uv_tool_dir` 를 포함해
#   순수 Value Object 격리와 CRP(로버트 C. 마틴 클린 소프트웨어)를 깨뜨렸고, to_manifest()의 HOME
#   축약이 traversal·심링크·대소문자 경로를 누출했으며, scope_root_dir()가 fail-open 이고 is_path_within('.')
#   가 실패했다. 최범균(도메인 주도 개발 시작하기 Ch.1 Value Object), 닐 포드(The Hard Parts Ch.7 Shared Kernel),
#   톰 롱(굳코드 배드코드 Ch.4 Fail-Closed 경계 방어), 실용주의 프로그래머(Design by Contract),
#   PEP 257(https://peps.python.org/pep-0257/), XDG Base Directory Spec
#   (https://specifications.freedesktop.org/basedir-spec/latest/), RFC 3986 §3.2.1
#   (https://www.rfc-editor.org/rfc/rfc3986#section-3.2.1), CWE-22/59/200 에 따라 순수 경로·격리·비식별 커널을 보강한다.
# [동작] 입력: 환경변수(WORKSPACE_ROOT·HOME·WORKSPACE_MANIFEST_DIR·XDG_DATA_HOME 등) 및 경로·URL 문자열 →
#   처리: 순수 경로 정규화·isabs XDG 검증·strict 경계 판정·상대 경로/심링크 격리·*.bak 격리 검사·
#   ~ 축약/복원·URI userinfo 비식별화 → 출력: 불변 WorkspacePaths 값 객체 및 검증된 안전 경로
# [확인] tests/test_workspace.py, tests/test_advanced_quality.py, tests/test_round2_regressions.py,
#   tests/test_round5_regressions.py 로 검증한다.
# [한계] 외부 프로세스(brew) 프로브는 포함하지 않으며 workspace 계층의 전용 어댑터가 맡는다.
"""Pure I/O-free workspace path SSOT Value Object and POSIX/XDG path boundary utilities."""

from __future__ import annotations

import os
import re
import sys
import unicodedata
from dataclasses import dataclass

DEFAULT_OWNER_PATTERNS: tuple[str, ...] = (
    "git@github.com:coralstay/",
    "https://github.com/coralstay/",
)
_MIN_PRINTABLE_ASCII = 32
_DEL_ASCII = 127
_WINDOWS_DRIVE_RE = re.compile(r"\A[A-Za-z]:")


def resolve_xdg_dir(env_var: str, home_dir: str, default_relative_path: str) -> str:
    """Resolve an XDG base directory, ignoring empty or non-absolute values per XDG spec."""
    configured = os.environ.get(env_var, "")
    if configured and os.path.isabs(configured):  # ---- 1
        return os.path.normpath(configured)
    return os.path.normpath(os.path.join(home_dir, default_relative_path))


def is_path_within(
    candidate_path: str,
    base_path: str | None,
    *,
    strict: bool = False,
) -> bool:
    """Return True when candidate_path equals or lies inside base_path (strict excludes equal)."""
    if not base_path:
        return False
    normalized_candidate = os.path.normpath(candidate_path)
    normalized_base = os.path.normpath(base_path)
    if not os.path.isabs(normalized_candidate) and not os.path.isabs(normalized_base):
        normalized_candidate = os.path.abspath(normalized_candidate)
        normalized_base = os.path.abspath(normalized_base)
    if normalized_candidate == normalized_base:
        return not strict
    prefix = "/" if normalized_base == "/" else normalized_base + os.sep  # ---- 2
    return normalized_candidate.startswith(prefix)


def relative_path_segments(candidate_path: str, base_path: str) -> list[str]:
    """Return path components strictly below base_path, or [] if equal/outside."""
    if not is_path_within(candidate_path, base_path, strict=True):
        return []
    relative_path = os.path.relpath(os.path.normpath(candidate_path), os.path.normpath(base_path))
    return [segment for segment in relative_path.split(os.sep) if segment and segment != "."]


def _has_bak_segment(raw_path: str) -> bool:
    normalized = raw_path.replace("\\", "/")
    return any(segment.lower().endswith(".bak") for segment in normalized.split("/") if segment)


def is_quarantined_bak_path(candidate_path: str) -> bool:  # ---- 3
    """Return True when any raw, symlink-target, or realpath segment ends with .bak (case-insensitive)."""
    if not candidate_path or "\x00" in candidate_path:
        return False
    if _has_bak_segment(candidate_path):
        return True
    try:
        if os.path.islink(candidate_path) and _has_bak_segment(os.readlink(candidate_path)):
            return True
        real_path = os.path.realpath(candidate_path)
    except OSError:
        return False
    return _has_bak_segment(real_path)


def validate_safe_relative_path(raw_path: str, label: str = "경로") -> str:  # ---- 4
    """Validate that raw_path is a clean relative POSIX path without traversal, drive, or control chars."""
    if not raw_path or raw_path != raw_path.strip():
        raise ValueError(f"{label} 은 비어 있거나 앞뒤 공백을 포함할 수 없습니다: {raw_path!r}")
    if any(ord(char) < _MIN_PRINTABLE_ASCII or ord(char) == _DEL_ASCII for char in raw_path):
        raise ValueError(f"{label} 에 제어문자 또는 NUL 바이트를 포함할 수 없습니다: {raw_path!r}")
    if "\\" in raw_path or _WINDOWS_DRIVE_RE.match(raw_path):
        raise ValueError(f"{label} 에 백슬래시 또는 드라이브 문자를 사용할 수 없습니다: {raw_path!r}")
    if os.path.isabs(raw_path) or raw_path.startswith("/"):
        raise ValueError(f"{label} 은 절대 경로일 수 없습니다: {raw_path!r}")
    segments = raw_path.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        raise ValueError(f"{label} 에 '.', '..', 빈 경로 세그먼트를 포함할 수 없습니다: {raw_path!r}")
    return raw_path


def _check_ancestor_symlinks_within(root_dir: str, segments: list[str], root_real: str) -> None:
    current = root_dir
    for segment in segments:
        current = os.path.join(current, segment)
        if os.path.islink(current):
            if not os.path.exists(current):
                raise ValueError(f"깨진 상위 심볼릭 링크를 허용하지 않습니다: {current}")
            if not is_path_within(os.path.realpath(current), root_real, strict=False):
                raise ValueError(f"루트 밖을 가리키는 상위 심볼릭 링크를 차단합니다: {current}")


def resolve_confined_path(
    root_dir: str,
    rel_path: str,
    *,
    allow_leaf_symlink: bool = False,
) -> str:
    """Join root_dir and validated rel_path while rejecting symlink-ancestor or target escapes."""
    clean_rel = validate_safe_relative_path(rel_path)
    root_real = os.path.realpath(root_dir)
    segments = clean_rel.split("/")
    _check_ancestor_symlinks_within(root_dir, segments[:-1], root_real)
    joined_path = os.path.join(root_dir, clean_rel)
    parent_real = os.path.realpath(os.path.dirname(joined_path))
    if not is_path_within(parent_real, root_real, strict=False):
        raise ValueError(f"상위 경로가 허용 루트 밖으로 벗어납니다: {rel_path!r}")
    if not allow_leaf_symlink:
        if os.path.islink(joined_path) and not os.path.exists(joined_path):
            raise ValueError(f"깨진 심볼릭 링크 대상을 허용하지 않습니다: {rel_path!r}")
        if not is_path_within(os.path.realpath(joined_path), root_real, strict=True):
            raise ValueError(f"대상 경로가 허용 루트 밖으로 벗어납니다: {rel_path!r}")
    return joined_path


def redact_url_userinfo(raw_url: str) -> str:  # ---- 5
    """Redact URI userinfo (`scheme://user:pass@host/...` -> `scheme://***@host/...`) per RFC 3986 §3.2.1."""
    scheme_separator = raw_url.find("://")
    if scheme_separator == -1:
        return raw_url
    authority_start = scheme_separator + 3
    path_start = len(raw_url)
    for delimiter in ("/", "?", "#"):
        found_index = raw_url.find(delimiter, authority_start)
        if found_index != -1 and found_index < path_start:
            path_start = found_index
    authority = raw_url[authority_start:path_start]
    at_index = authority.rfind("@")
    if at_index == -1:
        return raw_url
    host_part = authority[at_index + 1 :]
    return f"{raw_url[:authority_start]}***@{host_part}{raw_url[path_start:]}"


def is_case_insensitive_filesystem(reference_path: str) -> bool:
    """Return True when the filesystem hosting reference_path (or macOS default) is case-insensitive."""
    probe = os.path.realpath(reference_path)
    while probe and probe != os.sep and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    base_name = os.path.basename(probe)
    swapped = base_name.swapcase()
    if swapped != base_name and os.path.exists(probe):
        sibling = os.path.join(os.path.dirname(probe), swapped)
        try:
            return os.path.exists(sibling) and os.path.samefile(probe, sibling)
        except OSError:
            return sys.platform == "darwin"
    return sys.platform == "darwin"


def resolve_default_repo_root() -> str:
    """Return the dev-toolchain repository root derived from this module's real path."""
    core_dir = os.path.dirname(os.path.realpath(__file__))
    return os.path.abspath(os.path.join(core_dir, "..", "..", ".."))


def _normalize_path_segments(segments: list[str], *, case_insensitive: bool) -> list[str]:
    normalized = [unicodedata.normalize("NFC", segment) for segment in segments]
    if case_insensitive:
        return [segment.casefold() for segment in normalized]
    return normalized


def _redact_against_home_base(
    normalized_raw: str,
    home_base: str,
    *,
    case_insensitive: bool,
) -> str | None:
    if not home_base or home_base == "/":
        return None
    raw_segments = [segment for segment in normalized_raw.split("/") if segment]
    home_segments = [segment for segment in home_base.split("/") if segment]
    if len(raw_segments) < len(home_segments):
        return None
    raw_head = _normalize_path_segments(
        raw_segments[: len(home_segments)], case_insensitive=case_insensitive
    )
    home_head = _normalize_path_segments(home_segments, case_insensitive=case_insensitive)
    if raw_head != home_head:
        return None
    remaining = raw_segments[len(home_segments) :]
    return "~" if not remaining else "~/" + "/".join(remaining)


@dataclass(frozen=True)
class WorkspacePaths:
    """Immutable workspace path SSOT shared by workspace, audit, and runtime packages."""

    repo_root: str
    githubs_root: str
    home: str
    manifest_dir: str
    global_tool_versions: str
    owner_patterns: tuple[str, ...] = DEFAULT_OWNER_PATTERNS
    toolchain_install: str = ""

    @classmethod
    def from_env(cls, *, repo_root: str | None = None) -> WorkspacePaths:  # ---- 6
        """Build an immutable WorkspacePaths instance from environment overrides and defaults."""
        resolved_repo = os.path.abspath(repo_root or resolve_default_repo_root())
        githubs_root = os.path.abspath(
            os.environ.get("WORKSPACE_ROOT") or os.path.join(resolved_repo, "..", "..")
        )
        home = os.path.abspath(os.environ.get("HOME") or os.path.expanduser("~"))
        manifest_dir = os.path.abspath(
            os.environ.get("WORKSPACE_MANIFEST_DIR") or os.path.join(resolved_repo, "workspace")
        )
        global_tool_versions = os.path.abspath(
            os.environ.get("TOOL_VERSIONS_FILE") or os.path.join(resolved_repo, ".tool-versions")
        )
        raw_patterns = os.environ.get("WORKSPACE_OWNER_PATTERNS")
        if raw_patterns:
            owner_patterns = tuple(
                owner_pattern for owner_pattern in raw_patterns.split(",") if owner_pattern
            )
        else:
            owner_patterns = DEFAULT_OWNER_PATTERNS
        toolchain_install = os.environ.get("WORKSPACE_TOOLCHAIN_INSTALL") or os.path.join(
            resolved_repo, "install.sh"
        )
        return cls(
            repo_root=resolved_repo,
            githubs_root=githubs_root,
            home=home,
            manifest_dir=manifest_dir,
            global_tool_versions=global_tool_versions,
            owner_patterns=owner_patterns,
            toolchain_install=toolchain_install,
        )

    @property
    def repos_file(self) -> str:
        """Return the path to workspace/repos.tsv."""
        return os.path.join(self.manifest_dir, "repos.tsv")

    @property
    def links_file(self) -> str:
        """Return the path to workspace/links.tsv."""
        return os.path.join(self.manifest_dir, "links.tsv")

    @property
    def tools_file(self) -> str:
        """Return the path to workspace/tools.tsv."""
        return os.path.join(self.manifest_dir, "tools.tsv")

    @property
    def tools_ignore_file(self) -> str:
        """Return the path to workspace/tools-ignore.tsv."""
        return os.path.join(self.manifest_dir, "tools-ignore.tsv")

    def scope_root_dir(self, scope: str) -> str:
        """Return the base directory for a links.tsv scope ('githubs' or 'home')."""
        if scope == "githubs":
            return self.githubs_root
        if scope == "home":
            return self.home
        raise ValueError(f"유효하지 않은 링크 범위입니다: {scope!r} ('githubs' 또는 'home' 만 허용)")

    def to_manifest(self, raw_path: str) -> str:  # ---- 7
        """Redact a $HOME-prefixed path to '~' (normalizing traversal, realpath, and FS casing)."""
        if not os.path.isabs(raw_path):
            return raw_path
        normalized_raw = os.path.normpath(raw_path)
        if normalized_raw == os.path.normpath(self.home):
            return "~"
        case_insensitive = is_case_insensitive_filesystem(self.home)
        home_bases = (os.path.normpath(self.home), os.path.realpath(self.home))
        for home_base in home_bases:
            redacted = _redact_against_home_base(
                normalized_raw, home_base, case_insensitive=case_insensitive
            )
            if redacted is not None:
                return redacted
        return normalized_raw

    def from_manifest(self, manifest_target: str) -> str:
        """Expand a '~'-prefixed manifest path back to the active $HOME directory."""
        if manifest_target == "~":
            return self.home
        if manifest_target.startswith("~/"):
            normalized_home = os.path.normpath(self.home)
            if normalized_home == "/":
                return "/" + manifest_target[2:]
            return normalized_home + manifest_target[1:]
        return manifest_target


__all__ = [
    "DEFAULT_OWNER_PATTERNS",
    "WorkspacePaths",
    "is_case_insensitive_filesystem",
    "is_path_within",
    "is_quarantined_bak_path",
    "redact_url_userinfo",
    "relative_path_segments",
    "resolve_confined_path",
    "resolve_default_repo_root",
    "resolve_xdg_dir",
    "validate_safe_relative_path",
]

# ======== 노트 ========
# 1 XDG Base Directory Spec 상대 경로 무시 규칙
#   설명: XDG 규격에 따라 XDG_* 환경변수 값이 비어 있거나 절대 경로가 아니면 무효로 간주하고
#   HOME 하위 기본 경로를 사용한다.
#   관련: tests/test_advanced_quality.py (test_mt08_xdg_relative_path_equals_unset)
#   개념: XDG Base Directory Spec
# 2 루트('/')·상대 경로('.') 및 후행 슬래시 경계 안전 처리(EC-13)
#   설명: base_path 가 `'/'` 일 때 `base + os.sep` 가 `'//'` 로 변질되는 결함과 두 경로 모두
#   상대 경로(`'a/b'`, `'.'`)일 때 접두사 비교가 실패하는 결함을 정규화·abspath 로 차단한다.
#   관련: tests/test_round2_regressions.py, tests/test_round5_regressions.py
#   개념: 경로 경계 불변식
# 3 격리 백업(*.bak) 경로 공용 가드(quarantined-context-guard, CWE-59)
#   설명: 원시 경로·readlink 대상·realpath 의 모든 경로 세그먼트를 대소문자 비구분(`.lower().endswith(".bak")`)
#   으로 검사해 macOS APFS 의 `.BAK`/`.Bak` 변형과 심링크 우회를 한 곳에서 일관되게 차단한다.
#   관련: scripts/toolchain/core/tsv.py, scripts/runtime/signal_detector.py, scripts/toolchain/audit/
#   개념: 격리 경계 SSOT
# 4 상대 경로·심링크 상위 탈출 차단(CWE-22, CWE-59)
#   설명: 매니페스트 경로의 절대 경로·`..`·백슬래시·제어문자·NUL 및 루트 밖으로 탈출하는 상위
#   심볼릭 링크를 거부해 모든 파일시스템 조작을 허용 루트 안으로 격리한다.
#   관련: scripts/toolchain/core/ownership.py, scripts/toolchain/workspace/linker.py
#   개념: Fail-Closed 입력 방벽
# 5 RFC 3986 §3.2.1 URI userinfo 비식별화(CWE-532)
#   설명: `https://user:token@host/path` 형태의 원격 URL 출력·로그·JSON 직렬화 시 자격증명을
#   `***@` 로 가려 평문 토큰 노출을 차단한다.
#   관련: scripts/toolchain/workspace/presenter.py, scripts/toolchain/workspace/bootstrapper.py
#   개념: RFC 3986 §3.2.1, 민감정보 비식별화
# 6 githubs 루트·HOME·목록 위치 결정
#   설명: 스크립트 실제 위치(심볼릭 링크를 풀어서)의 저장소 두 단계 위를 githubs 루트로 본다.
#   oss_sync.sh 와 같은 가정이며 테스트는 WORKSPACE_ROOT·WORKSPACE_MANIFEST_DIR·HOME 으로 격리한다.
#   관련: scripts/oss_sync.sh (노트 1), tests/test_workspace.py
#   개념: SSOT, 테스트 격리
# 7 목록에 홈 절대 경로를 남기지 않음(TASK-176 B4, CWE-200)
#   설명: $HOME 으로 시작하는 절대 대상은 normpath·realpath·대소문자 비구분 FS 정규화 후
#   `~` 로 축약해 `/Users/<이름>` 이나 `/private/tmp` 별칭이 공개 매니페스트에 노출되지 않게 한다.
#   관련: TASK-176 B4, tests/test_workspace.py, tests/test_round5_regressions.py
#   개념: 이식성, 개인경로 비노출

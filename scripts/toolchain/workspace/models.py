# ---
# title: models
# description: workspace 도메인 모델(WorkspaceContext·Tool·Step·ClassifiedTool·상태 열거형)·Homebrew/uv 프로브
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 WorkspaceContext 가 WorkspacePaths 의 7개 필드를 복사해 매 호출마다 to_paths() 로 재생성했고,
#   workspace 전용 probe_homebrew_prefix·uv_tool_dir 가 core/paths.py 에 누출되어 CRP 를 위반했으며,
#   상태 문자열("OK"·"MISSING"·"WRONG-REMOTE" 등)과 "cask:" 접두사가 6개 모듈에 원시 리터럴로 산재했다.
#   로버트 C. 마틴(클린 소프트웨어 CRP), 닐 포드(The Hard Parts Ch.3·7), 마틴 파울러(Replace Primitive with Object)에
#   따라 WorkspacePaths 직접 합성·(str, Enum) 상태 열거형·Tool.cask_package·프로브 어댑터로 정비한다.
# [동작] 입력: 환경변수 또는 테스트 속성 오버라이드 → 처리: 불변 WorkspacePaths 합성·프로세스 그룹 안전
#   brew 프로브·XDG 기반 uv_tool_dir 해석 → 출력: WorkspaceContext·StateCheckResult·상태 열거형 및 값 객체
# [확인] tests/test_workspace.py, tests/test_idempotency_and_properties.py,
#   tests/test_round2_regressions.py 로 검증한다.
# [한계] 기존 테스트 호환을 위해 WorkspaceContext.root/home/manifest_dir 속성 대입을 허용하며
#   내부 _paths 를 불변 교체한다.
"""Domain models, (str, Enum) states, Homebrew/uv probing, and WorkspacePaths-backed WorkspaceContext."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import replace
from enum import Enum
from typing import NamedTuple

from toolchain.core.paths import (
    DEFAULT_OWNER_PATTERNS,
    WorkspacePaths,
    resolve_xdg_dir,
)
from toolchain.core.process import run_captured

PROBE_TIMEOUT_SECONDS = 15
REPO_SCAN_MAX_DEPTH = 3
SCAN_EXCLUDE_TOP = ("opensource", ".worktrees")
SCAN_EXCLUDE_NAMES = (".git", ".venv", "node_modules")
HOME_LINK_DIRS = ("", ".local/bin", ".oh-my-zsh/custom/plugins")
DEFAULT_GIT_TIMEOUT = 300
SCOPES = ("githubs", "home")

REPOS_HEADER = (
    "# workspace/repos.tsv - ~/githubs 아래 저장소 배치 목록 (SSOT, TASK-176)",
    "# 형식: <경로><TAB><원격 URL><TAB><담당>",
    "#   경로: githubs 루트 기준 상대 경로. 경로순 정렬",
    (
        "#   담당(TASK-179): claude(이 저장소들을 맡은 Claude 세션) · "
        "antigravity · claude-other(다른 Claude 세션) · null(소유자 없음/공용)"
    ),
    "#   목록에 없는 경로의 담당 = 그 경로를 품은 가장 가까운 목록 저장소의 담당. 없으면 unknown(유저에게 묻는다)",
    "#   조회: dev-toolchain workspace owner <경로>",
    "# 범위: 깊이 1~3, coralstay 소유 원격만. opensource/ 는 .tool-versions(@oss)가 관리해 뺀다",
    "# 갱신: dev-toolchain workspace capture (손으로 고쳐도 되지만 capture 가 다시 쓴다)",
)
LINKS_HEADER = (
    "# workspace/links.tsv - ~/githubs 워크스페이스가 기대는 심볼릭 링크 목록 (SSOT, TASK-176)",
    "# 형식: <범위><TAB><링크><TAB><대상>",
    "#   범위 githubs: 링크는 githubs 루트 기준 상대 경로 / home: $HOME 기준 상대 경로",
    "#   대상: readlink 값 그대로. 단 $HOME 으로 시작하는 절대 경로는 ~ 로 적는다",
    "# 규칙(TASK-177, tests/test_workspace.py 가 검사):",
    "#   R1 home .local/bin/<명령> 의 대상은 ~/githubs/bin/<같은 이름> (~/githubs/bin 이 유일한 허브)",
    "#   R2 githubs bin/* 와 home .local/bin/* 의 이름 집합이 같다",
    "#   R3 opensource/in-use/<이름>/ 을 가리키는 대상은 버전 폴더가 아니라 current 를 거친다",
    "# 정렬: (범위, 링크)",
    "# 갱신: dev-toolchain workspace capture (손으로 고쳐도 되지만 capture 가 다시 쓴다)",
)

TOOL_PROVIDERS = ("brew", "cask", "uv-tool", "oss", "repo", "system", "prereq")
PREREQ_ORDER = ("xcode-clt", "homebrew", "git", "python3", "uv", "java", "claude", "enclave-ssh-queue")
PREREQ_METHODS = ("manual", "xcode-clt", "dev-toolchain")
PREREQ_CHECKS = ("which", "run", "cask")
ALLOWED_PREREQ_RUN_PROBES: frozenset[tuple[str, ...]] = frozenset({("xcode-select", "-p")})
BLOCKING_PREREQS = ("xcode-clt", "homebrew")
CASK_PREFIX = "cask:"
CHECK_PREFIX = "check: "
BUILD_PREFIX = "build: "
OSS_IN_USE = "opensource/in-use/"
GRADLE_NOTE = "./gradlew installDist"
VENV_NOTE = "uv venv .venv && uv pip install --python .venv -e ."
BREW_SAFE_ENV = {
    "HOMEBREW_NO_INSTALL_UPGRADE": "1",
    "HOMEBREW_NO_INSTALL_CLEANUP": "1",
    "HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK": "1",
}
DEFAULT_TOOLS_TIMEOUT = 3600
PROBE_TIMEOUT = PROBE_TIMEOUT_SECONDS
TOOLS_HEADER = (
    "# workspace/tools.tsv - ~/githubs/bin 명령과 선행 도구의 설치 목록 (SSOT, TASK-178)",
    "# 형식: <명령><TAB><공급자><TAB><패키지>[<TAB><비고>]",
    "#   brew     Homebrew formula. 패키지 = formula 이름(Cellar 폴더 이름)",
    "#   cask     Homebrew cask. 패키지 = cask 이름",
    "#   uv-tool  uv tool install. 패키지 = 파이썬 패키지 이름",
    "#   oss      dev-toolchain sync(.tool-versions @oss)가 만든다. 패키지 = opensource/in-use/<이름>",
    (
        "#   repo     내 저장소 파일. 패키지 = 저장소 경로(githubs 루트 기준). "
        "비고 'build: <명령>' 은 저장소 안에서 돌릴 빌드"
    ),
    "#   system   macOS 기본. 패키지 = 실제 경로. 설치하지 않는다",
    "#   prereq   선행 도구. 명령 = 도구 id, 패키지 = 설치 방법(manual | xcode-clt | dev-toolchain | cask:<이름>),",
    "#            비고 = 확인 방법('check: which <명령>' | 'check: run <명령...>' | 'check: cask <이름>')",
    (
        "#            xcode-clt·homebrew 가 없으면 tools install 은 안내만 하고 멈춘다"
        "(sudo·GUI 가 필요해 dev-toolchain install 몫)"
    ),
    (
        "# 정렬: prereq 행 먼저(xcode-clt homebrew git python3 uv java claude enclave-ssh-queue 순, "
        "그 밖은 이름순), 이어서 명령 이름순"
    ),
    "# 갱신: dev-toolchain workspace tools capture (명령 행만 bin/* 실체로 다시 쓰고 prereq 행은 그대로 둔다)",
    "# 새 Mac 에서 처음부터:",
    "#   1. xcode-select --install                          (Xcode Command Line Tools: git·python3)",
    "#   2. curl -fsSL .../dev-toolchain/.../install.sh | sh  (dev-toolchain install: Homebrew·asdf·런타임)",
    "#   3. dev-toolchain workspace bootstrap                (저장소 clone + 링크)",
    "#   4. dev-toolchain sync                               (opensource/in-use)",
    "#   5. dev-toolchain workspace tools install            (brew·cask·uv tool·sync·저장소 빌드·link)",
    "#   6. dev-toolchain workspace status && dev-toolchain workspace tools status",
)


class _TextEnum(str, Enum):
    """Python 3.9+ str-backed Enum whose str() always returns the raw string value."""

    def __str__(self) -> str:
        return str(self.value)


class RepoState(_TextEnum):
    """Disk compliance state of one listed repository."""

    OK = "OK"
    MISSING = "MISSING"
    WRONG_REMOTE = "WRONG-REMOTE"


class LinkState(_TextEnum):
    """Disk compliance state of one listed symlink."""

    OK = "OK"
    MISSING = "MISSING"
    NOT_A_LINK = "NOT-A-LINK"
    WRONG_TARGET = "WRONG-TARGET"
    DANGLING = "DANGLING"


class ToolState(_TextEnum):
    """Disk compliance state of one listed tool or prerequisite."""

    OK = "OK"
    MISSING = "MISSING"
    WRONG_PROVIDER = "WRONG-PROVIDER"


class StateCheckResult(NamedTuple):
    """Structured (state, detail) check result preserving 2-tuple unpacking compatibility."""

    state: str
    detail: str


class Tool(NamedTuple):
    """Single row from workspace/tools.tsv representing a prerequisite or ~/githubs/bin command."""

    command: str
    provider: str
    package: str
    note: str
    line: str

    def __getattr__(self, attribute_name: str) -> str:
        """Preserve legacy `.cmd` attribute access without violating FF-05 field naming."""
        if attribute_name == "cmd":
            return self.command
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {attribute_name!r}")

    @property
    def is_prereq(self) -> bool:
        """Return True when this tools.tsv row describes a prerequisite tool."""
        return self.provider == "prereq"

    @property
    def cask_package(self) -> str | None:
        """Return the Homebrew cask name when package uses the `cask:` prefix, else None."""
        if self.package.startswith(CASK_PREFIX):
            return self.package[len(CASK_PREFIX) :]
        return None


class Step(NamedTuple):
    """Single planned installation command step."""

    text: str
    argv: list[str]
    env: dict[str, str] | None = None
    cwd: str | None = None


class ClassifiedTool(NamedTuple):
    """Provider classification of a resolved executable path (Connascence of Name + tuple compat)."""

    provider: str
    package: str
    version: str
    note: str


def probe_homebrew_prefix(timeout_seconds: int = PROBE_TIMEOUT_SECONDS) -> str | None:  # ---- 1
    """Resolve Homebrew prefix from HOMEBREW_PREFIX or `brew --prefix` using process-group safe capture."""
    raw_prefix = os.environ.get("HOMEBREW_PREFIX") or ""
    if not raw_prefix and shutil.which("brew"):
        try:
            probe_result = run_captured(["brew", "--prefix"], timeout_seconds=timeout_seconds)
            raw_prefix = probe_result.stdout.strip() if probe_result.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            raw_prefix = ""
    return os.path.realpath(raw_prefix) if raw_prefix else None


def uv_tool_dir_for_home(home_dir: str) -> str:
    """Resolve uv tool directory from UV_TOOL_DIR or XDG_DATA_HOME per XDG Base Directory Spec."""
    configured = os.environ.get("UV_TOOL_DIR")
    if not configured:
        xdg_data = resolve_xdg_dir("XDG_DATA_HOME", home_dir, os.path.join(".local", "share"))
        configured = os.path.join(xdg_data, "uv", "tools")
    return os.path.realpath(configured)


class WorkspaceContext:  # ---- 2
    """Mutable-compatible facade directly composing immutable WorkspacePaths."""

    def __init__(self, paths: WorkspacePaths | None = None) -> None:
        """Initialize context from an explicit WorkspacePaths instance or environment defaults."""
        self._paths = paths if paths is not None else WorkspacePaths.from_env()
        self._brew_prefix: str | None = None
        self._brew_prefix_known = False

    def to_paths(self) -> WorkspacePaths:
        """Return the composed immutable WorkspacePaths instance."""
        return self._paths

    @property
    def repo_root(self) -> str:
        """Return the dev-toolchain repository root path."""
        return self._paths.repo_root

    @repo_root.setter
    def repo_root(self, value: str) -> None:
        self._paths = replace(self._paths, repo_root=value)

    @property
    def root(self) -> str:
        """Return the ~/githubs workspace root path."""
        return self._paths.githubs_root

    @root.setter
    def root(self, value: str) -> None:
        self._paths = replace(self._paths, githubs_root=value)

    @property
    def home(self) -> str:
        """Return the user HOME directory path."""
        return self._paths.home

    @home.setter
    def home(self, value: str) -> None:
        self._paths = replace(self._paths, home=value)

    @property
    def manifest_dir(self) -> str:
        """Return the directory holding workspace/*.tsv manifest files."""
        return self._paths.manifest_dir

    @manifest_dir.setter
    def manifest_dir(self, value: str) -> None:
        self._paths = replace(self._paths, manifest_dir=value)

    @property
    def global_tool_versions(self) -> str:
        """Return the global SSOT .tool-versions path."""
        return self._paths.global_tool_versions

    @global_tool_versions.setter
    def global_tool_versions(self, value: str) -> None:
        self._paths = replace(self._paths, global_tool_versions=value)

    @property
    def owner_patterns(self) -> tuple[str, ...]:
        """Return allowed remote URL prefixes owned by this workspace."""
        return self._paths.owner_patterns

    @owner_patterns.setter
    def owner_patterns(self, value: tuple[str, ...]) -> None:
        self._paths = replace(self._paths, owner_patterns=tuple(value))

    @property
    def toolchain_install(self) -> str:
        """Return the path to dev-toolchain's install.sh entrypoint."""
        return self._paths.toolchain_install

    @toolchain_install.setter
    def toolchain_install(self, value: str) -> None:
        self._paths = replace(self._paths, toolchain_install=value)

    @property
    def repos_file(self) -> str:
        """Return the path to workspace/repos.tsv."""
        return self._paths.repos_file

    @property
    def links_file(self) -> str:
        """Return the path to workspace/links.tsv."""
        return self._paths.links_file

    @property
    def tools_file(self) -> str:
        """Return the path to workspace/tools.tsv."""
        return self._paths.tools_file

    @property
    def tools_ignore_file(self) -> str:
        """Return the path to workspace/tools-ignore.tsv."""
        return self._paths.tools_ignore_file

    def brew_prefix(self) -> str | None:
        """Return Homebrew prefix realpath via HOMEBREW_PREFIX or `brew --prefix`, or None."""
        if not self._brew_prefix_known:
            self._brew_prefix = probe_homebrew_prefix(timeout_seconds=PROBE_TIMEOUT)
            self._brew_prefix_known = True
        return self._brew_prefix

    def uv_tool_dir(self) -> str:
        """Return the resolved uv tools directory honoring UV_TOOL_DIR and XDG_DATA_HOME."""
        return uv_tool_dir_for_home(self._paths.home)

    def scope_root_dir(self, scope: str) -> str:
        """Return the base directory for a links.tsv scope ('githubs' or 'home')."""
        return self._paths.scope_root_dir(scope)

    def base(self, scope: str) -> str:
        """Backward-compatible alias for scope_root_dir()."""
        return self.scope_root_dir(scope)

    def to_manifest(self, raw_path: str) -> str:
        """Redact a $HOME-prefixed path to '~' for portable manifest serialization."""
        return self._paths.to_manifest(raw_path)

    def from_manifest(self, manifest_target: str) -> str:
        """Expand a '~'-prefixed manifest target back to the active $HOME directory."""
        return self._paths.from_manifest(manifest_target)


__all__ = [
    "ALLOWED_PREREQ_RUN_PROBES",
    "BLOCKING_PREREQS",
    "BREW_SAFE_ENV",
    "BUILD_PREFIX",
    "CASK_PREFIX",
    "CHECK_PREFIX",
    "DEFAULT_GIT_TIMEOUT",
    "DEFAULT_OWNER_PATTERNS",
    "DEFAULT_TOOLS_TIMEOUT",
    "GRADLE_NOTE",
    "HOME_LINK_DIRS",
    "LINKS_HEADER",
    "OSS_IN_USE",
    "PREREQ_CHECKS",
    "PREREQ_METHODS",
    "PREREQ_ORDER",
    "PROBE_TIMEOUT",
    "PROBE_TIMEOUT_SECONDS",
    "REPOS_HEADER",
    "REPO_SCAN_MAX_DEPTH",
    "SCAN_EXCLUDE_NAMES",
    "SCAN_EXCLUDE_TOP",
    "SCOPES",
    "TOOLS_HEADER",
    "TOOL_PROVIDERS",
    "VENV_NOTE",
    "ClassifiedTool",
    "LinkState",
    "RepoState",
    "StateCheckResult",
    "Step",
    "Tool",
    "ToolState",
    "WorkspaceContext",
    "probe_homebrew_prefix",
    "uv_tool_dir_for_home",
]

# ======== 노트 ========
# 1 Homebrew 위치를 하드코딩하지 않음(TASK-178)
#   설명: HOMEBREW_PREFIX 가 있으면 쓰고 없으면 `brew --prefix` 로 묻는다. Cellar·Caskroom
#   경로는 여기서 만든다. arm64·Intel 위치가 다르고 check-hardcoded-paths 가 리터럴을 막는다.
#   관련: scripts/lib/core.sh (lt_homebrew_prefix), scripts/lint/check-hardcoded-paths.sh, TASK-178
#   개념: 경로 비하드코딩
# 2 불변 WorkspacePaths 합성과 홈 경로 비노출 위임(TASK-176 B4)
#   설명: githubs 루트·HOME·목록 위치 결정과 $HOME -> `~` 치환은 toolchain.core.paths.WorkspacePaths
#   에 직접 위임하며, 테스트의 속성 대입 호환성을 위해 setter 에서 불변 replace 만 수행한다.
#   관련: scripts/toolchain/core/paths.py (노트 3·4), TASK-176 B4
#   개념: 합성, SSOT

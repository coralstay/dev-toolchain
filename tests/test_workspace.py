# ---
# title: test_workspace
# description: scripts/workspace.py의 status·link·bootstrap·capture를 가짜 HOME·루트·로컬 bare 저장소 샌드박스에서 검증하는 stdlib unittest 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# task: TASK-176
# created_date: '2026-11-17'
# updated_date: '2026-12-21'
# ---
# [왜] workspace 명령은 링크를 만들고 목록 파일을 다시 쓰는 등 머신 상태를 바꿔, 규칙이 바뀔 때 실제 홈을 망가뜨리지 않는지 기계로 지켜야 한다(TASK-176 · 179).
#   pytest 가 없는 시스템 Python 3.9~3.14 환경에서도 stdlib unittest 만으로 66개 케이스가 누락 없이 실행되어야 한다(dev-toolchain decision-26).
#   참고 도서·표준: ISTQB CTFL v4.0.1 §4.3,
#   레거시코드활용전략 (Michael Feathers), 유닛 테스팅 단위 테스트 (Vladimir Khorikov).
# [동작] 준비: tempfile.TemporaryDirectory 기반 가짜 HOME 에 목록 파일(repos · links · tools)과 저장소 · 링크를 만듦 → 실행: workspace.py 명령을 CLI 로 → 단언:
#   표 출력 · 종료 코드 · 만들어진 링크 · 다시 쓴 목록 · 담당 조회
# [확인] `python3 -B -m unittest tests/test_workspace.py` 및 `pytest -p no:cacheprovider tests/test_workspace.py` — 테스트 메서드 45개(subTest 포함 66개 케이스) 전수 통과.
# [한계] 실제 ~/githubs · 홈 디렉터리는 쓰지 않는다. 네트워크 clone · brew 설치는 흉내 낸다.
# TASK-176: workspace 목록(repos.tsv·links.tsv)과 status·link·bootstrap·capture 명령 검증
#
# 실행: python3 -B -m unittest tests/test_workspace.py
# 모든 테스트는 임시 디렉터리 안의 가짜 HOME(home/)·githubs 루트(home/githubs/)·목록 폴더(manifest/)만
# 쓴다. 원격은 로컬 bare 저장소(remotes/*.git)의 파일 경로라 네트워크가 필요 없다. capture 의
# 소유자 판정은 WORKSPACE_OWNER_PATTERNS 로 remotes/ 경로 접두사를 소유자로 지정해 흉내 낸다.
# 예외: TASK-177 의 test_committed_links_* 는 샌드박스가 아니라 이 저장소에 커밋된
# workspace/links.tsv 를 읽어 정규화 규칙(R1~R3)을 검사한다(읽기만 한다).

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "workspace.py"
INSTALL = REPO / "install.sh"
# macOS 시스템 python3(3.9). 없는 머신에서는 현재 인터프리터로 대신 돈다.
SYSTEM_PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable


class World:
    def __init__(self, tmp_path: Path):
        self.base = tmp_path
        self.home = tmp_path / "home"
        self.root = self.home / "githubs"
        self.remotes = tmp_path / "remotes"
        self.manifest = tmp_path / "manifest"
        for d in (self.home, self.root, self.remotes, self.manifest):
            d.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        for k in ("DRY_RUN", "WORKSPACE_GIT_TIMEOUT", "GIT_DIR", "GIT_WORK_TREE"):
            env.pop(k, None)
        env.update(
            HOME=str(self.home),
            WORKSPACE_ROOT=str(self.root),
            WORKSPACE_MANIFEST_DIR=str(self.manifest),
            WORKSPACE_OWNER_PATTERNS=str(self.remotes) + "/",
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@example.invalid",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@example.invalid",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_TERMINAL_PROMPT="0",
        )
        self.env = env

    def git(self, *args: str, cwd: Path | None = None) -> str:
        r = subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True
        )
        return r.stdout.strip()

    def make_remote(self, name: str) -> str:
        src = self.base / "src" / name
        src.mkdir(parents=True)
        self.git("init", "-q", str(src))
        (src / "README").write_text(name + "\n")
        (src / "tool.sh").write_text("#!/bin/sh\necho " + name + "\n")
        self.git("add", ".", cwd=src)
        self.git("commit", "-q", "-m", "init", cwd=src)
        bare = self.remotes / (name + ".git")
        self.git("clone", "-q", "--bare", str(src), str(bare))
        return str(bare)

    def push_new_commit(self, name: str) -> None:
        src = self.base / "src" / name
        (src / "later").write_text("later\n")
        self.git("add", ".", cwd=src)
        self.git("commit", "-q", "-m", "later", cwd=src)
        self.git("push", "-q", str(self.remotes / (name + ".git")), "HEAD", cwd=src)

    def clone(self, url: str, rel: str) -> Path:
        dest = self.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.git("clone", "-q", url, str(dest))
        return dest

    def run(self, *args: str, python: str | None = None, extra_env: dict | None = None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [python or sys.executable, "-B", str(SCRIPT), *args],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def symlink(self, link: Path, target: str) -> None:
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, link)

    @staticmethod
    def _snapshot_entry(entry_path: str) -> tuple[str, str, str]:
        if os.path.islink(entry_path):
            return (entry_path, "L", os.readlink(entry_path))
        if os.path.isfile(entry_path):
            with open(entry_path, "rb") as file_handle:
                return (entry_path, "F", hashlib.sha256(file_handle.read()).hexdigest())
        return (entry_path, "D", "")

    def snapshot(self) -> list:
        out = []
        for base in (self.home, self.manifest):
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if d != ".git")
                for entry_name in sorted(dirnames + filenames):
                    out.append(self._snapshot_entry(os.path.join(dirpath, entry_name)))
        return out


def build_world(tmp_path: Path) -> World:
    """Standard sandbox: 2 owned repos, 3 githubs links, 2 home links + noise capture must skip."""
    w = World(tmp_path)
    w.url_alpha = w.make_remote("alpha")
    w.url_beta = w.make_remote("beta")
    w.clone(w.url_alpha, "alpha")
    w.clone(w.url_beta, "group/beta")
    w.symlink(w.root / "bin" / "tool", "../alpha/tool.sh")
    w.symlink(w.root / "alias", "group/beta")
    w.symlink(w.root / "group" / "link2", "../alpha")
    w.symlink(w.home / ".local" / "bin" / "tool", str(w.root / "bin" / "tool"))
    w.symlink(w.home / ".tool-versions", str(w.root / "alpha" / "README"))

    # noise that capture must ignore (depth-2 opensource/top-oss + .worktrees/* + depth-3 opensource/in-use/x)
    worktree_scratch = w.root / ".worktrees" / "alpha-feature"
    worktree_scratch.mkdir(parents=True)
    w.git("init", "-q", str(worktree_scratch))
    w.git("remote", "add", "origin", w.url_alpha, cwd=worktree_scratch)
    oss_top = w.root / "opensource" / "top-oss"
    oss_top.mkdir(parents=True)
    w.git("init", "-q", str(oss_top))
    w.git("remote", "add", "origin", w.url_alpha, cwd=oss_top)
    oss = w.root / "opensource" / "in-use" / "x"
    oss.mkdir(parents=True)
    w.git("init", "-q", str(oss))
    w.git("remote", "add", "origin", w.url_alpha, cwd=oss)
    w.symlink(w.root / "opensource" / "link", "in-use/x")
    third = w.root / "third"
    third.mkdir()
    w.git("init", "-q", str(third))
    w.git("remote", "add", "origin", "https://example.invalid/someone/third.git", cwd=third)
    deep = w.root / "a" / "b" / "c" / "deep"
    deep.mkdir(parents=True)
    w.git("init", "-q", str(deep))
    w.git("remote", "add", "origin", w.url_alpha, cwd=deep)
    w.symlink(w.root / "group" / "beta" / "deeplink", "README")
    w.symlink(w.home / ".local" / "bin" / "outside", str(w.base / "remotes"))
    w.symlink(w.home / "outside-home", str(w.base))
    return w


def write_manifest(w: World) -> None:
    (w.manifest / "repos.tsv").write_text(
        "# path<TAB>remote_url\n"
        f"alpha\t{w.url_alpha}\n"
        f"group/beta\t{w.url_beta}\n"
    )
    (w.manifest / "links.tsv").write_text(
        "# scope<TAB>link<TAB>target\n"
        "githubs\talias\tgroup/beta\n"
        "githubs\tbin/tool\t../alpha/tool.sh\n"
        "githubs\tgroup/link2\t../alpha\n"
        "home\t.local/bin/tool\t~/githubs/bin/tool\n"
        "home\t.tool-versions\t~/githubs/alpha/README\n"
    )


def data_lines(p: Path) -> list:
    return [ln for ln in p.read_text().splitlines() if ln and not ln.startswith("#")]


def _rm_repo(w):
    shutil.rmtree(w.root / "group" / "beta")


def _wrong_remote(w):
    w.git("remote", "set-url", "origin", "https://example.invalid/x.git", cwd=w.root / "alpha")


def _missing_link(w):
    os.unlink(w.root / "bin" / "tool")


def _wrong_target(w):
    os.unlink(w.root / "bin" / "tool")
    os.symlink("../alpha/README", w.root / "bin" / "tool")


def _not_a_link(w):
    os.unlink(w.root / "bin" / "tool")
    (w.root / "bin" / "tool").write_text("real file\n")


def _dangling(w):
    os.unlink(w.root / "alpha" / "tool.sh")


def _untracked(w):
    os.symlink("../alpha/README", w.root / "bin" / "extra")


# ---- TASK-178: workspace tools 샌드박스 ----
# 가짜 brew·uv·git·xcode-select·claude 를 fakebin/ 에, 가짜 dev-toolchain install.sh 를 toolchain/ 에 둔다.
# PATH 는 fakebin:/bin 뿐이라 진짜 Homebrew·uv·git 은 보이지 않는다. 가짜들은 받은 인자를 calls.log 에,
# brew 는 HOMEBREW_NO_* 환경 변수를 brew-env.log 에 적는다. Homebrew 접두사는 HOMEBREW_PREFIX=brew/ 다.

PREREQ_ROWS = [
    "xcode-clt\tprereq\tmanual\tcheck: run xcode-select -p",
    "homebrew\tprereq\tdev-toolchain\tcheck: which brew",
    "git\tprereq\txcode-clt\tcheck: which git",
    "uv\tprereq\tdev-toolchain\tcheck: which uv",
    "claude\tprereq\tcask:claude-code\tcheck: which claude",
    "secretive\tprereq\tcask:secretive\tcheck: cask secretive",
]
VENV_NOTE = "build: uv venv .venv && uv pip install --python .venv -e ."


def _exe(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


class ToolsWorld:
    """One command per provider: rg(brew) tflint(cask) yq(oss) vulture(uv-tool) jq(system) tool·ao·dt(repo)."""

    def __init__(self, tmp_path: Path):
        b = Path(os.path.realpath(tmp_path))  # capture/status compare realpaths (/var -> /private/var)
        self.base = b
        self.home = b / "home"
        self.root = self.home / "githubs"
        self.manifest = b / "manifest"
        self.prefix = b / "brew"
        self.fakebin = b / "fakebin"
        self.log = b / "calls.log"
        self.brew_env = b / "brew-env.log"
        self.toolchain = b / "toolchain" / "install.sh"
        self.jq = b / "sys" / "jq"
        for d in (self.home, self.root, self.manifest, self.prefix, self.fakebin):
            d.mkdir(parents=True, exist_ok=True)
        log = 'printf "%s\\n" "${0##*/} $*" >> "$TOOLS_LOG"\n'
        _exe(
            self.fakebin / "brew",
            log + 'printf "%s %s %s\\n" "${HOMEBREW_NO_INSTALL_UPGRADE:-}" '
            '"${HOMEBREW_NO_INSTALL_CLEANUP:-}" "${HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK:-}"'
            ' >> "$TOOLS_BREW_ENV"\n',
        )
        _exe(self.fakebin / "uv", log)
        _exe(self.fakebin / "git", log)
        _exe(self.fakebin / "claude", log)
        _exe(self.fakebin / "xcode-select", 'exit "${FAKE_XCODE_RC:-0}"\n')
        _exe(self.toolchain, 'printf "%s\\n" "dev-toolchain $*" >> "$TOOLS_LOG"\n')
        env = dict(os.environ)
        for k in list(env):
            if k.startswith(("HOMEBREW_", "UV_", "WORKSPACE_")) or k in ("DRY_RUN", "XDG_DATA_HOME"):
                env.pop(k)
        env.update(
            HOME=str(self.home),
            PATH=str(self.fakebin) + os.pathsep + "/bin",
            WORKSPACE_ROOT=str(self.root),
            WORKSPACE_MANIFEST_DIR=str(self.manifest),
            WORKSPACE_TOOLCHAIN_INSTALL=str(self.toolchain),
            HOMEBREW_PREFIX=str(self.prefix),
            TOOLS_LOG=str(self.log),
            TOOLS_BREW_ENV=str(self.brew_env),
        )
        self.env = env
        self._build_machine()
        self.write_manifest()

    def _file(self, path: Path, text: str = "x\n") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def _ln(self, link: Path, target: str) -> None:
        link.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(link):
            os.unlink(link)
        os.symlink(target, link)

    def _build_machine(self) -> None:
        p, r = self.prefix, self.root
        # brew formula, reached the real way: bin -> opensource/in-use/<x>/current/bin -> prefix/bin -> Cellar
        self._file(p / "Cellar" / "ripgrep" / "15.0" / "bin" / "rg")
        self._ln(p / "bin" / "rg", "../Cellar/ripgrep/15.0/bin/rg")
        self._ln(r / "opensource" / "in-use" / "ripgrep" / "current", "v15")
        self._ln(r / "opensource" / "in-use" / "ripgrep" / "v15" / "bin" / "rg", str(p / "bin" / "rg"))
        self._ln(r / "bin" / "rg", "../opensource/in-use/ripgrep/current/bin/rg")
        # cask
        self._file(p / "Caskroom" / "tflint" / "0.6" / "tflint")
        self._ln(r / "bin" / "tflint", str(p / "Caskroom" / "tflint" / "0.6" / "tflint"))
        (p / "Caskroom" / "secretive" / "2.4").mkdir(parents=True)
        # oss (dev-toolchain sync output)
        self._file(r / "opensource" / "in-use" / "yq" / "v4" / "bin" / "yq")
        self._ln(r / "opensource" / "in-use" / "yq" / "current", "v4")
        self._ln(r / "bin" / "yq", "../opensource/in-use/yq/current/bin/yq")
        # uv tool
        uvbin = self.home / ".local" / "share" / "uv" / "tools" / "vulture" / "bin" / "vulture"
        self._file(uvbin)
        self._ln(r / "bin" / "vulture", str(uvbin))
        # system
        self._file(self.jq)
        self._ln(r / "bin" / "jq", str(self.jq))
        # repos: plain script, gradle installDist, python .venv
        (r / "dev" / "tool" / ".git").mkdir(parents=True)
        self._file(r / "dev" / "tool" / "tool.sh")
        self._ln(r / "bin" / "tool", "../dev/tool/tool.sh")
        ao = r / "fac" / "ao"
        (ao / ".git").mkdir(parents=True)
        self._file(ao / "build.gradle.kts")
        _exe(
            ao / "gradlew",
            'printf "%s\\n" "gradlew $* @ $(pwd -P)" >> "$TOOLS_LOG"\n'
            "mkdir -p build/install/ao/bin && : > build/install/ao/bin/ao\n",
        )
        self._file(ao / "build" / "install" / "ao" / "bin" / "ao")
        self._ln(r / "bin" / "ao", "../fac/ao/build/install/ao/bin/ao")
        dt = r / "free" / "dt"
        (dt / ".git").mkdir(parents=True)
        self._file(dt / "pyproject.toml")
        self._file(dt / ".venv" / "bin" / "dt")
        self._ln(r / "bin" / "dt", "../free/dt/.venv/bin/dt")

    def command_rows(self) -> list:
        return [
            "ao\trepo\tfac/ao\tbuild: ./gradlew installDist",
            f"dt\trepo\tfree/dt\t{VENV_NOTE}",
            f"jq\tsystem\t{self.jq}",
            "rg\tbrew\tripgrep",
            "tflint\tcask\ttflint",
            "tool\trepo\tdev/tool",
            "vulture\tuv-tool\tvulture",
            "yq\toss\tyq",
        ]

    def write_manifest(self, extra_rows: tuple = ()) -> None:
        rows = PREREQ_ROWS + self.command_rows() + list(extra_rows)
        (self.manifest / "tools.tsv").write_text("# test tools\n" + "\n".join(rows) + "\n")
        links = []
        for e in sorted(os.listdir(self.root / "bin")):
            links.append(f"githubs\tbin/{e}\t{os.readlink(self.root / 'bin' / e)}")
        (self.manifest / "links.tsv").write_text("# test links\n" + "\n".join(links) + "\n")

    def run(self, *args: str, python: str | None = None, extra_env: dict | None = None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [python or sys.executable, "-B", str(SCRIPT), *args],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def calls(self) -> list:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def snapshot(self) -> list:
        out = []
        for base in (self.home, self.manifest, self.prefix):
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames.sort()
                for n in sorted(dirnames + filenames):
                    p = os.path.join(dirpath, n)
                    kind = "L" if os.path.islink(p) else ("F" if os.path.isfile(p) else "D")
                    out.append((p, kind, os.readlink(p) if kind == "L" else ""))
        return out

    def break_everything(self) -> None:
        """Make one item of every install step missing (plus an extra missing brew row 'bat')."""
        shutil.rmtree(self.prefix / "Cellar" / "ripgrep")  # brew: rg dangles through in-use
        shutil.rmtree(self.prefix / "Caskroom" / "tflint")  # cask
        shutil.rmtree(self.prefix / "Caskroom" / "secretive")  # prereq cask
        os.unlink(self.fakebin / "claude")  # prereq cask claude-code
        shutil.rmtree(self.home / ".local" / "share" / "uv" / "tools" / "vulture")  # uv tool
        shutil.rmtree(self.root / "opensource" / "in-use" / "yq" / "v4")  # oss
        shutil.rmtree(self.root / "fac" / "ao" / "build")  # repo build
        os.unlink(self.root / "bin" / "tool")  # plain missing link -> link step
        rows = self.command_rows() + ["bat\tbrew\tbat"]
        (self.manifest / "tools.tsv").write_text("\n".join(PREREQ_ROWS + sorted(rows)) + "\n")
        with open(self.manifest / "links.tsv", "a") as f:
            f.write("githubs\tbin/bat\t../opensource/in-use/bat/current/bin/bat\n")


def committed_links() -> list:
    """Rows (scope, link, target) of this repo's committed workspace/links.tsv."""
    return [tuple(ln.split("\t")) for ln in data_lines(REPO / "workspace" / "links.tsv")]


TOOL_PROVIDERS = {"brew", "cask", "uv-tool", "oss", "repo", "system", "prereq"}


def committed_tools() -> list:
    """Rows of this repo's committed workspace/tools.tsv (3 or 4 columns)."""
    return [tuple(ln.split("\t")) for ln in data_lines(REPO / "workspace" / "tools.tsv")]


def _tools_missing_cmd(t):
    shutil.rmtree(t.prefix / "Cellar" / "ripgrep")


def _tools_missing_prereq(t):
    os.unlink(t.fakebin / "claude")


def _tools_missing_cask_prereq(t):
    shutil.rmtree(t.prefix / "Caskroom" / "secretive")


def _tools_wrong_provider(t):
    os.unlink(t.root / "bin" / "rg")
    os.symlink(
        str(t.home / ".local" / "share" / "uv" / "tools" / "vulture" / "bin" / "vulture"),
        t.root / "bin" / "rg",
    )


def _tools_unlisted(t):
    with open(t.manifest / "links.tsv", "a") as f:
        f.write("githubs\tbin/newcmd\t../dev/tool/tool.sh\n")


def _tools_extra(t):
    with open(t.manifest / "tools.tsv", "a") as f:
        f.write("zz\tbrew\tzz\n")


# TASK-179: 저장소별 에이전트 담당(repos.tsv 3번째 열)과 workspace owner
# 유저 결정(2026-11-22, 2026-12-10 대문·공통 규칙 4종 조정, 2026-12-17 claude 5종 이관)의 분담표. 커밋된 workspace/repos.tsv 가 이 표와 같아야 한다.
OWNERS = {
    ".github-profile": "antigravity",
    "bin": "antigravity",
    "canary-rollout-lab": "antigravity",
    "cli-showcase": "antigravity",
    "coralstay-software-factory": "antigravity",
    "coralstay-software-factory/components/agent-orchestrator": "antigravity",
    "coralstay-software-factory/components/claude-code-agile-hooks": "antigravity",
    "coralstay-software-factory/components/coding-agent-git-commit-tool": "antigravity",
    "dev-tools/central-docs-collector": "antigravity",
    "dev-tools/dev-toolchain": "antigravity",
    "dev-tools/ebpf-wire-to-code-tracer": "antigravity",
    "dev-tools/engineering-baselines": "antigravity",
    "dev-tools/engineering-standards": "antigravity",
    "dev-tools/github-governance": "antigravity",
    "dev-tools/omnivim": "antigravity",
    "dev-tools/refactoring-domain": "antigravity",
    "dev-tools/refactoring-mechanical": "antigravity",
    "dev-tools/requirements-engineering": "antigravity",
    "dev-tools/source-header": "antigravity",
    "docsync": "antigravity",
    "enclave-ssh-queue": "antigravity",
    "freeride": "antigravity",
    "freeride/cloud-devops": "antigravity",
    "freeride/coding-style-refactoring-principles": "antigravity",
    "freeride/databases": "antigravity",
    "freeride/doctree": "antigravity",
    "freeride/handcrafted-cpp": "antigravity",
    "freeride/handcrafted-java": "antigravity",
    "freeride/handcrafted-python": "antigravity",
    "freeride/networking": "antigravity",
    "freeride/software-architecture": "antigravity",
    "homebrew-tap": "antigravity",
    "infra-cost-radar": "antigravity",
    "papers-i-must-read": "antigravity",
    "pg-orm-boundary-lab": "antigravity",
    "session-checkpoints": "antigravity",
    "toy-project/crawl-forge": "antigravity",
    "toy-project/pdf-flow-markdown": "antigravity",
    "toy-project/pdf-flow-server": "antigravity",
    "toy-project/react-next-spring-postgresql-terraform-aws": "claude",
    "toy-project/settlebook": "antigravity",
    "troubleshooting": "antigravity",
    "upkeep": "antigravity",
    "workspace-audit": "antigravity",
}


def write_owned_manifest(w: World) -> None:
    (w.manifest / "repos.tsv").write_text(
        "# path<TAB>remote_url<TAB>owner\n"
        f"alpha\t{w.url_alpha}\tclaude\n"
        f"group/beta\t{w.url_beta}\tantigravity\n"
    )


class TestWorkspace(unittest.TestCase):
    """Pure stdlib unittest suite covering all 66 workspace and tools cases (TASK-176..179)."""

    def _new_tmp_path(self) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def _make_world(self) -> World:
        w = build_world(self._new_tmp_path())
        write_manifest(w)
        return w

    def _make_tools(self) -> ToolsWorld:
        return ToolsWorld(self._new_tmp_path())

    # == AC/DoD ==

    def test_capture_writes_manifest_format_without_home_path(self) -> None:
        """TASK-176#1 TASK-176#B4 capture writes sorted TSVs with a # header and ~ instead of $HOME."""
        w = build_world(self._new_tmp_path())
        r = w.run("capture")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        repos = (w.manifest / "repos.tsv").read_text()
        links = (w.manifest / "links.tsv").read_text()
        self.assertTrue(repos.startswith("#") and links.startswith("#"))
        self.assertEqual(
            data_lines(w.manifest / "repos.tsv"),
            [f"alpha\t{w.url_alpha}", f"group/beta\t{w.url_beta}"],
        )
        self.assertEqual(
            data_lines(w.manifest / "links.tsv"),
            [
                "githubs\talias\tgroup/beta",
                "githubs\tbin/tool\t../alpha/tool.sh",
                "githubs\tgroup/link2\t../alpha",
                "home\t.local/bin/tool\t~/githubs/bin/tool",
                "home\t.tool-versions\t~/githubs/alpha/README",
            ],
        )
        self.assertNotIn(str(w.home), repos + links)
        self.assertIn("capture: 저장소 2, 링크 githubs 3 + home 2", r.stdout)

    def test_status_all_ok_exits_zero(self) -> None:
        """TASK-176#2 status prints OK rows and exits 0 when the machine matches the manifest."""
        world = self._make_world()
        r = world.run("status")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK", r.stdout)
        for bad in ("MISSING", "WRONG-", "NOT-A-LINK", "DANGLING", "UNTRACKED"):
            self.assertNotIn(bad, r.stdout)

    def test_status_reports_each_drift_class_and_exits_one(self) -> None:
        """TASK-176#2 each drift class is reported with exit 1."""
        cases = [
            ("MISSING", _rm_repo),
            ("WRONG-REMOTE", _wrong_remote),
            ("MISSING", _missing_link),
            ("WRONG-TARGET", _wrong_target),
            ("NOT-A-LINK", _not_a_link),
            ("DANGLING", _dangling),
            ("UNTRACKED", _untracked),
        ]
        for label, mutate in cases:
            with self.subTest(label=label, mutate=mutate.__name__):
                world = self._make_world()
                mutate(world)
                r = world.run("status")
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(label, r.stdout)

    def test_link_creates_missing_links_and_is_idempotent(self) -> None:
        """TASK-176#3 link creates only missing links (with parent dirs) and a second run changes nothing."""
        world = self._make_world()
        os.unlink(world.root / "bin" / "tool")
        shutil.rmtree(world.home / ".local")
        r = world.run("link")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.readlink(world.root / "bin" / "tool"), "../alpha/tool.sh")
        self.assertEqual(os.readlink(world.home / ".local" / "bin" / "tool"), str(world.root / "bin" / "tool"))
        before = world.snapshot()
        r2 = world.run("link")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertNotIn("  + ", r2.stdout)
        self.assertEqual(world.snapshot(), before)
        self.assertEqual(world.run("status").returncode, 0)

    def test_link_dry_run_has_no_side_effects(self) -> None:
        """TASK-176#3 link --dry-run / DRY_RUN=true prints '  + ' plans and changes nothing."""
        for how in ("flag", "flag-after", "env"):
            with self.subTest(how=how):
                world = self._make_world()
                os.unlink(world.root / "bin" / "tool")
                os.unlink(world.home / ".tool-versions")
                before = world.snapshot()
                if how == "flag":
                    r = world.run("--dry-run", "link")
                elif how == "flag-after":
                    r = world.run("link", "--dry-run")
                else:
                    r = world.run("link", extra_env={"DRY_RUN": "true"})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("  + ", r.stdout)
                self.assertEqual(world.snapshot(), before)

    def test_link_never_overwrites_real_file_even_with_force(self) -> None:
        """TASK-176#3 TASK-176#B1 link leaves a real file at a link path untouched and exits 1."""
        world = self._make_world()
        _not_a_link(world)
        for args in (("link",), ("link", "--force")):
            r = world.run(*args)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("NOT-A-LINK", r.stdout)
            p = world.root / "bin" / "tool"
            self.assertFalse(os.path.islink(p))
            self.assertEqual(p.read_text(), "real file\n")

    def test_link_never_replaces_real_directory(self) -> None:
        """TASK-176#3 TASK-176#B1 link leaves a real directory at a link path untouched."""
        world = self._make_world()
        os.unlink(world.root / "alias")
        (world.root / "alias").mkdir()
        (world.root / "alias" / "keep").write_text("keep\n")
        r = world.run("link", "--force")
        self.assertEqual(r.returncode, 1)
        self.assertEqual((world.root / "alias" / "keep").read_text(), "keep\n")

    def test_link_replaces_wrong_target_only_with_force(self) -> None:
        """TASK-176#3 TASK-176#B2 a link with a different target is changed only with --force."""
        world = self._make_world()
        _wrong_target(world)
        r = world.run("link")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("WRONG-TARGET", r.stdout)
        self.assertEqual(os.readlink(world.root / "bin" / "tool"), "../alpha/README")
        r = world.run("link", "--force", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("  + rm ", r.stdout)
        self.assertEqual(os.readlink(world.root / "bin" / "tool"), "../alpha/README")
        r = world.run("link", "--force")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.readlink(world.root / "bin" / "tool"), "../alpha/tool.sh")
        self.assertEqual(world.run("status").returncode, 0)

    def test_bootstrap_clones_only_missing_and_leaves_existing_repo_alone(self) -> None:
        """TASK-176#4 TASK-176#B3 bootstrap clones the missing repo, never touches an existing one, then links."""
        world = self._make_world()
        _rm_repo(world)
        os.unlink(world.home / ".local" / "bin" / "tool")
        alpha = world.root / "alpha"
        (alpha / "untracked.txt").write_text("mine\n")
        world.push_new_commit("alpha")  # a pull would move HEAD
        head = world.git("rev-parse", "HEAD", cwd=alpha)
        porcelain = world.git("status", "--porcelain", cwd=alpha)
        refs = world.git("for-each-ref", cwd=alpha)

        r = world.run("bootstrap")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        beta = world.root / "group" / "beta"
        self.assertTrue((beta / ".git").exists())
        self.assertEqual(world.git("remote", "get-url", "origin", cwd=beta), world.url_beta)
        self.assertEqual(world.git("rev-parse", "HEAD", cwd=alpha), head)
        self.assertEqual(world.git("status", "--porcelain", cwd=alpha), porcelain)
        self.assertEqual(world.git("for-each-ref", cwd=alpha), refs)
        self.assertEqual((alpha / "untracked.txt").read_text(), "mine\n")
        self.assertEqual(os.readlink(world.home / ".local" / "bin" / "tool"), str(world.root / "bin" / "tool"))
        self.assertEqual(world.run("status").returncode, 0)

    def test_bootstrap_does_not_change_wrong_remote(self) -> None:
        """TASK-176#4 TASK-176#B3 bootstrap reports WRONG-REMOTE but leaves the remote as it is."""
        world = self._make_world()
        _wrong_remote(world)
        r = world.run("bootstrap")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("WRONG-REMOTE", r.stdout)
        url = world.git("remote", "get-url", "origin", cwd=world.root / "alpha")
        self.assertEqual(url, "https://example.invalid/x.git")

    def test_bootstrap_dry_run_clones_nothing(self) -> None:
        """TASK-176#4 bootstrap --dry-run prints the clone plan and creates nothing."""
        world = self._make_world()
        _rm_repo(world)
        before = world.snapshot()
        r = world.run("bootstrap", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("  + git clone", r.stdout)
        self.assertEqual(world.snapshot(), before)

    def test_bootstrap_clone_timeout(self) -> None:
        """TASK-176#4 a hanging git clone is killed after WORKSPACE_GIT_TIMEOUT and leaves no partial dir."""
        world = self._make_world()
        _rm_repo(world)
        real_git = shutil.which("git")
        fake = self._new_tmp_path() / "fakebin"
        fake.mkdir()
        (fake / "git").write_text(
            '#!/bin/sh\nif [ "$1" = clone ]; then exec sleep 30; fi\nexec "' + str(real_git) + '" "$@"\n'
        )
        os.chmod(fake / "git", 0o755)
        r = world.run(
            "bootstrap",
            extra_env={"WORKSPACE_GIT_TIMEOUT": "1", "PATH": str(fake) + os.pathsep + world.env["PATH"]},
        )
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("timeout", (r.stdout + r.stderr).lower())
        self.assertFalse((world.root / "group" / "beta").exists())

    def test_capture_is_deterministic(self) -> None:
        """TASK-176#5 TASK-176#B5 capture twice gives byte-identical files, and status is clean right after."""
        w = build_world(self._new_tmp_path())
        self.assertEqual(w.run("capture").returncode, 0)
        first = {n: (w.manifest / n).read_bytes() for n in ("repos.tsv", "links.tsv")}
        self.assertEqual(w.run("status").returncode, 0)
        self.assertEqual(w.run("capture").returncode, 0)
        second = {n: (w.manifest / n).read_bytes() for n in ("repos.tsv", "links.tsv")}
        self.assertEqual(first, second)

    def test_install_sh_dispatches_workspace(self) -> None:
        """TASK-176#6 `sh install.sh workspace status` runs workspace.py against the sandbox."""
        world = self._make_world()
        r = subprocess.run(
            ["sh", str(INSTALL), "workspace", "status"],
            check=False,
            env=world.env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK", r.stdout)
        _missing_link(world)
        r = subprocess.run(
            ["sh", str(INSTALL), "workspace"],
            check=False,
            env=world.env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn("MISSING", r.stdout)

    def test_runs_on_system_python(self) -> None:
        """TASK-176#2 TASK-176#5 workspace.py runs under the macOS system python3 (3.9)."""
        world = self._make_world()
        self.assertEqual(world.run("--help", python=SYSTEM_PYTHON).returncode, 0)
        r = world.run("status", python=SYSTEM_PYTHON)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = world.run("capture", python=SYSTEM_PYTHON)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = world.run("status", python=SYSTEM_PYTHON)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_committed_links_local_bin_goes_through_githubs_bin(self) -> None:
        """TASK-177#1 TASK-177#B2 R1: every home .local/bin/<cmd> targets exactly ~/githubs/bin/<cmd>."""
        bad = [
            (link, target)
            for scope, link, target in committed_links()
            if scope == "home"
            and link.startswith(".local/bin/")
            and target != "~/githubs/bin/" + link[len(".local/bin/") :]
        ]
        self.assertEqual(bad, [])

    def test_committed_links_bin_and_local_bin_have_same_names(self) -> None:
        """TASK-177#1 TASK-177#B2 R2: names under githubs bin/* equal names under home .local/bin/*."""
        rows = committed_links()
        hub = {link[len("bin/") :] for s, link, _ in rows if s == "githubs" and link.startswith("bin/")}
        local = {
            link[len(".local/bin/") :]
            for s, link, _ in rows
            if s == "home" and link.startswith(".local/bin/")
        }
        self.assertEqual((sorted(local - hub), sorted(hub - local)), ([], []))

    def test_committed_links_opensource_targets_go_through_current(self) -> None:
        """TASK-177#1 TASK-177#B2 R3: a target under opensource/in-use/<name>/ continues with current/."""
        marker = "opensource/in-use/"
        bad = []
        for scope, link, target in committed_links():
            if marker not in target:
                continue
            rest = target.split(marker, 1)[1].split("/")
            if len(rest) < 2 or rest[1] != "current":
                bad.append((scope, link, target))
        self.assertEqual(bad, [])

    def test_committed_tools_cover_exactly_the_bin_commands(self) -> None:
        """TASK-178#1 TASK-178#B2 the command rows of tools.tsv and links.tsv githubs bin/* have the same names."""
        hub = {link[len("bin/") :] for s, link, _ in committed_links() if s == "githubs" and link.startswith("bin/")}
        cmds = [r[0] for r in committed_tools() if r[1] != "prereq"]
        self.assertEqual(len(cmds), len(set(cmds)))
        self.assertEqual((sorted(hub - set(cmds)), sorted(set(cmds) - hub)), ([], []))

    def test_committed_tools_rows_are_well_formed(self) -> None:
        """TASK-178#1 every row has a valid provider and package; prereqs carry a check, builds a 'build:' note."""
        rows = committed_tools()
        self.assertTrue(rows)
        for row in rows:
            self.assertTrue(len(row) in (3, 4) and all(row), row)
            self.assertIn(row[1], TOOL_PROVIDERS, row)
            if row[1] == "prereq":
                self.assertTrue(row[3].startswith("check: "), row)
            elif len(row) == 4 and row[1] == "repo":
                self.assertTrue(row[3].startswith("build: "), row)
        prereqs = {r[0] for r in rows if r[1] == "prereq"}
        self.assertTrue({"xcode-clt", "homebrew", "claude"} <= prereqs)
        kinds = [r[1] == "prereq" for r in rows]
        self.assertEqual(kinds, sorted(kinds, reverse=True))
        names = [r[0] for r in rows if r[1] != "prereq"]
        self.assertEqual(names, sorted(names))

    def test_tools_status_all_ok_exits_zero(self) -> None:
        """TASK-178#2 tools status prints OK for every row (with the brew version) and exits 0."""
        tools = self._make_tools()
        r = tools.run("tools", "status")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for bad in ("MISSING", "WRONG-PROVIDER", "UNLISTED", "EXTRA"):
            self.assertNotIn(bad, r.stdout)
        rg = [ln for ln in r.stdout.splitlines() if " rg " in ln]
        self.assertTrue(rg and "OK" in rg[0] and "15.0" in rg[0])
        self.assertGreaterEqual(r.stdout.count("OK"), len(PREREQ_ROWS) + len(tools.command_rows()))

    def test_tools_status_reports_each_drift_and_exits_one(self) -> None:
        """TASK-178#2 TASK-178#B2 MISSING / WRONG-PROVIDER rows and bin/* drift (UNLISTED, EXTRA) give exit 1."""
        cases = [
            ("MISSING", _tools_missing_cmd),
            ("MISSING", _tools_missing_prereq),
            ("MISSING", _tools_missing_cask_prereq),
            ("WRONG-PROVIDER", _tools_wrong_provider),
            ("UNLISTED", _tools_unlisted),
            ("EXTRA", _tools_extra),
        ]
        for label, mutate in cases:
            with self.subTest(label=label, mutate=mutate.__name__):
                tools = self._make_tools()
                mutate(tools)
                r = tools.run("tools", "status")
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(label, r.stdout)

    def test_tools_install_runs_steps_in_order_for_missing_only(self) -> None:
        """TASK-178#3 TASK-178#B1 install: brew -> cask -> uv tool -> sync -> repo build -> link, only what is missing."""
        tools = self._make_tools()
        tools.break_everything()
        r = tools.run("tools", "install")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("할 일 없음", r.stdout)
        ao = os.path.realpath(tools.root / "fac" / "ao")
        self.assertEqual(
            tools.calls(),
            [
                "brew install --formula -- bat ripgrep",
                "brew install --cask -- claude-code secretive tflint",
                "uv tool install -- vulture",
                "dev-toolchain sync",
                f"gradlew installDist @ {ao}",
            ],
        )
        self.assertEqual(tools.brew_env.read_text().splitlines(), ["1 1 1", "1 1 1"])
        self.assertEqual(os.readlink(tools.root / "bin" / "tool"), "../dev/tool/tool.sh")
        self.assertEqual(os.readlink(tools.root / "bin" / "bat"), "../opensource/in-use/bat/current/bin/bat")

    def test_tools_install_never_upgrades_or_uninstalls(self) -> None:
        """TASK-178#3 TASK-178#B1 nothing missing -> no external call at all; no run ever says upgrade/uninstall."""
        tools = self._make_tools()
        r = tools.run("tools", "install")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(tools.calls(), [])
        self.assertIn("할 일 없음", r.stdout)
        tools.break_everything()
        self.assertEqual(tools.run("tools", "install").returncode, 0)
        for call in tools.calls():
            for word in ("upgrade", "uninstall", "remove", "cleanup", "reinstall"):
                self.assertNotIn(word, call.split(), call)

    def test_tools_install_stops_with_guidance_when_xcode_or_homebrew_missing(self) -> None:
        """TASK-178#3 TASK-178#B3 missing Xcode CLT / Homebrew -> guidance, exit 1 without traceback, nothing run."""
        for which in ("xcode", "homebrew"):
            with self.subTest(which=which):
                tools = self._make_tools()
                tools.break_everything()
                extra = {}
                if which == "xcode":
                    extra["FAKE_XCODE_RC"] = "2"
                    hint = "xcode-select --install"
                else:
                    os.unlink(tools.fakebin / "brew")
                    hint = "dev-toolchain install"
                before = tools.snapshot()
                r = tools.run("tools", "install", extra_env=extra)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertIn(hint, r.stdout + r.stderr)
                self.assertEqual(tools.calls(), [])
                self.assertEqual(tools.snapshot(), before)

    def test_tools_install_dry_run_runs_nothing(self) -> None:
        """TASK-178#3 TASK-178#B4 --dry-run / DRY_RUN=true prints every planned step and executes none of them."""
        for how in ("flag", "flag-after", "env"):
            with self.subTest(how=how):
                tools = self._make_tools()
                tools.break_everything()
                before = tools.snapshot()
                if how == "flag":
                    r = tools.run("--dry-run", "tools", "install")
                elif how == "flag-after":
                    r = tools.run("tools", "install", "--dry-run")
                else:
                    r = tools.run("tools", "install", extra_env={"DRY_RUN": "true"})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(tools.calls(), [])
                self.assertEqual(tools.snapshot(), before)
                out = r.stdout
                plans = [
                    "  + brew install --formula -- bat ripgrep",
                    "  + brew install --cask -- claude-code secretive tflint",
                    "  + uv tool install -- vulture",
                    "  + sh " + str(tools.toolchain) + " sync",
                    "./gradlew installDist",
                    "  + ln -s ../dev/tool/tool.sh",
                ]
                pos = [out.find(p) for p in plans]
                self.assertNotIn(-1, pos, out)
                self.assertEqual(pos, sorted(pos), out)

    def test_tools_capture_is_deterministic_and_keeps_prereq_rows(self) -> None:
        """TASK-178#4 TASK-178#B5 capture classifies bin/* by realpath, keeps prereq rows verbatim, and is byte-stable."""
        tools = self._make_tools()
        odd = "zz-custom\tprereq\tdev-toolchain\tcheck: which   uv   (손으로 쓴 행)"
        stale = "gone\tbrew\tgone"
        shuffled = [PREREQ_ROWS[3], odd, *PREREQ_ROWS[:3], *PREREQ_ROWS[4:], stale]
        (tools.manifest / "tools.tsv").write_text("\n".join(shuffled) + "\n")
        r = tools.run("tools", "capture")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        path = tools.manifest / "tools.tsv"
        first = path.read_bytes()
        self.assertTrue(first.startswith(b"#"))
        raw_lines = path.read_text().splitlines()
        self.assertTrue(all(ln.strip() for ln in raw_lines), f"Blank lines found in tools.tsv: {raw_lines!r}")
        self.assertEqual(data_lines(path), PREREQ_ROWS + [odd] + tools.command_rows())
        self.assertNotIn(str(tools.home), path.read_text().replace(str(tools.jq), ""))
        self.assertEqual(tools.run("tools", "capture").returncode, 0)
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual(tools.run("tools", "status").returncode, 0)

    def test_install_sh_dispatches_workspace_tools(self) -> None:
        """TASK-178#2 `sh install.sh workspace tools status` reaches the tools subcommand."""
        tools = self._make_tools()
        r = subprocess.run(
            ["sh", str(INSTALL), "workspace", "tools", "status"],
            check=False,
            env=dict(tools.env, PATH=tools.env["PATH"] + os.pathsep + os.path.dirname(SYSTEM_PYTHON)),
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK", r.stdout)

    def test_tools_run_on_system_python(self) -> None:
        """TASK-178#6 tools --help / status / capture / install --dry-run run under the macOS system python3 (3.9)."""
        tools = self._make_tools()
        for args in (("tools", "--help"), ("tools", "status"), ("tools", "capture"), ("tools", "install", "--dry-run")):
            r = tools.run(*args, python=SYSTEM_PYTHON)
            self.assertEqual(r.returncode, 0, (args, r.stdout + r.stderr))

    def test_committed_repos_have_the_agreed_owner(self) -> None:
        """TASK-179#1 TASK-179#B1 every committed repos.tsv row has an owner column equal to the user's split."""
        text = (REPO / "workspace" / "repos.tsv").read_text()
        rows = [ln.split("\t") for ln in text.splitlines() if ln and not ln.startswith("#")]
        self.assertEqual({r[0]: r[2] for r in rows}, OWNERS)
        self.assertTrue(all(len(r) == 3 for r in rows))
        self.assertIn("가장 가까운", text)

    def test_capture_keeps_owner_values(self) -> None:
        """TASK-179#2 TASK-179#B2 capture rewrites paths/URLs from the machine but keeps each repo's owner."""
        world = self._make_world()
        write_owned_manifest(world)
        self.assertEqual(world.run("capture").returncode, 0)
        first = (world.manifest / "repos.tsv").read_text()
        self.assertIn(f"alpha\t{world.url_alpha}\tclaude", first)
        self.assertIn(f"group/beta\t{world.url_beta}\tantigravity", first)
        self.assertEqual(world.run("capture").returncode, 0)
        self.assertEqual((world.manifest / "repos.tsv").read_text(), first)

    def test_owner_resolves_nearest_listed_repo(self) -> None:
        """TASK-179#3 relative paths resolve against the githubs root to the nearest listed repo."""
        cases = [
            ("alpha", "claude"),
            ("alpha/tool.sh", "claude"),
            ("group/beta/sub/file", "antigravity"),
            ("alias", "antigravity"),
        ]
        for path, owner in cases:
            with self.subTest(path=path, owner=owner):
                world = self._make_world()
                write_owned_manifest(world)
                r = world.run("owner", path)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout.strip(), owner)

    def test_owner_accepts_absolute_paths(self) -> None:
        """TASK-179#3 absolute paths work too."""
        world = self._make_world()
        write_owned_manifest(world)
        r = world.run("owner", str(world.root / "group" / "beta"))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "antigravity"))

    def test_owner_outside_listed_repos_is_unknown(self) -> None:
        """TASK-179#3 TASK-179#B3 a path no listed repo contains is 'unknown' with exit 1."""
        for path in ("group", "nowhere/at/all", "/"):
            with self.subTest(path=path):
                world = self._make_world()
                write_owned_manifest(world)
                r = world.run("owner", path)
                self.assertEqual((r.returncode, r.stdout.strip()), (1, "unknown"))

    def test_status_shows_owner(self) -> None:
        """TASK-179#3 status prints each repo's owner."""
        world = self._make_world()
        write_owned_manifest(world)
        r = world.run("status")
        self.assertIn("claude", r.stdout)
        self.assertIn("antigravity", r.stdout)

    def test_owner_values_are_validated(self) -> None:
        """TASK-179#4 an owner outside claude/antigravity/null (including removed claude-other) is a manifest error (exit 2)."""
        world = self._make_world()
        for invalid_owner in ("someone", "claude-other"):
            (world.manifest / "repos.tsv").write_text(f"alpha\t{world.url_alpha}\t{invalid_owner}\n")
            r = world.run("owner", "alpha")
            self.assertEqual(r.returncode, 2)
            self.assertIn("담당", r.stdout + r.stderr)

    def test_null_owner_is_accepted_and_preserved_by_capture(self) -> None:
        """Explicit 'null' owner resolves to 'null' (exit 0) and is preserved across capture."""
        world = self._make_world()
        (world.manifest / "repos.tsv").write_text(
            f"alpha\t{world.url_alpha}\tnull\n"
            f"group/beta\t{world.url_beta}\tantigravity\n"
        )
        owner_run = world.run("owner", "alpha")
        self.assertEqual(owner_run.returncode, 0, owner_run.stdout + owner_run.stderr)
        self.assertEqual(owner_run.stdout.strip(), "null")
        capture_run = world.run("capture")
        self.assertEqual(capture_run.returncode, 0, capture_run.stdout + capture_run.stderr)
        self.assertIn(f"alpha\t{world.url_alpha}\tnull", (world.manifest / "repos.tsv").read_text())

    # == Coverage ==

    def test_status_is_default_subcommand(self) -> None:
        """Running with no subcommand behaves like status."""
        world = self._make_world()
        r = world.run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK", r.stdout)

    def test_capture_dry_run_writes_nothing(self) -> None:
        """capture --dry-run prints the plan and does not write the manifest files."""
        w = build_world(self._new_tmp_path())
        r = w.run("capture", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("  + ", r.stdout)
        self.assertFalse((w.manifest / "repos.tsv").exists())

    def test_status_without_manifest_fails_cleanly(self) -> None:
        """A missing manifest is an error (exit 2) with a hint, not a traceback."""
        w = build_world(self._new_tmp_path())
        r = w.run("status")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("capture", r.stderr)

    def test_tools_default_subcommand_is_status(self) -> None:
        """`workspace tools` with no subcommand behaves like `tools status`."""
        tools = self._make_tools()
        r = tools.run("tools")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK", r.stdout)

    def test_tools_invalid_provider_fails_cleanly(self) -> None:
        """An unknown provider in tools.tsv is a manifest error (exit 2), not a traceback."""
        tools = self._make_tools()
        tools.write_manifest(extra_rows=("bad\tnpm\tbad",))
        r = tools.run("tools", "status")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("npm", r.stderr)

    def test_tools_capture_keeps_row_of_unresolvable_command(self) -> None:
        """capture keeps the existing row of a command whose link does not resolve, and skips (warns) an unknown one."""
        tools = self._make_tools()
        shutil.rmtree(tools.prefix / "Cellar" / "ripgrep")
        os.symlink("../nowhere", tools.root / "bin" / "ghost")
        r = tools.run("tools", "capture")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        raw_lines = (tools.manifest / "tools.tsv").read_text().splitlines()
        self.assertTrue(all(ln.strip() for ln in raw_lines), f"Blank line leaked into tools.tsv: {raw_lines!r}")
        rows = data_lines(tools.manifest / "tools.tsv")
        self.assertIn("rg\tbrew\tripgrep", rows)
        self.assertFalse(any(row.startswith("ghost\t") for row in rows))
        self.assertIn("ghost", r.stdout + r.stderr)

    def test_tools_install_step_timeout(self) -> None:
        """A hanging install command is killed after WORKSPACE_TOOLS_TIMEOUT and the run exits 1."""
        tools = self._make_tools()
        shutil.rmtree(tools.home / ".local" / "share" / "uv" / "tools" / "vulture")
        _exe(tools.fakebin / "uv", "exec sleep 30\n")
        r = tools.run("tools", "install", extra_env={"WORKSPACE_TOOLS_TIMEOUT": "1"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("timeout", (r.stdout + r.stderr).lower())

    def test_tools_build_skipped_when_repo_missing(self) -> None:
        """A repo build whose repository is not cloned yet is reported (run bootstrap first), not attempted."""
        tools = self._make_tools()
        shutil.rmtree(tools.root / "fac")
        r = tools.run("tools", "install")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("bootstrap", r.stdout + r.stderr)
        self.assertEqual(tools.calls(), [])

    def test_tools_capture_ignores_non_symlink_files_in_bin(self) -> None:
        """Non-symlink metadata files (README.md, LICENSE, .git) inside ~/githubs/bin are ignored by `tools capture`."""
        tools = self._make_tools()
        (tools.root / "bin" / ".git").mkdir()
        (tools.root / "bin" / "README.md").write_text("# bin\n")
        (tools.root / "bin" / "LICENSE").write_text("AGPL-3.0-only\n")
        r = tools.run("tools", "capture")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        raw_lines = (tools.manifest / "tools.tsv").read_text().splitlines()
        self.assertTrue(all(ln.strip() for ln in raw_lines), f"Blank line leaked into tools.tsv: {raw_lines!r}")
        rows = data_lines(tools.manifest / "tools.tsv")
        for meta in (".git", "README.md", "LICENSE"):
            self.assertFalse(any(row.startswith(meta + "\t") for row in rows))


if __name__ == "__main__":
    unittest.main()

# ---
# title: test_tools_audit
# description: scripts/tools_audit.py 와 dev-toolchain workspace tools audit 의 역방향 CLI 감사·제외 목록·bin/README 정합성을 검증하는 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 역방향 CLI 감사가 실제로 누락된 pyproject/bin/루트/@oss 실행 파일, 낡은 제외 항목, bin/README.md 드리프트를
#   놓치지 않고 exit 1 로 잡아내는지 실제 git 저장소 샌드박스에서 기계적으로 증명해야 한다.
# [동작] 준비: 임시 githubs 루트에 실제 git 저장소·pyproject.toml·bin 심볼릭 링크·bin/README.md·tools-ignore.tsv 구성 →
#   실행: tools_audit 함수 및 workspace.py tools audit CLI → 단언: UNREGISTERED · STALE_IGNORE · README_MISSING/EXTRA · exit 0/1
# [확인] 이 파일 자체 — python3 -m unittest(Python 3.9 · 3.14.11) 및 전체 pytest 스위트로 검증한다.
# [한계] 임시 샌드박스 기준 검증이며, scripts/ 하위 비표준 위치의 비실행(0644) 파이썬 스크립트는 대상 범위 밖이다.
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
WORKSPACE_PY = SCRIPTS_DIR / "workspace.py"
INSTALL_SH = REPO_ROOT / "install.sh"
SYSTEM_PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import tools_audit


def _make_exec(path: Path, body: str = "#!/bin/sh\necho ok\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _git_commit_all(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
    )
    for cmd in (
        ["git", "-C", str(repo_dir), "init", "-b", "main"],
        ["git", "-C", str(repo_dir), "add", "-A"],
        ["git", "-C", str(repo_dir), "commit", "--no-gpg-sign", "-m", "init"],
    ):
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise RuntimeError(f"git failed: {cmd} -> {r.stderr}")


class TestToolsAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.root = self.home / "githubs"
        self.manifest = self.base / "manifest"
        self.bin_dir = self.root / "bin"
        for d in (self.home, self.root, self.manifest, self.bin_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Repo A: pyproject.toml [project.scripts] + root executable + auto-skipped gradlew/test/bak
        self.repo_a = self.root / "dev-tools" / "alpha"
        self.repo_a.mkdir(parents=True)
        (self.repo_a / "pyproject.toml").write_text(
            '[project]\nname = "alpha"\n\n[project.scripts]\nalpha-cli = "alpha.cli:main"\nhc = "alpha.hc:main"\n',
            encoding="utf-8",
        )
        _make_exec(self.repo_a / "alpha-root.py")
        _make_exec(self.repo_a / "gradlew")
        _make_exec(self.repo_a / "test_alpha.py")
        _make_exec(self.repo_a / "old.sh.bak")
        (self.repo_a / ".venv" / "bin").mkdir(parents=True)
        _make_exec(self.repo_a / ".venv" / "bin" / "alpha-cli")
        _git_commit_all(self.repo_a)
        # Untracked executable should not be discovered in git repo
        _make_exec(self.repo_a / "scratch_untracked.sh")

        # Repo B: <repo>/bin/* executable
        self.repo_b = self.root / "dev-tools" / "beta"
        _make_exec(self.repo_b / "bin" / "beta-tool")
        _make_exec(self.repo_b / "install.sh")
        _git_commit_all(self.repo_b)

        # OSS bundle binaries
        self.oss_bin = self.root / "opensource" / "in-use" / "demo-oss" / "current" / "bin"
        _make_exec(self.oss_bin / "demo-oss")
        _make_exec(self.oss_bin / "demo-oss.cmd")

        # Symlinks in ~/githubs/bin
        os.symlink("../dev-tools/alpha/.venv/bin/alpha-cli", self.bin_dir / "alpha-cli")
        os.symlink("../dev-tools/alpha/alpha-root.py", self.bin_dir / "alpha-root")
        os.symlink("../dev-tools/beta/bin/beta-tool", self.bin_dir / "beta-tool")
        os.symlink("../opensource/in-use/demo-oss/current/bin/demo-oss", self.bin_dir / "demo-oss")

        # Matching bin/README.md
        (self.bin_dir / "README.md").write_text(
            "# bin\n\n"
            "## 2. 자체 제작 CLI 진입점\n\n"
            "| 명령 | 대상 | 역할 |\n"
            "| :--- | :--- | :--- |\n"
            "| `alpha-cli` | a | a |\n"
            "| `alpha-root` | a | a |\n"
            "| `beta-tool` | b | b |\n\n"
            "## 3. 버전 고정 오픈소스(@oss) 번들 CLI 진입점\n\n"
            "`demo-oss`, `demo-oss`\n",
            encoding="utf-8",
        )

        # Workspace manifests
        (self.manifest / "repos.tsv").write_text(
            "bin\tgit@example:bin.git\tantigravity\n"
            "dev-tools/alpha\tgit@example:alpha.git\tantigravity\n"
            "dev-tools/beta\tgit@example:beta.git\tantigravity\n",
            encoding="utf-8",
        )
        self.ignore_file = self.manifest / "tools-ignore.tsv"
        self.ignore_file.write_text(
            "oss\tdemo-oss.cmd\tWindows 전용\n"
            "pyproject\tdev-tools/alpha:hc\t내부 전용\n"
            "repo\tdev-tools/beta/install.sh\t초기 설치기\n",
            encoding="utf-8",
        )

        self.sub_env = dict(os.environ)
        self.sub_env.update(
            HOME=str(self.home),
            WORKSPACE_ROOT=str(self.root),
            WORKSPACE_MANIFEST_DIR=str(self.manifest),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_clean_workspace_passes_via_cli_on_system_python39(self) -> None:
        proc = subprocess.run(
            [SYSTEM_PYTHON, str(WORKSPACE_PY), "tools", "audit"],
            env=self.sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("OK", proc.stdout)

        # Also verify dispatch through install.sh
        proc_sh = subprocess.run(
            ["sh", str(INSTALL_SH), "workspace", "tools", "audit"],
            env=self.sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_sh.returncode, 0, msg=proc_sh.stdout + proc_sh.stderr)

    def test_catches_unregistered_candidates_across_all_sources(self) -> None:
        # Remove ignores so pyproject/repo/oss candidates become unregistered
        self.ignore_file.write_text("# empty\n", encoding="utf-8")
        _, findings, _, _ = tools_audit.audit_workspace_bins(
            str(self.root),
            ["bin", "dev-tools/alpha", "dev-tools/beta"],
            str(self.ignore_file),
        )
        unreg = {(f.kind, f.key) for f in findings if f.code == "UNREGISTERED"}
        self.assertEqual(
            unreg,
            {
                ("pyproject", "dev-tools/alpha:hc"),
                ("repo", "dev-tools/beta/install.sh"),
                ("oss", "demo-oss.cmd"),
            },
        )

    def test_catches_stale_ignores_for_registered_and_deleted_items(self) -> None:
        self.ignore_file.write_text(
            "oss\tdemo-oss.cmd\tWindows 전용\n"
            "pyproject\tdev-tools/alpha:hc\t내부 전용\n"
            "repo\tdev-tools/beta/install.sh\t초기 설치기\n"
            "repo\tdev-tools/beta/bin/beta-tool\t이미 bin 에 등록됨\n"
            "oss\tghost-tool\t더 이상 없음\n",
            encoding="utf-8",
        )
        _, findings, _, _ = tools_audit.audit_workspace_bins(
            str(self.root),
            ["bin", "dev-tools/alpha", "dev-tools/beta"],
            str(self.ignore_file),
        )
        stale = {(f.kind, f.key) for f in findings if f.code == "STALE_IGNORE"}
        self.assertEqual(
            stale,
            {
                ("repo", "dev-tools/beta/bin/beta-tool"),
                ("oss", "ghost-tool"),
            },
        )

    def test_catches_bin_readme_missing_and_extra_commands(self) -> None:
        (self.bin_dir / "README.md").write_text(
            "# bin\n\n"
            "## 2. 자체 제작 CLI 진입점\n\n"
            "| 명령 | 대상 | 역할 |\n"
            "| :--- | :--- | :--- |\n"
            "| `alpha-cli` | a | a |\n"
            "| `ghost-cmd` | g | g |\n\n"
            "## 3. 버전 고정 오픈소스(@oss) 번들 CLI 진입점\n\n"
            "`demo-oss`, `demo-oss`\n",
            encoding="utf-8",
        )
        _, findings, _, _ = tools_audit.audit_workspace_bins(
            str(self.root),
            ["bin", "dev-tools/alpha", "dev-tools/beta"],
            str(self.ignore_file),
        )
        missing = {f.key for f in findings if f.code == "README_MISSING"}
        extra = {f.key for f in findings if f.code == "README_EXTRA"}
        self.assertEqual(missing, {"alpha-root", "beta-tool"})
        self.assertEqual(extra, {"ghost-cmd"})

    def test_catches_self_made_command_shadowing_system_bin(self) -> None:
        fake_sys = self.base / "fake-usr-bin"
        _make_exec(fake_sys / "reset")
        _make_exec(fake_sys / "demo-oss")
        os.symlink("../dev-tools/beta/install.sh", self.bin_dir / "reset")

        _, findings, _, _ = tools_audit.audit_workspace_bins(
            str(self.root),
            ["bin", "dev-tools/alpha", "dev-tools/beta"],
            str(self.ignore_file),
            system_bin_dirs=(str(fake_sys),),
        )
        shadows = {f.key for f in findings if f.code == "SYSTEM_SHADOW"}
        # Self-made `reset` shadows fake_sys/reset, while @oss `demo-oss` is allowed.
        self.assertEqual(shadows, {"reset"})

    def test_committed_tools_ignore_tsv_is_well_formed(self) -> None:
        committed = REPO_ROOT / "workspace" / "tools-ignore.tsv"
        self.assertTrue(committed.is_file())
        loaded = tools_audit.load_tools_ignore(str(committed))
        self.assertIn(("pyproject", "freeride/doctree:doctree"), loaded)
        self.assertIn(("pyproject", "freeride/handcrafted-python:hc"), loaded)
        self.assertIn(("repo", "dev-tools/omnivim/bin/reset"), loaded)
        self.assertGreaterEqual(len(loaded), 15)


if __name__ == "__main__":
    unittest.main()

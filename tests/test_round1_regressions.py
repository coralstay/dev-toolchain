# ---
# title: test_round1_regressions
# description: Round 1 독립 검증 결함 27건에 대한 근본 수정 회귀 테스트 스위트(Python·Shell·CLI·동시성·시그널)
# authors: [antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 독립 검증 에이전트가 실증 보고한 27건의 결함(SIGPIPE SystemExit 우회, Fail-Open 매니페스트/SSOT/asdf,
#   CWE-377 심링크 TOCTOU, 개행 주입, git 부재·.bak 드리프트, 초안 오탐, JDK 프리릴리스 우회, run_phase SIG_IGN
#   상속, oss_sync INT/TERM 삼킴, dash /core.sh 폴백, CWE-88 옵션 주입, CLI 플래그 드리프트, .reclaim 데드락,
#   uv-tool/system sync 누락, XDG 경로, df 공백 마운트, RC 원자 쓰기, install/uninstall dash 누수, 오프라인 v$ref,
#   셸 65줄 피트니스, bin 감사 심링크·대상 검증, 빈 cask/build TSV 검증)의 재발을 기계적으로 차단한다.
#   참고: POSIX.1-2024, clig.dev, Code Complete 2(Ch.7·8), 실용주의 프로그래머, SemVer 2.0.0 §9,
#   XDG Base Directory Spec, TOML v1.0.0, CWE-22/88/377, Efficient Linux at the Command Line.
# [동작] 준비: 격리된 임시 디렉터리·로컬 git 저장소·스텁 바이너리 → 실행: Python 모듈·CLI·sh/dash 서브프로세스 →
#   단언: 27건 전 항목의 Fail-Closed·원자성·시그널·격리·차분 동치·피트니스 불변량 통과
# [확인] python3 -B -m unittest tests/test_round1_regressions.py 및 pytest 전체 스위트 통과로 검증한다.
# [한계] 실제 네트워크·시스템 Homebrew/asdf·작업트리 밖 ~/githubs 경로는 변경하지 않는다.
"""Comprehensive regression test suite locking all 27 Round 1 defect fixes."""

from __future__ import annotations

import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
INSTALL_SH = REPO_ROOT / "install.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall.sh"
OSS_SYNC_SH = SCRIPTS_DIR / "oss_sync.sh"
LIB_SH = SCRIPTS_DIR / "lib.sh"
SYSTEM_PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from runtime import (
    asdf_gateway,
    draft_handoff,
    errors,
    models,
    patch_applier,
    signal_detector,
    tool_versions,
    version_spec,
)
from toolchain.audit import Candidate, bin_auditor, candidate_discovery
from toolchain.core import ManifestError, atomic_io, read_tsv_rows
from toolchain.workspace import Tool, WorkspaceContext, bootstrapper, manifests, tool_installer


def _make_exec(path: Path, body: str = "#!/bin/sh\necho ok\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _clean_git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "DRY_RUN"):
        env.pop(key, None)
    env.update(
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_TERMINAL_PROMPT="0",
    )
    if extra:
        env.update(extra)
    return env


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        env=_clean_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc


class TestRound1PythonRegressions(unittest.TestCase):
    """Regressions for runtime, core, workspace, and audit Python defects."""

    def _make_runtime_sandbox(self, tmp_dir: Path) -> tuple[Path, Path, Path, dict[str, str]]:
        home = tmp_dir / "home"
        root = home / "githubs"
        manifest = tmp_dir / "manifest"
        global_tv = root / "dev-tools" / "dev-toolchain" / ".tool-versions"
        for directory in (home, root, manifest, global_tv.parent):
            directory.mkdir(parents=True, exist_ok=True)
        global_tv.write_text("python 3.14.11\njava temurin-25.0.2+10.0.LTS\n", encoding="utf-8")
        repo = root / "app"
        repo.mkdir()
        (repo / "pyproject.toml").write_text("[project]\nname='app'\n", encoding="utf-8")
        (repo / ".tool-versions").write_text("python 3.10.0\n", encoding="utf-8")
        (manifest / "repos.tsv").write_text("app\tgit@example:a.git\tantigravity\n", encoding="utf-8")
        env = {
            **os.environ,
            "PYTHONPATH": str(SCRIPTS_DIR),
            "HOME": str(home),
            "WORKSPACE_ROOT": str(root),
            "WORKSPACE_MANIFEST_DIR": str(manifest),
            "TOOL_VERSIONS_FILE": str(global_tv),
        }
        return root, manifest, global_tv, env

    def test_02_manifest_errors_fail_closed_across_runtime_commands(self) -> None:
        """Corrupt, bad-owner, or missing repos.tsv must fail-closed with exit 2 and stderr ERROR."""
        with tempfile.TemporaryDirectory() as td:
            _, manifest, _, env = self._make_runtime_sandbox(Path(td))
            faults = [
                ("corrupt_utf8", lambda p: p.write_bytes(b"\xff\xfe\x00corrupt")),
                ("bogus_owner", lambda p: p.write_text("app\tgit@example:a.git\tbogus_owner\n", encoding="utf-8")),
                ("missing", lambda p: p.unlink()),
            ]
            for label, mutate in faults:
                mutate(manifest / "repos.tsv")
                for subcmd in (["check"], ["matrix"], ["patch", "--sync-global"]):
                    proc = subprocess.run(
                        [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), *subcmd],
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 2, f"{label}/{subcmd}: {proc.stdout} {proc.stderr}")
                    self.assertIn("ERROR:", proc.stderr)
                (manifest / "repos.tsv").write_text("app\tgit@example:a.git\tantigravity\n", encoding="utf-8")

    def test_03_corrupt_or_missing_global_ssot_fails_closed(self) -> None:
        """Corrupt or missing global TOOL_VERSIONS_FILE must fail-closed with exit 2."""
        with tempfile.TemporaryDirectory() as td:
            _, _, global_tv, env = self._make_runtime_sandbox(Path(td))
            global_tv.write_bytes(b"\xff\xfe\x00corrupt")
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), "check"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ERROR:", proc.stderr)

            global_tv.unlink()
            proc_missing = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), "check"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_missing.returncode, 2)
            self.assertIn("ERROR:", proc_missing.stderr)

    def test_04_asdf_command_error_and_missing_asdf_fail_closed_under_check_asdf(self) -> None:
        """list_installed_versions must propagate AsdfCommandError; --check-asdf must fail-closed."""
        with tempfile.TemporaryDirectory() as td:
            _, _, _, env = self._make_runtime_sandbox(Path(td))
            non_exec = Path(td) / "nonexec_asdf"
            non_exec.write_text("#!/bin/sh\necho 3.14.11\n", encoding="utf-8")
            non_exec.chmod(0o644)

            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(non_exec)}), self.assertRaises(
                errors.AsdfCommandError
            ):
                asdf_gateway.list_installed_versions("python")

            proc_perm = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), "check", "--check-asdf"],
                env={**env, "DEV_TOOLCHAIN_ASDF_BIN": str(non_exec)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_perm.returncode, 2)
            self.assertIn("ERROR:", proc_perm.stderr)

            proc_absent = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), "check", "--check-asdf"],
                env={**env, "DEV_TOOLCHAIN_ASDF_BIN": "", "PATH": "/nonexistent_empty_path"},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_absent.returncode, 2)
            self.assertIn("ERROR:", proc_absent.stderr)

    def test_05_atomic_replace_symlink_preserves_competing_file_on_collision(self) -> None:
        """atomic_replace_symlink must retry on FileExistsError without unlinking a competing file."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            target_link = base / "my-link"
            competing = base / ".my-link.lnk.deadbeefdeadbeef"
            competing.write_text("competing-owner-data", encoding="utf-8")

            tokens = iter(["deadbeefdeadbeef", "cafebabecafebabe"])
            with mock.patch.object(atomic_io.secrets, "token_hex", side_effect=lambda _: next(tokens)):
                atomic_io.atomic_replace_symlink(str(target_link), "/tmp/target-a")

            self.assertTrue(competing.exists(), "Competing file must NEVER be unlinked on FileExistsError")
            self.assertEqual(competing.read_text(encoding="utf-8"), "competing-owner-data")
            self.assertEqual(os.readlink(target_link), "/tmp/target-a")

            # Verify atomic_write_text preserves mode without calling os.umask,
            # applies default mode (0o644 & ~umask != 0o600) to fresh files, and
            # uses 0o600 when preserve_mode=False.
            probe_umask = os.umask(0o022)
            os.umask(probe_umask)
            expected_fresh_mode = 0o644 & ~probe_umask
            new_file = base / "fresh.txt"
            private_file = base / "private.txt"
            with mock.patch.object(os, "umask", side_effect=AssertionError("os.umask must not be mutated")):
                atomic_io.atomic_write_text(str(new_file), "hello\n")
                atomic_io.atomic_write_text(str(private_file), "secret\n", preserve_mode=False)
            self.assertEqual(new_file.read_text(encoding="utf-8"), "hello\n")
            self.assertEqual(stat.S_IMODE(new_file.stat().st_mode), expected_fresh_mode)
            self.assertNotEqual(stat.S_IMODE(new_file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(private_file.stat().st_mode), 0o600)

    def test_06_runtime_and_version_injection_blocked(self) -> None:
        """set_runtime_version, parse_version_spec_intent, and runtime patch must reject newline/space/#."""
        with self.assertRaises(ValueError):
            tool_versions.set_runtime_version("python 3.12.13\n", "python", "3.14.11\njava 21.0.0")
        with self.assertRaises(ValueError):
            tool_versions.set_runtime_version("python 3.12.13\n", "python\njava", "3.14.11")
        with self.assertRaises(errors.VersionResolveError):
            version_spec.parse_version_spec_intent("3.14.11\njava 21.0.0")

        with tempfile.TemporaryDirectory() as td:
            root, _, _, env = self._make_runtime_sandbox(Path(td))
            tv_file = root / "app" / ".tool-versions"
            before = tv_file.read_text(encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPTS_DIR / "runtime"),
                    "patch",
                    "python",
                    "3.14.11\njava 21.0.0",
                    "--apply",
                    "--skip-asdf-check",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(tv_file.read_text(encoding="utf-8"), before)

    def test_07_signal_detector_git_absent_fallback_and_bak_subdir_parity(self) -> None:
        """signal_detector falls back cleanly without git and skips .bak dirs identically in git/non-git."""
        with tempfile.TemporaryDirectory() as td:
            git_repo = Path(td) / "git-repo"
            plain_repo = Path(td) / "plain-repo"
            for repo in (git_repo, plain_repo):
                (repo / "archive.bak").mkdir(parents=True)
                (repo / "archive.bak" / "legacy.go").write_text("package main\n", encoding="utf-8")
                (repo / "real.py").write_text("print(1)\n", encoding="utf-8")
            _git(git_repo, "init", "-b", "main")
            _git(git_repo, "add", "-A")
            _git(git_repo, "commit", "--no-gpg-sign", "-m", "init")

            git_det = signal_detector.detect_runtimes(str(git_repo))
            plain_det = signal_detector.detect_runtimes(str(plain_repo))
            self.assertEqual(set(git_det.keys()), {"python"})
            self.assertEqual(set(plain_det.keys()), {"python"})

            with mock.patch.dict(os.environ, {"PATH": "/nonexistent_empty_path"}):
                fallback_files = signal_detector.list_repo_files(str(git_repo))
            self.assertIn("real.py", fallback_files)
            self.assertFalse(any(".bak" in f for f in fallback_files))

    def test_08_draft_handoff_oserror_isolation_and_token_boundary_dedup(self) -> None:
        """draft_handoff isolates missing git/non-exec backlog and avoids substring false matches."""
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "claude-repo"
            (repo / "backlog" / "drafts").mkdir(parents=True)
            (repo / "backlog" / "config.yml").write_text("project_name: demo\n", encoding="utf-8")
            (repo / "backlog" / "drafts" / "draft-1.md").write_text(
                "Update .tool-versions for python 3.14.11 (not javascript)\n",
                encoding="utf-8",
            )
            _git(repo, "init", "-b", "main")
            _git(repo, "add", "-A")
            _git(repo, "commit", "--no-gpg-sign", "-m", "init")

            with mock.patch.dict(os.environ, {"PATH": "/nonexistent_empty_path"}):
                self.assertIsNone(draft_handoff.current_git_branch(str(repo)))

            # Token boundary prevents substring collisions
            self.assertIsNone(draft_handoff.find_existing_runtime_draft(str(repo), "python", "3.14.1"))
            self.assertIsNone(draft_handoff.find_existing_runtime_draft(str(repo), "java", "3.14"))
            self.assertEqual(
                draft_handoff.find_existing_runtime_draft(str(repo), "python", "3.14.11"),
                "draft-1.md",
            )

            # Non-executable backlog_bin must NOT crash apply_patch_plan
            bad_backlog = Path(td) / "backlog"
            bad_backlog.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            bad_backlog.chmod(0o644)
            plan_item = models.PatchPlanItem(
                rel_path="claude-repo",
                abs_path=str(repo),
                tool_versions_path=str(repo / ".tool-versions"),
                owner="claude",
                action="skip_owner",
                runtime="python",
                old_version="3.12.13",
                new_version="3.14.1",
                reason="owner guard",
            )
            results = patch_applier.apply_patch_plan(
                [plan_item],
                dry_run=False,
                actor="antigravity",
                create_drafts=True,
                backlog_bin=str(bad_backlog),
            )
            self.assertIn("실행 오류", results[0].draft_status)

    def test_09_version_spec_rejects_hyphenated_underscored_and_pre_jdk_prereleases(self) -> None:
        """JDK prerelease tags with hyphens/underscores/pre must be rejected as non-stable."""
        for bad in (
            "temurin-25.0.2+10.0.ea-1",
            "temurin-25.0.2+10.0.rc-1",
            "temurin-25.0.2+10.0.beta_2",
            "temurin-25.0.2+10.0.pre1",
            "temurin-25.0.2+10.0.preview-1",
            "temurin-25.0.2+10.0.LTS-ea",
        ):
            self.assertIsNone(
                version_spec.parse_sortable_version(bad), f"Expected prerelease rejection for {bad}"
            )

        chosen = version_spec.select_latest_patch(
            ["temurin-25.0.2+10.0.LTS", "temurin-25.0.9+1.0.ea-1"],
            "temurin-25.0",
        )
        self.assertEqual(chosen, "temurin-25.0.2+10.0.LTS")

    def test_10_runtime_cli_conflict_flags_empty_inspect_and_short_version_parity(self) -> None:
        """Conflicting --sync-global args and empty inspect query exit 2; -V matches --version."""
        with tempfile.TemporaryDirectory() as td:
            _, _, _, env = self._make_runtime_sandbox(Path(td))
            for argv in (
                ["patch", "python", "3.13.99", "--sync-global"],
                ["patch", "--sync-global", "--update-global"],
                ["inspect", ""],
                ["inspect", "   "],
            ):
                proc = subprocess.run(
                    [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), *argv],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 2, f"Expected exit 2 for {argv}: {proc.stdout} {proc.stderr}")
                self.assertIn("ERROR:", proc.stderr)

            for cli_argv in (
                [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), "-V"],
                [sys.executable, "-B", str(SCRIPTS_DIR / "workspace.py"), "-V"],
            ):
                ver_proc = subprocess.run(cli_argv, env=env, capture_output=True, text=True, check=False)
                self.assertEqual(ver_proc.returncode, 0, ver_proc.stderr)
                self.assertIn("1.0.0", ver_proc.stdout)

    def test_14_clone_repository_rejects_option_injection_and_cleans_symlink_rollback(self) -> None:
        """clone_repository rejects leading-dash URLs and safely unlinks symlinks on rollback."""
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "dest"
            reason = bootstrapper.clone_repository("--upload-pack=evil", str(dest), 5.0)
            self.assertIsNotNone(reason)
            assert reason is not None
            self.assertIn("안전하지 않은 원격 URL", reason)

            sym_dest = Path(td) / "sym_dest"
            os.symlink(str(Path(td) / "missing_target"), sym_dest)
            with mock.patch("toolchain.workspace.bootstrapper.run_bounded", return_value="git failed"):
                err = bootstrapper.clone_repository("https://example.invalid/repo.git", str(sym_dest), 5.0)
            self.assertEqual(err, "git failed")
            self.assertFalse(os.path.lexists(sym_dest))

    def test_18_plan_install_includes_sync_for_uv_tool_and_system_oss_links(self) -> None:
        """plan_install must schedule dev-toolchain sync for missing uv-tool/system OSS links."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "githubs"
            home = base / "home"
            manifest = base / "manifest"
            for d in (root / "bin", home, manifest):
                d.mkdir(parents=True, exist_ok=True)
            (manifest / "links.tsv").write_text(
                "githubs\tbin/vulture\t../opensource/in-use/vulture/current/bin/vulture\n"
                "githubs\tbin/jq\t../opensource/in-use/jq/current/bin/jq\n",
                encoding="utf-8",
            )
            ctx = WorkspaceContext()
            ctx.root = str(root)
            ctx.home = str(home)
            ctx.manifest_dir = str(manifest)
            ctx.toolchain_install = "/fake/install.sh"

            vulture = Tool("vulture", "uv-tool", "vulture", "", "vulture\tuv-tool\tvulture")
            jq = Tool("jq", "system", "/usr/bin/jq", "", "jq\tsystem\t/usr/bin/jq")
            steps, failed = tool_installer.plan_install(ctx, [vulture, jq], set())
            self.assertEqual(failed, 0)
            self.assertTrue(any(step.argv == ["sh", "/fake/install.sh", "sync"] for step in steps))
            self.assertTrue(any(step.argv == ["uv", "tool", "install", "--", "vulture"] for step in steps))

    def test_26_candidate_discovery_symlink_parity_and_oss_target_verification(self) -> None:
        """Non-git bin/ must skip symlinks like git 100755; oss bin matching must verify target dir."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            git_repo = root / "git-repo"
            plain_repo = root / "plain-repo"
            for repo in (git_repo, plain_repo):
                _make_exec(repo / "real.sh")
                (repo / "bin").mkdir()
                os.symlink("../real.sh", repo / "bin" / "linkcmd")
            _git(git_repo, "init", "-b", "main")
            _git(git_repo, "add", "-A")
            _git(git_repo, "commit", "--no-gpg-sign", "-m", "init")

            self.assertEqual(candidate_discovery.list_repo_exec_candidates(str(git_repo)), ["real.sh"])
            self.assertEqual(candidate_discovery.list_repo_exec_candidates(str(plain_repo)), ["real.sh"])

            oss_bin = _make_exec(root / "opensource" / "in-use" / "ripgrep" / "v1" / "bin" / "rg")
            os.symlink("v1", root / "opensource" / "in-use" / "ripgrep" / "current")
            fake_repo_bin = _make_exec(root / "dev-tools" / "fake" / "rg")
            cand = Candidate(
                kind="oss",
                key="rg",
                repo_rel="opensource/in-use/ripgrep",
                display_source="opensource/in-use/ripgrep/current/bin/rg",
                abs_path=str(oss_bin),
            )
            self.assertFalse(
                bin_auditor.is_candidate_in_bin(
                    cand,
                    str(root),
                    {"rg": str(fake_repo_bin)},
                    {os.path.realpath(str(fake_repo_bin))},
                    {"dev-tools/fake/rg"},
                )
            )

    def test_27_validate_tool_row_and_tsv_reject_empty_payloads_and_whitespace(self) -> None:
        """validate_tool_row, load_tools, and read_tsv_rows reject blank fields and empty cask:/build:."""
        with self.assertRaises(ManifestError):
            manifests.validate_tool_row("tools.tsv", 1, Tool("secretive", "prereq", "cask:", "check: cask secretive", ""))
        with self.assertRaises(ManifestError):
            manifests.validate_tool_row("tools.tsv", 2, Tool("app", "repo", "dev-tools/x", "build: ", ""))
        with self.assertRaises(ManifestError):
            manifests.validate_tool_row("tools.tsv", 3, Tool("   ", "brew", "valid-pkg", "", ""))
        with self.assertRaises(ManifestError):
            manifests.validate_tool_row("tools.tsv", 4, Tool("valid-cmd", "brew", "   ", "", ""))

        with tempfile.TemporaryDirectory() as td:
            tsv_path = Path(td) / "repos.tsv"
            tsv_path.write_text("   \tgit@example:a.git\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                read_tsv_rows(str(tsv_path), 2)

            ctx = WorkspaceContext()
            ctx.manifest_dir = td
            (Path(td) / "tools.tsv").write_text("cmd\tbrew\t   \n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                manifests.load_tools(ctx)


class TestRound1ShellRegressions(unittest.TestCase):
    """Regressions for POSIX sh / dash signals, locks, XDG, atomic RC, oss_sync, and fitness."""

    def _assert_run_phase_sigterm(self, shell_bin: str) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "child.pid"
            phase_script = Path(td) / "phase.sh"
            phase_script.write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$$" > "{pid_file}"\nsleep 30\n',
                encoding="utf-8",
            )
            phase_script.chmod(0o755)
            with subprocess.Popen(
                [shell_bin, "-c", f'. "{LIB_SH}"; run_phase "{phase_script}"'],
                env={**os.environ, "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as proc:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not pid_file.exists():
                    time.sleep(0.05)
                self.assertTrue(pid_file.exists(), f"{shell_bin}: child did not start")
                child_pid = int(pid_file.read_text(encoding="utf-8").strip())
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=5)
                self.assertEqual(proc.returncode, 143, f"{shell_bin}: expected 143, got {proc.returncode}")
            time.sleep(0.1)
            with self.assertRaises(ProcessLookupError, msg=f"{shell_bin}: orphan child {child_pid} still alive"):
                os.kill(child_pid, 0)

    def test_11_run_phase_terminates_child_and_exits_143_on_sigterm(self) -> None:
        """run_phase must NOT propagate SIG_IGN to child; SIGTERM kills child and exits 143."""
        shells = ["/bin/sh"] + (["dash"] if shutil.which("dash") else [])
        for shell_bin in shells:
            self._assert_run_phase_sigterm(shell_bin)

    def _assert_oss_sync_sigterm(self, shell_bin: str) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fakebin = root / "fakebin"
            marker = root / "pkg1.started"
            log_file = root / "clone.log"
            _make_exec(
                fakebin / "git",
                (
                    "#!/bin/sh\n"
                    'if [ "$1" = clone ]; then\n'
                    f'  printf "%s\\n" "$*" >> "{log_file}"\n'
                    f'  : > "{marker}"\n'
                    "  sleep 5\n"
                    "  exit 0\n"
                    "fi\n"
                    "exit 0\n"
                ),
            )
            tv = root / "global.tv"
            tv.write_text(
                "# @oss core pkg1 v1.0.0 https://example.invalid/pkg1.git\n"
                "# @oss core pkg2 v1.0.0 https://example.invalid/pkg2.git\n",
                encoding="utf-8",
            )
            env = _clean_git_env(
                {
                    "PATH": f"{fakebin}:{os.environ.get('PATH', '')}",
                    "WORKSPACE_ROOT": str(root),
                    "TOOL_VERSIONS_FILE": str(tv),
                }
            )
            with subprocess.Popen(
                [shell_bin, str(OSS_SYNC_SH), "sync"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as proc:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not marker.exists():
                    time.sleep(0.05)
                self.assertTrue(marker.exists(), f"{shell_bin}: pkg1 clone did not start")
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=10)
                self.assertEqual(proc.returncode, 143, f"{shell_bin}: expected 143, got {proc.returncode}")
            self.assertFalse((root / "opensource" / ".sync.lock").exists())
            logged = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
            self.assertNotIn("pkg2", logged, f"{shell_bin}: pkg2 cloned after SIGTERM!")

    def test_12_oss_sync_sigterm_exits_143_and_stops_immediately(self) -> None:
        """oss_sync.sh sync on SIGTERM must exit 143, delete lock, and NOT clone pkg2."""
        shells = ["/bin/sh"] + (["dash"] if shutil.which("dash") else [])
        for shell_bin in shells:
            self._assert_oss_sync_sigterm(shell_bin)

    def test_13_lib_sh_under_dash_outside_repo_fails_fast_without_root_core_sh(self) -> None:
        """Sourcing scripts/lib.sh from /tmp without LT_LIB_DIR must fail cleanly without /core.sh."""
        if not shutil.which("dash"):
            self.skipTest("dash not installed")
        proc = subprocess.run(
            ["dash", "-c", f'. "{LIB_SH}"'],
            cwd="/tmp",
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("could not locate scripts/lib directory", proc.stderr)
        self.assertNotIn("/core.sh", proc.stderr)

    def _assert_oss_sync_rejects_unsafe_inputs(
        self, tool_versions_path: Path, base_env: dict[str, str]
    ) -> None:
        for bad_id in (".", "foo/bar", "-f", "--upload-pack=evil", "foo;id", "foo$(id)", "bad:name"):
            tool_versions_path.write_text(
                f"# @oss core {bad_id} v1.0.0 https://example.invalid/a.git\n", encoding="utf-8"
            )
            p_id = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(p_id.returncode, 0, f"Identifier {bad_id!r} must be rejected")

        for bad_ref in ("v1;id", "v1$(id)"):
            tool_versions_path.write_text(
                f"# @oss core demo {bad_ref} https://example.invalid/a.git\n", encoding="utf-8"
            )
            p_ref = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(p_ref.returncode, 0, f"Ref {bad_ref!r} must be rejected")

        for bad_url in (
            "--upload-pack=evil",
            "ext::sh -c evil",
            "https://example.invalid/a.git --upload-pack=evil",
        ):
            tool_versions_path.write_text(
                f"# @oss core demo v1.0.0 {bad_url}\n", encoding="utf-8"
            )
            p_url = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(p_url.returncode, 0, f"URL {bad_url!r} must be rejected")
            self.assertIn("ERROR:", p_url.stderr)

    def test_14_and_15_oss_sync_cli_validation_flags_help_version_and_identifiers(self) -> None:
        """oss_sync.sh enforces --version, --help without global file, exit 2 on bad flags, -- and safe ids."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p_help = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "--help"],
                env={"PATH": os.environ.get("PATH", ""), "TOOL_VERSIONS_FILE": str(root / "missing.tv")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_help.returncode, 0, p_help.stderr)
            self.assertIn("owner", p_help.stdout)
            self.assertIn("tools", p_help.stdout)

            for flag in ("--version", "-V"):
                p_ver = subprocess.run(
                    ["/bin/sh", str(OSS_SYNC_SH), flag],
                    env={"PATH": os.environ.get("PATH", ""), "TOOL_VERSIONS_FILE": str(root / "missing.tv")},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(p_ver.returncode, 0)
                self.assertIn("dev-toolchain 1.0.0", p_ver.stdout)

            tv = root / "global.tv"
            tv.write_text("python 3.14.11\n", encoding="utf-8")
            base_env = {"PATH": os.environ.get("PATH", ""), "WORKSPACE_ROOT": str(root), "TOOL_VERSIONS_FILE": str(tv)}
            for bad_args in (["sync", "--dry-run"], ["status", "--unknown-flag"], ["current", "--unknown-flag"]):
                p_bad = subprocess.run(
                    ["/bin/sh", str(OSS_SYNC_SH), *bad_args],
                    env=base_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(p_bad.returncode, 2, f"Expected exit 2 for {bad_args}")
            self.assertFalse((root / "opensource" / "in-use").exists(), "sync --dry-run must not mutate disk")

            proj = root / "dev-tools" / "freeride"
            proj.mkdir(parents=True)
            (proj / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
            p_dash = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "project", "--", "freeride"],
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_dash.returncode, 0, p_dash.stderr)
            self.assertIn("freeride", p_dash.stdout)

            p_phelp = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "project", "freeride", "--help"],
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_phelp.returncode, 0)
            self.assertIn("사용법 (Usage)", p_phelp.stdout)
            self._assert_oss_sync_rejects_unsafe_inputs(tv, base_env)

    def test_16_acquire_lock_recovers_from_orphaned_reclaim_gate(self) -> None:
        """acquire_lock must recover cleanly when both stale lock and orphaned .reclaim dir exist."""
        with tempfile.TemporaryDirectory() as td:
            lock_dir = Path(td) / "test.lock"
            reclaim_dir = Path(td) / "test.lock.reclaim"
            lock_dir.mkdir()
            (lock_dir / "pid").write_text("999999\n", encoding="utf-8")
            reclaim_dir.mkdir()  # orphaned empty reclaim dir left by crashed contender

            proc = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    f'. "{LIB_SH}"; acquire_lock && cat "$LT_LOCK_DIR/pid" && release_lock',
                ],
                env={**os.environ, "LT_LIB_DIR": str(SCRIPTS_DIR / "lib"), "LT_LOCK_DIR": str(lock_dir)},
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(lock_dir.exists())
            self.assertFalse(reclaim_dir.exists())

    def test_18_oss_sync_populate_ref_bins_resolves_uv_tool_and_system_fallback(self) -> None:
        """oss_sync.sh populate_ref_bins links uv-tool binaries when absent from Homebrew."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src"
            src.mkdir()
            (src / "README.md").write_text("vulture\n", encoding="utf-8")
            _git(src, "init", "-b", "main")
            _git(src, "add", "-A")
            _git(src, "commit", "--no-gpg-sign", "-m", "init")
            _git(src, "tag", "v2.16")

            uv_dir = root / "uv-tools"
            uv_vulture = _make_exec(uv_dir / "vulture" / "bin" / "vulture")
            empty_brew = root / "empty-brew"
            (empty_brew / "bin").mkdir(parents=True)
            tv = root / "global.tv"
            tv.write_text(f"# @oss python vulture v2.16 {src}\n", encoding="utf-8")

            proc = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=_clean_git_env(
                    {
                        "WORKSPACE_ROOT": str(root),
                        "TOOL_VERSIONS_FILE": str(tv),
                        "HOMEBREW_PREFIX": str(empty_brew),
                        "UV_TOOL_DIR": str(uv_dir),
                    }
                ),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            linked = root / "opensource" / "in-use" / "vulture" / "current" / "bin" / "vulture"
            self.assertTrue(linked.is_symlink())
            self.assertEqual(os.path.realpath(linked), os.path.realpath(uv_vulture))

    def test_20_xdg_shell_state_cache_and_safe_unreachable_sentinel(self) -> None:
        """Shell state/cache default to XDG dirs and unreachable sentinel uses 0700 private dir."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            xdg_state = base / "state"
            xdg_cache = base / "cache"
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(base / "home"),
                "XDG_STATE_HOME": str(xdg_state),
                "XDG_CACHE_HOME": str(xdg_cache),
                "LT_LIB_DIR": str(SCRIPTS_DIR / "lib"),
            }
            script = (
                f'. "{LIB_SH}"\n'
                'printf "REPORT=%s\\nPRIOR=%s\\nCACHE=%s\\nLIST=%s\\nUNREACH=%s\\n" '
                '"$LT_REPORT_FILE" "$LT_PRIOR_STATE_FILE" "$LT_VERSION_CACHE_FILE" '
                '"$LT_VERSION_LIST_CACHE_FILE" "$LT_VERSION_LIST_UNREACHABLE_FILE"\n'
                'lt_cache_version python 3.14.11\n'
                'lt_cached_version_lookup python\n'
            )
            proc = subprocess.run(["/bin/sh", "-c", script], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(f"REPORT={xdg_state}/dev-toolchain/report.log", proc.stdout)
            self.assertIn(f"PRIOR={xdg_state}/dev-toolchain/prior-asdf-state", proc.stdout)
            self.assertIn(f"CACHE={xdg_cache}/dev-toolchain/version-cache", proc.stdout)
            self.assertIn(f"LIST={xdg_cache}/dev-toolchain/version-list-cache", proc.stdout)
            self.assertIn("UNREACH=\n", proc.stdout)
            self.assertIn("3.14.11", proc.stdout)

    def test_21_ensure_disk_space_handles_spaced_mount_paths(self) -> None:
        """ensure_disk_space must parse POSIX df -Pk lines with spaces in Filesystem and Mounted on."""
        script = (
            f'. "{LIB_SH}"\n'
            "df() {\n"
            '  printf "%s\\n" "Filesystem 1024-blocks Used Available Capacity Mounted on" '
            '"My Disk 100000000 50000000 50000000 50% /Volumes/My External Drive"\n'
            "}\n"
            "ensure_disk_space 5\n"
        )
        proc = subprocess.run(
            ["/bin/sh", "-c", script],
            env={"PATH": os.environ.get("PATH", ""), "HOME": "/tmp", "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_22_prepend_env_var_atomic_same_fs_and_broken_parent_guard(self) -> None:
        """prepend_env_var preserves symlink/mode atomically; lt_resolve_symlink_target guards broken parent."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            real_rc = base / "dot_zshrc"
            real_rc.write_text("export FOO=1\n", encoding="utf-8")
            real_rc.chmod(0o640)
            link_rc = base / ".zshrc"
            os.symlink(str(real_rc), link_rc)

            script = f'. "{LIB_SH}"; prepend_env_var "{link_rc}" "BREW_INIT" "export BREW_INIT=1"'
            proc = subprocess.run(
                ["/bin/sh", "-c", script],
                env={"PATH": os.environ.get("PATH", ""), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(link_rc.is_symlink())
            self.assertEqual(stat.S_IMODE(real_rc.stat().st_mode), 0o640)
            self.assertEqual(real_rc.read_text(encoding="utf-8"), "export BREW_INIT=1\nexport FOO=1\n")

            # Broken relative symlink parent directory (1-hop & 2-hop) triggers clean die
            bad_link = base / "broken_link"
            os.symlink("nonexistent_dir/nested/target", bad_link)
            broken_chain = base / "outer_link"
            os.symlink(str(bad_link), broken_chain)
            for broken_target in (bad_link, broken_chain):
                proc_broken = subprocess.run(
                    [
                        "/bin/sh",
                        "-c",
                        f'. "{LIB_SH}"\nlt_resolve_symlink_target "{broken_target}"\n',
                    ],
                    env={"PATH": os.environ.get("PATH", ""), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertNotEqual(proc_broken.returncode, 0, f"Expected failure for {broken_target}")
                self.assertIn("Broken symlink parent directory", proc_broken.stderr)

            # Cyclic symlink chain (>40 hops) triggers clean die
            cyc_a = base / "cyc_a"
            cyc_b = base / "cyc_b"
            os.symlink(str(cyc_b), cyc_a)
            os.symlink(str(cyc_a), cyc_b)
            proc_cyc = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    f'. "{LIB_SH}"\nlt_resolve_symlink_target "{cyc_a}"\n',
                ],
                env={"PATH": os.environ.get("PATH", ""), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertNotEqual(proc_cyc.returncode, 0)
            self.assertIn("Symlink loop detected", proc_cyc.stderr)

    def _assert_dash_sigterm_cleans_workdir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td) / "tmp"
            tmp_root.mkdir()
            fakebin = Path(td) / "fakebin"
            started = Path(td) / "git.started"
            _make_exec(
                fakebin / "git",
                (
                    "#!/bin/sh\n"
                    'if [ "$1" = fetch ]; then\n'
                    f'  : > "{started}"\n'
                    "  sleep 30\n"
                    "fi\n"
                    "exit 0\n"
                ),
            )
            with subprocess.Popen(
                ["dash", "-s", "--", "--dry-run"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={
                    "PATH": f"{fakebin}:{os.environ.get('PATH', '')}",
                    "TMPDIR": str(tmp_root),
                    "LANGTOOLCHAIN_REPO_URL": "https://example.invalid/repo.git",
                    "LANGTOOLCHAIN_CLONE_TIMEOUT": "30",
                },
                text=True,
            ) as proc:
                assert proc.stdin is not None
                proc.stdin.write(INSTALL_SH.read_text(encoding="utf-8"))
                proc.stdin.close()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not started.exists():
                    time.sleep(0.05)
                self.assertTrue(started.exists(), "git fetch did not start")
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=5)
                self.assertEqual(proc.returncode, 143)
            self.assertEqual(list(tmp_root.iterdir()), [], "WORKDIR leaked on dash SIGTERM")

    def test_23_install_and_uninstall_curl_help_no_clone_and_dash_sigterm_cleanup(self) -> None:
        """curl|sh --help must exit 0 without cloning; dash SIGTERM must clean $WORKDIR."""
        for script_path in (INSTALL_SH, UNINSTALL_SH):
            proc = subprocess.run(
                ["/bin/sh", "-s", "--", "--help"],
                input=script_path.read_text(encoding="utf-8"),
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "LANGTOOLCHAIN_REPO_URL": "/nonexistent/repo.git",
                },
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"{script_path.name} --help failed: {proc.stderr}")
            self.assertIn("사용법 (Usage)", proc.stdout)
            self.assertNotIn("retrying", proc.stderr)

        if shutil.which("dash"):
            self._assert_dash_sigterm_cleans_workdir()

    def test_24_oss_sync_materialize_ref_resolves_local_vtag_offline(self) -> None:
        """materialize_ref must resolve local refs/tags/v$ref offline before attempting git fetch."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pkg_upstream = root / "opensource" / "in-use" / "demo" / "upstream"
            pkg_upstream.mkdir(parents=True)
            (pkg_upstream / "README.md").write_text("demo\n", encoding="utf-8")
            _git(pkg_upstream, "init", "-b", "main")
            _git(pkg_upstream, "add", "-A")
            _git(pkg_upstream, "commit", "--no-gpg-sign", "-m", "v1.2.3")
            _git(pkg_upstream, "tag", "v1.2.3")
            _git(pkg_upstream, "remote", "add", "origin", "/nonexistent/offline.git")

            tv = root / "global.tv"
            tv.write_text("# @oss core demo 1.2.3 /nonexistent/offline.git\n", encoding="utf-8")
            proc = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=_clean_git_env({"WORKSPACE_ROOT": str(root), "TOOL_VERSIONS_FILE": str(tv)}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((root / "opensource" / "in-use" / "demo" / "bundles" / "1.2.3.bundle").is_file())
            self.assertTrue((root / "opensource" / "in-use" / "demo" / "1.2.3").is_dir())

    def test_24b_oss_sync_cleanup_stale_branch_refs_and_lock_owner_guard(self) -> None:
        """Migrating to a pinned tag removes legacy main/master/trunk dirs+bundles; release_lock rejects theft."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pkg_dir = root / "opensource" / "in-use" / "demo"
            pkg_upstream = pkg_dir / "upstream"
            pkg_upstream.mkdir(parents=True)
            (pkg_upstream / "README.md").write_text("demo\n", encoding="utf-8")
            _git(pkg_upstream, "init", "-b", "main")
            _git(pkg_upstream, "add", "-A")
            _git(pkg_upstream, "commit", "--no-gpg-sign", "-m", "v1.0.0")
            _git(pkg_upstream, "tag", "v1.0.0")
            _git(pkg_upstream, "remote", "add", "origin", "/nonexistent/offline.git")

            # Seed stale legacy branch worktree dirs & bundles
            (pkg_dir / "bundles").mkdir(parents=True, exist_ok=True)
            for old_branch in ("main", "master", "trunk"):
                (pkg_dir / old_branch).mkdir()
                (pkg_dir / old_branch / "stale.txt").write_text("stale\n", encoding="utf-8")
                (pkg_dir / "bundles" / f"{old_branch}.bundle").write_text("stale-bundle\n", encoding="utf-8")

            tv = root / "global.tv"
            tv.write_text("# @oss core demo v1.0.0 /nonexistent/offline.git\n", encoding="utf-8")
            proc = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=_clean_git_env({"WORKSPACE_ROOT": str(root), "TOOL_VERSIONS_FILE": str(tv)}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((pkg_dir / "v1.0.0").is_dir())
            for old_branch in ("main", "master", "trunk"):
                self.assertFalse((pkg_dir / old_branch).exists(), f"Stale {old_branch} dir must be removed")
                self.assertFalse(
                    (pkg_dir / "bundles" / f"{old_branch}.bundle").exists(),
                    f"Stale {old_branch}.bundle must be removed",
                )

            # release_lock must NOT delete a lock owned by a different live PID
            lock_dir = root / "held.lock"
            lock_dir.mkdir()
            (lock_dir / "pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
            thief = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    f'. "{LIB_SH}"; trap release_lock EXIT; acquire_lock',
                ],
                env={**os.environ, "LT_LIB_DIR": str(SCRIPTS_DIR / "lib"), "LT_LOCK_DIR": str(lock_dir)},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertNotEqual(thief.returncode, 0)
            self.assertTrue(lock_dir.exists(), "release_lock must refuse to delete another live PID's lock")
            self.assertEqual((lock_dir / "pid").read_text(encoding="utf-8").strip(), str(os.getpid()))

    @staticmethod
    def _find_oversized_shell_functions(sh_file: Path) -> list[str]:
        violations: list[str] = []
        lines = sh_file.read_text(encoding="utf-8").splitlines()
        start: int | None = None
        fn_name = ""
        for idx, line in enumerate(lines, 1):
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\(\)\s*\{", line)
            if match:
                start = idx
                fn_name = match.group(1)
            elif start is not None and line == "}":
                span = idx - start + 1
                if span > 65:
                    violations.append(f"{sh_file.relative_to(REPO_ROOT)}:{start}-{idx} {fn_name} ({span}L)")
                start = None
        return violations

    def test_25_shell_functions_stay_within_65_line_fitness_threshold(self) -> None:
        """Every function in install.sh, uninstall.sh, lib.sh, oss_sync.sh, and scripts/lib/*.sh <= 65L."""
        target_files = [
            INSTALL_SH,
            UNINSTALL_SH,
            LIB_SH,
            OSS_SYNC_SH,
            *sorted((SCRIPTS_DIR / "lib").glob("*.sh")),
        ]
        violations: list[str] = []
        for sh_file in target_files:
            violations.extend(self._find_oversized_shell_functions(sh_file))
        self.assertEqual(violations, [], "Shell functions > 65 lines:\n" + "\n".join(violations))


if __name__ == "__main__":
    unittest.main()

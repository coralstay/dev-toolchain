# ---
# title: test_advanced_quality
# description: dev-toolchain 고급 품질 검증 7종(AST 변이·Stateful·Metamorphic·Differential·Pairwise·Fault-Injection·Concurrency) 및 아키텍처 Fitness Function 스위트
# authors: [coralstay, antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 단위·멱등성 테스트만으로는 약한 단언(생존 변이), 상태 전이 조합 누락, 파서/다중 셸/Python 버전 간 차분,
#   권한·비UTF-8·ENOSPC·SIGPIPE·순환 심링크 장애, 동시 쓰기 Lost Update·TOCTOU 경합, 구조 퇴화를 잡아내기 어렵다.
#   참고 문헌:
#   - Mutation Testing: Papadakis et al. (2019), Jia & Harman (2011), 블라디미르 코리코프(유닛 테스팅 단위 테스트)
#   - Stateful / PBT: Claessen & Hughes (2000 QuickCheck), Hypothesis RuleBasedStateMachine
#   - Metamorphic / Differential / Pairwise: Chen et al. (2018), McKeeman (1998), NIST SP 800-142
#   - Fault-Injection & Concurrency: 마틴 클레프만(DDIA Ch.7), 마이클 니가드(Release It! 2e), 톰 롱(굳코드 배드코드)
#   - Architectural Fitness Functions: 닐 포드(Building Evolutionary Architectures, The Hard Parts), 스티브 맥코넬(Code Complete 2)
#   - CLI/Shell 표준: POSIX.1-2024 Ch.12 Utility Syntax Guidelines, clig.dev, XDG Base Directory Spec v0.8
# [동작] 준비: 순수 Python stdlib 및 격리 임시 디렉터리·응집 내부 스위트 모듈(_advanced_quality_*_suite.py) →
#   실행: 7종 고급 품질 검증(AST 변이·상태기계·변성관계·차분·Pairwise·장애주입·동시성) 및 FF-01..07 피트니스 → 단언: 전 항목 통과
# [확인] python3 -B -m unittest(Py3.14 · /usr/bin/python3 3.9.6), pytest+Hypothesis, arch-fitness.py 통과로 검증한다.
# [한계] 실제 네트워크·시스템 Homebrew/asdf·작업트리 밖 ~/githubs 경로는 변경하지 않고 격리된 임시 디렉터리와 스텁으로 검증한다.
"""Advanced 7-discipline quality test suite and Neal Ford architectural fitness functions."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from runtime import asdf_gateway, detector, errors, execution_verifier, patcher, resolver, tool_versions
from toolchain import audit

from tests._advanced_quality_fitness_suite import (
    TestArchitectureFitnessFunctions,
    TestConcurrencyAndToctou,
)
from tests._advanced_quality_helpers import (
    CLEAN_ENV_SH,
    CONFIGURE_ENV_SH,
    INSTALL_SH,
    LIB_SH,
    OSS_SYNC_SH,
    SCRIPTS_DIR,
    SYSTEM_PYTHON,
    UNINSTALL_SH,
    _clean_git_env,
    _git_run,
    _make_exec,
    _make_runtime_env,
)
from tests._advanced_quality_mutation_suite import TestAstMutationKillRate
from tests._advanced_quality_stateful_suite import (
    TestCombinatorialPairwise,
    TestMetamorphicRelations,
    TestStatefulModelBased,
)

__all__ = [
    "TestArchitectureFitnessFunctions",
    "TestAstMutationKillRate",
    "TestCombinatorialPairwise",
    "TestConcurrencyAndToctou",
    "TestDifferentialOracles",
    "TestFaultInjectionAndChaos",
    "TestMetamorphicRelations",
    "TestStatefulModelBased",
]


class TestDifferentialOracles(unittest.TestCase):
    """Differential Testing across parsers, POSIX shells, git/non-git, and Python 3.9/3.14."""

    def test_dif01_pyproject_tomllib_vs_py39_fallback_parity(self) -> None:
        if sys.version_info < (3, 11):
            self.skipTest("tomllib requires Python 3.11+")
        samples = [
            '[project]\nname = "a"\n[project.scripts]\ncmd = "pkg:main"\n',
            '[project.scripts] # inline section comment\n"my-cli" = "pkg.sub:entry" # trailing\n',
            "[project.'scripts']\n'cli-1' = 'pkg:one#not-a-comment'\n",
            '[project."scripts"]\ncli2 = "pkg:two#hash" # comment\n',
            '[tool.foo]\nbar = "baz"\n[project.scripts]\nalpha = "a:main"\nbeta = "b:main"\n[tool.ruff]\nline-length = 100\n',
            '[project]\nname = "no-scripts"\n',
            '[[tool.arr]]\nx = "y"\n[project.scripts]\nrun = "r:go"\n',
            '[project.scripts]\nesc = "pkg:val\\"quoted\\\\slash"\n',
            '[broken section header\ncli = "pkg:main"\n',
            '[project.scripts]\nnot valid toml line\n',
            '[tool."my.pkg"]\nval = 1\n[project.scripts]\nmycli = "pkg:main"\n',
            '[tool.arr]\nitems = [\n  ["a", "b"],\n  ["c", "d"]\n]\n[project.scripts]\nmycli = "pkg:main"\n',
            '[project]\nscripts = { mycli = "pkg:main" }\n',
            '[project]\ndesc = """\n[not a table]\n"""\n[project.scripts]\nmycli = "pkg:main"\n',
            '[project.scripts]\nmycli = 123\n',
        ]
        with tempfile.TemporaryDirectory() as td:
            for sample_index, body in enumerate(samples):
                sample_path = Path(td) / f"case_{sample_index}.toml"
                sample_path.write_text(body, encoding="utf-8")
                ref = audit.parse_pyproject_scripts(str(sample_path))
                fb = audit.parse_pyproject_scripts_fallback(str(sample_path))
                self.assertEqual(fb, ref, f"Mismatch on sample #{sample_index}: {body!r}")

    def test_dif02_cross_shell_differential_sh_bash_dash_zsh(self) -> None:
        shells: list[list[str]] = [["/bin/sh"]]
        for name, args in (("dash", ["dash"]), ("bash", ["bash", "--posix"]), ("zsh", ["zsh"])):
            if shutil.which(name):
                shells.append(args)
        self.assertGreaterEqual(len(shells), 2)

        with tempfile.TemporaryDirectory() as td:
            tv = Path(td) / "sample.tv"
            tv.write_bytes(b"# scope: local:/tmp/proj\r\npython 3.14.11  # note\r\nnodejs 24.14.1\r\n")
            script = (
                f'found=dirty; v=dirty; line=dirty; . "{LIB_SH}"; '
                f'printf "scope=%s\\n" "$(read_scope "{tv}")"; '
                f'printf "core=%s\\n" "$(version_core "temurin-25.0.2+10.0.LTS")"; '
                f'printf "nth=%s\\n" "$(lt_nth_arg 2 alpha beta gamma)"; '
                f'each_tool "{tv}"'
            )
            outputs: dict[str, str] = {}
            shell_env = {**os.environ, "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")}
            for shell_argv in shells:
                completed = subprocess.run([*shell_argv, "-c", script], env=shell_env, capture_output=True, text=True, check=False)
                self.assertEqual(completed.returncode, 0, f"{shell_argv} failed: {completed.stderr}")
                outputs[" ".join(shell_argv)] = completed.stdout

            baseline = next(iter(outputs.values()))
            for shell_label, out in outputs.items():
                self.assertEqual(out, baseline, f"Shell output diverged for {shell_label}")

            for shell_argv in shells:
                if shell_argv[0] == "zsh":
                    continue
                ver_result = subprocess.run([*shell_argv, str(UNINSTALL_SH), "--version"], capture_output=True, text=True, check=False)
                self.assertEqual(ver_result.returncode, 0)
                self.assertIn("dev-toolchain-uninstall", ver_result.stdout)
                p0_result = subprocess.run(
                    [*shell_argv, str(UNINSTALL_SH)],
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True, check=False,
                )
                self.assertEqual(p0_result.returncode, 2, f"P0 failed under {shell_argv}")

    def test_dif04_git_vs_nongit_non_ascii_paths(self) -> None:
        """Verify EC-09: git core.quotepath=false matches non-git filesystem walk on Korean/space paths."""
        with tempfile.TemporaryDirectory() as td:
            git_repo, plain_repo = Path(td) / "git-repo", Path(td) / "plain-repo"
            for base in (git_repo, plain_repo):
                (base / "한글 폴더" / "sub").mkdir(parents=True)
                (base / "한글 폴더" / "pyproject.toml").write_text("[project]\nname='kr'\n", encoding="utf-8")
                _make_exec(base / "bin" / "한글 명령.sh")
            _git_run(git_repo, "init", "-b", "main")
            _git_run(git_repo, "add", "-A")
            _git_run(git_repo, "commit", "--no-gpg-sign", "-m", "init")

            sig_git = {k: (v.confidence, v.samples) for k, v in detector.detect_runtimes(str(git_repo)).items()}
            sig_plain = {k: (v.confidence, v.samples) for k, v in detector.detect_runtimes(str(plain_repo)).items()}
            self.assertEqual(sig_git, sig_plain)
            self.assertEqual(audit.list_repo_exec_candidates(str(git_repo)), audit.list_repo_exec_candidates(str(plain_repo)))

    def test_d3_python39_vs_active_python_json_parity(self) -> None:
        if os.path.realpath(SYSTEM_PYTHON) == os.path.realpath(sys.executable):
            self.skipTest("Only a single Python interpreter is installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home, manifest = root / "home", root / "dev-tools" / "dev-toolchain" / "workspace"
            home.mkdir()
            manifest.mkdir(parents=True)
            (root / "dev-tools" / "dev-toolchain" / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
            (root / "bin").mkdir()
            app = root / "dev-tools" / "sample"
            app.mkdir(parents=True)
            (app / "pyproject.toml").write_text('[project]\nname="sample"\n[project.scripts] # c\n"sample-cli" = "sample:main"\n', encoding="utf-8")
            (manifest / "repos.tsv").write_text("dev-tools/sample\tgit@example:s.git\tantigravity\n", encoding="utf-8")
            for empty_name in ("links.tsv", "tools.tsv", "tools-ignore.tsv"):
                (manifest / empty_name).write_text("", encoding="utf-8")
            env = {
                **os.environ, "HOME": str(home), "WORKSPACE_ROOT": str(root),
                "WORKSPACE_MANIFEST_DIR": str(manifest), "PYTHONPATH": str(SCRIPTS_DIR),
            }
            for cli_argv in (
                [str(SCRIPTS_DIR / "workspace.py"), "status", "--format", "json"],
                [str(SCRIPTS_DIR / "workspace.py"), "tools", "audit", "--format", "json"],
                ["-m", "runtime", "matrix", "--format", "json"],
                ["-m", "runtime", "check", "--format", "json"],
            ):
                r39 = subprocess.run([SYSTEM_PYTHON, "-B", *cli_argv], env=env, capture_output=True, text=True, check=False)
                r_cur = subprocess.run([sys.executable, "-B", *cli_argv], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r39.returncode, r_cur.returncode, f"rc mismatch on {cli_argv}: {r39.stderr} vs {r_cur.stderr}")
                self.assertEqual(json.loads(r39.stdout), json.loads(r_cur.stdout), f"JSON mismatch on {cli_argv}")


class TestFaultInjectionAndChaos(unittest.TestCase):  # ---- 1
    """Fault-Injection & Signal Chaos covering P0, EC-02/04/07/08/11/15/23/28/32, FI-01."""

    def test_ec02_atomic_write_preserves_mode_and_follows_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for mode in (0o600, 0o755):
                real_target = Path(td) / f"real_{mode:o}.tool-versions"
                real_target.write_text("python 3.12.13\n", encoding="utf-8")
                os.chmod(real_target, mode)
                symlink_path = Path(td) / f"link_{mode:o}.tool-versions"
                os.symlink(str(real_target), symlink_path)
                tool_versions.atomic_write_text(str(symlink_path), "python 3.14.11\n")
                self.assertTrue(symlink_path.is_symlink(), "Symlink must NOT be replaced by regular file")
                self.assertEqual(real_target.read_text(encoding="utf-8"), "python 3.14.11\n")
                self.assertEqual(real_target.stat().st_mode & 0o777, mode)

    def test_ec04_cyclic_and_broken_symlink_entrypoints_exit_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            link_a, link_b, dangling = Path(td) / "a.sh", Path(td) / "b.sh", Path(td) / "dangling.sh"
            os.symlink(str(link_b), link_a)
            os.symlink(str(link_a), link_b)
            os.symlink(str(Path(td) / "missing_target.sh"), dangling)
            env = {"PATH": os.environ.get("PATH", ""), "LANGTOOLCHAIN_REPO_URL": "/nonexistent/repo.git"}
            for script in (INSTALL_SH, UNINSTALL_SH, OSS_SYNC_SH):
                script_src = script.read_text(encoding="utf-8")
                loop_result = subprocess.run(
                    ["/bin/sh", "-c", script_src, str(link_a), "--help"],
                    env=env, capture_output=True, text=True, timeout=5, check=False,
                )
                self.assertEqual(loop_result.returncode, 1, f"{script.name} cyclic link: {loop_result.stderr!r}")
                self.assertIn("symlink loop detected", loop_result.stderr)
                broken_result = subprocess.run(
                    ["/bin/sh", "-c", script_src, str(dangling), "--help"],
                    env=env, capture_output=True, text=True, timeout=5, check=False,
                )
                self.assertEqual(broken_result.returncode, 1, f"{script.name} dangling link: {broken_result.stderr!r}")
                self.assertIn("broken symlink target does not exist", broken_result.stderr)

    def test_ec07_and_ec32_chmod000_chmod555_and_invalid_utf8_no_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "dev-tools" / "dev-toolchain" / "workspace"
            manifest.mkdir(parents=True)
            (root / "dev-tools" / "dev-toolchain" / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
            bad_utf8_repo, ro_repo, good_repo = root / "bad-utf8", root / "readonly-dir", root / "good-repo"
            for repo_dir, name in ((bad_utf8_repo, "bad"), (ro_repo, "ro"), (good_repo, "good")):
                repo_dir.mkdir()
                (repo_dir / "pyproject.toml").write_text(f"[project]\nname='{name}'\n", encoding="utf-8")
            (bad_utf8_repo / ".tool-versions").write_bytes(b"\xff\xfe\x00invalid")
            (ro_repo / ".tool-versions").write_text("python 3.12.13\n", encoding="utf-8")
            (good_repo / ".tool-versions").write_text("python 3.12.13\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text(
                "bad-utf8\tgit@example:b.git\tantigravity\n"
                "readonly-dir\tgit@example:r.git\tantigravity\n"
                "good-repo\tgit@example:g.git\tantigravity\n",
                encoding="utf-8",
            )
            os.chmod(ro_repo, 0o555)
            try:
                env = _make_runtime_env(root, manifest)
                _, reports = detector.inspect_workspace(env)
                bad_state = next(r for r in reports if r.rel_path == "bad-utf8")
                self.assertTrue(any(f.code == "IO_ERROR" for f in bad_state.findings))
                plan_items = patcher.plan_runtime_patches(reports, env, "python", "3.14.11", options=patcher.PatchOptions(actor="antigravity"))
                actions = {i.rel_path: i.action for i in patcher.apply_patch_plan(plan_items, dry_run=False, create_drafts=False)}
                self.assertEqual(actions["bad-utf8"], "error")
                self.assertEqual(actions["good-repo"], "update")
                if os.geteuid() != 0:
                    self.assertEqual(actions["readonly-dir"], "error")
                self.assertEqual(
                    tool_versions.parse_tool_versions_text((good_repo / ".tool-versions").read_text(encoding="utf-8")).runtimes["python"].version,
                    "3.14.11",
                )
            finally:
                os.chmod(ro_repo, 0o755)

            (manifest / "repos.tsv").write_bytes(b"\xff\xfe\x00")
            completed = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "workspace.py"), "status"],
                env={**os.environ, "WORKSPACE_ROOT": str(root), "WORKSPACE_MANIFEST_DIR": str(manifest)},
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertNotIn("Traceback", completed.stderr)

    def test_flt02_enospc_preserves_original_and_cleans_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / ".tool-versions"
            target.write_text("python 3.12.13\n", encoding="utf-8")
            os.chmod(target, 0o644)
            patch_context = mock.patch("os.replace", side_effect=OSError(28, "No space left on device"))
            with patch_context, self.assertRaises(tool_versions.ToolVersionsIOError):
                tool_versions.atomic_write_text(str(target), "python 3.14.11\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "python 3.12.13\n")
            self.assertEqual(list(Path(td).iterdir()), [target])

    def test_ec08_shell_rc_symlink_preserved_across_configure_and_clean(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home, dotfiles = Path(td) / "home", Path(td) / "dotfiles"
            home.mkdir()
            dotfiles.mkdir()
            real_profile = dotfiles / ".zshrc"
            real_profile.write_text("# user dotfiles\nexport EDITOR=vim\n", encoding="utf-8")
            os.chmod(real_profile, 0o644)
            profile_link = home / ".zshrc"
            os.symlink(str(real_profile), profile_link)
            fake_bin = Path(td) / "fake-bin"
            _make_exec(fake_bin / "brew", '#!/bin/sh\necho "/tmp/fake-prefix"\n')
            env = {
                **os.environ, "HOME": str(home), "SHELL": "/bin/zsh",
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                "ASDF_DATA_DIR": str(home / ".asdf"), "DRY_RUN": "false",
            }
            cfg_result = subprocess.run(["/bin/sh", str(CONFIGURE_ENV_SH)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(cfg_result.returncode, 0, cfg_result.stderr)
            self.assertTrue(profile_link.is_symlink())
            self.assertEqual(real_profile.stat().st_mode & 0o777, 0o644)
            clean_result = subprocess.run(["/bin/sh", str(CLEAN_ENV_SH)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(clean_result.returncode, 0, clean_result.stderr)
            self.assertTrue(profile_link.is_symlink())
            self.assertEqual(real_profile.stat().st_mode & 0o777, 0o644)
            self.assertIn("export EDITOR=vim", real_profile.read_text(encoding="utf-8"))

    def test_ec11_and_ec23_oss_sync_worktree_and_fail_closed_tag_and_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src, bare = root / "src-oss", root / "bare.git"
            src.mkdir()
            (src / "README.md").write_text("demo\n", encoding="utf-8")
            _git_run(src, "init", "-b", "main")
            _git_run(src, "add", "-A")
            _git_run(src, "commit", "--no-gpg-sign", "-m", "v1")
            _git_run(src, "tag", "v1.0.0")
            _git_run(root, "clone", "--bare", str(src), str(bare))

            for tv_name, line, msg in (
                ("bad.tool-versions", f"# @oss python fakeoss v9.99.99 {bare}\n", "EC-23: unknown tag must fail-closed"),
                ("trav.tool-versions", f"# @oss python ../escape v1.0.0 {bare}\n", "EC-23: path traversal must fail-closed"),
            ):
                tv_file = root / tv_name
                tv_file.write_text(line, encoding="utf-8")
                failed = subprocess.run(
                    ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                    env=_clean_git_env({"WORKSPACE_ROOT": str(root), "TOOL_VERSIONS_FILE": str(tv_file)}),
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(failed.returncode, 0, msg)
            self.assertFalse((root / "opensource" / "in-use" / "fakeoss" / "v9.99.99").exists())

            good_tv = root / "good.tool-versions"
            good_tv.write_text(f"# @oss python demooss v1.0.0 {bare}\n", encoding="utf-8")
            main_proj, wt_proj = root / "dev-tools" / "main-proj", root / "dev-tools" / "wt-proj"
            main_proj.mkdir(parents=True)
            (main_proj / "README.md").write_text("p\n", encoding="utf-8")
            _git_run(main_proj, "init", "-b", "main")
            _git_run(main_proj, "add", "-A")
            _git_run(main_proj, "commit", "--no-gpg-sign", "-m", "init")
            _git_run(main_proj, "worktree", "add", "-b", "wt-branch", str(wt_proj))
            self.assertTrue((wt_proj / ".git").is_file(), "Worktree must have a .git FILE")
            (wt_proj / ".tool-versions").write_text("# @oss python demooss v1.0.0\n", encoding="utf-8")

            synced = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=_clean_git_env({"WORKSPACE_ROOT": str(root), "TOOL_VERSIONS_FILE": str(good_tv)}),
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(synced.returncode, 0, synced.stderr)
            self.assertTrue((wt_proj / ".opensource" / "demooss").is_symlink())
            exclude_path = Path(_git_run(wt_proj, "rev-parse", "--git-path", "info/exclude").stdout.strip())
            if not exclude_path.is_absolute():
                exclude_path = wt_proj / exclude_path
            self.assertIn(".opensource/", exclude_path.read_text(encoding="utf-8"))

    def test_ec28_asdf_fail_closed_and_pyvenv_non_utf8(self) -> None:
        with mock.patch.object(asdf_gateway, "list_installed_versions_strict", side_effect=errors.AsdfCommandError("timeout")):
            ok, msg = resolver.ensure_runtime_installed("python", "3.14.11")
            self.assertFalse(ok)
            self.assertIn("fail-closed", msg)

        with tempfile.TemporaryDirectory() as td:
            fake_asdf = _make_exec(Path(td) / "asdf", '#!/bin/sh\necho "python ______ No version is set"\n')
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(fake_asdf)}):
                current = asdf_gateway.asdf_current_in_dir(td)
                self.assertIsNotNone(current)
                assert current is not None
                self.assertEqual(current["python"][0], "unset")
                self.assertTrue(current["python"][2])
            repo = Path(td) / "repo"
            (repo / ".venv").mkdir(parents=True)
            (repo / ".venv" / "pyvenv.cfg").write_bytes(b"\xff\xfeversion = 3.12.13\n")
            self.assertIsNone(execution_verifier.read_venv_python_version(str(repo)))

    def test_fi01_sigpipe_clean_exit_zero_stderr(self) -> None:
        """Verify EC-04 / FI-01: immediately closed pipe emits 0 stderr and POSIX exit 141 (no SystemExit 120 bypass)."""
        commands = (
            [sys.executable, "-B", str(SCRIPTS_DIR / "workspace.py"), "--help"],
            [sys.executable, "-B", str(SCRIPTS_DIR / "workspace.py"), "--version"],
            [sys.executable, "-B", "-m", "runtime", "--help"],
            [sys.executable, "-B", "-m", "runtime", "--version"],
            [sys.executable, "-B", "-m", "runtime", "patch", "--help"],
            [SYSTEM_PYTHON, "-B", str(SCRIPTS_DIR / "workspace.py"), "--help"],
            [SYSTEM_PYTHON, "-B", "-m", "runtime", "--help"],
        )
        for argv in commands:
            env = {**os.environ, "PYTHONPATH": str(SCRIPTS_DIR)}
            read_fd, write_fd = os.pipe()
            os.close(read_fd)
            try:
                completed = subprocess.run(argv, env=env, stdout=write_fd, stderr=subprocess.PIPE, timeout=5, check=False)
            finally:
                os.close(write_fd)
            self.assertEqual(completed.returncode, 141, f"Closed-pipe exit {completed.returncode} for {argv}: {completed.stderr!r}")
            self.assertEqual(completed.stderr, b"", f"SIGPIPE leaked stderr for {argv}: {completed.stderr!r}")

    def test_ec15_timeout_reaps_child_and_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            before_entries = set(os.listdir(td))
            start = time.monotonic()
            completed = subprocess.run(
                ["/bin/sh", "-c", f'. "{LIB_SH}"; lt_run_with_timeout 1 sleep 20'],
                env={**os.environ, "TMPDIR": td}, capture_output=True, text=True, timeout=10, check=False,
            )
            self.assertEqual(completed.returncode, 124)
            self.assertLess(time.monotonic() - start, 6.0)
            self.assertEqual(set(os.listdir(td)), before_entries)


if __name__ == "__main__":
    unittest.main()


# ======== 노트 ========
# 1 7종 고급 품질 검증(AST 변이·Stateful·Metamorphic·Differential·Pairwise·Fault-Injection·Concurrency)과
#   아키텍처 피트니스(FF-01..07)를 응집 모듈로 분할해 재노출함으로써 기존 클래스/메서드 경로와 FF-01/03/06 을 모두 만족한다.
#   참고: Building Evolutionary Architectures(Neal Ford 외), DDIA Ch.7(Martin Kleppmann), POSIX.1-2024.

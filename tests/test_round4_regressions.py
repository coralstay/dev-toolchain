# ---
# title: test_round4_regressions
# description: Round 4 변이 감사 결함(코어 커널·런타임·감사·워크스페이스 85%+ 변이 살상률 및 경계/계약) 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 독립 변이 테스트(mut-audit.py)에서 적발된 약한 단언, 항진 테스트, 미검증 분기·경계
#   조건을 실제 공개 API 단위·통합 회귀 테스트로 봉인해 모든 핵심 모듈이 85% 이상의 변이 살상률을
#   유지하도록 보장한다.
#   참고 도서·표준:
#   - Papadakis et al. Mutation Testing Survey (arXiv:1808.05969, https://arxiv.org/abs/1808.05969)
#   - 유닛 테스팅 단위 테스트 (Vladimir Khorikov, Ch.4 회귀 방지·관찰 가능 동작)
#   - 테스트 주도 개발 (Kent Beck, Red-Green-Refactor)
#   - 레거시코드활용전략 (Michael Feathers, Ch.13 Characterization Tests)
#   - ISO/IEC/IEEE 29119-4 (Equivalence Partitioning, Boundary Value Analysis, Decision Tables)
#   - ISTQB CTFL v4.0.1 §4.3.2 Branch Testing
# [동작] 입력: 격리 임시 디렉터리·스텁 실행파일·주입 테스트 더블(AsdfGateway) →
#   처리: 코어 커널(atomic_io·process·paths·tsv·ownership), 런타임, 감사, 워크스페이스 모듈의
#   경계·실패·보안·출력 계약을 직접 검증 → 출력: 순수 stdlib unittest 통과 여부
# [확인] `python3 -B -m unittest tests/test_round4_regressions.py tests/test_round4_runtime_mutations.py
#   tests/test_round4_workspace_audit_mutations.py tests/test_round4_shell_guards.py` 및
#   `mut-audit.py --sandbox shadow --min-score 85 --no-coverage-guided` 전 모듈 통과로 검증한다.
# [한계] 실제 네트워크·시스템 Homebrew/asdf·~/githubs 본경로는 건드리지 않고 격리 샌드박스로 검증한다.
"""Round 4 mutation-killing regression tests for core kernel, runtime, audit, and workspace."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from runtime import (  # noqa: E402
    asdf_gateway,
    compliance_checker,
    draft_handoff,
    execution_verifier,
    inheritance_resolver,
    patch_applier,
    patch_planner,
    signal_detector,
    tool_versions,
    version_spec,
)
from runtime import cli as runtime_cli  # noqa: E402
from runtime import detector as runtime_detector  # noqa: E402
from runtime import errors as runtime_errors  # noqa: E402
from runtime import formatters as runtime_formatters  # noqa: E402
from runtime import models as runtime_models  # noqa: E402
from toolchain.core import atomic_io, ownership, paths, process, tsv  # noqa: E402
from toolchain.core import errors as core_errors  # noqa: E402
from toolchain.workspace import (  # noqa: E402
    bootstrapper,
    capturer,
    linker,
    presenter,
    scanner,
    tool_classifier,
    tool_installer,
)
from toolchain.workspace import cli as workspace_cli  # noqa: E402
from toolchain.workspace import manifests as workspace_manifests  # noqa: E402
from toolchain.workspace import models as workspace_models  # noqa: E402

AsdfCommandError = runtime_errors.AsdfCommandError
AsdfUnavailableError = runtime_errors.AsdfUnavailableError
ToolVersionsIOError = runtime_errors.ToolVersionsIOError
VersionResolveError = runtime_errors.VersionResolveError
ManifestError = core_errors.ManifestError


def _make_exec_script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _git_init_repo(repo_dir: Path, branch: str = "main") -> None:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
    )
    for args in (
        ["git", "-C", str(repo_dir), "init", "-b", branch],
        ["git", "-C", str(repo_dir), "add", "-A"],
        ["git", "-C", str(repo_dir), "commit", "--no-gpg-sign", "-m", "init"],
    ):
        result = subprocess.run(args, env=env, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"git failed: {args} -> {result.stderr}")


@dataclasses.dataclass
class _InMemoryAsdfGateway:
    """Test double implementing runtime.asdf_gateway.AsdfGateway for fast unit tests."""

    binary: str | None = "/fake/asdf"
    installed: dict[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)
    available: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    current: dict[str, asdf_gateway.AsdfCurrentEntry] | None = None
    which_map: dict[str, str] = dataclasses.field(default_factory=dict)
    install_result: tuple[bool, str] = (True, "installed")
    list_error: Exception | None = None
    list_all_error: Exception | None = None
    install_calls: list[tuple[str, str]] = dataclasses.field(default_factory=list)

    def find_binary(self) -> str | None:
        return self.binary

    def list_installed(self, runtime: str) -> tuple[str, ...]:
        if self.list_error is not None:
            raise self.list_error
        return self.installed.get(runtime, ())

    def list_all(self, runtime: str) -> list[str]:
        if self.list_all_error is not None:
            raise self.list_all_error
        return list(self.available.get(runtime, []))

    def install(self, runtime: str, version: str) -> tuple[bool, str]:
        self.install_calls.append((runtime, version))
        return self.install_result

    def current_in_dir(self, cwd: str) -> dict[str, asdf_gateway.AsdfCurrentEntry] | None:
        _ = cwd
        return self.current

    def which_in_dir(self, executable_name: str, cwd: str) -> str | None:
        _ = cwd
        return self.which_map.get(executable_name)


class TestCoreKernelMutationCoverage(unittest.TestCase):
    """Mutation-killing boundary and error tests for atomic_io, process, paths, tsv, ownership."""

    def test_atomic_io_lock_dir_fsync_fd_close_and_modes(self) -> None:
        """Verify lock dir 0700/0600, _fsync_directory fd close (including 0), and mode preservation."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            lock_root = base / "locktmp"
            lock_root.mkdir()
            with mock.patch.object(atomic_io.tempfile, "gettempdir", return_value=str(lock_root)):
                lock_dir = atomic_io._lock_directory()
                self.assertEqual(os.path.basename(lock_dir), f"dev-toolchain-locks-{os.getuid()}")
                self.assertEqual(stat.S_IMODE(os.stat(lock_dir).st_mode), 0o700)
                probe_target = base / "locked.txt"
                lock_key = atomic_io._lock_key_path(str(probe_target))
                self.assertEqual(len(os.path.basename(lock_key)), 32 + len(".lock"))
                with atomic_io.file_lock(str(probe_target)):
                    self.assertTrue(os.path.exists(lock_key))
                    self.assertEqual(stat.S_IMODE(os.stat(lock_key).st_mode), 0o600)

            closed_fds: list[int] = []
            orig_close = os.close

            def spy_close(file_descriptor: int) -> None:
                closed_fds.append(file_descriptor)
                orig_close(file_descriptor)

            with mock.patch.object(atomic_io.os, "close", side_effect=spy_close):
                atomic_io._fsync_directory(str(base))
            self.assertEqual(len(closed_fds), 1)
            self.assertGreaterEqual(closed_fds[0], 0)
            with mock.patch.object(atomic_io.os, "open", return_value=0), mock.patch.object(
                atomic_io.os, "fsync"
            ), mock.patch.object(atomic_io.os, "close") as close_zero_spy:
                atomic_io._fsync_directory(str(base))
            close_zero_spy.assert_called_once_with(0)
            closed_fds.clear()
            with mock.patch.object(atomic_io.os, "close", side_effect=spy_close):
                atomic_io._fsync_directory(str(base / "no-such-dir"))
            self.assertEqual(closed_fds, [])

            for mode in (0o600, 0o755):
                target = base / f"mode_{mode:o}.txt"
                target.write_text("old\n", encoding="utf-8")
                os.chmod(target, mode)
                atomic_io.atomic_write_text(str(target), "new\n", preserve_mode=True)
                self.assertEqual(target.read_text(encoding="utf-8"), "new\n")
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), mode)

            strict_target = base / "strict.txt"
            strict_target.write_text("old\n", encoding="utf-8")
            os.chmod(strict_target, 0o755)
            atomic_io.atomic_write_text(str(strict_target), "secret\n", preserve_mode=False)
            self.assertEqual(stat.S_IMODE(strict_target.stat().st_mode), 0o600)

    def test_atomic_io_fresh_umask_symlinks_and_staging_collisions(self) -> None:
        """Verify fresh file mode, follow_symlink=False, and staging collision retries."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            fresh = base / "nested" / "fresh.txt"
            cur_umask = os.umask(0o022)
            os.umask(cur_umask)
            expected_fresh_mode = 0o644 & ~cur_umask
            atomic_io.atomic_write_text(str(fresh), "fresh\n", preserve_mode=True, use_lock=False)
            self.assertEqual(stat.S_IMODE(fresh.stat().st_mode), expected_fresh_mode)
            self.assertNotEqual(stat.S_IMODE(fresh.stat().st_mode), 0o600)

            real_dest = base / "real_dest.txt"
            real_dest.write_text("keep\n", encoding="utf-8")
            sym = base / "sym.txt"
            os.symlink(str(real_dest), sym)
            with mock.patch.object(atomic_io, "file_lock", side_effect=AssertionError("lock must not run")):
                atomic_io.atomic_write_text(str(sym), "replaced\n", follow_symlink=False, use_lock=False)
            self.assertFalse(sym.is_symlink())
            self.assertEqual(sym.read_text(encoding="utf-8"), "replaced\n")
            self.assertEqual(real_dest.read_text(encoding="utf-8"), "keep\n")

            collide_dir = base / "collide"
            collide_dir.mkdir()
            (collide_dir / ".f.tmp.1111111111111111").write_text("busy", encoding="utf-8")
            tokens = iter(["1111111111111111", "2222222222222222"])
            seen_nbytes: list[int] = []

            def token_spy(nbytes: int) -> str:
                seen_nbytes.append(nbytes)
                return next(tokens)

            with mock.patch.object(atomic_io.secrets, "token_hex", side_effect=token_spy):
                descriptor, staging = atomic_io._open_staging_temp(str(collide_dir), "f", None)
                os.close(descriptor)
                self.assertEqual(os.path.basename(staging), ".f.tmp.2222222222222222")
                self.assertEqual(seen_nbytes, [8, 8])
                os.unlink(staging)

            with mock.patch.object(atomic_io.secrets, "token_hex", return_value="1111111111111111") as exhaust_spy:
                with self.assertRaises(FileExistsError):
                    atomic_io._open_staging_temp(str(collide_dir), "f", None)
                self.assertEqual(exhaust_spy.call_count, 64)

            (collide_dir / ".s.lnk.aaaaaaaaaaaaaaaa").write_text("busy", encoding="utf-8")
            with mock.patch.object(atomic_io.secrets, "token_hex", return_value="aaaaaaaaaaaaaaaa") as sym_spy:
                with self.assertRaises(FileExistsError):
                    atomic_io._create_temp_symlink(str(collide_dir), "s", "/tmp/x")
                self.assertEqual(sym_spy.call_count, 64)
                self.assertEqual(sym_spy.call_args_list[0].args, (8,))

    def test_atomic_io_replace_failure_cleanup_and_safe_unlink(self) -> None:
        """Verify staging file/symlink cleanup on os.replace failure and _safe_unlink error handling."""
        with tempfile.TemporaryDirectory() as temp_dir:
            err_dir = Path(temp_dir) / "errdir"
            err_dir.mkdir()
            seen_replace_src: list[str] = []

            def boom_replace(src: str, dst: str) -> None:
                del dst
                seen_replace_src.append(os.path.basename(src))
                raise OSError("boom")

            with mock.patch.object(atomic_io.os, "replace", side_effect=boom_replace):
                with self.assertRaises(OSError):
                    atomic_io.atomic_write_text(str(err_dir / "named.txt"), "data\n")
                with self.assertRaises(OSError):
                    atomic_io.atomic_replace_symlink(str(err_dir / "named.lnk"), "/tmp/x")
            self.assertTrue(seen_replace_src[0].startswith(".named.txt.tmp."))
            self.assertTrue(seen_replace_src[1].startswith(".named.lnk.lnk."))
            self.assertEqual(list(err_dir.iterdir()), [])
            dangling = err_dir / "dangling"
            os.symlink("/nonexistent/target", dangling)
            atomic_io._safe_unlink(str(dangling))
            self.assertFalse(os.path.lexists(dangling))
            with mock.patch.object(atomic_io.os, "unlink", side_effect=OSError("nope")):
                (err_dir / "stuck").write_text("x", encoding="utf-8")
                atomic_io._safe_unlink(str(err_dir / "stuck"))

    def test_process_timeout_bounds_and_process_group_reaping(self) -> None:
        """Verify fractional timeouts and run_bounded/run_captured process-group reaping."""
        self.assertEqual(process._validate_timeout_seconds(0.5), 0.5)
        for bad in (0, 0.0, -0.5, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                process._validate_timeout_seconds(bad)

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TEST_DT_TIMEOUT", None)
            self.assertEqual(process.env_timeout("TEST_DT_TIMEOUT", 0.5), 0.5)
        with mock.patch.dict(os.environ, {"TEST_DT_TIMEOUT": "0.25"}):
            self.assertEqual(process.env_timeout("TEST_DT_TIMEOUT", 5.0), 0.25)
        for bad_raw in ("not-a-num", "0", "-1", "nan", "inf"):
            with mock.patch.dict(os.environ, {"TEST_DT_TIMEOUT": bad_raw}):
                with self.assertRaises(ManifestError):
                    process.env_timeout("TEST_DT_TIMEOUT", 5.0)

        self.assertIsNone(process.run_bounded([sys.executable, "-B", "-c", "pass"], 5.0))
        self.assertEqual(
            process.run_bounded([sys.executable, "-B", "-c", "import sys; sys.exit(7)"], 5.0),
            f"{sys.executable} 종료 코드 7",
        )
        oserr_msg = process.run_bounded(["/nonexistent/binary_probe_dt", "arg1"], 5.0)
        self.assertTrue(str(oserr_msg).startswith("/nonexistent/binary_probe_dt 실행 실패:"))
        self.assertEqual(process.run_bounded(["/bin/sleep", "10"], 0.15), "timeout: 0.15초 안에 끝나지 않아 중단")

        fake_child = mock.MagicMock()
        fake_child.pid = 999999
        fake_child.wait.side_effect = [KeyboardInterrupt(), 0]
        with mock.patch.object(process.subprocess, "Popen", return_value=fake_child):
            with mock.patch.object(process, "_kill_process_group") as kill_spy:
                with self.assertRaises(KeyboardInterrupt):
                    process.run_bounded(["echo", "hi"], 1.0)
                kill_spy.assert_called_once_with(999999)

        cap = process.run_captured([sys.executable, "-B", "-c", "print('한글')"], timeout_seconds=5.0)
        self.assertEqual((cap.returncode, cap.stdout.strip()), (0, "한글"))
        with self.assertRaises(subprocess.TimeoutExpired):
            process.run_captured(["/bin/sleep", "10"], timeout_seconds=0.15)
        fake_cap = mock.MagicMock()
        fake_cap.pid = 888888
        fake_cap.communicate.side_effect = [KeyboardInterrupt(), ("", "")]
        with mock.patch.object(process.subprocess, "Popen", return_value=fake_cap):
            with mock.patch.object(process, "_kill_process_group") as kill_spy:
                with self.assertRaises(KeyboardInterrupt):
                    process.run_captured(["echo", "hi"], timeout_seconds=1.0)
                kill_spy.assert_called_once_with(888888)
        with mock.patch.object(process.os, "killpg", side_effect=ProcessLookupError()):
            process._kill_process_group(123456)

    def test_process_sigpipe_and_system_exit_normalization(self) -> None:
        """Verify run_with_clean_sigpipe, _normalize_system_exit, and _silence_broken_stdout."""
        self.assertEqual(process.run_with_clean_sigpipe(lambda: 0), 0)
        self.assertEqual(process.run_with_clean_sigpipe(lambda: 3), 3)
        self.assertEqual(process.run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit(None))), 0)
        self.assertEqual(process.run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit(0))), 0)
        self.assertEqual(process.run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit(2))), 2)
        self.assertEqual(process.run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(KeyboardInterrupt())), 130)

        stderr_stream = io.StringIO()
        with contextlib.redirect_stderr(stderr_stream):
            exit_str = process.run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(SystemExit("bad-msg")))
        self.assertEqual(exit_str, 1)
        self.assertIn("bad-msg", stderr_stream.getvalue())

        with mock.patch.object(process, "_silence_broken_stdout") as silence_spy:
            exit_pipe = process.run_with_clean_sigpipe(lambda: (_ for _ in ()).throw(BrokenPipeError()))
        self.assertEqual(exit_pipe, 141)
        silence_spy.assert_called_once()

        broken_stdout = mock.MagicMock()
        broken_stdout.flush.side_effect = BrokenPipeError()
        with mock.patch.object(process.sys, "stdout", broken_stdout):
            with mock.patch.object(process, "_silence_broken_stdout") as silence_spy:
                for code, expected in ((1, 1), (2, 2), (-1, -1), (0, 141), (None, 141)):
                    self.assertEqual(process._normalize_system_exit(SystemExit(code)), expected)
                self.assertEqual(silence_spy.call_count, 5)

        with mock.patch.object(process.os, "open", return_value=77), mock.patch.object(
            process.os, "dup2", side_effect=OSError("badfd")
        ), mock.patch.object(process.os, "close") as close_spy:
            fake_out = mock.MagicMock()
            fake_out.fileno.return_value = 1
            with mock.patch.object(process.sys, "stdout", fake_out):
                process._silence_broken_stdout()
        close_spy.assert_called_once_with(77)

    def test_paths_boundaries_and_segments(self) -> None:
        """Verify is_path_within, relative_path_segments, and resolve_xdg_dir boundaries."""
        self.assertFalse(paths.is_path_within("/a/b", ""))
        self.assertFalse(paths.is_path_within("/a/b", None))
        self.assertTrue(paths.is_path_within("/a/b", "/a/b", strict=False))
        self.assertFalse(paths.is_path_within("/a/b", "/a/b", strict=True))
        self.assertTrue(paths.is_path_within("/a/b/c", "/a/b", strict=True))
        self.assertFalse(paths.is_path_within("/a/bc", "/a/b", strict=False))
        self.assertTrue(paths.is_path_within("/tmp/x", "/", strict=True))
        self.assertTrue(paths.is_path_within("/", "/", strict=False))
        self.assertFalse(paths.is_path_within("/", "/", strict=True))
        self.assertEqual(paths.relative_path_segments("/a/b", "/a/b"), [])
        self.assertEqual(paths.relative_path_segments("/x/y", "/a/b"), [])
        self.assertEqual(paths.relative_path_segments("/a/b/c/d", "/a/b"), ["c", "d"])
        self.assertEqual(paths.relative_path_segments("/usr/bin", "/"), ["usr", "bin"])
        with mock.patch.dict(os.environ, {"XDG_TEST_DIR": ""}):
            self.assertEqual(paths.resolve_xdg_dir("XDG_TEST_DIR", "/home/u", ".cache"), "/home/u/.cache")
        with mock.patch.dict(os.environ, {"XDG_TEST_DIR": "rel/path"}):
            self.assertEqual(paths.resolve_xdg_dir("XDG_TEST_DIR", "/home/u", ".cache"), "/home/u/.cache")
        with mock.patch.dict(os.environ, {"XDG_TEST_DIR": "/opt/xdg//cache"}):
            self.assertEqual(paths.resolve_xdg_dir("XDG_TEST_DIR", "/home/u", ".cache"), "/opt/xdg/cache")

    def test_paths_workspace_paths_manifest_roundtrip(self) -> None:
        """Verify WorkspacePaths.from_env, properties, to_manifest/from_manifest, and defaults."""
        default_root = paths.resolve_default_repo_root()
        self.assertTrue(os.path.isfile(os.path.join(default_root, "install.sh")))
        with mock.patch.dict(
            os.environ,
            {
                "WORKSPACE_ROOT": "/ws/root",
                "HOME": "/Users/demo",
                "WORKSPACE_MANIFEST_DIR": "/ws/manifest",
                "TOOL_VERSIONS_FILE": "/ws/global.tv",
                "WORKSPACE_OWNER_PATTERNS": "git@a:,,https://b/",
                "WORKSPACE_TOOLCHAIN_INSTALL": "/ws/install.sh",
            },
        ):
            wp = paths.WorkspacePaths.from_env(repo_root="/ws/repo")
        self.assertEqual(wp.repos_file, "/ws/manifest/repos.tsv")
        self.assertEqual(wp.links_file, "/ws/manifest/links.tsv")
        self.assertEqual(wp.tools_file, "/ws/manifest/tools.tsv")
        self.assertEqual(wp.tools_ignore_file, "/ws/manifest/tools-ignore.tsv")
        self.assertEqual(wp.owner_patterns, ("git@a:", "https://b/"))
        self.assertEqual(wp.scope_root_dir("githubs"), "/ws/root")
        self.assertEqual(wp.scope_root_dir("home"), "/Users/demo")
        self.assertEqual(wp.to_manifest("/Users/demo"), "~")
        self.assertEqual(wp.to_manifest("/Users/demo/githubs/a"), "~/githubs/a")
        self.assertEqual(wp.to_manifest("/Users/demo2/a"), "/Users/demo2/a")
        self.assertEqual(wp.from_manifest("~"), "/Users/demo")
        self.assertEqual(wp.from_manifest("~/githubs/a"), "/Users/demo/githubs/a")
        self.assertEqual(wp.from_manifest("/opt/bin/x"), "/opt/bin/x")

        root_home_wp = dataclasses.replace(wp, home="/")
        self.assertEqual(root_home_wp.to_manifest("/"), "~")
        self.assertEqual(root_home_wp.to_manifest("/etc/hosts"), "/etc/hosts")
        self.assertEqual(root_home_wp.from_manifest("~/etc/hosts"), "/etc/hosts")
        self.assertEqual(root_home_wp.from_manifest("~"), "/")

        clean_env = {
            key: value
            for key, value in os.environ.items()
            if key
            not in (
                "WORKSPACE_ROOT",
                "WORKSPACE_MANIFEST_DIR",
                "TOOL_VERSIONS_FILE",
                "WORKSPACE_OWNER_PATTERNS",
                "WORKSPACE_TOOLCHAIN_INSTALL",
            )
        }
        with mock.patch.dict(os.environ, clean_env, clear=True):
            wp_def = paths.WorkspacePaths.from_env()
        self.assertEqual(wp_def.repo_root, default_root)
        self.assertEqual(wp_def.owner_patterns, paths.DEFAULT_OWNER_PATTERNS)
        self.assertEqual(wp_def.toolchain_install, os.path.join(default_root, "install.sh"))

    def test_tsv_strict_columns_and_line_numbers(self) -> None:
        """Verify TSV strict column counts, 1-based line numbers, column_spec, and rendering."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            with self.assertRaises(ManifestError) as cm_miss:
                tsv.read_tsv_records(str(base / "missing.tsv"), 2, missing_hint="custom-hint")
            self.assertIn("custom-hint", str(cm_miss.exception))

            bad_utf8 = base / "bad.tsv"
            bad_utf8.write_bytes(b"\xff\xfe\x00")
            with self.assertRaises(ManifestError) as cm_utf8:
                tsv.read_tsv_records(str(bad_utf8), 2)
            self.assertIn("읽을 수 없습니다", str(cm_utf8.exception))

            good = base / "good.tsv"
            good.write_text("# header\n\nalpha\turl1\nbeta\turl2\n", encoding="utf-8")
            records = tsv.read_tsv_records(str(good), 2)
            self.assertEqual(len(records), 2)
            self.assertEqual((records[0].line_number, records[0].cells, records[0].raw_line), (3, ("alpha", "url1"), "alpha\turl1"))
            self.assertEqual(records[1].line_number, 4)

            extra_col = base / "extra.tsv"
            extra_col.write_text("a\tb\tc\n", encoding="utf-8")
            with self.assertRaises(ManifestError) as record_strict_error:
                tsv.read_tsv_records(str(extra_col), 2)
            self.assertIn("2개가 필요합니다", str(record_strict_error.exception))
            with self.assertRaises(ManifestError) as cm_strict:
                tsv.read_tsv_rows(str(extra_col), 2)
            self.assertIn("2개가 필요합니다", str(cm_strict.exception))
            self.assertNotIn("2~", str(cm_strict.exception))

            self.assertEqual(tsv.read_tsv_rows(str(extra_col), 2, optional_columns=1), [("a", "b", "c")])
            too_many = base / "four.tsv"
            too_many.write_text("a\tb\tc\td\n", encoding="utf-8")
            with self.assertRaises(ManifestError) as cm_opt:
                tsv.read_tsv_records(str(too_many), 2, optional_columns=1)
            self.assertIn("2~3개가 필요합니다", str(cm_opt.exception))

            blank_cell = base / "ws.tsv"
            blank_cell.write_text("a\t   \n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                tsv.read_tsv_rows(str(blank_cell), 2)
            self.assertEqual(tsv.render_tsv_manifest(["# h1"], [("b", "2"), ("a", "1")]), "# h1\na\t1\nb\t2\n")

    def test_ownership_manifest_parsing_and_path_resolution(self) -> None:
        """Verify ownership 2/3/4-col validation, symlink, NFC/NFD, cwd-relative, and unknown paths."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            repos_tsv = base / "repos.tsv"
            repos_tsv.write_text(
                "parent\tgit@ex:parent.git\tclaude\n"
                "parent/child\tgit@ex:child.git\tantigravity\n"
                "unowned\tgit@ex:unowned.git\n",
                encoding="utf-8",
            )
            self.assertEqual(
                ownership.load_repo_manifest_rows(str(repos_tsv)),
                [
                    ownership.RepoManifestRow("parent", "git@ex:parent.git", "claude"),
                    ownership.RepoManifestRow("parent/child", "git@ex:child.git", "antigravity"),
                    ownership.RepoManifestRow("unowned", "git@ex:unowned.git", ""),
                ],
            )
            self.assertEqual(ownership.load_repo_owners(str(repos_tsv)), {"parent": "claude", "parent/child": "antigravity"})

            bad_four = base / "bad4.tsv"
            bad_four.write_text("a\tgit@ex:a.git\tclaude\textra\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                ownership.load_repo_rows(str(bad_four))
            bad_owner = base / "bad_owner.tsv"
            bad_owner.write_text("repo-x\tgit@ex:a.git\trogue\n", encoding="utf-8")
            with self.assertRaises(ManifestError) as cm_owner:
                ownership.load_repo_rows(str(bad_owner))
            self.assertIn("repo-x 의 담당 'rogue'", str(cm_owner.exception))

            workspace_root = base / "githubs"
            (workspace_root / "parent" / "child" / "sub").mkdir(parents=True)
            (workspace_root / "parent2").mkdir(parents=True)
            nfc_name = unicodedata.normalize("NFC", "한글저장소")
            nfd_name = unicodedata.normalize("NFD", "한글저장소")
            (workspace_root / nfc_name).mkdir()
            alias = workspace_root / "alias_child"
            os.symlink(str(workspace_root / "parent" / "child"), alias)
            owners_map = {"parent": "claude", "parent/child": "antigravity", nfc_name: "claude-other"}
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, "parent/child/sub"), "antigravity")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, "parent/other"), "claude")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, "parent2"), "unknown")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, "alias_child"), "antigravity")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, nfd_name), "claude-other")
            child_dir = str(workspace_root / "parent" / "child")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, ".", cwd=child_dir), "antigravity")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, "..", cwd=child_dir), "claude")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, "./sub", cwd=child_dir), "antigravity")
            self.assertEqual(ownership.resolve_owner(str(workspace_root), owners_map, child_dir), "antigravity")


class TestRuntimeMutationCoverage(unittest.TestCase):
    """Mutation-killing regression suite covering all 13 runtime modules."""

    def test_tool_versions_parsing_and_mutations(self) -> None:
        """Verify ToolVersionsDoc immutability, OssEntry fields, and comment-preserving set_runtime_version."""
        raw = (
            "\n# header\n"
            "python 3.12.13  # pin\n"
            "orphan_single\n"
            "# @runtime-ignore nodejs, java nodejs # note\n"
            "# @oss python ruff 0.16.5\n"
            "# @oss infra podman v6.1.4 https://example.invalid/podman\n"
            "# @oss incomplete_two\n"
            "uv 0.8.0\n"
        )
        doc = tool_versions.parse_tool_versions_text(raw, path="/tmp/tv")
        self.assertEqual((doc.path, doc.runtimes["python"].version, doc.runtimes["python"].line_no), ("/tmp/tv", "3.12.13", 3))
        self.assertEqual(doc.runtimes["uv"].line_no, 9)
        self.assertNotIn("orphan_single", doc.runtimes)
        self.assertEqual((doc.ignored_runtimes, len(doc.oss_lines), len(doc.oss_entries)), (("nodejs", "java"), 3, 2))
        self.assertEqual(
            (doc.oss_entries[0].domain, doc.oss_entries[0].name, doc.oss_entries[0].ref, doc.oss_entries[0].url, doc.oss_entries[0].raw_line),
            ("python", "ruff", "0.16.5", "", "# @oss python ruff 0.16.5"),
        )
        self.assertEqual(
            (doc.oss_entries[1].domain, doc.oss_entries[1].name, doc.oss_entries[1].ref, doc.oss_entries[1].url, doc.oss_entries[1].raw_line),
            ("infra", "podman", "v6.1.4", "https://example.invalid/podman", "# @oss infra podman v6.1.4 https://example.invalid/podman"),
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            doc.path = "/changed"  # type: ignore[misc]

        for bad_rt, bad_ver in (
            ("", "3.14.11"), ("bad name", "3.14.11"), ("python", ""), ("python", "3.14.11\njava 21"), ("python", "3.14.11 # c")
        ):
            with self.assertRaises(ValueError):
                tool_versions.set_runtime_version("", bad_rt, bad_ver)

        self.assertEqual(tool_versions.set_runtime_version("", "python", "3.14.11"), ("python 3.14.11\n", None))
        dup = "# top\r\n# python 3.0.0\r\n  python\t3.11.0 # old\r\nnodejs 22.0.0\r\npython 3.12.13\r\n"
        upd_dup, old_dup = tool_versions.set_runtime_version(dup, "python", "3.14.11")
        self.assertEqual((old_dup, upd_dup), ("3.12.13", "# top\r\n# python 3.0.0\r\n  python\t3.14.11 # old\r\nnodejs 22.0.0\r\n"))
        self.assertEqual(tool_versions.set_runtime_version("python 3.12.13", "python", "3.14.11"), ("python 3.14.11\n", "3.12.13"))
        self.assertEqual(tool_versions.set_runtime_version("# c\npython 3.14.11", "uv", "0.9.0"), ("# c\npython 3.14.11\nuv 0.9.0\n", None))
        self.assertEqual(tool_versions.set_runtime_version("# h\r\n# @oss p r 1\r\n", "python", "3.14.11"), ("# h\r\npython 3.14.11\r\n# @oss p r 1\r\n", None))
        self.assertEqual(tool_versions.set_runtime_version("# plain", "python", "3.14.11"), ("# plain\npython 3.14.11\n", None))
        diff = tool_versions.build_unified_diff("python 3.12.13\n", "python 3.14.11\n", ".tool-versions")
        self.assertIn("\n-python 3.12.13\n+python 3.14.11\n", diff)

    def test_tool_versions_io_and_version_spec_contract(self) -> None:
        """Verify atomic write lock delegation, IO error wrapping, and CR/LF version_spec parsing."""
        with tempfile.TemporaryDirectory() as temp_dir:
            tv_file = Path(temp_dir) / ".tool-versions"
            tv_file.write_text("python 3.12.13\n", encoding="utf-8")
            os.chmod(tv_file, 0o600)
            with mock.patch.object(
                tool_versions, "core_atomic_write_text", wraps=tool_versions.core_atomic_write_text
            ) as write_spy:
                tool_versions.atomic_write_text(str(tv_file), "python 3.14.11\n")
            write_spy.assert_called_once_with(
                str(tv_file), "python 3.14.11\n", follow_symlink=True, preserve_mode=True, use_lock=True
            )
            self.assertEqual(stat.S_IMODE(tv_file.stat().st_mode), 0o600)
            self.assertEqual(tool_versions.parse_tool_versions_file(str(tv_file)).runtimes["python"].version, "3.14.11")
            with self.assertRaises(ToolVersionsIOError):
                tool_versions.parse_tool_versions_file(str(Path(temp_dir) / "missing.tv"))
            with mock.patch.object(tool_versions, "core_atomic_write_text", side_effect=OSError("disk full")):
                with self.assertRaises(ToolVersionsIOError):
                    tool_versions.atomic_write_text(str(tv_file), "x\n")

        for bad_spec in (
            "3.14.11\n", "\n3.14.11", "3.14.11\r", "\r3.14.11", "3.14.11\njava 21",
            "", "   ", ".x", ".*", "latest:", "latest:  ", "3.14 # bad",
        ):
            with self.assertRaises(VersionResolveError, msg=f"bad_spec={bad_spec!r}"):
                version_spec.parse_version_spec_intent(bad_spec)
        self.assertEqual(version_spec.parse_version_spec_intent("global"), ("global", "global"))
        self.assertEqual(version_spec.parse_version_spec_intent("ssot"), ("global", "ssot"))
        self.assertEqual(version_spec.parse_version_spec_intent("3.14.x"), ("wildcard", "3.14."))
        self.assertEqual(version_spec.parse_version_spec_intent("latest:3.14"), ("wildcard", "3.14."))
        self.assertEqual(version_spec.parse_version_spec_intent("3.14.11"), ("exact", "3.14.11"))
        self.assertEqual(version_spec.select_latest_patch(["3.14.1", "3.14.11", "3.14.12-rc1"], "3.14."), "3.14.11")
        self.assertIsNone(version_spec.select_latest_patch(["3.12.1"], "3.14."))

    def _build_planner_fixture(self, base: Path) -> tuple[inheritance_resolver.RuntimeEnv, Path, Path, Path, Path]:
        home = base / "home"
        root = home / "githubs"
        manifest = base / "manifest"
        dt_repo = root / "dev-tools" / "dev-toolchain"
        app_a = root / "group" / "alpha"
        app_unused = root / "group" / "unused"
        app_inh_ok = root / "group" / "inh-ok"
        app_inh_drift = root / "group" / "inh-drift"
        for directory in (home, manifest, dt_repo, app_a, app_unused, app_inh_ok, app_inh_drift):
            directory.mkdir(parents=True, exist_ok=True)
        global_tv = dt_repo / ".tool-versions"
        global_tv.write_text("python 3.12.13\nuv 0.8.0\n", encoding="utf-8")
        (manifest / "repos.tsv").write_text(
            "dev-tools/dev-toolchain\tgit@ex:dt.git\tantigravity\n"
            "group/alpha\tgit@ex:a.git\tantigravity\n"
            "group/unused\tgit@ex:u.git\tantigravity\n"
            "group/inh-ok\tgit@ex:ok.git\tantigravity\n"
            "group/inh-drift\tgit@ex:dr.git\tantigravity\n"
            "group/missing-dir\tgit@ex:m.git\tantigravity\n",
            encoding="utf-8",
        )
        (app_a / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
        (app_a / ".tool-versions").write_text("python 3.12.13\n", encoding="utf-8")
        (app_inh_ok / "pyproject.toml").write_text("[project]\nname='ok'\n", encoding="utf-8")
        (app_inh_drift / "pyproject.toml").write_text("[project]\nname='dr'\n", encoding="utf-8")
        env = inheritance_resolver.RuntimeEnv(str(dt_repo), str(root), str(home), str(manifest), str(global_tv))
        return env, root, app_a, app_unused, global_tv

    def test_patch_planner_only_filter_force_all_and_allow_inherited(self) -> None:
        """Verify matches_only_filter, allow_inherited, and force_all planning semantics."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            env, root, app_a, app_unused, _ = self._build_planner_fixture(base)
            sym_alpha = root / "alpha-alias"
            os.symlink(str(app_a), sym_alpha)

            rep_a = runtime_models.RepoRuntimeReport("group/alpha", str(app_a), "antigravity", True, None)
            for pattern in ((), ("group/alpha",), ("group/alpha/",), ("alpha",), (str(app_a),), (str(sym_alpha),)):
                self.assertTrue(patch_planner.matches_only_filter(rep_a, pattern))
            self.assertFalse(patch_planner.matches_only_filter(rep_a, ("alph",)))
            self.assertFalse(patch_planner.matches_only_filter(rep_a, ("other/alpha2",)))

            py_sig = {"python": runtime_models.DetectedSignal("python", 1, "manifest", ("pyproject.toml",))}
            rep_inh_ok = runtime_models.RepoRuntimeReport(
                "group/inh-ok", str(root / "group" / "inh-ok"), "antigravity", True, None,
                declared={},
                effective={"python": runtime_models.EffectiveRuntime("python", "3.14.11", "group/.tool-versions", "inherited")},
                detected=py_sig,
            )
            rep_inh_drift = runtime_models.RepoRuntimeReport(
                "group/inh-drift", str(root / "group" / "inh-drift"), "antigravity", True, None,
                declared={},
                effective={"python": runtime_models.EffectiveRuntime("python", "3.12.13", "group/.tool-versions", "inherited")},
                detected=py_sig,
            )
            rep_unused = runtime_models.RepoRuntimeReport("group/unused", str(app_unused), "antigravity", True, None)
            rep_missing = runtime_models.RepoRuntimeReport("group/missing-dir", str(root / "group" / "missing-dir"), "antigravity", False, None)

            inh_plan = patch_planner.plan_multi_runtime_patches(
                [rep_inh_ok, rep_inh_drift, rep_unused, rep_missing],
                env,
                [("python", "3.14.11")],
                runtime_models.PatchOptions(actor="antigravity", allow_inherited=True),
            )
            by_rel = {item.rel_path: item for item in inh_plan}
            self.assertEqual(by_rel["group/inh-ok"].action, "noop")
            self.assertEqual(by_rel["group/inh-drift"].action, "add")
            self.assertEqual(by_rel["group/unused"].action, "skip_unused")
            self.assertEqual(by_rel["group/missing-dir"].action, "skip_missing")

            forced = patch_planner.plan_multi_runtime_patches(
                [rep_unused], env, [("python", "3.14.11")], runtime_models.PatchOptions(actor="antigravity", force_all=True)
            )
            self.assertEqual(forced[0].action, "add")

    def test_patch_planner_update_global_and_error_paths(self) -> None:
        """Verify update_global deduplication, NOOP, SKIP_OWNER, invalid UTF-8 errors, and default owner."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            env, _, app_a, _, global_tv = self._build_planner_fixture(base)
            _, reports = runtime_detector.inspect_workspace(env)
            upd_plan = patch_planner.plan_multi_runtime_patches(
                reports, env, [("python", "3.14.11"), ("uv", "0.9.0")],
                runtime_models.PatchOptions(actor="antigravity", update_global=True),
            )
            global_items = [item for item in upd_plan if item.rel_path == "(global SSOT)"]
            self.assertEqual([item.action for item in global_items], ["update", "update"])
            self.assertIn("python 3.14.11\n", global_items[1].new_content or "")
            self.assertIn("uv 0.9.0\n", global_items[1].new_content or "")
            self.assertFalse(any(item.rel_path == "dev-tools/dev-toolchain" for item in upd_plan))
            alpha_py = [item for item in upd_plan if item.rel_path == "group/alpha" and item.runtime == "python"]
            self.assertEqual([item.action for item in alpha_py], ["update"])

            noop_global = patch_planner.plan_multi_runtime_patches(
                [], env, [("python", "3.12.13")], runtime_models.PatchOptions(actor="antigravity", update_global=True)
            )
            self.assertEqual(noop_global[0].action, "noop")
            skip_global = patch_planner.plan_multi_runtime_patches(
                [], env, [("python", "3.14.11")], runtime_models.PatchOptions(actor="claude", update_global=True)
            )
            self.assertEqual(skip_global[0].action, "skip_owner")

            rep_a = runtime_models.RepoRuntimeReport("group/alpha", str(app_a), "antigravity", True, None)
            (app_a / ".tool-versions").write_bytes(b"\xff\xfe")
            err_repo = patch_planner.plan_multi_runtime_patches(
                [rep_a], env, [("python", "3.14.11")], runtime_models.PatchOptions(actor="antigravity", force_all=True)
            )
            self.assertEqual(err_repo[0].action, "error")

            global_tv.write_bytes(b"\xff\xfe")
            err_global = patch_planner.plan_multi_runtime_patches(
                [], env, [("python", "3.14.11")], runtime_models.PatchOptions(actor="antigravity", update_global=True)
            )
            self.assertEqual(err_global[0].action, "error")
            env_no_manifest = dataclasses.replace(env, manifest_dir=str(base / "no-manifest"))
            self.assertEqual(patch_planner._resolve_global_ssot_owner(env_no_manifest), "unknown")

    def test_draft_handoff_filters_preconditions_and_exit_codes(self) -> None:
        """Verify draft_handoff filters, precondition skips, failure messages, and first-line stdout."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            repo_foreign = base / "foreign"
            repo_no_backlog = base / "no-backlog"
            (repo_foreign / "backlog" / "drafts").mkdir(parents=True)
            repo_no_backlog.mkdir()
            (repo_foreign / "backlog" / "config.yml").write_text("project_name: f\n", encoding="utf-8")
            (repo_foreign / "backlog" / "drafts" / "README.md").write_text(".tool-versions python 3.14.11\n", encoding="utf-8")
            (repo_foreign / "backlog" / "drafts" / "notes.txt").write_text(".tool-versions python 3.14.11\n", encoding="utf-8")
            (repo_foreign / "backlog" / "drafts" / "bad.md").write_bytes(b"\xff\xfe")
            (repo_foreign / "backlog" / "drafts" / "subdir.md").mkdir()
            (repo_foreign / "backlog" / "drafts" / "draft-1.md").write_text(".tool-versions python 3.14.1\n", encoding="utf-8")
            self.assertIsNone(draft_handoff.find_existing_runtime_draft(str(repo_foreign), "python", "3.14.11"))
            self.assertEqual(draft_handoff.find_existing_runtime_draft(str(repo_foreign), "python", "3.14.1"), "draft-1.md")
            self.assertIsNone(draft_handoff.find_existing_runtime_draft(str(repo_no_backlog), "python", "3.14.11"))

            call_log = base / "calls.log"
            stub_ok = _make_exec_script(base / "backlog-ok", f'#!/bin/sh\necho "CALL:$1:$2" >> "{call_log}"\necho "Created draft DRAFT-77"\n')
            stub_fail = _make_exec_script(base / "backlog-fail", '#!/bin/sh\necho "disk denied" >&2\nexit 1\n')
            stub_multi = _make_exec_script(
                base / "backlog-multi",
                f'#!/bin/sh\necho "CALL:$1:$2" >> "{call_log}"\nprintf "Created draft DRAFT-77\\nextra detail line\\n"\n',
            )
            item_no_bl = runtime_models.PatchPlanItem(
                "no-backlog", str(repo_no_backlog), str(repo_no_backlog / ".tool-versions"),
                "claude", "skip_owner", "python", "3.12.13", "3.14.11", "owner",
            )
            self.assertIn("backlog 미사용", draft_handoff.try_create_draft(item_no_bl, "antigravity", str(stub_ok)))
            self.assertFalse(call_log.exists())

            item_foreign = runtime_models.PatchPlanItem(
                "foreign", str(repo_foreign), str(repo_foreign / ".tool-versions"),
                "claude", "skip_owner", "python", "3.12.13", "3.14.11", "owner", new_content="python 3.14.11\n",
            )
            self.assertEqual(draft_handoff._check_draft_preconditions(item_foreign, None), "backlog CLI 미발견 — 초안 생성 생략")
            self.assertEqual(draft_handoff.try_create_draft(item_foreign, "antigravity", None), "backlog CLI 미발견 — 초안 생성 생략")
            self.assertIsNone(draft_handoff.current_git_branch(str(repo_no_backlog)))
            self.assertIn("`3.12.13` -> `3.14.11`", draft_handoff._build_draft_description(item_foreign, "antigravity"))
            self.assertIn("`미지정` -> `3.14.11`", draft_handoff._build_draft_description(dataclasses.replace(item_foreign, old_version=None), "antigravity"))
            fail_status = draft_handoff.try_create_draft(item_foreign, "antigravity", str(stub_fail))
            self.assertTrue(fail_status.startswith("backlog draft create 실패:") and "disk denied" in fail_status)
            self.assertTrue(draft_handoff.try_create_draft(item_foreign, "antigravity", "/nonexistent/backlog_bin").startswith("backlog draft create 실행 오류:"))
            self.assertEqual(draft_handoff.try_create_draft(item_foreign, "antigravity", str(stub_multi)), "초안 생성됨 (Created draft DRAFT-77)")
            self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 1)

    def test_patch_applier_dry_run_drafts_merge_and_fault_isolation(self) -> None:
        """Verify patch_applier dry_run copy, create_drafts gate, locked merge, and OSError isolation."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            repo_owned = base / "owned"
            repo_foreign = base / "foreign"
            repo_owned.mkdir()
            (repo_foreign / "backlog" / "drafts").mkdir(parents=True)
            (repo_foreign / "backlog" / "config.yml").write_text("project_name: f\n", encoding="utf-8")
            call_log = base / "calls.log"
            stub_ok = _make_exec_script(base / "backlog-ok", f'#!/bin/sh\necho "CALL:$1:$2" >> "{call_log}"\necho "Created draft DRAFT-77"\n')

            item_foreign = runtime_models.PatchPlanItem(
                "foreign", str(repo_foreign), str(repo_foreign / ".tool-versions"),
                "claude", "skip_owner", "python", "3.12.13", "3.14.11", "owner", new_content="python 3.14.11\n",
            )
            add_no_content = runtime_models.PatchPlanItem(
                "owned", str(repo_owned), str(repo_owned / ".tool-versions"),
                "antigravity", "add", "python", None, "3.14.11", "add", new_content=None,
            )
            noop_item = runtime_models.PatchPlanItem(
                "foreign", str(repo_foreign), str(repo_foreign / ".tool-versions"),
                "claude", "noop", "python", "3.14.11", "3.14.11", "noop",
            )
            plan = [add_no_content, item_foreign, noop_item]
            dry = patch_applier.apply_patch_plan(plan, dry_run=True, create_drafts=True, backlog_bin=str(stub_ok))
            self.assertEqual(dry, list(plan))
            self.assertIsNot(dry, plan)
            self.assertFalse(call_log.exists())

            result_no_draft = patch_applier.apply_patch_plan(plan, dry_run=False, create_drafts=False, backlog_bin=str(stub_ok))
            self.assertFalse((repo_owned / ".tool-versions").exists())
            self.assertFalse((repo_foreign / ".tool-versions").exists())
            self.assertEqual([item.draft_status for item in result_no_draft], ["", "", ""])
            self.assertFalse(call_log.exists())

            result_with_draft = patch_applier.apply_patch_plan(plan, dry_run=False, create_drafts=True, backlog_bin=str(stub_ok))
            self.assertEqual(result_with_draft[0].draft_status, "")
            self.assertTrue(result_with_draft[1].draft_status.startswith("초안 생성됨 ("))
            self.assertEqual(result_with_draft[2].draft_status, "")
            self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 1)

            tv_owned = repo_owned / ".tool-versions"
            tv_owned.write_text("nodejs 22.0.0\n", encoding="utf-8")
            upd_owned = runtime_models.PatchPlanItem(
                "owned", str(repo_owned), str(tv_owned),
                "antigravity", "update", "python", None, "3.14.11", "add", new_content="python 3.14.11\n",
            )
            applied = patch_applier.apply_patch_plan([upd_owned], dry_run=False)
            self.assertEqual(applied[0].action, "update")
            self.assertEqual(tv_owned.read_text(encoding="utf-8"), "nodejs 22.0.0\npython 3.14.11\n")
            tv_owned.write_bytes(b"\xff\xfe")
            self.assertEqual(patch_applier.apply_patch_plan([upd_owned], dry_run=False)[0].action, "error")

    def test_execution_verifier_pep405_and_gateway_findings(self) -> None:
        """Verify PEP 405 version_info parsing and EXEC_MISMATCH/NOT_INSTALLED/UNSET/VENV findings."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            repo = base / "repo"
            (repo / ".venv").mkdir(parents=True)
            pyvenv_file = repo / ".venv" / "pyvenv.cfg"

            for text, expected in (
                ("home = /usr/bin\nversion_info = 3.14.11\n", "3.14.11"),
                ("home = /usr/bin\nversion_info = 3.14.11.final.0\n", "3.14.11"),
                ("version_info = 3.14\n", None),
                ("version_info = 3.14.beta\n", None),
                ("no_equals_line\nversion = 3.12.13 extra\n", "3.12.13"),
                ("version = \n", None),
            ):
                pyvenv_file.write_text(text, encoding="utf-8")
                self.assertEqual(execution_verifier.read_venv_python_version(str(repo)), expected)
            self.assertIsNone(execution_verifier.read_venv_python_version(str(base / "no-venv")))

            verify_context = execution_verifier.ExecutionVerifyContext(
                effective={
                    "python": runtime_models.EffectiveRuntime("python", "3.14.11", "repo/.tool-versions", "local"),
                    "golang": runtime_models.EffectiveRuntime("golang", "1.26.2", "repo/.tool-versions", "local"),
                    "rust": runtime_models.EffectiveRuntime("rust", "1.94.1", "repo/.tool-versions", "local"),
                    "uv": runtime_models.EffectiveRuntime("uv", "0.9.0", "repo/.tool-versions", "local"),
                },
                declared={"python": "3.14.11", "golang": "1.26.2", "rust": "1.94.1", "uv": "0.9.0"},
                detected={},
                runtimes=("python", "golang", "rust", "uv"),
            )
            fake_gw = _InMemoryAsdfGateway(
                current={
                    "python": asdf_gateway.AsdfCurrentEntry("3.12.13", "/tmp/.tv", True),
                    "golang": asdf_gateway.AsdfCurrentEntry("1.26.2", "/tmp/.tv", False),
                    "rust": asdf_gateway.AsdfCurrentEntry("unset", "No version set", True),
                    "uv": asdf_gateway.AsdfCurrentEntry("0.9.0", "/tmp/.tv", True),
                }
            )
            pyvenv_file.write_text("version = 3.14.11\n", encoding="utf-8")
            findings = execution_verifier.verify_repo_execution_with_gateway(str(repo), verify_context, asdf_gateway=fake_gw)
            by_code = {(finding.code, finding.runtime) for finding in findings}
            self.assertEqual(by_code, {("EXEC_MISMATCH", "python"), ("NOT_INSTALLED", "golang")})

            empty_context = execution_verifier.ExecutionVerifyContext(effective={}, declared={}, detected={}, runtimes=("python",))
            self.assertEqual(execution_verifier.verify_repo_execution_with_gateway(str(repo), empty_context, asdf_gateway=fake_gw), [])
            pyvenv_file.write_text("version = 3.10.0\n", encoding="utf-8")
            venv_only = execution_verifier.verify_repo_execution_with_gateway(
                str(repo), verify_context, asdf_gateway=_InMemoryAsdfGateway(current=None)
            )
            self.assertEqual([(finding.code, finding.runtime) for finding in venv_only], [("VENV_MISMATCH", "python")])

    def test_asdf_gateway_subprocess_adapter_and_missing_binary(self) -> None:
        """Verify SubprocessAsdfGateway list, current, which, list_all, install, and missing binary paths."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            repo = base / "repo"
            repo.mkdir()
            stub_asdf = _make_exec_script(
                base / "asdf",
                (
                    "#!/bin/sh\n"
                    'if [ "$1" = "list" ] && [ "$2" = "all" ] && [ "$3" = "python" ]; then printf "3.14.1\\n3.14.11\\n3.14.12-rc1\\n"; exit 0; fi\n'
                    'if [ "$1" = "list" ] && [ "$2" = "all" ]; then echo "plugin missing" >&2; exit 1; fi\n'
                    'if [ "$1" = "list" ] && [ "$2" = "python" ]; then printf "\\n  *3.14.11\\n  3.12.13\\nNo versions installed\\n"; exit 0; fi\n'
                    'if [ "$1" = "list" ]; then echo "No versions installed"; exit 1; fi\n'
                    'if [ "$1" = "current" ]; then\n'
                    '  printf "Name   Version   Source\\nNo plugins installed\\nsingle\\n"\n'
                    '  printf "python 3.14.11 /tmp/.tool-versions\\nruby 3.4.1 Not installed. Run asdf install\\n"\n'
                    '  printf "golang ______ No version is set\\nuv 0.9.0 /tmp/.tool-versions true\\nrust 1.94.1 /tmp/.tool-versions false\\n"; exit 0\n'
                    "fi\n"
                    'if [ "$1" = "which" ] && [ "$2" = "python3" ]; then echo "/opt/asdf/py3"; exit 0; fi\n'
                    'if [ "$1" = "which" ]; then exit 1; fi\n'
                    'if [ "$1" = "install" ] && [ "$3" = "3.14.11" ]; then exit 0; fi\n'
                    'if [ "$1" = "install" ]; then echo "download fail" >&2; exit 1; fi\n'
                    "exit 1\n"
                ),
            )
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(stub_asdf)}):
                self.assertEqual(asdf_gateway.find_asdf_bin(), str(stub_asdf))
                self.assertEqual(asdf_gateway.list_installed_versions_strict("python"), ("3.14.11", "3.12.13"))
                self.assertEqual(asdf_gateway.list_installed_versions_strict("ruby"), ())
                self.assertEqual(asdf_gateway.list_installed_versions("python"), ("3.14.11", "3.12.13"))
                cur = asdf_gateway.asdf_current_in_dir(str(repo))
                assert cur is not None
                self.assertEqual(cur["python"], asdf_gateway.AsdfCurrentEntry("3.14.11", "/tmp/.tool-versions", True))
                self.assertEqual((cur["ruby"].installed, cur["golang"].version, cur["uv"].installed, cur["rust"].installed), (False, "unset", True, False))
                self.assertEqual(asdf_gateway.asdf_which_in_dir("python3", str(repo)), "/opt/asdf/py3")
                self.assertIsNone(asdf_gateway.asdf_which_in_dir("missing", str(repo)))
                sub_gw = asdf_gateway.SubprocessAsdfGateway()
                self.assertEqual(sub_gw.list_all("python"), ["3.14.1", "3.14.11", "3.14.12-rc1"])
                with self.assertRaises(AsdfCommandError):
                    sub_gw.list_all("unknown")
                self.assertEqual(sub_gw.install("python", "3.14.11"), (True, "asdf install 완료 (python 3.14.11)"))
                fail_ok, fail_msg = sub_gw.install("python", "9.9.9")
                self.assertFalse(fail_ok)
                self.assertIn("download fail", fail_msg)

            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(base / "no-asdf")}):
                self.assertIsNone(asdf_gateway.find_asdf_bin())
                self.assertIsNone(asdf_gateway.list_installed_versions("python"))
                self.assertIsNone(asdf_gateway.asdf_current_in_dir(str(repo)))
                self.assertIsNone(asdf_gateway.asdf_which_in_dir("python3", str(repo)))
                self.assertEqual(asdf_gateway.list_all_installed(("python",), require_asdf=False), {})
                with self.assertRaises(AsdfUnavailableError):
                    asdf_gateway.list_all_installed(("python",), require_asdf=True)

    def test_asdf_gateway_ensure_installed_and_resolve_spec(self) -> None:
        """Verify ensure_runtime_installed and resolve_version_spec across ok/lts/missing/error cases."""
        gw_ok = _InMemoryAsdfGateway(installed={"python": ("3.14.11",)})
        ok_ex, msg_ex = asdf_gateway.ensure_runtime_installed("python", "3.14.11", gateway=gw_ok)
        self.assertTrue(ok_ex and "확인됨" in msg_ex)
        self.assertTrue(asdf_gateway.ensure_runtime_installed("nodejs", "lts", gateway=gw_ok)[0])
        ok_miss, msg_miss = asdf_gateway.ensure_runtime_installed("python", "3.15.0", auto_install=False, gateway=gw_ok)
        self.assertFalse(ok_miss)
        self.assertIn("설치되어 있지 않습니다", msg_miss)
        self.assertEqual(gw_ok.install_calls, [])

        gw_unavail = _InMemoryAsdfGateway(list_error=AsdfUnavailableError("no asdf"))
        ok_u0, msg_u0 = asdf_gateway.ensure_runtime_installed("python", "3.14.11", auto_install=False, gateway=gw_unavail)
        self.assertTrue(ok_u0 and "미감지" in msg_u0)
        ok_u1, msg_u1 = asdf_gateway.ensure_runtime_installed("python", "3.14.11", auto_install=True, gateway=gw_unavail)
        self.assertFalse(ok_u1)
        self.assertIn("찾을 수 없습니다", msg_u1)

        gw_err = _InMemoryAsdfGateway(list_error=AsdfCommandError("boom"))
        ok_e, msg_e = asdf_gateway.ensure_runtime_installed("python", "3.14.11", gateway=gw_err)
        self.assertFalse(ok_e)
        self.assertIn("fail-closed", msg_e)

        gw_avail = _InMemoryAsdfGateway(available={"python": ["3.14.1", "3.14.11"]})
        self.assertEqual(asdf_gateway.resolve_version_spec("python", "global", {"python": "3.14.11"}), "3.14.11")
        with self.assertRaises(VersionResolveError):
            asdf_gateway.resolve_version_spec("ruby", "global", {"python": "3.14.11"})
        self.assertEqual(asdf_gateway.resolve_version_spec("python", "3.14.x", {}, gateway=gw_avail), "3.14.11")
        with self.assertRaises(VersionResolveError):
            asdf_gateway.resolve_version_spec("python", "3.99.x", {}, gateway=gw_avail)
        with self.assertRaises(VersionResolveError):
            asdf_gateway.resolve_version_spec("python", "3.14.x", {}, gateway=_InMemoryAsdfGateway(list_all_error=AsdfCommandError("err")))

    def test_inheritance_resolver_home_stop_and_doc_cache(self) -> None:
        """Verify ancestor inheritance, HOME stop, global SSOT exclusion, doc_cache hit, and wrapper."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            (base / ".tool-versions").write_text("rust 1.0.0\n", encoding="utf-8")
            home = base / "home"
            root = home / "githubs"
            manifest = base / "manifest"
            group = root / "grp"
            sub_a, sub_b = group / "repo-a", group / "repo-b"
            for directory in (home, root, manifest, sub_a, sub_b):
                directory.mkdir(parents=True, exist_ok=True)
            global_tv = root / ".tool-versions"
            global_tv.write_text("python 3.14.11\njava 25.0.0\n", encoding="utf-8")
            (home / ".tool-versions").write_text("golang 1.25.0\n", encoding="utf-8")
            (group / ".tool-versions").write_text("python 3.13.5\n", encoding="utf-8")
            (sub_b / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
            env = inheritance_resolver.RuntimeEnv(str(base), str(root), str(home), str(manifest), str(global_tv))
            gdoc = tool_versions.parse_tool_versions_file(str(global_tv))

            doc_cache: dict[str, tool_versions.ToolVersionsDoc | None] = {}
            with mock.patch.object(
                inheritance_resolver, "parse_tool_versions_file", wraps=tool_versions.parse_tool_versions_file
            ) as parse_spy:
                resolved_a = inheritance_resolver.resolve_effective_runtimes_with_errors(
                    str(sub_a), env, gdoc, ("python", "golang", "java", "rust"), doc_cache
                )
                resolved_b = inheritance_resolver.resolve_effective_runtimes_with_errors(
                    str(sub_b), env, gdoc, ("python", "golang", "java", "rust"), doc_cache
                )
            group_tv_calls = [call for call in parse_spy.call_args_list if call.args[0] == str(group / ".tool-versions")]
            self.assertEqual(len(group_tv_calls), 1)
            self.assertEqual((resolved_a.effective["python"].scope, resolved_a.effective["python"].version, resolved_a.effective["python"].source), ("inherited", "3.13.5", "grp/.tool-versions"))
            self.assertEqual((resolved_a.effective["golang"].scope, resolved_a.effective["golang"].source), ("inherited", "~/.tool-versions"))
            self.assertEqual((resolved_a.effective["java"].scope, resolved_a.effective["java"].source), ("global", "global SSOT"))
            self.assertEqual(resolved_a.effective["rust"].scope, "unset")
            self.assertEqual((resolved_b.effective["python"].scope, resolved_b.effective["python"].source), ("local", "grp/repo-b/.tool-versions"))
            declared_w, effective_w, ignored_w = inheritance_resolver.resolve_effective_runtimes(str(sub_a), env, gdoc, ("python",), doc_cache)
            self.assertEqual((declared_w, effective_w["python"].version, ignored_w), ({}, "3.13.5", ()))

    def test_compliance_signal_detector_and_missing_repo_coverage(self) -> None:
        """Verify allow_inherited, git .bak exclusion, requirements-*.txt manifest, and MISSING_REPO."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            home, root, manifest = base / "home", base / "home" / "githubs", base / "manifest"
            sub_a, sub_b = root / "grp" / "repo-a", root / "grp" / "repo-b"
            for directory in (home, root, manifest, sub_a, sub_b):
                directory.mkdir(parents=True, exist_ok=True)
            global_tv = root / ".tool-versions"
            global_tv.write_text("python 3.14.11\njava 25.0.0\n", encoding="utf-8")
            (sub_b / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text(
                "grp/repo-a\tgit@ex:a.git\tantigravity\ngrp/repo-b\tgit@ex:b.git\ngrp/missing-repo\tgit@ex:m.git\tclaude\n",
                encoding="utf-8",
            )
            env = inheritance_resolver.RuntimeEnv(str(base), str(root), str(home), str(manifest), str(global_tv))
            gdoc = tool_versions.parse_tool_versions_file(str(global_tv))

            sig_py = runtime_models.DetectedSignal("python", 1, "manifest", ("pyproject.toml",))
            sig_go = runtime_models.DetectedSignal("golang", 1, "manifest", ("go.mod",))
            self.assertEqual(
                compliance_checker.evaluate_repo_compliance(
                    compliance_checker.ComplianceInput(
                        runtimes=("python", "golang"), global_doc=gdoc, declared={},
                        effective={
                            "python": runtime_models.EffectiveRuntime("python", "3.14.11", "grp/.tv", "inherited"),
                            "golang": runtime_models.EffectiveRuntime("golang", "1.25.0", "~/.tv", "inherited"),
                        },
                        detected={"python": sig_py, "golang": sig_go}, ignored_runtimes=(), allow_inherited=True,
                    )
                ),
                [],
            )
            drift_findings = compliance_checker.evaluate_repo_compliance(
                compliance_checker.ComplianceInput(
                    runtimes=("python",), global_doc=gdoc, declared={},
                    effective={"python": runtime_models.EffectiveRuntime("python", "3.13.5", "grp/.tv", "inherited")},
                    detected={"python": sig_py}, ignored_runtimes=(), allow_inherited=True,
                )
            )
            self.assertEqual([finding.code for finding in drift_findings], ["MISSING_PIN"])

            (sub_a / "old.go.bak").write_text("package main\n", encoding="utf-8")
            (sub_a / "notes.txt").write_text("hello\n", encoding="utf-8")
            (sub_a / "requirements-dev.txt").write_text("ruff\n", encoding="utf-8")
            (sub_a / "fixtures").mkdir()
            (sub_a / "fixtures" / "demo.rs").write_text("fn main(){}\n", encoding="utf-8")
            _git_init_repo(sub_a)
            detected_a = signal_detector.detect_runtimes(str(sub_a))
            self.assertNotIn("golang", detected_a)
            self.assertEqual((detected_a["python"].confidence, detected_a["rust"].confidence), ("manifest", "fixture"))

            (sub_b / "notes.txt").write_text("plain text\n", encoding="utf-8")
            (sub_b / "ignored.py.bak").write_text("x = 1\n", encoding="utf-8")
            (sub_b / "backup.bak").mkdir()
            (sub_b / "backup.bak" / "skip.go").write_text("package x\n", encoding="utf-8")
            self.assertEqual(signal_detector.detect_runtimes(str(sub_b)), {})

            _, workspace_reports = runtime_detector.inspect_workspace(env)
            by_rel = {report.rel_path: report for report in workspace_reports}
            self.assertFalse(by_rel["grp/missing-repo"].exists)
            self.assertIsNone(by_rel["grp/missing-repo"].local_tool_versions)
            self.assertEqual([finding.code for finding in by_rel["grp/missing-repo"].findings], ["MISSING_REPO"])
            self.assertIsNone(by_rel["grp/repo-a"].local_tool_versions)
            self.assertEqual((by_rel["grp/repo-b"].local_tool_versions, by_rel["grp/repo-b"].owner), (str(sub_b / ".tool-versions"), "unknown"))

    def test_runtime_cli_pre_apply_guard_and_exit_codes(self) -> None:
        """Verify CLI pre-apply asdf guard, PatchAction.ERROR exit 1, and subcommand exit codes."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            home, root, manifest = base / "home", base / "home" / "githubs", base / "manifest"
            app = root / "app"
            for directory in (home, root, manifest, app):
                directory.mkdir(parents=True, exist_ok=True)
            global_tv = base / "global.tool-versions"
            global_tv.write_text("python 3.14.11\n", encoding="utf-8")
            (app / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
            (app / ".tool-versions").write_text("python 3.12.13\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("app\tgit@ex:a.git\tantigravity\n", encoding="utf-8")
            asdf_missing = _make_exec_script(base / "asdf-miss", "#!/bin/sh\nexit 1\n")
            asdf_ok = _make_exec_script(
                base / "asdf-ok",
                '#!/bin/sh\nif [ "$1" = "list" ] && [ "$2" = "python" ]; then echo "  3.14.11"; exit 0; fi\nexit 1\n',
            )
            base_env = {"HOME": str(home), "WORKSPACE_ROOT": str(root), "WORKSPACE_MANIFEST_DIR": str(manifest), "TOOL_VERSIONS_FILE": str(global_tv)}

            stderr_stream, stdout_stream = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {**base_env, "DEV_TOOLCHAIN_ASDF_BIN": str(asdf_missing)}), \
                    contextlib.redirect_stdout(stdout_stream), contextlib.redirect_stderr(stderr_stream):
                exit_missing = runtime_cli.main(["patch", "python", "3.14.11", "--apply"])
            self.assertEqual(exit_missing, 1)
            self.assertIn("ERROR:", stderr_stream.getvalue())
            self.assertEqual((app / ".tool-versions").read_text(encoding="utf-8"), "python 3.12.13\n")

            with mock.patch.dict(os.environ, {**base_env, "DEV_TOOLCHAIN_ASDF_BIN": str(asdf_ok)}), contextlib.redirect_stdout(io.StringIO()):
                exit_ok = runtime_cli.main(["patch", "python", "3.14.11", "--apply"])
            self.assertEqual(exit_ok, 0)
            self.assertEqual((app / ".tool-versions").read_text(encoding="utf-8"), "python 3.14.11\n")

            (app / ".tool-versions").write_bytes(b"\xff\xfe")
            with mock.patch.dict(os.environ, {**base_env, "DEV_TOOLCHAIN_ASDF_BIN": str(asdf_missing)}), contextlib.redirect_stdout(io.StringIO()):
                exit_error = runtime_cli.main(["patch", "python", "3.14.11", "--apply", "--skip-asdf-check"])
            self.assertEqual(exit_error, 1)
            (app / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")

            for argv, expected_exit in (
                (["inspect", "   "], 2), (["inspect", "nonexistent-repo"], 1),
                (["inspect", "app", "--format", "table"], 0), (["inspect", "app", "--format", "json"], 0),
                (["matrix", "--format", "table"], 0), (["matrix", "--format", "markdown"], 0), (["matrix", "--format", "json"], 0),
                (["check", "--format", "table"], 0), (["check", "--format", "json"], 0),
                (["patch", "--sync-global", "python", "3.14.11"], 2), (["patch", "--sync-global", "--update-global"], 2),
                (["patch", "python"], 2), (["patch", "--sync-global", "ruby"], 1), (["patch", "python", "3.14.11\n"], 2),
            ):
                err_capture = io.StringIO()
                with mock.patch.dict(os.environ, {**base_env, "DEV_TOOLCHAIN_ASDF_BIN": str(asdf_ok)}), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_capture):
                    exit_code = runtime_cli.main(argv)
                self.assertEqual(exit_code, expected_exit, f"argv={argv} exit={exit_code} err={err_capture.getvalue()!r}")

    def test_runtime_formatters_cell_matrix_inspect_check_and_patch(self) -> None:
        """Verify all cell_for_runtime states and table/markdown/json matrix, inspect, check, patch formatters."""
        sig_m = runtime_models.DetectedSignal("python", 2, "manifest", ("pyproject.toml", "a.py"))
        rep_missing = runtime_models.RepoRuntimeReport("r-miss", "/m", "antigravity", False, None)
        rep_drift = runtime_models.RepoRuntimeReport(
            "r-drift", "/d", "claude", True, "/d/.tool-versions",
            declared={"python": "3.12.13"},
            effective={"python": runtime_models.EffectiveRuntime("python", "3.12.13", "r-drift/.tv", "local")},
            detected={"python": sig_m}, ignored_runtimes=("nodejs",),
            findings=(runtime_models.Finding("error", "VERSION_DRIFT", "python", "drift"),),
        )
        rep_cells = runtime_models.RepoRuntimeReport(
            "r-cells", "/c", "antigravity", True, None,
            declared={"java": "25.0.0"},
            effective={
                "java": runtime_models.EffectiveRuntime("java", "25.0.0", "r-cells/.tv", "local"),
                "python": runtime_models.EffectiveRuntime("python", "3.14.11", "parent/.tv", "inherited"),
                "golang": runtime_models.EffectiveRuntime("golang", "1.26.2", "global SSOT", "global"),
                "rust": runtime_models.EffectiveRuntime("rust", "-", "-", "unset"),
            },
            detected={
                "python": sig_m,
                "golang": runtime_models.DetectedSignal("golang", 1, "manifest", ("go.mod",)),
                "rust": runtime_models.DetectedSignal("rust", 1, "manifest", ("Cargo.toml",)),
            },
        )
        self.assertEqual(runtime_formatters.cell_for_runtime(rep_missing, "python"), "MISSING")
        self.assertEqual(runtime_formatters.cell_for_runtime(rep_drift, "python"), "3.12.13!")
        self.assertEqual(runtime_formatters.cell_for_runtime(rep_cells, "java"), "25.0.0")
        self.assertEqual(runtime_formatters.cell_for_runtime(rep_cells, "python"), "^3.14.11")
        self.assertEqual(runtime_formatters.cell_for_runtime(rep_cells, "golang"), "~1.26.2*")
        self.assertEqual(runtime_formatters.cell_for_runtime(rep_cells, "rust"), "*unset")
        self.assertEqual(runtime_formatters.cell_for_runtime(rep_cells, "uv"), "-")

        md = runtime_formatters.format_matrix_output(
            "/g/.tv", {"python": "3.14.11"}, ["python", "java", "golang", "rust", "uv"],
            [rep_missing, rep_drift, rep_cells], "markdown",
        )
        for token in ("| Repository | Owner | python | java | golang | rust | uv | Issues |", "| --- |", "3.12.13!", "^3.14.11", "~1.26.2*", "*unset"):
            self.assertIn(token, md)
        tbl = runtime_formatters.format_matrix_output("/g/.tv", {"python": "3.14.11"}, ["python"], [rep_missing, rep_drift], "table")
        self.assertTrue("Global SSOT (/g/.tv):" in tbl and "MISSING" in tbl)

        insp_tbl = runtime_formatters.format_inspect_output([rep_missing, rep_drift], ["python", "uv"], "table")
        for token in ("Status     : MISSING", "Ignored    : nodejs", "VERSION_DRIFT", "=" * 72):
            self.assertIn(token, insp_tbl)
        insp_empty = runtime_formatters.format_inspect_output([runtime_models.RepoRuntimeReport("r-empty", "/e", "antigravity", True, None)], ["python"], "table")
        self.assertTrue("감지된 asdf 런타임 없음" in insp_empty and "Findings: OK" in insp_empty)

        self.assertIn("OK:", runtime_formatters.format_check_output([], "table"))
        check_ok_json = json.loads(runtime_formatters.format_check_output([], "json"))
        self.assertEqual((check_ok_json["schema_version"], check_ok_json["tool"], check_ok_json["verdict"], check_ok_json["ok"], check_ok_json["count"], check_ok_json["findings"]), (1, "dev-toolchain", "PASS", True, 0, []))
        finding_record = runtime_models.CheckFindingRecord(rep_drift, rep_drift.findings[0])
        self.assertIn("총 1건", runtime_formatters.format_check_output([finding_record], "table"))
        check_bad_json = json.loads(runtime_formatters.format_check_output([finding_record], "json"))
        self.assertEqual((check_bad_json["ok"], check_bad_json["count"]), (False, 1))
        empty_patch = runtime_formatters.format_patch_summary([], dry_run=False, output_format="table", show_diff=False)
        self.assertTrue("[APPLY 완료]" in empty_patch and "변경 대상 저장소가 없습니다." in empty_patch)
        with self.assertRaises(ValueError):
            runtime_formatters.get_report_formatter("xml")


class TestWorkspaceMutationCoverage(unittest.TestCase):
    """Mutation-killing regression suite covering all 10 toolchain.workspace modules."""

    def _make_context(self, base: Path) -> workspace_models.WorkspaceContext:
        home = base / "home"
        root = home / "githubs"
        manifest = base / "manifest"
        prefix = base / "brew"
        for directory in (home, root, manifest, prefix):
            directory.mkdir(parents=True, exist_ok=True)
        env = {
            "HOME": str(home),
            "WORKSPACE_ROOT": str(root),
            "WORKSPACE_MANIFEST_DIR": str(manifest),
            "HOMEBREW_PREFIX": str(prefix),
            "WORKSPACE_OWNER_PATTERNS": f"{base / 'remotes'}/",
            "WORKSPACE_TOOLCHAIN_INSTALL": str(base / "install.sh"),
        }
        with mock.patch.dict(os.environ, env):
            return workspace_models.WorkspaceContext()

    def test_linker_dry_run_and_permission_guards(self) -> None:
        """Kill linker.py dry-run mkdir, DANGLING, OSError, and failure summary guards."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            context = self._make_context(base)
            (Path(context.manifest_dir) / "links.tsv").write_text(
                "githubs\tdeep/newdir/cmd\t../../alpha/cmd.sh\ngithubs\tdang\tmissing-target\n",
                encoding="utf-8",
            )
            os.symlink("missing-target", Path(context.root) / "dang")

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                exit_dry = linker.run_link(context, dry_run=True, force=False)
            self.assertEqual(exit_dry, 0)
            self.assertFalse((Path(context.root) / "deep").exists())
            for token in ("  + mkdir -p ", "  + ln -s ", "DANGLING"):
                self.assertIn(token, out.getvalue())

            locked_dir = Path(context.root) / "locked"
            locked_dir.mkdir()
            (Path(context.manifest_dir) / "links.tsv").write_text("githubs\tlocked/cmd\t../alpha/cmd.sh\n", encoding="utf-8")
            locked_dir.chmod(0o555)
            try:
                out_capture, err_capture = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out_capture), contextlib.redirect_stderr(err_capture):
                    exit_fail = linker.run_link(context, dry_run=False, force=False)
                self.assertEqual(exit_fail, 1)
                self.assertIn("ERROR", err_capture.getvalue())
                self.assertIn("link: 1건을 고치지 못했습니다", out_capture.getvalue())
            finally:
                locked_dir.chmod(0o755)

    def test_bootstrapper_url_cleanup_and_chmod555_guards(self) -> None:
        """Kill bootstrapper.py URL validation, partial cleanup, and read-only root guards."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            context = self._make_context(base)
            for bad_url in ("", "   ", " https://x.invalid/a.git ", "--upload-pack=evil", "https://x.invalid/a\x1fb.git"):
                self.assertIsNotNone(bootstrapper._validate_remote_url(bad_url))
            self.assertIsNone(bootstrapper._validate_remote_url("/tmp/my repo/bare.git"))
            self.assertIn("안전하지 않은", bootstrapper.clone_repository("--upload-pack=x", str(base / "d"), 5.0) or "")

            bootstrapper._cleanup_partial_destination(str(base / "no-such-dest"))
            part_file = base / "part-file"
            part_file.write_text("x", encoding="utf-8")
            bootstrapper._cleanup_partial_destination(str(part_file))
            self.assertFalse(part_file.exists())
            part_link = base / "part-link"
            os.symlink("/nonexistent", part_link)
            bootstrapper._cleanup_partial_destination(str(part_link))
            self.assertFalse(os.path.lexists(part_link))
            part_dir = base / "part-dir"
            (part_dir / "sub").mkdir(parents=True)
            bootstrapper._cleanup_partial_destination(str(part_dir))
            self.assertFalse(part_dir.exists())

            ro_root = base / "ro_root"
            ro_root.mkdir()
            (Path(context.manifest_dir) / "repos.tsv").write_text("grp/locked-repo\tgit@example:l.git\tantigravity\n", encoding="utf-8")
            (Path(context.manifest_dir) / "links.tsv").write_text("", encoding="utf-8")
            context.root = str(ro_root)
            ro_root.chmod(0o555)
            try:
                err_capture = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_capture):
                    exit_boot = bootstrapper.run_bootstrap(context, dry_run=False)
                self.assertEqual(exit_boot, 1)
                self.assertIn("ERROR", err_capture.getvalue())
            finally:
                ro_root.chmod(0o755)

    def test_manifests_validation_and_parsing_guards(self) -> None:
        """Kill workspace/manifests.py validation, parse_check, and duplicate-key guards."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(os.path.realpath(temp_dir))
            context = self._make_context(base)
            (Path(context.manifest_dir) / "repos.tsv").write_text("alpha\tgit@ex:a.git\tclaude\n", encoding="utf-8")
            self.assertEqual(workspace_manifests.load_repo_rows(context), [("alpha", "git@ex:a.git", "claude")])

            (Path(context.manifest_dir) / "links.tsv").write_text(
                "githubs\tbin/rg\t../rg\ngithubs\talias\talpha\nhome\tbin/not-githubs\t~/x\n",
                encoding="utf-8",
            )
            self.assertEqual(workspace_manifests.bin_links(context), {"rg": "../rg"})
            (Path(context.manifest_dir) / "links.tsv").write_text("badscope\ta\tb\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                workspace_manifests.load_links(context)

            self.assertIsNone(workspace_manifests.parse_check("not-a-check"))
            self.assertIsNone(workspace_manifests.parse_check("check: which"))
            self.assertIsNone(workspace_manifests.parse_check("check: unknown foo"))
            self.assertEqual(workspace_manifests.parse_check("check: run a b"), ("run", ["a", "b"]))

            for bad_tool in (
                workspace_models.Tool("   ", "brew", "valid-pkg", "", ""),
                workspace_models.Tool("valid-cmd", "brew", "   ", "", ""),
                workspace_models.Tool("x", "npm", "x", "", ""),
                workspace_models.Tool("p", "prereq", "manual", "bad note", ""),
                workspace_models.Tool("p", "prereq", "cask:   ", "check: cask x", ""),
                workspace_models.Tool("p", "prereq", "apt", "check: which apt", ""),
                workspace_models.Tool("r", "repo", "dev/r", "note: x", ""),
                workspace_models.Tool("r", "repo", "dev/r", "build:   ", ""),
            ):
                with self.assertRaises(ManifestError, msg=repr(bad_tool)):
                    workspace_manifests.validate_tool_row("tools.tsv", 1, bad_tool)

            (Path(context.manifest_dir) / "tools.tsv").write_text("a\tbrew\ta\tnote\textra\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                workspace_manifests.load_tools(context)
            (Path(context.manifest_dir) / "tools.tsv").write_text("a\tbrew\ta\na\tbrew\ta\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                workspace_manifests.load_tools(context)
            (Path(context.manifest_dir) / "tools.tsv").write_text(
                "uv\tprereq\tdev-toolchain\tcheck: which uv\nuv\tbrew\tuv\n", encoding="utf-8"
            )
            self.assertEqual(len(workspace_manifests.load_tools(context)), 2)

    def test_capturer_and_scanner_depth_and_state_guards(self) -> None:
        """Kill workspace/capturer.py note preservation and scanner.py depth/origin guards."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(os.path.realpath(temp_dir))
            context = self._make_context(base)
            real_sys = base / "sys" / "mytool"
            _make_exec_script(real_sys, "#!/bin/sh\necho ok\n")
            bin_dir = Path(context.root) / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            os.symlink(str(real_sys), bin_dir / "keep-note")
            os.symlink(str(real_sys), bin_dir / "reset-note")
            os.symlink("/nonexistent/ghost", bin_dir / "ghost-skip")
            (bin_dir / "README.md").write_text("# readme\n", encoding="utf-8")
            (Path(context.manifest_dir) / "tools.tsv").write_text(
                f"keep-note\tsystem\t{real_sys}\tmanual note kept\nreset-note\tbrew\toldpkg\told note dropped\n",
                encoding="utf-8",
            )
            with contextlib.redirect_stdout(io.StringIO()):
                exit_capture = capturer.run_tools_capture(context, dry_run=False)
            self.assertEqual(exit_capture, 0)
            raw_tools_lines = Path(context.tools_file).read_text(encoding="utf-8").splitlines()
            self.assertTrue(all(line.strip() for line in raw_tools_lines))
            self.assertIn(f"keep-note\tsystem\t{real_sys}\tmanual note kept", raw_tools_lines)
            self.assertIn(f"reset-note\tsystem\t{real_sys}", raw_tools_lines)
            self.assertFalse(any("old note dropped" in line for line in raw_tools_lines))

            remote_url = f"{base / 'remotes'}/demo.git"
            d1, d2, d3 = Path(context.root) / "d1", Path(context.root) / "g1" / "d2", Path(context.root) / "g1" / "g2" / "d3"
            d4, oss2 = Path(context.root) / "g1" / "g2" / "g3" / "d4", Path(context.root) / "opensource" / "top-oss"
            nongit, no_origin = Path(context.root) / "plain-dir", Path(context.root) / "no-origin"
            for directory in (d1, d2, d3, d4, oss2, nongit, no_origin):
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "f").write_text("x\n", encoding="utf-8")
            for repo_dir in (d1, d2, d3, d4, oss2):
                _git_init_repo(repo_dir)
                subprocess.run(["git", "-C", str(repo_dir), "remote", "add", "origin", remote_url], check=True, capture_output=True)
            _git_init_repo(no_origin)

            self.assertEqual(sorted(scanner.scan_repos(context).keys()), ["d1", "g1/d2", "g1/g2/d3"])
            self.assertEqual(scanner.repo_state(context, "plain-dir", remote_url), workspace_models.StateCheckResult("WRONG-REMOTE", "(git 저장소 아님)"))
            self.assertEqual(scanner.repo_state(context, "no-origin", remote_url), workspace_models.StateCheckResult("WRONG-REMOTE", "(origin 없음)"))
            self.assertEqual(scanner.scandir_sorted(str(base / "no-such-dir")), [])

    def test_tool_classifier_providers_shlex_quote_and_prereqs(self) -> None:
        """Kill workspace/tool_classifier.py provider classification, CWE-78 quoting, and prereq checks."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(os.path.realpath(temp_dir))
            context = self._make_context(base)
            prefix, fakebin = base / "brew", base / "fakebin"
            fakebin.mkdir()
            _make_exec_script(fakebin / "okcmd", "#!/bin/sh\nexit 0\n")
            _make_exec_script(fakebin / "failcmd", "#!/bin/sh\nexit 1\n")
            _make_exec_script(fakebin / "slowcmd", "#!/bin/sh\nexec sleep 10\n")

            with mock.patch.dict(os.environ, {"HOMEBREW_PREFIX": str(prefix), "HOME": str(context.home)}):
                p_cellar = prefix / "Cellar" / "ripgrep" / "15.0" / "bin" / "rg"
                p_cask = prefix / "Caskroom" / "my-cask" / "1.0" / "cli"
                p_uv = Path(context.uv_tool_dir()) / "uv-pkg" / "bin" / "cli"
                p_oss = Path(context.root) / "opensource" / "in-use" / "oss-pkg" / "v1" / "bin" / "cli"
                p_home_misc = Path(context.home) / "random-dir" / "mystery"
                p_sys = base / "opt-sys" / "jq"
                for path in (p_cellar, p_cask, p_uv, p_oss, p_home_misc, p_sys):
                    _make_exec_script(path, "#!/bin/sh\necho ok\n")
                self.assertEqual(tool_classifier.classify_executable_provider(context, os.path.realpath(p_cellar)), workspace_models.ClassifiedTool("brew", "ripgrep", "15.0", ""))
                self.assertEqual(tool_classifier.classify_executable_provider(context, os.path.realpath(p_cask)), workspace_models.ClassifiedTool("cask", "my-cask", "1.0", ""))
                self.assertEqual(tool_classifier.classify_executable_provider(context, os.path.realpath(p_uv)), workspace_models.ClassifiedTool("uv-tool", "uv-pkg", "", ""))
                self.assertEqual(tool_classifier.classify_executable_provider(context, os.path.realpath(p_oss)), workspace_models.ClassifiedTool("oss", "oss-pkg", "", ""))
                self.assertIsNone(tool_classifier.classify_executable_provider(context, os.path.realpath(p_home_misc)))
                self.assertEqual(tool_classifier.classify_executable_provider(context, os.path.realpath(p_sys)), workspace_models.ClassifiedTool("system", os.path.realpath(p_sys), "", ""))

                repo_sp = Path(context.root) / "dev" / "space-repo"
                sub_gradle = repo_sp / "sub dir;id"
                (repo_sp / ".git").mkdir(parents=True)
                sub_gradle.mkdir(parents=True)
                (sub_gradle / "build.gradle").write_text("", encoding="utf-8")
                gradle_bin = _make_exec_script(sub_gradle / "build" / "install" / "app" / "bin" / "app", "#!/bin/sh\necho g\n")
                venv_bin = _make_exec_script(sub_gradle / ".venv" / "bin" / "pycli", "#!/bin/sh\necho p\n")
                self.assertEqual(tool_classifier.build_note(str(gradle_bin), str(repo_sp)), "build: cd 'sub dir;id' && ./gradlew installDist")
                self.assertTrue(tool_classifier.build_note(str(venv_bin), str(repo_sp)).startswith("build: cd 'sub dir;id' && uv venv"))

                os.makedirs(Path(context.root) / "bin", exist_ok=True)
                os.symlink(str(p_home_misc), Path(context.root) / "bin" / "mystery")
                mystery_state = tool_classifier.tool_state(context, workspace_models.Tool("mystery", "system", str(p_home_misc), "", ""))
                self.assertTrue(mystery_state.state == "WRONG-PROVIDER" and "분류 못 함" in mystery_state.detail)
                self.assertFalse(tool_classifier.prereq_ok(context, workspace_models.Tool("x", "prereq", "manual", "bad", "")))
                self.assertFalse(tool_classifier.prereq_ok(context, workspace_models.Tool("x", "prereq", "manual", f"check: run {fakebin / 'okcmd'}", "")))
                probe_ok_dir, probe_fail_dir, probe_slow_dir, probe_empty_dir = (
                    base / "probe-ok", base / "probe-fail", base / "probe-slow", base / "probe-empty",
                )
                for probe_dir in (probe_ok_dir, probe_fail_dir, probe_slow_dir, probe_empty_dir):
                    probe_dir.mkdir()
                _make_exec_script(probe_ok_dir / "xcode-select", "#!/bin/sh\nexit 0\n")
                _make_exec_script(probe_fail_dir / "xcode-select", "#!/bin/sh\nexit 1\n")
                _make_exec_script(probe_slow_dir / "xcode-select", "#!/bin/sh\nexec sleep 10\n")
                xcode_tool = workspace_models.Tool("xcode-clt", "prereq", "manual", "check: run xcode-select -p", "")
                with mock.patch.dict(os.environ, {"PATH": str(probe_ok_dir)}):
                    self.assertTrue(tool_classifier.prereq_ok(context, xcode_tool))
                with mock.patch.dict(os.environ, {"PATH": str(probe_fail_dir)}):
                    self.assertFalse(tool_classifier.prereq_ok(context, xcode_tool))
                with mock.patch.dict(os.environ, {"PATH": str(probe_empty_dir)}):
                    self.assertFalse(tool_classifier.prereq_ok(context, xcode_tool))
                with mock.patch.dict(os.environ, {"PATH": str(probe_slow_dir)}), mock.patch.object(tool_classifier, "PROBE_TIMEOUT", 0.1):
                    self.assertFalse(tool_classifier.prereq_ok(context, xcode_tool))
                self.assertIn("xcode-select", tool_classifier.prereq_guide(workspace_models.Tool("x", "prereq", "manual", "", "")))
                self.assertIn("xcode-select", tool_classifier.prereq_guide(workspace_models.Tool("x", "prereq", "xcode-clt", "", "")))
                self.assertIn("dev-toolchain", tool_classifier.prereq_guide(workspace_models.Tool("x", "prereq", "dev-toolchain", "", "")))
                self.assertIn("brew install --cask foo", tool_classifier.prereq_guide(workspace_models.Tool("x", "prereq", "cask:foo", "", "")))

    def test_tool_installer_missing_prereq_and_missing_brew_guards(self) -> None:
        """Kill workspace/tool_installer.py missing prereq and missing brew binary guards."""
        self.assertFalse(workspace_cli._is_mutating_command("status", "status"))
        self.assertFalse(workspace_cli._is_mutating_command("owner", "status"))
        self.assertFalse(workspace_cli._is_mutating_command("tools", "status"))
        self.assertFalse(workspace_cli._is_mutating_command("tools", "audit"))
        for command, sub in (("link", "status"), ("bootstrap", "status"), ("capture", "status"), ("tools", "install"), ("tools", "capture")):
            self.assertTrue(workspace_cli._is_mutating_command(command, sub))

        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(os.path.realpath(temp_dir))
            context = self._make_context(base)
            prefix, fakebin = base / "brew", base / "fakebin"
            fakebin.mkdir()
            p_cellar = _make_exec_script(prefix / "Cellar" / "ripgrep" / "15.0" / "bin" / "rg", "#!/bin/sh\necho ok\n")
            os.makedirs(Path(context.root) / "bin", exist_ok=True)
            os.symlink(str(p_cellar), Path(context.root) / "bin" / "rg")
            (Path(context.manifest_dir) / "links.tsv").write_text("githubs\tbin/rg\t../rg\n", encoding="utf-8")
            (Path(context.manifest_dir) / "tools.tsv").write_text(
                "git\tprereq\txcode-clt\tcheck: which nonexistent_git_probe\nrg\tbrew\tripgrep\n", encoding="utf-8"
            )
            out_prereq = io.StringIO()
            with mock.patch.dict(os.environ, {"PATH": str(fakebin), "HOMEBREW_PREFIX": str(prefix)}), contextlib.redirect_stdout(out_prereq):
                exit_nonblocking = tool_installer.run_tools_install(context, dry_run=True)
            self.assertEqual(exit_nonblocking, 1)
            self.assertNotIn("할 일 없음", out_prereq.getvalue())
            self.assertIn("MISSING", out_prereq.getvalue())

            (Path(context.manifest_dir) / "tools.tsv").write_text("bat\tbrew\tbat\n", encoding="utf-8")
            (Path(context.manifest_dir) / "links.tsv").write_text("githubs\tbin/bat\t../bat\n", encoding="utf-8")
            out_nobrew = io.StringIO()
            with mock.patch.dict(os.environ, {"PATH": str(fakebin), "HOMEBREW_PREFIX": str(prefix)}), contextlib.redirect_stdout(out_nobrew):
                exit_nobrew = tool_installer.run_tools_install(context, dry_run=True)
            self.assertEqual(exit_nobrew, 1)
            self.assertIn("Homebrew 가 없어", out_nobrew.getvalue())

    def _prepare_presenter_workspace(self, base: Path) -> tuple[workspace_models.WorkspaceContext, Path, dict[str, str]]:
        context = self._make_context(base)
        repo_clean = Path(context.root) / "alpha"
        repo_clean.mkdir(parents=True, exist_ok=True)
        _make_exec_script(repo_clean / "alpha-cli", "#!/bin/sh\necho a\n")
        _git_init_repo(repo_clean)
        remote_a = f"{base / 'remotes'}/alpha.git"
        subprocess.run(["git", "-C", str(repo_clean), "remote", "add", "origin", remote_a], check=True, capture_output=True)
        os.makedirs(Path(context.root) / "bin", exist_ok=True)
        os.symlink("../alpha/alpha-cli", Path(context.root) / "bin" / "alpha-cli")
        (Path(context.manifest_dir) / "repos.tsv").write_text(f"alpha\t{remote_a}\tantigravity\n", encoding="utf-8")
        (Path(context.manifest_dir) / "links.tsv").write_text("githubs\tbin/alpha-cli\t../alpha/alpha-cli\n", encoding="utf-8")
        (Path(context.manifest_dir) / "tools.tsv").write_text("alpha-cli\trepo\talpha\n", encoding="utf-8")
        (Path(context.manifest_dir) / "tools-ignore.tsv").write_text("", encoding="utf-8")
        cli_env = {
            "HOME": str(context.home),
            "WORKSPACE_ROOT": str(context.root),
            "WORKSPACE_MANIFEST_DIR": str(context.manifest_dir),
            "HOMEBREW_PREFIX": str(base / "brew"),
            "WORKSPACE_OWNER_PATTERNS": f"{base / 'remotes'}/",
            "DRY_RUN": "true",
        }
        return context, repo_clean, cli_env

    def test_workspace_cli_and_presenter_clean_and_drifting_outputs(self) -> None:
        """Kill workspace/cli.py and presenter.py JSON/table clean vs drifting output guards."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(os.path.realpath(temp_dir))
            context, repo_clean, cli_env = self._prepare_presenter_workspace(base)

            for argv, expected_exit in ((["status", "--format", "json"], 0), (["tools", "status", "--format", "json"], 0), (["tools", "audit", "--format", "json"], 0)):
                out_clean = io.StringIO()
                with mock.patch.dict(os.environ, cli_env), contextlib.redirect_stdout(out_clean):
                    exit_clean = workspace_cli.main(argv)
                self.assertEqual(exit_clean, expected_exit, out_clean.getvalue())
                self.assertNotIn("dry-run", out_clean.getvalue())
                self.assertTrue(json.loads(out_clean.getvalue())["ok"])

            out_owner = io.StringIO()
            with mock.patch.dict(os.environ, cli_env), contextlib.redirect_stdout(out_owner):
                exit_owner = workspace_cli.main(["owner", "alpha"])
            self.assertEqual((exit_owner, out_owner.getvalue().strip()), (0, "antigravity"))

            for func, expected_text in (
                (presenter.run_status, "정상 2, 어긋남 0 -> 일치"),
                (presenter.run_tools_status, "정상 1, 어긋남 0 -> 일치"),
                (presenter.run_tools_audit, "요약: OK"),
            ):
                table_out = io.StringIO()
                with contextlib.redirect_stdout(table_out):
                    self.assertEqual(func(context, "table"), 0)
                self.assertIn(expected_text, table_out.getvalue())

            _make_exec_script(repo_clean / "unreg-cli", "#!/bin/sh\necho u\n")
            subprocess.run(["git", "-C", str(repo_clean), "add", "unreg-cli"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo_clean), "commit", "--no-gpg-sign", "-m", "add unreg"],
                env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@ex", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@ex"},
                check=True,
                capture_output=True,
            )
            os.unlink(Path(context.root) / "bin" / "alpha-cli")
            os.symlink("../alpha/unreg-cli", Path(context.root) / "bin" / "extra-link")

            for argv, check_key in ((["status", "--format", "json"], "drift_count"), (["tools", "status", "--format", "json"], "drift_count"), (["tools", "audit", "--format", "json"], "findings")):
                out_drift = io.StringIO()
                with mock.patch.dict(os.environ, cli_env), contextlib.redirect_stdout(out_drift):
                    exit_drift = workspace_cli.main(argv)
                self.assertEqual(exit_drift, 1, f"argv={argv} out={out_drift.getvalue()}")
                parsed_drift = json.loads(out_drift.getvalue())
                self.assertTrue(not parsed_drift["ok"] and bool(parsed_drift[check_key]))

            for func, expected_text in ((presenter.run_tools_audit, "어긋남"), (presenter.run_status, "어긋남 있음"), (presenter.run_tools_status, "어긋남 있음")):
                fail_table = io.StringIO()
                with contextlib.redirect_stdout(fail_table):
                    self.assertEqual(func(context, "table"), 1)
                self.assertIn(expected_text, fail_table.getvalue())

            out_mutating = io.StringIO()
            with mock.patch.dict(os.environ, cli_env), contextlib.redirect_stdout(out_mutating):
                exit_mutating = workspace_cli.main(["link", "--dry-run"])
            self.assertEqual(exit_mutating, 0)
            self.assertIn("(dry-run: 아무것도 바꾸지 않습니다)", out_mutating.getvalue())


if __name__ == "__main__":
    unittest.main()

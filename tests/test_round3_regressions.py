# ---
# title: test_round3_regressions
# description: Round 3 결함 11건(DIP 위임·Fail-Closed·flock 경로 정규화·UTF-8 로케일·PEP/Ruff·쉘 중첩/문서화/노트) 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 3 독립 검증에서 보고·실증된 11건의 결함이 향후 리팩터링에서 재발하지 않도록
#   DIP 포트 주입, Fail-Closed 오류 전파, 심링크 상위 디렉터리 잠금 키 일관성, Python 3.9 C 로케일 UTF-8,
#   PEP 257/484/8·명명·팬텀 ID, 쉘 중첩 깊이·Google Shell 문서화·80컬럼·노트 복원 계약을 회귀 테스트로 고정한다.
# [동작] 입력: 격리된 임시 디렉터리·스텁 asdf·심링크 트리·실제 Python/Shell 소스 파일 →
#   처리: 기능·정적·계약 어서션 실행 → 출력: unittest 통과 여부
# [확인] python3 -B -m unittest tests/test_round3_regressions.py 및 pytest 로 검증한다.
# [한계] macOS 시스템 Python(/usr/bin/python3)이 없는 환경에서는 현재 인터프리터로 C 로케일 UTF-8 테스트를 대체 실행한다.
"""Regression test suite locking all 11 verified Round 3 defect fixes."""

from __future__ import annotations

import ast
import contextlib
import io
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from runtime import asdf_gateway, cli, formatters, models  # noqa: E402
from runtime.errors import AsdfCommandError  # noqa: E402
from toolchain.core import atomic_io, paths, process  # noqa: E402


def _write_executable(path: pathlib.Path, content: str) -> pathlib.Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class _FakeAsdfGateway:
    """In-memory test double implementing the AsdfGateway Protocol."""

    def __init__(self, *, installed: list[str] | None = None, install_result: tuple[bool, str] = (True, "ok")) -> None:
        self._installed = tuple(installed or ())
        self._install_result = install_result
        self.install_calls: list[tuple[str, str]] = []
        self.list_calls: list[str] = []

    def find_binary(self) -> str | None:
        return "/fake/asdf"

    def list_installed(self, runtime: str) -> tuple[str, ...]:
        self.list_calls.append(runtime)
        return self._installed

    def list_all(self, runtime: str) -> list[str]:
        _ = runtime
        return list(self._installed)

    def current_in_dir(self, cwd: str) -> dict[str, asdf_gateway.AsdfCurrentEntry] | None:
        _ = cwd
        return {}

    def install(self, runtime: str, version: str) -> tuple[bool, str]:
        self.install_calls.append((runtime, version))
        return self._install_result

    def which_in_dir(self, executable_name: str, cwd: str) -> str | None:
        _ = (executable_name, cwd)
        return None


class TestRound3Regressions(unittest.TestCase):
    """Empirical regression tests for every defect fixed in Round 3."""

    def test_01_asdf_gateway_install_dip_and_direct_adapter_delegation(self) -> None:
        """Defect #1: ensure_runtime_installed delegates to gateway.install, and adapter calls low-level installer."""
        fake_gateway = _FakeAsdfGateway(installed=[], install_result=(True, "fake-installed"))
        with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": "/nonexistent/asdf_probe"}):
            ok, detail = asdf_gateway.ensure_runtime_installed(
                "python",
                "3.14.11",
                auto_install=True,
                gateway=fake_gateway,
            )
        self.assertTrue(ok)
        self.assertEqual(detail, "fake-installed")
        self.assertEqual(fake_gateway.list_calls, ["python"])
        self.assertEqual(fake_gateway.install_calls, [("python", "3.14.11")])

        with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": "/nonexistent/asdf_probe"}):
            adapter = asdf_gateway.SubprocessAsdfGateway()
            adapter_ok, adapter_msg = adapter.install("python", "3.14.11")
        self.assertFalse(adapter_ok)
        self.assertIn("PATH 에서 asdf 실행 파일을 찾을 수 없습니다", adapter_msg)

        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = pathlib.Path(tmpdir) / "asdf.log"
            stub = _write_executable(
                pathlib.Path(tmpdir) / "asdf",
                f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{log_file}'\nexit 0\n",
            )
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(stub)}):
                direct_ok, direct_msg = asdf_gateway.SubprocessAsdfGateway().install("python", "3.14.11")
            self.assertTrue(direct_ok)
            self.assertEqual(direct_msg, "asdf install 완료 (python 3.14.11)")
            self.assertEqual(log_file.read_text(encoding="utf-8").splitlines(), ["install python 3.14.11"])

    def test_02_asdf_current_in_dir_fail_closed_on_nonzero_empty_stdout(self) -> None:
        """Defect #2: non-zero exit with empty stdout raises AsdfCommandError instead of returning None."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            failing_stub = _write_executable(
                tmp / "asdf_fail",
                "#!/bin/sh\nprintf 'asdf: fatal runtime failure\\n' >&2\nexit 1\n",
            )
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(failing_stub)}):
                with self.assertRaises(AsdfCommandError) as ctx:
                    asdf_gateway.asdf_current_in_dir(str(tmp))
            self.assertIn("exit 1", str(ctx.exception))
            self.assertIn("asdf: fatal runtime failure", str(ctx.exception))

            uninstalled_stub = _write_executable(
                tmp / "asdf_uninstalled",
                "#!/bin/sh\nprintf 'python 3.99.0 /tmp/.tool-versions false\\n'\nexit 1\n",
            )
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(uninstalled_stub)}):
                entries = asdf_gateway.asdf_current_in_dir(str(tmp))
            self.assertIsNotNone(entries)
            assert entries is not None
            self.assertIn("python", entries)
            self.assertFalse(entries["python"].installed)
            self.assertEqual(entries["python"].version, "3.99.0")

            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": "/nonexistent/asdf_probe"}):
                self.assertIsNone(asdf_gateway.asdf_current_in_dir(str(tmp)))

            # End-to-end runtime check --verify-exec must Fail-Closed (exit 2) when asdf crashes
            ws = tmp / "ws"
            repo = ws / "dev-tools" / "sample-repo"
            repo.mkdir(parents=True)
            (repo / ".git").mkdir()
            (repo / "pyproject.toml").write_text("[project]\nname = 'sample'\n", encoding="utf-8")
            (repo / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
            manifest_dir = tmp / "manifest"
            manifest_dir.mkdir()
            (manifest_dir / "repos.tsv").write_text(
                "dev-tools/sample-repo\tgit@github.com:coralstay/sample-repo.git\tantigravity\n",
                encoding="utf-8",
            )
            global_tv = tmp / ".tool-versions"
            global_tv.write_text("python 3.14.11\n", encoding="utf-8")
            env_overrides = {
                "WORKSPACE_ROOT": str(ws),
                "WORKSPACE_MANIFEST_DIR": str(manifest_dir),
                "TOOL_VERSIONS_FILE": str(global_tv),
                "DEV_TOOLCHAIN_ASDF_BIN": str(failing_stub),
            }
            stderr_buf = io.StringIO()
            with mock.patch.dict(os.environ, env_overrides), contextlib.redirect_stderr(stderr_buf):
                exit_code = cli.main(["check", "--verify-exec"])
            self.assertEqual(exit_code, 2)
            self.assertIn("asdf: fatal runtime failure", stderr_buf.getvalue())

    def test_03_atomic_io_canonical_lock_key_across_symlinked_ancestors(self) -> None:
        """Defect #3: flock keys match across symlinked ancestor directories while preserving leaf isolation."""
        if os.path.islink("/tmp") and os.path.realpath("/tmp") == "/private/tmp":
            self.assertEqual(
                atomic_io._lock_key_path("/tmp/r3_same_file_probe", follow_symlink=True),
                atomic_io._lock_key_path("/private/tmp/r3_same_file_probe", follow_symlink=True),
            )
            self.assertEqual(
                atomic_io._lock_key_path("/tmp/r3_same_file_probe", follow_symlink=False),
                atomic_io._lock_key_path("/private/tmp/r3_same_file_probe", follow_symlink=False),
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            base = pathlib.Path(tmpdir)
            real_dir = base / "real_parent"
            real_dir.mkdir()
            target_file = real_dir / "data.tsv"
            target_file.write_text("initial\n", encoding="utf-8")

            link_dir = base / "link_parent"
            link_dir.symlink_to(real_dir)
            via_link_dir = link_dir / "data.tsv"

            self.assertTrue(os.path.samefile(target_file, via_link_dir))
            self.assertEqual(
                atomic_io._lock_key_path(str(target_file), follow_symlink=True),
                atomic_io._lock_key_path(str(via_link_dir), follow_symlink=True),
            )
            self.assertEqual(
                atomic_io._lock_key_path(str(target_file), follow_symlink=False),
                atomic_io._lock_key_path(str(via_link_dir), follow_symlink=False),
            )

            # Leaf symlink still separates lock keys when follow_symlink=False (Round 2 test_08 contract)
            leaf_link = base / "leaf_link.tsv"
            leaf_link.symlink_to(target_file)
            self.assertEqual(
                atomic_io._lock_key_path(str(leaf_link), follow_symlink=True),
                atomic_io._lock_key_path(str(target_file), follow_symlink=True),
            )
            self.assertNotEqual(
                atomic_io._lock_key_path(str(leaf_link), follow_symlink=False),
                atomic_io._lock_key_path(str(target_file), follow_symlink=False),
            )

            atomic_io.atomic_write_text(str(via_link_dir), "updated\n", follow_symlink=True)
            self.assertEqual(target_file.read_text(encoding="utf-8"), "updated\n")

    def test_04_process_run_captured_utf8_under_posix_c_locale(self) -> None:
        """Defect #4: run_captured decodes UTF-8 reliably even under Python 3.9 + LC_ALL=C."""
        direct = process.run_captured(["/bin/sh", "-c", "printf '한글.py\\0'"], timeout_seconds=5)
        self.assertEqual(direct.returncode, 0)
        self.assertEqual(direct.stdout, "한글.py\x00")

        python_bin = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
        probe_env = {
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C",
            "PYTHONCOERCECLOCALE": "0",
            "PYTHONUTF8": "0",
            "PYTHONPATH": str(SCRIPTS_DIR),
        }
        probe_code = (
            "from toolchain.core.process import run_captured; "
            "r = run_captured(['/bin/sh', '-c', \"printf '한글.py\\\\0'\"], timeout_seconds=5); "
            "assert r.stdout == '한글.py\\x00', repr(r.stdout)"
        )
        proc = subprocess.run(
            [python_bin, "-B", "-c", probe_code],
            env=probe_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr!r}")

    def _assert_no_bare_generics_in_file(self, py_file: pathlib.Path, tree: ast.AST) -> None:
        bare_generics = ("dict", "list", "set", "tuple")
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if isinstance(node.returns, ast.Name):
                self.assertNotIn(node.returns.id, bare_generics, f"Bare generic return in {py_file}:{node.lineno}")
            for arg in node.args.args + node.args.kwonlyargs:
                if isinstance(arg.annotation, ast.Name):
                    self.assertNotIn(arg.annotation.id, bare_generics, f"Bare generic arg in {py_file}:{node.lineno}:{arg.arg}")

    def _assert_no_abbreviations_in_file(self, py_file: pathlib.Path, forbidden_abbrevs: set[str]) -> None:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for func_node in ast.walk(tree):
            if not isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            self.assertNotIn(
                func_node.name, forbidden_abbrevs, f"Abbrev func {func_node.name} in {py_file}:{func_node.lineno}"
            )
            for node in ast.walk(func_node):
                if isinstance(node, ast.Name):
                    self.assertNotIn(node.id, forbidden_abbrevs, f"Abbrev {node.id} in {py_file}:{node.lineno}")
                elif isinstance(node, ast.arg):
                    self.assertNotIn(node.arg, forbidden_abbrevs, f"Abbrev arg {node.arg} in {py_file}:{node.lineno}")

    def test_05_python_docstrings_typing_naming_phantom_ids_and_ruff(self) -> None:
        """Defects #5-#8: Protocol/class docstrings, parameterized generics, clean names, no phantom IDs, ruff 0."""
        for cls in (asdf_gateway.AsdfGateway, asdf_gateway.SubprocessAsdfGateway, formatters.ReportFormatter):
            for attr_name, member in cls.__dict__.items():
                if not attr_name.startswith("_") and callable(member):
                    self.assertTrue(bool(member.__doc__), f"Missing docstring on {cls.__name__}.{attr_name}")

        for attr_name in (
            "from_env", "repos_file", "links_file", "tools_file",
            "tools_ignore_file", "scope_root_dir", "to_manifest", "from_manifest",
        ):
            member = paths.WorkspacePaths.__dict__[attr_name]
            doc = member.fget.__doc__ if isinstance(member, property) else getattr(member, "__doc__", None)
            if isinstance(member, classmethod):
                doc = member.__func__.__doc__
            self.assertTrue(bool(doc), f"Missing docstring on WorkspacePaths.{attr_name}")

        self.assertEqual(models.RepoRuntimeReport.to_dict.__annotations__["return"], "dict[str, object]")
        self.assertEqual(models.PatchPlanItem.to_dict.__annotations__["return"], "dict[str, object]")

        phantom_re = re.compile(r"\b(?:FLT-0[135]|MUT-0[2345]|EC-2[79]|EC-01)\b")
        forbidden_abbrevs = {
            "rt", "arg_error", "query_abs", "local_tv_path", "tv_path", "tv_file",
            "lock_cm", "rel", "repo_rel", "cfg_file", "preferred_eol", "col_index",
            "effective_str", "detected_str", "unknown_str", "_SUBPROCESS_TIMEOUT_SEC",
            "_token_boundary_re", "main_func",
        }
        for py_file in sorted(SCRIPTS_DIR.rglob("*.py")):
            source = py_file.read_text(encoding="utf-8")
            self.assertIsNone(phantom_re.search(source), f"Phantom test ID found in {py_file}")
            self._assert_no_bare_generics_in_file(py_file, ast.parse(source))

        for slice_dir in (
            SCRIPTS_DIR / "runtime",
            SCRIPTS_DIR / "toolchain" / "core",
            SCRIPTS_DIR / "toolchain" / "workspace",
            SCRIPTS_DIR / "toolchain" / "audit",
        ):
            for py_file in sorted(slice_dir.rglob("*.py")):
                self._assert_no_abbreviations_in_file(py_file, forbidden_abbrevs)

        self.assertTrue((REPO_ROOT / "ruff.toml").is_file())
        ruff_resolved = shutil.which("ruff") or str(REPO_ROOT.parent.parent / "bin" / "ruff")
        ruff_bin = pathlib.Path(ruff_resolved)
        if ruff_bin.is_file():
            result = subprocess.run(
                [str(ruff_bin), "check", "--no-cache", str(SCRIPTS_DIR), str(REPO_ROOT / "tests")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, msg=f"ruff failed:\n{result.stdout}\n{result.stderr}")

    def test_06_oss_sync_populate_upstream_bins_behavior_and_nesting(self) -> None:
        """Defect #9: _populate_upstream_bins preserves all 4 cases with nesting depth <= 3."""
        oss_sync_text = (SCRIPTS_DIR / "oss_sync.sh").read_text(encoding="utf-8")
        match = re.search(r"(_populate_upstream_bins\(\) \{\n.*?\n\})", oss_sync_text, re.DOTALL)
        self.assertIsNotNone(match)
        assert match is not None
        func_src = match.group(1)

        # Verify nesting depth <= 3
        depth = 0
        max_depth = 0
        for line in func_src.splitlines()[1:-1]:
            stripped = line.strip()
            if re.match(r"^(for|while|if|case)\b", stripped):
                depth += 1
                max_depth = max(max_depth, depth)
            if re.match(r"^(done|fi|esac)\b", stripped):
                depth -= 1
        self.assertLessEqual(max_depth, 3, f"Nesting depth {max_depth} exceeds 3")
        self.assertEqual(depth, 0)

        # Execute the real _populate_upstream_bins function via sh
        with tempfile.TemporaryDirectory() as tmpdir:
            base = pathlib.Path(tmpdir)
            pkg_dir = base / "demo-pkg"
            upstream_bin = pkg_dir / "upstream" / "bin"
            upstream_bin.mkdir(parents=True)
            ref_bin = pkg_dir / "v1.0.0" / "bin"
            ref_bin.mkdir(parents=True)

            # 1) Regular file
            reg_src = _write_executable(upstream_bin / "tool-reg", "#!/bin/sh\necho reg\n")
            # 2a) Absolute symlink confined inside upstream (allowed)
            abs_dir = pkg_dir / "upstream" / "opt"
            abs_dir.mkdir(parents=True)
            abs_target = _write_executable(abs_dir / "internal-abs", "#!/bin/sh\necho abs\n")
            (upstream_bin / "tool-abs").symlink_to(abs_target)
            # 2b) Out-of-tree absolute symlink (rejected by Round 5 CWE-59 confinement)
            ext_target = _write_executable(base / "external-abs", "#!/bin/sh\necho ext\n")
            (upstream_bin / "tool-ext-blocked").symlink_to(ext_target)
            # 3) Relative symlink inside upstream
            rel_real_dir = pkg_dir / "upstream" / "libexec"
            rel_real_dir.mkdir(parents=True)
            rel_target = _write_executable(rel_real_dir / "real-rel", "#!/bin/sh\necho rel\n")
            (upstream_bin / "tool-rel").symlink_to("../libexec/real-rel")
            # 4) Pre-existing entry in ref/bin must not be overwritten
            _write_executable(upstream_bin / "tool-keep", "#!/bin/sh\necho new\n")
            existing = _write_executable(ref_bin / "tool-keep", "#!/bin/sh\necho original\n")

            script = (
                f"set -eu\n"
                f". '{SCRIPTS_DIR / 'lib.sh'}'\n"
                f"{func_src}\n"
                f"_populate_upstream_bins '{pkg_dir}' 'v1.0.0'\n"
            )
            res = subprocess.run(["sh", "-c", script], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, msg=f"stderr={res.stderr!r}")

            self.assertTrue((ref_bin / "tool-reg").is_file())
            self.assertFalse((ref_bin / "tool-reg").is_symlink())
            self.assertEqual((ref_bin / "tool-reg").read_text(encoding="utf-8"), reg_src.read_text(encoding="utf-8"))

            self.assertTrue((ref_bin / "tool-abs").is_symlink())
            self.assertEqual(os.path.realpath(ref_bin / "tool-abs"), os.path.realpath(abs_target))
            self.assertFalse((ref_bin / "tool-ext-blocked").exists())
            self.assertFalse((ref_bin / "tool-ext-blocked").is_symlink())

            self.assertTrue((ref_bin / "tool-rel").is_symlink())
            self.assertEqual(os.path.realpath(ref_bin / "tool-rel"), os.path.realpath(rel_target))

            self.assertEqual(existing.read_text(encoding="utf-8"), "#!/bin/sh\necho original\n")

    def _assert_shell_function_docblock(
        self, sh_file: pathlib.Path, lines: list[str], func_line_index: int, func_name: str
    ) -> None:
        doc_end = func_line_index - 1
        while doc_end >= 0 and lines[doc_end].strip().startswith("# shellcheck "):
            doc_end -= 1
        self.assertGreater(doc_end, 4, f"Missing docblock before {func_name} in {sh_file}")
        self.assertEqual(
            lines[doc_end].strip(),
            "#" * 39,
            f"Missing closing ##### docblock before {func_name} in {sh_file}:{func_line_index + 1}",
        )
        block_start = doc_end - 1
        while block_start >= 0 and lines[block_start].strip() != "#" * 39:
            block_start -= 1
        self.assertGreaterEqual(block_start, 0, f"Unclosed docblock for {func_name} in {sh_file}")
        block_text = "\n".join(lines[block_start : doc_end + 1])
        for section in ("Globals:", "Arguments:", "Outputs:", "Returns:"):
            self.assertIn(section, block_text, f"Missing {section} in {sh_file}:{func_name}")

    def _assert_shell_file_style(
        self,
        sh_file: pathlib.Path,
        func_re: re.Pattern[str],
        heredoc_start_re: re.Pattern[str],
    ) -> None:
        lines = sh_file.read_text(encoding="utf-8").splitlines()
        in_heredoc: str | None = None
        for line_index, line in enumerate(lines):
            if in_heredoc is not None:
                if line.strip() == in_heredoc:
                    in_heredoc = None
                continue
            stripped = line.strip()
            if stripped.startswith("#") or not stripped:
                continue
            heredoc_match = heredoc_start_re.search(line)
            if heredoc_match:
                in_heredoc = heredoc_match.group(1)
            if "http://" not in line and "https://" not in line:
                self.assertLessEqual(
                    len(line), 80, f"Line > 80 chars ({len(line)}) in {sh_file}:{line_index + 1}: {line}"
                )
            func_match = func_re.match(line)
            if func_match:
                self._assert_shell_function_docblock(sh_file, lines, line_index, func_match.group(1))

    def test_07_shell_google_docblocks_and_80col_line_length(self) -> None:
        """Defect #10: all shell functions carry Google Shell docblocks and 0 code lines exceed 80 chars."""
        shell_files = [
            REPO_ROOT / "install.sh",
            REPO_ROOT / "uninstall.sh",
            SCRIPTS_DIR / "lib.sh",
            SCRIPTS_DIR / "oss_sync.sh",
            *sorted((SCRIPTS_DIR / "lib").glob("*.sh")),
        ]
        func_re = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\(\)\s*\{")
        heredoc_start_re = re.compile(r"<<-?\s*'?([A-Za-z0-9_]+)'?")
        for sh_file in shell_files:
            self._assert_shell_file_style(sh_file, func_re, heredoc_start_re)

    def test_08_source_header_provenance_notes_and_install_note8(self) -> None:
        """Defects #7 & #11: split modules preserve bottom notes, install.sh Note #8 is accurate, strict lint passes."""
        required_note_files = [
            *sorted((SCRIPTS_DIR / "runtime").glob("*.py")),
            *sorted((SCRIPTS_DIR / "toolchain" / "core").glob("*.py")),
            *sorted((SCRIPTS_DIR / "toolchain" / "workspace").glob("*.py")),
            *sorted((SCRIPTS_DIR / "toolchain" / "audit").glob("*.py")),
            SCRIPTS_DIR / "workspace.py",
            SCRIPTS_DIR / "tools_audit.py",
            *sorted((SCRIPTS_DIR / "lib").glob("*.sh")),
            SCRIPTS_DIR / "oss_sync.sh",
            REPO_ROOT / "install.sh",
            REPO_ROOT / "uninstall.sh",
        ]
        for path in required_note_files:
            text = path.read_text(encoding="utf-8")
            self.assertIn("# ======== 노트 ========", text, f"Missing bottom notes in {path}")
            self.assertIn("---- 1", text, f"Missing '---- 1' marker in {path}")

        install_text = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
        note8_pos = install_text.find("# 8 ")
        self.assertGreater(note8_pos, 0)
        note8_text = install_text[note8_pos:]
        self.assertNotIn("exit $?", note8_text)
        self.assertIn("_lt_main_rc", note8_text)
        self.assertIn("wait", note8_text)

        source_header_bin = shutil.which("source-header") or str(
            REPO_ROOT.parent.parent / "bin" / "source-header"
        )
        if os.path.exists(source_header_bin):
            res = subprocess.run(
                [
                    source_header_bin,
                    "lint",
                    "--strict",
                    str(REPO_ROOT / "install.sh"),
                    str(REPO_ROOT / "uninstall.sh"),
                    str(SCRIPTS_DIR),
                    str(REPO_ROOT / "tests"),
                    str(REPO_ROOT / "spec"),
                    str(REPO_ROOT / "ruff.toml"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"source-header failed:\n{res.stdout}\n{res.stderr}")


if __name__ == "__main__":
    unittest.main()

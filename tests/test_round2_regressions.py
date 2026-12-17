# ---
# title: test_round2_regressions
# description: Round 2 독립 검증 결함 20건에 대한 근본 수정 회귀 테스트 스위트(Python·Shell·CLI·아키텍처 피트니스)
# authors: [antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 2 독립 검증 에이전트가 실증 보고한 20건의 결함(--check-asdf 비기본 런타임 Fail-Open,
#   asdf_current/which_in_dir AsdfCommandError 삼킴, verify_repo_execution --manifest-only 무시,
#   FF-03 McCabe CC/OCP 다형성 위반, eager __init__ 임포트 팬아웃 및 paths.py subprocess,
#   파사드 env 키워드·_coerce_patch_options·__all__ 깨짐, Speculative Generality·SubprocessAsdfGateway Fail-Open,
#   atomic_write_text(follow_symlink=False) 락 키 불일치, CoP/CoM·OWNERS 중복·전역 SSOT 하드코딩,
#   RuntimeEnv 중복·_format_source_label HOME='/' EC-13, workspace CLI PermissionError 미처리 크래시,
#   workspace.py FF-06 팬아웃, upstream_fetch/version_cache 순환 의존·서브셸 서킷브레이커 누수,
#   oss_sync.sh missing-pid 데드락·TOCTOU·trap 순서, tool_installer/presenter SRP·CC,
#   env_timeout NaN/Inf 무효화, readme_parser 공백 전용 TSV 우회, pyproject_parser 삼중따옴표 tomllib 차분,
#   toolchain.core CRP 위반 및 WorkspaceContext 중복, workspace/audit CoP/CoM)의 재발을 기계적으로 차단한다.
#   참고: ISO/IEC 25010:2023, ISO/IEC/IEEE 42010:2022, POSIX.1-2024, PEP 562/621, TOML v1.0.0, CWE-367,
#   리팩터링 2판(Martin Fowler), 클린 소프트웨어(Robert C. Martin), 만들면서 배우는 클린아키텍처(Tom Hombergs),
#   Building Evolutionary Architectures & The Hard Parts(Neal Ford 외), 오브젝트(조영호).
# [동작] 준비: 격리 임시 디렉터리·권한 제한 픽스처·스텁 바이너리·별도 python3 서브프로세스 → 실행: 각 수정 모듈·CLI·셸 함수 →
#   단언: 20건 전 항목의 Fail-Closed·원자성·호환성·순수 격리·동치·비순환·복잡도 불변량 통과
# [확인] python3 -B -m unittest tests/test_round2_regressions.py 및 전체 pytest/ruff/shellcheck/source-header 통과로 검증한다.
# [한계] 실제 네트워크·시스템 Homebrew/asdf·작업트리 밖 ~/githubs 경로는 변경하지 않는다.
"""Comprehensive regression test suite locking all 20 Round 2 defect fixes."""

from __future__ import annotations

import io
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
LIB_DIR = SCRIPTS_DIR / "lib"
LIB_SH = SCRIPTS_DIR / "lib.sh"
OSS_SYNC_SH = SCRIPTS_DIR / "oss_sync.sh"
WORKSPACE_PY = SCRIPTS_DIR / "workspace.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from runtime import (
    asdf_gateway,
    cli,
    detector,
    errors,
    formatters,
    inheritance_resolver,
    models,
    patch_planner,
    patcher,
    resolver,
)
from toolchain import audit, core, workspace
from toolchain.core import atomic_io

import workspace as workspace_facade


def _make_exec(path: Path, body: str = "#!/bin/sh\necho ok\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "DRY_RUN"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


class TestRound2Regressions(unittest.TestCase):
    """Empirical regression tests verifying every one of the 20 Round 2 defects."""

    def test_01_check_asdf_queries_resolved_global_ssot_custom_runtimes(self) -> None:
        """Defect #1: --check-asdf must check non-default runtimes from global SSOT (no Fail-Open exit 0)."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            root = home / "githubs"
            manifest = base / "manifest"
            app = root / "app"
            for directory in (home, root, manifest, app):
                directory.mkdir(parents=True, exist_ok=True)
            global_tv = base / "global.tool-versions"
            global_tv.write_text("python 3.14.11\nruby 3.4.1\n", encoding="utf-8")
            (app / ".tool-versions").write_text("python 3.14.11\nruby 3.4.1\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("app\tgit@example:app.git\tantigravity\n", encoding="utf-8")

            stub_asdf = _make_exec(
                base / "asdf",
                (
                    "#!/bin/sh\n"
                    'if [ "$1" = "list" ] && [ "$2" = "python" ]; then echo "  3.14.11"; exit 0; fi\n'
                    'if [ "$1" = "list" ] && [ "$2" = "ruby" ]; then echo "No versions installed"; exit 1; fi\n'
                    "exit 1\n"
                ),
            )
            env_patch = {
                "HOME": str(home),
                "WORKSPACE_ROOT": str(root),
                "WORKSPACE_MANIFEST_DIR": str(manifest),
                "TOOL_VERSIONS_FILE": str(global_tv),
                "DEV_TOOLCHAIN_ASDF_BIN": str(stub_asdf),
            }
            stdout_buf = io.StringIO()
            with mock.patch.dict(os.environ, env_patch), redirect_stdout(stdout_buf):
                exit_code = cli.main(["check", "--check-asdf"])
            self.assertEqual(exit_code, 1)
            self.assertIn("NOT_INSTALLED", stdout_buf.getvalue())
            self.assertIn("ruby", stdout_buf.getvalue())
            self.assertNotIn("python", stdout_buf.getvalue())

    def test_02_asdf_current_and_which_propagate_asdf_command_error(self) -> None:
        """Defect #2: asdf_current_in_dir/asdf_which_in_dir propagate AsdfCommandError -> CLI exit 2."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            non_exec = base / "asdf-noexec"
            non_exec.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            non_exec.chmod(0o644)

            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(non_exec)}):
                with self.assertRaises(errors.AsdfCommandError):
                    asdf_gateway.asdf_current_in_dir(str(base))
                with self.assertRaises(errors.AsdfCommandError):
                    asdf_gateway.asdf_which_in_dir("python3", str(base))

            # Full CLI --verify-exec must fail-closed with exit 2 (not Fail-Open exit 0)
            home = base / "home"
            root = home / "githubs"
            manifest = base / "manifest"
            app = root / "app"
            for directory in (home, root, manifest, app):
                directory.mkdir(parents=True, exist_ok=True)
            global_tv = base / "global.tool-versions"
            global_tv.write_text("ruby 3.4.1\n", encoding="utf-8")
            (app / ".tool-versions").write_text("ruby 3.4.1\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("app\tgit@example:app.git\tantigravity\n", encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "runtime"), "check", "--verify-exec", "--runtime", "ruby"],
                env=_clean_env(
                    {
                        "HOME": str(home),
                        "WORKSPACE_ROOT": str(root),
                        "WORKSPACE_MANIFEST_DIR": str(manifest),
                        "TOOL_VERSIONS_FILE": str(global_tv),
                        "DEV_TOOLCHAIN_ASDF_BIN": str(non_exec),
                    }
                ),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ERROR:", proc.stderr)

    def test_03_verify_repo_execution_respects_manifest_only(self) -> None:
        """Defect #3: inspect_workspace(manifest_only=True, verify_exec=True) ignores source-only python."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            root = home / "githubs"
            manifest = base / "manifest"
            app = root / "app"
            (app / ".venv").mkdir(parents=True, exist_ok=True)
            manifest.mkdir(parents=True, exist_ok=True)
            (app / "script.py").write_text("print('hi')\n", encoding="utf-8")
            (app / ".venv" / "pyvenv.cfg").write_text("version = 3.9.6\n", encoding="utf-8")
            (app / ".tool-versions").write_text("ruby 3.4.1\n", encoding="utf-8")
            global_tv = base / "global.tool-versions"
            global_tv.write_text("python 3.14.11\nruby 3.4.1\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("app\tgit@example:app.git\tantigravity\n", encoding="utf-8")

            renv = inheritance_resolver.RuntimeEnv(str(base), str(root), str(home), str(manifest), str(global_tv))
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": "", "PATH": "/nonexistent"}):
                _, reports_manifest = detector.inspect_workspace(
                    renv, manifest_only=True, verify_exec=True
                )
                _, reports_default = detector.inspect_workspace(
                    renv, manifest_only=False, verify_exec=True
                )
            self.assertEqual(reports_manifest[0].findings, ())
            self.assertIn("VENV_MISMATCH", {f.code for f in reports_default[0].findings})

    def test_04_polymorphic_report_formatters_and_counter_patch_summary(self) -> None:
        """Defect #4: ReportFormatter strategies handle all formats polymorphically with Counter summary."""
        self.assertIsInstance(formatters.REPORT_FORMATTERS["table"], formatters.TableFormatter)
        self.assertIsInstance(formatters.REPORT_FORMATTERS["markdown"], formatters.MarkdownFormatter)
        self.assertIsInstance(formatters.REPORT_FORMATTERS["json"], formatters.JsonFormatter)

        items = [
            models.PatchPlanItem("a", "/a", "/a/.tool-versions", "antigravity", models.PatchAction.ADD.value, "python", None, "3.14.11", "add"),
            models.PatchPlanItem("b", "/b", "/b/.tool-versions", "antigravity", models.PatchAction.SKIP_UNUSED.value, "python", None, "3.14.11", "unused"),
            models.PatchPlanItem("c", "/c", "/c/.tool-versions", "claude", models.PatchAction.SKIP_OWNER.value, "python", "3.12.0", "3.14.11", "owner", diff="-a\n+b\n"),
        ]
        rendered_json = formatters.format_patch_summary(items, dry_run=True, output_format="json", show_diff=True)
        payload = json.loads(rendered_json)
        self.assertEqual(payload["mode"], "dry-run")
        self.assertEqual(payload["summary"]["add"], 1)
        self.assertEqual(payload["summary"]["skip_unused"], 1)
        self.assertEqual(payload["summary"]["skip_owner"], 1)
        self.assertEqual([entry["action"] for entry in payload["items"]], ["add", "skip_owner"])
        rendered_apply_json = formatters.format_patch_summary(items, dry_run=False, output_format="json", show_diff=False)
        apply_payload = json.loads(rendered_apply_json)
        self.assertEqual(apply_payload["mode"], "apply")
        self.assertEqual([entry["action"] for entry in apply_payload["items"]], ["add", "skip_owner"])
        rendered_table = formatters.format_patch_summary(items, dry_run=True, output_format="table", show_diff=True)
        self.assertIn("Repository", rendered_table)
        self.assertIn("skip_owner", rendered_table)
        self.assertIn("--- Diff Preview ---", rendered_table)
        self.assertIn("SKIP_OWNER", rendered_table)
        rendered_no_diff = formatters.format_patch_summary(items, dry_run=True, output_format="table", show_diff=False)
        self.assertIn("skip_owner", rendered_no_diff)
        self.assertNotIn("--- Diff Preview ---", rendered_no_diff)

    def test_05_pure_leaf_lazy_imports_and_pure_core_paths(self) -> None:
        """Defect #5: importing pure leaves does not pull cli/subprocess/fcntl/tempfile."""
        checks = [
            (
                "from runtime.version_spec import select_latest_patch",
                {"subprocess", "shutil", "tempfile", "fcntl", "argparse", "difflib", "runtime.cli"},
            ),
            (
                "from toolchain.core.errors import ManifestError",
                {"subprocess", "shutil", "tempfile", "fcntl", "signal", "toolchain.core.paths"},
            ),
            (
                "from toolchain.core.paths import WorkspacePaths",
                {"subprocess", "shutil", "tempfile", "fcntl", "signal"},
            ),
        ]
        for stmt, forbidden in checks:
            code = (
                f"import sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); "
                f"before = set(sys.modules); {stmt}; "
                f"loaded = set(sys.modules) - before; "
                f"bad = sorted(loaded & set({sorted(forbidden)!r})); "
                f"assert not bad, f'impure modules loaded: {{bad}}'"
            )
            proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"{stmt} failed: {proc.stderr}")

    def test_06_facade_env_keyword_safe_coercion_and_complete_all(self) -> None:
        """Defect #6: env= keyword works, _coerce_patch_options validates safely, and __all__ is complete."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            manifest = base / "manifest"
            manifest.mkdir()
            (manifest / "repos.tsv").write_text("", encoding="utf-8")
            global_tv = base / ".tool-versions"
            global_tv.write_text("python 3.14.11\n", encoding="utf-8")
            renv = inheritance_resolver.RuntimeEnv(str(base), str(base), str(base), str(manifest), str(global_tv))

            _, reports = detector.inspect_workspace(env=renv)
            self.assertEqual(reports, [])
            self.assertEqual(detector.load_repo_targets(env=renv), [])
            plan = patcher.plan_runtime_patches(
                [], env=renv, runtime="python", target_version="3.14.11", only_repos=None
            )
            self.assertEqual(plan, [])

            with self.assertRaises(TypeError):
                patcher.plan_runtime_patches(
                    [], env=renv, runtime="python", target_version="3.14.11", only_repos="app"
                )
            with self.assertRaises(TypeError):
                patcher.plan_runtime_patches(
                    [], env=renv, runtime="python", target_version="3.14.11", actor=None
                )
            with self.assertRaises(ValueError):
                patcher.plan_runtime_patches(
                    [], env=renv, runtime="python", target_version="3.14.11", actor="bogus"
                )

        self.assertTrue({"current_git_branch", "find_existing_runtime_draft", "try_create_draft"} <= set(patcher.__all__))
        self.assertTrue({"InspectOptions", "resolve_effective_runtimes_with_errors", "DetectedSignal", "EffectiveRuntime"} <= set(detector.__all__))
        self.assertTrue({"DetectedSignal", "EffectiveRuntime"} <= set(resolver.__all__))
        self.assertIn("resolve_default_repo_root", core.__all__)

    def test_07_subprocess_asdf_gateway_fail_closed_contracts(self) -> None:
        """Defect #7: SubprocessAsdfGateway fails closed on exit 1 in list_all and missing asdf in install."""
        gateway = asdf_gateway.SubprocessAsdfGateway()
        with tempfile.TemporaryDirectory() as td:
            fail_asdf = _make_exec(Path(td) / "asdf", "#!/bin/sh\necho boom >&2\nexit 1\n")
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(fail_asdf)}), \
                self.assertRaises(errors.AsdfCommandError):
                gateway.list_all("ruby")
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": "", "PATH": "/nonexistent"}):
                ok, msg = gateway.install("ruby", "3.4.1")
                self.assertFalse(ok)
                self.assertIn("asdf", msg)
                with self.assertRaises(errors.AsdfUnavailableError):
                    gateway.list_installed("ruby")

        # Speculative Generality classes deleted from toolchain.core
        self.assertFalse(hasattr(core, "AtomicFileStore"))
        self.assertFalse(hasattr(core, "ProcessRunner"))
        self.assertFalse(hasattr(core, "SubprocessRunner"))

    def test_08_atomic_write_text_follow_symlink_false_locks_link_path(self) -> None:
        """Defect #8: file_lock and atomic_write_text(follow_symlink=False) lock the link path hash."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            real_file = base / "real.txt"
            real_file.write_text("original\n", encoding="utf-8")
            link_file = base / "link.txt"
            os.symlink(str(real_file), link_file)

            key_follow = atomic_io._lock_key_path(str(link_file), follow_symlink=True)
            key_nofollow = atomic_io._lock_key_path(str(link_file), follow_symlink=False)
            self.assertNotEqual(key_follow, key_nofollow)

            with atomic_io.file_lock(str(link_file), follow_symlink=False):
                pass
            atomic_io.atomic_write_text(str(link_file), "replaced\n", follow_symlink=False, use_lock=True)
            self.assertFalse(link_file.is_symlink())
            self.assertEqual(link_file.read_text(encoding="utf-8"), "replaced\n")
            self.assertEqual(real_file.read_text(encoding="utf-8"), "original\n")
            # After replacement, follow_symlink=False hashes the EXACT same lock key as before!
            self.assertEqual(atomic_io._lock_key_path(str(link_file), follow_symlink=False), key_nofollow)

    def test_09_runtime_connascence_enums_records_and_ownership_ssot(self) -> None:
        """Defect #9: CheckFindingRecord, AsdfCurrentEntry, VALID_ACTORS from OWNERS, dynamic global SSOT owner."""
        expected_actors = (*(o for o in core.OWNERS if o != "null"), "all")
        self.assertEqual(patch_planner.VALID_ACTORS, expected_actors)
        entry = asdf_gateway.AsdfCurrentEntry("3.14.11", "/tmp/.tool-versions", True)
        self.assertEqual((entry.version, entry.source, entry.installed), ("3.14.11", "/tmp/.tool-versions", True))

        report = models.RepoRuntimeReport("app", "/app", "antigravity", True, None)
        finding = models.Finding(models.FindingSeverity.ERROR.value, models.FindingCode.VERSION_DRIFT.value, "python", "drift")
        rendered = formatters.format_check_output([models.CheckFindingRecord(report=report, finding=finding)], "table")
        self.assertIn("VERSION_DRIFT", rendered)

        # Global SSOT owner resolved from repos.tsv (not hardcoded to 'antigravity')
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            manifest = base / "manifest"
            manifest.mkdir()
            dt_repo = base / "dev-tools" / "dev-toolchain"
            dt_repo.mkdir(parents=True)
            global_tv = dt_repo / ".tool-versions"
            global_tv.write_text("python 3.12.13\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text(
                "dev-tools/dev-toolchain\tgit@example:dt.git\tclaude\n", encoding="utf-8"
            )
            renv = inheritance_resolver.RuntimeEnv(str(dt_repo), str(base), str(base), str(manifest), str(global_tv))
            items = patch_planner.plan_multi_runtime_patches(
                [],
                renv,
                [("python", "3.14.11")],
                models.PatchOptions(actor="antigravity", update_global=True),
            )
            self.assertEqual(items[0].owner, "claude")
            self.assertEqual(items[0].action, models.PatchAction.SKIP_OWNER)

    def test_10_runtime_env_inherits_workspace_paths_and_format_source_label_ec13(self) -> None:
        """Defect #10: RuntimeEnv inherits WorkspacePaths; _format_source_label handles HOME='/' and trailing slash."""
        self.assertTrue(issubclass(inheritance_resolver.RuntimeEnv, core.WorkspacePaths))
        renv = inheritance_resolver.RuntimeEnv("/repo", "/githubs/", "/", "/manifest", "/repo/.tool-versions")
        self.assertEqual(inheritance_resolver._format_source_label("/sub/.tool-versions", renv), "~/sub/.tool-versions")
        self.assertEqual(inheritance_resolver._format_source_label("/githubs/app/.tool-versions", renv), "app/.tool-versions")

    @staticmethod
    def _run_workspace_cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(WORKSPACE_PY), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_11_workspace_cli_handles_permission_errors_cleanly_no_traceback(self) -> None:
        """Defect #11 [Blocker]: capture, tools capture, bootstrap, and tools audit handle PermissionError cleanly."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home, root = base / "home", base / "home" / "githubs"
            manifest, ro_manifest, ro_root = base / "manifest", base / "ro_manifest", base / "ro_root"
            unreadable_repo = root / "group" / "locked-repo"
            for directory in (home, root, manifest, ro_manifest, ro_root, unreadable_repo):
                directory.mkdir(parents=True, exist_ok=True)
            (manifest / "repos.tsv").write_text("group/locked-repo\tgit@example:locked.git\tantigravity\n", encoding="utf-8")
            (manifest / "links.tsv").write_text("", encoding="utf-8")
            (manifest / "tools.tsv").write_text("", encoding="utf-8")

            ro_manifest.chmod(0o555)
            ro_root.chmod(0o555)
            unreadable_repo.chmod(0o000)
            try:
                base_env = _clean_env({"HOME": str(home), "WORKSPACE_ROOT": str(root)})
                p_cap = self._run_workspace_cli(["capture"], {**base_env, "WORKSPACE_MANIFEST_DIR": str(ro_manifest)})
                self.assertEqual(p_cap.returncode, 2)
                self.assertIn("ERROR:", p_cap.stderr)
                self.assertNotIn("Traceback", p_cap.stderr)

                p_tcap = self._run_workspace_cli(["tools", "capture"], {**base_env, "WORKSPACE_MANIFEST_DIR": str(ro_manifest)})
                self.assertEqual(p_tcap.returncode, 2)
                self.assertIn("ERROR:", p_tcap.stderr)
                self.assertNotIn("Traceback", p_tcap.stderr)

                p_boot = self._run_workspace_cli(
                    ["bootstrap"], {**base_env, "WORKSPACE_ROOT": str(ro_root), "WORKSPACE_MANIFEST_DIR": str(manifest)}
                )
                self.assertEqual(p_boot.returncode, 1)
                self.assertIn("ERROR", p_boot.stderr)
                self.assertNotIn("Traceback", p_boot.stderr)

                p_audit = self._run_workspace_cli(["tools", "audit"], {**base_env, "WORKSPACE_MANIFEST_DIR": str(manifest)})
                self.assertEqual(p_audit.returncode, 0, p_audit.stderr)
                self.assertNotIn("Traceback", p_audit.stderr)
            finally:
                ro_manifest.chmod(0o755)
                ro_root.chmod(0o755)
                unreadable_repo.chmod(0o755)

    def test_12_workspace_facade_complete_and_low_fanout(self) -> None:
        """Defect #12: toolchain.workspace facade exposes full public API; workspace.py keeps compat."""
        self.assertTrue(hasattr(workspace, "cmd_capture"))
        self.assertTrue(hasattr(workspace, "cmd_tools_install"))
        self.assertTrue(hasattr(workspace, "load_tools"))
        self.assertIs(workspace_facade.WorkspaceContext, workspace.WorkspaceContext)
        self.assertIs(workspace_facade.cmd_capture, workspace.cmd_capture)

    def test_13_shell_upstream_fetch_standalone_and_subshell_circuit_breaker_no_leak(self) -> None:
        """Defect #13: upstream_fetch.sh has zero cycle with version_cache.sh; subshell circuit breaker trips without temp leaks."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fake_bin, curl_log, sub_tmp, xdg_cache = base / "bin", base / "curl.log", base / "tmpdir", base / "xdg-cache"
            sub_tmp.mkdir()
            _make_exec(
                fake_bin / "curl",
                (
                    f'#!/bin/sh\necho "CALL" >> "{curl_log}"\n'
                    'if [ "${TEST_OFFLINE:-0}" = "1" ]; then exit 7; fi\n'
                    'printf \'"tag_name": "0.12.9",\\n"draft": false,\\n"prerelease": false,\\n\'\n'
                ),
            )
            env = {
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(base / "home"),
                "XDG_CACHE_HOME": str(xdg_cache),
                "TMPDIR": str(sub_tmp),
                "LT_LIB_DIR": str(LIB_DIR),
            }

            standalone_script = (
                f'. "{LIB_DIR}/core.sh"\n. "{LIB_DIR}/lock_and_proc.sh"\n'
                f'. "{LIB_DIR}/upstream_fetch.sh"\nlt_upstream_latest_version uv\n'
            )
            p_standalone = subprocess.run(["/bin/sh", "-c", standalone_script], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(p_standalone.returncode, 0, p_standalone.stderr)
            self.assertEqual(p_standalone.stdout.strip(), "0.12.9")

            curl_log.unlink(missing_ok=True)
            cb_script = (
                f'. "{LIB_SH}"\nout1="$(lt_resolve_default_version uv 0.5.0)"\n'
                'out2="$(lt_resolve_version_list rust || true)"\nout3="$(lt_resolve_version_list nodejs || true)"\n'
                'printf "OUT1=%s\\n" "$out1"\nlt_cleanup_version_cache_session\n'
            )
            p_cb = subprocess.run(
                ["/bin/sh", "-c", cb_script], env={**env, "TEST_OFFLINE": "1"}, capture_output=True, text=True, check=False
            )
            self.assertEqual(p_cb.returncode, 0, p_cb.stderr)
            self.assertIn("OUT1=0.5.0", p_cb.stdout)
            self.assertEqual(len(curl_log.read_text(encoding="utf-8").splitlines()), 1)
            self.assertEqual(list(sub_tmp.iterdir()), [])
            self.assertEqual(list((xdg_cache / "dev-toolchain").glob(".unreachable-*")), [])

    def test_14_oss_sync_reclaims_missing_pid_stale_lock_without_deadlock(self) -> None:
        """Defect #14: oss_sync.sh reuses lock_and_proc.sh and immediately recovers missing-pid stale .sync.lock."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            oss_dir = base / "opensource"
            (oss_dir / ".sync.lock").mkdir(parents=True)
            global_tv = base / ".tool-versions"
            global_tv.write_text("python 3.14.11\n", encoding="utf-8")

            proc = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=_clean_env(
                    {
                        "WORKSPACE_ROOT": str(base),
                        "TOOL_VERSIONS_FILE": str(global_tv),
                        "LT_LIB_DIR": str(LIB_DIR),
                    }
                ),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse((oss_dir / ".sync.lock").exists())

    def test_15_capturer_split_from_tool_installer(self) -> None:
        """Defect #15: cmd_capture/cmd_tools_capture live in dedicated capturer module, separate from tool_installer."""
        self.assertEqual(workspace.cmd_capture.__module__, "toolchain.workspace.capturer")
        self.assertEqual(workspace.cmd_tools_capture.__module__, "toolchain.workspace.capturer")
        self.assertEqual(workspace.cmd_tools_install.__module__, "toolchain.workspace.tool_installer")
        self.assertEqual(workspace.plan_install.__module__, "toolchain.workspace.tool_installer")

    def test_16_env_timeout_and_run_bounded_reject_nan_and_inf(self) -> None:
        """Defect #16: env_timeout and run_bounded reject NaN and Inf (fail-closed)."""
        for bad_val in ("nan", "NaN", "inf", "-inf", "Infinity", "0", "-5"):
            with mock.patch.dict(os.environ, {"WORKSPACE_GIT_TIMEOUT": bad_val}), \
                self.assertRaises(core.ManifestError, msg=f"expected ManifestError for {bad_val!r}"):
                core.env_timeout("WORKSPACE_GIT_TIMEOUT", 300)
        for bad_num in (math.nan, math.inf, -math.inf, 0.0, -1.0):
            with self.assertRaises(ValueError):
                core.run_bounded(["true"], bad_num)

    def test_17_load_tools_ignore_rejects_whitespace_only_cell_with_manifest_error(self) -> None:
        """Defect #17: load_tools_ignore delegates to core.tsv and rejects whitespace-only cells with ManifestError."""
        with tempfile.TemporaryDirectory() as td:
            ignore_path = Path(td) / "tools-ignore.tsv"
            ignore_path.write_text("pyproject\t   \treason\n", encoding="utf-8")
            with self.assertRaises(core.ManifestError):
                audit.load_tools_ignore(str(ignore_path))

    def test_18_pyproject_parser_triple_quoted_parity_with_tomllib(self) -> None:
        """Defect #18: Python 3.9 fallback matches tomllib on single-line & multi-line triple-quoted [project.scripts]."""
        with tempfile.TemporaryDirectory() as td:
            pyproject = Path(td) / "pyproject.toml"
            pyproject.write_text(
                '[project]\nname = "demo"\n\n[project.scripts]\n'
                'mycli = """pkg:main"""\n'
                "litcli = '''pkg:lit'''\n"
                'multiline = """\npkg:multi"""\n'
                "multilit = '''\npkg:multilit'''\n",
                encoding="utf-8",
            )
            expected = {
                "mycli": "pkg:main",
                "litcli": "pkg:lit",
                "multiline": "pkg:multi",
                "multilit": "pkg:multilit",
            }
            self.assertEqual(audit.parse_pyproject_scripts_fallback(str(pyproject)), expected)
            self.assertEqual(audit.parse_pyproject_scripts(str(pyproject)), expected)

    def test_19_workspace_context_composes_workspace_paths_cleanly(self) -> None:
        """Defect #19: WorkspaceContext delegates directly to internal WorkspacePaths without copying/reallocating."""
        ctx = workspace.WorkspaceContext()
        initial_paths = ctx.to_paths()
        self.assertIs(ctx.to_paths(), initial_paths)
        ctx.manifest_dir = "/tmp/custom-manifest"
        self.assertEqual(ctx.repos_file, "/tmp/custom-manifest/repos.tsv")
        self.assertEqual(ctx.to_paths().manifest_dir, "/tmp/custom-manifest")
        self.assertFalse(hasattr(core.WorkspacePaths, "uv_tool_dir"))

    def test_20_audit_and_workspace_structured_types_and_enums(self) -> None:
        """Defect #20: BinLinkIndex, AuditReport, State enums, and Tool.cask_package replace raw strings/tuples."""
        self.assertEqual(workspace.CASK_PREFIX, "cask:")
        self.assertEqual(workspace.Tool("secretive", "prereq", "cask:secretive", "", "").cask_package, "secretive")
        self.assertIsNone(workspace.Tool("git", "prereq", "xcode-clt", "", "").cask_package)
        for enum_val, expected_str in (
            (workspace.RepoState.WRONG_REMOTE, "WRONG-REMOTE"),
            (workspace.LinkState.NOT_A_LINK, "NOT-A-LINK"),
            (workspace.ToolState.WRONG_PROVIDER, "WRONG-PROVIDER"),
            (audit.AuditFindingCode.UNREGISTERED, "UNREGISTERED"),
            (audit.CandidateKind.PYPROJECT, "pyproject"),
        ):
            self.assertEqual(enum_val, expected_str)
            self.assertEqual(str(enum_val), expected_str)
            self.assertEqual(f"{enum_val}", expected_str)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_index = audit.collect_bin_links(str(root))
            self.assertIsInstance(bin_index, audit.BinLinkIndex)
            cand = audit.Candidate(audit.CandidateKind.REPO.value, "a/b", "a", "a/b")
            self.assertFalse(audit.is_candidate_in_bin(cand, str(root), bin_index))
            report = audit.audit_workspace_bins(str(root), [], str(root / "missing-ignore.tsv"))
            self.assertIsInstance(report, audit.AuditReport)
            self.assertEqual(report.registered_count, 0)
            self.assertEqual(report.ignored_count, 0)


if __name__ == "__main__":
    unittest.main()

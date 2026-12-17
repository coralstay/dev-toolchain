# ---
# title: test_round4_runtime_mutations
# description: runtime(cli·formatters·models·asdf_gateway·patch_applier·__init__) 및 core(atomic_io·paths·__init__) 변이 살상 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 독립 변이 감사(mut-audit.py)에서 적발된 runtime/cli.py(81.58%), runtime/formatters.py(80.49%),
#   runtime/__init__.py(0%), toolchain/core/__init__.py(50%), runtime/models.py(66.7%), atomic_io.py fsync/flock,
#   patch_applier.py 심링크·권한 보존, asdf_gateway.py 파서/fail-closed 및 경계 생존 변이를 근본 봉인한다.
#   참고 도서·표준: Papadakis et al. Mutation Testing Advances(DOI: 10.1016/bs.adcom.2018.03.015),
#   ISO/IEC/IEEE 29119-4:2021, ISTQB CTFL v4.0.1 §4.2.1·§4.3.2,
#   유닛 테스팅 단위 테스트(Vladimir Khorikov Ch.4-5), 테스트 주도 개발(Kent Beck),
#   레거시코드활용전략(Michael Feathers Ch.13), Building Evolutionary Architectures(Neal Ford FF-01~FF-06).
# [동작] 입력: 격리 임시 워크스페이스·스텁 asdf·인메모리 게이트웨이·스파이 훅 →
#   처리: CLI 플래그·SSOT 격리·포매터 테이블/JSON·PEP 562 지연 export·_TextEnum·fsync/flock/심링크·
#   asdf 파서·경계 조건 단언 → 출력: 순수 stdlib unittest 통과 여부
# [확인] `python3 -B -m unittest tests/test_round4_runtime_mutations.py` 및
#   `mut-audit.py --sandbox shadow --min-score 85 --no-coverage-guided` 전 대상 모듈 통과로 검증한다.
# [한계] 실제 시스템 asdf·네트워크·~/githubs 본경로는 건드리지 않고 격리 샌드박스에서만 검증한다.
"""Mutation-killing regression tests for runtime CLI, formatters, models, gateway, and core kernel."""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import runtime as runtime_package  # noqa: E402
import toolchain.core as core_package  # noqa: E402
from runtime import (  # noqa: E402
    asdf_gateway,
    cli,
    compliance_checker,
    detector,
    errors,
    formatters,
    inheritance_resolver,
    models,
    patch_applier,
    patcher,
    tool_versions,
)
from toolchain.core import atomic_io, ownership, paths  # noqa: E402


def _write_exec_script(script_path: Path, body: str) -> Path:
    script_path.write_text(body, encoding="utf-8")
    script_path.chmod(script_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script_path


def _create_runtime_sandbox(
    base_dir: Path,
    *,
    global_text: str = "python 3.14.11\njava 25.0.0\n",
    repos: tuple[tuple[str, str], ...] = (("app", "antigravity"),),
) -> tuple[dict[str, str], Path, Path]:
    home_dir = base_dir / "home"
    workspace_root = home_dir / "githubs"
    manifest_dir = base_dir / "manifest"
    for directory in (home_dir, workspace_root, manifest_dir):
        directory.mkdir(parents=True, exist_ok=True)
    global_tool_versions = base_dir / "global.tool-versions"
    global_tool_versions.write_text(global_text, encoding="utf-8")
    manifest_lines: list[str] = []
    for repo_rel, owner in repos:
        repo_dir = workspace_root / repo_rel
        repo_dir.mkdir(parents=True, exist_ok=True)
        manifest_lines.append(f"{repo_rel}\tgit@example.com:{repo_rel}.git\t{owner}\n")
    (manifest_dir / "repos.tsv").write_text("".join(manifest_lines), encoding="utf-8")
    env_vars = {
        "HOME": str(home_dir),
        "WORKSPACE_ROOT": str(workspace_root),
        "WORKSPACE_MANIFEST_DIR": str(manifest_dir),
        "TOOL_VERSIONS_FILE": str(global_tool_versions),
    }
    return env_vars, workspace_root, global_tool_versions


def _invoke_runtime_cli(argv: list[str], env_vars: dict[str, str]) -> tuple[int, str, str]:
    stdout_buffer = io.StringIO()
    stderr_buffer = io.StringIO()
    with mock.patch.dict(os.environ, env_vars), contextlib.redirect_stdout(
        stdout_buffer
    ), contextlib.redirect_stderr(stderr_buffer):
        exit_code = cli.main(argv)
    return exit_code, stdout_buffer.getvalue(), stderr_buffer.getvalue()


class _UnavailableListGateway:
    """Gateway whose binary is found but list_installed raises AsdfUnavailableError."""

    def find_binary(self) -> str | None:
        return "/fake/asdf"

    def list_installed(self, runtime: str) -> tuple[str, ...]:
        raise errors.AsdfUnavailableError(f"unavailable for {runtime}")


class TestRuntimeCliMutations(unittest.TestCase):  # ---- 1
    """Kill all surviving mutants in scripts/runtime/cli.py."""

    def test_patch_skip_asdf_check_and_dry_run_skip_asdf_probe(self) -> None:
        """Both dry-run and --apply --skip-asdf-check must succeed with failing asdf and skip probe."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            env_vars, workspace_root, _ = _create_runtime_sandbox(base_dir)
            app_dir = workspace_root / "app"
            (app_dir / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
            (app_dir / ".tool-versions").write_text("python 3.12.13\n", encoding="utf-8")
            failing_asdf = _write_exec_script(base_dir / "asdf-fail", "#!/bin/sh\nexit 1\n")
            run_env = {**env_vars, "DEV_TOOLCHAIN_ASDF_BIN": str(failing_asdf)}

            with mock.patch.object(cli, "ensure_runtime_installed") as ensure_spy:
                dry_code, dry_out, _ = _invoke_runtime_cli(["patch", "python", "3.14.11"], run_env)
            self.assertEqual(dry_code, 0)
            self.assertIn("--- Diff Preview ---", dry_out)
            ensure_spy.assert_not_called()
            self.assertEqual((app_dir / ".tool-versions").read_text(encoding="utf-8"), "python 3.12.13\n")

            with mock.patch.object(cli, "ensure_runtime_installed") as ensure_spy:
                apply_code, _, _ = _invoke_runtime_cli(
                    ["patch", "python", "3.14.11", "--apply", "--skip-asdf-check"], run_env
                )
            self.assertEqual(apply_code, 0)
            ensure_spy.assert_not_called()
            self.assertEqual((app_dir / ".tool-versions").read_text(encoding="utf-8"), "python 3.14.11\n")

    def test_patch_update_global_isolation_and_no_diff_flag(self) -> None:
        """Global SSOT stays untouched unless --update-global is set; --no-diff hides diff preview."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            env_vars, workspace_root, global_tv = _create_runtime_sandbox(
                base_dir,
                global_text="python 3.13.5\n",
                repos=(("app", "antigravity"), ("dev-tools/dev-toolchain", "antigravity")),
            )
            owned_global_tv = workspace_root / "dev-tools" / "dev-toolchain" / ".tool-versions"
            owned_global_tv.write_text("python 3.13.5\n", encoding="utf-8")
            env_vars["TOOL_VERSIONS_FILE"] = str(owned_global_tv)
            global_tv = owned_global_tv
            app_dir = workspace_root / "app"
            (app_dir / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
            (app_dir / ".tool-versions").write_text("python 3.12.13\n", encoding="utf-8")

            nodiff_code, nodiff_out, _ = _invoke_runtime_cli(
                ["patch", "python", "3.14.11", "--no-diff"], env_vars
            )
            self.assertEqual(nodiff_code, 0)
            self.assertNotIn("--- Diff Preview ---", nodiff_out)

            code_no_global, _, _ = _invoke_runtime_cli(
                ["patch", "python", "3.14.11", "--apply", "--skip-asdf-check"], env_vars
            )
            self.assertEqual(code_no_global, 0)
            self.assertEqual(global_tv.read_text(encoding="utf-8"), "python 3.13.5\n")

            code_with_global, _, _ = _invoke_runtime_cli(
                ["patch", "python", "3.14.11", "--apply", "--skip-asdf-check", "--update-global"],
                env_vars,
            )
            self.assertEqual(code_with_global, 0)
            self.assertEqual(global_tv.read_text(encoding="utf-8"), "python 3.14.11\n")

    def test_patch_sync_global_all_single_and_empty_ssot(self) -> None:
        """--sync-global aligns all or one global runtime and exits 1 when global SSOT is empty."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            env_vars, workspace_root, global_tv = _create_runtime_sandbox(
                base_dir, global_text="python 3.14.11\njava 25.0.0\n"
            )
            app_dir = workspace_root / "app"
            (app_dir / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
            (app_dir / "build.gradle").write_text("// gradle\n", encoding="utf-8")
            (app_dir / ".tool-versions").write_text("python 3.12.13\njava 21.0.0\n", encoding="utf-8")

            drift_code, _, _ = _invoke_runtime_cli(["check"], env_vars)
            self.assertEqual(drift_code, 1)

            single_code, _, _ = _invoke_runtime_cli(
                ["patch", "--sync-global", "python", "--apply", "--skip-asdf-check"], env_vars
            )
            self.assertEqual(single_code, 0)
            self.assertEqual(
                (app_dir / ".tool-versions").read_text(encoding="utf-8"),
                "python 3.14.11\njava 21.0.0\n",
            )

            all_code, _, _ = _invoke_runtime_cli(
                ["patch", "--sync-global", "--apply", "--skip-asdf-check"], env_vars
            )
            self.assertEqual(all_code, 0)
            self.assertEqual(
                (app_dir / ".tool-versions").read_text(encoding="utf-8"),
                "python 3.14.11\njava 25.0.0\n",
            )

            global_tv.write_text("# empty ssot\n", encoding="utf-8")
            empty_code, _, empty_err = _invoke_runtime_cli(["patch", "--sync-global"], env_vars)
            self.assertEqual(empty_code, 1)
            self.assertIn("전역 SSOT 에서 정렬할 런타임을 찾지 못했습니다", empty_err)

    def test_inspect_matching_precedence_and_matrix_active_runtimes(self) -> None:
        """Verify inspect exact-vs-substring/abs-path matching and matrix --runtime/fallback runtimes."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            env_vars, workspace_root, global_tv = _create_runtime_sandbox(
                base_dir,
                global_text="python 3.14.11\n",
                repos=(("app", "antigravity"), ("app-extra", "claude"), ("grp/alpha-svc", "antigravity")),
            )
            (workspace_root / "app" / ".tool-versions").write_text("ruby 3.4.1\n", encoding="utf-8")

            exact_code, exact_out, _ = _invoke_runtime_cli(["inspect", "app", "--format", "json"], env_vars)
            self.assertEqual(exact_code, 0)
            self.assertEqual([entry["rel_path"] for entry in json.loads(exact_out)["items"]], ["app"])

            sub_code, sub_out, _ = _invoke_runtime_cli(["inspect", "alpha", "--format", "json"], env_vars)
            self.assertEqual(sub_code, 0)
            self.assertEqual([entry["rel_path"] for entry in json.loads(sub_out)["items"]], ["grp/alpha-svc"])

            abs_query = str(workspace_root / "app-extra")
            abs_code, abs_out, _ = _invoke_runtime_cli(["inspect", abs_query, "--format", "json"], env_vars)
            self.assertEqual(abs_code, 0)
            self.assertEqual([entry["rel_path"] for entry in json.loads(abs_out)["items"]], ["app-extra"])

            abs_only_code, abs_only_out, _ = _invoke_runtime_cli(
                ["inspect", "home/githubs", "--format", "json"], env_vars
            )
            self.assertEqual(abs_only_code, 0)
            self.assertEqual(len(json.loads(abs_only_out)["items"]), 3)

            filtered_code, filtered_out, _ = _invoke_runtime_cli(
                ["matrix", "--runtime", "python", "--format", "json"], env_vars
            )
            self.assertEqual(filtered_code, 0)
            self.assertEqual(json.loads(filtered_out)["runtimes"], ["python"])

            global_tv.write_text("# empty\n", encoding="utf-8")
            fallback_code, fallback_out, _ = _invoke_runtime_cli(["matrix", "--format", "json"], env_vars)
            self.assertEqual(fallback_code, 0)
            fallback_runtimes = json.loads(fallback_out)["runtimes"]
            self.assertEqual(fallback_runtimes[: len(detector.DEFAULT_RUNTIMES)], list(detector.DEFAULT_RUNTIMES))
            self.assertIn("ruby", fallback_runtimes)

    def test_patch_validation_guards_fail_before_workspace_scan_and_reject_bad_version(self) -> None:
        """Invalid runtime exits 2 before inspect_workspace; invalid resolved version exits 2."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            env_vars, _, _ = _create_runtime_sandbox(base_dir)
            with mock.patch.object(cli, "inspect_workspace") as inspect_spy:
                bad_rt_code, _, bad_rt_err = _invoke_runtime_cli(
                    ["patch", "bad name", "--sync-global"], env_vars
                )
            self.assertEqual(bad_rt_code, 2)
            self.assertIn("ERROR:", bad_rt_err)
            inspect_spy.assert_not_called()

            with mock.patch.object(cli, "resolve_version_spec", return_value="3.14.11 bad"):
                bad_ver_code, _, bad_ver_err = _invoke_runtime_cli(
                    ["patch", "python", "3.14.x"], env_vars
                )
            self.assertEqual(bad_ver_code, 2)
            self.assertIn("ERROR:", bad_ver_err)


class TestRuntimeFormatterMutations(unittest.TestCase):
    """Kill all surviving mutants in scripts/runtime/formatters.py."""

    def test_cell_for_runtime_and_matrix_issues_column_exactness(self) -> None:
        """Non-VERSION_DRIFT finding must not add '!'; Issues column distinguishes OK vs codes."""
        clean_report = models.RepoRuntimeReport(
            "clean-repo",
            "/clean",
            "antigravity",
            True,
            "/clean/.tool-versions",
            declared={"python": "3.14.11"},
        )
        mixed_report = models.RepoRuntimeReport(
            "mixed-repo",
            "/mixed",
            "claude",
            True,
            "/mixed/.tool-versions",
            declared={"python": "3.14.11", "java": "25.0.0"},
            findings=(
                models.Finding("error", "NOT_INSTALLED", "python", "missing"),
                models.Finding("error", "VERSION_DRIFT", "java", "drift"),
            ),
        )
        self.assertEqual(formatters.cell_for_runtime(mixed_report, "python"), "3.14.11")
        self.assertEqual(formatters.cell_for_runtime(mixed_report, "java"), "25.0.0!")

        rendered_md = formatters.format_matrix_output(
            "/g/.tool-versions",
            {"python": "3.14.11", "java": "21.0.0"},
            ["python", "java"],
            [clean_report, mixed_report],
            "markdown",
        )
        self.assertIn("| clean-repo | antigravity | 3.14.11 | - | OK |", rendered_md)
        self.assertIn(
            "| mixed-repo | claude | 3.14.11 | 25.0.0! | NOT_INSTALLED,VERSION_DRIFT |",
            rendered_md,
        )

    def test_inspect_table_rows_local_file_separator_and_json_formatter(self) -> None:
        """Assert full inspect rows, ignored/declared-only/detected-only cells, 72='=' divider, JSON."""
        detailed_report = models.RepoRuntimeReport(
            "svc-a",
            "/d",
            "antigravity",
            True,
            "/d/.tool-versions",
            declared={"python": "3.14.11"},
            effective={
                "python": models.EffectiveRuntime("python", "3.14.11", "svc-a/.tool-versions", "local"),
            },
            detected={
                "golang": models.DetectedSignal("golang", 1, "manifest", ("go.mod",)),
                "nodejs": models.DetectedSignal("nodejs", 2, "source", ("a.js", "b.js")),
            },
            ignored_runtimes=("nodejs",),
        )
        empty_local_report = models.RepoRuntimeReport("svc-b", "/b", "claude", True, None)

        rendered = formatters.format_inspect_output(
            [detailed_report, empty_local_report], ["python", "golang", "nodejs", "rust"], "table"
        )
        self.assertIn("Local File : /d/.tool-versions", rendered)
        self.assertIn("Local File : (없음)", rendered)
        self.assertIn("Runtime", rendered)
        self.assertIn("3.14.11 (local: svc-a/.tool-versions)", rendered)
        self.assertIn("[manifest] 1 files (go.mod)", rendered)
        self.assertIn("[ignored] 2 files (a.js, b.js)", rendered)
        self.assertIn(f"\n\n{'=' * 72}\n\n", rendered)
        self.assertNotIn("=" * 73, rendered)

        json_formatter = formatters.JsonFormatter()
        matrix_json = json_formatter.format_matrix(
            "/g/.tv", {"python": "3.14.11"}, ["python"], [detailed_report]
        )
        self.assertIn('\n  "global_ssot": {', matrix_json)
        self.assertEqual(json.loads(matrix_json)["runtimes"], ["python"])
        inspect_json = json_formatter.format_inspect([detailed_report], ["python"])
        self.assertEqual(json.loads(inspect_json)["items"][0]["rel_path"], "svc-a")

    def test_patch_table_rows_draft_status_diff_toggle_and_noop_exclusion(self) -> None:
        """Verify patch table rows, reason | draft_status, show_diff toggle, and NOOP diff exclusion."""
        items = [
            models.PatchPlanItem(
                "repo-upd", "/u", "/u/.tool-versions", "antigravity",
                models.PatchAction.UPDATE.value, "python", "3.12.13", "3.14.11",
                "pin update", diff="-python 3.12.13\n+python 3.14.11\n",
            ),
            models.PatchPlanItem(
                "repo-own", "/o", "/o/.tool-versions", "claude",
                models.PatchAction.SKIP_OWNER.value, "python", None, "3.14.11",
                "other owner", diff="+python 3.14.11\n", draft_status="draft-created",
            ),
            models.PatchPlanItem(
                "repo-noop", "/n", "/n/.tool-versions", "antigravity",
                models.PatchAction.NOOP.value, "python", "3.14.11", "3.14.11",
                "already aligned", diff="# spurious noop diff\n",
            ),
        ]
        table_with_diff = formatters.format_patch_summary(
            items, dry_run=True, output_format="table", show_diff=True
        )
        self.assertIn("Repository", table_with_diff)
        self.assertIn("other owner | draft-created", table_with_diff)
        self.assertIn("repo-upd", table_with_diff)
        self.assertIn("--- Diff Preview ---", table_with_diff)
        self.assertIn("# repo-upd", table_with_diff)
        self.assertIn("# repo-own [SKIP_OWNER: draft 참고용]", table_with_diff)
        self.assertNotIn("# repo-noop", table_with_diff)

        table_no_diff = formatters.format_patch_summary(
            items, dry_run=True, output_format="table", show_diff=False
        )
        self.assertIn("other owner | draft-created", table_no_diff)
        self.assertNotIn("--- Diff Preview ---", table_no_diff)
        json_summary = json.loads(
            formatters.format_patch_summary(
                items, dry_run=True, output_format="json", show_diff=False
            )
        )["summary"]
        self.assertEqual(json_summary["update"], 1)
        self.assertEqual(json_summary["skip_owner"], 1)


class TestLazyExportsEnumsAndDurabilityGuards(unittest.TestCase):
    """Kill mutants in PEP 562 __getattr__, _TextEnum.__str__, atomic_io, patch_applier, asdf_gateway."""

    def test_pep562_lazy_exports_and_runtime_text_enum_str(self) -> None:
        """Verify runtime.__getattr__, toolchain.core.__getattr__, and _TextEnum.__str__ across 3.9..3.14."""
        runtime_package.__dict__.pop("main", None)
        self.assertIs(getattr(runtime_package, "main"), cli.main)
        with self.assertRaises(AttributeError):
            getattr(runtime_package, "nonexistent_runtime_symbol")

        for export_name, expected_obj in (
            ("atomic_write_text", atomic_io.atomic_write_text),
            ("WorkspacePaths", paths.WorkspacePaths),
            ("resolve_owner", ownership.resolve_owner),
        ):
            core_package.__dict__.pop(export_name, None)
            self.assertIs(getattr(core_package, export_name), expected_obj)
        with self.assertRaises(AttributeError):
            getattr(core_package, "nonexistent_core_symbol")

        enum_expectations = (
            (models.PatchAction.ADD, "add"),
            (models.RuntimeScope.LOCAL, "local"),
            (models.FindingCode.VERSION_DRIFT, "VERSION_DRIFT"),
            (models.FindingSeverity.ERROR, "error"),
            (models.DetectionConfidence.MANIFEST, "manifest"),
        )
        for member, expected_text in enum_expectations:
            self.assertEqual(str(member), expected_text)
            self.assertEqual(f"{member}", expected_text)

        sample_item = models.PatchPlanItem(
            "demo", "/demo", "/demo/.tool-versions", "antigravity",
            models.PatchAction.ADD.value, "python", None, "3.14.11", "add",
        )
        self.assertEqual(sample_item.to_dict()["action"], "add")
        self.assertEqual(sample_item.to_dict()["rel_path"], "demo")

    def _assert_flock_nonblocking_blocked(self, lock_key: str) -> None:
        second_descriptor = os.open(lock_key, os.O_RDWR)
        try:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(second_descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(second_descriptor)

    def test_atomic_io_fsync_ordering_and_flock_mutual_exclusion(self) -> None:
        """Verify fsync-before-replace, parent-dir fsync-after-replace, and real flock exclusion."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            events: list[str] = []
            orig_fsync = os.fsync
            orig_replace = os.replace
            orig_fsync_dir = atomic_io._fsync_directory

            def record_fsync(file_descriptor: int) -> None:
                events.append("fsync_file")
                orig_fsync(file_descriptor)

            def record_replace(source: str, destination: str) -> None:
                events.append("replace")
                orig_replace(source, destination)

            def record_fsync_dir(directory_path: str) -> None:
                events.append(f"fsync_dir:{os.path.realpath(directory_path)}")
                orig_fsync_dir(directory_path)

            target_file = base_dir / "state.txt"
            with mock.patch.object(atomic_io.os, "fsync", side_effect=record_fsync), mock.patch.object(
                atomic_io.os, "replace", side_effect=record_replace
            ), mock.patch.object(atomic_io, "_fsync_directory", side_effect=record_fsync_dir):
                atomic_io.atomic_write_text(str(target_file), "payload\n")
            self.assertEqual(
                events,
                ["fsync_file", "replace", f"fsync_dir:{os.path.realpath(str(base_dir))}", "fsync_file"],
            )

            events.clear()
            link_file = base_dir / "active-link"
            with mock.patch.object(atomic_io.os, "replace", side_effect=record_replace), mock.patch.object(
                atomic_io, "_fsync_directory", side_effect=record_fsync_dir
            ):
                atomic_io.atomic_replace_symlink(str(link_file), str(target_file))
            self.assertEqual(events, ["replace", f"fsync_dir:{os.path.realpath(str(base_dir))}"])

            lock_key = atomic_io._lock_key_path(str(target_file))
            with atomic_io.file_lock(str(target_file)):
                self._assert_flock_nonblocking_blocked(lock_key)

            released_descriptor = os.open(lock_key, os.O_RDWR)
            try:
                fcntl.flock(released_descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(released_descriptor, fcntl.LOCK_UN)
            finally:
                os.close(released_descriptor)

    def test_patch_applier_preserves_symlink_and_file_modes(self) -> None:
        """apply_patch_plan must follow symlinks and preserve target modes (0o600, 0o755)."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            for file_mode in (0o600, 0o755):
                real_target = base_dir / f"real_{file_mode:o}.tool-versions"
                real_target.write_text("python 3.12.13\n", encoding="utf-8")
                os.chmod(real_target, file_mode)
                link_path = base_dir / f"link_{file_mode:o}.tool-versions"
                os.symlink(str(real_target), link_path)

                plan_item = models.PatchPlanItem(
                    "demo", str(base_dir), str(link_path), "antigravity",
                    models.PatchAction.UPDATE.value, "python", "3.12.13", "3.14.11",
                    "update", new_content="python 3.14.11\n",
                )
                applied = patch_applier.apply_patch_plan([plan_item], dry_run=False)
                self.assertEqual(applied[0].action, models.PatchAction.UPDATE.value)
                self.assertTrue(link_path.is_symlink())
                self.assertEqual(real_target.read_text(encoding="utf-8"), "python 3.14.11\n")
                self.assertEqual(stat.S_IMODE(real_target.stat().st_mode), file_mode)

    def test_asdf_gateway_parser_and_fail_closed_boundaries(self) -> None:
        """Kill all 8 surviving parser/exit-status/require_asdf mutants in runtime/asdf_gateway.py."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            stub_rich = _write_exec_script(
                base_dir / "asdf-rich",
                (
                    "#!/bin/sh\n"
                    'if [ "$1" = "current" ]; then\n'
                    '  printf "Name            Version          Source                             Installed\\n"\n'
                    '  printf "No plugins installed\\n"\n'
                    '  printf "python          3.14.11          /tmp/py/.tool-versions             true\\n"\n'
                    '  printf "ruby            3.3.0            /tmp/rb/.tool-versions             false\\n"\n'
                    '  printf "golang          ______           No version is set\\n"\n'
                    '  printf "uv              0.6.0            /tmp/uv/.tool-versions\\n"\n'
                    '  printf "rust            1.85.0           Not installed\\n"\n'
                    '  printf "straytoken\\n"\n'
                    '  printf "zig             0.14.0\\n"\n'
                    '  printf "elixir          1.18.0           false\\n"\n'
                    '  printf "node            22.0.0           /path with space/.tool-versions\\n"\n'
                    "  exit 0\n"
                    "fi\n"
                    'if [ "$1" = "which" ] && [ "$2" = "okbin" ]; then echo "/opt/okbin"; exit 0; fi\n'
                    'if [ "$1" = "which" ]; then echo "tool not installed"; exit 1; fi\n'
                    "exit 1\n"
                ),
            )
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(stub_rich)}):
                current_map = asdf_gateway.asdf_current_in_dir(str(base_dir))
                assert current_map is not None
                self.assertEqual(
                    set(current_map.keys()),
                    {"python", "ruby", "golang", "uv", "rust", "zig", "elixir", "node"},
                )
                self.assertEqual(current_map["python"], asdf_gateway.AsdfCurrentEntry("3.14.11", "/tmp/py/.tool-versions", True))
                self.assertEqual(current_map["golang"], asdf_gateway.AsdfCurrentEntry("unset", "No version is set", True))
                self.assertEqual(current_map["uv"], asdf_gateway.AsdfCurrentEntry("0.6.0", "/tmp/uv/.tool-versions", True))
                self.assertEqual(current_map["rust"], asdf_gateway.AsdfCurrentEntry("1.85.0", "Not installed", False))
                self.assertEqual(current_map["zig"], asdf_gateway.AsdfCurrentEntry("0.14.0", "", True))
                self.assertEqual(current_map["elixir"], asdf_gateway.AsdfCurrentEntry("1.18.0", "false", True))
                self.assertEqual(
                    current_map["node"],
                    asdf_gateway.AsdfCurrentEntry("22.0.0", "/path with space/.tool-versions", True),
                )
                self.assertEqual(asdf_gateway.asdf_which_in_dir("okbin", str(base_dir)), "/opt/okbin")
                self.assertIsNone(asdf_gateway.asdf_which_in_dir("python3", str(base_dir)))

            stub_empty_ok = _write_exec_script(base_dir / "asdf-empty", "#!/bin/sh\nexit 0\n")
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(stub_empty_ok)}):
                self.assertEqual(asdf_gateway.asdf_current_in_dir(str(base_dir)), {})

            flaky_gateway = _UnavailableListGateway()
            self.assertEqual(
                asdf_gateway.list_all_installed(("python",), require_asdf=False, gateway=flaky_gateway),
                {},
            )
            with self.assertRaises(errors.AsdfUnavailableError):
                asdf_gateway.list_all_installed(("python",), require_asdf=True, gateway=flaky_gateway)

    def test_asdf_gateway_wrapper_methods_nonzero_stdout_and_auto_install(self) -> None:
        """Kill remaining non-timeout mutants in asdf_gateway (L86/139/172/202/218/222/237/307)."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            bin_dir = base_dir / "path-bin"
            bin_dir.mkdir()
            stub_asdf = _write_exec_script(
                bin_dir / "asdf",
                (
                    "#!/bin/sh\n"
                    'if [ "$1" = "current" ]; then\n'
                    '  printf "python 3.14.11 /tmp/.tool-versions true\\n"\n'
                    "  exit 1\n"
                    "fi\n"
                    'if [ "$1" = "which" ]; then echo "/opt/py"; exit 0; fi\n'
                    'if [ "$1" = "list" ]; then echo "  3.14.11"; exit 0; fi\n'
                    'if [ "$1" = "install" ]; then exit 0; fi\n'
                    "exit 1\n"
                ),
            )
            gateway = asdf_gateway.SubprocessAsdfGateway()
            with mock.patch.dict(
                os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": "", "PATH": str(bin_dir)}
            ):
                self.assertEqual(asdf_gateway.find_asdf_bin(), str(stub_asdf))
                self.assertEqual(gateway.find_binary(), str(stub_asdf))
                current_partial = gateway.current_in_dir(str(base_dir))
                assert current_partial is not None
                self.assertEqual(current_partial["python"].version, "3.14.11")
                self.assertEqual(gateway.which_in_dir("python3", str(base_dir)), "/opt/py")
                self.assertEqual(
                    asdf_gateway.list_all_installed(("python",), gateway=gateway),
                    {"python": ("3.14.11",)},
                )
                install_ok, install_msg = asdf_gateway.ensure_runtime_installed(
                    "python", "3.15.0", auto_install=True, gateway=gateway
                )
                self.assertTrue(install_ok)
                self.assertIn("완료", install_msg)

            with mock.patch.object(
                asdf_gateway, "_run_asdf", side_effect=errors.AsdfCommandError("boom")
            ):
                err_ok, err_msg = asdf_gateway._install_runtime_version("python", "3.14.11")
            self.assertFalse(err_ok)
            self.assertIn("실행 오류", err_msg)

    def test_minor_boundary_survivors_in_paths_patcher_detector_compliance_and_inheritance(self) -> None:
        """Kill remaining boundary mutants in paths, patcher, detector, compliance_checker, inheritance."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            with mock.patch.dict(os.environ, {"HOME": ""}), mock.patch.object(
                paths.os.path, "expanduser", return_value=str(base_dir / "fallback-home")
            ):
                resolved_paths = paths.WorkspacePaths.from_env(repo_root=str(base_dir / "repo"))
            self.assertEqual(resolved_paths.home, os.path.abspath(str(base_dir / "fallback-home")))

            env_vars, workspace_root, global_tv = _create_runtime_sandbox(base_dir)
            app_dir = workspace_root / "app"
            (app_dir / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
            (app_dir / "go.mod").write_text("module demo\n", encoding="utf-8")

            with mock.patch.dict(os.environ, env_vars):
                runtime_env = detector.RuntimeEnv.from_env()
            _, filtered_reports = detector.inspect_workspace(runtime_env, runtime_filter="python")
            self.assertEqual(list(filtered_reports[0].detected.keys()), ["python"])

            planned = patcher.plan_runtime_patches(
                filtered_reports, runtime_env, "python", "3.14.11", only_repos=None
            )
            self.assertEqual(len(planned), 1)
            with self.assertRaises(TypeError):
                patcher.plan_runtime_patches(
                    filtered_reports, runtime_env, "python", "3.14.11", only_repos=[123]
                )

            global_doc = tool_versions.parse_tool_versions_file(str(global_tv))
            compliance_result = compliance_checker.evaluate_repo_compliance(
                compliance_checker.ComplianceInput(
                    runtimes=("nodejs", "ruby"),
                    global_doc=global_doc,
                    declared={},
                    effective={
                        "nodejs": models.EffectiveRuntime("nodejs", "lts", "global SSOT", "global"),
                        "ruby": models.EffectiveRuntime("ruby", "-", "-", "unset"),
                    },
                    detected={},
                    ignored_runtimes=(),
                    installed_map={"nodejs": ("22.0.0",), "ruby": ("3.4.0",)},
                )
            )
            self.assertEqual(compliance_result, [])

            alias_link = workspace_root / "app-alias"
            os.symlink(str(app_dir), alias_link)
            manifest_repos = Path(env_vars["WORKSPACE_MANIFEST_DIR"]) / "repos.tsv"
            manifest_repos.write_text(
                "app\tgit@example.com:app.git\tantigravity\n"
                "app-alias\tgit@example.com:app.git\tantigravity\n",
                encoding="utf-8",
            )
            targets = inheritance_resolver.load_repo_targets(runtime_env)
            self.assertEqual([target.rel_path for target in targets], ["app"])
            self.assertEqual(
                inheritance_resolver._format_source_label(str(global_tv), runtime_env), "global SSOT"
            )
            outside_path = "/outside/custom/.tool-versions"
            self.assertEqual(
                inheritance_resolver._format_source_label(outside_path, runtime_env), outside_path
            )


if __name__ == "__main__":
    unittest.main()

# ======== 노트 ========
# 1 Round 4 독립 변이 감사 생존자 전수 봉인 설계
#   설명: Papadakis et al.(2019) 변이 테스트 원리와 Khorikov(Ch.4 관찰 가능 동작 단언)에 따라
#   단순 부분문자열 단언·항진 테스트를 제거하고 CLI 플래그, 포매터 출력, fsync/flock,
#   PEP 562 __getattr__, _TextEnum.__str__ 및 asdf 파서 경계를 결정론적으로 검증한다.
#   관련: scripts/runtime/cli.py, scripts/runtime/formatters.py, scripts/toolchain/core/atomic_io.py
#   개념: Mutation Testing, Observable Behavior, Crash Durability

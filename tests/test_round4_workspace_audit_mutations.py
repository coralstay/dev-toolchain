# ---
# title: test_round4_workspace_audit_mutations
# description: workspace(models·bootstrapper·tool_installer·manifests·tool_classifier·cli) 및 audit(models·pyproject_parser·bin_auditor·readme_parser) 변이 살상 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 독립 변이 감사에서 적발된 workspace/models.py(66.67%), audit/models.py(0%),
#   workspace 안전·보안·원자성 가드 9건, pyproject_parser.py 비등가 변이 8건, bin_auditor.py 비등가 변이 4건,
#   readme_parser.py Enum 섹션 전환 및 PEP 562 하위 호환 별칭을 결정론적 단위 테스트로 봉인한다.
#   참고 도서·표준: Papadakis et al. Mutation Testing Advances(DOI: 10.1016/bs.adcom.2018.03.015),
#   ISO/IEC/IEEE 29119-4:2021, ISTQB CTFL v4.0.1 §4.3.2,
#   유닛 테스팅 단위 테스트(Vladimir Khorikov Ch.4-5), 레거시코드활용전략(Michael Feathers),
#   Building Evolutionary Architectures(Neal Ford FF-01~FF-06), CWE-88, POSIX.1-2024 Guideline 10.
# [동작] 입력: 격리 임시 워크스페이스·매니페스트·심링크·인라인 TOML 픽스처·스파이 →
#   처리: _TextEnum.__str__·probe_homebrew_prefix·force=False 보호·git `--`/GIT_TERMINAL_PROMPT·
#   write_manifest_file 심링크/권한/락·find_repo strict·dry-run 배너·TOML 폴백 동치성·bin 감사 검증 →
#   출력: 순수 stdlib unittest 통과 여부
# [확인] `python3 -B -m unittest tests/test_round4_workspace_audit_mutations.py` 및
#   `mut-audit.py --sandbox shadow --min-score 85 --no-coverage-guided` 전 대상 모듈 통과로 검증한다.
# [한계] 실제 시스템 Homebrew·git 원격·~/githubs 본경로는 건드리지 않고 임시 격리 환경에서만 실행한다.
"""Mutation-killing regression tests for toolchain.workspace and toolchain.audit modules."""

from __future__ import annotations

import contextlib
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from toolchain.audit import (  # noqa: E402
    bin_auditor,
    pyproject_parser,
    readme_parser,
)
from toolchain.audit import models as audit_models  # noqa: E402
from toolchain.workspace import (  # noqa: E402
    bootstrapper,
    capturer,
    cli,
    linker,
    manifests,
    presenter,
    tool_classifier,
    tool_installer,
)
from toolchain.workspace import models as workspace_models  # noqa: E402

import workspace as workspace_facade  # noqa: E402

try:
    import tomllib
except ImportError:  # pragma: no cover - Python < 3.11
    tomllib = None  # type: ignore[assignment]


def _make_workspace_context(base_dir: Path) -> workspace_models.WorkspaceContext:
    home_dir = base_dir / "home"
    workspace_root = home_dir / "githubs"
    manifest_dir = base_dir / "manifest"
    brew_prefix = base_dir / "brew"
    for directory in (home_dir, workspace_root, manifest_dir, brew_prefix):
        directory.mkdir(parents=True, exist_ok=True)
    env_vars = {
        "HOME": str(home_dir),
        "WORKSPACE_ROOT": str(workspace_root),
        "WORKSPACE_MANIFEST_DIR": str(manifest_dir),
        "HOMEBREW_PREFIX": str(brew_prefix),
        "WORKSPACE_OWNER_PATTERNS": f"{base_dir / 'remotes'}/",
        "WORKSPACE_TOOLCHAIN_INSTALL": str(base_dir / "install.sh"),
        "TOOL_VERSIONS_FILE": str(base_dir / ".tool-versions"),
    }
    with mock.patch.dict(os.environ, env_vars):
        return workspace_models.WorkspaceContext()


class TestWorkspaceAndAuditModelMutations(unittest.TestCase):  # ---- 1
    """Kill all surviving mutants in workspace/models.py, audit/models.py, and legacy exports."""

    def test_text_enum_str_and_workspace_constants_and_context_accessors(self) -> None:
        """Verify str() on all workspace/audit _TextEnum subclasses, timeout constants, and accessors."""
        enum_cases = (
            (workspace_models.RepoState.OK, "OK"),
            (workspace_models.RepoState.WRONG_REMOTE, "WRONG-REMOTE"),
            (workspace_models.LinkState.NOT_A_LINK, "NOT-A-LINK"),
            (workspace_models.LinkState.WRONG_TARGET, "WRONG-TARGET"),
            (workspace_models.ToolState.WRONG_PROVIDER, "WRONG-PROVIDER"),
            (audit_models.AuditFindingCode.UNREGISTERED, "UNREGISTERED"),
            (audit_models.AuditFindingCode.SYSTEM_SHADOW, "SYSTEM_SHADOW"),
            (audit_models.CandidateKind.PYPROJECT, "pyproject"),
            (audit_models.CandidateKind.OSS, "oss"),
        )
        for member, expected_text in enum_cases:
            self.assertEqual(str(member), expected_text)
            self.assertEqual(f"{member}", expected_text)

        self.assertEqual(workspace_models.PROBE_TIMEOUT_SECONDS, 15)
        self.assertEqual(workspace_models.DEFAULT_GIT_TIMEOUT, 300)
        self.assertEqual(workspace_models.DEFAULT_TOOLS_TIMEOUT, 3600)
        self.assertEqual(workspace_models.REPO_SCAN_MAX_DEPTH, 3)

        tool_row = workspace_models.Tool("ruff", "brew", "ruff", "", "ruff\tbrew\truff")
        prereq_row = workspace_models.Tool("git", "prereq", "xcode-clt", "check: which git", "")
        self.assertEqual(tool_row.command, "ruff")
        self.assertEqual(tool_row.cmd, "ruff")
        self.assertFalse(tool_row.is_prereq)
        self.assertTrue(prereq_row.is_prereq)
        with self.assertRaises(AttributeError):
            getattr(tool_row, "nonexistent_tool_attr")

        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            context = _make_workspace_context(base_dir)
            self.assertEqual(context.repo_root, context.to_paths().repo_root)
            self.assertEqual(context.global_tool_versions, str(base_dir / ".tool-versions"))
            self.assertEqual(context.owner_patterns, (f"{base_dir / 'remotes'}/",))
            self.assertEqual(context.toolchain_install, str(base_dir / "install.sh"))
            self.assertEqual(context.base("githubs"), context.root)
            self.assertEqual(context.base("home"), context.home)
            self.assertEqual(context.to_manifest(os.path.join(context.home, "sub")), "~/sub")
            self.assertEqual(context.from_manifest("~/sub"), os.path.join(context.home, "sub"))
            with mock.patch.dict(os.environ, {"HOMEBREW_PREFIX": str(base_dir / "brew")}):
                self.assertEqual(context.brew_prefix(), os.path.realpath(str(base_dir / "brew")))
                self.assertEqual(context.brew_prefix(), os.path.realpath(str(base_dir / "brew")))
            uv_custom = base_dir / "custom-uv"
            uv_custom.mkdir()
            with mock.patch.dict(os.environ, {"UV_TOOL_DIR": str(uv_custom)}):
                self.assertEqual(context.uv_tool_dir(), os.path.realpath(str(uv_custom)))
            context.repo_root = str(base_dir / "custom-repo")
            context.global_tool_versions = str(base_dir / "custom.tool-versions")
            self.assertEqual(context.repo_root, str(base_dir / "custom-repo"))
            self.assertEqual(context.global_tool_versions, str(base_dir / "custom.tool-versions"))

    def test_probe_homebrew_prefix_without_env_override(self) -> None:
        """Cover probe_homebrew_prefix returncode==0, returncode!=0, TimeoutExpired, and missing brew."""
        with tempfile.TemporaryDirectory() as temp_dir:
            brew_dir = Path(temp_dir) / "opt-homebrew"
            brew_dir.mkdir()
            clean_env = {key: value for key, value in os.environ.items() if key != "HOMEBREW_PREFIX"}

            ok_result = subprocess.CompletedProcess(["brew", "--prefix"], 0, stdout=f"{brew_dir}\n", stderr="")
            bad_result = subprocess.CompletedProcess(["brew", "--prefix"], 1, stdout=f"{brew_dir}\n", stderr="err")

            with mock.patch.dict(os.environ, clean_env, clear=True), mock.patch.object(
                workspace_models.shutil, "which", return_value="/opt/homebrew/bin/brew"
            ):
                with mock.patch.object(workspace_models, "run_captured", return_value=ok_result):
                    self.assertEqual(workspace_models.probe_homebrew_prefix(), os.path.realpath(str(brew_dir)))
                with mock.patch.object(workspace_models, "run_captured", return_value=bad_result):
                    self.assertIsNone(workspace_models.probe_homebrew_prefix())
                with mock.patch.object(
                    workspace_models,
                    "run_captured",
                    side_effect=subprocess.TimeoutExpired(["brew", "--prefix"], 15),
                ):
                    self.assertIsNone(workspace_models.probe_homebrew_prefix())

            with mock.patch.dict(os.environ, clean_env, clear=True), mock.patch.object(
                workspace_models.shutil, "which", return_value=None
            ):
                self.assertIsNone(workspace_models.probe_homebrew_prefix())
            with mock.patch.dict(
                os.environ, {**clean_env, "HOMEBREW_PREFIX": str(brew_dir)}, clear=True
            ), mock.patch.object(workspace_models.shutil, "which", return_value=None):
                self.assertEqual(workspace_models.probe_homebrew_prefix(), os.path.realpath(str(brew_dir)))

    def test_legacy_workspace_module_getattr_exports(self) -> None:
        """Verify PEP 562 backward-compatible cmd_* and Ctx exports resolve identically and reject typos."""
        legacy_pairs = (
            (bootstrapper, "cmd_bootstrap", bootstrapper.run_bootstrap),
            (capturer, "cmd_capture", capturer.run_capture),
            (capturer, "cmd_tools_capture", capturer.run_tools_capture),
            (cli, "cmd_tools", cli.run_tools),
            (linker, "cmd_link", linker.run_link),
            (presenter, "cmd_owner", presenter.run_owner),
            (presenter, "cmd_status", presenter.run_status),
            (presenter, "cmd_tools_status", presenter.run_tools_status),
            (presenter, "cmd_tools_audit", presenter.run_tools_audit),
            (tool_installer, "cmd_tools_install", tool_installer.run_tools_install),
            (workspace_facade, "Ctx", workspace_facade.WorkspaceContext),
        )
        for module_obj, legacy_name, canonical_obj in legacy_pairs:
            self.assertIs(getattr(module_obj, legacy_name), canonical_obj)
            with self.assertRaises(AttributeError):
                getattr(module_obj, "nonexistent_legacy_symbol")


class TestWorkspaceSafetyAndSecurityGuards(unittest.TestCase):
    """Kill all 9 surviving safety, security, and atomicity guards in toolchain/workspace."""

    def test_bootstrap_and_tools_install_do_not_force_overwrite_wrong_target_links(self) -> None:
        """Both run_bootstrap and run_tools_install must invoke run_link with force=False (TASK-176 B2)."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            context = _make_workspace_context(base_dir)
            bin_dir = Path(context.root) / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            wrong_link = bin_dir / "demo"
            os.symlink("../other/wrong.sh", wrong_link)
            (Path(context.manifest_dir) / "repos.tsv").write_text("", encoding="utf-8")
            (Path(context.manifest_dir) / "links.tsv").write_text(
                "githubs\tbin/demo\t../dev-tools/expected.sh\n", encoding="utf-8"
            )
            (Path(context.manifest_dir) / "tools.tsv").write_text("", encoding="utf-8")

            with contextlib.redirect_stdout(io.StringIO()):
                boot_code = bootstrapper.run_bootstrap(context, dry_run=False)
            self.assertEqual(boot_code, 1)
            self.assertEqual(os.readlink(wrong_link), "../other/wrong.sh")

            with contextlib.redirect_stdout(io.StringIO()):
                install_code = tool_installer.run_tools_install(context, dry_run=False)
            self.assertEqual(install_code, 1)
            self.assertEqual(os.readlink(wrong_link), "../other/wrong.sh")

    def test_clone_repository_passes_double_dash_and_disables_git_terminal_prompt(self) -> None:
        """clone_repository must pass '--' before remote_url and set GIT_TERMINAL_PROMPT=0."""
        captured_calls: list[tuple[list[str], dict[str, str] | None]] = []

        def fake_run_bounded(
            argv: list[str],
            timeout_seconds: float,
            *,
            env: dict[str, str] | None = None,
            cwd: str | None = None,
        ) -> str | None:
            del timeout_seconds, cwd
            captured_calls.append((list(argv), dict(env) if env is not None else None))
            return None

        remote_url = "https://github.com/coralstay/sample.git"
        with mock.patch.object(bootstrapper, "run_bounded", side_effect=fake_run_bounded):
            failure = bootstrapper.clone_repository(remote_url, "/tmp/dest-demo", 30.0)
        self.assertIsNone(failure)
        self.assertEqual(len(captured_calls), 1)
        recorded_argv, recorded_env = captured_calls[0]
        dash_index = recorded_argv.index("--")
        self.assertEqual(recorded_argv[dash_index + 1], remote_url)
        assert recorded_env is not None
        self.assertEqual(recorded_env.get("GIT_TERMINAL_PROMPT"), "0")

    def test_write_manifest_file_preserves_symlink_mode_and_uses_lock(self) -> None:
        """write_manifest_file must follow symlinks, preserve mode 0640, and pass use_lock=True."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            real_manifest = base_dir / "real.tsv"
            real_manifest.write_text("old\n", encoding="utf-8")
            os.chmod(real_manifest, 0o640)
            link_manifest = base_dir / "link.tsv"
            os.symlink(str(real_manifest), link_manifest)

            observed_kwargs: list[dict[str, object]] = []
            orig_atomic_write = manifests.atomic_write_text

            def spy_atomic_write(target_path: str, content: str, **kwargs: object) -> None:
                observed_kwargs.append(dict(kwargs))
                orig_atomic_write(target_path, content, **kwargs)  # type: ignore[arg-type]

            with mock.patch.object(manifests, "atomic_write_text", side_effect=spy_atomic_write), contextlib.redirect_stdout(
                io.StringIO()
            ):
                manifests.write_manifest_file(str(link_manifest), "new\n", dry_run=False)

            self.assertTrue(link_manifest.is_symlink())
            self.assertEqual(real_manifest.read_text(encoding="utf-8"), "new\n")
            self.assertEqual(stat.S_IMODE(real_manifest.stat().st_mode), 0o640)
            self.assertEqual(
                observed_kwargs,
                [{"follow_symlink": True, "preserve_mode": True, "use_lock": True}],
            )

    def test_find_repo_strict_root_boundary_and_cli_dry_run_banner(self) -> None:
        """find_repo rejects workspace_root/.git as repo '.'; CLI dry-run banner matches mutating tools."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            context = _make_workspace_context(base_dir)
            (Path(context.root) / ".git").mkdir()
            top_script = Path(context.root) / "root-script.sh"
            top_script.write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertIsNone(tool_classifier.find_repo(str(top_script), context.root))

            (Path(context.manifest_dir) / "links.tsv").write_text("", encoding="utf-8")
            (Path(context.manifest_dir) / "tools.tsv").write_text("", encoding="utf-8")
            cli_env = {
                "HOME": context.home,
                "WORKSPACE_ROOT": context.root,
                "WORKSPACE_MANIFEST_DIR": context.manifest_dir,
                "HOMEBREW_PREFIX": str(base_dir / "brew"),
            }

            install_out = io.StringIO()
            with mock.patch.dict(os.environ, cli_env), contextlib.redirect_stdout(install_out):
                install_code = cli.main(["tools", "install", "--dry-run"])
            self.assertEqual(install_code, 0)
            self.assertIn("(dry-run: 아무것도 바꾸지 않습니다)", install_out.getvalue())

            status_out = io.StringIO()
            with mock.patch.dict(os.environ, cli_env), contextlib.redirect_stdout(status_out):
                status_code = cli.main(["tools", "--dry-run"])
            self.assertEqual(status_code, 0)
            self.assertNotIn("(dry-run: 아무것도 바꾸지 않습니다)", status_out.getvalue())


class TestAuditParserAndBinAuditorMutations(unittest.TestCase):
    """Kill surviving non-equivalent mutants in pyproject_parser.py, bin_auditor.py, readme_parser.py."""

    def test_pyproject_fallback_parser_parity_on_8_edge_cases(self) -> None:
        """Verify fallback TOML parser matches tomllib on all 8 mutation-surviving edge inputs."""
        cases: tuple[tuple[str, dict[str, str], bool], ...] = (
            ('[project.scripts!\nfoo = "a:b"\n', {}, False),
            ('[project]\nscripts = {foo="m:n"}\n', {"foo": "m:n"}, True),
            ('[project]\nscripts = { meta = { x = 1 }, b = "m:n" }\n', {"b": "m:n"}, True),
            ('[project]\nscripts = { a = """x"y, z""", b = "m:n" }\n', {"a": 'x"y, z', "b": "m:n"}, True),
            ('[project]\nscripts = { a = """m:n""" GARBAGE }\n', {}, False),
            ('[project]\nscripts = { a = "m:n"!\n', {}, False),
            ("[project.scripts]\nfoo = ''\n", {"foo": ""}, True),
            ('[project.scripts]\n\'foo\' = "a:b"\n', {"foo": "a:b"}, True),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            for index, (toml_text, expected, valid_toml) in enumerate(cases):
                pyproject_path = base_dir / f"case_{index}.toml"
                pyproject_path.write_text(toml_text, encoding="utf-8")
                actual = pyproject_parser.parse_pyproject_scripts_fallback(str(pyproject_path))
                self.assertEqual(actual, expected, f"case {index} failed for {toml_text!r}")
                if tomllib is not None and valid_toml:
                    loaded = tomllib.loads(toml_text)
                    raw_scripts = loaded.get("project", {}).get("scripts", {})
                    expected_tomllib = {
                        key: value for key, value in raw_scripts.items() if isinstance(value, str)
                    }
                    self.assertEqual(actual, expected_tomllib)

    def test_bin_auditor_none_abs_path_realpath_strict_and_shadow_dedup(self) -> None:
        """Cover abs_path=None safety, symlinked target realpath, strict repo root, and single SYSTEM_SHADOW."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            workspace_root = base_dir / "githubs"
            bin_dir = workspace_root / "bin"
            repo_dir = workspace_root / "dev-tools" / "demo"
            external_dir = base_dir / "external"
            for directory in (bin_dir, repo_dir, external_dir):
                directory.mkdir(parents=True, exist_ok=True)

            # 1) Candidate(..., abs_path=None) must return False without TypeError
            empty_index = bin_auditor.BinLinkIndex({}, set(), set())
            repo_cand_none = audit_models.Candidate(
                audit_models.CandidateKind.REPO.value, "dev-tools/demo/run.py", "dev-tools/demo", "run.py", abs_path=None
            )
            oss_cand_none = audit_models.Candidate(
                audit_models.CandidateKind.OSS.value, "tool-x", "opensource/in-use/tool-x", "tool-x", abs_path=None
            )
            self.assertFalse(bin_auditor.is_candidate_in_bin(repo_cand_none, str(workspace_root), empty_index))
            self.assertFalse(bin_auditor.is_candidate_in_bin(oss_cand_none, str(workspace_root), empty_index))

            # 2) Existing symlink target outside lexical repo path whose realpath IS inside repo
            real_entry = repo_dir / "entry.py"
            real_entry.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            external_hop = external_dir / "hop.py"
            os.symlink(str(real_entry), external_hop)
            self.assertTrue(
                bin_auditor._is_target_within_repo(str(external_hop), str(workspace_root), "dev-tools/demo")
            )
            # 3) Target equal to repo_abs itself must return False (strict=True)
            self.assertFalse(
                bin_auditor._is_target_within_repo(str(repo_dir), str(workspace_root), "dev-tools/demo")
            )

            # 4) Command present in TWO system_bin_dirs emits exactly ONE SYSTEM_SHADOW finding
            sys_dir_one = base_dir / "sys1"
            sys_dir_two = base_dir / "sys2"
            for sys_dir in (sys_dir_one, sys_dir_two):
                sys_dir.mkdir()
                (sys_dir / "dup-tool").write_text("#!/bin/sh\n", encoding="utf-8")
            os.symlink(str(real_entry), bin_dir / "dup-tool")
            report = bin_auditor.audit_workspace_bins(
                str(workspace_root),
                ["dev-tools/demo"],
                str(base_dir / "missing-ignore.tsv"),
                system_bin_dirs=(str(sys_dir_one), str(sys_dir_two)),
            )
            shadow_findings = [
                finding
                for finding in report.findings
                if finding.code == audit_models.AuditFindingCode.SYSTEM_SHADOW
            ]
            self.assertEqual(len(shadow_findings), 1)
            self.assertEqual(shadow_findings[0].key, "dup-tool")

    def test_readme_parser_section_transitions_and_missing_or_bad_files(self) -> None:
        """Verify readme_parser Enum section transitions ignore non-2/3 headings and handle errors."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            self.assertIsNone(readme_parser.parse_bin_readme_commands(str(base_dir / "absent.md")))

            bad_utf8 = base_dir / "bad.md"
            bad_utf8.write_bytes(b"\xff\xfe")
            self.assertIsNone(readme_parser.parse_bin_readme_commands(str(bad_utf8)))

            readme_file = base_dir / "README.md"
            readme_file.write_text(
                "## 1. Intro\n| `ignored-1` | no |\n"
                "## 2. Custom\n| `alpha` | ok |\n"
                "## 4. Reset\n| `ignored-4` | no |\n`ignored-bt`\n"
                "## 3. OSS\n`beta` `gamma`\nplain line `not-collected`\n",
                encoding="utf-8",
            )
            self.assertEqual(
                readme_parser.parse_bin_readme_commands(str(readme_file)),
                {"alpha", "beta", "gamma"},
            )


if __name__ == "__main__":
    unittest.main()

# ======== 노트 ========
# 1 워크스페이스·감사 도메인 변이 감사 85%+ 및 9대 보안·안전 가드 고정
#   설명: Papadakis et al.(2019) 변이 테스트와 Khorikov(Ch.4-5) 계약 검증에 따라
#   workspace/audit 모델·가드·TOML 폴백 파서·bin 감사기·README Enum 섹션 파서를 검증한다.
#   관련: scripts/toolchain/workspace/, scripts/toolchain/audit/
#   개념: Mutation Testing, Fail-Closed, Differential Oracle

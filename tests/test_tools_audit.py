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
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
WORKSPACE_PY = SCRIPTS_DIR / "workspace.py"
INSTALL_SH = REPO_ROOT / "install.sh"
SYSTEM_PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import tools_audit
from toolchain.audit import bin_auditor, candidate_discovery, pyproject_parser, readme_parser
from toolchain.audit import models as audit_models
from toolchain.core.errors import ManifestError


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
    for git_command in (
        ["git", "-C", str(repo_dir), "init", "-b", "main"],
        ["git", "-C", str(repo_dir), "add", "-A"],
        ["git", "-C", str(repo_dir), "commit", "--no-gpg-sign", "-m", "init"],
    ):
        result = subprocess.run(git_command, env=env, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"git failed: {git_command} -> {result.stderr}")


class TestToolsAudit(unittest.TestCase):
    def _setup_fixture_repos(self) -> None:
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

    def _setup_fixture_links_and_manifests(self) -> None:
        os.symlink("../dev-tools/alpha/.venv/bin/alpha-cli", self.bin_dir / "alpha-cli")
        os.symlink("../dev-tools/alpha/alpha-root.py", self.bin_dir / "alpha-root")
        os.symlink("../dev-tools/beta/bin/beta-tool", self.bin_dir / "beta-tool")
        os.symlink("../opensource/in-use/demo-oss/current/bin/demo-oss", self.bin_dir / "demo-oss")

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

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.root = self.home / "githubs"
        self.manifest = self.base / "manifest"
        self.bin_dir = self.root / "bin"
        for directory in (self.home, self.root, self.manifest, self.bin_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self._setup_fixture_repos()
        self._setup_fixture_links_and_manifests()
        self.sub_env = dict(os.environ)
        self.sub_env.update(
            HOME=str(self.home),
            WORKSPACE_ROOT=str(self.root),
            WORKSPACE_MANIFEST_DIR=str(self.manifest),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_clean_workspace_passes_via_cli_on_system_python39(self) -> None:
        python_result = subprocess.run(
            [SYSTEM_PYTHON, str(WORKSPACE_PY), "tools", "audit"],
            env=self.sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(python_result.returncode, 0, msg=python_result.stdout + python_result.stderr)
        self.assertIn("OK", python_result.stdout)

        shell_result = subprocess.run(
            ["sh", str(INSTALL_SH), "workspace", "tools", "audit"],
            env=self.sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(shell_result.returncode, 0, msg=shell_result.stdout + shell_result.stderr)

    def test_catches_unregistered_candidates_across_all_sources(self) -> None:
        clean_rep = tools_audit.audit_workspace_bins(
            str(self.root),
            ["bin", "dev-tools/alpha", "dev-tools/beta"],
            str(self.ignore_file),
        )
        self.assertEqual(clean_rep.registered_count, 4)
        self.assertEqual(clean_rep.ignored_count, 3)

        self.ignore_file.write_text("# empty\n", encoding="utf-8")
        _, findings, registered_count, ignored_count = tools_audit.audit_workspace_bins(
            str(self.root),
            ["bin", "dev-tools/alpha", "dev-tools/beta"],
            str(self.ignore_file),
        )
        self.assertEqual(registered_count, 4)
        self.assertEqual(ignored_count, 0)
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

    def test_candidate_discovery_security_boundaries(self) -> None:
        """Kill non-equivalent mutants in candidate_discovery.py."""
        self.assertIsNone(candidate_discovery._extract_git_exec_candidate(""))
        self.assertIsNone(candidate_discovery._extract_git_exec_candidate("100755 deadbeef 0 no_tab_here"))
        self.assertEqual(
            candidate_discovery._extract_git_exec_candidate("100755 deadbeef 0\tbin/tab\tname"),
            "bin/tab\tname",
        )
        self.assertIsNone(candidate_discovery._extract_git_exec_candidate("100644 deadbeef 0\troot.sh"))
        self.assertIsNone(candidate_discovery._extract_git_exec_candidate("100755 deadbeef 0\told.sh.bak"))
        self.assertIsNone(candidate_discovery._extract_git_exec_candidate("100755 deadbeef 0\tbin/sub/tool"))
        self.assertIsNone(candidate_discovery._extract_git_exec_candidate("100755 deadbeef 0\tscripts/helper.sh"))
        self.assertEqual(candidate_discovery._extract_git_exec_candidate("100755 deadbeef 0\tbin/ok"), "bin/ok")
        self.assertEqual(candidate_discovery._extract_git_exec_candidate("100755 deadbeef 0\troot-cli"), "root-cli")

        nested_repo = self.root / "dev-tools" / "gamma"
        _make_exec(nested_repo / "bin" / "top-tool")
        _make_exec(nested_repo / "bin" / "sub" / "nested-tool")
        _make_exec(nested_repo / "scripts" / "helper.sh")
        _git_commit_all(nested_repo)
        self.assertEqual(candidate_discovery.list_repo_exec_candidates(str(nested_repo)), ["bin/top-tool"])

        with mock.patch.object(
            candidate_discovery,
            "run_captured",
            return_value=subprocess.CompletedProcess(["git"], 128, "", "fatal"),
        ):
            self.assertIsNone(candidate_discovery._list_git_exec_candidates(str(nested_repo)))
            self.assertEqual(candidate_discovery.list_repo_exec_candidates(str(nested_repo)), ["bin/top-tool"])
        with mock.patch.object(candidate_discovery, "run_captured", side_effect=OSError("no git")):
            self.assertIsNone(candidate_discovery._list_git_exec_candidates(str(nested_repo)))
            self.assertEqual(candidate_discovery.list_repo_exec_candidates(str(nested_repo)), ["bin/top-tool"])

        nongit = self.root / "dev-tools" / "nongit"
        ext_bin = self.base / "ext-bin"
        _make_exec(ext_bin / "external-cli")
        _make_exec(nongit / "real.sh")
        _make_exec(nongit / "skip.sh.bak")
        os.symlink(str(ext_bin), nongit / "bin")
        os.symlink(str(ext_bin / "external-cli"), nongit / "sym-cli")
        self.assertEqual(candidate_discovery.list_repo_exec_candidates(str(nongit)), ["real.sh"])
        self.assertEqual(candidate_discovery._discover_repo_candidates(str(self.root), "dev-tools/does-not-exist"), [])
        self.assertEqual(candidate_discovery._safe_listdir(str(self.base / "no-such-dir")), [])

    def test_oss_discovery_and_readme_parser_security_boundaries(self) -> None:
        """Kill non-equivalent mutants in @oss discovery and readme_parser.py."""
        oss2_bin = self.root / "opensource" / "in-use" / "second-oss" / "current" / "bin"
        _make_exec(oss2_bin / "demo-oss")
        _make_exec(oss2_bin / ".hidden-cli")
        _make_exec(oss2_bin / "legacy.bak")
        (oss2_bin / "subdir").mkdir(parents=True)
        _make_exec(oss2_bin / "unique-oss")
        oss_cands = candidate_discovery._discover_oss_candidates(str(self.root))
        oss_keys = [c.key for c in oss_cands]
        self.assertEqual(oss_keys.count("demo-oss"), 1)
        self.assertIn("unique-oss", oss_keys)
        self.assertNotIn(".hidden-cli", oss_keys)
        self.assertNotIn("legacy.bak", oss_keys)
        self.assertNotIn("subdir", oss_keys)
        self.assertEqual(candidate_discovery._discover_oss_candidates(str(self.base / "no-oss-root")), [])

        bad_readme = self.base / "bad-README.md"
        bad_readme.write_bytes(b"\xff\xfe")
        self.assertIsNone(readme_parser.parse_bin_readme_commands(str(bad_readme)))
        self.assertIsNone(readme_parser.parse_bin_readme_commands(str(self.base / "missing-README.md")))
        (self.bin_dir / "README.md").write_bytes(b"\xff\xfe")
        corrupt_findings = bin_auditor._audit_readme_sync(str(self.root), {"a": "/a"})
        self.assertEqual([finding.code for finding in corrupt_findings], ["README_UNREADABLE"])

        prose_readme = self.base / "prose-README.md"
        prose_readme.write_text(
            "# `title-ignored`\n"
            "## 1. Intro with `sec1-ignored`\n"
            "`not-sec3`\n"
            "## 2. Commands\n"
            "| `cmd-a` | target |\n"
            "Not a table row `prose-in-sec2`\n"
            "## 3. OSS\n"
            "Prose line mentioning `prose-in-sec3` must not be scraped\n"
            "`oss-a`, `oss-b`\n"
            "## 4. Appendix\n"
            "`sec4-ignored`\n",
            encoding="utf-8",
        )
        self.assertEqual(readme_parser.parse_bin_readme_commands(str(prose_readme)), {"cmd-a", "oss-a", "oss-b"})

        self.assertEqual(readme_parser.load_tools_ignore(str(self.base / "no-ignore.tsv")), {})
        bad_kind = self.base / "bad-kind.tsv"
        bad_kind.write_text("unknown\tx\treason\n", encoding="utf-8")
        with self.assertRaises(ManifestError):
            readme_parser.load_tools_ignore(str(bad_kind))
        dup_ignore = self.base / "dup-ignore.tsv"
        dup_ignore.write_text("oss\tx\tr1\noss\tx\tr2\n", encoding="utf-8")
        with self.assertRaises(ManifestError):
            readme_parser.load_tools_ignore(str(dup_ignore))

    def test_pyproject_parser_valid_tables_and_sections(self) -> None:
        """Kill non-equivalent mutants in pyproject_parser.py for valid inline tables and sections."""
        with tempfile.TemporaryDirectory() as temp_dir:
            pyproject_file = Path(temp_dir) / "pyproject.toml"
            self.assertEqual(pyproject_parser.parse_pyproject_scripts(str(Path(temp_dir) / "missing.toml")), {})
            self.assertEqual(pyproject_parser.parse_pyproject_scripts_fallback(str(Path(temp_dir) / "missing.toml")), {})
            for bad_doc in (
                "[project\nbroken",
                'project = "not-a-table"\n',
                '[[project]]\nname = "arr"\n',
                '[project]\nscripts = "not-a-table"\n',
                '[project]\nscripts = ["a", "b"]\n',
            ):
                pyproject_file.write_text(bad_doc, encoding="utf-8")
                self.assertEqual(pyproject_parser.parse_pyproject_scripts(str(pyproject_file)), {}, msg=bad_doc)

            inline_toml = (
                '[project]\nname = "demo"\ndescription = """\n[project.scripts]\nfake = "never:run"\n"""\n'
                'keywords = [\n  "a", ["b", "c"],\n]\n'
                'scripts = { inl1 = "pkg:a\\tb", inl2 = \'pkg:c\\td\', '
                'inl3 = """p:\\"q\\\\r""", inl4 = \'\'\'p:\\"q\\\\r\'\'\', num = 42, arr = [1, 2] }\n'
            )
            pyproject_file.write_text(inline_toml, encoding="utf-8")
            inl_fb = pyproject_parser.parse_pyproject_scripts_fallback(str(pyproject_file))
            self.assertEqual(inl_fb, pyproject_parser.parse_pyproject_scripts(str(pyproject_file)))
            self.assertEqual(inl_fb["inl1"], "pkg:a\tb")
            self.assertEqual(inl_fb["inl2"], "pkg:c\\td")
            self.assertEqual(inl_fb["inl3"], 'p:"q\\r')
            self.assertEqual(inl_fb["inl4"], 'p:\\"q\\\\r')
            self.assertNotIn("fake", inl_fb)
            self.assertNotIn("num", inl_fb)

            section_toml = (
                '[project."scripts"] # comment\n'
                '"quoted-key" = "mod:fn#notcomment" # trailing\n'
                '\'lit-key\' = \'mod:raw\\nval\'\n'
                'ml-basic = """\\\n  mod:basic\\\\esc\\"ok\\t\'\'\'\n""" # end comment\n'
                'ml-lit = \'\'\'mod:lit\\\n  \\\\stay\'\'\'\n'
                'flag = true\ncount = 123\nnested = [1, 2]\n\n[[tool.other]]\nignored = "x:y"\n'
            )
            pyproject_file.write_text(section_toml, encoding="utf-8")
            fallback_result = pyproject_parser.parse_pyproject_scripts_fallback(str(pyproject_file))
            public_result = pyproject_parser.parse_pyproject_scripts(str(pyproject_file))
            self.assertEqual(fallback_result, public_result)
            self.assertEqual(fallback_result["quoted-key"], "mod:fn#notcomment")
            self.assertEqual(fallback_result["lit-key"], "mod:raw\\nval")
            self.assertEqual(fallback_result["ml-basic"], 'mod:basic\\esc"ok\t\'\'\'\n')
            self.assertEqual(fallback_result["ml-lit"], "mod:lit\\\n  \\\\stay")
            self.assertNotIn("flag", fallback_result)

            pyproject_file.write_text('[project.scripts]\nkeep = "a:b"\n[project]\nscripts = {}\n', encoding="utf-8")
            self.assertEqual(pyproject_parser.parse_pyproject_scripts_fallback(str(pyproject_file)), {"keep": "a:b"})

    def test_pyproject_parser_fail_closed_and_helpers(self) -> None:
        """Kill non-equivalent mutants in pyproject_parser.py fail-closed branches and helpers."""
        with tempfile.TemporaryDirectory() as temp_dir:
            pyproject_file = Path(temp_dir) / "pyproject.toml"
            prefix = '[project.scripts]\nkeep = "pkg:main"\n'
            malformed_suffixes = (
                "[bad..header]\n",
                "[[unbalanced]\n",
                "[unbalanced]]\n",
                "[]\n",
                "[a.]\n",
                "[a b]\n",
                '["unclosed]\n',
                "not_an_assignment\n",
                "123 = \n",
                'bad = "unclosed\n',
                "bad = 'unclosed\n",
                'bad = "ok" trailing\n',
                'bad = """ok""" trailing\n',
                'bad = """\nopen\n""" trailing\n',
                'bad = """\nunclosed at eof\n',
                "bad = unknown_bare_val\n",
                "[project]\nscripts = { bad }\n",
                '[project]\nscripts = { a = "unclosed }\n',
                "[project]\nscripts = { unclosed\n",
                '[project]\nscripts = { a = 1, b = "ok" extra }\n',
            )
            for suffix in malformed_suffixes:
                pyproject_file.write_text(prefix + suffix, encoding="utf-8")
                self.assertEqual(
                    pyproject_parser.parse_pyproject_scripts_fallback(str(pyproject_file)),
                    {},
                    msg=f"Fail-closed broken for suffix: {suffix!r}",
                )

            pyproject_file.write_text('[project.scripts]\ncli = "pkg:main"\n', encoding="utf-8")
            with mock.patch.dict(sys.modules, {"tomllib": None}):
                self.assertEqual(pyproject_parser.parse_pyproject_scripts(str(pyproject_file)), {"cli": "pkg:main"})

            self.assertEqual(pyproject_parser._unescape_double_quoted(r"\b\t\n\f\r\"\\\z"), "\b\t\n\f\r\"\\z")
            self.assertEqual(pyproject_parser._unescape_double_quoted("abc\\"), "abc\\")
            self.assertIsNone(pyproject_parser._parse_quoted_token(""))
            self.assertIsNone(pyproject_parser._parse_quoted_token("bare"))
            self.assertIsNone(pyproject_parser._parse_triple_quoted_inline('"single"'))
            self.assertIsNone(pyproject_parser._split_key_assignment(""))
            self.assertIsNone(pyproject_parser._split_key_assignment('"unclosed = 1'))
            self.assertIsNone(pyproject_parser._split_key_assignment('"k" no_eq'))
            self.assertIsNone(pyproject_parser._split_key_assignment("bad key = 1"))
            self.assertIsNone(pyproject_parser._split_key_assignment("k =   "))

    def _assert_legacy_candidate_matching(
        self,
        empty_root: Path,
        ext_target: Path,
        populated_index: audit_models.BinLinkIndex,
    ) -> None:
        cand_py = audit_models.Candidate("pyproject", "repo-a:abs-cmd", "repo-a", "src", str(ext_target))
        cand_py_other = audit_models.Candidate("pyproject", "repo-a2:abs-cmd", "repo-a2", "src", str(ext_target))
        cand_repo = audit_models.Candidate("repo", "repo-a/cli.sh", "repo-a", "src", str(ext_target))
        cand_repo_miss = audit_models.Candidate("repo", "repo-a/missing.sh", "repo-a", "src", "")
        cand_oss = audit_models.Candidate("oss", "abs-cmd", "repo-a", "src", str(ext_target))
        cand_oss_by_real = audit_models.Candidate("oss", "renamed-oss", "other-pkg", "src", str(ext_target))
        cand_oss_miss = audit_models.Candidate("oss", "no-oss", "other-pkg", "src", "")
        cand_unknown = audit_models.Candidate("unknown", "x", "repo-a", "src", str(ext_target))
        self.assertTrue(bin_auditor.is_candidate_in_bin(cand_py, str(empty_root), populated_index.targets_by_name))
        self.assertFalse(bin_auditor.is_candidate_in_bin(cand_py_other, str(empty_root), populated_index))
        self.assertTrue(
            bin_auditor.is_candidate_in_bin(cand_repo, str(empty_root), {}, populated_index.real_target_paths, set())
        )
        self.assertTrue(bin_auditor.is_candidate_in_bin(cand_repo, str(empty_root), {}, None, {"repo-a/cli.sh"}))
        self.assertFalse(bin_auditor.is_candidate_in_bin(cand_repo_miss, str(empty_root), populated_index))
        self.assertTrue(bin_auditor.is_candidate_in_bin(cand_oss, str(empty_root), populated_index))
        self.assertTrue(bin_auditor.is_candidate_in_bin(cand_oss_by_real, str(empty_root), populated_index))
        self.assertFalse(bin_auditor.is_candidate_in_bin(cand_oss_miss, str(empty_root), populated_index))
        self.assertFalse(bin_auditor.is_candidate_in_bin(cand_unknown, str(empty_root), populated_index))

    def test_bin_auditor_chmod000_and_legacy_matching_boundaries(self) -> None:
        """Kill non-equivalent mutants in bin_auditor.py including chmod 000 bin/ and legacy API."""
        empty_root = self.base / "empty-root"
        empty_root.mkdir()
        missing_index = bin_auditor.collect_bin_links(str(empty_root))
        self.assertEqual(missing_index, audit_models.BinLinkIndex({}, set(), set()))

        locked_bin = empty_root / "bin"
        locked_bin.mkdir()
        locked_bin.chmod(0o000)
        try:
            locked_index = bin_auditor.collect_bin_links(str(empty_root))
            self.assertEqual(locked_index, audit_models.BinLinkIndex({}, set(), set()))
        finally:
            locked_bin.chmod(0o755)

        (locked_bin / "README.md").write_text("# doc\n", encoding="utf-8")
        os.symlink("/nonexistent/dangling", locked_bin / "dangling-cmd")
        ext_target = _make_exec(empty_root / "repo-a" / "cli.sh")
        os.symlink(str(ext_target), locked_bin / "abs-cmd")
        populated_index = bin_auditor.collect_bin_links(str(empty_root))
        self.assertNotIn("README.md", populated_index.targets_by_name)
        self.assertIn("dangling-cmd", populated_index.targets_by_name)
        self.assertEqual(populated_index.targets_by_name["abs-cmd"], str(ext_target))
        self.assertIn(os.path.realpath(str(ext_target)), populated_index.real_target_paths)
        self.assertIn("repo-a/cli.sh", populated_index.rel_target_paths)
        self._assert_legacy_candidate_matching(empty_root, ext_target, populated_index)

        sym_root = self.base / "sym-root"
        os.symlink(str(empty_root), sym_root)
        os.symlink(os.path.realpath(str(ext_target)), locked_bin / "real-abs-cmd")
        symlink_index = bin_auditor.collect_bin_links(str(sym_root))
        self.assertIn("repo-a/cli.sh", symlink_index.rel_target_paths)
        self.assertTrue(
            bin_auditor._is_target_within_repo(os.path.realpath(str(ext_target)), str(sym_root), "repo-a")
        )
        self.assertTrue(
            bin_auditor._is_target_within_repo(str(sym_root / "repo-a" / "not-on-disk"), str(sym_root), "repo-a")
        )


if __name__ == "__main__":
    unittest.main()

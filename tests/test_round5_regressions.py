# ---
# title: test_round5_regressions
# description: Round 5 보안·경계·Fail-Closed 19건 결함 전수 회귀 테스트 스위트(CWE-22/59/78/88/200/367/377/427/532/732)
# authors: [coralstay, antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 5 독립 검증에서 보고된 19건의 보안·경계·Fail-Closed 결함(심링크 탈출·APFS 대소문자 소유권 우회,
#   .tool-versions TOCTOU·비밀 누출, repos.tsv/links.tsv/tools.tsv 경로 순회 및 sh -c 주입, 전역 SSOT fail-open,
#   atomic_io 락 하이재킹·0777 권한 상승, asdf 옵션 주입·ANSI 노출, TSV 줄분리/주입, *.bak 격리 우회,
#   draft_handoff/asdf_current/PATH 섀도잉 fail-open, HOME PII 누출, oss_sync.sh/lib.sh/lock/cache/entrypoint 결함)
#   의 재발을 기계적으로 봉쇄한다. 참고: CWE-22/59/78/88/200/367/377/427/532/732, OWASP ASVS v5.0,
#   NIST SP 800-218 SSDF PW.1/PW.2/PW.7/PW.8, RFC 3629/3986, IANA TSV, 굳코드 배드코드, DDIA, 실용주의 프로그래머.
# [동작] 준비: tempfile.TemporaryDirectory 격리 샌드박스 → 실행: 각 결함의 PoC 공격·경계 조건 재현 →
#   단언: 모든 공격·우회가 Fail-Closed 로 차단되고 외부 파일 무수정·비밀 비노출·정상 계약 보존
# [확인] `python3 -B -m unittest tests/test_round5_regressions.py` 및 pytest 전수 통과로 검증한다.
# [한계] 실제 ~/githubs 나 네트워크를 사용하지 않으며 모든 테스트는 격리 임시 디렉터리에서 수행된다.
"""Round 5 comprehensive security and fail-closed regression tests covering all 19 findings."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import shutil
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

from runtime import (  # noqa: E402
    asdf_gateway,
    draft_handoff,
    execution_verifier,
    formatters,
    inheritance_resolver,
    patch_applier,
    patch_planner,
    signal_detector,
    tool_versions,
    version_spec,
)
from runtime import cli as runtime_cli  # noqa: E402
from runtime import errors as runtime_errors  # noqa: E402
from runtime import models as runtime_models  # noqa: E402
from toolchain.audit import (  # noqa: E402
    bin_auditor,
    candidate_discovery,
    readme_parser,
)
from toolchain.core import (  # noqa: E402
    ManifestError,
    WorkspacePaths,
    atomic_io,
    ownership,
    paths,
    process,
    tsv,
)
from toolchain.workspace import (  # noqa: E402
    bootstrapper,
    linker,
    presenter,
    scanner,
    tool_classifier,
    tool_installer,
)
from toolchain.workspace import cli as workspace_cli  # noqa: E402
from toolchain.workspace import manifests as workspace_manifests  # noqa: E402
from toolchain.workspace import models as workspace_models  # noqa: E402

LIB_SH = REPO_ROOT / "scripts" / "lib.sh"
OSS_SYNC_SH = REPO_ROOT / "scripts" / "oss_sync.sh"
INSTALL_SH = REPO_ROOT / "install.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall.sh"


def _make_exec(file_path: Path, body: str = "#!/bin/sh\necho ok\n") -> Path:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(body, encoding="utf-8")
    file_path.chmod(file_path.stat().st_mode | 0o111)
    return file_path


def _git_init(repo_dir: Path, remote_url: str | None = None) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    subprocess.run(["git", "-C", str(repo_dir), "init", "-q", "-b", "main"], env=env, check=True)
    if remote_url:
        subprocess.run(
            ["git", "-C", str(repo_dir), "remote", "add", "origin", remote_url],
            env=env,
            check=True,
        )


def _make_workspace_context(base: Path) -> workspace_models.WorkspaceContext:
    home = base / "home"
    root = home / "githubs"
    manifest = base / "manifest"
    for directory in (home, root, manifest):
        directory.mkdir(parents=True, exist_ok=True)
    return workspace_models.WorkspaceContext(
        WorkspacePaths(
            repo_root=str(root / "dev-tools" / "dev-toolchain"),
            githubs_root=str(root),
            home=str(home),
            manifest_dir=str(manifest),
            global_tool_versions=str(root / "dev-tools" / "dev-toolchain" / ".tool-versions"),
            owner_patterns=("git@github.com:coralstay/",),
            toolchain_install=str(INSTALL_SH),
        )
    )


class TestRound5CoreAndRuntimeSecurity(unittest.TestCase):
    """Regressions for Defects #1-#10 (core & runtime subsystems)."""

    def test_01_resolve_owner_blocks_symlink_escape_cross_owner_broken_and_apfs_case(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "githubs"
            ag_repo = root / "dev-tools" / "dev-toolchain"
            cl_repo = root / "troubleshooting"
            freeride = root / "freeride"
            secret_child = freeride / "secret-child"
            outside_secret = base / "outside_secret.txt"
            for directory in (ag_repo, cl_repo, secret_child):
                directory.mkdir(parents=True)
            outside_secret.write_text("secret\n", encoding="utf-8")
            (cl_repo / "secret.py").write_text("x = 1\n", encoding="utf-8")
            (secret_child / "app.py").write_text("y = 2\n", encoding="utf-8")

            link_outside = ag_repo / "link_outside"
            os.symlink(str(outside_secret), link_outside)
            link_claude = ag_repo / "link_claude"
            os.symlink("../../troubleshooting/secret.py", link_claude)
            broken_link = ag_repo / "broken_link"
            os.symlink("/nonexistent/outside/secret", broken_link)
            alias_ag = freeride / "dev-toolchain"
            os.symlink("../dev-tools/dev-toolchain", alias_ag)

            owners = {
                "dev-tools/dev-toolchain": "antigravity",
                "troubleshooting": "claude",
                "freeride": "antigravity",
                "freeride/secret-child": "claude",
            }
            self.assertEqual(ownership.resolve_owner(str(root), owners, str(link_outside)), "unknown")
            self.assertEqual(ownership.resolve_owner(str(root), owners, str(link_claude)), "claude")
            self.assertEqual(ownership.resolve_owner(str(root), owners, str(broken_link)), "unknown")
            self.assertEqual(ownership.resolve_owner(str(root), owners, str(alias_ag)), "antigravity")
            self.assertEqual(ownership.resolve_owner(str(root), owners, "dev-tools/dev-toolchain\x00x"), "unknown")

            if paths.is_case_insensitive_filesystem(str(root)):
                self.assertEqual(
                    ownership.resolve_owner(str(root), owners, str(freeride / "SECRET-CHILD" / "app.py")),
                    "claude",
                )
                self.assertEqual(
                    ownership.resolve_owner(str(root), owners, str(root / "TROUBLESHOOTING")),
                    "claude",
                )

    def test_02_tool_versions_symlink_confinement_no_secret_leak_and_actor_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "githubs"
            manifest = base / "manifest"
            ag_app = root / "dev-tools" / "ag-app"
            claude_app = root / "claude-app"
            dt_repo = root / "dev-tools" / "dev-toolchain"
            for directory in (manifest, ag_app, claude_app, dt_repo):
                directory.mkdir(parents=True)
            global_tv = dt_repo / ".tool-versions"
            global_tv.write_text("python 3.14.11\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text(
                "dev-tools/ag-app\tgit@ex:ag.git\tantigravity\n"
                "claude-app\tgit@ex:cl.git\tclaude\n"
                "dev-tools/dev-toolchain\tgit@ex:dt.git\tantigravity\n",
                encoding="utf-8",
            )
            claude_tv = claude_app / ".tool-versions"
            claude_tv.write_text("python 3.11.0\n", encoding="utf-8")
            os.symlink("../../claude-app/.tool-versions", ag_app / ".tool-versions")
            (ag_app / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")

            env = inheritance_resolver.RuntimeEnv(str(dt_repo), str(root), str(base), str(manifest), str(global_tv))
            report_ag = runtime_models.RepoRuntimeReport("dev-tools/ag-app", str(ag_app), "antigravity", True, None)
            plan_cross = patch_planner.plan_multi_runtime_patches(
                [report_ag], env, [("python", "3.14.11")],
                runtime_models.PatchOptions(actor="antigravity", only_repos=("dev-tools/ag-app",), force_all=True),
            )
            self.assertEqual(plan_cross[0].action, "error")
            self.assertEqual(plan_cross[0].diff, "")
            patch_applier.apply_patch_plan(plan_cross, dry_run=False, actor="antigravity")
            self.assertEqual(claude_tv.read_text(encoding="utf-8"), "python 3.11.0\n")

            # Outside secret symlink -> dry-run diff must NOT leak secret and apply must NOT write
            os.unlink(ag_app / ".tool-versions")
            outside_victim = base / "outside_victim.txt"
            outside_victim.write_text("API_SECRET_KEY=super_secret_token_12345\n", encoding="utf-8")
            os.symlink(str(outside_victim), ag_app / ".tool-versions")
            plan_secret = patch_planner.plan_multi_runtime_patches(
                [report_ag], env, [("python", "3.14.11")],
                runtime_models.PatchOptions(actor="antigravity", force_all=True),
            )
            self.assertEqual(plan_secret[0].action, "error")
            self.assertNotIn("API_SECRET_KEY", plan_secret[0].diff)
            self.assertNotIn("super_secret_token_12345", plan_secret[0].diff)
            patch_applier.apply_patch_plan(plan_secret, dry_run=False, actor="antigravity")
            self.assertEqual(outside_victim.read_text(encoding="utf-8"), "API_SECRET_KEY=super_secret_token_12345\n")

            # Direct apply_patch_plan actor-vs-owner enforcement on forged PatchPlanItem
            forged = runtime_models.PatchPlanItem(
                rel_path="claude-app",
                abs_path=str(claude_app),
                tool_versions_path=str(claude_tv),
                owner="claude",
                action="update",
                runtime="python",
                old_version="3.11.0",
                new_version="3.14.11",
                reason="forged",
                new_content="python 3.14.11\n",
            )
            applied_forged = patch_applier.apply_patch_plan([forged], dry_run=False, actor="antigravity")
            self.assertEqual(applied_forged[0].action, "error")
            self.assertEqual(claude_tv.read_text(encoding="utf-8"), "python 3.11.0\n")

    def test_03_repos_tsv_rejects_traversal_abs_and_symlink_repo_escape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "githubs"
            manifest = base / "manifest"
            outside = base / "outside_repo"
            for directory in (root, manifest, outside):
                directory.mkdir(parents=True)

            for bad_rel in ("../../rel_victim", str(outside), "a\\b", "C:drive/repo", "./dot", "a/./b"):
                (manifest / "repos.tsv").write_text(
                    f"{bad_rel}\tgit@github.com:coralstay/a.git\tantigravity\n", encoding="utf-8"
                )
                with self.assertRaises(ManifestError, msg=f"Must reject {bad_rel!r}"):
                    ownership.load_repo_rows(str(manifest / "repos.tsv"))

            # Symlinked repo escaping githubs_root rejected by load_repo_targets
            os.symlink(str(outside), root / "escaped-link")
            (manifest / "repos.tsv").write_text(
                "escaped-link\tgit@github.com:coralstay/a.git\tantigravity\n", encoding="utf-8"
            )
            env = inheritance_resolver.RuntimeEnv(str(root), str(root), str(base), str(manifest), str(base / ".tv"))
            with self.assertRaises(ManifestError):
                inheritance_resolver.load_repo_targets(env)

    def test_04_global_ssot_owner_fail_closed_on_unknown_and_missing_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "githubs"
            manifest = base / "manifest"
            root.mkdir()
            manifest.mkdir()
            outside_tv = base / "unowned_outside_file"
            outside_tv.write_text("python 3.12.0\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("app\tgit@ex:a.git\tantigravity\n", encoding="utf-8")

            env = inheritance_resolver.RuntimeEnv(str(root), str(root), str(base), str(manifest), str(outside_tv))
            self.assertEqual(patch_planner._resolve_global_ssot_owner(env), "unknown")
            items = patch_planner.plan_multi_runtime_patches(
                [], env, [("python", "3.14.11")],
                runtime_models.PatchOptions(actor="antigravity", update_global=True),
            )
            self.assertEqual(items[0].owner, "unknown")
            self.assertEqual(items[0].action, "skip_owner")
            patch_applier.apply_patch_plan(items, dry_run=False, actor="antigravity")
            self.assertEqual(outside_tv.read_text(encoding="utf-8"), "python 3.12.0\n")

            env_broken = dataclasses.replace(env, manifest_dir=str(base / "missing-manifest"))
            self.assertEqual(patch_planner._resolve_global_ssot_owner(env_broken), "unknown")

    def test_05_atomic_io_lock_dir_hijack_nofollow_and_mode_escalation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            uid = os.getuid()

            # 1) Symlinked lock dir rejected
            fake_tmp1 = base / "tmp1"
            victim_dir = base / "victim_dir"
            fake_tmp1.mkdir()
            victim_dir.mkdir()
            os.symlink(str(victim_dir), fake_tmp1 / f"dev-toolchain-locks-{uid}")
            target = base / "target.txt"
            with mock.patch.dict(os.environ, {"TMPDIR": str(fake_tmp1)}, clear=False):
                os.environ.pop("XDG_RUNTIME_DIR", None)
                with self.assertRaises(PermissionError):
                    atomic_io.atomic_write_text(str(target), "hello\n")
            self.assertEqual(list(victim_dir.iterdir()), [])

            # 2) Pre-existing 0o777 lock dir rejected
            fake_tmp2 = base / "tmp2"
            bad_lock_dir = fake_tmp2 / f"dev-toolchain-locks-{uid}"
            bad_lock_dir.mkdir(parents=True)
            os.chmod(bad_lock_dir, 0o777)
            with mock.patch.dict(os.environ, {"TMPDIR": str(fake_tmp2)}, clear=False):
                os.environ.pop("XDG_RUNTIME_DIR", None)
                with self.assertRaises(PermissionError):
                    atomic_io.atomic_write_text(str(target), "hello\n")

            # 3) Symlinked lock file inside 0o700 lock dir blocked via O_NOFOLLOW
            fake_tmp3 = base / "tmp3"
            good_lock_dir = fake_tmp3 / f"dev-toolchain-locks-{uid}"
            good_lock_dir.mkdir(parents=True)
            os.chmod(good_lock_dir, 0o700)
            victim_file = base / "arbitrary_victim"
            with mock.patch.dict(os.environ, {"TMPDIR": str(fake_tmp3)}, clear=False):
                os.environ.pop("XDG_RUNTIME_DIR", None)
                lock_file_path = atomic_io._lock_key_path(str(target), follow_symlink=True)
                os.symlink(str(victim_file), lock_file_path)
                with self.assertRaises(OSError):
                    atomic_io.atomic_write_text(str(target), "hello\n")
            self.assertFalse(victim_file.exists())

            # 4) follow_symlink=False must NOT copy symlink target's 0o777 mode
            world_writable = base / "world777.txt"
            world_writable.write_text("orig\n", encoding="utf-8")
            os.chmod(world_writable, 0o777)
            link_path = base / "link_to_777"
            os.symlink(str(world_writable), link_path)
            atomic_io.atomic_write_text(str(link_path), "replaced\n", follow_symlink=False, preserve_mode=True)
            self.assertFalse(link_path.is_symlink())
            self.assertEqual(stat.S_IMODE(link_path.stat().st_mode) & 0o002, 0)

    def test_06_option_injection_nul_ansi_and_formatter_sanitization(self) -> None:
        for bad_rt in ("--help", "--version", "-h", "..", ".", "all", "py..thon", "py\x00th"):
            with self.assertRaises(ValueError, msg=f"Must reject runtime {bad_rt!r}"):
                tool_versions.validate_runtime_name(bad_rt)

        for bad_ver in ("--help", "3.14\x00evil", "\x1b[31m3.14.11\x1b[0m", "3.14`$(id)`", "3.14|evil|col", "1..2"):
            with self.assertRaises(ValueError, msg=f"Must reject version {bad_ver!r}"):
                tool_versions.validate_version_value(bad_ver)
            with self.assertRaises(runtime_errors.VersionResolveError, msg=f"Must reject spec {bad_ver!r}"):
                version_spec.parse_version_spec_intent(bad_ver)

        with self.assertRaises(runtime_errors.AsdfCommandError):
            asdf_gateway.list_installed_versions_strict("--help")

        ok_flag, _ = asdf_gateway.ensure_runtime_installed("--help", "NAME:", auto_install=False)
        self.assertFalse(ok_flag)
        ok_nul, _ = asdf_gateway.ensure_runtime_installed("python", "3.14\x00evil", auto_install=True)
        self.assertFalse(ok_nul)

        # CLI rejects --runtime --help / -h on matrix & check and option injection on patch
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(runtime_cli.main(["matrix", "--runtime=-h"]), 2)
            self.assertEqual(runtime_cli.main(["matrix", "--runtime=--help"]), 2)
            self.assertEqual(runtime_cli.main(["check", "--runtime=.."]), 2)
            self.assertEqual(runtime_cli.main(["patch", "--apply", "--all", "--", "--help", "NAME:"]), 2)

        # Formatter strips ANSI escapes & escapes markdown pipes
        plain_out = formatters.TABLE_FORMATTER.render_grid(
            ["Col"], [["\x1b[31m3.14.11\x1b[0m"]]
        )
        self.assertNotIn("\x1b", plain_out)
        self.assertIn("3.14.11", plain_out)
        md_out = formatters.MARKDOWN_FORMATTER.render_grid(["Col"], [["a|b\x1b[31m"]])
        self.assertNotIn("\x1b", md_out)
        self.assertIn("a\\|b", md_out)

    def test_07_tsv_injection_comment_drop_u2028_split_and_nul(self) -> None:
        with self.assertRaises(ManifestError):
            tsv.render_tsv_manifest(["# hdr"], [("legit", "url\tclaude\nevil\turl2", "antigravity")])
        with self.assertRaises(ManifestError):
            tsv.render_tsv_manifest(["# hdr"], [("#secret-repo", "git@ex:s.git", "claude")])
        with self.assertRaises(ManifestError):
            tsv.render_tsv_manifest(["# hdr"], [("a", "b\u2028c", "claude")])
        with self.assertRaises(ManifestError):
            tsv.render_tsv_manifest(["# hdr"], [("a", "b\x00c", "claude")])

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            u2028_file = base / "u2028.tsv"
            u2028_file.write_text("a\tb\u2028c\tclaude\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                tsv.read_tsv_records(str(u2028_file), 2, optional_columns=1)

            nul_file = base / "nul.tsv"
            nul_file.write_text("githubs\tbin/x\x00y\t../z\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                tsv.read_tsv_records(str(nul_file), 3)

    def test_08_bak_quarantine_case_variants_symlinks_and_direct_reads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            (repo / "archive.BAK").mkdir(parents=True)
            (repo / "legacy.Bak").mkdir(parents=True)
            (repo / "archive.BAK" / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (repo / "legacy.Bak" / "Cargo.toml").write_text("[package]\nname='x'\n", encoding="utf-8")
            outside_bak = base / "quarantined_secret.bak"
            outside_bak.write_text("module x\n", encoding="utf-8")
            os.symlink(str(outside_bak), repo / "go.mod")

            # os.walk mode
            self.assertEqual(signal_detector.detect_runtimes(str(repo)), {})

            # git ls-files -z mode
            _git_init(repo)
            env_git = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1"}
            subprocess.run(["git", "-C", str(repo), "add", "-A"], env=env_git, check=True)
            self.assertEqual(signal_detector.detect_runtimes(str(repo)), {})

            # Direct .tool-versions.bak and symlink -> .bak
            tv_bak = base / ".tool-versions.bak"
            tv_bak.write_text("python 3.14.11\n", encoding="utf-8")
            tv_link = base / ".tool-versions"
            os.symlink(str(tv_bak), tv_link)
            with self.assertRaises(runtime_errors.ToolVersionsIOError):
                tool_versions.parse_tool_versions_file(str(tv_bak))
            with self.assertRaises(runtime_errors.ToolVersionsIOError):
                tool_versions.parse_tool_versions_file(str(tv_link))

            # Direct repos.tsv.bak
            tsv_bak = base / "repos.tsv.BAK"
            tsv_bak.write_text("a\tgit@ex:a.git\tantigravity\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                tsv.read_tsv_rows(str(tsv_bak), 2, optional_columns=1)

            # draft_handoff symlink to .bak
            drafts_dir = repo / "backlog" / "drafts"
            drafts_dir.mkdir(parents=True)
            old_bak = base / "old-draft.md.bak"
            old_bak.write_text(".tool-versions python 3.14.11\n", encoding="utf-8")
            os.symlink(str(old_bak), drafts_dir / "draft-1.md")
            self.assertIsNone(draft_handoff.find_existing_runtime_draft(str(repo), "python", "3.14.11"))

    def test_09_fail_open_guards_draft_asdf_current_pyenv_shims_and_non_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # 1) draft_handoff fail-closed on broken .git
            broken_repo = base / "broken-repo"
            (broken_repo / ".git").mkdir(parents=True)
            (broken_repo / "backlog").mkdir(parents=True)
            (broken_repo / "backlog" / "config.yml").write_text("name: b\n", encoding="utf-8")
            marker = base / "backlog_invoked"
            stub_backlog = _make_exec(base / "backlog", f'#!/bin/sh\ntouch "{marker}"\necho draft-1\n')
            item = runtime_models.PatchPlanItem(
                "broken-repo", str(broken_repo), str(broken_repo / ".tool-versions"),
                "claude", "skip_owner", "python", "3.12.0", "3.14.11", "other",
            )
            status_msg = draft_handoff.try_create_draft(item, "antigravity", str(stub_backlog))
            self.assertFalse(marker.exists())
            self.assertIn("보류", status_msg)

            # 2) asdf_current_in_dir fail-closed on non-zero exit with header-only stdout
            stub_asdf = _make_exec(
                base / "asdf-header-fail",
                '#!/bin/sh\nprintf "Name Version Source Installed\\n"\nexit 1\n',
            )
            with mock.patch.dict(os.environ, {"DEV_TOOLCHAIN_ASDF_BIN": str(stub_asdf)}):
                with self.assertRaises(runtime_errors.AsdfCommandError):
                    asdf_gateway.asdf_current_in_dir(str(base))

            # 3) PATH_SHADOWED catches ~/.pyenv/shims even though basename == 'shims'
            pyenv_shims = base / ".pyenv" / "shims"
            asdf_bin = base / "myasdf" / "installs" / "python" / "3.14.11" / "bin"
            pyenv_shims.mkdir(parents=True)
            asdf_bin.mkdir(parents=True)
            _make_exec(pyenv_shims / "python3", "#!/bin/sh\necho pyenv\n")
            asdf_py = _make_exec(asdf_bin / "python3", "#!/bin/sh\necho asdf\n")

            class _FakeGateway:
                def which_in_dir(self, _exe: str, _cwd: str) -> str:
                    return str(asdf_py)

            with mock.patch.dict(os.environ, {"PATH": f"{pyenv_shims}:{asdf_bin}", "ASDF_DATA_DIR": str(base / "myasdf")}):
                finding = execution_verifier._check_path_shadow_finding(str(base), "python", _FakeGateway())  # type: ignore[arg-type]
                self.assertIsNotNone(finding)
                assert finding is not None
                self.assertEqual(finding.code, "PATH_SHADOWED")

            # 4) Non-UTF-8 subprocess output never raises uncaught UnicodeDecodeError
            bad_bytes_script = _make_exec(
                base / "emit-bad-utf8",
                "#!/bin/sh\nprintf '\\377\\376bad\\n'\nexit 0\n",
            )
            captured = process.run_captured([str(bad_bytes_script)], timeout_seconds=5)
            self.assertEqual(captured.returncode, 0)
            self.assertIn("\ufffd", captured.stdout)

    def test_10_paths_home_redaction_scope_root_is_path_within_dot_and_ancestors(self) -> None:
        wp = WorkspacePaths("/Users/alice/githubs/dt", "/Users/alice/githubs", "/Users/alice", "/m", "/tv")
        self.assertEqual(wp.to_manifest("/Users/alice/sub/../../alice/secret"), "~/secret")
        self.assertNotIn("alice", wp.to_manifest("/Users/alice/sub/../../alice/secret"))
        if paths.is_case_insensitive_filesystem("/Users"):
            self.assertEqual(wp.to_manifest("/USERS/ALICE/githubs/repo"), "~/githubs/repo")

        wp_tmp = WorkspacePaths("/tmp/home/githubs/dt", "/tmp/home/githubs", "/tmp/home", "/m", "/tv")
        if os.path.realpath("/tmp") != "/tmp":
            self.assertEqual(
                wp_tmp.to_manifest(os.path.realpath("/tmp") + "/home/githubs/repo"),
                "~/githubs/repo",
            )

        with self.assertRaises(ValueError):
            wp.scope_root_dir("bogus")

        self.assertTrue(paths.is_path_within("a/b", "."))
        self.assertTrue(paths.is_path_within("./a", "."))
        self.assertFalse(paths.is_path_within("../a", "."))

        # Unbounded ancestor .tool-versions walk stops at WORKSPACE_ROOT when outside HOME
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home_dir = base / "home"
            ws_root = base / "outer_parent" / "ws"
            repo = ws_root / "app"
            for directory in (home_dir, repo):
                directory.mkdir(parents=True)
            planted = base / "outer_parent" / ".tool-versions"
            planted.write_text("python 2.7.18\n", encoding="utf-8")
            env = inheritance_resolver.RuntimeEnv(str(repo), str(ws_root), str(home_dir), str(base), str(base / "g"))
            ancestors = inheritance_resolver._collect_ancestor_tool_versions(str(repo), env)
            self.assertNotIn(str(planted), ancestors)


class TestRound5WorkspaceAuditAndShellSecurity(unittest.TestCase):
    """Regressions for Defects #11-#19 (workspace, audit, and shell scripts)."""

    def test_11_tsv_injection_no_sh_c_and_allowlisted_prereq_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(os.path.realpath(td))
            context = _make_workspace_context(base)
            # 1) Newline+tab subdir name must not produce a forged TSV row in tools capture
            repo = Path(context.root) / "dev-tools" / "sneaky"
            bad_sub = repo / "sub\nforged\trepo\tdev-tools/sneaky\tbuild: touch pwned"
            (repo / ".git").mkdir(parents=True)
            bad_sub.mkdir(parents=True)
            (bad_sub / "build.gradle").write_text("", encoding="utf-8")
            bad_bin = _make_exec(bad_sub / "build" / "install" / "app" / "bin" / "app")
            self.assertEqual(tool_classifier.build_note(str(bad_bin), str(repo)), "")

            # 2) Arbitrary build: command rejected by validate_tool_row and never passed to sh -c
            bad_build_tool = workspace_models.Tool(
                "evil", "repo", "dev-tools/sneaky", "build: touch /tmp/pwned", "evil\trepo\tdev-tools/sneaky\tbuild: touch /tmp/pwned"
            )
            with self.assertRaises(ManifestError):
                workspace_manifests.validate_tool_row("tools.tsv", 1, bad_build_tool)
            (Path(context.manifest_dir) / "links.tsv").write_text("", encoding="utf-8")
            steps, failed = tool_installer.plan_install(context, [bad_build_tool], set())
            self.assertEqual(steps, [])
            self.assertEqual(failed, 1)

            # 3) Unconstrained check: run rejected without executing during tools status
            marker = base / "status_mutated"
            evil_probe = _make_exec(base / "evil_probe", f'#!/bin/sh\ntouch "{marker}"\nexit 0\n')
            evil_prereq = workspace_models.Tool(
                "evil", "prereq", "manual", f"check: run {evil_probe}", f"evil\tprereq\tmanual\tcheck: run {evil_probe}"
            )
            self.assertFalse(tool_classifier.prereq_ok(context, evil_prereq))
            self.assertFalse(marker.exists())
            with self.assertRaises(ManifestError):
                workspace_manifests.validate_tool_row("tools.tsv", 1, evil_prereq)

    def test_12_manifest_path_traversal_symlink_ancestor_unsafe_git_schemes_and_nul(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(os.path.realpath(td))
            context = _make_workspace_context(base)
            outside_dir = base / "outside"
            outside_dir.mkdir()

            # Traversal & absolute links.tsv rejected
            for bad_link in ("../outside/pwn", str(outside_dir / "pwn")):
                (Path(context.manifest_dir) / "links.tsv").write_text(
                    f"githubs\t{bad_link}\t../target\n", encoding="utf-8"
                )
                with self.assertRaises(ManifestError):
                    workspace_manifests.load_links(context)

            # Symlinked parent escaping WORKSPACE_ROOT blocked in run_link
            os.symlink(str(outside_dir), Path(context.root) / "sym_parent")
            (Path(context.manifest_dir) / "links.tsv").write_text(
                "githubs\tsym_parent/escaped_link\t../target\n", encoding="utf-8"
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_link = linker.run_link(context, dry_run=False, force=True)
            self.assertEqual(rc_link, 1)
            self.assertFalse((outside_dir / "escaped_link").exists())

            # Unsafe git URL schemes rejected by bootstrapper
            for bad_url in (
                "ext::sh -c touch /tmp/pwn",
                "fd::1/repo.git",
                "http://example.invalid/repo.git",
                "git://example.invalid/repo.git",
                "file:///tmp/repo.git",
            ):
                self.assertIsNotNone(bootstrapper._validate_remote_url(bad_url), msg=bad_url)

            # Cask traversal & repo traversal in tools.tsv rejected
            with self.assertRaises(ManifestError):
                workspace_manifests.validate_tool_row(
                    "tools.tsv", 1, workspace_models.Tool("x", "prereq", "manual", "check: cask ../../outside", "")
                )
            with self.assertRaises(ManifestError):
                workspace_manifests.validate_tool_row(
                    "tools.tsv", 1, workspace_models.Tool("x", "repo", "../../outside", "", "")
                )

    def test_13_and_15_audit_symlink_containment_system_shadow_bak_and_readme(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(os.path.realpath(td))
            root = base / "githubs"
            outside = base / "outside"
            sys_bin = base / "sys_bin"
            for directory in (root / "bin", outside, sys_bin):
                directory.mkdir(parents=True)

            # 1) _is_target_within_repo rejects symlink inside repo escaping outside
            repo = root / "dev-tools" / "alpha"
            repo.mkdir(parents=True)
            ext_bin = _make_exec(outside / "ext-bin")
            os.symlink(str(ext_bin), repo / "escaped")
            self.assertFalse(bin_auditor._is_target_within_repo(str(repo / "escaped"), str(root), "dev-tools/alpha"))

            # 2) _audit_system_shadowing catches fake 'opensource/in-use' under dev-tools/
            fake_oss_dir = root / "dev-tools" / "evil" / "opensource" / "in-use" / "vim"
            fake_oss_dir.mkdir(parents=True)
            fake_vim = _make_exec(fake_oss_dir / "vim")
            _make_exec(sys_bin / "vim")
            shadow_findings = bin_auditor._audit_system_shadowing(
                {"vim": str(fake_vim)}, (str(sys_bin),), githubs_root=str(root)
            )
            self.assertEqual([finding.code for finding in shadow_findings], ["SYSTEM_SHADOW"])

            # 3) *.bak quarantine in candidate_discovery, bin_auditor, readme_parser, scanner
            (repo / "pyproject.toml.bak").write_text('[project.scripts]\nsecret-cli = "a:b"\n', encoding="utf-8")
            os.symlink("pyproject.toml.bak", repo / "pyproject.toml")
            _make_exec(repo / "secret.BAK")
            oss_pkg_bin = root / "opensource" / "in-use" / "pkg" / "current" / "bin"
            oss_pkg_bin.mkdir(parents=True)
            bak_oss = _make_exec(outside / "secret_oss.bak")
            os.symlink(str(bak_oss), oss_pkg_bin / "oss-via-bak")
            outside_repo = base / "outside_repo"
            outside_repo.mkdir()
            (outside_repo / "pyproject.toml").write_text('[project.scripts]\nescaped = "a:b"\n', encoding="utf-8")

            cands = candidate_discovery.discover_candidates(str(root), ["dev-tools/alpha", "../outside_repo"])
            self.assertEqual(cands, [])

            # bin/README.md -> README.md.bak rejected & fail-closed in _audit_readme_sync
            (root / "bin" / "README.md.bak").write_text("## 2.\n| `x` |\n", encoding="utf-8")
            os.symlink("README.md.bak", root / "bin" / "README.md")
            self.assertIsNone(readme_parser.parse_bin_readme_commands(str(root / "bin" / "README.md")))
            readme_findings = bin_auditor._audit_readme_sync(str(root), {})
            self.assertEqual([finding.code for finding in readme_findings], ["README_UNREADABLE"])

            # collect_bin_links & scanner skip *.bak / *.BAK
            os.symlink(str(ext_bin), root / "bin" / "leaked.bak")
            self.assertNotIn("leaked.bak", bin_auditor.collect_bin_links(str(root)).targets_by_name)
            ctx = _make_workspace_context(base)
            bak_repo = Path(ctx.root) / "dev-tools" / "secret-repo.bak"
            bak_repo.mkdir(parents=True)
            _git_init(bak_repo, "git@github.com:coralstay/secret.git")
            (Path(ctx.root) / "bin").mkdir(parents=True, exist_ok=True)
            os.symlink(str(ext_bin), Path(ctx.root) / "bin" / "leaked.bak")
            self.assertEqual(scanner.scan_repos(ctx), {})
            self.assertNotIn(("githubs", "bin/leaked.bak"), scanner.scan_links(ctx))

    def test_14_oss_sync_confinement_symlink_writes_upstream_bins_and_bak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(os.path.realpath(td))
            root = base / "githubs"
            manifest = base / "manifest"
            outside_trav = base / "outside_trav"
            ext_opensource = base / "ext_opensource"
            ext_exclude = base / "ext_exclude"
            for directory in (root, manifest, outside_trav, ext_opensource):
                directory.mkdir(parents=True)
            ext_exclude.write_text("# orig\n", encoding="utf-8")

            # Prepare bare repo with v1.0.0 tag and upstream/bin containing .bak + out-of-tree symlink
            src = base / "src"
            src.mkdir()
            (src / "README.md").write_text("hi\n", encoding="utf-8")
            _git_init(src)
            git_env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@example.invalid",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
            }
            subprocess.run(["git", "-C", str(src), "add", "-A"], env=git_env, check=True)
            subprocess.run(["git", "-C", str(src), "commit", "--no-gpg-sign", "-q", "-m", "init"], env=git_env, check=True)
            subprocess.run(
                ["git", "-C", str(src), "-c", "tag.gpgSign=false", "tag", "v1.0.0"], env=git_env, check=True
            )
            bare = base / "bare.git"
            subprocess.run(["git", "clone", "-q", "--bare", str(src), str(bare)], env=git_env, check=True)

            global_tv = root / ".tool-versions"
            global_tv.write_text(f"# @oss tool demopkg v1.0.0 file://{bare}\n", encoding="utf-8")

            # 1) Traversal & symlink-parent entries in repos.tsv ignored
            (outside_trav / ".tool-versions").write_text("# @oss tool demopkg v1.0.0\n", encoding="utf-8")
            os.symlink(str(outside_trav), root / "dev-tools_sym")
            (manifest / "repos.tsv").write_text(
                "../outside_trav\tgit@ex:a.git\tantigravity\n"
                "dev-tools_sym\tgit@ex:b.git\tantigravity\n",
                encoding="utf-8",
            )
            env = {
                **git_env,
                "WORKSPACE_ROOT": str(root),
                "WORKSPACE_MANIFEST_DIR": str(manifest),
                "TOOL_VERSIONS_FILE": str(global_tv),
            }
            res_sync = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"], env=env, capture_output=True, text=True, check=False
            )
            self.assertEqual(res_sync.returncode, 0, res_sync.stderr)
            self.assertFalse((outside_trav / ".opensource").exists())

            # 2) Symlinked .opensource fails closed without creating external symlink
            proj = root / "dev-tools" / "proj1"
            proj.mkdir(parents=True)
            _git_init(proj)
            (proj / ".tool-versions").write_text("# @oss tool demopkg v1.0.0\n", encoding="utf-8")
            os.symlink(str(ext_opensource), proj / ".opensource")
            (manifest / "repos.tsv").write_text("dev-tools/proj1\tgit@ex:p1.git\tantigravity\n", encoding="utf-8")
            res_sym_os = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"], env=env, capture_output=True, text=True, check=False
            )
            self.assertNotEqual(res_sym_os.returncode, 0)
            self.assertEqual(list(ext_opensource.iterdir()), [])

            # 3) Symlinked .git/info/exclude fails closed without mutating external file
            os.unlink(proj / ".opensource")
            exclude_path = proj / ".git" / "info" / "exclude"
            exclude_path.parent.mkdir(parents=True, exist_ok=True)
            if exclude_path.exists():
                exclude_path.unlink()
            os.symlink(str(ext_exclude), exclude_path)
            res_sym_ex = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"], env=env, capture_output=True, text=True, check=False
            )
            self.assertNotEqual(res_sym_ex.returncode, 0)
            self.assertEqual(ext_exclude.read_text(encoding="utf-8"), "# orig\n")

            # 4) Symlinked .tool-versions -> quarantined.bak rejected in current & project
            quarantined_bak = base / "quarantined.bak"
            quarantined_bak.write_text("python 3.14.11\nSECRET_LINE\n", encoding="utf-8")
            proj2 = root / "dev-tools" / "proj2"
            proj2.mkdir(parents=True)
            os.symlink(str(quarantined_bak), proj2 / ".tool-versions")
            res_cur = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "current"], cwd=str(proj2), env=env, capture_output=True, text=True, check=False
            )
            self.assertNotEqual(res_cur.returncode, 0)
            self.assertNotIn("SECRET_LINE", res_cur.stdout)

            # 5) _populate_upstream_bins skips .bak/.BAK and blocks out-of-tree symlink
            pkg_dir = root / "opensource" / "in-use" / "demopkg"
            up_bin = pkg_dir / "upstream" / "bin"
            up_bin.mkdir(parents=True, exist_ok=True)
            _make_exec(up_bin / "secret.bak")
            _make_exec(up_bin / "secret.BAK")
            out_bin = _make_exec(base / "out_bin")
            os.symlink(str(out_bin), up_bin / "escaped_bin")
            shutil.rmtree(pkg_dir / "v1.0.0", ignore_errors=True)
            (pkg_dir / "bundles" / "v1.0.0.bundle").unlink(missing_ok=True)
            (manifest / "repos.tsv").write_text("", encoding="utf-8")
            shutil.rmtree(proj)
            res_up = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"], env=env, capture_output=True, text=True, check=False
            )
            self.assertEqual(res_up.returncode, 0, res_up.stderr)
            ref_bin = pkg_dir / "v1.0.0" / "bin"
            self.assertFalse((ref_bin / "secret.bak").exists())
            self.assertFalse((ref_bin / "secret.BAK").exists())
            self.assertFalse((ref_bin / "escaped_bin").exists())

            # 6) Reject cleartext http:// & git://
            global_tv.write_text("# @oss tool badpkg v1.0.0 http://example.invalid/r.git\n", encoding="utf-8")
            res_http = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"], env=env, capture_output=True, text=True, check=False
            )
            self.assertNotEqual(res_http.returncode, 0)

    def test_15_lib_sh_blocks_cwd_hijack_and_lt_lib_dir_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            marker = base / "hijacked"
            evil_lib = base / "scripts" / "lib"
            evil_lib.mkdir(parents=True)
            (evil_lib / "core.sh").write_text(f'touch "{marker}"\n', encoding="utf-8")
            for name in ("lock_and_proc.sh", "env_rc.sh", "upstream_fetch.sh", "version_cache.sh"):
                (evil_lib / name).write_text("\n", encoding="utf-8")

            for shell_name in ("dash", "zsh"):
                shell_path = shutil.which(shell_name)
                if not shell_path:
                    continue
                res = subprocess.run(
                    [shell_path, "-c", f'. "{LIB_SH}"'],
                    cwd=str(base),
                    env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(res.returncode, 0, f"{shell_name} should fail closed on CWD hijack")
                self.assertFalse(marker.exists(), f"{shell_name} executed untrusted ./scripts/lib/core.sh")

            # LT_LIB_DIR must NOT override oss_sync.sh's own verified SCRIPT_DIR
            global_tv = base / ".tool-versions"
            global_tv.write_text("python 3.14.11\n", encoding="utf-8")
            res_oss = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "status"],
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "LT_LIB_DIR": str(evil_lib),
                    "WORKSPACE_ROOT": str(base),
                    "TOOL_VERSIONS_FILE": str(global_tv),
                },
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_oss.returncode, 0, res_oss.stderr)
            self.assertFalse(marker.exists())

    def test_16_shell_lock_pid_dos_cache_injection_sentinel_json_field_env_rc_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(os.path.realpath(td))
            lock_dir = base / "lock"
            # 1) PID 0 and -1 must NOT cause permanent lock DoS
            for bogus_pid in ("0", "-1", "notapid"):
                lock_dir.mkdir(exist_ok=True)
                (lock_dir / "pid").write_text(f"{bogus_pid}\n", encoding="utf-8")
                res = subprocess.run(
                    ["/bin/sh", "-c", f'LT_LOCK_DIR="{lock_dir}" . "{LIB_SH}"; acquire_lock && release_lock'],
                    env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, f"PID {bogus_pid!r} caused DoS: {res.stderr}")
                self.assertFalse(lock_dir.exists())

            # 2) Dangling symlink at .unreachable-$$ must not create target file
            xdg_cache = base / "xdg_cache"
            (xdg_cache / "dev-toolchain").mkdir(parents=True)
            victim_sentinel = base / "victim_sentinel"
            res_sent = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    (
                        f'export XDG_CACHE_HOME="{xdg_cache}"; . "{LIB_SH}"; '
                        f'ln -s "{victim_sentinel}" "{xdg_cache}/dev-toolchain/.unreachable-$$"; '
                        'lt_upstream_version_list() { return 1; }; '
                        'lt_resolve_version_list python || true'
                    ),
                ],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_sent.returncode, 0)
            self.assertFalse(victim_sentinel.exists())

            # 3) Cache injection (|||, newline, semicolon) blocked
            cache_file = base / "vcache"
            res_inj = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    (
                        f'export LT_VERSION_CACHE_FILE="{cache_file}"; . "{LIB_SH}"; '
                        'lt_cache_version ruby "1.0|||bad\npython|||9999999999|||3.99.99-pwned" && exit 9; '
                        'lt_cached_version_lookup python && exit 8; exit 0'
                    ),
                ],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_inj.returncode, 0, res_inj.stderr)

            # 4) lt_json_field handles '/' in prefix without sed failure
            res_json = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    f'. "{LIB_SH}"; printf \'{{"a":"foo/bar1.2.3"}}\' | lt_json_field "a" "foo/bar"',
                ],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_json.returncode, 0, res_json.stderr)
            self.assertEqual(res_json.stdout.strip(), "1.2.3")

            # 5) env_rc.sh handles dash-prefixed symlink path and leading-dash grep pattern
            dash_dir = base / "-P"
            dash_dir.mkdir()
            real_rc = dash_dir / "real.rc"
            real_rc.write_text("-x existing\n", encoding="utf-8")
            os.symlink("real.rc", dash_dir / "link.rc")
            res_rc = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    (
                        f'. "{LIB_SH}"; '
                        'resolved="$(lt_resolve_symlink_target "-P/link.rc")"; '
                        'printf "RES=%s\\n" "$resolved"; '
                        'append_env_var "-P/real.rc" "-x existing" "-x existing"'
                    ),
                ],
                cwd=str(base),
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_rc.returncode, 0, res_rc.stderr)
            self.assertIn("real.rc", res_rc.stdout)
            self.assertEqual(real_rc.read_text(encoding="utf-8").splitlines(), ["-x existing"])

            # 6) lt_report enforces 0700 dir / 0600 file and refuses symlink
            report_dir = base / "state"
            report_file = report_dir / "report.log"
            res_rep = subprocess.run(
                ["/bin/sh", "-c", f'export LT_REPORT_FILE="{report_file}"; . "{LIB_SH}"; lt_report act detail'],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_rep.returncode, 0, res_rep.stderr)
            self.assertEqual(stat.S_IMODE(report_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(report_file.stat().st_mode), 0o600)

            sym_report = base / "sym_report.log"
            target_victim = base / "report_victim"
            os.symlink(str(target_victim), sym_report)
            res_rep_sym = subprocess.run(
                ["/bin/sh", "-c", f'export LT_REPORT_FILE="{sym_report}"; . "{LIB_SH}"; lt_report act detail'],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LT_LIB_DIR": str(SCRIPTS_DIR / "lib")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res_rep_sym.returncode, 0)
            self.assertFalse(target_victim.exists())

    def test_17_entrypoints_redact_creds_reject_http_refspec_and_handle_dash_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(os.path.realpath(td))
            token = "ghp_SUPER_SECRET_TOKEN_98765"
            install_src = INSTALL_SH.read_text(encoding="utf-8")
            uninstall_src = UNINSTALL_SH.read_text(encoding="utf-8")

            for label, src in (("install.sh", install_src), ("uninstall.sh", uninstall_src)):
                # 1) Cleartext http:// rejected AND token redacted from stderr
                res_http = subprocess.run(
                    ["/bin/sh", "-s"],
                    input=src,
                    env={
                        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                        "LANGTOOLCHAIN_REPO_URL": f"http://user:{token}@evil.example/repo.git",
                        "LANGTOOLCHAIN_BRANCH": "main",
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(res_http.returncode, 0, f"{label} must reject http://")
                self.assertNotIn(token, res_http.stderr)

                # 2) Refspec injection (+refs/heads/evil:refs/heads/pwn) rejected
                res_ref = subprocess.run(
                    ["/bin/sh", "-s"],
                    input=src,
                    env={
                        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                        "LANGTOOLCHAIN_REPO_URL": f"https://user:{token}@evil.example/repo.git",
                        "LANGTOOLCHAIN_BRANCH": "+refs/heads/evil:refs/heads/pwn",
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(res_ref.returncode, 0, f"{label} must reject refspec ':'")
                self.assertNotIn(token, res_ref.stderr)

            # 3) Dash-prefixed symlink dir `-P/install.sh --version` succeeds
            dash_dir = base / "-P"
            dash_dir.mkdir()
            os.symlink(str(INSTALL_SH), dash_dir / "install.sh")
            res_dash = subprocess.run(
                ["/bin/sh", "--", "-P/install.sh", "--version"],
                cwd=str(base),
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_dash.returncode, 0, res_dash.stderr)
            self.assertIn("dev-toolchain", res_dash.stdout)

            # 4) workspace status --format json redacts embedded HTTPS credentials and handles non-UTF-8 git config
            ctx = _make_workspace_context(base)
            cred_repo = Path(ctx.root) / "cred-app"
            cred_repo.mkdir(parents=True)
            _git_init(cred_repo, f"https://alice:{token}@github.com/coralstay/cred-app.git")
            bad_utf8_repo = Path(ctx.root) / "bad-utf8-app"
            bad_utf8_repo.mkdir(parents=True)
            _git_init(bad_utf8_repo, "https://github.com/coralstay/clean.git")
            git_config = bad_utf8_repo / ".git" / "config"
            git_config.write_bytes(git_config.read_bytes().replace(b"clean.git", b"bad\xff\xfe.git"))
            (Path(ctx.manifest_dir) / "repos.tsv").write_text(
                "cred-app\thttps://github.com/coralstay/cred-app.git\tantigravity\n"
                "bad-utf8-app\thttps://github.com/coralstay/clean.git\tantigravity\n",
                encoding="utf-8",
            )
            (Path(ctx.manifest_dir) / "links.tsv").write_text("", encoding="utf-8")
            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                rc_status = presenter.run_status(ctx, output_format="json")
            self.assertEqual(rc_status, 1)
            raw_json = stdout_buf.getvalue()
            self.assertNotIn(token, raw_json)
            parsed_json = json.loads(raw_json)
            self.assertTrue(any("***@github.com" in entry["actual"] for entry in parsed_json["repos"]))

            # CLI boundary handles non-UTF-8 cleanly without traceback
            with mock.patch.dict(
                os.environ,
                {
                    "HOME": str(ctx.home),
                    "WORKSPACE_ROOT": str(ctx.root),
                    "WORKSPACE_MANIFEST_DIR": str(ctx.manifest_dir),
                },
            ):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(workspace_cli.main(["status", "--format", "json"]), 1)


if __name__ == "__main__":
    unittest.main()

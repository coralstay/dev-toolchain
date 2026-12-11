# ---
# title: test_runtime
# description: scripts/runtime 패키지의 주석 보존·신뢰도 탐지·Temurin 패치·실행 검증·실제 git·초안 멱등성을 검증하는 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 런타임 패치 도구가 여러 저장소의 .tool-versions 를 직접 수정하므로, # @oss·# @runtime-ignore 주석 유실,
#   templates/ 오탐, Java 비-SemVer 패치 실패, .venv/PATH 불일치, 중복 초안 생성, decision-25 경계 위반을 회귀 테스트로 막아야 한다.
# [동작] 준비: 임시 샌드박스에 실제 git 저장소·.venv·repos.tsv·asdf/backlog 스텁 구성 → 실행: 모듈 및 install.sh runtime CLI →
#   단언: 주석 보존, 신뢰도 분류, Temurin 정렬, VENV_MISMATCH·PATH_SHADOWED·EXEC_MISMATCH 탐지, 초안 멱등성, 활성 브랜치 보호
# [확인] 이 파일 자체 — python3 -m unittest(Python 3.9 · 3.14.11) 및 전체 pytest 스위트로 검증한다.
# [한계] 실제 네트워크 asdf install 과 실제 ~/githubs 쓰기는 수행하지 않으며 임시 디렉터리와 스텁으로 대체 검증한다.
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
INSTALL_SH = REPO_ROOT / "install.sh"
SYSTEM_PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from runtime.detector import RuntimeEnv, detect_runtimes, inspect_workspace
from runtime.patcher import apply_patch_plan, plan_runtime_patches
from runtime.resolver import resolve_version_spec, select_latest_patch
from runtime.tool_versions import (
    atomic_write_text,
    parse_tool_versions_text,
    set_runtime_version,
)


def _write_executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _git_init_and_commit(repo_dir: Path, branch: str = "main") -> None:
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
        ["git", "-C", str(repo_dir), "init", "-b", branch],
        ["git", "-C", str(repo_dir), "add", "-A"],
        ["git", "-C", str(repo_dir), "commit", "--no-gpg-sign", "-m", "init"],
    ):
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise RuntimeError(f"git setup failed: {cmd} -> {r.stderr}")


class TestToolVersionsParser(unittest.TestCase):
    def test_update_preserves_oss_and_runtime_ignore_directives(self) -> None:
        raw = (
            "# Header comment\n"
            "python 3.12.13  # pinned\n"
            "# @runtime-ignore nodejs java  # drill files\n"
            "# @oss python  sqlfluff         4.3.0\n"
            "# @oss infra   podman           v6.1.4\n"
        )
        updated, old = set_runtime_version(raw, "python", "3.14.11")
        self.assertEqual(old, "3.12.13")
        self.assertEqual(
            updated,
            (
                "# Header comment\n"
                "python 3.14.11  # pinned\n"
                "# @runtime-ignore nodejs java  # drill files\n"
                "# @oss python  sqlfluff         4.3.0\n"
                "# @oss infra   podman           v6.1.4\n"
            ),
        )
        doc = parse_tool_versions_text(updated)
        self.assertEqual(doc.runtimes["python"].version, "3.14.11")
        self.assertEqual(doc.ignored_runtimes, ("nodejs", "java"))
        self.assertEqual(len(doc.oss_lines), 2)

    def test_insert_before_directive_block_keeps_header_comments(self) -> None:
        raw = (
            "# Local Language & Open-Source Tooling Dependencies\n"
            "# @oss cpp     googletest       v1.15.2\n"
        )
        updated, old = set_runtime_version(raw, "python", "3.14.11")
        self.assertIsNone(old)
        self.assertEqual(
            updated,
            (
                "# Local Language & Open-Source Tooling Dependencies\n"
                "python 3.14.11\n"
                "# @oss cpp     googletest       v1.15.2\n"
            ),
        )

    def test_insert_after_last_runtime_before_oss(self) -> None:
        raw = (
            "java temurin-25.0.2+10.0.LTS\n"
            "gradle 9.4.1\n"
            "# @oss sh      shellcheck       v0.11.0\n"
        )
        updated, old = set_runtime_version(raw, "python", "3.14.11")
        self.assertIsNone(old)
        self.assertEqual(
            updated,
            (
                "java temurin-25.0.2+10.0.LTS\n"
                "gradle 9.4.1\n"
                "python 3.14.11\n"
                "# @oss sh      shellcheck       v0.11.0\n"
            ),
        )

    def test_atomic_write_leaves_no_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / ".tool-versions"
            atomic_write_text(str(target), "python 3.14.11\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "python 3.14.11\n")
            self.assertEqual(list(Path(td).iterdir()), [target])


class TestVersionResolver(unittest.TestCase):
    def test_select_latest_patch_handles_semver_and_java_temurin(self) -> None:
        py_candidates = [
            "3.14.0",
            "3.14.2",
            "3.14.9",
            "3.14.11",
            "3.14.12rc1",
            "3.14.12a1",
            "3.14-dev",
            "3.15.3",
        ]
        self.assertEqual(select_latest_patch(py_candidates, "3.14"), "3.14.11")
        self.assertIsNone(select_latest_patch(py_candidates, "3.13"))

        java_candidates = [
            "temurin-25.0.2+10.0.LTS",
            "temurin-25.0.4+7.0.LTS",
            "temurin-25.0.4+101.0.LTS",
            "temurin-25.0.5+8.0.LTS",
            "temurin-25.0.5+100000002.0.LTS",
            "temurin-25.0.6+1.0.ea",
            "corretto-25.0.9.1",
        ]
        self.assertEqual(select_latest_patch(java_candidates, "temurin-25.0"), "temurin-25.0.5+100000002.0.LTS")
        self.assertEqual(select_latest_patch(java_candidates, "temurin-25"), "temurin-25.0.5+100000002.0.LTS")

    def test_resolve_wildcard_temurin_and_global_using_stub_asdf(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            stub = _write_executable(
                Path(td) / "asdf",
                (
                    "#!/bin/sh\n"
                    "if [ \"$1\" = \"list\" ] && [ \"$2\" = \"all\" ] && [ \"$3\" = \"python\" ]; then\n"
                    "  printf '3.14.9\\n3.14.11\\n3.14.12rc1\\n'\n"
                    "  exit 0\n"
                    "fi\n"
                    "if [ \"$1\" = \"list\" ] && [ \"$2\" = \"all\" ] && [ \"$3\" = \"java\" ]; then\n"
                    "  printf 'temurin-25.0.2+10.0.LTS\\ntemurin-25.0.5+8.0.LTS\\ntemurin-25.0.5+100000002.0.LTS\\n'\n"
                    "  exit 0\n"
                    "fi\n"
                    "exit 1\n"
                ),
            )
            old_env = os.environ.get("DEV_TOOLCHAIN_ASDF_BIN")
            os.environ["DEV_TOOLCHAIN_ASDF_BIN"] = str(stub)
            try:
                self.assertEqual(resolve_version_spec("python", "3.14.x", {}), "3.14.11")
                self.assertEqual(resolve_version_spec("python", "latest:3.14", {}), "3.14.11")
                self.assertEqual(resolve_version_spec("java", "temurin-25.0.x", {}), "temurin-25.0.5+100000002.0.LTS")
                self.assertEqual(resolve_version_spec("python", "global", {"python": "3.14.11"}), "3.14.11")
            finally:
                if old_env is None:
                    os.environ.pop("DEV_TOOLCHAIN_ASDF_BIN", None)
                else:
                    os.environ["DEV_TOOLCHAIN_ASDF_BIN"] = old_env


class TestWorkspaceRuntimeWorkflow(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.root = self.home / "githubs"
        self.manifest = self.base / "manifest"
        self.global_tv = self.root / "dev-tools" / "dev-toolchain" / ".tool-versions"
        for d in (self.home, self.root, self.manifest, self.global_tv.parent):
            d.mkdir(parents=True, exist_ok=True)

        self.global_tv.write_text(
            "python 3.14.11\n"
            "nodejs lts\n"
            "java temurin-25.0.2+10.0.LTS\n"
            "golang 1.26.1\n"
            "# @oss python  ruff  0.16.5\n",
            encoding="utf-8",
        )

        # 1) Owned real git repo with outdated pin, templates/ fixture false-positive,
        #    @runtime-ignore nodejs, stale .venv, and untracked .rs file
        self.repo_owned_drift = self.root / "dev-tools" / "alpha"
        (self.repo_owned_drift / "templates").mkdir(parents=True)
        (self.repo_owned_drift / "pyproject.toml").write_text("[project]\nname='alpha'\n", encoding="utf-8")
        (self.repo_owned_drift / "app.py").write_text("print('hi')\n", encoding="utf-8")
        (self.repo_owned_drift / "drill.ts").write_text("const x = 1;\n", encoding="utf-8")
        (self.repo_owned_drift / "templates" / "sample.go").write_text("package main\n", encoding="utf-8")
        (self.repo_owned_drift / ".tool-versions").write_text(
            "python 3.12.13\n"
            "# @runtime-ignore nodejs\n"
            "# @oss python  ruff  0.16.5\n",
            encoding="utf-8",
        )
        _git_init_and_commit(self.repo_owned_drift, branch="main")
        # Untracked file must NOT show up in git ls-files detection.
        (self.repo_owned_drift / "untracked.rs").write_text("fn main() {}\n", encoding="utf-8")
        # Stale .venv pointing to old 3.12.13
        (self.repo_owned_drift / ".venv").mkdir()
        (self.repo_owned_drift / ".venv" / "pyvenv.cfg").write_text("version = 3.12.13\n", encoding="utf-8")

        # 2) Owned parent + child repo testing inheritance & .bak exclusion (antigravity)
        self.repo_parent = self.root / "freeride"
        self.repo_parent.mkdir(parents=True)
        (self.repo_parent / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
        self.repo_child = self.repo_parent / "child-py"
        self.repo_child.mkdir(parents=True)
        (self.repo_child / "main.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo_child / "old.go.bak").write_text("package main\n", encoding="utf-8")

        # 3) Non-owned real git repo on main (claude) with backlog/config.yml
        self.repo_claude = self.root / "claude-tool"
        (self.repo_claude / "backlog" / "drafts").mkdir(parents=True)
        (self.repo_claude / "hook.py").write_text("pass\n", encoding="utf-8")
        (self.repo_claude / ".tool-versions").write_text(
            "python 3.12.13\n# @oss sh  shellcheck  v0.11.0\n",
            encoding="utf-8",
        )
        (self.repo_claude / "backlog" / "config.yml").write_text("project_name: ct\n", encoding="utf-8")
        _git_init_and_commit(self.repo_claude, branch="main")

        # 4) Non-owned real git repo checked out on active task/TASK-99 branch (claude-other)
        self.repo_claude_busy = self.root / "claude-busy"
        (self.repo_claude_busy / "backlog" / "drafts").mkdir(parents=True)
        (self.repo_claude_busy / "worker.py").write_text("pass\n", encoding="utf-8")
        (self.repo_claude_busy / "backlog" / "config.yml").write_text("project_name: cb\n", encoding="utf-8")
        _git_init_and_commit(self.repo_claude_busy, branch="task/TASK-99")

        (self.manifest / "repos.tsv").write_text(
            "dev-tools/dev-toolchain\tgit@example:dt.git\tantigravity\n"
            "dev-tools/alpha\tgit@example:alpha.git\tantigravity\n"
            "freeride\tgit@example:fr.git\tantigravity\n"
            "freeride/child-py\tgit@example:child.git\tantigravity\n"
            "claude-tool\tgit@example:ct.git\tclaude\n"
            "claude-busy\tgit@example:cb.git\tclaude-other\n",
            encoding="utf-8",
        )

        self.env_obj = RuntimeEnv(
            repo_root=str(self.global_tv.parent),
            githubs_root=str(self.root),
            home=str(self.home),
            manifest_dir=str(self.manifest),
            global_tool_versions=str(self.global_tv),
        )

        self.sub_env = dict(os.environ)
        self.sub_env.update(
            HOME=str(self.home),
            WORKSPACE_ROOT=str(self.root),
            WORKSPACE_MANIFEST_DIR=str(self.manifest),
            TOOL_VERSIONS_FILE=str(self.global_tv),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_real_git_detection_confidence_fixtures_and_ignore(self) -> None:
        alpha_det = detect_runtimes(str(self.repo_owned_drift))
        self.assertEqual(alpha_det["python"].confidence, "manifest")
        self.assertEqual(alpha_det["nodejs"].confidence, "source")
        self.assertEqual(alpha_det["golang"].confidence, "fixture")
        # Untracked .rs file must NOT be reported in a real git repository.
        self.assertNotIn("rust", alpha_det)

        child_det = detect_runtimes(str(self.repo_child))
        self.assertEqual(child_det["python"].confidence, "source")
        self.assertNotIn("golang", child_det)

        # Inspecting all runtimes: alpha has ONLY python VERSION_DRIFT
        # (golang is fixture-only, nodejs is @runtime-ignore).
        _, reports = inspect_workspace(self.env_obj)
        by_rel = {r.rel_path: r for r in reports}
        self.assertEqual(
            [(f.code, f.runtime) for f in by_rel["dev-tools/alpha"].findings],
            [("VERSION_DRIFT", "python")],
        )

        # With manifest_only=True, child-py (source-only .py) emits no MISSING_PIN.
        _, reports_m = inspect_workspace(self.env_obj, runtime_filter="python", manifest_only=True)
        by_rel_m = {r.rel_path: r for r in reports_m}
        self.assertEqual(by_rel_m["freeride/child-py"].findings, ())

    def test_verify_exec_catches_venv_mismatch_exec_mismatch_and_path_shadowing(self) -> None:
        fake_path_dir = self.base / "shadow-bin"
        fake_path_dir.mkdir()
        shadow_py = _write_executable(fake_path_dir / "python3", "#!/bin/sh\necho Python 3.9.0\n")
        real_asdf_py = _write_executable(self.base / "asdf-py314", "#!/bin/sh\necho Python 3.14.11\n")
        stub_asdf = _write_executable(
            self.base / "asdf-exec",
            (
                "#!/bin/sh\n"
                "if [ \"$1\" = \"current\" ]; then\n"
                "  printf 'Name   Version Source True\\n'\n"
                "  printf 'python 3.14.11 /tmp/.tool-versions true\\n'\n"
                "  exit 0\n"
                "fi\n"
                "if [ \"$1\" = \"which\" ] && [ \"$2\" = \"python3\" ]; then\n"
                f"  printf '{real_asdf_py}\\n'\n"
                "  exit 0\n"
                "fi\n"
                "exit 1\n"
            ),
        )
        old_asdf = os.environ.get("DEV_TOOLCHAIN_ASDF_BIN")
        old_path = os.environ.get("PATH", "")
        os.environ["DEV_TOOLCHAIN_ASDF_BIN"] = str(stub_asdf)
        os.environ["PATH"] = f"{fake_path_dir}:{old_path}"
        try:
            # First update alpha's pin to 3.14.11 so only exec/venv/shadow findings fire.
            (self.repo_owned_drift / ".tool-versions").write_text(
                "python 3.14.11\n# @runtime-ignore nodejs\n",
                encoding="utf-8",
            )
            _, reports = inspect_workspace(self.env_obj, runtime_filter="python", verify_exec=True)
            by_rel = {r.rel_path: r for r in reports}
            codes = {f.code for f in by_rel["dev-tools/alpha"].findings}
            self.assertIn("VENV_MISMATCH", codes)
            self.assertIn("PATH_SHADOWED", codes)
            self.assertTrue(shadow_py.exists())

            # Fixing .venv to 3.14.11 clears VENV_MISMATCH.
            (self.repo_owned_drift / ".venv" / "pyvenv.cfg").write_text("version = 3.14.11\n", encoding="utf-8")
            _, reports_fixed = inspect_workspace(self.env_obj, runtime_filter="python", verify_exec=True)
            codes_fixed = {f.code for f in {r.rel_path: r for r in reports_fixed}["dev-tools/alpha"].findings}
            self.assertNotIn("VENV_MISMATCH", codes_fixed)
            self.assertIn("PATH_SHADOWED", codes_fixed)

            # Transient shim-injected installs/python/<ver>/bin ahead of shims/ must NOT trigger false PATH_SHADOWED.
            fake_install_parent = self.base / "data" / "installs" / "python" / "3.14.11" / "bin"
            fake_install_child = self.base / "data" / "installs" / "python" / "3.12.13" / "bin"
            fake_shims = self.base / "data" / "shims"
            for d in (fake_install_parent, fake_install_child, fake_shims):
                d.mkdir(parents=True, exist_ok=True)
            _write_executable(fake_install_parent / "python3", "#!/bin/sh\necho Python 3.14.11\n")
            child_target = _write_executable(fake_install_child / "python3", "#!/bin/sh\necho Python 3.12.13\n")
            _write_executable(fake_shims / "python3", "#!/bin/sh\necho shim\n")
            stub_shim = _write_executable(
                self.base / "asdf-shim-check",
                (
                    "#!/bin/sh\n"
                    "if [ \"$1\" = \"current\" ]; then\n"
                    "  printf 'Name   Version Source Installed\\n'\n"
                    "  printf 'python 3.12.13 /tmp/.tool-versions true\\n'\n"
                    "  exit 0\n"
                    "fi\n"
                    "if [ \"$1\" = \"which\" ] && [ \"$2\" = \"python3\" ]; then\n"
                    f"  printf '{child_target}\\n'\n"
                    "  exit 0\n"
                    "fi\n"
                    "exit 1\n"
                ),
            )
            os.environ["DEV_TOOLCHAIN_ASDF_BIN"] = str(stub_shim)
            os.environ["PATH"] = f"{fake_install_parent}:{fake_shims}:{old_path}"
            _, reports_shim = inspect_workspace(self.env_obj, runtime_filter="python", verify_exec=True)
            claude_codes = {f.code for f in {r.rel_path: r for r in reports_shim}["claude-tool"].findings}
            self.assertNotIn("PATH_SHADOWED", claude_codes)
        finally:
            os.environ["PATH"] = old_path
            if old_asdf is None:
                os.environ.pop("DEV_TOOLCHAIN_ASDF_BIN", None)
            else:
                os.environ["DEV_TOOLCHAIN_ASDF_BIN"] = old_asdf

    def test_patch_owner_guard_idempotent_drafts_and_active_branch_protection(self) -> None:
        _, reports = inspect_workspace(self.env_obj, runtime_filter="python")
        plan = plan_runtime_patches(
            reports,
            self.env_obj,
            "python",
            "3.14.11",
            actor="antigravity",
        )
        by_rel = {i.rel_path: i for i in plan}
        self.assertEqual(by_rel["dev-tools/alpha"].action, "update")
        self.assertEqual(by_rel["freeride/child-py"].action, "add")
        self.assertEqual(by_rel["claude-tool"].action, "skip_owner")
        self.assertEqual(by_rel["claude-busy"].action, "skip_owner")

        # 1) Dry-run must leave every file untouched.
        apply_patch_plan(plan, dry_run=True, actor="antigravity")
        self.assertIn("3.12.13", (self.repo_owned_drift / ".tool-versions").read_text(encoding="utf-8"))
        self.assertFalse((self.repo_child / ".tool-versions").exists())

        # 2) First --apply --create-drafts creates draft on main (claude-tool) and defers on task/TASK-99 (claude-busy).
        draft_log = self.base / "draft_calls.log"
        stub_backlog = _write_executable(
            self.base / "backlog",
            (
                "#!/bin/sh\n"
                f"echo \"CALL:$1:$2\" >> \"{draft_log}\"\n"
                "cat > backlog/drafts/draft-99-py314.md <<'EOF'\n"
                "title: .tool-versions python 버전을 3.14.11으로 고정\n"
                "EOF\n"
                "echo \"Created draft DRAFT-99\"\n"
            ),
        )
        first = apply_patch_plan(
            plan,
            dry_run=False,
            actor="antigravity",
            create_drafts=True,
            backlog_bin=str(stub_backlog),
        )
        first_by_rel = {i.rel_path: i for i in first}
        self.assertEqual(
            (self.repo_owned_drift / ".tool-versions").read_text(encoding="utf-8"),
            "python 3.14.11\n# @runtime-ignore nodejs\n# @oss python  ruff  0.16.5\n",
        )
        self.assertEqual((self.repo_child / ".tool-versions").read_text(encoding="utf-8"), "python 3.14.11\n")
        self.assertIn("python 3.12.13", (self.repo_claude / ".tool-versions").read_text(encoding="utf-8"))
        self.assertIn("DRAFT-99", first_by_rel["claude-tool"].draft_status)
        self.assertIn("task/TASK-99", first_by_rel["claude-busy"].draft_status)
        self.assertEqual(len(draft_log.read_text(encoding="utf-8").splitlines()), 1)

        # 3) Running a SECOND time must be idempotent: skip creating a duplicate draft!
        second = apply_patch_plan(
            plan,
            dry_run=False,
            actor="antigravity",
            create_drafts=True,
            backlog_bin=str(stub_backlog),
        )
        second_by_rel = {i.rel_path: i for i in second}
        self.assertIn("중복 생성 생략", second_by_rel["claude-tool"].draft_status)
        self.assertEqual(len(draft_log.read_text(encoding="utf-8").splitlines()), 1)

    def test_cli_via_install_sh_and_system_python39(self) -> None:
        proc = subprocess.run(
            ["sh", str(INSTALL_SH), "runtime", "matrix", "--runtime", "python", "--format", "json"],
            env=self.sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["global_ssot"]["python"], "3.14.11")
        self.assertEqual(len(data["repositories"]), 6)

        insp = subprocess.run(
            [
                SYSTEM_PYTHON,
                str(SCRIPTS_DIR / "runtime"),
                "inspect",
                str(self.repo_owned_drift),
                "--format",
                "json",
            ],
            env=self.sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(insp.returncode, 0, msg=insp.stderr)
        insp_data = json.loads(insp.stdout)
        self.assertEqual(insp_data[0]["rel_path"], "dev-tools/alpha")
        self.assertEqual(insp_data[0]["ignored_runtimes"], ["nodejs"])

        chk = subprocess.run(
            [SYSTEM_PYTHON, str(SCRIPTS_DIR / "runtime"), "check", "--runtime", "python", "--format", "json"],
            env=self.sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(chk.returncode, 1, msg=chk.stdout + chk.stderr)
        chk_data = json.loads(chk.stdout)
        self.assertFalse(chk_data["ok"])
        self.assertGreaterEqual(chk_data["count"], 3)


if __name__ == "__main__":
    unittest.main()

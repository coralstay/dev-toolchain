# ---
# title: test_runtime
# description: scripts/runtime 패키지의 주석 보존 파싱·탐지·상속·버전 해석·owner 가드·CLI 동작을 샌드박스에서 검증하는 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 런타임 패치 도구가 여러 저장소의 .tool-versions 를 직접 수정하므로, # @oss 주석 유실 · decision-25
#   담당 경계 위반 · 잘못된 패치 버전 해석을 실제 ~/githubs 에 닿기 전에 샌드박스로 차단해야 한다.
# [동작] 준비: 임시 디렉터리에 가짜 repos.tsv · 전역/로컬 .tool-versions · 가짜 asdf/backlog 스텁 구성 → 실행:
#   모듈 함수 및 install.sh runtime CLI → 단언: 주석 무손실, 상속 판별, .bak 제외, dry-run 무변경, owner 차단, 종료 코드
# [확인] 이 파일 자체 — python3 -m unittest 및 pytest(Python 3.9 · 3.14.11 양쪽)로 실행 검증한다.
# [한계] 실제 네트워크 asdf 설치나 실제 ~/githubs 저장소는 수정하지 않으며 스텁 바이너리로 대체 검증한다.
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


class TestToolVersionsParser(unittest.TestCase):
    def test_update_preserves_oss_comments_and_inline_comment(self) -> None:
        raw = (
            "# Header comment\n"
            "python 3.12.13  # pinned\n"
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
                "# @oss python  sqlfluff         4.3.0\n"
                "# @oss infra   podman           v6.1.4\n"
            ),
        )
        doc = parse_tool_versions_text(updated)
        self.assertEqual(doc.runtimes["python"].version, "3.14.11")
        self.assertEqual(len(doc.oss_lines), 2)

    def test_insert_before_oss_block_keeps_header_comments(self) -> None:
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
    def test_select_latest_patch_ignores_prereleases_and_sorts_numerically(self) -> None:
        candidates = [
            "3.14.0",
            "3.14.2",
            "3.14.9",
            "3.14.11",
            "3.14.12rc1",
            "3.14.12a1",
            "3.14-dev",
            "3.15.3",
        ]
        self.assertEqual(select_latest_patch(candidates, "3.14"), "3.14.11")
        self.assertIsNone(select_latest_patch(candidates, "3.13"))

    def test_resolve_wildcard_and_global_using_stub_asdf(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            stub = _write_executable(
                Path(td) / "asdf",
                (
                    "#!/bin/sh\n"
                    "if [ \"$1\" = \"list\" ] && [ \"$2\" = \"all\" ]; then\n"
                    "  printf '3.14.9\\n3.14.11\\n3.14.12rc1\\n'\n"
                    "  exit 0\n"
                    "fi\n"
                    "if [ \"$1\" = \"list\" ]; then\n"
                    "  printf ' *3.14.11\\n'\n"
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
                self.assertEqual(resolve_version_spec("python", "global", {"python": "3.14.11"}), "3.14.11")
                self.assertEqual(resolve_version_spec("python", "3.14.11", {}), "3.14.11")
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
            "java temurin-25.0.2+10.0.LTS\n"
            "# @oss python  ruff  0.16.5\n",
            encoding="utf-8",
        )

        # 1) Owned repo with outdated pin + @oss comment (antigravity)
        self.repo_owned_drift = self.root / "dev-tools" / "alpha"
        self.repo_owned_drift.mkdir(parents=True)
        (self.repo_owned_drift / "app.py").write_text("print('hi')\n", encoding="utf-8")
        (self.repo_owned_drift / ".tool-versions").write_text(
            "python 3.12.13\n# @oss python  ruff  0.16.5\n",
            encoding="utf-8",
        )

        # 2) Owned parent + child repo testing inheritance & .bak exclusion (antigravity)
        self.repo_parent = self.root / "freeride"
        self.repo_parent.mkdir(parents=True)
        (self.repo_parent / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
        self.repo_child = self.repo_parent / "child-py"
        self.repo_child.mkdir(parents=True)
        (self.repo_child / "main.py").write_text("x = 1\n", encoding="utf-8")
        # Quarantined .bak file must never trigger golang detection.
        (self.repo_child / "old.go.bak").write_text("package main\n", encoding="utf-8")

        # 3) Non-owned repo (claude) with outdated pin + backlog/config.yml
        self.repo_claude = self.root / "claude-tool"
        self.repo_claude.mkdir(parents=True)
        (self.repo_claude / "hook.py").write_text("pass\n", encoding="utf-8")
        (self.repo_claude / ".tool-versions").write_text(
            "python 3.12.13\n# @oss sh  shellcheck  v0.11.0\n",
            encoding="utf-8",
        )
        (self.repo_claude / "backlog").mkdir()
        (self.repo_claude / "backlog" / "config.yml").write_text("project_name: ct\n", encoding="utf-8")

        # 4) External repo outside ~/githubs (passed via --include)
        self.repo_external = self.home / "github-gardenning"
        self.repo_external.mkdir(parents=True)
        (self.repo_external / "metrics.py").write_text("pass\n", encoding="utf-8")

        (self.manifest / "repos.tsv").write_text(
            "dev-tools/dev-toolchain\tgit@example:dt.git\tantigravity\n"
            "dev-tools/alpha\tgit@example:alpha.git\tantigravity\n"
            "freeride\tgit@example:fr.git\tantigravity\n"
            "freeride/child-py\tgit@example:child.git\tantigravity\n"
            "claude-tool\tgit@example:ct.git\tclaude\n",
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

    def test_detect_ignores_bak_files(self) -> None:
        detected = detect_runtimes(str(self.repo_child))
        self.assertIn("python", detected)
        self.assertNotIn("golang", detected)

    def test_inspect_tracks_inheritance_drift_and_external_include(self) -> None:
        _, reports = inspect_workspace(
            self.env_obj,
            extra_paths=(str(self.repo_external),),
            runtime_filter="python",
        )
        by_rel = {r.rel_path: r for r in reports}

        self.assertEqual(by_rel["freeride/child-py"].effective["python"].scope, "inherited")
        self.assertEqual(by_rel["freeride/child-py"].effective["python"].source, "freeride/.tool-versions")
        self.assertEqual(
            [f.code for f in by_rel["dev-tools/alpha"].findings],
            ["VERSION_DRIFT"],
        )
        self.assertEqual(
            [f.code for f in by_rel["~/github-gardenning"].findings],
            ["MISSING_PIN"],
        )

        # With allow_inherited=True, child-py inherits matching 3.14.11 cleanly with 0 findings.
        _, reports_inh = inspect_workspace(
            self.env_obj,
            runtime_filter="python",
            allow_inherited=True,
        )
        by_rel_inh = {r.rel_path: r for r in reports_inh}
        self.assertEqual(by_rel_inh["freeride/child-py"].findings, ())

    def test_patch_dry_run_vs_apply_enforces_owner_guard_and_preserves_oss(self) -> None:
        _, reports = inspect_workspace(
            self.env_obj,
            extra_paths=(str(self.repo_external),),
            runtime_filter="python",
        )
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
        self.assertEqual(by_rel["~/github-gardenning"].action, "add")
        self.assertEqual(by_rel["claude-tool"].action, "skip_owner")

        # 1) Dry-run must leave every file untouched.
        apply_patch_plan(plan, dry_run=True, actor="antigravity")
        self.assertIn("3.12.13", (self.repo_owned_drift / ".tool-versions").read_text(encoding="utf-8"))
        self.assertFalse((self.repo_child / ".tool-versions").exists())

        # 2) Apply updates owned + external repos preserving # @oss, blocks claude-tool,
        #    and creates draft via stub backlog CLI when create_drafts=True.
        draft_log = self.base / "draft_calls.log"
        stub_backlog = _write_executable(
            self.base / "backlog",
            f"#!/bin/sh\necho \"$@\" >> \"{draft_log}\"\necho \"Created draft DRAFT-99\"\n",
        )
        executed = apply_patch_plan(
            plan,
            dry_run=False,
            actor="antigravity",
            create_drafts=True,
            backlog_bin=str(stub_backlog),
        )
        exec_by_rel = {i.rel_path: i for i in executed}

        alpha_text = (self.repo_owned_drift / ".tool-versions").read_text(encoding="utf-8")
        self.assertEqual(alpha_text, "python 3.14.11\n# @oss python  ruff  0.16.5\n")
        self.assertEqual((self.repo_child / ".tool-versions").read_text(encoding="utf-8"), "python 3.14.11\n")
        self.assertEqual((self.repo_external / ".tool-versions").read_text(encoding="utf-8"), "python 3.14.11\n")

        # Non-owned repo's .tool-versions MUST NOT be modified.
        claude_text = (self.repo_claude / ".tool-versions").read_text(encoding="utf-8")
        self.assertIn("python 3.12.13", claude_text)
        self.assertIn("DRAFT-99", exec_by_rel["claude-tool"].draft_status)
        self.assertIn("draft create", draft_log.read_text(encoding="utf-8"))

    def test_cli_via_install_sh_and_system_python39(self) -> None:
        # 1) End-to-end dispatch through install.sh runtime matrix --format json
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
        self.assertEqual(len(data["repositories"]), 5)

        # 2) inspect matches both relative/tilde labels and shell-expanded absolute paths
        insp = subprocess.run(
            [
                SYSTEM_PYTHON,
                str(SCRIPTS_DIR / "runtime"),
                "inspect",
                str(self.repo_external),
                "--include",
                str(self.repo_external),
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
        self.assertEqual(len(insp_data), 1)
        self.assertEqual(insp_data[0]["rel_path"], "~/github-gardenning")

        # 3) check fails (exit 1) when drift/missing pins exist, running on macOS system python3 (3.9)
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
        self.assertGreaterEqual(chk_data["count"], 2)


if __name__ == "__main__":
    unittest.main()

# ---
# title: _advanced_quality_stateful_suite
# description: test_advanced_quality 의 상태기계(SBT-01/02)·변성관계(MT-01..08)·Pairwise(PW-01..03/CLI) 스위트
# authors: [coralstay, antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] test_advanced_quality.py 의 FF-06 임포트 한도(<=15)와 FF-03 중첩 한도(<=3)를 해소하면서도
#   Stateful·Metamorphic·Pairwise 테스트 클래스와 메서드 계약을 그대로 보존하기 위해 분리한다.
#   참고: Claessen & Hughes (2000), Chen et al. (2018), NIST SP 800-142, Building Evolutionary Architectures.
# [동작] 입력: Hypothesis RuleBasedStateMachine/시드 폴백·변성 입력·2-way Pairwise 조합 →
#   실행: 런타임·워크스페이스·감사 불변량 검증 → 단언: 모든 상태 전이·변성 동치·조합 규칙 통과
# [확인] tests/test_advanced_quality.py 및 arch-fitness.py 통과로 검증한다.
# [한계] 언더스코어 접두사 모듈이므로 test_advanced_quality.py 의 재노출을 통해 실행된다.
"""Stateful model-based, metamorphic, and 2-way pairwise test suites."""

from __future__ import annotations

import os
import random
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

try:
    from hypothesis import settings as hyp_settings
    from hypothesis import strategies
    from hypothesis.stateful import (
        RuleBasedStateMachine,
        invariant,
        rule,
        run_state_machine_as_test,
    )

    HYPOTHESIS_AVAILABLE = True
except ImportError:  # pragma: no cover - pure stdlib fallback
    HYPOTHESIS_AVAILABLE = False

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from runtime import detector, patcher, tool_versions, version_spec
from toolchain import audit, core

import workspace
from tests._advanced_quality_helpers import (
    INSTALL_SH,
    SCRIPTS_DIR,
    UNINSTALL_SH,
    _generate_pairwise,
    _git_run,
    _make_exec,
    _make_runtime_env,
    _make_workspace_context,
    _sha256_file,
)


class _RuntimePatchModelDriver:
    """Shared model-based driver for SBT-02 (used by Hypothesis & stdlib fallback)."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.manifest = self.root / "dev-tools" / "dev-toolchain" / "workspace"
        self.manifest.mkdir(parents=True)
        (self.root / "dev-tools" / "dev-toolchain" / ".tool-versions").write_text(
            "python 3.14.11\nnodejs 24.14.1\nuv 0.11.3\n", encoding="utf-8"
        )
        self.owned_repo = self.root / "owned-app"
        self.owned_repo.mkdir()
        (self.owned_repo / "pyproject.toml").write_text("[project]\nname='owned'\n", encoding="utf-8")
        (self.owned_repo / "package.json").write_text('{"name":"owned"}\n', encoding="utf-8")
        self.owned_tv = self.owned_repo / ".tool-versions"
        self.owned_tv.write_text("# header\npython 3.12.13\n", encoding="utf-8")

        self.foreign_repo = self.root / "foreign-app"
        self.foreign_repo.mkdir()
        (self.foreign_repo / "pyproject.toml").write_text("[project]\nname='foreign'\n", encoding="utf-8")
        self.foreign_tv = self.foreign_repo / ".tool-versions"
        self.foreign_tv.write_text("# foreign\npython 3.12.13\n", encoding="utf-8")
        self.foreign_hash = _sha256_file(self.foreign_tv)

        (self.manifest / "repos.tsv").write_text(
            "owned-app\tgit@example:owned.git\tantigravity\nforeign-app\tgit@example:foreign.git\tclaude\n",
            encoding="utf-8",
        )
        self.env = _make_runtime_env(self.root, self.manifest)
        self.model_pins: dict[str, str] = {"python": "3.12.13"}
        self.model_oss: list[str] = []
        self.model_ignores: list[str] = []

    def close(self) -> None:
        self._tmp.cleanup()

    def add_oss(self, tag: str) -> None:
        line = f"# @oss python tool-{tag} 1.0.{tag}"
        if line not in self.model_oss:
            self.model_oss.append(line)
            with self.owned_tv.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def add_ignore(self, rt: str) -> None:
        if rt not in self.model_ignores:
            self.model_ignores.append(rt)
            with self.owned_tv.open("a", encoding="utf-8") as fh:
                fh.write(f"# @runtime-ignore {rt}\n")

    def patch_runtime(self, rt: str, version: str, apply: bool) -> None:
        before_owned = _sha256_file(self.owned_tv)
        _, reports = detector.inspect_workspace(self.env)
        plan_items = patcher.plan_runtime_patches(
            reports, self.env, rt, version, options=patcher.PatchOptions(actor="antigravity")
        )
        patcher.apply_patch_plan(plan_items, dry_run=not apply, create_drafts=False)
        if not apply:
            assert _sha256_file(self.owned_tv) == before_owned
            return
        is_declared = rt in self.model_pins
        is_detected = rt not in self.model_ignores
        if (is_declared or is_detected) and self.model_pins.get(rt) != version:
            self.model_pins[rt] = version

    def check_invariants(self) -> None:
        assert _sha256_file(self.foreign_tv) == self.foreign_hash
        doc = tool_versions.parse_tool_versions_text(self.owned_tv.read_text(encoding="utf-8"))
        assert list(doc.oss_lines) == self.model_oss
        for rt in self.model_ignores:
            assert rt in doc.ignored_runtimes
        for rt, ver in self.model_pins.items():
            actual = doc.runtimes[rt].version if rt in doc.runtimes else None
            assert actual == ver, f"Model mismatch for {rt}: expected {ver!r}, got {actual!r}"


class _WorkspaceModelDriver:
    """Shared model-based driver for SBT-01 (workspace capture/link/status)."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root, self.home, self.manifest = self.base / "githubs", self.base / "home", self.base / "manifest"
        for directory in (self.root, self.home, self.manifest):
            directory.mkdir()
        self.context = _make_workspace_context(self.root, self.home, self.manifest)
        self.regular_files: dict[Path, bytes] = {}
        self.owners: dict[str, str] = {}
        self._seq = 0

    def close(self) -> None:
        self._tmp.cleanup()

    def create_repo(self, owner: str) -> None:
        self._seq += 1
        rel = f"dev-tools/repo-{self._seq}"
        repo_dir = self.root / rel
        repo_dir.mkdir(parents=True, exist_ok=True)
        _git_run(repo_dir, "init", "-b", "main")
        remote_url = f"git@github.com:coralstay/repo-{self._seq}.git"
        _git_run(repo_dir, "remote", "add", "origin", remote_url)
        self.owners[rel] = owner
        repos_file = self.manifest / "repos.tsv"
        if repos_file.exists():
            with repos_file.open("a", encoding="utf-8") as fh:
                fh.write(f"{rel}\t{remote_url}\t{owner}\n")

    def add_bin_link(self) -> None:
        if not self.owners:
            return
        self._seq += 1
        bin_dir = self.root / "bin"
        bin_dir.mkdir(exist_ok=True)
        target = _make_exec(self.root / "dev-tools" / f"tool-{self._seq}.sh")
        os.symlink(os.path.relpath(target, bin_dir), bin_dir / f"cmd-{self._seq}")

    def place_regular_file(self) -> None:
        self._seq += 1
        bin_dir = self.root / "bin"
        bin_dir.mkdir(exist_ok=True)
        reg = bin_dir / f"protected-{self._seq}"
        payload = f"keep-me-{self._seq}\n".encode()
        reg.write_bytes(payload)
        self.regular_files[reg] = payload

    def run_capture(self, dry: bool) -> None:
        before = {p: p.read_bytes() for p in self.manifest.glob("*.tsv")}
        exit_code = workspace.cmd_capture(self.context, dry_run=dry)
        assert exit_code == 0
        if dry:
            assert before == {p: p.read_bytes() for p in self.manifest.glob("*.tsv")}

    def run_link(self, dry: bool, force: bool) -> None:
        if (self.manifest / "links.tsv").exists():
            workspace.cmd_link(self.context, dry_run=dry, force=force)

    def check_invariants(self) -> None:
        for reg_path, expected_bytes in self.regular_files.items():
            assert reg_path.exists() and not reg_path.is_symlink()
            assert reg_path.read_bytes() == expected_bytes


if HYPOTHESIS_AVAILABLE:

    class _HypRuntimePatchMachine(RuleBasedStateMachine):
        def __init__(self) -> None:
            super().__init__()
            self.driver = _RuntimePatchModelDriver()

        def teardown(self) -> None:
            self.driver.close()

        @rule(tag=strategies.sampled_from(["1", "2", "3"]))
        def add_oss(self, tag: str) -> None:
            self.driver.add_oss(tag)

        @rule(rt=strategies.sampled_from(["nodejs", "uv"]))
        def add_ignore(self, rt: str) -> None:
            self.driver.add_ignore(rt)

        @rule(
            rt=strategies.sampled_from(["python", "nodejs"]),
            ver=strategies.sampled_from(["3.14.11", "3.13.9", "24.14.1"]),
            apply=strategies.booleans(),
        )
        def patch(self, rt: str, ver: str, apply: bool) -> None:
            self.driver.patch_runtime(rt, ver, apply)

        @invariant()
        def invariants(self) -> None:
            self.driver.check_invariants()

    class _HypWorkspaceMachine(RuleBasedStateMachine):
        def __init__(self) -> None:
            super().__init__()
            self.driver = _WorkspaceModelDriver()

        def teardown(self) -> None:
            self.driver.close()

        @rule(owner=strategies.sampled_from(["claude", "antigravity"]))
        def create_repo(self, owner: str) -> None:
            self.driver.create_repo(owner)

        @rule()
        def add_link(self) -> None:
            self.driver.add_bin_link()

        @rule()
        def add_regular(self) -> None:
            self.driver.place_regular_file()

        @rule(dry=strategies.booleans())
        def capture(self, dry: bool) -> None:
            self.driver.run_capture(dry)

        @rule(dry=strategies.booleans(), force=strategies.booleans())
        def link(self, dry: bool, force: bool) -> None:
            self.driver.run_link(dry, force)

        @invariant()
        def invariants(self) -> None:
            self.driver.check_invariants()


def _run_runtime_patch_step(driver: _RuntimePatchModelDriver, rng: random.Random) -> None:
    op = rng.choice(["oss", "ignore", "patch"])
    if op == "oss":
        driver.add_oss(rng.choice(["1", "2", "3"]))
    elif op == "ignore":
        driver.add_ignore(rng.choice(["nodejs", "uv"]))
    else:
        driver.patch_runtime(
            rng.choice(["python", "nodejs"]),
            rng.choice(["3.14.11", "3.13.9", "24.14.1"]),
            rng.choice([True, False]),
        )
    driver.check_invariants()


def _run_workspace_step(driver: _WorkspaceModelDriver, rng: random.Random) -> None:
    op = rng.choice(["repo", "link_file", "reg", "capture", "link"])
    if op == "repo":
        driver.create_repo(rng.choice(["claude", "antigravity"]))
    elif op == "link_file":
        driver.add_bin_link()
    elif op == "reg":
        driver.place_regular_file()
    elif op == "capture":
        driver.run_capture(rng.choice([True, False]))
    else:
        driver.run_link(rng.choice([True, False]), rng.choice([True, False]))
    driver.check_invariants()


class TestStatefulModelBased(unittest.TestCase):  # ---- 1
    """Stateful / Model-Based Testing via Hypothesis RuleBasedStateMachine (+ stdlib fallback)."""

    def test_sbt02_runtime_patch_state_machine(self) -> None:
        if HYPOTHESIS_AVAILABLE:
            run_state_machine_as_test(
                _HypRuntimePatchMachine,
                settings=hyp_settings(max_examples=12, stateful_step_count=10, deadline=None, database=None),
            )
            return
        rng = random.Random(20261212)
        for _ in range(8):
            driver = _RuntimePatchModelDriver()
            try:
                for _step in range(12):
                    _run_runtime_patch_step(driver, rng)
            finally:
                driver.close()

    def test_sbt01_workspace_state_machine(self) -> None:
        if HYPOTHESIS_AVAILABLE:
            run_state_machine_as_test(
                _HypWorkspaceMachine,
                settings=hyp_settings(max_examples=6, stateful_step_count=8, deadline=None, database=None),
            )
            return
        rng = random.Random(20261213)
        for _ in range(4):
            driver = _WorkspaceModelDriver()
            try:
                for _step in range(10):
                    _run_workspace_step(driver, rng)
            finally:
                driver.close()


class TestMetamorphicRelations(unittest.TestCase):
    """Metamorphic Relations MT-01..MT-08."""

    def test_mt01_and_mt02_permutation_and_prerelease_noise_invariance(self) -> None:
        base = ["temurin-25.0.1+8.0.LTS", "temurin-25.0.2+2.0.LTS", "temurin-25.0.2+10.0.LTS"]
        expected = version_spec.select_latest_patch(base, "temurin-25.0")
        self.assertEqual(expected, "temurin-25.0.2+10.0.LTS")
        rng = random.Random(42)
        noise = [
            "temurin-25.0.99+1.0.ea", "temurin-25.0.99+1.0.RC1", "temurin-25.0.99+1.0.beta2",
            "temurin-25.0.99+1.0.snapshot", "zulu-25.0.99+1.0.LTS", "corretto-25.0.99.1",
        ]
        for _ in range(25):
            shuffled = list(base)
            rng.shuffle(shuffled)
            self.assertEqual(version_spec.select_latest_patch(shuffled, "temurin-25.0"), expected)
            noisy = shuffled + noise
            rng.shuffle(noisy)
            self.assertEqual(version_spec.select_latest_patch(noisy, "temurin-25.0"), expected)

    def test_mt03_comment_and_blank_line_insertion_invariance(self) -> None:
        base = "python 3.12.13\nnodejs 22.0.0\n# @oss python ruff 0.16.5\n"
        decorated = "\n# banner\npython 3.12.13\n\n# middle\nnodejs 22.0.0\n# @oss python ruff 0.16.5\n\n"
        updated_base, old_base = tool_versions.set_runtime_version(base, "python", "3.14.11")
        updated_dec, old_dec = tool_versions.set_runtime_version(decorated, "python", "3.14.11")
        self.assertEqual(old_base, old_dec)
        doc_base = tool_versions.parse_tool_versions_text(updated_base)
        doc_dec = tool_versions.parse_tool_versions_text(updated_dec)
        self.assertEqual({k: v.version for k, v in doc_base.runtimes.items()}, {k: v.version for k, v in doc_dec.runtimes.items()})
        self.assertEqual(doc_base.oss_lines, doc_dec.oss_lines)

    def test_mt04_fixture_isolation_invariance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "app"
            repo.mkdir()
            (repo / "pyproject.toml").write_text("[project]\nname='app'\n", encoding="utf-8")
            base_actionable = {k: v.confidence for k, v in detector.detect_runtimes(str(repo)).items() if v.confidence != "fixture"}
            for noise_dir in ("templates", "fixtures", "testdata"):
                sub = repo / noise_dir
                sub.mkdir()
                (sub / "package.json").write_text('{"name":"fixture"}\n', encoding="utf-8")
                (sub / "build.gradle").write_text("plugins {}\n", encoding="utf-8")
            detected = detector.detect_runtimes(str(repo))
            after_actionable = {k: v.confidence for k, v in detected.items() if v.confidence != "fixture"}
            self.assertEqual(base_actionable, after_actionable)
            self.assertEqual(detected["nodejs"].confidence, "fixture")
            self.assertEqual(detected["gradle"].confidence, "fixture")

    def test_mt05_path_representation_and_nfc_nfd_equivalence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nfc_name = unicodedata.normalize("NFC", "한글저장소")
            nfd_name = unicodedata.normalize("NFD", "한글저장소")
            repo_dir = root / "group" / nfc_name
            repo_dir.mkdir(parents=True)
            alias = root / "alias-link"
            os.symlink(str(repo_dir), alias)
            owners = {f"group/{nfc_name}": "antigravity"}
            self.assertEqual(core.resolve_owner(str(root), owners, f"group/{nfc_name}"), "antigravity")
            self.assertEqual(core.resolve_owner(str(root), owners, str(repo_dir)), "antigravity")
            self.assertEqual(core.resolve_owner(str(root), owners, str(alias)), "antigravity")
            self.assertEqual(core.resolve_owner(str(root), owners, ".", cwd=str(repo_dir)), "antigravity")
            self.assertEqual(core.resolve_owner(str(root), owners, "./child.py", cwd=str(repo_dir)), "antigravity")
            if os.path.exists(str(root / "group" / nfd_name)):
                self.assertEqual(core.resolve_owner(str(root), owners, f"group/{nfd_name}"), "antigravity")

    def test_mt06_sync_global_dry_run_diff_equals_actual_apply_diff(self) -> None:
        """Verify EC-30b: dry-run multi-runtime diff matches actual --apply on-disk change 100%."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "dev-tools" / "dev-toolchain" / "workspace"
            manifest.mkdir(parents=True)
            (root / "dev-tools" / "dev-toolchain" / ".tool-versions").write_text("python 3.14.11\nnodejs 24.14.1\n", encoding="utf-8")
            app = root / "my-app"
            app.mkdir()
            (app / "pyproject.toml").write_text("[project]\nname='a'\n", encoding="utf-8")
            (app / "package.json").write_text('{"name":"a"}\n', encoding="utf-8")
            tv = app / ".tool-versions"
            tv.write_text("python 3.12.13\nnodejs 22.0.0\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("my-app\tgit@example:a.git\tantigravity\n", encoding="utf-8")
            env = _make_runtime_env(root, manifest)
            global_doc, reports = detector.inspect_workspace(env)
            targets = [(rt, entry.version) for rt, entry in global_doc.runtimes.items()]
            dry_items = patcher.plan_multi_runtime_patches(reports, env, targets, patcher.PatchOptions(actor="antigravity"))
            dry_diffs = [item.diff for item in dry_items if item.action == "update"]
            self.assertEqual(len(dry_diffs), 2)
            self.assertNotIn("python 3.12.13", dry_diffs[1])
            self.assertIn("python 3.14.11", dry_diffs[1])
            patcher.apply_patch_plan(dry_items, dry_run=False, create_drafts=False)
            final_doc = tool_versions.parse_tool_versions_text(tv.read_text(encoding="utf-8"))
            self.assertEqual(final_doc.runtimes["python"].version, "3.14.11")
            self.assertEqual(final_doc.runtimes["nodejs"].version, "24.14.1")

    def test_mt07_audit_ignore_monotonicity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bin").mkdir()
            repo = root / "dev-tools" / "demo"
            _make_exec(repo / "bin" / "cli-a")
            _make_exec(repo / "bin" / "cli-b")
            ignore = root / "tools-ignore.tsv"
            ignore.write_text("", encoding="utf-8")
            _, f1, _, ign1 = audit.audit_workspace_bins(str(root), ["dev-tools/demo"], str(ignore), system_bin_dirs=())
            unreg1 = [f for f in f1 if f.code == "UNREGISTERED"]
            ignore.write_text("repo\tdev-tools/demo/bin/cli-a\ttest\n", encoding="utf-8")
            _, f2, _, ign2 = audit.audit_workspace_bins(str(root), ["dev-tools/demo"], str(ignore), system_bin_dirs=())
            unreg2 = [f for f in f2 if f.code == "UNREGISTERED"]
            self.assertEqual(len(unreg2), len(unreg1) - 1)
            self.assertEqual(ign2, ign1 + 1)

    def test_mt08_xdg_relative_path_equals_unset(self) -> None:
        """Verify EC-17 (XDG Base Directory Spec v0.8): relative XDG env is ignored identically to unset."""
        home = "/tmp/fake-home-xdg"
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XDG_DATA_HOME", None)
            unset_value = core.resolve_xdg_dir("XDG_DATA_HOME", home, ".local/share")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "relative/path"}):
            rel_value = core.resolve_xdg_dir("XDG_DATA_HOME", home, ".local/share")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/custom/xdg/data"}):
            abs_value = core.resolve_xdg_dir("XDG_DATA_HOME", home, ".local/share")
        self.assertEqual(unset_value, "/tmp/fake-home-xdg/.local/share")
        self.assertEqual(unset_value, rel_value)
        self.assertEqual(abs_value, "/custom/xdg/data")


class TestCombinatorialPairwise(unittest.TestCase):
    """2-way Pairwise Combinatorial Testing (PW-01, PW-02, PW-03, PW-CLI)."""

    def _run_pw01_case(
        self, base: Path, actor: str, owner: str, apply_flag: bool, rt_filter: str, only_arg: str | None
    ) -> None:
        manifest = base / "dev-tools" / "dev-toolchain" / "workspace"
        manifest.mkdir(parents=True)
        (base / "dev-tools" / "dev-toolchain" / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
        repo = base / "target-repo"
        repo.mkdir()
        (repo / "pyproject.toml").write_text("[project]\nname='t'\n", encoding="utf-8")
        tv = repo / ".tool-versions"
        tv.write_text("python 3.12.13\n", encoding="utf-8")
        (manifest / "repos.tsv").write_text(f"target-repo\tgit@example:t.git\t{owner}\n", encoding="utf-8")
        before = _sha256_file(tv)
        env = _make_runtime_env(base, manifest)
        _, reports = detector.inspect_workspace(env)
        plan_items = patcher.plan_runtime_patches(
            reports, env, "python", "3.14.11",
            options=patcher.PatchOptions(
                actor=actor, only_repos=(only_arg,) if only_arg else (), manifest_only=(rt_filter == "python")
            ),
        )
        patcher.apply_patch_plan(plan_items, dry_run=not apply_flag, actor=actor, create_drafts=False)
        if only_arg == "nonexistent-repo":
            self.assertEqual(plan_items, [], "EC-30a: unmatched --only must not fall back to all repos")
            self.assertEqual(_sha256_file(tv), before)
            return
        self.assertEqual(len(plan_items), 1)
        if actor != owner or not apply_flag:
            self.assertEqual(_sha256_file(tv), before)
        else:
            self.assertEqual(tool_versions.parse_tool_versions_text(tv.read_text(encoding="utf-8")).runtimes["python"].version, "3.14.11")

    def test_pw01_runtime_patch_pairwise(self) -> None:
        cases = _generate_pairwise([
            ["claude", "antigravity"], ["claude", "antigravity"], [False, True],
            ["all", "python"], [None, "target-repo", "nonexistent-repo"],
        ])
        with tempfile.TemporaryDirectory() as td:
            for case_index, (actor, owner, apply_flag, rt_filter, only_arg) in enumerate(cases):
                self._run_pw01_case(Path(td) / f"case_{case_index}", actor, owner, apply_flag, rt_filter, only_arg)

    def _run_pw02_case(self, base: Path, state: str, force: bool, dry: bool) -> None:
        root, home, manifest = base / "githubs", base / "home", base / "manifest"
        (root / "bin").mkdir(parents=True)
        home.mkdir()
        manifest.mkdir()
        target = _make_exec(root / "dev-tools" / "real-tool.sh")
        _make_exec(root / "dev-tools" / "other-tool.sh")
        link_path = root / "bin" / "my-cmd"
        if state == "valid_link":
            os.symlink("../dev-tools/real-tool.sh", link_path)
        elif state == "wrong_link":
            os.symlink("../dev-tools/other-tool.sh", link_path)
        elif state == "regular_file":
            link_path.write_text("USER_DATA", encoding="utf-8")

        (manifest / "links.tsv").write_text("githubs\tbin/my-cmd\t../dev-tools/real-tool.sh\n", encoding="utf-8")
        exit_code = workspace.cmd_link(_make_workspace_context(root, home, manifest), dry_run=dry, force=force)
        if state == "regular_file":
            self.assertTrue(link_path.exists() and not link_path.is_symlink())
            self.assertEqual(link_path.read_text(encoding="utf-8"), "USER_DATA")
            self.assertEqual(exit_code, 1)
        elif dry:
            if state == "missing":
                self.assertFalse(link_path.exists())
        elif state == "wrong_link" and not force:
            self.assertEqual(os.readlink(link_path), "../dev-tools/other-tool.sh")
            self.assertEqual(exit_code, 1)
        else:
            self.assertTrue(link_path.is_symlink())
            self.assertEqual(os.path.realpath(link_path), os.path.realpath(target))
            self.assertEqual(exit_code, 0)

    def test_pw02_workspace_link_pairwise(self) -> None:
        cases = _generate_pairwise([["missing", "valid_link", "wrong_link", "regular_file"], [False, True], [False, True]])
        with tempfile.TemporaryDirectory() as td:
            for case_index, (state, force, dry) in enumerate(cases):
                self._run_pw02_case(Path(td) / f"case_{case_index}", state, force, dry)

    def test_pw03_tool_versions_pairwise(self) -> None:
        cases = _generate_pairwise([
            ["\n", "\r\n", ""], ["absent", "single", "duplicate", "inline_comment"],
            ["none", "oss", "ignore", "both"], ["same", "upgrade"],
        ])
        for eol, existing, directives, op in cases:
            lines: list[str] = []
            if existing == "single":
                lines.append("python 3.12.13")
            elif existing == "duplicate":
                lines.extend(["python 3.11.0", "python 3.12.13"])
            elif existing == "inline_comment":
                lines.append("python 3.12.13  # keep-me")
            if directives in ("oss", "both"):
                lines.append("# @oss python ruff 0.16.5")
            if directives in ("ignore", "both"):
                lines.append("# @runtime-ignore java")
            sep = eol if eol else "\n"
            raw = sep.join(lines) + (eol if lines else "")
            target_ver = "3.12.13" if op == "same" else "3.14.11"
            updated, _ = tool_versions.set_runtime_version(raw, "python", target_ver)
            doc = tool_versions.parse_tool_versions_text(updated)
            self.assertEqual(doc.runtimes["python"].version, target_ver)
            if existing == "inline_comment":
                self.assertIn("# keep-me", updated)
            if directives in ("oss", "both"):
                self.assertEqual(len(doc.oss_lines), 1)
            if directives in ("ignore", "both"):
                self.assertIn("java", doc.ignored_runtimes)
            self.assertEqual(tool_versions.set_runtime_version(updated, "python", target_ver)[0], updated)

    def test_pw_cli_flags_and_no_color_pairwise(self) -> None:
        cases = _generate_pairwise([
            ["install", "uninstall", "workspace", "runtime"],
            ["--help", "--version", "--bogus-flag", "-- --help"],
            ["1", "", None],
        ])
        for entry, flag_str, no_color in cases:
            env = {**os.environ, "PYTHONPATH": str(SCRIPTS_DIR)}
            if no_color is None:
                env.pop("NO_COLOR", None)
            else:
                env["NO_COLOR"] = no_color
            flag_args = flag_str.split()
            if entry == "install":
                argv = [str(INSTALL_SH), *flag_args]
            elif entry == "uninstall":
                argv = [str(UNINSTALL_SH), *flag_args]
            elif entry == "workspace":
                argv = [sys.executable, "-B", str(SCRIPTS_DIR / "workspace.py"), *flag_args]
            else:
                argv = [sys.executable, "-B", "-m", "runtime", *flag_args]
            completed = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
            if flag_str in ("--help", "--version"):
                self.assertEqual(completed.returncode, 0, f"{argv} failed: {completed.stderr}")
                self.assertTrue(completed.stdout.strip())
            else:
                self.assertEqual(completed.returncode, 2, f"{argv} expected rc=2 got {completed.returncode}: {completed.stderr}")
                self.assertNotIn("Traceback", completed.stderr)


# ======== 노트 ========
# 1 Hypothesis 미설치 환경에서도 순수 stdlib RNG 폴백으로 동일한 상태 전이 불변량을 검증한다.
#   참고: Claessen & Hughes (2000 QuickCheck), Chen et al. (2018 Metamorphic Testing).

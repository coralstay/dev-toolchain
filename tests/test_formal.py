# ---
# title: test_formal
# description: dev-toolchain formal (status · install) 매니페스트 검증 · 상태 탐지 · 드라이런 · SHA-256 검증 단위 테스트
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-20'
# updated_date: '2026-12-20'
# ---
# [왜] 선택 정형·속성 검증 프로파일(workspace/formal-tools.tsv)이 매니페스트 손상·불일치 SHA-256·미승인 변경을
#   안전하게 차단하고 누락된 도구만 결정론적으로 계획·설치하는지 오프라인 단위 테스트로 보장한다.
# [동작] 실제 workspace/formal-tools.tsv 로드, 잘못된 TSV 거부, 카테고리 필터, 누락 도구 정렬 계획,
#   tla2tools.jar SHA-256 일치 배치와 불일치 차단, CLI status/install 드라이런·--apply·JSON 봉투를 단언한다.
# [확인] python3 -B -m unittest tests/test_formal.py -v 및 tests/test_advanced_quality.py(FF-01~07) 통과로 검증한다.
# [한계] 실제 외부 네트워크 다운로드와 Homebrew/elan 설치 실행은 모의 응답으로 대체하고 실환경 status로 별도 확인한다.
"""Unit tests for `dev-toolchain formal` optional verification profile."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from toolchain.core.errors import ManifestError  # noqa: E402
from toolchain.formal import FormalTool, FormalToolStatus, load_formal_tools, main  # noqa: E402
from toolchain.formal.installer import (  # noqa: E402
    install_verified_tlc_jar,
    probe_formal_tool,
)
from toolchain.formal.models import filter_formal_tools, plan_formal_installs  # noqa: E402


class _FakeHttpResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FormalProfileTests(unittest.TestCase):
    def test_real_formal_manifest_loads_cleanly(self) -> None:
        manifest_path = _REPO_ROOT / "workspace" / "formal-tools.tsv"
        tools = load_formal_tools(manifest_path)
        self.assertGreaterEqual(len(tools), 10)
        ids = {entry.tool_id for entry in tools}
        self.assertTrue({"z3", "alloy", "quint", "elan", "lean4", "tlc", "crosshair", "hypothesis"} <= ids)
        tlc_entry = next(entry for entry in tools if entry.tool_id == "tlc")
        self.assertIsNotNone(tlc_entry.expected_sha256)
        self.assertEqual(len(tlc_entry.expected_sha256 or ""), 64)

    def test_manifest_validation_rejects_bad_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            base = Path(tempdir)
            bad_provider = base / "bad-provider.tsv"
            bad_provider.write_text("x\tsmt\tunknown\tpkg\tbin\tnote\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                load_formal_tools(bad_provider)

            bad_jar = base / "bad-jar.tsv"
            bad_jar.write_text("tlc\tstate_machine\tjar\thttp://insecure/a.jar\ttlc\tno-sha\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                load_formal_tools(bad_jar)

            bad_pip = base / "bad-pip.tsv"
            bad_pip.write_text("hyp\tproperty\tpip-pkg\thypothesis\tpython3\tmissing-check\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                load_formal_tools(bad_pip)

            dup_ids = base / "dup.tsv"
            dup_ids.write_text("z3\tsmt\tbrew\tz3\tz3\ta\nz3\tsmt\tbrew\tz3\tz3\tb\n", encoding="utf-8")
            with self.assertRaises(ManifestError):
                load_formal_tools(dup_ids)

    def test_filter_and_missing_only_install_plan_order(self) -> None:
        entries = [
            FormalTool("mutmut", "mutation", "uv-tool", "mutmut", "mutmut", "mutation"),
            FormalTool("z3", "smt", "brew", "z3", "z3", "smt"),
            FormalTool("lean4", "theorem_prover", "elan", "leanprover/lean4:stable", "lean", "prover"),
            FormalTool("hypothesis", "property", "pip-pkg", "hypothesis", "python3", "check-import:hypothesis"),
        ]
        self.assertEqual([item.tool_id for item in filter_formal_tools(entries, "smt")], ["z3"])

        statuses = [
            FormalToolStatus(entries[0], installed=False, resolved_path=None, detail="missing"),
            FormalToolStatus(entries[1], installed=True, resolved_path="/bin/z3", detail="installed"),
            FormalToolStatus(entries[2], installed=False, resolved_path=None, detail="missing"),
            FormalToolStatus(entries[3], installed=False, resolved_path=None, detail="missing"),
        ]
        actions = plan_formal_installs(statuses, python_executable="/usr/bin/python3")
        # Already installed z3 must be excluded; remaining ordered: elan -> uv-tool -> pip-pkg
        self.assertEqual([action.tool_id for action in actions], ["lean4", "mutmut", "hypothesis"])
        self.assertEqual(actions[0].argv, ("elan", "toolchain", "install", "leanprover/lean4:stable"))
        self.assertEqual(actions[1].argv, ("uv", "tool", "install", "--", "mutmut"))
        self.assertEqual(actions[2].argv, ("/usr/bin/python3", "-m", "pip", "install", "--", "hypothesis"))

    def test_install_verified_tlc_jar_enforces_sha256_and_writes_launcher(self) -> None:
        sample_jar = b"PK\x03\x04fake-tla2tools-jar-bytes"
        valid_sha = hashlib.sha256(sample_jar).hexdigest()
        wrong_sha = "0" * 64

        with tempfile.TemporaryDirectory() as tempdir:
            fake_home = Path(tempdir)
            with mock.patch(
                "toolchain.formal.installer.urllib.request.urlopen",
                return_value=_FakeHttpResponse(sample_jar),
            ):
                mismatch_error = install_verified_tlc_jar(
                    "https://example.invalid/tla2tools.jar",
                    wrong_sha,
                    home_dir=fake_home,
                )
                self.assertIsNotNone(mismatch_error)
                self.assertIn("SHA-256", str(mismatch_error))
                self.assertFalse((fake_home / ".local" / "share" / "tlaplus" / "tla2tools.jar").exists())

                ok_error = install_verified_tlc_jar(
                    "https://example.invalid/tla2tools.jar",
                    valid_sha,
                    home_dir=fake_home,
                )
                self.assertIsNone(ok_error)
                jar_path = fake_home / ".local" / "share" / "tlaplus" / "tla2tools.jar"
                launcher_path = fake_home / ".local" / "bin" / "tlc"
                self.assertTrue(jar_path.is_file())
                self.assertEqual(jar_path.read_bytes(), sample_jar)
                self.assertTrue(launcher_path.is_file())
                self.assertTrue(bool(launcher_path.stat().st_mode & stat.S_IXUSR))

                # Probe must now detect tlc as installed under fake_home
                tlc_entry = FormalTool(
                    "tlc", "state_machine", "jar", "https://example.invalid/tla2tools.jar", "tlc", f"sha256:{valid_sha}"
                )
                probed = probe_formal_tool(tlc_entry, home_dir=fake_home)
                self.assertTrue(probed.installed)
                self.assertEqual(probed.resolved_path, str(launcher_path))

    def test_cli_status_and_install_dry_run_vs_apply_json_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            manifest_dir = Path(tempdir)
            (manifest_dir / "formal-tools.tsv").write_text(
                "demo-bin\tsmt\tbrew\tdemo-pkg\tdemo-bin-nonexistent-xyz\tsample\n",
                encoding="utf-8",
            )
            env_patch = {"WORKSPACE_MANIFEST_DIR": str(manifest_dir)}
            with mock.patch.dict(os.environ, env_patch, clear=False):
                status_buf = io.StringIO()
                with redirect_stdout(status_buf):
                    status_exit = main(["status", "--json"])
                self.assertEqual(status_exit, 1)
                status_doc = json.loads(status_buf.getvalue())
                self.assertEqual(status_doc["verdict"], "FAIL")
                self.assertEqual(status_doc["summary"]["missing"], 1)

                dry_buf = io.StringIO()
                with mock.patch("toolchain.formal.cli.execute_install_action") as mocked_exec:
                    with redirect_stdout(dry_buf):
                        dry_exit = main(["install", "--json"])
                    mocked_exec.assert_not_called()
                self.assertEqual(dry_exit, 0)
                dry_doc = json.loads(dry_buf.getvalue())
                self.assertEqual(dry_doc["verdict"], "PASS")
                self.assertFalse(dry_doc["summary"]["apply"])
                self.assertEqual(dry_doc["items"][0]["action"], "would_install")

                apply_buf = io.StringIO()
                with mock.patch("toolchain.formal.cli.execute_install_action", return_value=None) as mocked_apply:
                    with redirect_stdout(apply_buf):
                        apply_exit = main(["install", "--apply", "--json"])
                    self.assertEqual(mocked_apply.call_count, 1)
                self.assertEqual(apply_exit, 0)
                apply_doc = json.loads(apply_buf.getvalue())
                self.assertEqual(apply_doc["verdict"], "PASS")
                self.assertTrue(apply_doc["summary"]["apply"])
                self.assertEqual(apply_doc["summary"]["installed"], 1)


if __name__ == "__main__":
    unittest.main()

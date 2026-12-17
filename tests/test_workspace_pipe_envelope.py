# ---
# title: test_workspace_pipe_envelope
# description: dev-toolchain workspace 서브커맨드의 AE-01 · AE-09 표준 파이프 JSON 봉투(--format json · --json) 및 교차 파이프 계약 테스트
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-17'
# ---
# [왜] dev-toolchain workspace 명령이 타 명령줄 도구(source-header · cli-audit · jq)와 표준 스트림 파이프로만
#   구조화 데이터를 주고받으려면 status · owner · tools status · tools audit 모두가 동일한 AE-01 5키 봉투
#   (schema_version · tool · verdict · summary · items)와 기존 하위 호환 키를 동시에 지켜야 한다.
# [동작] 준비: 임시 가짜 HOME·저장소·매니페스트 샌드박스 → 실행: scripts/workspace.py의 owner/status/tools status/tools audit
#   (--format json · --json) 서브프로세스 호출 → 단언: 5키 봉투 스키마, PASS/FAIL 판정, ANSI 무출력, 종료 코드(0/1) 일치.
# [확인] `python3 -B -m unittest tests/test_workspace_pipe_envelope.py`, `arch-fitness.py --strict`,
#   `ruff check`, `source-header lint --strict`, `cli-audit --pipe-probe --strict`로 검증한다.
# [한계] 실제 ~/githubs 디렉터리와 외부 네트워크를 변경하지 않으며 격리된 임시 디렉터리에서 검증한다.
"""AE-01/AE-09 canonical JSON pipe envelope tests for `dev-toolchain workspace`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_SCRIPT = REPOSITORY_ROOT / "scripts" / "workspace.py"


def _create_sandbox_environment(base_directory: Path) -> dict[str, str]:
    home_directory = base_directory / "home"
    workspace_root = home_directory / "githubs"
    manifest_directory = base_directory / "manifest"
    bin_directory = workspace_root / "bin"
    sample_repository = workspace_root / "dev-tools" / "sample"
    for directory in (home_directory, workspace_root, manifest_directory, bin_directory, sample_repository):
        directory.mkdir(parents=True, exist_ok=True)

    git_environment = {
        **os.environ,
        "GIT_AUTHOR_NAME": "tester",
        "GIT_AUTHOR_EMAIL": "tester@example.invalid",
        "GIT_COMMITTER_NAME": "tester",
        "GIT_COMMITTER_EMAIL": "tester@example.invalid",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    for git_arguments in (
        ["git", "-C", str(sample_repository), "init", "-b", "main"],
        ["git", "-C", str(sample_repository), "remote", "add", "origin", "git@github.com:coralstay/sample.git"],
    ):
        subprocess.run(git_arguments, env=git_environment, capture_output=True, text=True, check=True)

    (manifest_directory / "repos.tsv").write_text(
        "dev-tools/sample\tgit@github.com:coralstay/sample.git\tantigravity\n",
        encoding="utf-8",
    )
    (manifest_directory / "links.tsv").write_text("", encoding="utf-8")
    (manifest_directory / "tools.tsv").write_text("", encoding="utf-8")
    (manifest_directory / "tools-ignore.tsv").write_text("", encoding="utf-8")
    (bin_directory / "README.md").write_text("# bin\n", encoding="utf-8")

    process_environment = dict(os.environ)
    for key in ("DRY_RUN", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        process_environment.pop(key, None)
    process_environment.update(
        HOME=str(home_directory),
        WORKSPACE_ROOT=str(workspace_root),
        WORKSPACE_MANIFEST_DIR=str(manifest_directory),
        NO_COLOR="1",
    )
    return process_environment


class TestWorkspacePipeEnvelope(unittest.TestCase):
    """Verify AE-01/AE-09 JSON pipe envelopes across workspace read-only subcommands."""

    def test_workspace_owner_json_known_and_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temp_directory:
            process_environment = _create_sandbox_environment(Path(temp_directory))
            known_run = subprocess.run(
                [sys.executable, "-B", str(WORKSPACE_SCRIPT), "owner", "dev-tools/sample", "--format", "json"],
                env=process_environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(known_run.returncode, 0, known_run.stderr)
            self.assertNotIn("\x1b", known_run.stdout)
            known_payload = json.loads(known_run.stdout)
            self.assertEqual(known_payload["schema_version"], 1)
            self.assertEqual(known_payload["tool"], "dev-toolchain")
            self.assertEqual(known_payload["command"], "workspace.owner")
            self.assertEqual(known_payload["verdict"], "PASS")
            self.assertEqual(known_payload["owner"], "antigravity")
            self.assertEqual(known_payload["items"], [{"path": "dev-tools/sample", "owner": "antigravity"}])

            unknown_run = subprocess.run(
                [sys.executable, "-B", str(WORKSPACE_SCRIPT), "owner", "unlisted/repo", "--json"],
                env=process_environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(unknown_run.returncode, 1, unknown_run.stderr)
            unknown_payload = json.loads(unknown_run.stdout)
            self.assertEqual(unknown_payload["verdict"], "FAIL")
            self.assertEqual(unknown_payload["owner"], "unknown")
            self.assertIs(unknown_payload["summary"]["known"], False)

    def test_workspace_status_and_tools_emit_canonical_pipe_envelopes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_directory:
            process_environment = _create_sandbox_environment(Path(temp_directory))
            cases = (
                (["status", "--json"], "workspace.status"),
                (["tools", "status", "--json"], "workspace.tools.status"),
                (["tools", "audit", "--format", "json"], "workspace.tools.audit"),
            )
            for arguments, expected_command in cases:
                completed = subprocess.run(
                    [sys.executable, "-B", str(WORKSPACE_SCRIPT), *arguments],
                    env=process_environment,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, f"{arguments}: {completed.stdout}\n{completed.stderr}")
                self.assertNotIn("\x1b", completed.stdout)
                payload = json.loads(completed.stdout)
                self.assertEqual(payload["schema_version"], 1)
                self.assertEqual(payload["tool"], "dev-toolchain")
                self.assertEqual(payload["command"], expected_command)
                self.assertEqual(payload["verdict"], "PASS")
                self.assertIsInstance(payload["summary"], dict)
                self.assertIsInstance(payload["items"], list)
                self.assertIs(payload["ok"], True)


if __name__ == "__main__":
    unittest.main()

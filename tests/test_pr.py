#!/usr/bin/env python3
# ---
# title: test_pr
# description: dev-toolchain pr(list · merge) 순수 판정·소유권 가드·드라이런·실행·JSON 파이프 봉투 단위 테스트
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 원격 Pull Request 일괄 병합 도구가 초안·충돌·BEHIND·실패 검사·타 담당(claude) 저장소를 잘못 병합하면
#   보호 브랜치나 소유권 경계가 훼손되므로, 네트워크 없이 모든 분기와 안전 가드를 결정론적으로 검증해야 한다.
# [동작] parse_remote_slug, load_repo_targets, summarize_status_checks, decide_pull_request_action,
#   pr list/merge 드라이런·실행·소유권 차단·JSON 봉투 출력 계약을 모의 gh 호출로 검증한다.
# [확인] python3 -m unittest tests/test_pr.py -v 및 tests/test_advanced_quality.py로 검증한다.
# [한계] 실제 GitHub API 네트워크 통신은 로컬 `dev-toolchain pr list --json` 실측으로 별도 확인한다.
"""Unit tests for `dev-toolchain pr` (Functional Core and CLI Imperative Shell)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from toolchain.pr import (  # noqa: E402
    PullRequestRecord,
    decide_pull_request_action,
    load_repo_targets,
    main,
    parse_remote_slug,
    summarize_status_checks,
)
from toolchain.pr import github_client as pr_github  # noqa: E402


def _sample_record(
    *,
    number: int = 10,
    is_draft: bool = False,
    mergeable: str = "MERGEABLE",
    merge_state: str = "CLEAN",
    checks_passed: int = 3,
    checks_failed: int = 0,
    checks_pending: int = 0,
    owner: str = "antigravity",
) -> PullRequestRecord:
    return PullRequestRecord(
        repo_slug="coralstay/demo",
        rel_path="demo",
        owner=owner,
        number=number,
        title="docs: sample",
        url=f"https://github.com/coralstay/demo/pull/{number}",
        head_branch="docs/sample",
        base_branch="main",
        is_draft=is_draft,
        mergeable=mergeable,
        merge_state=merge_state,
        checks_passed=checks_passed,
        checks_failed=checks_failed,
        checks_pending=checks_pending,
    )


class TestPrModels(unittest.TestCase):
    def test_parse_remote_slug_handles_ssh_and_https(self) -> None:
        self.assertEqual(parse_remote_slug("git@github.com:coralstay/docsync.git"), "coralstay/docsync")
        self.assertEqual(parse_remote_slug("https://github.com/coralstay/docsync"), "coralstay/docsync")
        self.assertIsNone(parse_remote_slug("https://example.com/other/repo.git"))

    def test_load_repo_targets_filters_owner_and_repo(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest = Path(temp_dir) / "repos.tsv"
            manifest.write_text(
                "# header\n"
                "docsync\tgit@github.com:coralstay/docsync.git\tantigravity\n"
                "toy-project/app\tgit@github.com:coralstay/app.git\tclaude\n",
                encoding="utf-8",
            )
            ag_targets = load_repo_targets(str(manifest), owner_filter="antigravity")
            self.assertEqual([item.slug for item in ag_targets], ["coralstay/docsync"])

            claude_targets = load_repo_targets(str(manifest), owner_filter="claude")
            self.assertEqual([item.slug for item in claude_targets], ["coralstay/app"])

            filtered = load_repo_targets(str(manifest), owner_filter="all", repo_filter="toy-project/app")
            self.assertEqual([item.slug for item in filtered], ["coralstay/app"])

    def test_summarize_status_checks_counts_all_buckets(self) -> None:
        rollup = [
            {"status": "COMPLETED", "conclusion": "SUCCESS"},
            {"status": "COMPLETED", "conclusion": "FAILURE"},
            {"status": "IN_PROGRESS", "conclusion": ""},
            {"state": "PENDING"},
            {"state": "SUCCESS"},
        ]
        self.assertEqual(summarize_status_checks(rollup), (2, 1, 2))

    def test_decide_pull_request_action_matrix(self) -> None:
        self.assertEqual(decide_pull_request_action(_sample_record()).action, "merge")
        self.assertEqual(decide_pull_request_action(_sample_record(is_draft=True)).action, "skip_draft")
        self.assertEqual(decide_pull_request_action(_sample_record(mergeable="CONFLICTING")).action, "skip_conflict")
        self.assertEqual(decide_pull_request_action(_sample_record(merge_state="BEHIND")).action, "skip_behind")
        self.assertEqual(decide_pull_request_action(_sample_record(checks_failed=1)).action, "skip_failed_checks")
        self.assertEqual(
            decide_pull_request_action(_sample_record(checks_pending=2, merge_state="BLOCKED"), allow_auto=True).action,
            "auto_merge",
        )
        self.assertEqual(
            decide_pull_request_action(_sample_record(checks_pending=2, merge_state="BLOCKED"), allow_auto=False).action,
            "skip_pending_checks",
        )


class TestPrCli(unittest.TestCase):
    def _write_manifest(self, temp_dir: str) -> str:
        manifest_dir = Path(temp_dir)
        (manifest_dir / "repos.tsv").write_text(
            "# header\n"
            "demo\tgit@github.com:coralstay/demo.git\tantigravity\n"
            "other\tgit@github.com:coralstay/other.git\tclaude\n",
            encoding="utf-8",
        )
        return str(manifest_dir)

    def test_merge_blocks_other_owners_without_explicit_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_dir = self._write_manifest(temp_dir)
            stderr_buffer = io.StringIO()
            with mock.patch.dict(os.environ, {"WORKSPACE_MANIFEST_DIR": manifest_dir}):
                with redirect_stderr(stderr_buffer):
                    exit_code = main(["merge", "--owner", "all", "--apply"])
            self.assertEqual(exit_code, 2)
            self.assertIn("소유권 가드 차단", stderr_buffer.getvalue())

    def test_list_and_merge_dry_run_and_apply_json_envelope(self) -> None:
        gh_list_payload = json.dumps(
            [
                {
                    "number": 11,
                    "title": "docs: ready",
                    "url": "https://github.com/coralstay/demo/pull/11",
                    "headRefName": "docs/ready",
                    "baseRefName": "main",
                    "isDraft": False,
                    "mergeable": "MERGEABLE",
                    "mergeStateStatus": "CLEAN",
                    "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}],
                },
                {
                    "number": 12,
                    "title": "feat: pending",
                    "url": "https://github.com/coralstay/demo/pull/12",
                    "headRefName": "feat/pending",
                    "baseRefName": "main",
                    "isDraft": False,
                    "mergeable": "MERGEABLE",
                    "mergeStateStatus": "BLOCKED",
                    "statusCheckRollup": [{"status": "IN_PROGRESS", "conclusion": ""}],
                },
                {
                    "number": 13,
                    "title": "wip: draft",
                    "url": "https://github.com/coralstay/demo/pull/13",
                    "headRefName": "wip/draft",
                    "baseRefName": "main",
                    "isDraft": True,
                    "mergeable": "MERGEABLE",
                    "mergeStateStatus": "DRAFT",
                    "statusCheckRollup": [],
                },
            ]
        )

        merge_calls: list[list[str]] = []

        def fake_run_captured(argv: list[str], *, timeout_seconds: float) -> subprocess.CompletedProcess[str]:
            self.assertGreater(timeout_seconds, 0)
            if argv[:3] == ["gh", "pr", "list"]:
                return subprocess.CompletedProcess(argv, 0, stdout=gh_list_payload, stderr="")
            merge_calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, stdout="merged\n", stderr="")

        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_dir = self._write_manifest(temp_dir)
            with mock.patch.dict(os.environ, {"WORKSPACE_MANIFEST_DIR": manifest_dir}):
                with mock.patch.object(pr_github, "run_captured", side_effect=fake_run_captured):
                    out_dry = io.StringIO()
                    with redirect_stdout(out_dry):
                        dry_code = main(["merge", "--json"])
                    self.assertEqual(dry_code, 0)
                    dry_data = json.loads(out_dry.getvalue())
                    self.assertEqual(dry_data["tool"], "dev-toolchain")
                    self.assertEqual(dry_data["command"], "pr merge")
                    self.assertEqual(dry_data["verdict"], "PASS")
                    self.assertEqual(dry_data["summary"]["mode"], "dry-run")
                    self.assertEqual(dry_data["summary"]["planned"], 2)
                    self.assertEqual(merge_calls, [])

                    out_apply = io.StringIO()
                    with redirect_stdout(out_apply):
                        apply_code = main(["merge", "--apply", "--json"])
                    self.assertEqual(apply_code, 0)
                    apply_data = json.loads(out_apply.getvalue())
                    self.assertEqual(apply_data["summary"]["merged"], 2)
                    self.assertEqual(len(merge_calls), 2)
                    self.assertIn("--squash", merge_calls[0])
                    self.assertNotIn("--auto", merge_calls[0])
                    self.assertIn("--auto", merge_calls[1])


if __name__ == "__main__":
    unittest.main()

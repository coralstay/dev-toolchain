# ---
# title: toolchain.formal.cli
# description: dev-toolchain formal (status · install) 명령줄 파서 및 표/JSON 파이프 렌더러
# authors: [coralstay, ai-antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-20'
# updated_date: '2026-12-20'
# ---
# [왜] 도메인 리팩토링용 정형·속성 검증 도구의 설치 현황 조회와 선택 설치(--apply)를
#   기존 dev-toolchain의 표·RFC 8259 JSON 파이프 계약과 일관된 인터페이스로 제공한다.
# [동작] `formal status`는 매니페스트 대비 설치 상태를 출력(누락 시 종료 1)하고,
#   `formal install`은 기본 드라이런(--apply 시 누락 도구만 순차 설치)으로 동작한다.
# [확인] tests/test_formal.py 및 tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 기본 dev-toolchain 부트스트랩에는 포함되지 않으며 명시 호출 시에만 동작한다.
"""Command-line interface for `dev-toolchain formal`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from toolchain.core.errors import ManifestError
from toolchain.core.process import CLI_VERSION, env_timeout

from .installer import DEFAULT_FORMAL_TIMEOUT, execute_install_action, probe_all_formal_tools
from .models import (
    FormalInstallAction,
    FormalToolStatus,
    filter_formal_tools,
    load_formal_tools,
    plan_formal_installs,
)

PIPE_SCHEMA_VERSION = 1
PIPE_TOOL_NAME = "dev-toolchain"


def _default_formal_manifest() -> Path:
    manifest_dir = os.environ.get("WORKSPACE_MANIFEST_DIR")
    if manifest_dir:
        return Path(manifest_dir) / "formal-tools.tsv"
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / "workspace" / "formal-tools.tsv"


def _add_shared_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--category", default=None, help="특정 카테고리 도구만 필터링(예: smt, state_machine)")
    parser.add_argument("--format", choices=("table", "json"), default="table", help="출력 형식")
    parser.add_argument("--json", dest="json_output", action="store_true", help="JSON 파이프 봉투 출력")


def build_parser() -> argparse.ArgumentParser:
    """Construct argparse parser for `dev-toolchain formal`."""
    root_parser = argparse.ArgumentParser(
        prog="dev-toolchain formal",
        description="도메인 리팩토링용 선택 정형·속성 검증 도구(workspace/formal-tools.tsv) 점검 및 설치",
    )
    root_parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {CLI_VERSION}")
    subparsers = root_parser.add_subparsers(dest="formal_subcommand", metavar="{status,install}")

    status_parser = subparsers.add_parser("status", help="정형·속성 검증 도구 설치 현황 조회(기본)")
    _add_shared_options(status_parser)

    install_parser = subparsers.add_parser(
        "install",
        help="누락된 정형·속성 검증 도구만 선택 설치 (기본 드라이런, --apply 시 실행)",
    )
    _add_shared_options(install_parser)
    install_parser.add_argument("--dry-run", action="store_true", help="설치 계획만 출력(기본 동작)")
    install_parser.add_argument("--apply", action="store_true", help="실제 누락 도구 설치 실행")
    return root_parser


def _emit_json_envelope(
    subcommand: str,
    verdict_ok: bool,
    summary: dict[str, Any],
    items: list[dict[str, Any]],
    errors: list[dict[str, str]],
) -> None:
    envelope = {
        "schema_version": PIPE_SCHEMA_VERSION,
        "tool": PIPE_TOOL_NAME,
        "command": f"formal {subcommand}",
        "verdict": "PASS" if verdict_ok else "FAIL",
        "summary": summary,
        "items": items,
        "errors": errors,
    }
    print(json.dumps(envelope, ensure_ascii=False, indent=2))


def _status_to_item(status: FormalToolStatus) -> dict[str, Any]:
    return {
        "id": status.tool.tool_id,
        "category": status.tool.category,
        "provider": status.tool.provider,
        "package": status.tool.package,
        "binary": status.tool.binary,
        "status": "OK" if status.installed else "MISSING",
        "resolved_path": status.resolved_path,
        "detail": status.detail,
    }


def _render_status_table(statuses: Sequence[FormalToolStatus]) -> None:
    for item in statuses:
        state_label = "OK     " if item.installed else "MISSING"
        location = item.resolved_path or item.detail
        print(
            f"  {state_label}  {item.tool.provider:<8} {item.tool.tool_id:<15} "
            f"[{item.tool.category:<14}] {location}"
        )


def _handle_status(parsed: argparse.Namespace, output_format: str) -> int:
    all_tools = load_formal_tools(_default_formal_manifest())
    selected = filter_formal_tools(all_tools, category=parsed.category)
    statuses = probe_all_formal_tools(selected)
    installed_count = sum(1 for item in statuses if item.installed)
    missing_count = len(statuses) - installed_count
    verdict_ok = missing_count == 0
    summary = {
        "total": len(statuses),
        "installed": installed_count,
        "missing": missing_count,
        "category": parsed.category,
    }
    if output_format == "json":
        _emit_json_envelope(
            "status",
            verdict_ok,
            summary,
            [_status_to_item(item) for item in statuses],
            [],
        )
    else:
        _render_status_table(statuses)
        print(f"formal status: installed={installed_count} missing={missing_count} total={len(statuses)}")
    return 0 if verdict_ok else 1


def _run_install_plan(
    actions: Sequence[FormalInstallAction],
    *,
    apply_changes: bool,
    timeout_seconds: float,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for action in actions:
        if not apply_changes:
            items.append(
                {
                    "id": action.tool_id,
                    "provider": action.provider,
                    "action": "would_install",
                    "command": action.display,
                }
            )
            continue
        failure = execute_install_action(action, timeout_seconds=timeout_seconds)
        if failure:
            errors.append({"code": "INSTALL_FAILED", "target": action.tool_id, "message": failure})
            items.append(
                {
                    "id": action.tool_id,
                    "provider": action.provider,
                    "action": "failed",
                    "command": action.display,
                    "detail": failure,
                }
            )
        else:
            items.append(
                {
                    "id": action.tool_id,
                    "provider": action.provider,
                    "action": "installed",
                    "command": action.display,
                }
            )
    return items, errors


def _handle_install(parsed: argparse.Namespace, output_format: str) -> int:
    apply_changes = bool(parsed.apply) and not bool(parsed.dry_run)
    timeout_seconds = env_timeout("FORMAL_TOOLS_TIMEOUT", DEFAULT_FORMAL_TIMEOUT)
    all_tools = load_formal_tools(_default_formal_manifest())
    selected = filter_formal_tools(all_tools, category=parsed.category)
    statuses = probe_all_formal_tools(selected)
    actions = plan_formal_installs(statuses, python_executable=sys.executable)
    items, errors = _run_install_plan(
        actions, apply_changes=apply_changes, timeout_seconds=timeout_seconds
    )
    verdict_ok = len(errors) == 0
    summary = {
        "apply": apply_changes,
        "planned": len(actions),
        "installed": sum(1 for item in items if item["action"] == "installed"),
        "failed": len(errors),
        "category": parsed.category,
    }
    if output_format == "json":
        _emit_json_envelope("install", verdict_ok, summary, items, errors)
    else:
        if not apply_changes:
            print("(dry-run: --apply 지정 시에만 실제 설치를 실행합니다)")
        if not actions:
            print("formal install: 할 일 없음 (누락된 도구가 없습니다)")
        for item in items:
            print(f"  + [{item['action']}] {item['id']}: {item['command']}")
        for error_entry in errors:
            print(f"  ERROR {error_entry['target']}: {error_entry['message']}", file=sys.stderr)
    return 0 if verdict_ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `dev-toolchain formal`."""
    parsed = build_parser().parse_args(argv)
    output_format = "json" if getattr(parsed, "json_output", False) else getattr(parsed, "format", "table")
    subcommand = parsed.formal_subcommand or "status"
    try:
        if subcommand == "install":
            return _handle_install(parsed, output_format)
        return _handle_status(parsed, output_format)
    except (ManifestError, OSError, UnicodeDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


__all__ = ["build_parser", "main"]

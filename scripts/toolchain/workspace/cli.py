# ---
# title: cli
# description: dev-toolchain workspace 서브커맨드 argparse 디스패처(핸들러 테이블·OSError 경계·--version·--format json)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 cli.py 의 main() 이 if/elif 연쇄로 McCabe CC=14(상한 12)를 초과했고 ManifestError 만 잡아
#   읽기 전용 디렉터리·권한 오류 시 원시 Python OSError/PermissionError 트레이스백이 노출됐다.
#   닐 포드(FF-03), 톰 홈버그(클린아키텍처 Ch.4/5 CLI 오류 경계), clig.dev(Errors & Exit Codes),
#   마틴 파울러(Replace Conditional with Dispatch Table)에 따라 디스패치 테이블과 최상위 OSError 경계로 정비한다.
# [동작] 입력: CLI 인자 리스트 → 처리: argparse 파싱·핸들러 테이블 디스패치(ManifestError/OSError -> stderr + exit 2)
#   → 출력: 명령별 출력 및 표준 종료 코드(0/1/2)
# [확인] tests/test_workspace.py, tests/test_tools_audit.py, tests/test_round2_regressions.py,
#   tests/test_advanced_quality.py(FF-01~07)로 검증한다.
# [한계] 표준 argparse 만 사용하며 외부 CLI 프레임워크에 의존하지 않는다.
"""Command-line interface dispatcher for `dev-toolchain workspace`."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable

from toolchain.core.errors import ManifestError
from toolchain.core.process import CLI_VERSION

from .bootstrapper import run_bootstrap
from .capturer import run_capture, run_tools_capture
from .linker import run_link
from .models import WorkspaceContext
from .presenter import run_owner, run_status, run_tools_audit, run_tools_status
from .tool_installer import run_tools_install


def _add_format_options(parser: argparse.ArgumentParser, default_format: str = "table") -> None:
    parser.add_argument("--format", choices=("table", "text", "json"), default=default_format)
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="RFC 8259 JSON 파이프 봉투 출력(--format json 단축)",
    )


def _resolve_output_format(parsed: argparse.Namespace, default_format: str = "table") -> str:
    if getattr(parsed, "json_output", False):
        return "json"
    return str(getattr(parsed, "format", default_format))


def _build_tools_subparsers(
    subparsers: argparse._SubParsersAction,
    common_parser: argparse.ArgumentParser,
) -> None:
    tools_parser = subparsers.add_parser(
        "tools",
        parents=[common_parser],
        help="~/githubs/bin 명령과 선행 도구의 설치 목록(workspace/tools.tsv)",
        description="~/githubs/bin 명령과 선행 도구를 workspace/tools.tsv 목록과 비교·설치·기록한다",
    )
    tools_subparsers = tools_parser.add_subparsers(
        dest="tools_cmd",
        metavar="{status,install,capture,audit}",
    )
    tools_status_parser = tools_subparsers.add_parser(
        "status",
        parents=[common_parser],
        help="행마다 OK/MISSING/WRONG-PROVIDER, bin/* 대조(기본). 어긋나면 종료 1",
    )
    _add_format_options(tools_status_parser)
    tools_subparsers.add_parser(
        "install",
        parents=[common_parser],
        help="빠진 것만 설치: prereq 확인 -> brew -> cask -> uv tool -> dev-toolchain sync -> 저장소 빌드 -> link",
    )
    tools_subparsers.add_parser(
        "capture",
        parents=[common_parser],
        help="bin/* 실체로 명령 행을 다시 쓴다(prereq 행은 보존)",
    )
    tools_audit_parser = tools_subparsers.add_parser(
        "audit",
        parents=[common_parser],
        help=(
            "전 저장소·@oss 의 표준 CLI 후보를 역방향 감사해 "
            "bin/ 누락·낡은 제외·bin/README 드리프트 검사 (어긋나면 종료 1)"
        ),
    )
    _add_format_options(tools_audit_parser)


def build_parser() -> argparse.ArgumentParser:
    """Construct the argparse hierarchy for `dev-toolchain workspace`."""
    common_parser = argparse.ArgumentParser(add_help=False)
    common_parser.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="바꾸지 않고 할 일만 '  + ' 줄로 출력 (DRY_RUN=true 와 같음)",
    )
    root_parser = argparse.ArgumentParser(
        prog="dev-toolchain workspace",
        parents=[common_parser],
        description="~/githubs 저장소 배치·심볼릭 링크를 workspace/*.tsv 목록과 맞춘다",
    )
    root_parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {CLI_VERSION}",
    )
    subparsers = root_parser.add_subparsers(
        dest="cmd",
        metavar="{status,link,bootstrap,capture,owner,tools}",
    )
    status_parser = subparsers.add_parser(
        "status",
        parents=[common_parser],
        help="목록과 비교해 출력(기본). 어긋나면 종료 1",
    )
    _add_format_options(status_parser)
    link_parser = subparsers.add_parser("link", parents=[common_parser], help="없는 링크 만들기")
    link_parser.add_argument("--force", action="store_true", help="대상이 다른 링크도 목록대로 바꾼다")
    subparsers.add_parser("bootstrap", parents=[common_parser], help="없는 저장소 clone 후 link")
    subparsers.add_parser("capture", parents=[common_parser], help="지금 머신을 목록 파일로 기록")
    owner_parser = subparsers.add_parser(
        "owner",
        parents=[common_parser],
        help="경로의 담당 에이전트(claude·antigravity·claude-other·null, 모르면 unknown·종료 1)",
    )
    owner_parser.add_argument("path", help="githubs 루트 기준 상대 경로 또는 절대 경로")
    _add_format_options(owner_parser, default_format="text")
    _build_tools_subparsers(subparsers, common_parser)
    return root_parser


_ToolsHandler = Callable[[WorkspaceContext, bool, str], int]
_TOOLS_DISPATCH: dict[str, _ToolsHandler] = {
    "install": lambda context, dry_run, _fmt: run_tools_install(context, dry_run),
    "capture": lambda context, dry_run, _fmt: run_tools_capture(context, dry_run),
    "audit": lambda context, _dry_run, fmt: run_tools_audit(context, output_format=fmt),
    "status": lambda context, _dry_run, fmt: run_tools_status(context, output_format=fmt),
}


def run_tools(
    workspace_context: WorkspaceContext,
    tools_subcommand: str,
    dry_run: bool,
    output_format: str = "table",
) -> int:
    """Dispatch `workspace tools` subcommands via handler table."""
    handler = _TOOLS_DISPATCH.get(tools_subcommand, _TOOLS_DISPATCH["status"])
    return handler(workspace_context, dry_run, output_format)


_CommandHandler = Callable[[WorkspaceContext, argparse.Namespace, bool], int]
_COMMAND_DISPATCH: dict[str, _CommandHandler] = {
    "tools": lambda context, parsed, dry_run: run_tools(
        context,
        getattr(parsed, "tools_cmd", None) or "status",
        dry_run,
        output_format=_resolve_output_format(parsed),
    ),
    "link": lambda context, parsed, dry_run: run_link(context, dry_run, parsed.force),
    "bootstrap": lambda context, _parsed, dry_run: run_bootstrap(context, dry_run),
    "capture": lambda context, _parsed, dry_run: run_capture(context, dry_run),
    "owner": lambda context, parsed, _dry_run: run_owner(
        context,
        parsed.path,
        output_format=_resolve_output_format(parsed, default_format="text"),
    ),
    "status": lambda context, parsed, _dry_run: run_status(
        context, output_format=_resolve_output_format(parsed)
    ),
}


def _is_mutating_command(command: str, tools_command: str) -> bool:
    if command in ("status", "owner"):
        return False
    return not (command == "tools" and tools_command in ("status", "audit"))


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning POSIX exit code (0=ok, 1=drift/runtime failure, 2=manifest/IO/usage error)."""
    args = build_parser().parse_args(argv)
    dry_run = bool(getattr(args, "dry_run", False)) or (
        os.environ.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes")
    )
    workspace_context = WorkspaceContext()
    command = args.cmd or "status"  # ---- 1
    tools_command = getattr(args, "tools_cmd", None) or "status"

    if dry_run and _is_mutating_command(command, tools_command):
        print("(dry-run: 아무것도 바꾸지 않습니다)")

    handler = _COMMAND_DISPATCH.get(command, _COMMAND_DISPATCH["status"])
    try:
        return handler(workspace_context, args, dry_run)
    except BrokenPipeError:
        raise
    except (ManifestError, OSError, UnicodeDecodeError) as exc:  # ---- 2
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


_LEGACY_EXPORTS: dict[str, object] = {"cmd_tools": run_tools}


def __getattr__(name: str) -> object:
    if name in _LEGACY_EXPORTS:
        return _LEGACY_EXPORTS[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["build_parser", "main", "run_tools"]


# ======== 노트 ========
# 1 진입점: 서브커맨드 해석과 DRY_RUN 규약
#   설명: 서브커맨드가 없으면 status 다. --dry-run 은 서브커맨드 앞뒤 어디에 와도 되고
#     DRY_RUN=true(설치기와 같은 관례)와 같다. install.sh 가 'workspace' 를 떼고 나머지 인자를 넘긴다.
#     tools 는 status·install·capture·audit 를 가진 하위 그룹이다.
#   관련: install.sh, scripts/lib/core.sh (DRY_RUN)
# 2 최상위 CLI 오류 경계(ManifestError / OSError -> exit 2)
#   설명: 매니페스트 구문 오류나 권한·읽기 전용 디렉터리 같은 OS 오류가 원시 Python 트레이스백으로
#     새지 않도록 CLI 경계에서 stderr 한 줄 메시지와 POSIX 종료 코드 2 로 정리한다.
#   관련: https://clig.dev/#errors, tests/test_round2_regressions.py

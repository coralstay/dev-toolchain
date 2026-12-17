# ---
# title: cli
# description: dev-toolchain runtime(matrix·inspect·check·patch) 서브커맨드 CLI 오케스트레이터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 cli.py 는 비기본 런타임 검사 누락·CC=16·위치 결합 외에 matrix/check `--runtime` 인자의
#   선행 `-` 옵션 주입 검증(CWE-88)이 빠져 있었다. 마틴 파울러(Split Phase · Extract Function),
#   닐 포드(FF-03 · Connascence), 톰 롱(굳코드 배드코드 Ch.4 입력 방벽), 로버트 C. 마틴(SDP · OCP),
#   OWASP ASVS v5.0, CWE-88, POSIX.1-2024 Utility Syntax Guidelines, clig.dev(https://clig.dev/)에 근거해 정비한다.
# [동작] 입력: CLI 인자(matrix|inspect|check|patch|--version) → 처리: inspect_workspace(check_asdf 위임)·
#   asdf_gateway·patch_planner·patch_applier·ReportFormatter 조합 → 출력: table/markdown/json 및 종료 코드(0/1/2)
# [확인] tests/test_runtime.py, tests/test_advanced_quality.py, tests/test_round2_regressions.py 로 검증한다.
# [한계] 실행 진입점은 scripts/runtime/__main__.py (`python3 scripts/runtime`) 하나만 지원한다.
"""Thin argparse CLI orchestrator for `dev-toolchain runtime`."""

from __future__ import annotations

import argparse
import os
import sys

from toolchain.core.errors import ToolchainError
from toolchain.core.process import CLI_VERSION

from .asdf_gateway import ensure_runtime_installed, resolve_version_spec
from .detector import DEFAULT_RUNTIMES, RuntimeEnv, inspect_workspace
from .errors import VersionResolveError
from .formatters import (
    format_check_output,
    format_inspect_output,
    format_matrix_output,
    format_patch_summary,
)
from .models import CheckFindingRecord, PatchAction, PatchOptions, RepoRuntimeReport
from .patch_applier import apply_patch_plan
from .patch_planner import VALID_ACTORS, plan_multi_runtime_patches
from .tool_versions import (
    ToolVersionsDoc,
    validate_runtime_name,
    validate_version_value,
)


def _resolve_runtime_format(args: argparse.Namespace) -> str:
    if getattr(args, "json_output", False):
        return "json"
    selected = str(getattr(args, "format", "table"))
    return "table" if selected == "text" else selected


def _add_runtime_format_flags(
    subparser: argparse.ArgumentParser,
    choices: tuple[str, ...] = ("table", "text", "json"),
) -> None:
    subparser.add_argument("--format", choices=choices, default="table")
    subparser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="RFC 8259 JSON 파이프 봉투 출력(--format json 단축)",
    )


def _active_runtimes(
    global_versions: dict[str, str],
    reports: list[RepoRuntimeReport],
    runtime_filter: str | None,
) -> list[str]:
    if runtime_filter:
        return [runtime_filter]
    ordered = list(global_versions.keys()) or list(DEFAULT_RUNTIMES)
    for repo_report in reports:
        for runtime_name in (*repo_report.declared.keys(), *repo_report.detected.keys()):
            if runtime_name not in ordered:
                ordered.append(runtime_name)
    return ordered


def _match_repo_reports(reports: list[RepoRuntimeReport], query: str) -> list[RepoRuntimeReport]:
    query_abs_path = os.path.abspath(os.path.expanduser(query))
    query_real_path = os.path.realpath(query_abs_path)
    exact_matches = [
        repo_report
        for repo_report in reports
        if repo_report.rel_path == query
        or repo_report.abs_path == query_abs_path
        or os.path.realpath(repo_report.abs_path) == query_real_path
    ]
    if exact_matches:
        return exact_matches
    return [
        repo_report
        for repo_report in reports
        if query in repo_report.rel_path or query in repo_report.abs_path
    ]


def run_matrix_command(args: argparse.Namespace) -> int:
    """Render workspace-wide repository x runtime matrix."""
    if args.runtime:
        validate_runtime_name(args.runtime)
    runtime_env = RuntimeEnv.from_env()
    global_doc, reports = inspect_workspace(
        runtime_env,
        runtime_filter=args.runtime,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
        verify_exec=args.verify_exec,
        check_asdf=args.check_asdf,
    )
    global_versions = {
        runtime_name: entry.version for runtime_name, entry in global_doc.runtimes.items()
    }
    runtimes = _active_runtimes(global_versions, reports, args.runtime)
    print(
        format_matrix_output(
            runtime_env.global_tool_versions,
            global_versions,
            runtimes,
            reports,
            _resolve_runtime_format(args),
            manifest_only=args.manifest_only,
        )
    )
    return 0


def run_inspect_command(args: argparse.Namespace) -> int:
    """Render detailed runtime report for repositories matching args.repo."""
    query = args.repo.strip()
    if not query:
        print("ERROR: 저장소 검색어는 비어 있을 수 없습니다.", file=sys.stderr)
        return 2
    runtime_env = RuntimeEnv.from_env()
    global_doc, reports = inspect_workspace(
        runtime_env,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
        verify_exec=args.verify_exec,
        check_asdf=args.check_asdf,
    )
    matches = _match_repo_reports(reports, query)
    if not matches:
        print(f"ERROR: '{query}' 와 일치하는 저장소를 찾지 못했습니다.", file=sys.stderr)
        return 1

    global_versions = {
        runtime_name: entry.version for runtime_name, entry in global_doc.runtimes.items()
    }
    runtimes = _active_runtimes(global_versions, matches, None)
    print(format_inspect_output(matches, runtimes, _resolve_runtime_format(args)))
    return 0


def run_check_command(args: argparse.Namespace) -> int:
    """Check workspace runtime compliance; return 1 if any finding is detected."""
    if args.runtime:
        validate_runtime_name(args.runtime)
    runtime_env = RuntimeEnv.from_env()
    _, reports = inspect_workspace(
        runtime_env,
        runtime_filter=args.runtime,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
        verify_exec=args.verify_exec,
        check_asdf=args.check_asdf,
    )
    finding_records = [
        CheckFindingRecord(report=repo_report, finding=finding)
        for repo_report in reports
        for finding in repo_report.findings
    ]
    print(format_check_output(finding_records, _resolve_runtime_format(args)))
    return 0 if not finding_records else 1


def _validate_patch_args(args: argparse.Namespace) -> int:
    if args.sync_global and args.version:
        print(
            "ERROR: `--sync-global` 은 명시적 버전 인자와 함께 사용할 수 없습니다.",
            file=sys.stderr,
        )
        return 2
    if args.sync_global and args.update_global:
        print(
            "ERROR: `--sync-global` 은 `--update-global` 과 함께 사용할 수 없습니다.",
            file=sys.stderr,
        )
        return 2
    if not args.sync_global and (not args.runtime or not args.version):
        print(
            "ERROR: `patch <runtime> <version>` 또는 `patch --sync-global` 형식으로 실행하세요.",
            file=sys.stderr,
        )
        return 2
    if args.runtime:
        validate_runtime_name(args.runtime)
    return 0


def _resolve_sync_global_targets(
    args: argparse.Namespace,
    global_doc: ToolVersionsDoc,
    reports: list[RepoRuntimeReport],
) -> tuple[list[RepoRuntimeReport], list[tuple[str, str]], int]:
    if args.runtime:
        if args.runtime not in global_doc.runtimes:
            print(f"ERROR: 전역 SSOT 에 '{args.runtime}' 런타임이 없습니다.", file=sys.stderr)
            return reports, [], 1
        return reports, [(args.runtime, global_doc.runtimes[args.runtime].version)], 0
    targets = [
        (runtime_name, entry.version) for runtime_name, entry in global_doc.runtimes.items()
    ]
    if not targets:
        print("ERROR: 전역 SSOT 에서 정렬할 런타임을 찾지 못했습니다.", file=sys.stderr)
        return reports, [], 1
    return reports, targets, 0


def _resolve_patch_targets(
    args: argparse.Namespace,
    runtime_env: RuntimeEnv,
) -> tuple[list[RepoRuntimeReport], list[tuple[str, str]], int]:
    validation_exit_code = _validate_patch_args(args)
    if validation_exit_code != 0:
        return [], [], validation_exit_code

    global_doc, reports = inspect_workspace(
        runtime_env,
        runtime_filter=args.runtime,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
    )
    if args.sync_global:
        return _resolve_sync_global_targets(args, global_doc, reports)

    global_versions = {
        runtime_name: entry.version for runtime_name, entry in global_doc.runtimes.items()
    }
    try:
        resolved_version = resolve_version_spec(args.runtime, args.version, global_versions)
        validate_version_value(resolved_version)
    except (VersionResolveError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return reports, [], 2
    return reports, [(args.runtime, resolved_version)], 0


def run_patch_command(args: argparse.Namespace) -> int:
    """Plan and optionally apply comment-preserving .tool-versions patches across repos."""
    runtime_env = RuntimeEnv.from_env()
    reports, targets, error_exit_code = _resolve_patch_targets(args, runtime_env)
    if error_exit_code != 0:
        return error_exit_code

    dry_run = not args.apply  # ---- 1
    if not dry_run and not args.skip_asdf_check:
        for runtime_name, version in targets:
            installed_ok, message = ensure_runtime_installed(
                runtime_name, version, auto_install=args.install
            )
            if not installed_ok:
                print(f"ERROR: {message}", file=sys.stderr)
                return 1

    options = PatchOptions(
        actor=args.actor,
        only_repos=tuple(args.only or ()),
        force_all=args.all,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
        update_global=args.update_global and not args.sync_global,
    )
    plan_items = plan_multi_runtime_patches(reports, runtime_env, targets, options)
    executed_items = apply_patch_plan(
        plan_items,
        dry_run=dry_run,
        actor=args.actor,
        create_drafts=args.create_drafts,
    )
    print(
        format_patch_summary(
            executed_items,
            dry_run=dry_run,
            output_format=_resolve_runtime_format(args),
            show_diff=not args.no_diff,
        )
    )
    has_errors = any(plan_item.action == PatchAction.ERROR for plan_item in executed_items)
    return 1 if has_errors else 0


def _add_common_inspect_flags(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--allow-inherited",
        action="store_true",
        help="상위 디렉터리 상속 일치 시 누락 경고 제외",
    )
    subparser.add_argument(
        "--manifest-only",
        action="store_true",
        help="매니페스트 파일 기반 확정 신호만 진단",
    )
    subparser.add_argument(
        "--check-asdf",
        action="store_true",
        help="asdf 실제 설치 여부까지 검증",
    )
    subparser.add_argument(
        "--verify-exec",
        action="store_true",
        help="실제 asdf current · PATH 섀도잉 · .venv 버전까지 실측 검증",
    )


_PATCH_BOOL_FLAGS: tuple[tuple[str, str], ...] = (
    ("--sync-global", "전역 SSOT .tool-versions 기준으로 전 저장소 정렬"),
    ("--update-global", "전역 SSOT .tool-versions 도 함께 갱신"),
    ("--apply", "실제 파일에 원자적으로 반영 (생략 시 dry-run)"),
    ("--all", "미사용 저장소에도 강제로 핀 추가"),
    ("--allow-inherited", "상위 디렉터리 상속 일치 시 패치 생략"),
    ("--manifest-only", "매니페스트 파일 기반 확정 신호만 패치 대상 포함"),
    ("--install", "asdf 미설치 버전이면 먼저 asdf install 실행"),
    ("--skip-asdf-check", "asdf 설치 여부 사전 검증 생략"),
    ("--create-drafts", "타 담당 저장소에 backlog draft 멱등 생성(--apply 와 병행)"),
    ("--no-diff", "diff 미리보기 출력 생략"),
)


def _add_patch_subparser(subparsers: argparse._SubParsersAction) -> None:
    patch_parser = subparsers.add_parser(
        "patch",
        help="저장소 .tool-versions 패치 지정 (기본 dry-run, --apply 로 적용)",
    )
    patch_parser.add_argument(
        "runtime", nargs="?", help="런타임 이름 (예: python, java, nodejs)"
    )
    patch_parser.add_argument(
        "version",
        nargs="?",
        help="목표 버전 (예: 3.14.11, 3.14.x, temurin-25.0.x, global)",
    )
    patch_parser.add_argument(
        "--actor",
        choices=VALID_ACTORS,
        default="antigravity",
        help="현재 작업 주체 (decision-25 담당 경계)",
    )
    patch_parser.add_argument(
        "--only",
        action="append",
        help="특정 저장소만 대상 지정 (정확 경로·저장소명·절대경로)",
    )
    for flag_name, help_text in _PATCH_BOOL_FLAGS:
        patch_parser.add_argument(flag_name, action="store_true", help=help_text)
    _add_runtime_format_flags(patch_parser)
    patch_parser.set_defaults(func=run_patch_command)


def build_parser() -> argparse.ArgumentParser:
    """Build argparse hierarchy for `dev-toolchain runtime`."""
    parser = argparse.ArgumentParser(
        prog="dev-toolchain runtime",
        description="asdf 기반 다중 저장소 런타임 매트릭스 조회·상세 진단·불일치 검사·패치 도구",
    )
    parser.add_argument(
        "-V", "--version", action="version", version=f"%(prog)s {CLI_VERSION}"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    matrix_parser = subparsers.add_parser("matrix", help="전체 저장소 × 런타임 매트릭스 조회")
    matrix_parser.add_argument("--runtime", help="특정 런타임 1종만 필터링 (예: python)")
    _add_common_inspect_flags(matrix_parser)
    _add_runtime_format_flags(matrix_parser, choices=("table", "text", "json", "markdown"))
    matrix_parser.set_defaults(func=run_matrix_command)

    inspect_parser = subparsers.add_parser(
        "inspect", help="특정 저장소의 런타임 선언·상속·감지 파일 상세 조회"
    )
    inspect_parser.add_argument(
        "repo", help="저장소 상대 경로 또는 부분 일치 문자열 (예: databases)"
    )
    _add_common_inspect_flags(inspect_parser)
    _add_runtime_format_flags(inspect_parser)
    inspect_parser.set_defaults(func=run_inspect_command)

    check_parser = subparsers.add_parser(
        "check", help="런타임 핀 누락·드리프트·실행 환경 검사 (어긋나면 exit 1)"
    )
    check_parser.add_argument("--runtime", help="특정 런타임 1종만 검사")
    _add_common_inspect_flags(check_parser)
    _add_runtime_format_flags(check_parser)
    check_parser.set_defaults(func=run_check_command)

    _add_patch_subparser(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning POSIX exit code (0=ok, 1=drift/error, 2=usage/IO error)."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ToolchainError, ValueError) as exc:  # ---- 2
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


# ======== 노트 ========
# 1 기본 dry-run 안전장치(clig.dev Safety)
#   설명: `runtime patch` 는 `--apply` 를 명시하지 않으면 항상 dry-run 으로 계획·diff 만
#   출력하고 디스크를 건드리지 않는다.
#   관련: scripts/runtime/patch_applier.py, tests/test_runtime.py
#   개념: Safe-by-Default, Dry-Run
# 2 CLI 경계 예외 정규화(exit 2)
#   설명: 매니페스트·I/O·버전 해석·유효성 오류(ToolchainError/ValueError)는 트레이스백 없이
#   stderr `ERROR:` 와 종료 코드 2 로 변환해 드리프트(exit 1)와 구분한다.
#   관련: scripts/runtime/errors.py, scripts/toolchain/core/errors.py
#   개념: Fail-Closed, 종료 코드 규약

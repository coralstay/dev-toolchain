# ---
# title: formatters
# description: runtime CLI 의 table·markdown·json 출력을 통합 ReportFormatter 다형성 전략으로 렌더링하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-17'
# ---
# [왜] 기존 formatters.py 는 헤더에 없는 클래스명을 적고 5곳의 `output_format == 'json'/'markdown'` 분기를
#   그대로 남겨 OCP 를 위반했으며, `format_patch_summary` 가 McCabe CC=32(상한 12) · `format_inspect_single_repo` 가
#   CC=13 을 초과했다. 마틴 파울러(리팩터링 2판 Ch.10 Replace Conditional with Polymorphism · Extract Function),
#   조영호(오브젝트 Ch.9 OCP), 로버트 C. 마틴(클린 소프트웨어 OCP), 닐 포드(Building Evolutionary Architectures FF-03),
#   읽기 쉬운 코드(Ch.2-3), RFC 8259(https://www.rfc-editor.org/rfc/rfc8259),
#   NO_COLOR(https://no-color.org/), PEP 544(https://peps.python.org/pep-0544/),
#   PEP 257(https://peps.python.org/pep-0257/)에 근거해 통합 ReportFormatter 전략과 Counter 집계로 정비한다.
# [동작] 입력: 매트릭스·단일 저장소·검사(CheckFindingRecord)·패치 결과 데이터 및 출력 포맷명 → 처리:
#   REPORT_FORMATTERS 레지스트리에서 TableFormatter·MarkdownFormatter·JsonFormatter 전략 조회 후 다형 렌더링 →
#   출력: 결정론적 텍스트 또는 UTF-8 JSON 문자열
# [확인] tests/test_runtime.py, tests/test_round2_regressions.py, tests/test_advanced_quality.py(FF-03)로 검증한다.
# [한계] 터미널 ANSI 컬러 코드는 사용하지 않아 NO_COLOR=1 / TERM=dumb 규약을 자동 준수한다.
"""Polymorphic ReportFormatter strategies (Table, Markdown, JSON) for runtime CLI."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from typing import Protocol

from .models import (
    UNSET_VERSION,
    CheckFindingRecord,
    FindingCode,
    PatchAction,
    PatchPlanItem,
    RepoRuntimeReport,
    RuntimeScope,
)
from .signal_detector import is_actionable_detection

_PATCH_SUMMARY_ACTIONS: tuple[PatchAction, ...] = (
    PatchAction.ADD,
    PatchAction.UPDATE,
    PatchAction.NOOP,
    PatchAction.SKIP_OWNER,
    PatchAction.SKIP_MISSING,
    PatchAction.SKIP_UNUSED,
    PatchAction.ERROR,
)


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _sanitize_terminal_cell(raw_text: str) -> str:
    """Strip ANSI escape sequences and C0 control characters to enforce NO_COLOR/plain output."""
    without_ansi = _ANSI_ESCAPE_RE.sub("", raw_text)
    return _CONTROL_CHAR_RE.sub("", without_ansi)


def _render_plain_grid(headers: list[str], rows: list[list[str]]) -> str:
    clean_headers = [_sanitize_terminal_cell(header) for header in headers]
    clean_rows = [[_sanitize_terminal_cell(cell) for cell in row] for row in rows]
    widths = [len(header) for header in clean_headers]
    for row in clean_rows:
        for column_index, cell in enumerate(row):
            widths[column_index] = max(widths[column_index], len(cell))

    def format_table_row(row_cells: list[str]) -> str:
        return "  ".join(
            cell.ljust(widths[column_index]) for column_index, cell in enumerate(row_cells)
        )

    lines = [format_table_row(clean_headers), "  ".join("-" * width for width in widths)]
    lines.extend(format_table_row(row) for row in clean_rows)
    return "\n".join(lines)


def _render_markdown_grid(headers: list[str], rows: list[list[str]]) -> str:
    clean_headers = [_sanitize_terminal_cell(header).replace("|", "\\|") for header in headers]
    clean_rows = [
        [_sanitize_terminal_cell(cell).replace("|", "\\|") for cell in row] for row in rows
    ]
    lines = [
        "| " + " | ".join(clean_headers) + " |",
        "| " + " | ".join("---" for _ in clean_headers) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in clean_rows)
    return "\n".join(lines)


def cell_for_runtime(
    report: RepoRuntimeReport,
    runtime_name: str,
    *,
    manifest_only: bool = False,
) -> str:
    """Render one matrix cell value for (repository, runtime)."""
    if not report.exists:
        return "MISSING"
    if runtime_name in report.declared:
        declared_version = report.declared[runtime_name]
        has_drift = any(
            finding.code == FindingCode.VERSION_DRIFT and finding.runtime == runtime_name
            for finding in report.findings
        )
        return f"{declared_version}!" if has_drift else declared_version
    detection_signal = report.detected.get(runtime_name)
    if is_actionable_detection(
        detection_signal, runtime_name, report.ignored_runtimes, manifest_only=manifest_only
    ):
        effective_runtime = report.effective.get(runtime_name)
        if effective_runtime and effective_runtime.scope == RuntimeScope.INHERITED:
            return f"^{effective_runtime.version}"
        if effective_runtime and effective_runtime.version != UNSET_VERSION:
            return f"~{effective_runtime.version}*"
        return "*unset"
    return UNSET_VERSION


def _build_matrix_grid(
    global_versions: dict[str, str],
    runtimes: list[str],
    reports: list[RepoRuntimeReport],
    *,
    manifest_only: bool,
) -> tuple[list[str], list[list[str]], str]:
    headers = ["Repository", "Owner", *runtimes, "Issues"]
    rows = [
        [
            repo_report.rel_path,
            repo_report.owner,
            *(
                cell_for_runtime(repo_report, runtime_name, manifest_only=manifest_only)
                for runtime_name in runtimes
            ),
            "OK"
            if not repo_report.findings
            else ",".join(sorted({str(finding.code) for finding in repo_report.findings})),
        ]
        for repo_report in reports
    ]
    global_summary = ", ".join(
        f"{runtime_name}={global_versions.get(runtime_name, UNSET_VERSION)}"
        for runtime_name in runtimes
    )
    return headers, rows, global_summary


def _format_inspect_runtime_row(
    repo_report: RepoRuntimeReport,
    runtime_name: str,
) -> list[str] | None:
    declared_version = repo_report.declared.get(runtime_name, UNSET_VERSION)
    detection_signal = repo_report.detected.get(runtime_name)
    if declared_version == UNSET_VERSION and detection_signal is None:
        return None
    effective_runtime = repo_report.effective.get(runtime_name)
    effective_summary = (
        f"{effective_runtime.version} ({effective_runtime.scope}: {effective_runtime.source})"
        if effective_runtime
        else UNSET_VERSION
    )
    if detection_signal is None:
        detected_summary = UNSET_VERSION
    else:
        confidence_label = (
            "ignored"
            if runtime_name in repo_report.ignored_runtimes
            else str(detection_signal.confidence)
        )
        detected_summary = (
            f"[{confidence_label}] {detection_signal.file_count} files "
            f"({', '.join(detection_signal.samples)})"
        )
    return [runtime_name, declared_version, effective_summary, detected_summary]


def format_inspect_single_repo(
    repo_report: RepoRuntimeReport,
    runtimes: list[str],
) -> str:
    """Render detailed table view for one matched repository."""
    lines = [
        f"Repository : {repo_report.rel_path}",
        f"Path       : {repo_report.abs_path}",
        f"Owner      : {repo_report.owner}",
        f"Local File : {repo_report.local_tool_versions or '(없음)'}",
    ]
    if repo_report.ignored_runtimes:
        ignored_list = ", ".join(repo_report.ignored_runtimes)
        lines.append(f"Ignored    : {ignored_list} (# @runtime-ignore)")
    if not repo_report.exists:
        lines.append("Status     : MISSING")
        return "\n".join(lines)

    rows = [
        row
        for runtime_name in runtimes
        if (row := _format_inspect_runtime_row(repo_report, runtime_name)) is not None
    ]
    lines.append("")
    if rows:
        lines.append(_render_plain_grid(["Runtime", "Declared", "Effective", "Detected"], rows))
    else:
        lines.append("  (선언되거나 감지된 asdf 런타임 없음)")

    if repo_report.findings:
        lines.append("\nFindings:")
        lines.extend(
            f"  [{str(finding.severity).upper()}] {finding.code} ({finding.runtime}): "
            f"{finding.message}"
            for finding in repo_report.findings
        )
    else:
        lines.append("\nFindings: OK (불일치 없음)")
    return "\n".join(lines)


def _summarize_patch_counts(plan_items: Sequence[PatchPlanItem]) -> dict[str, int]:
    action_counts = Counter(str(plan_item.action) for plan_item in plan_items)
    return {action.value: action_counts[action.value] for action in _PATCH_SUMMARY_ACTIONS}


def _build_patch_table_rows(relevant_items: Sequence[PatchPlanItem]) -> list[list[str]]:
    return [
        [
            plan_item.rel_path,
            plan_item.owner,
            str(plan_item.action),
            plan_item.runtime,
            plan_item.old_version or UNSET_VERSION,
            plan_item.new_version,
            f"{plan_item.reason} | {plan_item.draft_status}"
            if plan_item.draft_status
            else plan_item.reason,
        ]
        for plan_item in relevant_items
    ]


def _append_patch_diffs(lines: list[str], relevant_items: Sequence[PatchPlanItem]) -> None:
    diff_actions = (PatchAction.ADD, PatchAction.UPDATE, PatchAction.SKIP_OWNER)
    diff_items = [
        plan_item
        for plan_item in relevant_items
        if plan_item.diff and plan_item.action in diff_actions
    ]
    if not diff_items:
        return
    lines.append("\n--- Diff Preview ---")
    for plan_item in diff_items:
        tag = (
            " [SKIP_OWNER: draft 참고용]"
            if plan_item.action == PatchAction.SKIP_OWNER
            else ""
        )
        lines.append(f"\n# {plan_item.rel_path}{tag}")
        lines.append(plan_item.diff.rstrip("\n"))


class ReportFormatter(Protocol):
    """Unified Strategy/OCP protocol for rendering all runtime CLI reports."""

    def format_matrix(
        self,
        global_tool_versions_path: str,
        global_versions: dict[str, str],
        runtimes: list[str],
        reports: list[RepoRuntimeReport],
        *,
        manifest_only: bool = False,
    ) -> str:
        """Render the workspace-wide repository x runtime matrix report."""
        ...

    def format_inspect(self, matches: list[RepoRuntimeReport], runtimes: list[str]) -> str:
        """Render detailed inspection output for one or more matched repositories."""
        ...

    def format_check(self, records: Sequence[CheckFindingRecord]) -> str:
        """Render compliance and execution-verification findings for `runtime check`."""
        ...

    def format_patch(
        self,
        plan_items: list[PatchPlanItem],
        *,
        dry_run: bool,
        show_diff: bool,
    ) -> str:
        """Render dry-run or applied patch plan summary and optional unified diffs."""
        ...


class TableFormatter:
    """Fixed-width plain-text ReportFormatter implementation (NO_COLOR safe)."""

    def render_grid(self, headers: list[str], rows: list[list[str]]) -> str:  # ---- 1
        """Render a fixed-width plain-text grid without ANSI color escapes."""
        return _render_plain_grid(headers, rows)

    def format_matrix(
        self,
        global_tool_versions_path: str,
        global_versions: dict[str, str],
        runtimes: list[str],
        reports: list[RepoRuntimeReport],
        *,
        manifest_only: bool = False,
    ) -> str:
        """Render the matrix report as an aligned plain-text table with legend."""
        headers, rows, global_summary = _build_matrix_grid(
            global_versions, runtimes, reports, manifest_only=manifest_only
        )
        table_text = self.render_grid(headers, rows)
        return (
            f"Global SSOT ({global_tool_versions_path}):\n"
            f"  {global_summary}\n\n"
            f"{table_text}\n\n"
            "범례: 버전=로컬 핀 | 버전!=전역 불일치 | ^버전=상위 상속(감지) | "
            "~버전*=로컬 핀 누락(전역 상속) | -=미사용/무시"
        )

    def format_inspect(self, matches: list[RepoRuntimeReport], runtimes: list[str]) -> str:
        """Render detailed inspection blocks separated by horizontal dividers."""
        rendered_blocks = [
            format_inspect_single_repo(repo_report, runtimes) for repo_report in matches
        ]
        return ("\n\n" + "=" * 72 + "\n\n").join(rendered_blocks)

    def format_check(self, records: Sequence[CheckFindingRecord]) -> str:
        """Render check findings as a plain-text table or an OK summary line."""
        if not records:
            return "OK: 모든 저장소의 런타임 핀과 상태가 일치합니다."
        rows = [
            [
                record.report.rel_path,
                record.report.owner,
                str(record.finding.code),
                record.finding.runtime,
                record.finding.message,
            ]
            for record in records
        ]
        table_text = self.render_grid(
            ["Repository", "Owner", "Code", "Runtime", "Detail"], rows
        )
        return f"{table_text}\n\n총 {len(records)}건의 런타임 불일치/누락이 발견되었습니다."

    def format_patch(
        self,
        plan_items: list[PatchPlanItem],
        *,
        dry_run: bool,
        show_diff: bool,
    ) -> str:
        """Render patch summary table and optional unified diffs as plain text."""
        relevant_items = [item for item in plan_items if item.action != PatchAction.SKIP_UNUSED]
        mode_label = (
            "DRY-RUN (변경 없음 — 실제 적용은 --apply)" if dry_run else "APPLY 완료"
        )
        lines = [f"[{mode_label}]", ""]
        rows = _build_patch_table_rows(relevant_items)
        if rows:
            lines.append(
                self.render_grid(
                    ["Repository", "Owner", "Action", "Runtime", "Old", "New", "Detail"], rows
                )
            )
        else:
            lines.append("변경 대상 저장소가 없습니다.")
        if show_diff:
            _append_patch_diffs(lines, relevant_items)
        return "\n".join(lines)


class MarkdownFormatter(TableFormatter):
    """GitHub-Flavored Markdown ReportFormatter implementation."""

    def render_grid(self, headers: list[str], rows: list[list[str]]) -> str:
        """Render a GitHub-Flavored Markdown pipe table."""
        return _render_markdown_grid(headers, rows)

    def format_matrix(
        self,
        global_tool_versions_path: str,
        global_versions: dict[str, str],
        runtimes: list[str],
        reports: list[RepoRuntimeReport],
        *,
        manifest_only: bool = False,
    ) -> str:
        """Render the matrix report as a Markdown table with inline code legend."""
        del global_tool_versions_path
        headers, rows, global_summary = _build_matrix_grid(
            global_versions, runtimes, reports, manifest_only=manifest_only
        )
        table_text = self.render_grid(headers, rows)
        return (
            f"**Global SSOT**: `{global_summary}`\n\n"
            f"{table_text}\n\n"
            "> 범례: `버전`=로컬 핀, `버전!`=전역과 불일치, `^버전`=상위 폴더 상속(감지됨), "
            "`~버전*`=전역 상속만(로컬 핀 누락), `-`=미사용/무시"
        )


class JsonFormatter:
    """Deterministic UTF-8 JSON ReportFormatter implementation."""

    def render_payload(self, payload: object) -> str:
        """Serialize a payload to indented UTF-8 RFC 8259 JSON."""
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def format_matrix(
        self,
        global_tool_versions_path: str,
        global_versions: dict[str, str],
        runtimes: list[str],
        reports: list[RepoRuntimeReport],
        *,
        manifest_only: bool = False,
    ) -> str:
        """Render the matrix report as structured UTF-8 JSON."""
        del global_tool_versions_path, manifest_only
        repo_items = [{"path": repo_report.rel_path, **repo_report.to_dict()} for repo_report in reports]
        return self.render_payload(
            {
                "schema_version": 1,
                "tool": "dev-toolchain",
                "command": "runtime.matrix",
                "verdict": "PASS",
                "summary": {"repositories": len(reports), "runtimes": len(runtimes)},
                "items": repo_items,
                "global_ssot": global_versions,
                "runtimes": runtimes,
                "repositories": [repo_report.to_dict() for repo_report in reports],
            }
        )

    def format_inspect(self, matches: list[RepoRuntimeReport], runtimes: list[str]) -> str:
        """Render matched repository snapshots as canonical AE-01 UTF-8 JSON envelope."""
        del runtimes
        matched_items = [{"path": matched_report.rel_path, **matched_report.to_dict()} for matched_report in matches]
        return self.render_payload(
            {
                "schema_version": 1,
                "tool": "dev-toolchain",
                "command": "runtime.inspect",
                "verdict": "PASS",
                "summary": {"matches": len(matched_items)},
                "items": matched_items,
                "matches": matched_items,
            }
        )

    def format_check(self, records: Sequence[CheckFindingRecord]) -> str:
        """Render check findings and aggregate counts as canonical AE-01 UTF-8 JSON."""
        finding_items = [
            {
                "path": record.report.rel_path,
                "repository": record.report.rel_path,
                "owner": record.report.owner,
                "severity": str(record.finding.severity),
                "code": str(record.finding.code),
                "runtime": record.finding.runtime,
                "message": record.finding.message,
            }
            for record in records
        ]
        return self.render_payload(
            {
                "schema_version": 1,
                "tool": "dev-toolchain",
                "command": "runtime.check",
                "verdict": "PASS" if len(records) == 0 else "FAIL",
                "summary": {"findings": len(records), "ok": len(records) == 0},
                "items": finding_items,
                "ok": len(records) == 0,
                "count": len(records),
                "findings": finding_items,
            }
        )

    def format_patch(
        self,
        plan_items: list[PatchPlanItem],
        *,
        dry_run: bool,
        show_diff: bool,
    ) -> str:
        """Render patch mode, Counter action summary, and non-skipped items as JSON."""
        del show_diff
        relevant_items = [item for item in plan_items if item.action != PatchAction.SKIP_UNUSED]
        has_errors = any(item.action == PatchAction.ERROR for item in plan_items)
        return self.render_payload(
            {
                "schema_version": 1,
                "tool": "dev-toolchain",
                "command": "runtime.patch",
                "verdict": "FAIL" if has_errors else "PASS",
                "mode": "dry-run" if dry_run else "apply",
                "summary": _summarize_patch_counts(plan_items),
                "items": [{"path": plan_item.rel_path, **plan_item.to_dict()} for plan_item in relevant_items],
            }
        )


TABLE_FORMATTER = TableFormatter()
MARKDOWN_FORMATTER = MarkdownFormatter()
JSON_FORMATTER = JsonFormatter()

PLAIN_TABLE_FORMATTER = TABLE_FORMATTER  # ---- 2
MARKDOWN_TABLE_FORMATTER = MARKDOWN_FORMATTER

REPORT_FORMATTERS: dict[str, ReportFormatter] = {
    "table": TABLE_FORMATTER,
    "markdown": MARKDOWN_FORMATTER,
    "json": JSON_FORMATTER,
}


def get_report_formatter(output_format: str) -> ReportFormatter:
    """Lookup a registered ReportFormatter strategy by format key."""
    formatter = REPORT_FORMATTERS.get(output_format)
    if formatter is None:
        raise ValueError(f"지원하지 않는 출력 형식입니다: {output_format!r}")
    return formatter


def format_matrix_output(
    global_tool_versions_path: str,
    global_versions: dict[str, str],
    runtimes: list[str],
    reports: list[RepoRuntimeReport],
    output_format: str,
    *,
    manifest_only: bool = False,
) -> str:
    """Render `runtime matrix` output via polymorphic ReportFormatter dispatch."""
    return get_report_formatter(output_format).format_matrix(
        global_tool_versions_path,
        global_versions,
        runtimes,
        reports,
        manifest_only=manifest_only,
    )


def format_inspect_output(
    matches: list[RepoRuntimeReport],
    runtimes: list[str],
    output_format: str,
) -> str:
    """Render `runtime inspect` output via polymorphic ReportFormatter dispatch."""
    return get_report_formatter(output_format).format_inspect(matches, runtimes)


def format_check_output(
    records: Sequence[CheckFindingRecord],
    output_format: str,
) -> str:
    """Render `runtime check` findings via polymorphic ReportFormatter dispatch."""
    return get_report_formatter(output_format).format_check(records)


def format_patch_summary(
    plan_items: list[PatchPlanItem],
    *,
    dry_run: bool,
    output_format: str,
    show_diff: bool,
) -> str:
    """Render `runtime patch` plan/apply summary via polymorphic ReportFormatter dispatch."""
    return get_report_formatter(output_format).format_patch(
        plan_items,
        dry_run=dry_run,
        show_diff=show_diff,
    )


__all__ = [
    "JSON_FORMATTER",
    "MARKDOWN_FORMATTER",
    "MARKDOWN_TABLE_FORMATTER",
    "PLAIN_TABLE_FORMATTER",
    "REPORT_FORMATTERS",
    "TABLE_FORMATTER",
    "JsonFormatter",
    "MarkdownFormatter",
    "ReportFormatter",
    "TableFormatter",
    "cell_for_runtime",
    "format_check_output",
    "format_inspect_output",
    "format_inspect_single_repo",
    "format_matrix_output",
    "format_patch_summary",
    "get_report_formatter",
]

# ======== 노트 ========
# 1 ANSI 이스케이프 무출력(NO_COLOR / TERM=dumb 준수)
#   설명: 모든 표 렌더러가 순수 텍스트만 출력하므로 파이프·로그 리다이렉션·NO_COLOR=1 환경에서
#   제어 문자가 섞이지 않는다.
#   관련: https://no-color.org/, tests/test_advanced_quality.py (test_pw_cli_flags_and_no_color_pairwise)
#   개념: NO_COLOR 규약
# 2 기존 심볼 호환 별칭 유지
#   설명: 통합 ReportFormatter 전환 이전 이름을 참조하는 외부 호출자·테스트 호환성을 위해
#   PLAIN_TABLE_FORMATTER · MARKDOWN_TABLE_FORMATTER 별칭을 유지한다.
#   관련: tests/test_round2_regressions.py
#   개념: 하위 호환성, OCP

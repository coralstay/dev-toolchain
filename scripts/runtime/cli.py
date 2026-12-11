# ---
# title: cli
# description: dev-toolchain runtime(matrix·inspect·check·patch) 서브커맨드 CLI 및 출력 렌더러
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 저장소별 런타임 매트릭스 조회, 단일 저장소 상세 진단, 드리프트·실행 환경 게이트 검사, 패치 미리보기/적용을
#   사람(터미널 표)·문서(Markdown)·자동화(JSON) 모두에서 일관된 인터페이스로 호출해야 한다.
# [동작] 입력: CLI 인자(matrix|inspect|check|patch) → 처리: detector·resolver·patcher 조합 실행 및 포맷 렌더링 →
#   출력: table/markdown/json 표준출력 및 종료 코드(check 불일치 시 1, 정상 0)
# [확인] tests/test_runtime.py 의 CLI 엔드투엔드 테스트 및 실제 ~/githubs 워크스페이스 실측으로 검증한다.
# [한계] 표준 라이브러리 argparse 와 텍스트 표 렌더링만 사용하며 외부 TUI 라이브러리는 의존하지 않는다.
from __future__ import annotations

import argparse
import json
import os
import sys

from .detector import (
    DEFAULT_RUNTIMES,
    RuntimeEnv,
    inspect_workspace,
    is_actionable_detection,
)
from .models import PatchPlanItem, RepoRuntimeReport
from .patcher import VALID_ACTORS, apply_patch_plan, plan_runtime_patches
from .resolver import (
    VersionResolveError,
    ensure_runtime_installed,
    list_all_installed,
    resolve_version_spec,
)


def _cell_for_runtime(report: RepoRuntimeReport, rt: str, *, manifest_only: bool = False) -> str:
    if not report.exists:
        return "MISSING"
    if rt in report.declared:
        ver = report.declared[rt]
        has_drift = any(f.code == "VERSION_DRIFT" and f.runtime == rt for f in report.findings)
        return f"{ver}!" if has_drift else ver
    sig = report.detected.get(rt)
    if is_actionable_detection(sig, rt, report.ignored_runtimes, manifest_only=manifest_only):
        eff = report.effective.get(rt)
        if eff and eff.scope == "inherited":
            return f"^{eff.version}"
        return f"~{eff.version}*" if eff and eff.version != "-" else "*unset"
    return "-"


def _render_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt(row: list[str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))

    lines = [fmt(headers), "  ".join("-" * w for w in widths)]
    lines.extend(fmt(r) for r in rows)
    return "\n".join(lines)


def _render_markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _active_runtimes(global_versions: dict[str, str], reports: list[RepoRuntimeReport], rt_filter: str | None) -> list[str]:
    if rt_filter:
        return [rt_filter]
    ordered = list(global_versions.keys()) or list(DEFAULT_RUNTIMES)
    for rep in reports:
        for rt in (*rep.declared.keys(), *rep.detected.keys()):
            if rt not in ordered:
                ordered.append(rt)
    return ordered


def cmd_matrix(args: argparse.Namespace) -> int:
    env = RuntimeEnv.from_env()
    installed_map = None
    if args.check_asdf:
        installed_map = list_all_installed((args.runtime,) if args.runtime else DEFAULT_RUNTIMES)

    global_doc, reports = inspect_workspace(
        env,
        runtime_filter=args.runtime,
        installed_map=installed_map,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
        verify_exec=args.verify_exec,
    )
    global_versions = {k: v.version for k, v in global_doc.runtimes.items()}
    runtimes = _active_runtimes(global_versions, reports, args.runtime)

    if args.format == "json":
        payload = {
            "global_ssot": global_versions,
            "runtimes": runtimes,
            "repositories": [r.to_dict() for r in reports],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    headers = ["Repository", "Owner", *runtimes, "Issues"]
    rows: list[list[str]] = []
    for rep in reports:
        issue_count = len(rep.findings)
        issue_str = "OK" if issue_count == 0 else ",".join(sorted({f.code for f in rep.findings}))
        rows.append(
            [
                rep.rel_path,
                rep.owner,
                *(_cell_for_runtime(rep, rt, manifest_only=args.manifest_only) for rt in runtimes),
                issue_str,
            ]
        )

    global_summary = ", ".join(f"{rt}={global_versions.get(rt, '-')}" for rt in runtimes)
    if args.format == "markdown":
        print(f"**Global SSOT**: `{global_summary}`\n")
        print(_render_markdown_table(headers, rows))
        print("\n> 범례: `버전`=로컬 핀, `버전!`=전역과 불일치, `^버전`=상위 폴더 상속(감지됨), `~버전*`=전역 상속만(로컬 핀 누락), `-`=미사용/무시")
    else:
        print(f"Global SSOT ({env.global_tool_versions}):")
        print(f"  {global_summary}\n")
        print(_render_table(headers, rows))
        print("\n범례: 버전=로컬 핀 | 버전!=전역 불일치 | ^버전=상위 상속(감지) | ~버전*=로컬 핀 누락(전역 상속) | -=미사용/무시")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    env = RuntimeEnv.from_env()
    installed_map = list_all_installed(DEFAULT_RUNTIMES) if args.check_asdf else None
    global_doc, reports = inspect_workspace(
        env,
        installed_map=installed_map,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
        verify_exec=args.verify_exec,
    )

    query = args.repo
    query_abs = os.path.abspath(os.path.expanduser(query))
    exact = [
        r
        for r in reports
        if r.rel_path == query or r.abs_path == query_abs or os.path.realpath(r.abs_path) == os.path.realpath(query_abs)
    ]
    matches = exact or [r for r in reports if query in r.rel_path or query in r.abs_path]
    if not matches:
        print(f"ERROR: '{query}' 와 일치하는 저장소를 찾지 못했습니다.", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps([m.to_dict() for m in matches], ensure_ascii=False, indent=2))
        return 0

    global_versions = {k: v.version for k, v in global_doc.runtimes.items()}
    runtimes = _active_runtimes(global_versions, matches, None)

    for idx, rep in enumerate(matches):
        if idx > 0:
            print("\n" + "=" * 72 + "\n")
        print(f"Repository : {rep.rel_path}")
        print(f"Path       : {rep.abs_path}")
        print(f"Owner      : {rep.owner}")
        print(f"Local File : {rep.local_tool_versions or '(없음)'}")
        if rep.ignored_runtimes:
            print(f"Ignored    : {', '.join(rep.ignored_runtimes)} (# @runtime-ignore)")
        if not rep.exists:
            print("Status     : MISSING")
            continue

        rows: list[list[str]] = []
        for rt in runtimes:
            dec = rep.declared.get(rt, "-")
            eff = rep.effective.get(rt)
            eff_str = f"{eff.version} ({eff.scope}: {eff.source})" if eff else "-"
            sig = rep.detected.get(rt)
            if sig:
                tag = "ignored" if rt in rep.ignored_runtimes else sig.confidence
                det_str = f"[{tag}] {sig.file_count} files ({', '.join(sig.samples)})"
            else:
                det_str = "-"
            if dec == "-" and det_str == "-":
                continue
            rows.append([rt, dec, eff_str, det_str])

        print()
        if rows:
            print(_render_table(["Runtime", "Declared", "Effective", "Detected"], rows))
        else:
            print("  (선언되거나 감지된 asdf 런타임 없음)")

        if rep.findings:
            print("\nFindings:")
            for f in rep.findings:
                print(f"  [{f.severity.upper()}] {f.code} ({f.runtime}): {f.message}")
        else:
            print("\nFindings: OK (불일치 없음)")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    env = RuntimeEnv.from_env()
    installed_map = (
        list_all_installed((args.runtime,) if args.runtime else DEFAULT_RUNTIMES)
        if args.check_asdf
        else None
    )
    _, reports = inspect_workspace(
        env,
        runtime_filter=args.runtime,
        installed_map=installed_map,
        allow_inherited=args.allow_inherited,
        manifest_only=args.manifest_only,
        verify_exec=args.verify_exec,
    )

    findings_flat: list[tuple[RepoRuntimeReport, str, str, str, str]] = []
    for rep in reports:
        for f in rep.findings:
            findings_flat.append((rep, f.severity, f.code, f.runtime, f.message))

    if args.format == "json":
        payload = {
            "ok": len(findings_flat) == 0,
            "count": len(findings_flat),
            "findings": [
                {
                    "repository": rep.rel_path,
                    "owner": rep.owner,
                    "severity": sev,
                    "code": code,
                    "runtime": rt,
                    "message": msg,
                }
                for rep, sev, code, rt, msg in findings_flat
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if not findings_flat else 1

    if not findings_flat:
        print("OK: 모든 저장소의 런타임 핀과 상태가 일치합니다.")
        return 0

    rows = [
        [rep.rel_path, rep.owner, code, rt, msg]
        for rep, _sev, code, rt, msg in findings_flat
    ]
    print(_render_table(["Repository", "Owner", "Code", "Runtime", "Detail"], rows))
    print(f"\n총 {len(findings_flat)}건의 런타임 불일치/누락이 발견되었습니다.")
    return 1


def _print_patch_summary(
    items: list[PatchPlanItem],
    *,
    dry_run: bool,
    fmt: str,
    show_diff: bool,
) -> None:
    relevant = [i for i in items if i.action != "skip_unused"]
    if fmt == "json":
        payload = {
            "mode": "dry-run" if dry_run else "apply",
            "summary": {
                "add": sum(1 for i in items if i.action == "add"),
                "update": sum(1 for i in items if i.action == "update"),
                "noop": sum(1 for i in items if i.action == "noop"),
                "skip_owner": sum(1 for i in items if i.action == "skip_owner"),
                "skip_missing": sum(1 for i in items if i.action == "skip_missing"),
                "skip_unused": sum(1 for i in items if i.action == "skip_unused"),
            },
            "items": [i.to_dict() for i in relevant],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    mode_label = "DRY-RUN (변경 없음 — 실제 적용은 --apply)" if dry_run else "APPLY 완료"
    print(f"[{mode_label}]\n")
    rows = []
    for i in relevant:
        detail = i.reason
        if i.draft_status:
            detail = f"{detail} | {i.draft_status}"
        rows.append(
            [
                i.rel_path,
                i.owner,
                i.action,
                i.runtime,
                i.old_version or "-",
                i.new_version,
                detail,
            ]
        )
    if rows:
        print(_render_table(["Repository", "Owner", "Action", "Runtime", "Old", "New", "Detail"], rows))
    else:
        print("변경 대상 저장소가 없습니다.")

    if show_diff:
        diffs = [i for i in relevant if i.diff and i.action in ("add", "update", "skip_owner")]
        if diffs:
            print("\n--- Diff Preview ---")
            for i in diffs:
                tag = " [SKIP_OWNER: draft 참고용]" if i.action == "skip_owner" else ""
                print(f"\n# {i.rel_path}{tag}")
                print(i.diff.rstrip("\n"))


def cmd_patch(args: argparse.Namespace) -> int:
    env = RuntimeEnv.from_env()

    if args.sync_global:
        global_doc, reports = inspect_workspace(
            env,
            runtime_filter=args.runtime,
            allow_inherited=args.allow_inherited,
            manifest_only=args.manifest_only,
        )
        if args.runtime:
            if args.runtime not in global_doc.runtimes:
                print(
                    f"ERROR: 전역 SSOT 에 '{args.runtime}' 런타임이 없습니다.",
                    file=sys.stderr,
                )
                return 1
            targets = [(args.runtime, global_doc.runtimes[args.runtime].version)]
        else:
            targets = [(rt, entry.version) for rt, entry in global_doc.runtimes.items()]
        if not targets:
            print("ERROR: 전역 SSOT 에서 정렬할 런타임을 찾지 못했습니다.", file=sys.stderr)
            return 1
    else:
        if not args.runtime or not args.version:
            print("ERROR: `patch <runtime> <version>` 또는 `patch --sync-global` 형식으로 실행하세요.", file=sys.stderr)
            return 2
        global_doc, reports = inspect_workspace(
            env,
            runtime_filter=args.runtime,
            allow_inherited=args.allow_inherited,
            manifest_only=args.manifest_only,
        )
        global_versions = {k: v.version for k, v in global_doc.runtimes.items()}
        try:
            resolved = resolve_version_spec(args.runtime, args.version, global_versions)
        except VersionResolveError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        targets = [(args.runtime, resolved)]

    dry_run = not args.apply
    if not dry_run and not args.skip_asdf_check:
        for rt, ver in targets:
            ok, msg = ensure_runtime_installed(rt, ver, auto_install=args.install)
            if not ok:
                print(f"ERROR: {msg}", file=sys.stderr)
                return 1

    all_items: list[PatchPlanItem] = []
    for rt, ver in targets:
        plan = plan_runtime_patches(
            reports,
            env,
            rt,
            ver,
            actor=args.actor,
            only_repos=tuple(args.only or ()),
            force_all=args.all,
            allow_inherited=args.allow_inherited,
            manifest_only=args.manifest_only,
            update_global=args.update_global and not args.sync_global,
        )
        executed = apply_patch_plan(
            plan,
            dry_run=dry_run,
            actor=args.actor,
            create_drafts=args.create_drafts,
        )
        all_items.extend(executed)

    _print_patch_summary(
        all_items,
        dry_run=dry_run,
        fmt=args.format,
        show_diff=not args.no_diff,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dev-toolchain runtime",
        description="asdf 기반 다중 저장소 런타임 매트릭스 조회·상세 진단·불일치 검사·패치 지정 도구",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_matrix = sub.add_parser("matrix", help="전체 저장소 × 런타임 매트릭스 조회")
    p_matrix.add_argument("--runtime", help="특정 런타임 1종만 필터링 (예: python)")
    p_matrix.add_argument("--allow-inherited", action="store_true", help="상위 디렉터리 상속 일치 시 누락 경고 제외")
    p_matrix.add_argument("--manifest-only", action="store_true", help="매니페스트 파일 기반 확정 신호만 진단")
    p_matrix.add_argument("--check-asdf", action="store_true", help="asdf 실제 설치 여부까지 검증")
    p_matrix.add_argument("--verify-exec", action="store_true", help="실제 asdf current · PATH 섀도잉 · .venv 버전까지 실측 검증")
    p_matrix.add_argument("--format", choices=("table", "json", "markdown"), default="table")
    p_matrix.set_defaults(func=cmd_matrix)

    p_inspect = sub.add_parser("inspect", help="특정 저장소의 런타임 선언·상속·감지 파일 상세 조회")
    p_inspect.add_argument("repo", help="저장소 상대 경로 또는 부분 일치 문자열 (예: databases)")
    p_inspect.add_argument("--allow-inherited", action="store_true")
    p_inspect.add_argument("--manifest-only", action="store_true")
    p_inspect.add_argument("--check-asdf", action="store_true")
    p_inspect.add_argument("--verify-exec", action="store_true", help="실제 asdf current · PATH 섀도잉 · .venv 버전까지 실측 검증")
    p_inspect.add_argument("--format", choices=("table", "json"), default="table")
    p_inspect.set_defaults(func=cmd_inspect)

    p_check = sub.add_parser("check", help="런타임 핀 누락·드리프트·실행 환경 검사 (어긋나면 exit 1)")
    p_check.add_argument("--runtime", help="특정 런타임 1종만 검사")
    p_check.add_argument("--allow-inherited", action="store_true")
    p_check.add_argument("--manifest-only", action="store_true", help="매니페스트 파일 기반 확정 신호만 검사")
    p_check.add_argument("--check-asdf", action="store_true")
    p_check.add_argument("--verify-exec", action="store_true", help="실제 asdf current · PATH 섀도잉 · .venv 버전까지 실측 검증")
    p_check.add_argument("--format", choices=("table", "json"), default="table")
    p_check.set_defaults(func=cmd_check)

    p_patch = sub.add_parser("patch", help="저장소 .tool-versions 패치 지정 (기본 dry-run, --apply 로 적용)")
    p_patch.add_argument("runtime", nargs="?", help="런타임 이름 (예: python, java, nodejs)")
    p_patch.add_argument("version", nargs="?", help="목표 버전 (예: 3.14.11, 3.14.x, temurin-25.0.x, global)")
    p_patch.add_argument("--sync-global", action="store_true", help="전역 SSOT .tool-versions 기준으로 전 저장소 정렬")
    p_patch.add_argument("--update-global", action="store_true", help="전역 SSOT .tool-versions 도 함께 갱신")
    p_patch.add_argument("--apply", action="store_true", help="실제 파일에 원자적으로 반영 (생략 시 dry-run)")
    p_patch.add_argument("--actor", choices=VALID_ACTORS, default="antigravity", help="현재 작업 주체 (decision-25 담당 경계)")
    p_patch.add_argument("--only", action="append", help="특정 저장소만 대상 지정 (반복·부분 일치 가능)")
    p_patch.add_argument("--all", action="store_true", help="미사용 저장소에도 강제로 핀 추가")
    p_patch.add_argument("--allow-inherited", action="store_true", help="상위 디렉터리 상속 일치 시 패치 생략")
    p_patch.add_argument("--manifest-only", action="store_true", help="매니페스트 파일 기반 확정 신호만 패치 대상 포함")
    p_patch.add_argument("--install", action="store_true", help="asdf 미설치 버전이면 먼저 asdf install 실행")
    p_patch.add_argument("--skip-asdf-check", action="store_true", help="asdf 설치 여부 사전 검증 생략")
    p_patch.add_argument("--create-drafts", action="store_true", help="타 담당 저장소에 backlog draft 멱등 생성(--apply 와 병행)")
    p_patch.add_argument("--no-diff", action="store_true", help="diff 미리보기 출력 생략")
    p_patch.add_argument("--format", choices=("table", "json"), default="table")
    p_patch.set_defaults(func=cmd_patch)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

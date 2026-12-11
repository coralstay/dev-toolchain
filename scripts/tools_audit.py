# ---
# title: tools_audit
# description: 전 저장소·@oss 의 표준 CLI 후보를 역방향 스캔해 ~/githubs/bin 등록 누락·낡은 제외·bin/README 불일치를 감사하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 기존 workspace status · tools status 는 이미 bin/ 에 등록된 링크끼리만 대조해, 저장소나 @oss 에 새 CLI 를
#   만들어 놓고 ~/githubs/bin/ 등록을 빠뜨린 경우(예: handcrafted-python 의 hc)나 bin/README.md 드리프트를 잡지 못했다.
# [동작] 입력: workspace/repos.tsv · workspace/tools-ignore.tsv · ~/githubs/bin/* · opensource/in-use/*/current/bin/* →
#   처리: 4개 표준 원천(pyproject.toml, <repo>/bin/*, 루트 100755, @oss bin/*) 역방향 차집합 + 낡은 제외 감지 + bin/README.md 대조 →
#   출력: 감사 표 및 종료 코드(미분류·낡은 제외·문서 불일치 있으면 1, 없으면 0)
# [확인] tests/test_workspace.py 의 tools audit 단위·회귀 테스트 및 실제 ~/githubs 전 저장소 실측으로 검증한다.
# [한계] scripts/ 하위 깊은 폴더에 chmod +x 없이 두고 `python3 scripts/...` 로만 실행하는 비표준 스크립트는 자동 추정하지 않는다.
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

IGNORE_KINDS = ("pyproject", "repo", "oss")
AUTO_SKIP_ROOT_FILES = frozenset({"gradlew"})
_TEST_FILE_RE = re.compile(r"^(test_.+|.+_test)\.(py|sh)$")
_SECTION_RE = re.compile(r"^\[([^\]]+)\]\s*$")
_KV_RE = re.compile(r'^([A-Za-z0-9_.-]+)\s*=\s*["\']([^"\']+)["\']')
_TABLE_CMD_RE = re.compile(r"^\|\s*`([^`]+)`\s*\|")
_BACKTICK_RE = re.compile(r"`([^`]+)`")

TOOLS_IGNORE_HEADER = (
    "# workspace/tools-ignore.tsv - ~/githubs/bin 등록 제외 사유 목록 (SSOT)",
    "# 형식: <구분><TAB><대상><TAB><제외 사유>",
    "#   구분: pyproject | repo | oss",
    "#   대상:",
    "#     pyproject : <저장소상대경로>:<스크립트명>",
    "#     repo      : <저장소상대경로>/<파일경로>",
    "#     oss       : <파일명>",
    "# 검증: dev-toolchain workspace tools audit",
)


@dataclass(frozen=True)
class Candidate:
    """Discovered CLI entrypoint candidate outside ~/githubs/bin."""

    kind: str  # "pyproject" | "repo" | "oss"
    key: str  # canonical identifier matching tools-ignore.tsv
    repo_rel: str
    display_source: str
    abs_path: str | None = None


SYSTEM_BIN_DIRS = ("/bin", "/usr/bin")
_OSS_SEGMENT = f"{os.sep}opensource{os.sep}in-use{os.sep}"


@dataclass(frozen=True)
class AuditFinding:
    """Single discrepancy found by reverse bin audit."""

    code: str  # "UNREGISTERED" | "STALE_IGNORE" | "README_MISSING" | "README_EXTRA" | "SYSTEM_SHADOW"
    kind: str
    key: str
    detail: str


def _parse_pyproject_scripts(path: str) -> dict[str, str]:
    """Extract [project.scripts] table from pyproject.toml (Python 3.9+ stdlib compatible)."""
    try:
        import tomllib  # type: ignore[import-not-found]
    except ImportError:
        tomllib = None

    if tomllib is not None:
        try:
            with open(path, "rb") as fh:
                data = tomllib.load(fh)
            scripts = data.get("project", {}).get("scripts", {})
            if isinstance(scripts, dict):
                return {str(k): str(v) for k, v in scripts.items()}
            return {}
        except (OSError, ValueError):
            return {}

    # Python 3.9 / 3.10 stdlib fallback
    scripts: dict[str, str] = {}
    in_scripts = False
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                stripped = raw.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                sec = _SECTION_RE.match(stripped)
                if sec:
                    in_scripts = sec.group(1).strip() == "project.scripts"
                    continue
                if in_scripts:
                    clean = stripped.split("#", 1)[0].strip()
                    m = _KV_RE.match(clean)
                    if m:
                        scripts[m.group(1)] = m.group(2)
    except OSError:
        return {}
    return scripts


def _list_repo_exec_candidates(repo_path: str) -> list[str]:
    """Return tracked executable (100755) files at repo root or `<repo>/bin/*`."""
    candidates: list[str] = []
    if os.path.exists(os.path.join(repo_path, ".git")):
        proc = subprocess.run(
            ["git", "-C", repo_path, "ls-files", "-s"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            for raw in proc.stdout.splitlines():
                parts = raw.split("\t", 1)
                if len(parts) != 2:
                    continue
                mode = parts[0].split()[0]
                rel = parts[1]
                if mode != "100755" or rel.endswith(".bak"):
                    continue
                if "/" not in rel or (rel.startswith("bin/") and rel.count("/") == 1):
                    candidates.append(rel)
            return sorted(candidates)

    # Non-git directory fallback (used in lightweight tests)
    for fname in sorted(os.listdir(repo_path)):
        full = os.path.join(repo_path, fname)
        if fname.endswith(".bak") or not os.path.isfile(full) or os.path.islink(full):
            continue
        if os.access(full, os.X_OK):
            candidates.append(fname)
    bin_sub = os.path.join(repo_path, "bin")
    if os.path.isdir(bin_sub) and not os.path.islink(bin_sub):
        for fname in sorted(os.listdir(bin_sub)):
            full = os.path.join(bin_sub, fname)
            if fname.endswith(".bak") or not os.path.isfile(full):
                continue
            if os.access(full, os.X_OK):
                candidates.append(f"bin/{fname}")
    return sorted(candidates)


def _is_auto_skipped_exec(rel_file: str) -> bool:
    base = os.path.basename(rel_file)
    if base in AUTO_SKIP_ROOT_FILES:
        return True
    return bool(_TEST_FILE_RE.match(base))


def discover_candidates(githubs_root: str, repo_rels: list[str]) -> list[Candidate]:
    """Collect CLI candidates from repos.tsv repositories and opensource/in-use/*/current/bin/*."""
    found: list[Candidate] = []
    for rel in sorted(set(repo_rels)):
        if rel == "bin":
            continue
        repo_dir = os.path.join(githubs_root, rel)
        if not os.path.isdir(repo_dir):
            continue

        # 1) pyproject.toml [project.scripts]
        pyproject = os.path.join(repo_dir, "pyproject.toml")
        if os.path.isfile(pyproject):
            for script_name, target in sorted(_parse_pyproject_scripts(pyproject).items()):
                found.append(
                    Candidate(
                        kind="pyproject",
                        key=f"{rel}:{script_name}",
                        repo_rel=rel,
                        display_source=f"{rel}/pyproject.toml ({script_name} = {target})",
                        abs_path=pyproject,
                    )
                )

        # 2) Root-level executables & <repo>/bin/* executables
        for rel_file in _list_repo_exec_candidates(repo_dir):
            if _is_auto_skipped_exec(rel_file):
                continue
            found.append(
                Candidate(
                    kind="repo",
                    key=f"{rel}/{rel_file}",
                    repo_rel=rel,
                    display_source=f"{rel}/{rel_file}",
                    abs_path=os.path.join(repo_dir, rel_file),
                )
            )

    # 3) opensource/in-use/*/current/bin/*
    oss_root = os.path.join(githubs_root, "opensource", "in-use")
    if os.path.isdir(oss_root):
        seen_oss: set[str] = set()
        for pkg in sorted(os.listdir(oss_root)):
            bin_dir = os.path.join(oss_root, pkg, "current", "bin")
            if not os.path.isdir(bin_dir):
                continue
            for fname in sorted(os.listdir(bin_dir)):
                if fname.startswith(".") or fname.endswith(".bak"):
                    continue
                full = os.path.join(bin_dir, fname)
                if not (os.path.isfile(full) or os.path.islink(full)):
                    continue
                if fname in seen_oss:
                    continue
                seen_oss.add(fname)
                found.append(
                    Candidate(
                        kind="oss",
                        key=fname,
                        repo_rel=f"opensource/in-use/{pkg}",
                        display_source=f"opensource/in-use/{pkg}/current/bin/{fname}",
                        abs_path=full,
                    )
                )

    return found


def load_tools_ignore(path: str) -> dict[tuple[str, str], str]:
    """Read workspace/tools-ignore.tsv into {(kind, key): reason}."""
    ignores: dict[tuple[str, str], str] = {}
    if not os.path.isfile(path):
        return ignores
    with open(path, encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 3 or not all(parts):
                raise ValueError(f"{path}:{lineno}: 탭으로 나뉜 3열(<구분>\\t<대상>\\t<사유>)이 필요합니다: {line!r}")
            kind, key, reason = parts
            if kind not in IGNORE_KINDS:
                raise ValueError(f"{path}:{lineno}: 알 수 없는 구분 {kind!r} ({'/'.join(IGNORE_KINDS)} 중 하나)")
            ignores[(kind, key)] = reason
    return ignores


def collect_bin_links(githubs_root: str) -> tuple[dict[str, str], set[str], set[str]]:
    """Return (name->resolved_rel_or_abs, resolved_realpaths, normalized_relpaths_from_root)."""
    bin_dir = os.path.join(githubs_root, "bin")
    by_name: dict[str, str] = {}
    real_targets: set[str] = set()
    rel_targets: set[str] = set()
    if not os.path.isdir(bin_dir):
        return by_name, real_targets, rel_targets

    root_norm = os.path.normpath(githubs_root)
    root_real = os.path.realpath(githubs_root)
    for fname in sorted(os.listdir(bin_dir)):
        full = os.path.join(bin_dir, fname)
        if not os.path.islink(full):
            continue
        raw_target = os.readlink(full)
        joined = raw_target if os.path.isabs(raw_target) else os.path.normpath(os.path.join(bin_dir, raw_target))
        by_name[fname] = joined
        if os.path.exists(full):
            real_targets.add(os.path.realpath(full))
        norm = os.path.normpath(joined)
        if norm.startswith(root_norm + os.sep):
            rel_targets.add(os.path.relpath(norm, root_norm))
        elif norm.startswith(root_real + os.sep):
            rel_targets.add(os.path.relpath(norm, root_real))
    return by_name, real_targets, rel_targets


def _is_candidate_in_bin(
    cand: Candidate,
    githubs_root: str,
    bin_by_name: dict[str, str],
    bin_reals: set[str],
    bin_rels: set[str],
) -> bool:
    if cand.kind == "pyproject":
        script_name = cand.key.split(":", 1)[1]
        if script_name not in bin_by_name:
            return False
        target = bin_by_name[script_name]
        repo_abs = os.path.normpath(os.path.join(githubs_root, cand.repo_rel))
        repo_real = os.path.realpath(repo_abs)
        target_real = os.path.realpath(target) if os.path.exists(target) else os.path.normpath(target)
        return (
            target.startswith(repo_abs + os.sep)
            or target_real.startswith(repo_real + os.sep)
        )

    if cand.kind == "repo":
        if cand.key in bin_rels:
            return True
        if cand.abs_path and os.path.exists(cand.abs_path):
            return os.path.realpath(cand.abs_path) in bin_reals
        return False

    if cand.kind == "oss":
        if cand.key in bin_by_name:
            return True
        if cand.abs_path and os.path.exists(cand.abs_path):
            return os.path.realpath(cand.abs_path) in bin_reals
        return False

    return False


def parse_bin_readme_commands(readme_path: str) -> set[str] | None:
    """Extract documented command names from bin/README.md sections 2 (table) and 3 (backtick list)."""
    if not os.path.isfile(readme_path):
        return None
    commands: set[str] = set()
    section = 0
    with open(readme_path, encoding="utf-8") as fh:
        for raw in fh:
            stripped = raw.strip()
            if stripped.startswith("## 2."):
                section = 2
                continue
            if stripped.startswith("## 3."):
                section = 3
                continue
            if stripped.startswith("## "):
                section = 0
                continue

            if section == 2:
                m = _TABLE_CMD_RE.match(stripped)
                if m:
                    commands.add(m.group(1))
            elif section == 3 and stripped.startswith("`") and ", `" in stripped:
                commands.update(_BACKTICK_RE.findall(stripped))
    return commands


def audit_workspace_bins(
    githubs_root: str,
    repo_rels: list[str],
    ignore_file: str,
    *,
    system_bin_dirs: tuple[str, ...] = SYSTEM_BIN_DIRS,
) -> tuple[list[Candidate], list[AuditFinding], int, int]:
    """Run full reverse bin audit and return (candidates, findings, registered_count, ignored_count)."""
    candidates = discover_candidates(githubs_root, repo_rels)
    ignores = load_tools_ignore(ignore_file)
    bin_by_name, bin_reals, bin_rels = collect_bin_links(githubs_root)

    findings: list[AuditFinding] = []
    registered_count = 0
    ignored_count = 0
    seen_candidate_keys: set[tuple[str, str]] = set()
    registered_keys: set[tuple[str, str]] = set()

    for cand in candidates:
        ckey = (cand.kind, cand.key)
        seen_candidate_keys.add(ckey)
        if _is_candidate_in_bin(cand, githubs_root, bin_by_name, bin_reals, bin_rels):
            registered_count += 1
            registered_keys.add(ckey)
            continue
        if ckey in ignores:
            ignored_count += 1
            continue
        findings.append(
            AuditFinding(
                code="UNREGISTERED",
                kind=cand.kind,
                key=cand.key,
                detail=(
                    f"~/githubs/bin 에 미등록 ({cand.display_source}) — "
                    "bin/ 에 링크하거나 workspace/tools-ignore.tsv 에 제외 사유를 적으세요"
                ),
            )
        )

    for (ikind, ikey), reason in sorted(ignores.items()):
        if (ikind, ikey) in registered_keys:
            findings.append(
                AuditFinding(
                    code="STALE_IGNORE",
                    kind=ikind,
                    key=ikey,
                    detail=f"이미 ~/githubs/bin 에 등록된 항목이 tools-ignore.tsv 에 남아 있음 ({reason})",
                )
            )
        elif (ikind, ikey) not in seen_candidate_keys:
            findings.append(
                AuditFinding(
                    code="STALE_IGNORE",
                    kind=ikind,
                    key=ikey,
                    detail=f"원본 후보가 더 이상 존재하지 않음 — tools-ignore.tsv 에서 제거하세요 ({reason})",
                )
            )

    readme_path = os.path.join(githubs_root, "bin", "README.md")
    readme_cmds = parse_bin_readme_commands(readme_path)
    if readme_cmds is not None:
        actual_cmds = set(bin_by_name)
        for missing in sorted(actual_cmds - readme_cmds):
            findings.append(
                AuditFinding(
                    code="README_MISSING",
                    kind="readme",
                    key=missing,
                    detail="~/githubs/bin 에 링크가 있으나 bin/README.md 목록에 빠져 있음",
                )
            )
        for extra in sorted(readme_cmds - actual_cmds):
            findings.append(
                AuditFinding(
                    code="README_EXTRA",
                    kind="readme",
                    key=extra,
                    detail="bin/README.md 에 적혀 있으나 ~/githubs/bin 에 실제 심볼릭 링크가 없음",
                )
            )

    # Guard against self-made (non-@oss) bin commands shadowing OS base commands (/bin, /usr/bin).
    for cmd_name, target in sorted(bin_by_name.items()):
        if _OSS_SEGMENT in target:
            continue
        for sys_dir in system_bin_dirs:
            sys_path = os.path.join(sys_dir, cmd_name)
            if os.path.exists(sys_path):
                findings.append(
                    AuditFinding(
                        code="SYSTEM_SHADOW",
                        kind="system",
                        key=cmd_name,
                        detail=f"자체 명령 {cmd_name} 이(가) OS 기본 명령({sys_path})과 전역 PATH 에서 충돌함",
                    )
                )
                break

    return candidates, findings, registered_count, ignored_count

# ---
# title: detector
# description: workspace/repos.tsv 기반으로 전 저장소의 런타임 선언·상속·신뢰도별 실사용 탐지·실행 검증을 수행하는 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 단순 파일 확장자 탐지만으로는 templates/ 예시 파일이나 Vim 연습 파일이 실사용 런타임으로 오탐되어
#   잘못된 .tool-versions 패치를 유발할 수 있다. 매니페스트·소스·픽스처 3단 신뢰도와 # @runtime-ignore 가 필요하다.
# [동작] 입력: workspace/repos.tsv · 전역/로컬 .tool-versions · 선택적 asdf/실행 검증 플래그 → 처리: git ls-files 기반
#   신뢰도 분류(manifest/source/fixture), asdf 상위 디렉터리 상속 해석, 불일치·실행 검증 진단 → 출력: RepoRuntimeReport 목록
# [확인] tests/test_runtime.py 의 실제 git init·fixture 제외·@runtime-ignore·--verify-exec 테스트 및 실측으로 검증한다.
# [한계] 정적 파일명 기반 탐지라 확장자 없는 셸 스크립트 내부 python3 호출이나 untracked 신규 파일은 잡지 못한다.
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

from .models import DetectedSignal, EffectiveRuntime, Finding, RepoRuntimeReport
from .resolver import verify_repo_execution
from .tool_versions import ToolVersionsDoc, parse_tool_versions_file

DEFAULT_RUNTIMES: tuple[str, ...] = (
    "nodejs",
    "pnpm",
    "java",
    "gradle",
    "python",
    "uv",
    "rust",
    "golang",
)

_SKIP_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__", ".opensource", "target", "build"})
_FIXTURE_DIRS = frozenset({"templates", "fixtures", "testdata"})

_EXACT_NAMES: dict[str, tuple[str, ...]] = {
    "pyproject.toml": ("python",),
    "requirements.txt": ("python",),
    "setup.py": ("python",),
    "setup.cfg": ("python",),
    "Pipfile": ("python",),
    "uv.lock": ("uv", "python"),
    "package.json": ("nodejs",),
    "tsconfig.json": ("nodejs",),
    "pnpm-lock.yaml": ("pnpm", "nodejs"),
    "pnpm-workspace.yaml": ("pnpm", "nodejs"),
    "pom.xml": ("java",),
    "build.gradle": ("java", "gradle"),
    "build.gradle.kts": ("java", "gradle"),
    "settings.gradle": ("gradle",),
    "settings.gradle.kts": ("gradle",),
    "gradlew": ("gradle",),
    "Cargo.toml": ("rust",),
    "go.mod": ("golang",),
}

_EXT_RULES: dict[str, tuple[str, ...]] = {
    ".py": ("python",),
    ".java": ("java",),
    ".rs": ("rust",),
    ".go": ("golang",),
    ".ts": ("nodejs",),
    ".tsx": ("nodejs",),
    ".mjs": ("nodejs",),
    ".cjs": ("nodejs",),
}


@dataclass(frozen=True)
class RuntimeEnv:
    """Resolved workspace paths honoring the same env overrides as workspace.py."""

    repo_root: str
    githubs_root: str
    home: str
    manifest_dir: str
    global_tool_versions: str

    @property
    def repos_tsv(self) -> str:
        return os.path.join(self.manifest_dir, "repos.tsv")

    @classmethod
    def from_env(cls) -> RuntimeEnv:
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
        githubs_root = os.path.abspath(
            os.environ.get("WORKSPACE_ROOT") or os.path.join(repo_root, "..", "..")
        )
        home = os.path.abspath(os.environ.get("HOME") or os.path.expanduser("~"))
        manifest_dir = os.path.abspath(
            os.environ.get("WORKSPACE_MANIFEST_DIR") or os.path.join(repo_root, "workspace")
        )
        global_tv = os.path.abspath(
            os.environ.get("TOOL_VERSIONS_FILE") or os.path.join(repo_root, ".tool-versions")
        )
        return cls(
            repo_root=repo_root,
            githubs_root=githubs_root,
            home=home,
            manifest_dir=manifest_dir,
            global_tool_versions=global_tv,
        )


@dataclass(frozen=True)
class RepoTarget:
    """Repository entry to inspect."""

    rel_path: str
    abs_path: str
    owner: str


def is_actionable_detection(
    signal: DetectedSignal | None,
    runtime: str,
    ignored_runtimes: tuple[str, ...],
    *,
    manifest_only: bool = False,
) -> bool:
    """Return True if a detected runtime signal should trigger findings or patching."""
    if signal is None or runtime in ignored_runtimes:
        return False
    if signal.confidence == "fixture":
        return False
    if manifest_only:
        return signal.confidence == "manifest"
    return True


def load_repo_targets(env: RuntimeEnv) -> list[RepoTarget]:
    """Load repositories strictly from workspace/repos.tsv (single SSOT)."""
    targets: list[RepoTarget] = []
    seen_real: set[str] = set()

    if os.path.isfile(env.repos_tsv):
        with open(env.repos_tsv, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    continue
                rel = parts[0]
                owner = parts[2] if len(parts) >= 3 else "unknown"
                abs_path = os.path.join(env.githubs_root, rel)
                real = os.path.realpath(abs_path) if os.path.exists(abs_path) else os.path.normpath(abs_path)
                if real not in seen_real:
                    seen_real.add(real)
                    targets.append(RepoTarget(rel_path=rel, abs_path=abs_path, owner=owner))

    return targets


def _list_repo_files(repo_path: str) -> list[str]:
    """Return tracked files via git ls-files, falling back to a bounded walk if not a git repo."""
    if os.path.exists(os.path.join(repo_path, ".git")):
        proc = subprocess.run(
            ["git", "-C", repo_path, "ls-files"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return [line for line in proc.stdout.splitlines() if line and not line.endswith(".bak")]

    found: list[str] = []
    for cur_root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.endswith(".bak")]
        rel_root = os.path.relpath(cur_root, repo_path)
        for fname in files:
            if fname.endswith(".bak"):
                continue
            rel = fname if rel_root == "." else os.path.join(rel_root, fname)
            found.append(rel)
    return found


def detect_runtimes(repo_path: str, max_samples: int = 3) -> dict[str, DetectedSignal]:
    """Detect runtimes with confidence tier: manifest > source > fixture."""
    manifest_hits: dict[str, list[str]] = {}
    source_hits: dict[str, list[str]] = {}
    fixture_hits: dict[str, list[str]] = {}

    for rel in _list_repo_files(repo_path):
        if rel.endswith(".bak"):
            continue
        parts = rel.split("/")
        dir_parts = parts[:-1]
        if any(part in _SKIP_DIRS for part in dir_parts):
            continue
        in_fixture = any(part in _FIXTURE_DIRS for part in dir_parts)
        base = parts[-1]

        manifest_matched: set[str] = set()
        source_matched: set[str] = set()
        if base in _EXACT_NAMES:
            manifest_matched.update(_EXACT_NAMES[base])
        elif base.startswith("requirements-") and base.endswith(".txt"):
            manifest_matched.add("python")
        else:
            _, ext = os.path.splitext(base)
            if ext in _EXT_RULES:
                source_matched.update(_EXT_RULES[ext])

        for rt in manifest_matched:
            if in_fixture:
                fixture_hits.setdefault(rt, []).append(rel)
            else:
                manifest_hits.setdefault(rt, []).append(rel)

        for rt in source_matched:
            if in_fixture:
                fixture_hits.setdefault(rt, []).append(rel)
            else:
                source_hits.setdefault(rt, []).append(rel)

    all_runtimes = sorted(set(manifest_hits) | set(source_hits) | set(fixture_hits))
    signals: dict[str, DetectedSignal] = {}
    for rt in all_runtimes:
        m_files = sorted(manifest_hits.get(rt, ()))
        s_files = sorted(source_hits.get(rt, ()))
        f_files = sorted(fixture_hits.get(rt, ()))
        if m_files:
            combined = m_files + s_files
            signals[rt] = DetectedSignal(
                runtime=rt,
                file_count=len(combined),
                confidence="manifest",
                samples=tuple(combined[:max_samples]),
            )
        elif s_files:
            signals[rt] = DetectedSignal(
                runtime=rt,
                file_count=len(s_files),
                confidence="source",
                samples=tuple(s_files[:max_samples]),
            )
        else:
            signals[rt] = DetectedSignal(
                runtime=rt,
                file_count=len(f_files),
                confidence="fixture",
                samples=tuple(f_files[:max_samples]),
            )
    return signals


def _format_source_label(path: str, env: RuntimeEnv) -> str:
    real = os.path.realpath(path)
    global_real = os.path.realpath(env.global_tool_versions)
    if real == global_real:
        return "global SSOT"
    if path.startswith(env.githubs_root + os.sep):
        return os.path.relpath(path, env.githubs_root)
    if path.startswith(env.home + os.sep):
        return "~/" + os.path.relpath(path, env.home)
    return path


def resolve_effective_runtimes(
    repo_path: str,
    env: RuntimeEnv,
    global_doc: ToolVersionsDoc,
    runtimes: tuple[str, ...],
    doc_cache: dict[str, ToolVersionsDoc],
) -> tuple[dict[str, str], dict[str, EffectiveRuntime], tuple[str, ...]]:
    """Resolve declared, effective (local -> ancestor -> global), and ignored runtimes."""
    local_tv_path = os.path.join(repo_path, ".tool-versions")
    declared: dict[str, str] = {}
    ignored_runtimes: tuple[str, ...] = ()
    if os.path.isfile(local_tv_path):
        if local_tv_path not in doc_cache:
            doc_cache[local_tv_path] = parse_tool_versions_file(local_tv_path)
        local_doc = doc_cache[local_tv_path]
        declared = {k: v.version for k, v in local_doc.runtimes.items()}
        ignored_runtimes = local_doc.ignored_runtimes

    ancestors: list[str] = []
    cur = os.path.abspath(repo_path)
    home_real = os.path.realpath(env.home)
    global_real = os.path.realpath(env.global_tool_versions)
    visited: set[str] = set()
    while True:
        parent = os.path.dirname(cur)
        if parent == cur or parent in visited:
            break
        visited.add(parent)
        candidate = os.path.join(parent, ".tool-versions")
        if os.path.isfile(candidate) and os.path.realpath(candidate) != global_real:
            ancestors.append(candidate)
        if os.path.realpath(parent) == home_real:
            break
        cur = parent

    effective: dict[str, EffectiveRuntime] = {}
    for rt in runtimes:
        if rt in declared:
            effective[rt] = EffectiveRuntime(
                name=rt,
                version=declared[rt],
                source=_format_source_label(local_tv_path, env),
                scope="local",
            )
            continue

        inherited_hit: EffectiveRuntime | None = None
        for anc_path in ancestors:
            if anc_path not in doc_cache:
                doc_cache[anc_path] = parse_tool_versions_file(anc_path)
            anc_doc = doc_cache[anc_path]
            if rt in anc_doc.runtimes:
                inherited_hit = EffectiveRuntime(
                    name=rt,
                    version=anc_doc.runtimes[rt].version,
                    source=_format_source_label(anc_path, env),
                    scope="inherited",
                )
                break
        if inherited_hit is not None:
            effective[rt] = inherited_hit
            continue

        if rt in global_doc.runtimes:
            effective[rt] = EffectiveRuntime(
                name=rt,
                version=global_doc.runtimes[rt].version,
                source="global SSOT",
                scope="global",
            )
        else:
            effective[rt] = EffectiveRuntime(
                name=rt,
                version="-",
                source="-",
                scope="unset",
            )

    return declared, effective, ignored_runtimes


def inspect_workspace(
    env: RuntimeEnv,
    *,
    runtime_filter: str | None = None,
    installed_map: dict[str, tuple[str, ...]] | None = None,
    allow_inherited: bool = False,
    manifest_only: bool = False,
    verify_exec: bool = False,
) -> tuple[ToolVersionsDoc, list[RepoRuntimeReport]]:
    """Scan all workspace repositories and build runtime reports + diagnostic findings."""
    global_doc = (
        parse_tool_versions_file(env.global_tool_versions)
        if os.path.isfile(env.global_tool_versions)
        else ToolVersionsDoc(path=env.global_tool_versions, raw_text="", runtimes={}, oss_lines=())
    )
    runtimes = tuple(global_doc.runtimes.keys()) or DEFAULT_RUNTIMES
    if runtime_filter:
        runtimes = (runtime_filter,)

    targets = load_repo_targets(env)
    doc_cache: dict[str, ToolVersionsDoc] = {}
    reports: list[RepoRuntimeReport] = []

    for target in targets:
        if not os.path.isdir(target.abs_path):
            reports.append(
                RepoRuntimeReport(
                    rel_path=target.rel_path,
                    abs_path=target.abs_path,
                    owner=target.owner,
                    exists=False,
                    local_tool_versions=None,
                    findings=(
                        Finding(
                            severity="error",
                            code="MISSING_REPO",
                            runtime="*",
                            message=f"저장소 디렉터리가 없습니다: {target.abs_path}",
                        ),
                    ),
                )
            )
            continue

        declared, effective, ignored_runtimes = resolve_effective_runtimes(
            target.abs_path, env, global_doc, runtimes, doc_cache
        )
        all_detected = detect_runtimes(target.abs_path)
        detected = (
            {k: v for k, v in all_detected.items() if k in runtimes}
            if runtime_filter
            else all_detected
        )

        local_tv = os.path.join(target.abs_path, ".tool-versions")
        findings: list[Finding] = []
        for rt in runtimes:
            global_ver = global_doc.runtimes[rt].version if rt in global_doc.runtimes else None
            eff = effective[rt]

            if rt in declared and global_ver and declared[rt] != global_ver:
                findings.append(
                    Finding(
                        severity="error",
                        code="VERSION_DRIFT",
                        runtime=rt,
                        message=f"{rt} 로컬 핀({declared[rt]}) != 전역 SSOT({global_ver})",
                    )
                )

            sig = detected.get(rt)
            if is_actionable_detection(sig, rt, ignored_runtimes, manifest_only=manifest_only) and rt not in declared:
                if allow_inherited and eff.scope == "inherited" and (not global_ver or eff.version == global_ver):
                    pass
                else:
                    findings.append(
                        Finding(
                            severity="warn",
                            code="MISSING_PIN",
                            runtime=rt,
                            message=(
                                f"{rt} [{sig.confidence}] 파일 {sig.file_count}개 감지됨 — "
                                f"로컬 .tool-versions 핀 없음 (현재 {eff.scope}: {eff.version} via {eff.source})"
                            ),
                        )
                    )

            if (
                installed_map is not None
                and rt in installed_map
                and eff.version not in ("-", "lts")
                and eff.version not in installed_map[rt]
            ):
                findings.append(
                    Finding(
                        severity="error",
                        code="NOT_INSTALLED",
                        runtime=rt,
                        message=f"{rt} {eff.version} 이(가) asdf 에 설치되어 있지 않습니다",
                    )
                )

        if verify_exec:
            exec_findings = verify_repo_execution(
                target.abs_path,
                effective,
                declared,
                detected,
                runtimes,
                ignored_runtimes=ignored_runtimes,
            )
            existing_keys = {(f.code, f.runtime) for f in findings}
            for ef in exec_findings:
                if (ef.code, ef.runtime) not in existing_keys:
                    findings.append(ef)
                    existing_keys.add((ef.code, ef.runtime))

        reports.append(
            RepoRuntimeReport(
                rel_path=target.rel_path,
                abs_path=target.abs_path,
                owner=target.owner,
                exists=True,
                local_tool_versions=local_tv if os.path.isfile(local_tv) else None,
                declared=declared,
                effective=effective,
                detected=detected,
                ignored_runtimes=ignored_runtimes,
                findings=tuple(findings),
            )
        )

    return global_doc, reports

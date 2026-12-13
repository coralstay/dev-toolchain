# ---
# title: _advanced_quality_fitness_suite
# description: test_advanced_quality 의 동시성·TOCTOU(CON-01..06) 및 아키텍처 피트니스(FF-01..07) 스위트
# authors: [coralstay, antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] test_advanced_quality.py 의 FF-06 임포트 한도(<=15)와 FF-03 중첩 한도(<=3)를 준수하면서도
#   기존 클래스/메서드 이름 계약을 100% 보존하기 위해 동시성 및 아키텍처 피트니스 스위트를 분리한다.
#   참고: Building Evolutionary Architectures(Neal Ford 외, FF-01..07), DDIA Ch.7(Martin Kleppmann).
# [동작] 입력: 격리 임시 저장소·scripts/ 전체 AST → 실행: 병렬 쓰기/락/심링크 경합 및 Tarjan SCC·복잡도·팬아웃 검사 →
#   단언: Lost Update 0건, ENOENT 0건, 순환 import 0건, 모든 피트니스 규칙 위반 0건
# [확인] tests/test_advanced_quality.py 및 arch-fitness.py 통과로 검증한다.
# [한계] 언더스코어 접두사 모듈이므로 test_advanced_quality.py 의 재노출을 통해 unittest/pytest 로 실행된다.
"""Concurrency/TOCTOU and Neal Ford architectural fitness test suites."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from runtime.tool_versions import parse_tool_versions_text
from toolchain.core.ownership import load_repo_rows

import workspace
from tests._advanced_quality_helpers import (
    LIB_SH,
    OSS_SYNC_SH,
    REPO_ROOT,
    SCRIPTS_DIR,
    _clean_git_env,
    _git_run,
    _make_exec,
    _make_workspace_context,
)


class TestConcurrencyAndToctou(unittest.TestCase):
    """Multi-process concurrency & TOCTOU tests (CON-01, CON-02, CON-03, CON-04, CON-06)."""

    def test_con01_parallel_runtime_patch_zero_lost_updates(self) -> None:
        """4 concurrent subprocesses patching 4 runtimes on the SAME .tool-versions -> 0 Lost Updates!"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "dev-tools" / "dev-toolchain" / "workspace"
            manifest.mkdir(parents=True)
            (root / "dev-tools" / "dev-toolchain" / ".tool-versions").write_text(
                "python 3.14.11\nnodejs 24.14.1\nuv 0.11.3\nrust 1.94.1\n",
                encoding="utf-8",
            )
            repo = root / "shared-app"
            repo.mkdir()
            (repo / "pyproject.toml").write_text("[project]\nname='s'\n", encoding="utf-8")
            (repo / "package.json").write_text('{"name":"s"}\n', encoding="utf-8")
            (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            (repo / "Cargo.toml").write_text("[package]\nname='s'\n", encoding="utf-8")
            tv = repo / ".tool-versions"
            tv.write_text("# header\n# @oss python ruff 0.16.5\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("shared-app\tgit@example:s.git\tantigravity\n", encoding="utf-8")

            env = {
                **os.environ,
                "PYTHONPATH": str(SCRIPTS_DIR),
                "WORKSPACE_ROOT": str(root),
                "WORKSPACE_MANIFEST_DIR": str(manifest),
            }
            targets = [("python", "3.14.11"), ("nodejs", "24.14.1"), ("uv", "0.11.3"), ("rust", "1.94.1")]
            workers = [
                subprocess.Popen(
                    [
                        sys.executable, "-B", "-m", "runtime", "patch", rt, ver,
                        "--actor", "antigravity", "--apply", "--skip-asdf-check",
                    ],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for rt, ver in targets
            ]
            for worker in workers:
                out, err = worker.communicate(timeout=20)
                self.assertEqual(worker.returncode, 0, f"worker failed: {out}\n{err}")

            final_doc = parse_tool_versions_text(tv.read_text(encoding="utf-8"))
            for rt, ver in targets:
                self.assertIn(rt, final_doc.runtimes, f"Lost Update detected for {rt}!")
                self.assertEqual(final_doc.runtimes[rt].version, ver)
            self.assertEqual(final_doc.oss_lines, ("# @oss python ruff 0.16.5",))

    def test_con02_parallel_workspace_capture_no_corruption_or_tmp_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root, home, manifest = base / "githubs", base / "home", base / "manifest"
            for directory in (root, home, manifest):
                directory.mkdir()
            repo = root / "dev-tools" / "demo"
            repo.mkdir(parents=True)
            _git_run(repo, "init", "-b", "main")
            _git_run(repo, "remote", "add", "origin", "git@github.com:coralstay/demo.git")

            env = {
                **os.environ,
                "HOME": str(home),
                "WORKSPACE_ROOT": str(root),
                "WORKSPACE_MANIFEST_DIR": str(manifest),
            }
            workers = [
                subprocess.Popen(
                    [sys.executable, "-B", str(SCRIPTS_DIR / "workspace.py"), "capture"],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for _ in range(4)
            ]
            for worker in workers:
                _out, err = worker.communicate(timeout=20)
                self.assertEqual(worker.returncode, 0, err)

            self.assertEqual([p.name for p in manifest.iterdir() if ".tmp" in p.name], [])
            rows = load_repo_rows(str(manifest / "repos.tsv"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "dev-tools/demo")

    def test_con03_stale_lock_race_single_holder_mutual_exclusion(self) -> None:
        """8 concurrent shells racing on a stale LT_LOCK_DIR must yield max_concurrent == 1 (EC-03)."""
        with tempfile.TemporaryDirectory() as td:
            lock_dir = Path(td) / "shared.lock"
            lock_dir.mkdir()
            (lock_dir / "pid").write_text("999999999\n", encoding="utf-8")
            events_log = Path(td) / "events.log"
            worker_script = (
                f'export LT_LOCK_DIR="{lock_dir}"; . "{LIB_SH}"; '
                'if acquire_lock 2>/dev/null; then '
                f'  printf "ENTER $$\\n" >> "{events_log}"; '
                '  sleep 0.15; '
                f'  printf "EXIT $$\\n" >> "{events_log}"; '
                '  release_lock; '
                'fi'
            )
            workers = [
                subprocess.Popen(["/bin/sh", "-c", worker_script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                for _ in range(8)
            ]
            for worker in workers:
                worker.communicate(timeout=15)

            lines = events_log.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(lines), 2, "At least one process must reclaim the stale lock")
            active = 0
            max_active = 0
            for entry in lines:
                if entry.startswith("ENTER "):
                    active += 1
                    max_active = max(max_active, active)
                elif entry.startswith("EXIT "):
                    active -= 1
            self.assertEqual(max_active, 1, f"Mutual exclusion violated: events={lines}")
            self.assertFalse(lock_dir.exists())

    def test_con04_atomic_symlink_force_swap_zero_enoent(self) -> None:
        """Reader looping os.stat during 40x workspace link --force swaps must observe 0 ENOENT (EC-06)."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root, home, manifest = base / "githubs", base / "home", base / "manifest"
            (root / "bin").mkdir(parents=True)
            home.mkdir()
            manifest.mkdir()
            target_a = _make_exec(root / "dev-tools" / "a.sh")
            _make_exec(root / "dev-tools" / "b.sh")
            link_path = root / "bin" / "swapped"
            os.symlink(str(target_a), link_path)

            enoent_errors: list[BaseException] = []
            stop = threading.Event()

            def reader() -> None:
                while not stop.is_set():
                    try:
                        os.stat(link_path)
                    except OSError as exc:
                        enoent_errors.append(exc)

            thread = threading.Thread(target=reader, daemon=True)
            thread.start()
            try:
                context = _make_workspace_context(root, home, manifest)
                for step in range(40):
                    rel = "../dev-tools/b.sh" if step % 2 == 0 else "../dev-tools/a.sh"
                    (manifest / "links.tsv").write_text(f"githubs\tbin/swapped\t{rel}\n", encoding="utf-8")
                    self.assertEqual(workspace.cmd_link(context, dry_run=False, force=True), 0)
            finally:
                stop.set()
                thread.join(timeout=5)
            self.assertEqual(enoent_errors, [], f"Non-atomic symlink swap observed ENOENT: {enoent_errors}")

    def test_con06_concurrent_oss_sync_serialized_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src"
            src.mkdir()
            (src / "file.txt").write_text("hello\n", encoding="utf-8")
            _git_run(src, "init", "-b", "main")
            _git_run(src, "add", "-A")
            _git_run(src, "commit", "--no-gpg-sign", "-m", "init")
            _git_run(src, "tag", "v1.0.0")
            bare = root / "bare.git"
            _git_run(root, "clone", "--bare", str(src), str(bare))

            tv = root / ".tool-versions"
            tv.write_text(f"# @oss python syncdemo v1.0.0 {bare}\n", encoding="utf-8")
            env = _clean_git_env({"WORKSPACE_ROOT": str(root), "TOOL_VERSIONS_FILE": str(tv)})
            workers = [
                subprocess.Popen(
                    ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for _ in range(2)
            ]
            for worker in workers:
                out, err = worker.communicate(timeout=30)
                self.assertEqual(worker.returncode, 0, f"oss_sync failed: {out}\n{err}")

            base_dir = root / "opensource" / "in-use" / "syncdemo"
            self.assertTrue((base_dir / "bundles" / "v1.0.0.bundle").is_file())
            self.assertTrue((base_dir / "current").is_symlink())
            self.assertFalse((root / "opensource" / ".sync.lock").exists())


def _compute_nesting_depth(node: ast.AST, depth: int = 0) -> int:
    """Compute real nesting depth flattening elif chains."""
    max_depth = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)):
            child_max = _compute_nesting_depth(child, depth + 1)
            if isinstance(child, ast.If) and len(child.orelse) == 1 and isinstance(child.orelse[0], ast.If):
                body_max = max([depth + 1] + [_compute_nesting_depth(stmt, depth + 1) for stmt in child.body])
                elif_max = _compute_nesting_depth(child.orelse[0], depth)
                child_max = max(body_max, elif_max)
            max_depth = max(max_depth, child_max)
        else:
            max_depth = max(max_depth, _compute_nesting_depth(child, depth))
    return max_depth


def _tarjan_scc(graph: dict[str, set[str]]) -> list[list[str]]:  # ---- 1
    index_counter = [0]
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        indices[node] = index_counter[0]
        lowlink[node] = index_counter[0]
        index_counter[0] += 1
        stack.append(node)
        on_stack.add(node)
        for neighbor in graph.get(node, ()):
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbor])
        if lowlink[node] == indices[node]:
            component: list[str] = []
            while True:
                popped = stack.pop()
                on_stack.remove(popped)
                component.append(popped)
                if popped == node:
                    break
            sccs.append(component)

    for vertex in sorted(graph):
        if vertex not in indices:
            strongconnect(vertex)
    return sccs


def _compute_mccabe_complexity(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    complexity = 1
    stack: list[ast.AST] = list(func_node.body)
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(current, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)):
            complexity += 1
        elif isinstance(current, ast.BoolOp):
            complexity += max(0, len(current.values) - 1)
        elif isinstance(current, ast.comprehension):
            complexity += 1 + len(current.ifs)
        stack.extend(ast.iter_child_nodes(current))
    return complexity


_FORBIDDEN_ABBREV_NAMES = frozenset(
    {
        "res", "tmp", "fn", "fp", "dp", "st", "ev", "rec", "hdr", "sz",
        "val", "cfg", "ctx", "ws", "rc", "idx", "cnt", "buf", "pos", "off",
        "kdir", "sdir", "tok", "dlen", "elen", "excl", "chk", "pgroup", "cmd", "proc",
    }
)


def _check_function_fitness(rel: Path, node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    violations: list[str] = []
    length = (node.end_lineno or node.lineno) - node.lineno + 1
    params = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
    if params and params[0] in ("self", "cls"):
        params = params[1:]
    depth = _compute_nesting_depth(node)
    complexity = _compute_mccabe_complexity(node)
    if length > 65:
        violations.append(f"FF-01 length={length}>65: {rel}:{node.lineno} {node.name}")
    if len(params) > 7:
        violations.append(f"FF-02 params={len(params)}>7: {rel}:{node.lineno} {node.name}")
    if depth > 3:
        violations.append(f"FF-03 nesting={depth}>3: {rel}:{node.lineno} {node.name}")
    if complexity > 12:
        violations.append(f"FF-03 cc={complexity}>12: {rel}:{node.lineno} {node.name}")
    is_dunder = node.name.startswith("__") and node.name.endswith("__")
    func_tokens = [tok.lower() for tok in node.name.strip("_").split("_") if tok]
    if not is_dunder and any(tok in _FORBIDDEN_ABBREV_NAMES for tok in func_tokens):
        violations.append(f"FF-05 func={node.name!r}: {rel}:{node.lineno}")
    for param in params:
        stripped = param.strip("_")
        param_tokens = [tok.lower() for tok in stripped.split("_") if tok]
        if any(tok in _FORBIDDEN_ABBREV_NAMES for tok in param_tokens) or (len(stripped) == 1 and stripped.isalpha()):
            violations.append(f"FF-05 param={param!r}: {rel}:{node.lineno} {node.name}")
    return violations


def _collect_internal_edges(
    mod_name: str, py_file: Path, module_map: dict[str, Path]
) -> set[str]:
    edges: set[str] = set()
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    pkg = mod_name if py_file.name == "__init__.py" else mod_name.rsplit(".", 1)[0] if "." in mod_name else ""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            edges.update(alias.name for alias in node.names if alias.name in module_map)
        elif isinstance(node, ast.ImportFrom):
            target = _resolve_import_from_target(pkg, node)
            if target in module_map and target != mod_name:
                edges.add(target)
    return edges


def _resolve_import_from_target(pkg: str, node: ast.ImportFrom) -> str:
    if node.level <= 0:
        return node.module or ""
    base_parts = pkg.split(".") if pkg else []
    up = node.level - 1
    prefix = base_parts[: len(base_parts) - up] if up else base_parts
    return ".".join([*prefix, node.module]) if node.module else ".".join(prefix)


def _check_file_coupling(py_file: Path, internal_roots: set[str]) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    rel = py_file.relative_to(REPO_ROOT)
    internal_targets: set[str] = set()
    total_imports = 0
    for node in tree.body:
        if isinstance(node, ast.Import):
            total_imports += len(node.names)
            internal_targets.update(a.name for a in node.names if a.name.split(".")[0] in internal_roots)
        elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
            total_imports += 1
            if node.level > 0:
                internal_targets.add(f".{node.level}:{node.module or ''}")
            elif node.module and node.module.split(".")[0] in internal_roots:
                internal_targets.add(node.module)
    violations: list[str] = []
    if len(internal_targets) > 12:
        violations.append(f"FF-06 Ce={len(internal_targets)}>12: {rel}")
    if total_imports > 15:
        violations.append(f"FF-06 imports={total_imports}>15: {rel}")
    return violations


class TestArchitectureFitnessFunctions(unittest.TestCase):
    """Automated Neal Ford Architectural Fitness Functions (FF-01..FF-07)."""

    @staticmethod
    def _all_script_py_files() -> list[Path]:
        return sorted(SCRIPTS_DIR.rglob("*.py"))

    def test_ff01_ff02_ff03_function_size_params_nesting_and_mccabe_limits(self) -> None:
        violations: list[str] = []
        for py_file in self._all_script_py_files():
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            rel = py_file.relative_to(REPO_ROOT)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    violations.extend(_check_function_fitness(rel, node))
        self.assertEqual(violations, [], "Fitness violations:\n" + "\n".join(violations))

    def test_ff04_zero_runtime_circular_imports_tarjan_scc(self) -> None:
        module_map: dict[str, Path] = {}
        for py_file in self._all_script_py_files():
            rel = py_file.relative_to(SCRIPTS_DIR).with_suffix("")
            parts = list(rel.parts)
            mod_name = ".".join(parts[:-1]) if parts[-1] == "__init__" else ".".join(parts)
            module_map[mod_name] = py_file

        graph = {
            mod_name: _collect_internal_edges(mod_name, py_file, module_map)
            for mod_name, py_file in module_map.items()
        }
        cycles = [scc for scc in _tarjan_scc(graph) if len(scc) > 1]
        self.assertEqual(cycles, [], f"Circular imports detected: {cycles}")

    def test_ff05_pure_domain_modules_zero_subprocess_or_io(self) -> None:
        forbidden = {"subprocess", "shutil", "tempfile"}
        pure_modules = [
            SCRIPTS_DIR / "runtime" / "version_spec.py",
            SCRIPTS_DIR / "runtime" / "compliance_checker.py",
            SCRIPTS_DIR / "runtime" / "errors.py",
            SCRIPTS_DIR / "runtime" / "models.py",
            SCRIPTS_DIR / "toolchain" / "core" / "errors.py",
            SCRIPTS_DIR / "toolchain" / "core" / "paths.py",
        ]
        for mod_path in pure_modules:
            tree = ast.parse(mod_path.read_text(encoding="utf-8"))
            imported: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(a.name.split(".")[0] for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
            self.assertEqual(imported & forbidden, set(), f"Impure import in {mod_path}: {imported & forbidden}")

    def test_ff06_shared_kernel_and_module_fan_out_limits(self) -> None:
        forbidden_prefixes = ("toolchain.workspace", "toolchain.audit", "runtime", "workspace", "tools_audit")
        for py_file in (SCRIPTS_DIR / "toolchain" / "core").glob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    bad = [a.name for a in node.names if a.name.startswith(forbidden_prefixes)]
                    self.assertEqual(bad, [], f"Core reverse import: {bad}")
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    self.assertFalse(node.module.startswith(forbidden_prefixes), f"Core reverse import: {node.module}")

        internal_roots = {"runtime", "toolchain", "workspace", "tools_audit"}
        coupling_violations: list[str] = []
        for py_file in self._all_script_py_files():
            coupling_violations.extend(_check_file_coupling(py_file, internal_roots))
        self.assertEqual(coupling_violations, [], "FF-06 coupling violations:\n" + "\n".join(coupling_violations))

    def test_ff07_python39_stdlib_compatibility_guard(self) -> None:
        py310_plus_modules = {"tomllib", "zoneinfo"}
        for py_file in self._all_script_py_files():
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    bad = [a.name for a in node.names if a.name.split(".")[0] in py310_plus_modules]
                    self.assertEqual(bad, [], f"Unguarded 3.11+ import in {py_file}: {bad}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(
                        node.module.split(".")[0], py310_plus_modules, f"Unguarded 3.11+ import in {py_file}"
                    )


# ======== 노트 ========
# 1 Tarjan 강연결요소(SCC) 알고리즘으로 scripts/ 내 모든 Python 모듈의 순환 임포트 0건을 정적 검증한다.
#   참고: Tarjan (1972) Depth-First Search and Linear Graph Algorithms, Building Evolutionary Architectures(FF-04).

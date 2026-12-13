# ---
# title: _advanced_quality_mutation_suite
# description: test_advanced_quality 의 AST 변이 살상률(>=85%) 및 보안 변이 가드 테스트 스위트
# authors: [coralstay, antigravity]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] test_advanced_quality.py 의 장대 오라클(154L/365L)과 임포트 팬아웃(>15)을 해소하기 위해
#   AST 변이 엔진과 4개 핵심 모듈 오라클을 <=65L 응집 함수로 분할한다.
#   참고: Papadakis et al. (2019), Jia & Harman (2011), Building Evolutionary Architectures(FF-01/FF-06).
# [동작] 입력: 4개 핵심 도메인 모듈 AST → 처리: TCE 중복 제거 AST 변이 실행 및 분할 오라클 단언 →
#   출력: 각 모듈 변이 살상률 >=85% 및 결정-25/P0 비-TTY 보안 불변량 통과
# [확인] tests/test_advanced_quality.py 및 arch-fitness.py 통과로 검증한다.
# [한계] 언더스코어 접두사 모듈이므로 test_advanced_quality.py 의 재노출을 통해 실행된다.
"""Pure-stdlib AST mutation kill-rate test suite for core domain modules."""

from __future__ import annotations

import ast
import copy
import dataclasses
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any, Callable

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from runtime import detector, patcher
from toolchain.audit import Candidate

from tests._advanced_quality_helpers import (
    SCRIPTS_DIR,
    UNINSTALL_SH,
    _make_exec,
    _make_runtime_env,
    _sha256_file,
)

_COMPARE_MUTATIONS: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}

_BOOL_OP_MUTATIONS: dict[type[ast.boolop], type[ast.boolop]] = {
    ast.And: ast.Or,
    ast.Or: ast.And,
}


def _is_skipped_guard(node: ast.If) -> bool:
    """Skip boilerplate sys.path / __main__ guards (AE-M01)."""
    src = ast.unparse(node.test) if hasattr(ast, "unparse") else ""
    if "__main__" in src or "sys.path" in src or "TYPE_CHECKING" in src:
        return True
    return (
        isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id in ("__name__", "_SCRIPTS_DIR")
    )


def _is_int_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool)


def _collect_skipped_node_ids(tree: ast.AST) -> set[int]:
    skipped_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and _is_skipped_guard(node):
            skipped_ids.update(id(child) for child in ast.walk(node))
        elif (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        ):
            skipped_ids.add(id(node.body[0]))
            skipped_ids.add(id(node.body[0].value))
    return skipped_ids


def _collect_mutation_sites(tree: ast.AST) -> list[tuple[int, str, Any]]:  # ---- 1
    """Collect (node_uid, kind, payload) mutation sites with AE-M01/M04/M06 guards."""
    sites: list[tuple[int, str, Any]] = []
    skipped_ids = _collect_skipped_node_ids(tree)
    for uid, node in enumerate(ast.walk(tree)):
        if id(node) in skipped_ids:
            continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            op_type = type(node.ops[0])
            if op_type in _COMPARE_MUTATIONS:
                sites.append((uid, "cmp", _COMPARE_MUTATIONS[op_type]))
        elif isinstance(node, ast.BoolOp) and type(node.op) in _BOOL_OP_MUTATIONS:
            sites.append((uid, "boolop", _BOOL_OP_MUTATIONS[type(node.op)]))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            sites.append((uid, "remove_not", None))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            sites.append((uid, "flip_bool", not node.value))
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            if _is_int_constant(node.right) or _is_int_constant(node.left):
                sites.append((uid, "arith", ast.Sub if isinstance(node.op, ast.Add) else ast.Add))
    return sites


def _apply_mutation(tree: ast.Module, target_uid: int, kind: str, payload: Any) -> ast.Module:
    mutated = copy.deepcopy(tree)
    target = list(ast.walk(mutated))[target_uid]
    if kind == "cmp" and isinstance(target, ast.Compare):
        target.ops = [payload()]
    elif kind == "boolop" and isinstance(target, ast.BoolOp):
        target.op = payload()
    elif kind == "flip_bool" and isinstance(target, ast.Constant):
        target.value = payload
    elif kind == "arith" and isinstance(target, ast.BinOp):
        target.op = payload()
    elif kind == "remove_not" and isinstance(target, ast.UnaryOp):
        replacement = target.operand

        class _SwapNot(ast.NodeTransformer):
            def visit_UnaryOp(self, node: ast.UnaryOp) -> ast.AST:
                return replacement if node is target else self.generic_visit(node)

        mutated = _SwapNot().visit(mutated)
    ast.fix_missing_locations(mutated)
    return mutated


def _code_fingerprint(code_obj: types.CodeType) -> tuple[Any, ...]:
    """Recursively fingerprint bytecode and constants across all nested function code objects."""
    nested = tuple(
        _code_fingerprint(const) if isinstance(const, types.CodeType) else (type(const).__name__, repr(const))
        for const in code_obj.co_consts
    )
    return (code_obj.co_code, nested)


def _run_oracle_on_tree(
    tree: ast.Module,
    module_path: Path,
    package_name: str,
    oracle_callback: Callable[[dict[str, Any]], None],
) -> None:
    """Compile and execute AST in an isolated sys.modules entry (eliminates AE-M03 aliasing)."""
    code = compile(tree, str(module_path), "exec")
    mod_name = f"{package_name}._mutant_{module_path.stem}"
    mod = types.ModuleType(mod_name)
    mod.__package__ = package_name
    mod.__file__ = str(module_path)
    sys.modules[mod_name] = mod
    try:
        exec(code, mod.__dict__)  # noqa: S102 - controlled in-memory AST mutation runner
        oracle_callback(mod.__dict__)
    finally:
        sys.modules.pop(mod_name, None)


def _run_module_mutation_score(
    module_path: Path,
    package_name: str,
    oracle_callback: Callable[[dict[str, Any]], None],
    *,
    excluded_lines: set[int] | None = None,
) -> tuple[int, int, list[str]]:
    """Run AST mutation testing on module_path and return (killed, total, survivors)."""
    source = module_path.read_text(encoding="utf-8")
    original_tree = ast.parse(source, filename=str(module_path))
    original_fingerprint = _code_fingerprint(compile(original_tree, str(module_path), "exec"))
    _run_oracle_on_tree(original_tree, module_path, package_name, oracle_callback)

    sites = _collect_mutation_sites(original_tree)
    orig_nodes = list(ast.walk(original_tree))
    killed, total, survivors = 0, 0, []
    seen_fingerprints: set[tuple[Any, ...]] = {original_fingerprint}

    for uid, kind, payload in sites:
        lineno = getattr(orig_nodes[uid], "lineno", 0)
        if excluded_lines and lineno in excluded_lines:
            continue
        mutated_tree = _apply_mutation(original_tree, uid, kind, payload)
        try:
            mutated_code = compile(mutated_tree, str(module_path), "exec")
        except SyntaxError:
            continue
        fingerprint = _code_fingerprint(mutated_code)
        if fingerprint in seen_fingerprints:
            continue
        seen_fingerprints.add(fingerprint)
        total += 1
        try:
            _run_oracle_on_tree(mutated_tree, module_path, package_name, oracle_callback)
            survivors.append(f"{module_path.name}:{lineno} ({kind})")
        except Exception:  # noqa: BLE001 - any assertion or runtime failure kills the mutant
            killed += 1
    return killed, total, survivors


def _oracle_tool_versions_validation_and_parse(ns: dict[str, Any]) -> None:
    parse_text, set_ver = ns["parse_tool_versions_text"], ns["set_runtime_version"]
    assert set_ver("", "python", "3.14.11") == ("python 3.14.11\n", None)
    for bad_rt, bad_ver in (
        ("", "3.14.11"), ("bad name", "3.14.11"), ("python", ""),
        ("python", "3.14.11\njava 21.0.0"), ("python", "3.14.11 # comment"), ("python", "3.14 3.12"),
    ):
        try:
            set_ver("", bad_rt, bad_ver)
            raise AssertionError(f"expected ValueError for ({bad_rt!r}, {bad_ver!r})")
        except ValueError:
            pass

    raw = (
        "\n# header\npython 3.12.13  # pinned\nonly_one_token\n"
        "# @runtime-ignore nodejs, java nodejs  # trailing note\n"
        "# @oss python ruff 0.16.5\n"
        "# @oss infra podman v6.1.4 https://example.invalid/podman\n"
        "# @oss incomplete_only_two\nuv 0.8.0\n"
    )
    doc = parse_text(raw, path="/tmp/test.tv")
    assert doc.path == "/tmp/test.tv"
    assert doc.runtimes["python"].version == "3.12.13"
    assert doc.runtimes["python"].line_no == 3
    assert doc.runtimes["uv"].line_no == 9
    assert "only_one_token" not in doc.runtimes
    assert doc.ignored_runtimes == ("nodejs", "java")
    assert len(doc.oss_lines) == 3 and len(doc.oss_entries) == 2
    assert (doc.oss_entries[0].domain, doc.oss_entries[0].name, doc.oss_entries[0].ref, doc.oss_entries[0].url) == (
        "python", "ruff", "0.16.5", ""
    )
    assert doc.oss_entries[0].raw_line == "# @oss python ruff 0.16.5"
    assert (doc.oss_entries[1].domain, doc.oss_entries[1].name, doc.oss_entries[1].ref, doc.oss_entries[1].url) == (
        "infra", "podman", "v6.1.4", "https://example.invalid/podman"
    )
    assert doc.oss_entries[1].raw_line == "# @oss infra podman v6.1.4 https://example.invalid/podman"
    try:
        doc.path = "/mutated"
        raise AssertionError("ToolVersionsDoc must be frozen")
    except dataclasses.FrozenInstanceError:
        pass


def _oracle_tool_versions_updates_and_io(ns: dict[str, Any]) -> None:
    set_ver, build_diff = ns["set_runtime_version"], ns["build_unified_diff"]
    parse_file, write_text, io_err = ns["parse_tool_versions_file"], ns["atomic_write_text"], ns["ToolVersionsIOError"]
    verify_conf = ns["verify_tool_versions_confinement"]

    dup_raw = "# top\r\n# python 3.0.0\r\n  python\t3.11.0 # old\r\nnodejs 22.0.0\r\npython 3.12.13\r\n"
    updated_dup, old_dup = set_ver(dup_raw, "python", "3.14.11")
    assert old_dup == "3.12.13"
    assert updated_dup == "# top\r\n# python 3.0.0\r\n  python\t3.14.11 # old\r\nnodejs 22.0.0\r\n"
    assert set_ver("python 3.12.13", "python", "3.14.11") == ("python 3.14.11\n", "3.12.13")
    assert set_ver("# c\npython 3.14.11", "uv", "0.9.0") == ("# c\npython 3.14.11\nuv 0.9.0\n", None)
    only_dir = "# header\n\n# @oss python ruff 0.16.5\n# @runtime-ignore java\n"
    assert set_ver(only_dir, "python", "3.14.11")[0] == "# header\n\npython 3.14.11\n# @oss python ruff 0.16.5\n# @runtime-ignore java\n"
    assert set_ver("# plain comment", "python", "3.14.11")[0] == "# plain comment\npython 3.14.11\n"
    assert set_ver("# header\r\n# @oss python ruff 0.16.5\r\n", "python", "3.14.11")[0] == (
        "# header\r\npython 3.14.11\r\n# @oss python ruff 0.16.5\r\n"
    )
    assert "\n-python 3.12.13\n+python 3.14.11\n" in build_diff("python 3.12.13\n", "python 3.14.11\n", ".tool-versions")

    with tempfile.TemporaryDirectory() as td:
        real_tv = os.path.join(td, "real.tool-versions")
        Path(real_tv).write_text("python 3.12.13\n", encoding="utf-8")
        os.chmod(real_tv, 0o600)
        tv_link = os.path.join(td, ".tool-versions")
        os.symlink(real_tv, tv_link)
        orig_core_write, seen_kwargs = ns["core_atomic_write_text"], []

        def _spy_write(path: str, content: str, **kwargs: Any) -> None:
            seen_kwargs.append(dict(kwargs))
            orig_core_write(path, content, **kwargs)

        ns["core_atomic_write_text"] = _spy_write
        try:
            write_text(tv_link, "python 3.14.11\n")
        finally:
            ns["core_atomic_write_text"] = orig_core_write
        assert seen_kwargs and seen_kwargs[0].get("use_lock") is True
        assert seen_kwargs[0].get("follow_symlink") is True and seen_kwargs[0].get("preserve_mode") is True
        assert os.path.islink(tv_link) and (os.stat(real_tv).st_mode & 0o777) == 0o600
        assert parse_file(tv_link).runtimes["python"].version == "3.14.11"
        try:
            parse_file(os.path.join(td, "does-not-exist"))
            raise AssertionError("expected ToolVersionsIOError")
        except io_err:
            pass

        # Round 5 confinement & *.bak quarantine checks
        repo_dir = Path(td) / "confined-repo"
        repo_dir.mkdir()
        reg_tv = repo_dir / ".tool-versions"
        reg_tv.write_text("python 3.14.11\n", encoding="utf-8")
        assert verify_conf(str(reg_tv), str(repo_dir)) == os.path.realpath(str(reg_tv))
        in_repo_real = repo_dir / "inner.tv"
        in_repo_real.write_text("python 3.14.11\n", encoding="utf-8")
        in_repo_link = repo_dir / "link.tv"
        os.symlink(str(in_repo_real), in_repo_link)
        assert verify_conf(str(in_repo_link), str(repo_dir)) == os.path.realpath(str(in_repo_real))
        broken_link = repo_dir / "broken.tv"
        os.symlink(str(repo_dir / "missing-target"), broken_link)
        bak_file = repo_dir / "secret.bak"
        bak_file.write_text("python 3.12.0\n", encoding="utf-8")
        link_to_bak = repo_dir / "link-bak.tv"
        os.symlink(str(bak_file), link_to_bak)
        outside_file = Path(td) / "outside.tv"
        outside_file.write_text("python 3.12.0\n", encoding="utf-8")
        link_outside = repo_dir / "link-out.tv"
        os.symlink(str(outside_file), link_outside)
        link_self_dir = repo_dir / "link-self.tv"
        os.symlink(str(repo_dir), link_self_dir)
        for bad_path in (
            "",
            str(repo_dir) + "/a\x00b",
            str(bak_file),
            str(outside_file),
            str(broken_link),
            str(link_to_bak),
            str(link_outside),
            str(link_self_dir),
        ):
            try:
                verify_conf(bad_path, str(repo_dir))
                raise AssertionError(f"expected PermissionError for {bad_path!r}")
            except PermissionError:
                pass
        try:
            parse_file(str(bak_file))
            raise AssertionError("expected ToolVersionsIOError for .bak")
        except io_err:
            pass
        try:
            write_text(str(bak_file), "python 3.14.11\n")
            raise AssertionError("expected ToolVersionsIOError for .bak write")
        except io_err:
            pass


def _oracle_version_spec_parse_and_select(ns: dict[str, Any]) -> None:
    is_pre, parse_ver, select_patch = ns["is_prerelease_suffix"], ns["parse_sortable_version"], ns["select_latest_patch"]
    for label, expected in (
        ("", False), ("   ", False), ("LTS", False), ("ea", True), ("RC1", True),
        ("beta2", True), ("snapshot", True), ("ea-1", True), ("rc-1", True),
        ("beta_2", True), ("pre1", True), ("LTS-ea", True),
    ):
        assert is_pre(label) is expected
    for bad in ("not-a-version", "temurin-25.0.2+10.0.ea", "temurin-25.0.2+10.0.ea-1", "temurin-25.0.2+10.0.RC1"):
        assert parse_ver(bad) is None
    p_major, p_two, p_four, p_jdk = parse_ver(" 25 "), parse_ver("3.14"), parse_ver("1.2.3.4"), parse_ver("temurin-25.0.2+10.0.LTS")
    assert p_major is not None and p_major.core_nums == (25, 0, 0) and p_major.vendor == ""
    assert p_two is not None and p_two.core_nums == (3, 14, 0)
    assert p_four is not None and p_four.core_nums == (1, 2, 3, 4)
    assert p_jdk is not None and p_jdk.vendor == "temurin-" and p_jdk.build_nums == (10, 0)

    assert select_patch(["3.14.11"], "   ") is None
    assert select_patch(["3.12.1"], "3.14") is None
    assert select_patch(["3.14.2", "3.14.11", "3.14.99-rc1", "pypy-3.14.99", "3.14.11"], "3.14") == "3.14.11"
    assert select_patch(["3.14.2", "3.14.11"], "3.14.") == "3.14.11"
    assert select_patch(
        ["temurin-25.0.2+2.0.LTS", "temurin-25.0.2+10.0.LTS", "temurin-25.0.2+99.0.RC1", "zulu-25.0.9+1.0.LTS", "25.0.9"],
        "temurin-25.0",
    ) == "temurin-25.0.2+10.0.LTS"


def _oracle_version_spec_intent(ns: dict[str, Any]) -> None:
    parse_intent, ver_err = ns["parse_version_spec_intent"], ns["VersionResolveError"]
    for raw, expected in (
        ("global", ("global", "global")), ("ssot", ("global", "ssot")),
        ("3.14.x", ("wildcard", "3.14.")), ("3.14.*", ("wildcard", "3.14.")),
        ("latest:3.14", ("wildcard", "3.14.")), ("latest:3.14.", ("wildcard", "3.14.")),
        ("3.14.11", ("exact", "3.14.11")),
    ):
        assert parse_intent(raw) == expected
    for bad_spec in (
        "", "   ", ".x", ".*", "latest:", "latest:   ", "3.14.11\n", "\n3.14.11",
        "3.14.11\r", "\r3.14.11", "3.14.11\njava 21.0.0", "3.14.11\rjava 21.0.0",
        "3.14.11 # comment", "3.14.11 3.12.13",
    ):
        try:
            parse_intent(bad_spec)
            raise AssertionError(f"expected VersionResolveError for {bad_spec!r}")
        except ver_err:
            pass


def _oracle_pyproject_tokens_and_headers(ns: dict[str, Any]) -> None:
    strip_c, unescape, quoted = ns["_strip_toml_comment"], ns["_unescape_double_quoted"], ns["_parse_quoted_token"]
    header_segs, handle_line, triple_inline = ns["_parse_header_segments"], ns["_handle_scripts_section_line"], ns["_parse_triple_quoted_inline"]
    assert strip_c('a = "x#y\\"z\\\\" # trailing') == 'a = "x#y\\"z\\\\"'
    assert strip_c('a = "" # trailing') == 'a = ""'
    assert strip_c("a = 'x#y' # trailing") == "a = 'x#y'"
    assert strip_c('a = """x#y""" # trailing') == 'a = """x#y"""'
    assert strip_c('a = """open # keep') == 'a = """open # keep'
    assert strip_c("  key = 'val'  ") == "key = 'val'"
    assert unescape(r'a\tb\nc\"d\\e\q') == 'a\tb\nc"d\\eq' and unescape("trail\\") == "trail\\"
    assert quoted("'abc' rest") == ("abc", " rest") and quoted("'unclosed") is None
    assert quoted(r'"a\"b" rest') == ('a"b', " rest") and quoted('"" rest') == ("", " rest")
    assert quoted('"unclosed') is None and quoted("bare") is None and quoted("") is None
    assert triple_inline('"""pkg:main""" tail') == ("pkg:main", " tail") and triple_inline("'''pkg:lit'''") == ("pkg:lit", "")
    assert triple_inline('"""unclosed') is None and triple_inline('"not-triple"') is None

    for raw, expected in (
        ("[project.scripts]", ("project", "scripts")), ("[[tool.items]]", ("tool", "items")),
        ('[project."scripts"]', ("project", "scripts")), ("[project.'scripts']", ("project", "scripts")),
        ('[tool."my.pkg"]', ("tool", "my.pkg")), ("not-a-header", None), ("[unclosed", None),
        ("unopened]", None), ("[[half]", None), ("[]", None), ("[project.]", None),
        ("[project..scripts]", None), ('[project."scripts"extra]', None), ("[bad key]", None),
    ):
        assert header_segs(raw) == expected

    out_map: dict[str, str] = {}
    assert handle_line("", out_map) == (False, None)
    for line in ('cli = "pkg:main"', '"my-cli" = "pkg:run"', "'single-cli' = 'pkg:go'", 'tri = """pkg:tri"""', "lit = '''pkg:lit'''"):
        assert handle_line(line, out_map) == (True, None)
    assert out_map == {"cli": "pkg:main", "my-cli": "pkg:run", "single-cli": "pkg:go", "tri": "pkg:tri", "lit": "pkg:lit"}
    assert handle_line("k = 123", out_map) == (True, None)
    for bad_line in ('"unclosed = "x"', '"k" no_eq "v"', "no_equals_sign", "bad key = 'v'", "k = ", 'k = "v" trailing', 'k = """v""" trailing'):
        assert handle_line(bad_line, out_map)[0] is False


def _oracle_pyproject_files_and_helpers(ns: dict[str, Any]) -> None:
    fallback, public_parse = ns["parse_pyproject_scripts_fallback"], ns["parse_pyproject_scripts"]
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        good = base / "good.toml"
        good.write_text('top_level = "ignored"\n[project]\nname = "demo"\n[project.scripts] # inline\nalpha = "demo:a" # c\n"beta-cli" = "demo:b#1"\n[tool.other]\nx = "y"\n', encoding="utf-8")
        assert fallback(str(good)) == {"alpha": "demo:a", "beta-cli": "demo:b#1"}
        assert public_parse(str(good)) == {"alpha": "demo:a", "beta-cli": "demo:b#1"}

        rich = base / "rich.toml"
        rich.write_text(
            '[tool."my.pkg"]\ndesc = """\n[not a table]\n\\"still\\"\n"""\n'
            "lit = '''\n[project.scripts]\nfake = 'no:entry'\n'''\n"
            'inline_str = "a\\"b" # hash\nsingle_str = \'x,y\'\n'
            'matrix = [\n  ["a", "b"],\n  [\'c\', "d\\"e"]\n]\n'
            '[project]\nname = "demo"\nscripts = { inl = "pkg:inl", "q-k" = \'pkg:q\', nested = [1, 2], num = 42 }\n'
            '[project.scripts]\nextra = "pkg:extra"\ntri_one = """pkg:tri"""\ntri_lit = \'\'\'pkg:lit\'\'\'\n'
            'bad_num = 123\narr_val = [\n  "ignored"\n]\nml_val = """\npkg:multi"""\n',
            encoding="utf-8",
        )
        assert fallback(str(rich)) == {"inl": "pkg:inl", "q-k": "pkg:q", "extra": "pkg:extra", "tri_one": "pkg:tri", "tri_lit": "pkg:lit", "ml_val": "pkg:multi"}

        tri = base / "triple.toml"
        tri.write_text('[project]\nname = "tri"\n[project.scripts]\nsingle_basic = """pkg:one""" # c\nsingle_lit = \'\'\'pkg:two\'\'\'\nmulti_basic = """\nline1\nline2""" # c\nmulti_lit = \'\'\'\nlit1\nlit2\'\'\'\n', encoding="utf-8")
        assert fallback(str(tri)) == public_parse(str(tri))
        assert fallback(str(tri))["multi_basic"] == "line1\nline2" and fallback(str(tri))["multi_lit"] == "lit1\nlit2"

        tri_inline = base / "triple_inline.toml"
        tri_inline.write_text('[project]\nscripts = { a = """pkg:a""", b = \'\'\'pkg:b\'\'\' }\n', encoding="utf-8")
        assert fallback(str(tri_inline)) == {"a": "pkg:a", "b": "pkg:b"} and public_parse(str(tri_inline)) == {"a": "pkg:a", "b": "pkg:b"}

        for name, body in (
            ("bad_sec.toml", "[bad section]\na = 'b'\n"), ("bad_kv.toml", "[project.scripts]\nbroken_line\n"),
            ("bad_tri_inline.toml", '[project]\nscripts = { a = """unclosed }\n'), ("bad_ml.toml", '[project.scripts]\nk = """\nunclosed\n'),
            ("bad_ml_tail.toml", '[project.scripts]\nk = """\nv""" trailing\n'), ("bad_inline.toml", '[project]\nscripts = { broken }\n'),
            ("bad_inline_tail.toml", '[project]\nscripts = { a = "x" extra }\n'), ("bad_inline_unclosed.toml", '[project]\nscripts = { a = "x"\n'),
            ("bad_str.toml", '[project.scripts]\nk = "v" extra\n'), ("bad_value.toml", "[project.scripts]\nk = ???\n"),
            ("empty_inline.toml", "[project]\nscripts = {}\n"), ("num_only.toml", "[project.scripts]\nmycli = 123\n"),
        ):
            target = base / name
            target.write_text(body, encoding="utf-8")
            assert fallback(str(target)) == {}
        assert fallback(str(base / "missing.toml")) == {} and public_parse(str(base / "num_only.toml")) == {}

    assert ns["_split_top_level_commas"]('a = """x,y""", b = 1') == ['a = """x,y"""', "b = 1"]
    assert ns["_parse_inline_string_value"]('"""x""" extra') is None and ns["_parse_inline_string_value"]('"x" extra') is None
    assert ns["_find_multiline_close"]("abc'''", 0, "'''") == 6 and ns["_find_multiline_close"]("abc", 0, "'''") is None
    assert ns["_find_multiline_close"]('a\\"b"""rest', 0, '"""') == 7
    assert ns["_find_inline_string_end"]("'ab'c", 0) == 4 and ns["_find_inline_string_end"]('"a\\"b"c', 0) == 6
    assert ns["_parse_inline_scripts_table"]("not-braces") is None
    assert ns["_split_top_level_commas"]('a = "x,y", b = [1, 2]') == ['a = "x,y"', "b = [1, 2]"]


def _setup_bin_auditor_sandbox(root: Path) -> tuple[Path, Path, Path, Path]:
    bin_dir = root / "bin"
    bin_dir.mkdir()
    (bin_dir / "README.md").write_text(
        "## 2. 자체 제작 명령\n\n| 명령 | 설명 |\n|---|---|\n| `mytool` | x |\n| `ghost-doc` | missing link |\n",
        encoding="utf-8",
    )
    (bin_dir / "regular_not_symlink").write_text("ignore", encoding="utf-8")
    repo_a = root / "dev-tools" / "alpha"
    for exec_name in ("mytool", "unreg", "ignored_cli"):
        _make_exec(repo_a / "bin" / exec_name)
    (repo_a / "pyproject.toml").write_text('[project]\nname="alpha"\n[project.scripts]\npy-cli = "alpha:main"\n', encoding="utf-8")
    py_target = _make_exec(repo_a / ".venv" / "bin" / "py-cli")
    oss_bin = _make_exec(root / "opensource" / "in-use" / "demo-oss" / "v1" / "bin" / "demo-oss")
    os.symlink("v1", root / "opensource" / "in-use" / "demo-oss" / "current")
    os.symlink(os.path.relpath(repo_a / "bin" / "mytool", bin_dir), bin_dir / "mytool")
    os.symlink(str(py_target), bin_dir / "py-cli")
    os.symlink(str(oss_bin), bin_dir / "demo-oss")
    os.symlink(str(root / "nonexistent" / "broken"), bin_dir / "broken-cmd")
    os.symlink(str(root), bin_dir / "root-self")
    os.symlink(str(repo_a), bin_dir / "repo-dir-self")
    bak_exec = _make_exec(repo_a / "bin" / "secret.bak")
    os.symlink(str(bak_exec), bin_dir / "secret.bak")
    sys_dir = root / "fake-usr-bin"
    _make_exec(sys_dir / "mytool")
    _make_exec(sys_dir / "demo-oss")
    ignore_file = root / "tools-ignore.tsv"
    ignore_file.write_text(
        "repo\tdev-tools/alpha/bin/ignored_cli\tintentional\n"
        "repo\tdev-tools/alpha/bin/mytool\tstale-registered\n"
        "repo\tdev-tools/alpha/bin/gone\tstale-missing\n",
        encoding="utf-8",
    )
    return repo_a, oss_bin, sys_dir, ignore_file


def _oracle_bin_auditor_matching(
    ns: dict[str, Any], root: Path, repo_a: Path, oss_bin: Path, bin_index: Any
) -> None:
    in_bin = ns["is_candidate_in_bin"]
    targets, reals, rels = bin_index
    alias_root = root / "alias-alpha"
    os.symlink(str(repo_a), alias_root)
    targets_alias = {"py-alias": str(alias_root / ".venv" / "bin" / "py-cli")}
    c_py_alias = Candidate("pyproject", "dev-tools/alpha:py-alias", "dev-tools/alpha", "pyproject")
    assert in_bin(c_py_alias, str(root), targets_alias, reals, rels) is True
    assert in_bin(c_py_alias, str(root), targets_alias) is True

    cases = [
        (Candidate("pyproject", "dev-tools/alpha:py-cli", "dev-tools/alpha", "pyproject"), True),
        (Candidate("pyproject", "dev-tools/alpha:repo-dir-self", "dev-tools/alpha", "pyproject"), False),
        (Candidate("pyproject", "dev-tools/alpha:missing", "dev-tools/alpha", "pyproject"), False),
        (Candidate("pyproject", "dev-tools/other:py-cli", "dev-tools/other", "pyproject"), False),
        (Candidate("repo", "dev-tools/alpha/bin/mytool", "dev-tools/alpha", "src", abs_path=str(repo_a / "bin" / "mytool")), True),
        (Candidate("repo", "alias/path", "dev-tools/alpha", "src", abs_path=str(repo_a / "bin" / "mytool")), True),
        (Candidate("repo", "dev-tools/alpha/bin/unreg", "dev-tools/alpha", "src", abs_path=str(repo_a / "bin" / "unreg")), False),
        (Candidate("repo", "dev-tools/alpha/bin/missing-file", "dev-tools/alpha", "src", abs_path=str(root / "no-such-exec")), False),
        (Candidate("repo", "dev-tools/alpha/bin/none-abs", "dev-tools/alpha", "src", abs_path=None), False),
        (Candidate("oss", "demo-oss", "opensource/in-use/demo-oss", "oss", abs_path=str(oss_bin)), True),
        (Candidate("oss", "demo-oss", "opensource/in-use/demo-oss", "oss", abs_path=None), True),
        (Candidate("oss", "demo-oss-other-name", "", "oss", abs_path=str(oss_bin)), True),
        (Candidate("oss", "mytool", "opensource/in-use/fake-oss", "oss", abs_path=str(root / "opensource" / "in-use" / "fake-oss" / "v1" / "bin" / "mytool")), False),
        (Candidate("oss", "no-such-oss", "", "oss", abs_path=""), False),
        (Candidate("oss", "no-such-oss-2", "", "oss", abs_path=str(root / "no-such-oss")), False),
        (Candidate("weird", "x", "", "weird"), False),
    ]
    for candidate, expected in cases:
        assert in_bin(candidate, str(root), bin_index) is expected
        assert in_bin(candidate, str(root), targets, reals, rels) is expected


def _oracle_bin_auditor(ns: dict[str, Any]) -> None:
    collect, stale, readme, shadow, audit = (
        ns["collect_bin_links"], ns["_audit_stale_ignores"], ns["_audit_readme_sync"],
        ns["_audit_system_shadowing"], ns["audit_workspace_bins"],
    )
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        assert collect(str(root)) == ({}, set(), set())
        repo_a, oss_bin, sys_dir, ignore_file = _setup_bin_auditor_sandbox(root)
        bin_index = collect(str(root))
        targets, reals, rels = bin_index
        assert "mytool" in targets and "regular_not_symlink" not in targets and "secret.bak" not in targets
        assert "dev-tools/alpha/bin/mytool" in rels and "." not in rels
        assert os.path.realpath(str(repo_a / "bin" / "mytool")) in reals
        _oracle_bin_auditor_matching(ns, root, repo_a, oss_bin, bin_index)

        # Round 5 symlink escape, canonical OSS shadowing, and unreadable README checks
        within_repo = ns["_is_target_within_repo"]
        ext_bin = _make_exec(root / "external-tool")
        escape_link = repo_a / "bin" / "escape-link"
        os.symlink(str(ext_bin), escape_link)
        broken_in_repo = repo_a / "bin" / "broken-in-repo"
        os.symlink(str(repo_a / "bin" / "does-not-exist"), broken_in_repo)
        assert within_repo(str(escape_link), str(root), "dev-tools/alpha") is False
        assert within_repo(str(broken_in_repo), str(root), "dev-tools/alpha") is False
        assert within_repo(str(repo_a / "bin" / "future-tool"), str(root), "dev-tools/alpha") is True
        assert within_repo(str(repo_a), str(root), "dev-tools/alpha") is False

        spoof_oss = _make_exec(repo_a / "opensource" / "in-use" / "spoof" / "bin" / "spoofcmd")
        bounce_oss = root / "opensource" / "in-use" / "demo-oss" / "v1" / "bin" / "bouncecmd"
        os.symlink(str(repo_a / "bin" / "mytool"), bounce_oss)
        _make_exec(sys_dir / "spoofcmd")
        _make_exec(sys_dir / "bouncecmd")
        shadow_targets = {
            **targets,
            "spoofcmd": str(spoof_oss),
            "bouncecmd": str(bounce_oss),
            "ossroot": str(root / "opensource" / "in-use" / "demo-oss"),
        }
        _make_exec(sys_dir / "ossroot")
        shadow_keys = {f.key for f in shadow(shadow_targets, (str(sys_dir),), githubs_root=str(root))}
        assert {"mytool", "spoofcmd", "bouncecmd"} <= shadow_keys
        assert "demo-oss" not in shadow_keys

        bad_readme_root = root / "bad-readme-ws"
        (bad_readme_root / "bin").mkdir(parents=True)
        (bad_readme_root / "bin" / "README.md").write_bytes(b"\xff\xfe")
        assert [f.code for f in readme(str(bad_readme_root), {})] == ["README_UNREADABLE"]

        stale_results = stale({("repo", "reg"): "r1", ("repo", "gone"): "r2", ("repo", "live"): "r3"}, {("repo", "reg")}, {("repo", "reg"), ("repo", "live")})
        assert {f.key for f in stale_results} == {"reg", "gone"}
        readme_codes = {(f.code, f.key) for f in readme(str(root), targets)}
        assert ("README_EXTRA", "ghost-doc") in readme_codes and ("README_MISSING", "py-cli") in readme_codes
        assert readme(str(root / "no-bin"), targets) == []
        assert [f.key for f in shadow(targets, (str(sys_dir), str(sys_dir)))] == ["mytool"]

        _cands, findings, reg_count, ign_count = audit(str(root), ["dev-tools/alpha"], str(ignore_file), system_bin_dirs=(str(sys_dir),))
        assert reg_count == 3 and ign_count == 1
        assert {f.key for f in findings if f.code == "UNREGISTERED"} == {"dev-tools/alpha/bin/unreg"}
        assert {"UNREGISTERED", "STALE_IGNORE", "README_MISSING", "README_EXTRA", "SYSTEM_SHADOW"} <= {f.code for f in findings}


class TestAstMutationKillRate(unittest.TestCase):
    """AST Mutation Testing across 4 core domain modules (target Kill Rate >= 85%)."""

    def test_mutation_tool_versions_ge_85_percent(self) -> None:
        def oracle(ns: dict[str, Any]) -> None:
            _oracle_tool_versions_validation_and_parse(ns)
            _oracle_tool_versions_updates_and_io(ns)

        killed, total, survivors = _run_module_mutation_score(SCRIPTS_DIR / "runtime" / "tool_versions.py", "runtime", oracle)
        rate = (killed / total * 100.0) if total else 100.0
        self.assertGreaterEqual(total, 20)
        self.assertGreaterEqual(rate, 85.0, f"tool_versions {rate:.1f}% ({killed}/{total}) < 85%; {survivors}")

    def test_mutation_version_spec_ge_85_percent(self) -> None:
        def oracle(ns: dict[str, Any]) -> None:
            _oracle_version_spec_parse_and_select(ns)
            _oracle_version_spec_intent(ns)

        killed, total, survivors = _run_module_mutation_score(SCRIPTS_DIR / "runtime" / "version_spec.py", "runtime", oracle)
        rate = (killed / total * 100.0) if total else 100.0
        self.assertGreaterEqual(total, 15)
        self.assertGreaterEqual(rate, 85.0, f"version_spec {rate:.1f}% ({killed}/{total}) < 85%; {survivors}")

    def test_mutation_tools_audit_ge_85_percent(self) -> None:
        def parser_oracle(ns: dict[str, Any]) -> None:
            _oracle_pyproject_tokens_and_headers(ns)
            _oracle_pyproject_files_and_helpers(ns)

        k1, t1, s1 = _run_module_mutation_score(SCRIPTS_DIR / "toolchain" / "audit" / "pyproject_parser.py", "toolchain.audit", parser_oracle)
        k2, t2, s2 = _run_module_mutation_score(SCRIPTS_DIR / "toolchain" / "audit" / "bin_auditor.py", "toolchain.audit", _oracle_bin_auditor)
        rate1, rate2 = (k1 / t1 * 100.0) if t1 else 100.0, (k2 / t2 * 100.0) if t2 else 100.0
        combined = ((k1 + k2) / (t1 + t2) * 100.0) if (t1 + t2) else 100.0
        self.assertGreaterEqual(rate1, 85.0, f"pyproject_parser {rate1:.1f}% ({k1}/{t1}) < 85%; {s1}")
        self.assertGreaterEqual(rate2, 85.0, f"bin_auditor {rate2:.1f}% ({k2}/{t2}) < 85%; {s2}")
        self.assertGreaterEqual(combined, 85.0)

    def test_mutation_ownership_ge_85_percent(self) -> None:
        def oracle(ns: dict[str, Any]) -> None:
            load_rows, load_manifest_rows, load_owners, resolve_fn, manifest_err = (
                ns["load_repo_rows"], ns["load_repo_manifest_rows"], ns["load_repo_owners"],
                ns["resolve_owner"], ns["ManifestError"],
            )
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                repos_tsv = root / "repos.tsv"
                repos_tsv.write_text("# comment\nfreeride\tgit@example:freeride.git\tclaude\nfreeride/sub\tgit@example:sub.git\tantigravity\nunowned-repo\tgit@example:u.git\n", encoding="utf-8")
                assert len(load_rows(str(repos_tsv))) == 3
                typed_rows = load_manifest_rows(str(repos_tsv))
                assert len(typed_rows) == 3 and typed_rows[0].rel_path == "freeride" and typed_rows[0].owner == "claude" and typed_rows[2].owner == ""
                owners = load_owners(str(repos_tsv))
                assert owners == {"freeride": "claude", "freeride/sub": "antigravity"}
                bad_tsv = root / "bad.tsv"
                bad_tsv.write_text("demo\tgit@example:d.git\tbogus-agent\n", encoding="utf-8")
                try:
                    load_rows(str(bad_tsv))
                    raise AssertionError("expected ManifestError")
                except manifest_err:
                    pass
                (root / "freeride" / "sub").mkdir(parents=True)
                (root / "freeride-extra").mkdir()
                link_alias = root / "alias-sub"
                os.symlink(str(root / "freeride" / "sub"), link_alias)
                broken_in_repo = root / "freeride" / "broken-link"
                os.symlink(str(root / "freeride" / "does-not-exist-inside"), broken_in_repo)
                escape_in_repo = root / "freeride" / "escape-link"
                os.symlink(str(root / "freeride-extra"), escape_in_repo)
                for query, cwd, expected in (
                    ("freeride", None, "claude"), ("freeride/file.txt", None, "claude"),
                    ("freeride/sub", None, "antigravity"), ("freeride/sub/deep/a.py", None, "antigravity"),
                    ("freeride-extra/file.txt", None, "unknown"), (str(root / "freeride" / "sub" / "x.py"), None, "antigravity"),
                    (str(link_alias / "x.py"), None, "antigravity"), (".", str(root / "freeride" / "sub"), "antigravity"),
                    ("./nested", str(root / "freeride"), "claude"), ("..", str(root / "freeride" / "sub"), "claude"),
                    ("totally/unknown", None, "unknown"), ("", None, "unknown"), ("freeride\x00x", None, "unknown"),
                    (str(broken_in_repo), None, "unknown"), (str(escape_in_repo), None, "unknown"),
                ):
                    assert resolve_fn(str(root), owners, query, cwd=cwd) == expected
                assert resolve_fn(str(root) + "\x00bad", owners, "freeride") == "unknown"
                if os.path.exists(str(root / "FREERIDE" / "SUB")):
                    assert resolve_fn(str(root), owners, str(root / "FREERIDE" / "SUB" / "deep" / "missing.py")) == "antigravity"
                trav_tsv = root / "trav.tsv"
                trav_tsv.write_text("../escape\tgit@example:e.git\tantigravity\n", encoding="utf-8")
                try:
                    load_rows(str(trav_tsv))
                    raise AssertionError("expected ManifestError for traversal rel_path")
                except manifest_err:
                    pass

        killed, total, survivors = _run_module_mutation_score(SCRIPTS_DIR / "toolchain" / "core" / "ownership.py", "toolchain.core", oracle)
        rate = (killed / total * 100.0) if total else 100.0
        self.assertGreaterEqual(total, 8)
        self.assertGreaterEqual(rate, 85.0, f"ownership {rate:.1f}% ({killed}/{total}) < 85%; {survivors}")

    def test_targeted_security_mutants_decision25_and_p0_uninstall(self) -> None:
        """Verify critical security boundaries: decision-25 owner isolation & P0 non-TTY fail-closed."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "dev-tools" / "dev-toolchain" / "workspace"
            manifest.mkdir(parents=True)
            (root / "dev-tools" / "dev-toolchain" / ".tool-versions").write_text("python 3.14.11\n", encoding="utf-8")
            foreign = root / "foreign-repo"
            foreign.mkdir()
            (foreign / "pyproject.toml").write_text("[project]\nname='f'\n", encoding="utf-8")
            tv = foreign / ".tool-versions"
            tv.write_text("python 3.12.13\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("foreign-repo\tgit@example:f.git\tclaude\n", encoding="utf-8")
            (foreign / "backlog").mkdir()
            (foreign / "backlog" / "config.yml").write_text("project_name: f\n", encoding="utf-8")
            backlog_log = root / "backlog.log"
            stub_backlog = _make_exec(root / "backlog", f'#!/bin/sh\necho "$*" >> "{backlog_log}"\necho "Created draft DRAFT-99"\n')
            before_hash = _sha256_file(tv)
            env = _make_runtime_env(root, manifest)
            _, reports = detector.inspect_workspace(env)
            plan_items = patcher.plan_runtime_patches(reports, env, "python", "3.14.11", options=patcher.PatchOptions(actor="antigravity"))
            executed = patcher.apply_patch_plan(plan_items, dry_run=False, create_drafts=False, backlog_bin=str(stub_backlog))
            self.assertEqual(_sha256_file(tv), before_hash)
            self.assertEqual(executed[0].action, "skip_owner")
            self.assertEqual(executed[0].draft_status, "")
            self.assertFalse(backlog_log.exists(), "create_drafts=False must never invoke backlog")

        completed = subprocess.run([str(UNINSTALL_SH)], stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True, check=False)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("--yes", completed.stderr)


# ======== 노트 ========
# 1 AST 변이 수집기는 AE-M01/M04/M06 필터와 TCE 바이트코드 지문 중복 제거를 결합해 등가 변이 잡음을 억제한다.
#   참고: Papadakis et al. (2019), Jia & Harman (2011).

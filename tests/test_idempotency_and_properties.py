# ---
# title: test_idempotency_and_properties
# description: dev-toolchain 전체 실행 파일의 멱등성·회귀 경계·프로퍼티 불변식(Hypothesis + stdlib unittest 이중 호환)을 검증하는 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-11'
# updated_date: '2026-12-11'
# ---
# [왜] 런타임 패치·워크스페이스 매니페스트·역방향 CLI 감사·oss_sync·설치/제거 셸 스크립트는 반복 실행과
#   예상 밖의 입력(중복 핀, 공백·유니코드 경로, 개행 없는 파일, 타 경계 문자열)에서도 f(f(x)) == f(x) 를
#   보장해야 한다. 단일 예시 테스트만으로는 경계 조합을 놓치므로 프로퍼티 기반 검증과 회귀 가드가 필요하다.
# [동작] 준비: Hypothesis 전략(없으면 시드 고정 120회 난수 생성기) 및 임시 격리 디렉터리·로컬 bare git 저장소 →
#   실행: tool_versions·resolver·tools_audit·workspace·oss_sync·check-hardcoded-paths·install/uninstall 스크립트 2회 연속 실행 →
#   단언: 바이트 동일 멱등성, 주석 100% 보존, 최신 패치 결정성·원소성·단조성, 감사 단조성, 최장 접두사 소유권 일치
# [확인] python3 -m unittest discover -s tests(순수 stdlib) 및 Hypothesis 활성 pytest 양쪽 실행 통과로 검증한다.
# [한계] 모든 쓰기 검증은 격리된 임시 디렉터리와 로컬 bare git·스텁 바이너리로 수행하며, 실제 네트워크·시스템 Homebrew/asdf 는 변경하지 않는다.
from __future__ import annotations

import hashlib
import os
import random
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from hypothesis import HealthCheck, given, settings
    from hypothesis import strategies as st

    HYPOTHESIS_AVAILABLE = True
except ImportError:  # pragma: no cover - pure stdlib unittest fallback
    HYPOTHESIS_AVAILABLE = False

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
INSTALL_SH = REPO_ROOT / "install.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall.sh"
OSS_SYNC_SH = SCRIPTS_DIR / "oss_sync.sh"
HARDCODED_LINT_SH = SCRIPTS_DIR / "lint" / "check-hardcoded-paths.sh"
CONFIGURE_ENV_SH = SCRIPTS_DIR / "install" / "04_configure_shell_env.sh"
CLEAN_ENV_SH = SCRIPTS_DIR / "uninstall" / "03_clean_env_vars.sh"
LIB_SH = SCRIPTS_DIR / "lib.sh"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import tools_audit
from runtime.cli import main as runtime_main
from runtime.resolver import _parse_sortable_version, select_latest_patch
from runtime.tool_versions import parse_tool_versions_text, set_runtime_version

import workspace

_RUNTIME_NAMES = ("python", "nodejs", "pnpm", "java", "gradle", "uv", "rust", "golang")
_OWNERS = ("claude", "antigravity", "claude-other")
_STDLIB_TRIALS = 120


def _make_exec(path: Path, body: str = "#!/bin/sh\necho ok\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _clean_git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "DRY_RUN"):
        env.pop(key, None)
    env.update(
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_TERMINAL_PROMPT="0",
    )
    if extra:
        env.update(extra)
    return env


def _git_run(repo_dir: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        env=env or _clean_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {repo_dir}: {proc.stderr}")
    return proc


def _snapshot_tree(root: Path, *, ignore_names: frozenset[str] = frozenset({".git"})) -> list[tuple[str, str, str]]:
    """Capture a deterministic (relpath, kind, content_or_link) snapshot of a directory tree."""
    entries: list[tuple[str, str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ignore_names)
        for name in sorted(dirnames + filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            if os.path.islink(full):
                entries.append((rel, "L", os.readlink(full)))
            elif os.path.isfile(full):
                with open(full, "rb") as fh:
                    digest = hashlib.sha256(fh.read()).hexdigest()
                entries.append((rel, "F", digest))
            else:
                entries.append((rel, "D", ""))
    return entries


# ---------------------------------------------------------------------------
# Property Checkers (shared between Hypothesis @given and stdlib RNG fallback)
# ---------------------------------------------------------------------------


def _assert_tool_versions_invariants(
    lines_spec: list[tuple[str, str]],
    target_runtime: str,
    target_version: str,
    trailing_newline: bool,
    crlf: bool,
) -> None:
    eol = "\r\n" if crlf else "\n"
    raw_lines = [line for _, line in lines_spec]
    raw_text = eol.join(raw_lines) + (eol if (raw_lines and trailing_newline) else "")

    before_doc = parse_tool_versions_text(raw_text)
    before_comment_lines = [ln.rstrip("\r\n") for ln in raw_text.splitlines() if ln.strip().startswith("#")]

    updated_1, old_1 = set_runtime_version(raw_text, target_runtime, target_version)
    updated_2, old_2 = set_runtime_version(updated_1, target_runtime, target_version)

    # 1) Exact byte-level idempotency: f(f(x)) == f(x)
    assert updated_2 == updated_1, f"Not idempotent:\n1st={updated_1!r}\n2nd={updated_2!r}"
    assert old_2 == target_version

    # 2) Round-trip parse consistency
    after_doc = parse_tool_versions_text(updated_1)
    assert target_runtime in after_doc.runtimes
    assert after_doc.runtimes[target_runtime].version == target_version
    if target_runtime in before_doc.runtimes:
        assert old_1 == before_doc.runtimes[target_runtime].version
    else:
        assert old_1 is None

    # 3) 100% preservation of all comments (# @oss, # @runtime-ignore, plain comments)
    after_comment_lines = [ln.rstrip("\r\n") for ln in updated_1.splitlines() if ln.strip().startswith("#")]
    assert after_comment_lines == before_comment_lines
    assert after_doc.oss_lines == before_doc.oss_lines
    assert after_doc.ignored_runtimes == before_doc.ignored_runtimes

    # 4) Non-interference with all other runtimes
    for other_rt, entry in before_doc.runtimes.items():
        if other_rt != target_runtime:
            assert other_rt in after_doc.runtimes
            assert after_doc.runtimes[other_rt].version == entry.version


def _assert_select_latest_patch_invariants(
    candidates: list[str],
    prefix_spec: str,
    seed: int,
    extra_higher: str,
) -> None:
    rng = random.Random(seed)
    shuffled = list(candidates)
    rng.shuffle(shuffled)

    chosen_1 = select_latest_patch(candidates, prefix_spec)
    chosen_2 = select_latest_patch(candidates, prefix_spec)
    chosen_shuf = select_latest_patch(shuffled, prefix_spec)

    # 1) Determinism & permutation invariance
    assert chosen_1 == chosen_2
    assert chosen_1 == chosen_shuf

    cleaned_set = {c.strip() for c in candidates}
    norm_prefix = prefix_spec.strip()
    if norm_prefix and not norm_prefix.endswith("."):
        norm_prefix += "."

    # 2) Membership & maximality among valid stable candidates
    if chosen_1 is not None:
        assert chosen_1 in cleaned_set
        assert chosen_1.startswith(norm_prefix)
        chosen_parsed = _parse_sortable_version(chosen_1)
        assert chosen_parsed is not None
        chosen_key = (chosen_parsed[1], chosen_parsed[2], chosen_1)

        req_vendor = ""
        if "-" in norm_prefix:
            req_vendor = norm_prefix[: norm_prefix.rfind("-") + 1]

        for raw in cleaned_set:
            if not raw.startswith(norm_prefix):
                continue
            parsed = _parse_sortable_version(raw)
            if parsed is None or parsed[0] != req_vendor:
                continue
            assert (parsed[1], parsed[2], raw) <= chosen_key

    # 3) Recency monotonicity: adding a strictly newer matching stable version never decreases chosen version
    with_higher = list(candidates) + [extra_higher]
    chosen_higher = select_latest_patch(with_higher, prefix_spec)
    assert chosen_higher is not None
    higher_parsed = _parse_sortable_version(chosen_higher)
    assert higher_parsed is not None
    if chosen_1 is not None:
        base_parsed = _parse_sortable_version(chosen_1)
        assert base_parsed is not None
        assert (higher_parsed[1], higher_parsed[2], chosen_higher) >= (base_parsed[1], base_parsed[2], chosen_1)


def _assert_tools_audit_invariants(
    repo_specs: list[tuple[str, list[str], list[str], list[str]]],
    oss_specs: list[tuple[str, list[str]]],
    bin_links_choice: list[tuple[str, str]],
    ignore_choice: list[tuple[str, str, str]],
    include_readme: bool,
) -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "githubs"
        bin_dir = root / "bin"
        bin_dir.mkdir(parents=True)
        ignore_file = Path(td) / "tools-ignore.tsv"

        repo_rels: list[str] = ["bin"]
        for rel, root_execs, bin_execs, py_scripts in repo_specs:
            repo_rels.append(rel)
            rdir = root / rel
            rdir.mkdir(parents=True, exist_ok=True)
            for fname in root_execs:
                _make_exec(rdir / fname)
            for fname in bin_execs:
                _make_exec(rdir / "bin" / fname)
            if py_scripts:
                lines = ['[project]', f'name = "{rel.replace("/", "-")}"', "", "[project.scripts]"]
                for sname in py_scripts:
                    lines.append(f'{sname} = "pkg.cli:main"')
                    _make_exec(rdir / ".venv" / "bin" / sname)
                (rdir / "pyproject.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")

        for pkg, bins in oss_specs:
            for bname in bins:
                _make_exec(root / "opensource" / "in-use" / pkg / "current" / "bin" / bname)

        created_bin_names: list[str] = []
        for link_name, rel_target in bin_links_choice:
            link_path = bin_dir / link_name
            if not link_path.exists() and not link_path.is_symlink():
                os.symlink(rel_target, link_path)
                created_bin_names.append(link_name)

        if include_readme:
            table_rows = "\n".join(f"| `{n}` | src | desc |" for n in sorted(created_bin_names))
            (bin_dir / "README.md").write_text(
                "# bin\n\n## 2. 자체 제작 CLI 진입점\n\n| 명령 | 대상 | 역할 |\n| :--- | :--- | :--- |\n"
                + table_rows
                + "\n",
                encoding="utf-8",
            )

        ignore_lines = ["# tools-ignore"]
        for kind, key, reason in ignore_choice:
            ignore_lines.append(f"{kind}\t{key}\t{reason}")
        ignore_file.write_text("\n".join(ignore_lines) + "\n", encoding="utf-8")

        before_snap = _snapshot_tree(root)
        # 1) 2x Idempotency (also exercising trailing slash and duplicate repo_rels)
        res1 = tools_audit.audit_workspace_bins(str(root), repo_rels, str(ignore_file), system_bin_dirs=())
        res2 = tools_audit.audit_workspace_bins(
            str(root) + os.sep,
            list(reversed(repo_rels)) + repo_rels[:1],
            str(ignore_file),
            system_bin_dirs=(),
        )
        assert res1 == res2, f"tools_audit not idempotent:\n1={res1}\n2={res2}"
        assert _snapshot_tree(root) == before_snap

        cands1, findings1, reg1, ign1 = res1
        unreg1 = [f for f in findings1 if f.code == "UNREGISTERED"]
        # 2) Accounting invariant
        assert reg1 + ign1 + len(unreg1) == len(cands1)

        # 3) Monotonicity: adding a brand-new unregistered, non-ignored CLI must strictly increase UNREGISTERED
        #    and can NEVER flip a failing audit to passing (nor stay passing).
        if repo_specs:
            target_repo = repo_specs[0][0]
            new_exec_name = "zz_brand_new_unregistered_cli_tool"
            _make_exec(root / target_repo / new_exec_name)
            cands3, findings3, reg3, ign3 = tools_audit.audit_workspace_bins(
                str(root), repo_rels, str(ignore_file), system_bin_dirs=()
            )
            unreg3 = [f for f in findings3 if f.code == "UNREGISTERED"]
            assert len(unreg3) == len(unreg1) + 1
            assert len(findings3) >= 1
            assert reg3 + ign3 + len(unreg3) == len(cands3)


def _assert_workspace_owner_invariants(
    entries: list[tuple[str, str]],
    sub_segment: str,
    seed: int,
) -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        home = base / "home"
        root = home / "githubs"
        manifest = base / "manifest"
        for d in (home, root, manifest):
            d.mkdir(parents=True)

        # Deduplicate paths preserving last assignment
        repo_map: dict[str, str] = {}
        for rel, owner in entries:
            repo_map[rel] = owner

        def _make_ctx(rows_order: list[tuple[str, str]]) -> workspace.Ctx:
            lines = ["# repos"]
            for rel, owner in rows_order:
                lines.append(f"{rel}\tgit@example.invalid:coralstay/{rel.replace('/', '-')}.git\t{owner}")
            (manifest / "repos.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            ctx = workspace.Ctx()
            ctx.root = str(root)
            ctx.home = str(home)
            ctx.manifest_dir = str(manifest)
            return ctx

        items = list(repo_map.items())
        rng = random.Random(seed)
        shuffled = list(items)
        rng.shuffle(shuffled)

        ctx1 = _make_ctx(items)
        ctx2 = _make_ctx(shuffled)

        for rel, expected_owner in items:
            # 1) Exact match & determinism across row orderings
            o_rel_1 = workspace.owner_of(ctx1, rel)
            o_rel_2 = workspace.owner_of(ctx2, rel)
            o_abs = workspace.owner_of(ctx1, os.path.join(ctx1.root, rel))
            o_slash = workspace.owner_of(ctx1, rel + "/")
            assert o_rel_1 == o_rel_2 == o_abs == o_slash == expected_owner

            # 2) Prefix inheritance for non-conflicting descendant path
            desc = f"{rel}/{sub_segment}"
            # Compute true deepest listed ancestor of desc
            ancestors = [
                (r, own)
                for r, own in items
                if desc == r or desc.startswith(r + "/")
            ]
            deepest = max(ancestors, key=lambda pair: (pair[0].count("/"), len(pair[0]), pair[0]))
            assert workspace.owner_of(ctx1, desc) == deepest[1]
            assert workspace.owner_of(ctx2, desc) == deepest[1]

            # 3) Path boundary isolation: sibling `rel + "-sibling"` must NOT falsely match `rel`
            sibling = f"{rel}-sibling/{sub_segment}"
            sib_ancestors = [
                (r, own)
                for r, own in items
                if sibling == r or sibling.startswith(r + "/")
            ]
            if not sib_ancestors:
                assert workspace.owner_of(ctx1, sibling) == "unknown"

        # 4) Home manifest path round-trip & no HOME leakage
        sample_in_home = os.path.join(ctx1.home, "githubs", sub_segment)
        encoded = ctx1.to_manifest(sample_in_home)
        assert encoded.startswith("~/")
        assert ctx1.home not in encoded
        assert ctx1.from_manifest(encoded) == sample_in_home


# ---------------------------------------------------------------------------
# Property-Based Test Suite (Hypothesis @given when available, stdlib RNG else)
# ---------------------------------------------------------------------------


if HYPOTHESIS_AVAILABLE:
    _HYP_SETTINGS = settings(
        max_examples=120,
        deadline=None,
        database=None,
        suppress_health_check=[HealthCheck.too_slow],
    )

    _st_runtime = st.sampled_from(_RUNTIME_NAMES)
    _st_semver = st.builds(
        lambda a, b, c: f"{a}.{b}.{c}",
        st.integers(min_value=1, max_value=30),
        st.integers(min_value=0, max_value=30),
        st.integers(min_value=0, max_value=50),
    )
    _st_temurin = st.builds(
        lambda maj, mn, pt, bld: f"temurin-{maj}.{mn}.{pt}+{bld}.0.LTS",
        st.integers(min_value=17, max_value=25),
        st.integers(min_value=0, max_value=2),
        st.integers(min_value=0, max_value=12),
        st.integers(min_value=1, max_value=200),
    )
    _st_version = st.one_of(_st_semver, _st_temurin, st.just("lts"))
    _st_ident = st.from_regex(r"[a-z][a-z0-9_-]{1,10}", fullmatch=True)

    _st_tv_line = st.one_of(
        st.builds(
            lambda indent, rt, sep, ver, tail: ("runtime", f"{indent}{rt}{sep}{ver}{tail}"),
            st.sampled_from(["", "  ", "\t"]),
            _st_runtime,
            st.sampled_from([" ", "  ", "\t"]),
            _st_version,
            st.sampled_from(["", "  # pinned", " # 한글 주석", ""]),
        ),
        st.builds(
            lambda domain, name, ref: ("oss", f"# @oss {domain} {name} {ref} https://example.invalid/{name}.git"),
            st.sampled_from(["core", "sh", "python", "cpp", "infra"]),
            _st_ident,
            st.sampled_from(["v1.0.0", "0.16.5", "main", "v2.3.4"]),
        ),
        st.builds(
            lambda rts: ("ignore", "# @runtime-ignore " + " ".join(rts)),
            st.lists(_st_runtime, min_size=1, max_size=3, unique=True),
        ),
        st.sampled_from(
            [
                ("comment", "# Header comment"),
                ("comment", "  # Indented comment with 유니코드"),
                ("blank", ""),
                ("blank", "   "),
            ]
        ),
    )

    _st_candidate_token = st.one_of(
        st.builds(lambda p: f"3.14.{p}", st.integers(min_value=0, max_value=40)),
        st.builds(lambda p: f"  3.14.{p}  ", st.integers(min_value=0, max_value=20)),
        st.builds(lambda p: f"3.14.{p}rc1", st.integers(min_value=0, max_value=50)),
        st.builds(lambda p: f"3.14.{p}a1", st.integers(min_value=0, max_value=50)),
        st.builds(lambda p: f"3.15.{p}", st.integers(min_value=0, max_value=10)),
        st.builds(
            lambda p, b, sfx: f"temurin-25.0.{p}+{b}.0{sfx}",
            st.integers(min_value=0, max_value=15),
            st.integers(min_value=1, max_value=120),
            st.sampled_from(["", ".LTS", ".ea", ".rc"]),
        ),
        st.sampled_from(["corretto-25.0.9", "3.14-dev", "not-a-version", "", "   "]),
    )


class TestPropertyInvariants(unittest.TestCase):
    if HYPOTHESIS_AVAILABLE:

        @_HYP_SETTINGS
        @given(
            lines_spec=st.lists(_st_tv_line, min_size=0, max_size=14),
            target_runtime=_st_runtime,
            target_version=_st_version,
            trailing_newline=st.booleans(),
            crlf=st.booleans(),
        )
        def test_property_tool_versions_roundtrip_idempotency_and_comment_preservation(
            self,
            lines_spec: list[tuple[str, str]],
            target_runtime: str,
            target_version: str,
            trailing_newline: bool,
            crlf: bool,
        ) -> None:
            _assert_tool_versions_invariants(lines_spec, target_runtime, target_version, trailing_newline, crlf)

        @_HYP_SETTINGS
        @given(
            candidates=st.lists(_st_candidate_token, min_size=0, max_size=25),
            is_temurin=st.booleans(),
            with_dot=st.booleans(),
            seed=st.integers(min_value=0, max_value=10_000),
        )
        def test_property_select_latest_patch_determinism_membership_monotonicity(
            self,
            candidates: list[str],
            is_temurin: bool,
            with_dot: bool,
            seed: int,
        ) -> None:
            if is_temurin:
                prefix = "temurin-25.0." if with_dot else "temurin-25.0"
                extra_higher = "temurin-25.0.999+999.0.LTS"
            else:
                prefix = "3.14." if with_dot else "3.14"
                extra_higher = "3.14.999"
            _assert_select_latest_patch_invariants(candidates, prefix, seed, extra_higher)

        @_HYP_SETTINGS
        @given(
            n_repos=st.integers(min_value=1, max_value=3),
            seed=st.integers(min_value=0, max_value=100_000),
            include_readme=st.booleans(),
        )
        def test_property_tools_audit_idempotency_and_monotonicity(
            self,
            n_repos: int,
            seed: int,
            include_readme: bool,
        ) -> None:
            rng = random.Random(seed)
            repo_specs, oss_specs, bin_links, ignores = _gen_tools_audit_case(rng, n_repos)
            _assert_tools_audit_invariants(repo_specs, oss_specs, bin_links, ignores, include_readme)

        @_HYP_SETTINGS
        @given(
            seed=st.integers(min_value=0, max_value=100_000),
            depth_count=st.integers(min_value=1, max_value=6),
        )
        def test_property_workspace_owner_determinism_and_longest_prefix(
            self,
            seed: int,
            depth_count: int,
        ) -> None:
            rng = random.Random(seed)
            entries, sub_seg = _gen_owner_case(rng, depth_count)
            _assert_workspace_owner_invariants(entries, sub_seg, seed)

    else:  # pragma: no cover - stdlib fallback tested when running plain unittest

        def test_property_tool_versions_roundtrip_idempotency_and_comment_preservation(self) -> None:
            rng = random.Random(20261211)
            for _ in range(_STDLIB_TRIALS):
                lines_spec: list[tuple[str, str]] = []
                for _ in range(rng.randint(0, 12)):
                    kind = rng.choice(("runtime", "oss", "ignore", "comment", "blank"))
                    if kind == "runtime":
                        indent = rng.choice(("", "  ", "\t"))
                        rt = rng.choice(_RUNTIME_NAMES)
                        sep = rng.choice((" ", "  ", "\t"))
                        ver = rng.choice(
                            (
                                f"{rng.randint(1, 25)}.{rng.randint(0, 20)}.{rng.randint(0, 30)}",
                                f"temurin-25.0.{rng.randint(0, 9)}+{rng.randint(1, 50)}.0.LTS",
                                "lts",
                            )
                        )
                        tail = rng.choice(("", "  # pinned", " # 한글 주석"))
                        lines_spec.append(("runtime", f"{indent}{rt}{sep}{ver}{tail}"))
                    elif kind == "oss":
                        dom = rng.choice(("core", "sh", "python", "infra"))
                        name = f"pkg{rng.randint(1, 9)}"
                        lines_spec.append(("oss", f"# @oss {dom} {name} v1.0.0 https://example.invalid/{name}.git"))
                    elif kind == "ignore":
                        chosen = rng.sample(_RUNTIME_NAMES, k=rng.randint(1, 3))
                        lines_spec.append(("ignore", "# @runtime-ignore " + " ".join(chosen)))
                    elif kind == "comment":
                        lines_spec.append(("comment", rng.choice(("# Header", "  # 한글 주석"))))
                    else:
                        lines_spec.append(("blank", rng.choice(("", "   "))))
                target_rt = rng.choice(_RUNTIME_NAMES)
                target_ver = rng.choice(("3.14.11", "temurin-25.0.5+8.0.LTS", "lts", "1.94.0"))
                _assert_tool_versions_invariants(
                    lines_spec,
                    target_rt,
                    target_ver,
                    trailing_newline=rng.choice((True, False)),
                    crlf=rng.choice((True, False)),
                )

        def test_property_select_latest_patch_determinism_membership_monotonicity(self) -> None:
            rng = random.Random(20261212)
            for i in range(_STDLIB_TRIALS):
                is_temurin = bool(i % 2)
                cands: list[str] = []
                for _ in range(rng.randint(0, 20)):
                    pick = rng.randint(0, 6)
                    if pick == 0:
                        cands.append(f"3.14.{rng.randint(0, 40)}")
                    elif pick == 1:
                        cands.append(f"  3.14.{rng.randint(0, 20)}  ")
                    elif pick == 2:
                        cands.append(f"3.14.{rng.randint(0, 40)}rc1")
                    elif pick == 3:
                        sfx = rng.choice(("", ".LTS", ".ea", ".rc"))
                        cands.append(f"temurin-25.0.{rng.randint(0, 15)}+{rng.randint(1, 120)}.0{sfx}")
                    elif pick == 4:
                        cands.append(f"3.15.{rng.randint(0, 10)}")
                    else:
                        cands.append(rng.choice(("corretto-25.0.9", "3.14-dev", "noise", "")))
                if is_temurin:
                    prefix = rng.choice(("temurin-25.0", "temurin-25.0."))
                    extra_higher = "temurin-25.0.999+999.0.LTS"
                else:
                    prefix = rng.choice(("3.14", "3.14."))
                    extra_higher = "3.14.999"
                _assert_select_latest_patch_invariants(cands, prefix, i, extra_higher)

        def test_property_tools_audit_idempotency_and_monotonicity(self) -> None:
            rng = random.Random(20261213)
            for i in range(100):
                repo_specs, oss_specs, bin_links, ignores = _gen_tools_audit_case(rng, rng.randint(1, 3))
                _assert_tools_audit_invariants(repo_specs, oss_specs, bin_links, ignores, bool(i % 2))

        def test_property_workspace_owner_determinism_and_longest_prefix(self) -> None:
            rng = random.Random(20261214)
            for i in range(_STDLIB_TRIALS):
                entries, sub_seg = _gen_owner_case(rng, rng.randint(1, 6))
                _assert_workspace_owner_invariants(entries, sub_seg, i)


def _gen_tools_audit_case(
    rng: random.Random,
    n_repos: int,
) -> tuple[
    list[tuple[str, list[str], list[str], list[str]]],
    list[tuple[str, list[str]]],
    list[tuple[str, str]],
    list[tuple[str, str, str]],
]:
    repo_specs: list[tuple[str, list[str], list[str], list[str]]] = []
    bin_links: list[tuple[str, str]] = []
    ignores: list[tuple[str, str, str]] = []

    for r_idx in range(n_repos):
        rel = f"grp/repo{r_idx}"
        root_execs = [f"r{r_idx}_tool{j}.sh" for j in range(rng.randint(0, 2))]
        if rng.choice((True, False)):
            root_execs.append("gradlew")  # auto-skipped
        bin_execs = [f"b{r_idx}_cmd{j}" for j in range(rng.randint(0, 2))]
        py_scripts = [f"p{r_idx}_cli{j}" for j in range(rng.randint(0, 2))]
        repo_specs.append((rel, root_execs, bin_execs, py_scripts))

        for fname in root_execs:
            if fname == "gradlew":
                continue
            action = rng.choice(("bin", "ignore", "none"))
            if action == "bin":
                bin_links.append((fname.removesuffix(".sh"), f"../{rel}/{fname}"))
            elif action == "ignore":
                ignores.append(("repo", f"{rel}/{fname}", "사유"))

        for fname in bin_execs:
            action = rng.choice(("bin", "ignore", "none"))
            if action == "bin":
                bin_links.append((fname, f"../{rel}/bin/{fname}"))
            elif action == "ignore":
                ignores.append(("repo", f"{rel}/bin/{fname}", "사유"))

        for sname in py_scripts:
            action = rng.choice(("bin", "ignore", "none"))
            if action == "bin":
                bin_links.append((sname, f"../{rel}/.venv/bin/{sname}"))
            elif action == "ignore":
                ignores.append(("pyproject", f"{rel}:{sname}", "사유"))

    oss_specs: list[tuple[str, list[str]]] = []
    for o_idx in range(rng.randint(0, 2)):
        pkg = f"oss{o_idx}"
        bins = [f"oss{o_idx}_bin{j}" for j in range(rng.randint(1, 2))]
        oss_specs.append((pkg, bins))
        for bname in bins:
            action = rng.choice(("bin", "ignore", "none"))
            if action == "bin":
                bin_links.append((bname, f"../opensource/in-use/{pkg}/current/bin/{bname}"))
            elif action == "ignore":
                ignores.append(("oss", bname, "사유"))

    if rng.choice((True, False)):
        ignores.append(("oss", "ghost_stale_entry", "낡은 항목"))

    return repo_specs, oss_specs, bin_links, ignores


def _gen_owner_case(rng: random.Random, count: int) -> tuple[list[tuple[str, str]], str]:
    pool = [
        "alpha",
        "alpha/sub",
        "alpha/sub/leaf",
        "alpha-extra",
        "dev-tools/dt",
        "dev-tools/dt/nested",
        "freeride",
        "freeride/doctree",
        "upkeep",
    ]
    chosen = rng.sample(pool, k=min(count, len(pool)))
    entries = [(rel, rng.choice(_OWNERS)) for rel in chosen]
    sub_seg = rng.choice(("src/main.py", "nested/한글 파일.txt", "dir with space/a.sh"))
    return entries, sub_seg


# ---------------------------------------------------------------------------
# Regression & 2x-Execution Idempotency Tests for Every Executable Program
# ---------------------------------------------------------------------------


class TestBugRegressions(unittest.TestCase):
    def test_duplicate_runtime_lines_converge_and_stay_idempotent(self) -> None:
        raw = (
            "# Header\n"
            "python 3.12.0  # first\n"
            "nodejs lts\n"
            "python 3.13.1\n"
            "# @oss python ruff 0.16.5 https://example.invalid/ruff.git\n"
        )
        u1, old1 = set_runtime_version(raw, "python", "3.14.11")
        self.assertEqual(old1, "3.13.1")
        self.assertEqual(parse_tool_versions_text(u1).runtimes["python"].version, "3.14.11")
        self.assertEqual(sum(1 for ln in u1.splitlines() if ln.startswith("python ")), 1)
        self.assertIn("# @oss python ruff 0.16.5", u1)

        u2, old2 = set_runtime_version(u1, "python", "3.14.11")
        self.assertEqual(u2, u1)
        self.assertEqual(old2, "3.14.11")

    def test_select_latest_patch_tie_break_is_permutation_invariant(self) -> None:
        a = ["temurin-25.0.2+10.0", "temurin-25.0.2+10.0.LTS"]
        b = list(reversed(a))
        self.assertEqual(select_latest_patch(a, "temurin-25.0"), select_latest_patch(b, "temurin-25.0"))
        self.assertEqual(select_latest_patch(a, "temurin-25.0"), "temurin-25.0.2+10.0.LTS")
        self.assertIsNone(select_latest_patch(a, ""))
        self.assertIsNone(select_latest_patch(a, "   "))

    def test_runtime_patch_sync_global_rejects_unknown_runtime_without_touching_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            root = home / "githubs"
            manifest = base / "manifest"
            repo = root / "dev-tools" / "demo"
            global_tv = root / "dev-tools" / "dev-toolchain" / ".tool-versions"
            for d in (home, root, manifest, repo, global_tv.parent):
                d.mkdir(parents=True, exist_ok=True)
            global_tv.write_text("python 3.14.11\n", encoding="utf-8")
            (repo / "app.py").write_text("print(1)\n", encoding="utf-8")
            (manifest / "repos.tsv").write_text("dev-tools/demo\tgit@example:demo.git\tantigravity\n", encoding="utf-8")

            old_env = {k: os.environ.get(k) for k in ("HOME", "WORKSPACE_ROOT", "WORKSPACE_MANIFEST_DIR", "TOOL_VERSIONS_FILE")}
            os.environ.update(
                HOME=str(home),
                WORKSPACE_ROOT=str(root),
                WORKSPACE_MANIFEST_DIR=str(manifest),
                TOOL_VERSIONS_FILE=str(global_tv),
            )
            try:
                rc = runtime_main(["patch", "--sync-global", "nonexistent_lang", "--apply", "--skip-asdf-check"])
                self.assertEqual(rc, 1)
                self.assertFalse((repo / ".tool-versions").exists())
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_tools_audit_handles_trailing_slash_root_and_duplicate_repo_rels(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "githubs"
            repo = root / "dev-tools" / "alpha"
            bin_dir = root / "bin"
            bin_dir.mkdir(parents=True)
            _make_exec(repo / "alpha-cli")
            os.symlink("../dev-tools/alpha/alpha-cli", bin_dir / "alpha-cli")
            ignore_file = Path(td) / "tools-ignore.tsv"
            ignore_file.write_text("# empty\n", encoding="utf-8")

            cands, findings, reg, ign = tools_audit.audit_workspace_bins(
                str(root) + os.sep,
                ["dev-tools/alpha", "dev-tools/alpha"],
                str(ignore_file),
                system_bin_dirs=(),
            )
            self.assertEqual(len(cands), 1)
            self.assertEqual(findings, [])
            self.assertEqual((reg, ign), (1, 0))

    def test_oss_sync_help_reports_dynamic_counts_and_no_stale_48(self) -> None:
        proc = subprocess.run(
            ["sh", str(OSS_SYNC_SH), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertNotIn("48종", proc.stdout)
        self.assertIn("언어 8종", proc.stdout)
        self.assertIn("오픈소스 46종(@oss)", proc.stdout)


class TestExecutableIdempotencyInIsolatedSandboxes(unittest.TestCase):
    def test_oss_sync_full_sync_status_project_2x_idempotent_with_spaces_and_unicode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "공백 작업 공간"
            root = base / "githubs"
            upstream_src = base / "upstream-src"
            upstream_bare = base / "remotes" / "demo-oss.git"
            proj = root / "dev-tools" / "proj 유니코드"
            global_tv = base / ".tool-versions"

            for d in (root, upstream_src, upstream_bare.parent, proj):
                d.mkdir(parents=True, exist_ok=True)

            # Build local bare upstream git repo with bin/ and tag v1.2.3
            _make_exec(upstream_src / "bin" / "demo-oss", "#!/bin/sh\necho v1.2.3\n")
            (upstream_src / "README.md").write_text("demo\n", encoding="utf-8")
            git_env = _clean_git_env()
            _git_run(upstream_src, "init", "-b", "main", env=git_env)
            _git_run(upstream_src, "add", "-A", env=git_env)
            _git_run(upstream_src, "commit", "--no-gpg-sign", "-m", "init", env=git_env)
            _git_run(upstream_src, "tag", "v1.2.3", env=git_env)
            _git_run(base, "clone", "--bare", str(upstream_src), str(upstream_bare), env=git_env)

            # Build local project repo with .git/info/exclude WITHOUT trailing newline!
            _git_run(proj, "init", "-b", "main", env=git_env)
            exclude_file = proj / ".git" / "info" / "exclude"
            exclude_file.write_bytes(b"*.tmp")  # deliberately no trailing newline
            (proj / ".tool-versions").write_text(
                "python 3.14.11\n"
                "# @oss core demo-oss v1.2.3\n",
                encoding="utf-8",
            )

            global_tv.write_text(
                "python 3.14.11\n"
                f"# @oss core demo-oss v1.2.3 {upstream_bare}\n",
                encoding="utf-8",
            )

            run_env = _clean_git_env(
                {
                    "WORKSPACE_ROOT": str(root),
                    "TOOL_VERSIONS_FILE": str(global_tv),
                }
            )

            # 1st sync
            r1 = subprocess.run(["sh", str(OSS_SYNC_SH), "sync"], env=run_env, capture_output=True, text=True, check=False)
            self.assertEqual(r1.returncode, 0, msg=r1.stdout + r1.stderr)
            self.assertFalse((root / "opensource" / "to-study").exists())
            self.assertTrue((root / "opensource" / "in-use" / "demo-oss" / "bundles" / "v1.2.3.bundle").is_file())
            self.assertTrue((root / "opensource" / "in-use" / "demo-oss" / "v1.2.3" / "bin" / "demo-oss").is_file())
            self.assertEqual(os.readlink(root / "opensource" / "in-use" / "demo-oss" / "current"), "v1.2.3")
            self.assertTrue((proj / ".opensource" / "demo-oss").is_symlink())
            self.assertEqual(exclude_file.read_text(encoding="utf-8").splitlines(), ["*.tmp", ".opensource/"])
            snap1 = _snapshot_tree(root)

            # 2nd sync must be 100% idempotent
            r2 = subprocess.run(["sh", str(OSS_SYNC_SH), "sync"], env=run_env, capture_output=True, text=True, check=False)
            self.assertEqual(r2.returncode, 0, msg=r2.stdout + r2.stderr)
            self.assertEqual(_snapshot_tree(root), snap1)
            self.assertEqual(exclude_file.read_text(encoding="utf-8").splitlines(), ["*.tmp", ".opensource/"])

            # status / current / project (including leading '-' filter!) 2x idempotent
            s1 = subprocess.run(["sh", str(OSS_SYNC_SH), "status"], env=run_env, capture_output=True, text=True, check=False)
            s2 = subprocess.run(["sh", str(OSS_SYNC_SH), "status"], env=run_env, capture_output=True, text=True, check=False)
            self.assertEqual((s1.returncode, s1.stdout), (0, s2.stdout))
            self.assertIn("OK:bundle+ref", s1.stdout)

            p1 = subprocess.run(["sh", str(OSS_SYNC_SH), "project", "유니코드"], env=run_env, capture_output=True, text=True, check=False)
            p2 = subprocess.run(["sh", str(OSS_SYNC_SH), "project", "유니코드"], env=run_env, capture_output=True, text=True, check=False)
            self.assertEqual((p1.returncode, p1.stdout), (0, p2.stdout))
            self.assertIn("proj 유니코드", p1.stdout)

            # Filter starting with '-' must not fail grep as an option
            p_dash = subprocess.run(["sh", str(OSS_SYNC_SH), "project", "-not-an-option"], env=run_env, capture_output=True, text=True, check=False)
            self.assertEqual(p_dash.returncode, 0, msg=p_dash.stderr)

            # Unknown subcommand exits 1 cleanly
            bad = subprocess.run(["sh", str(OSS_SYNC_SH), "bogus-subcmd"], env=run_env, capture_output=True, text=True, check=False)
            self.assertEqual(bad.returncode, 1)

    def test_runtime_patch_apply_2x_idempotent_no_temp_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            root = home / "githubs"
            manifest = base / "manifest"
            repo = root / "dev-tools" / "sample"
            global_tv = root / "dev-tools" / "dev-toolchain" / ".tool-versions"
            for d in (home, root, manifest, repo, global_tv.parent):
                d.mkdir(parents=True, exist_ok=True)
            global_tv.write_text("python 3.14.11\nuv 0.12.9\n", encoding="utf-8")
            (repo / "pyproject.toml").write_text('[project]\nname = "sample"\n', encoding="utf-8")
            (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            (repo / ".tool-versions").write_text(
                "# keep header\npython 3.12.13 # inline\n# @oss python ruff 0.16.5\n",
                encoding="utf-8",
            )
            (manifest / "repos.tsv").write_text("dev-tools/sample\tgit@example:s.git\tantigravity\n", encoding="utf-8")

            env = _clean_git_env(
                {
                    "HOME": str(home),
                    "WORKSPACE_ROOT": str(root),
                    "WORKSPACE_MANIFEST_DIR": str(manifest),
                    "TOOL_VERSIONS_FILE": str(global_tv),
                }
            )
            cmd = [
                sys.executable,
                str(SCRIPTS_DIR / "runtime"),
                "patch",
                "--sync-global",
                "--apply",
                "--skip-asdf-check",
                "--format",
                "json",
            ]
            r1 = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r1.returncode, 0, msg=r1.stdout + r1.stderr)
            tv_after_1 = (repo / ".tool-versions").read_bytes()
            snap_1 = _snapshot_tree(repo)
            self.assertEqual(
                tv_after_1.decode("utf-8"),
                "# keep header\npython 3.14.11 # inline\nuv 0.12.9\n# @oss python ruff 0.16.5\n",
            )

            # 2nd apply must be pure noop, byte-identical, no temp files leaked
            r2 = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r2.returncode, 0, msg=r2.stdout + r2.stderr)
            self.assertEqual((repo / ".tool-versions").read_bytes(), tv_after_1)
            self.assertEqual(_snapshot_tree(repo), snap_1)
            self.assertEqual([p for p in repo.iterdir() if ".tmp." in p.name], [])

    def test_shell_env_configure_and_clean_2x_idempotent_preserving_backup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td) / "home 공백"
            fake_home.mkdir()
            rc_file = fake_home / ".zshrc"
            report_file = Path(td) / "report.log"
            # No trailing newline on pre-existing user content!
            rc_file.write_bytes(b'export USER_CUSTOM="keep-me"')

            env = dict(os.environ)
            env.update(
                HOME=str(fake_home),
                SHELL="/bin/zsh",
                DRY_RUN="false",
                LT_REPORT_FILE=str(report_file),
            )

            # 04_configure_shell_env.sh twice -> byte-identical .zshrc
            c1 = subprocess.run(["sh", str(CONFIGURE_ENV_SH)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(c1.returncode, 0, msg=c1.stdout + c1.stderr)
            after_cfg_1 = rc_file.read_bytes()
            self.assertIn(b'export USER_CUSTOM="keep-me"\n', after_cfg_1)

            c2 = subprocess.run(["sh", str(CONFIGURE_ENV_SH)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(c2.returncode, 0, msg=c2.stdout + c2.stderr)
            self.assertEqual(rc_file.read_bytes(), after_cfg_1)

            # 03_clean_env_vars.sh twice -> Run 1 cleans & saves .bak; Run 2 preserves BOTH .zshrc and .zshrc.bak!
            u1 = subprocess.run(["sh", str(CLEAN_ENV_SH)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(u1.returncode, 0, msg=u1.stdout + u1.stderr)
            after_clean_1 = rc_file.read_bytes()
            bak_1 = (fake_home / ".zshrc.bak").read_bytes()
            report_after_1 = report_file.read_bytes()
            self.assertEqual(bak_1, after_cfg_1)
            self.assertIn(b"USER_CUSTOM", after_clean_1)
            self.assertNotIn(b"ASDF_DATA_DIR", after_clean_1)

            u2 = subprocess.run(["sh", str(CLEAN_ENV_SH)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(u2.returncode, 0, msg=u2.stdout + u2.stderr)
            self.assertEqual(rc_file.read_bytes(), after_clean_1)
            self.assertEqual((fake_home / ".zshrc.bak").read_bytes(), bak_1)
            self.assertEqual(report_file.read_bytes(), report_after_1)

    def test_lib_sh_ensure_build_flags_and_prepend_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "bin"
            _make_exec(
                fake_bin / "brew",
                '#!/bin/sh\nif [ "$1" = "--prefix" ]; then shift; for p in "$@"; do echo "/fake/opt/$p"; done; fi\n',
            )
            fresh_rc = Path(td) / "fresh.rc"
            script = (
                f'. "{LIB_SH}"\n'
                f'PATH="{fake_bin}:/usr/bin:/bin"\n'
                "ensure_build_flags\n"
                'p1="$PATH"\n'
                "ensure_build_flags\n"
                'p2="$PATH"\n'
                '[ "$p1" = "$p2" ] || { echo "PATH grew: $p1 vs $p2" >&2; exit 1; }\n'
                f'prepend_env_var "{fresh_rc}" "MY_KEY" "export MY_KEY=1"\n'
                f'prepend_env_var "{fresh_rc}" "MY_KEY" "export MY_KEY=1"\n'
                f'count="$(grep -c "MY_KEY" "{fresh_rc}")"\n'
                '[ "$count" -eq 1 ] || { echo "Expected 1 line, got $count" >&2; exit 1; }\n'
            )
            r = subprocess.run(["sh", "-eu", "-c", script], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, msg=r.stdout + r.stderr)

    def test_check_hardcoded_paths_2x_idempotent_and_unicode_space_filenames(self) -> None:
        r1 = subprocess.run(["sh", str(HARDCODED_LINT_SH)], cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
        r2 = subprocess.run(["sh", str(HARDCODED_LINT_SH)], cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
        self.assertEqual((r1.returncode, r1.stdout), (0, r2.stdout))

        with tempfile.TemporaryDirectory() as td:
            clean_file = Path(td) / "깨끗한 파일.sh"
            clean_file.write_text("# comment mentioning /opt/homebrew and ~/.asdf\necho ok\n", encoding="utf-8")
            bad_file = Path(td) / "위반 파일.sh"
            bad_file.write_text('echo "/opt/homebrew/bin/brew"\n', encoding="utf-8")

            ok_res = subprocess.run(["sh", str(HARDCODED_LINT_SH), str(clean_file)], capture_output=True, text=True, check=False)
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stderr)

            bad_res1 = subprocess.run(["sh", str(HARDCODED_LINT_SH), str(bad_file)], capture_output=True, text=True, check=False)
            bad_res2 = subprocess.run(["sh", str(HARDCODED_LINT_SH), str(bad_file)], capture_output=True, text=True, check=False)
            self.assertEqual(bad_res1.returncode, 1)
            self.assertEqual((bad_res1.returncode, bad_res1.stderr), (bad_res2.returncode, bad_res2.stderr))

    def test_install_and_uninstall_dry_run_2x_idempotent_no_lock_or_file_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fake_home = base / "home"
            fake_home.mkdir()
            fake_bin = base / "fakebin"
            _make_exec(
                fake_bin / "brew",
                '#!/bin/sh\nif [ "$1" = "--prefix" ]; then shift; for p in "$@"; do echo "/fake/opt/$p"; done; fi\nexit 0\n',
            )
            _make_exec(fake_bin / "asdf", '#!/bin/sh\nif [ "$1" = "version" ]; then echo "v0.20.0"; fi\nexit 0\n')
            lock_dir = base / "lt.lock"
            report_file = base / "report.log"
            prior_file = base / "prior.state"
            asdf_dir = base / "asdf-data"

            env = dict(os.environ)
            env.update(
                HOME=str(fake_home),
                SHELL="/bin/zsh",
                PATH=f"{fake_bin}:/usr/bin:/bin",
                ASDF_DATA_DIR=str(asdf_dir),
                LT_LOCK_DIR=str(lock_dir),
                LT_REPORT_FILE=str(report_file),
                LT_PRIOR_STATE_FILE=str(prior_file),
            )

            before_home = _snapshot_tree(fake_home)
            i1 = subprocess.run(
                ["sh", str(INSTALL_SH), "--all", "--yes", "--dry-run"],
                env=env,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                capture_output=True,
                text=True,
                check=False,
            )
            i2 = subprocess.run(
                ["sh", str(INSTALL_SH), "--all", "--yes", "--dry-run"],
                env=env,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(i1.returncode, 0, msg=i1.stdout + i1.stderr)
            self.assertEqual((i1.returncode, i1.stdout), (i2.returncode, i2.stdout))
            self.assertFalse(lock_dir.exists())
            self.assertFalse(report_file.exists())
            self.assertFalse(prior_file.exists())
            self.assertEqual(_snapshot_tree(fake_home), before_home)

            u1 = subprocess.run(
                ["sh", str(UNINSTALL_SH), "--yes", "--dry-run"],
                env=env,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                capture_output=True,
                text=True,
                check=False,
            )
            u2 = subprocess.run(
                ["sh", str(UNINSTALL_SH), "--yes", "--dry-run"],
                env=env,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(u1.returncode, 0, msg=u1.stdout + u1.stderr)
            self.assertEqual((u1.returncode, u1.stdout), (u2.returncode, u2.stdout))
            self.assertFalse(lock_dir.exists())
            self.assertEqual(_snapshot_tree(fake_home), before_home)

    def test_workspace_capture_link_bootstrap_2x_idempotent_with_unicode_and_spaces(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            root = home / "githubs"
            manifest = base / "manifest"
            src = base / "src" / "repo 한글"
            bare = base / "remotes" / "repo-han.git"
            for d in (home, root, manifest, src, bare.parent):
                d.mkdir(parents=True, exist_ok=True)

            git_env = _clean_git_env()
            (src / "README.md").write_text("hi\n", encoding="utf-8")
            _make_exec(src / "my tool.sh")
            _git_run(src, "init", "-b", "main", env=git_env)
            _git_run(src, "add", "-A", env=git_env)
            _git_run(src, "commit", "--no-gpg-sign", "-m", "init", env=git_env)
            _git_run(base, "clone", "--bare", str(src), str(bare), env=git_env)

            dest = root / "dev-tools" / "repo 한글"
            dest.parent.mkdir(parents=True, exist_ok=True)
            _git_run(base, "clone", str(bare), str(dest), env=git_env)
            (root / "bin").mkdir(exist_ok=True)
            os.symlink("../dev-tools/repo 한글/my tool.sh", root / "bin" / "my-tool")

            env = _clean_git_env(
                {
                    "HOME": str(home),
                    "WORKSPACE_ROOT": str(root),
                    "WORKSPACE_MANIFEST_DIR": str(manifest),
                    "WORKSPACE_OWNER_PATTERNS": str(base / "remotes") + "/",
                }
            )
            # capture 2x
            c1 = subprocess.run([sys.executable, str(SCRIPTS_DIR / "workspace.py"), "capture"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(c1.returncode, 0, msg=c1.stdout + c1.stderr)
            repos_1 = (manifest / "repos.tsv").read_bytes()
            links_1 = (manifest / "links.tsv").read_bytes()
            c2 = subprocess.run([sys.executable, str(SCRIPTS_DIR / "workspace.py"), "capture"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(c2.returncode, 0, msg=c2.stdout + c2.stderr)
            self.assertEqual((manifest / "repos.tsv").read_bytes(), repos_1)
            self.assertEqual((manifest / "links.tsv").read_bytes(), links_1)
            self.assertEqual([p for p in manifest.iterdir() if p.name.endswith(".tmp")], [])

            # bootstrap 2x (after removing link)
            os.unlink(root / "bin" / "my-tool")
            b1 = subprocess.run([sys.executable, str(SCRIPTS_DIR / "workspace.py"), "bootstrap"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(b1.returncode, 0, msg=b1.stdout + b1.stderr)
            snap1 = _snapshot_tree(root)
            b2 = subprocess.run([sys.executable, str(SCRIPTS_DIR / "workspace.py"), "bootstrap"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(b2.returncode, 0, msg=b2.stdout + b2.stderr)
            self.assertEqual(_snapshot_tree(root), snap1)

    def test_corrupt_inputs_fail_gracefully_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            manifest = base / "manifest"
            manifest.mkdir()
            (manifest / "repos.tsv").write_text("bad_line_without_tabs\n", encoding="utf-8")
            env = _clean_git_env({"WORKSPACE_ROOT": str(base), "WORKSPACE_MANIFEST_DIR": str(manifest)})
            r = subprocess.run([sys.executable, str(SCRIPTS_DIR / "workspace.py"), "status"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 2)
            self.assertNotIn("Traceback", r.stderr)

            # Corrupt pyproject.toml must not crash tools_audit
            repo = base / "broken_repo"
            repo.mkdir()
            (repo / "pyproject.toml").write_text("[project\n broken = = =\n", encoding="utf-8")
            ignore_file = manifest / "tools-ignore.tsv"
            ignore_file.write_text("# empty\n", encoding="utf-8")
            cands, findings, reg, ign = tools_audit.audit_workspace_bins(
                str(base), ["broken_repo"], str(ignore_file), system_bin_dirs=()
            )
            self.assertEqual((cands, findings, reg, ign), ([], [], 0, 0))


if __name__ == "__main__":
    unittest.main()

# ---
# title: test_round4_shell_guards
# description: oss_sync.sh·install.sh·uninstall.sh·scripts/lib/*.sh 9대 쉘 보안·격리·시그널 가드 변이 살상 회귀 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] Round 4 쉘 변이 감사에서 적발된 9대 비등가 쉘 가드 생존자(SH02 프로젝트 @oss 경로 순회,
#   SH06 심링크 저장소 스킵, SH08 global @oss bin 심링크, SH10 WORKDIR 0700, SH11 LT_ALLOW_TTY_PROMPT=1,
#   SH13 _lt_terminate_child SIGKILL 에스컬레이션, SH14 prepend_env_var 신규 rc 0644,
#   SH15 version_cache sentinel_dir 0700, SH17 ensure_build_flags set -f)를 결정론적으로 봉인한다.
#   참고 도서·표준: Papadakis et al. Mutation Testing Advances(DOI: 10.1016/bs.adcom.2018.03.015),
#   CWE-22(Path Traversal), CWE-88, POSIX.1-2024 Signals, ISO/IEC/IEEE 29119-4:2021, 테스트 주도 개발(Kent Beck).
# [동작] 입력: 격리 임시 디렉터리·로컬 bare git 저장소·스텁 brew/asdf/mktemp →
#   처리: 각 쉘 스크립트·라이브러리 함수를 실제 /bin/sh 로 실행 → 출력: 보안·권한·시그널 계약 단언
# [확인] `python3 -B -m unittest tests/test_round4_shell_guards.py` 로 검증한다.
# [한계] 네트워크나 실제 시스템 brew/asdf 를 호출하지 않고 로컬 스텁과 임시 디렉터리만 사용한다.
"""Regression tests killing all 9 surviving shell security, isolation, and signal guards."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
INSTALL_SH = REPO_ROOT / "install.sh"
UNINSTALL_SH = REPO_ROOT / "uninstall.sh"
LIB_SH = SCRIPTS_DIR / "lib.sh"
OSS_SYNC_SH = SCRIPTS_DIR / "oss_sync.sh"


def _write_executable(file_path: Path, body: str) -> Path:
    file_path.write_text(body, encoding="utf-8")
    file_path.chmod(file_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return file_path


def _create_bare_oss_repo(base_dir: Path, *, tag_name: str = "v1.0.0") -> Path:
    source_dir = base_dir / "oss-src"
    bin_dir = source_dir / "bin"
    bin_dir.mkdir(parents=True)
    _write_executable(bin_dir / "demo-tool", "#!/bin/sh\necho demo\n")
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    for command in (
        ["git", "-C", str(source_dir), "init", "-q"],
        ["git", "-C", str(source_dir), "add", "-A"],
        ["git", "-C", str(source_dir), "commit", "--no-gpg-sign", "-qm", "init"],
        ["git", "-C", str(source_dir), "tag", "--no-sign", tag_name],
    ):
        subprocess.run(command, env=git_env, check=True, capture_output=True)
    bare_dir = base_dir / "oss-bare.git"
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(source_dir), str(bare_dir)],
        check=True,
        capture_output=True,
    )
    return bare_dir


def _create_pinned_fixture_bare_repo(
    base_dir: Path,
    *,
    install_body: str,
    uninstall_body: str,
) -> tuple[Path, str]:
    source_dir = base_dir / "fixture-src"
    (source_dir / "scripts" / "install").mkdir(parents=True)
    (source_dir / "scripts" / "uninstall").mkdir(parents=True)
    _write_executable(source_dir / "scripts" / "install" / "main.sh", install_body)
    _write_executable(source_dir / "scripts" / "uninstall" / "main.sh", uninstall_body)
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    for command in (
        ["git", "-C", str(source_dir), "init", "-q"],
        ["git", "-C", str(source_dir), "add", "-A"],
        ["git", "-C", str(source_dir), "commit", "--no-gpg-sign", "-qm", "init"],
    ):
        subprocess.run(command, env=git_env, check=True, capture_output=True)
    commit_sha = subprocess.check_output(
        ["git", "-C", str(source_dir), "rev-parse", "HEAD"], text=True
    ).strip()
    bare_dir = base_dir / "fixture-bare.git"
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(source_dir), str(bare_dir)],
        check=True,
        capture_output=True,
    )
    return bare_dir, commit_sha


class TestRound4ShellGuards(unittest.TestCase):  # ---- 1
    """Kill all 9 surviving shell security, isolation, permission, and signal guards."""

    def test_sh02_oss_sync_rejects_project_traversal_name_and_ref(self) -> None:
        """SH02: project-local # @oss traversal in name or ref fails closed without escaping .opensource/."""
        for directive in ("# @oss tool ../escape v1.0.0\n", "# @oss tool demopkg ../ref\n"):
            with tempfile.TemporaryDirectory() as temp_dir:
                base_dir = Path(temp_dir)
                bare_repo = _create_bare_oss_repo(base_dir)
                workspace_root = base_dir / "githubs"
                manifest_dir = base_dir / "manifest"
                project_dir = workspace_root / "dev-tools" / "proj-a"
                for directory in (workspace_root, manifest_dir, project_dir):
                    directory.mkdir(parents=True, exist_ok=True)
                global_tv = base_dir / "global.tool-versions"
                global_tv.write_text(f"# @oss tool demopkg v1.0.0 file://{bare_repo}\n", encoding="utf-8")
                (manifest_dir / "repos.tsv").write_text(
                    "dev-tools/proj-a\tgit@example.com:a.git\tantigravity\n", encoding="utf-8"
                )
                (project_dir / ".tool-versions").write_text(directive, encoding="utf-8")
                env_vars = {
                    **os.environ,
                    "WORKSPACE_ROOT": str(workspace_root),
                    "WORKSPACE_MANIFEST_DIR": str(manifest_dir),
                    "TOOL_VERSIONS_FILE": str(global_tv),
                }
                sync_result = subprocess.run(
                    ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                    env=env_vars,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertNotEqual(sync_result.returncode, 0, f"Expected failure for {directive!r}")
                self.assertFalse((project_dir / "escape").exists())
                self.assertFalse(os.path.lexists(project_dir / "escape"))

    def test_sh06_and_sh08_oss_sync_skips_symlink_repo_and_creates_pkg_bin_link(self) -> None:
        """SH06: find_local_files skips symlinked repo dirs; SH08: global sync links pkg/bin -> current/bin."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            bare_repo = _create_bare_oss_repo(base_dir)
            workspace_root = base_dir / "githubs"
            manifest_dir = base_dir / "manifest"
            real_outside = base_dir / "outside-repo"
            for directory in (workspace_root / "dev-tools", manifest_dir, real_outside):
                directory.mkdir(parents=True, exist_ok=True)
            (real_outside / ".tool-versions").write_text("python 3.12.13\n", encoding="utf-8")
            os.symlink(str(real_outside), workspace_root / "dev-tools" / "symlink-repo")
            (manifest_dir / "repos.tsv").write_text(
                "dev-tools/symlink-repo\tgit@example.com:s.git\tantigravity\n", encoding="utf-8"
            )
            global_tv = base_dir / "global.tool-versions"
            global_tv.write_text(f"# @oss tool demopkg v1.0.0 file://{bare_repo}\n", encoding="utf-8")
            env_vars = {
                **os.environ,
                "WORKSPACE_ROOT": str(workspace_root),
                "WORKSPACE_MANIFEST_DIR": str(manifest_dir),
                "TOOL_VERSIONS_FILE": str(global_tv),
            }
            status_result = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "status"],
                env=env_vars,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(status_result.returncode, 0, status_result.stderr)
            self.assertNotIn("symlink-repo", status_result.stdout)

            sync_result = subprocess.run(
                ["/bin/sh", str(OSS_SYNC_SH), "sync"],
                env=env_vars,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(sync_result.returncode, 0, sync_result.stderr)
            pkg_bin_link = workspace_root / "opensource" / "in-use" / "demopkg" / "bin"
            self.assertTrue(pkg_bin_link.is_symlink())
            self.assertEqual(os.readlink(pkg_bin_link), "current/bin")
            self.assertTrue((pkg_bin_link / "demo-tool").is_file())

    def test_sh13_and_sh14_sigkill_escalation_and_fresh_profile_0644(self) -> None:
        """SH13: run_phase escalates to SIGKILL on SIGTERM-ignoring child; SH14: fresh rc mode 0644."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            phase_file = base_dir / "stubborn.sh"
            phase_file.write_text('trap "" TERM\nexec >/dev/null 2>&1\nsleep 12\n', encoding="utf-8")
            start_time = time.monotonic()
            signal_result = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    (
                        f'. "{LIB_SH}"\n'
                        f'run_phase "{phase_file}" &\n'
                        "child_runner=$!\n"
                        "sleep 0.4\n"
                        'kill -TERM "$child_runner"\n'
                        'wait "$child_runner"\n'
                        'exit "$?"\n'
                    ),
                ],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            self.assertEqual(signal_result.returncode, 143)
            self.assertLess(time.monotonic() - start_time, 5.0)

            fresh_profile = base_dir / "fresh.zshrc"
            profile_result = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    f'. "{LIB_SH}"\nDRY_RUN=false\nprepend_env_var "{fresh_profile}" "MARKER" "export MARKER=1"\n',
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(profile_result.returncode, 0, profile_result.stderr)
            self.assertEqual(stat.S_IMODE(fresh_profile.stat().st_mode), 0o644)

    def test_sh15_and_sh17_sentinel_0700_and_ensure_build_flags_noglob(self) -> None:
        """SH15: version_cache sentinel_dir gets mode 0700; SH17: ensure_build_flags disables globbing."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            xdg_cache = base_dir / "xdg-cache"
            fake_bin = base_dir / "fake-bin"
            fake_bin.mkdir()
            _write_executable(fake_bin / "asdf", "#!/bin/sh\nexit 1\n")
            _write_executable(fake_bin / "curl", "#!/bin/sh\nexit 1\n")
            cache_env = {
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                "XDG_CACHE_HOME": str(xdg_cache),
                "HOME": str(base_dir),
            }
            cache_result = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    f'. "{LIB_SH}"\nlt_resolve_version_list python || true\nlt_xdg_cache_dir\n',
                ],
                env=cache_env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(cache_result.returncode, 0, cache_result.stderr)
            sentinel_dir = Path(cache_result.stdout.strip().splitlines()[-1])
            self.assertTrue(sentinel_dir.is_dir(), f"Missing sentinel_dir {sentinel_dir}")
            self.assertEqual(stat.S_IMODE(sentinel_dir.stat().st_mode), 0o700)

            glob_dir = base_dir / "glob-box"
            glob_dir.mkdir()
            (glob_dir / "alpha").mkdir()
            (glob_dir / "beta").mkdir()
            _write_executable(
                fake_bin / "brew",
                (
                    "#!/bin/sh\n"
                    'if [ "$1" = "--prefix" ] && [ "$#" -gt 1 ]; then\n'
                    f'  printf "%s\\n%s\\n%s\\n%s\\n" "{glob_dir}/*" "{glob_dir}/r" "{glob_dir}/s" "{glob_dir}/z"\n'
                    "  exit 0\n"
                    "fi\n"
                    f'echo "{glob_dir}"\n'
                ),
            )
            glob_result = subprocess.run(
                ["/bin/sh", "-c", f'. "{LIB_SH}"\nensure_build_flags\nprintf "%s\\n" "$LDFLAGS"\n'],
                env={"PATH": f"{fake_bin}:{os.environ.get('PATH', '')}", "HOME": str(base_dir)},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(glob_result.returncode, 0, glob_result.stderr)
            self.assertIn(f"-L{glob_dir}/*/lib", glob_result.stdout)
            self.assertNotIn("alpha", glob_result.stdout)

    def test_sh10_and_sh11_install_workdir_0700_and_uninstall_tty_prompt_export(self) -> None:
        """SH10: install.sh enforces 0700 on WORKDIR; SH11: uninstall.sh exports LT_ALLOW_TTY_PROMPT=1."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            bare_repo, commit_sha = _create_pinned_fixture_bare_repo(
                base_dir,
                install_body=(
                    "#!/bin/sh\n"
                    'workdir="$(cd "$(dirname "$0")/../../.." && pwd)"\n'
                    'mode="$(stat -f "%Lp" "$workdir" 2>/dev/null || stat -c "%a" "$workdir")"\n'
                    'printf "WORKDIR_MODE=%s\\n" "$mode"\n'
                ),
                uninstall_body=(
                    "#!/bin/sh\n"
                    'printf "ALLOW_TTY=%s\\n" "${LT_ALLOW_TTY_PROMPT:-unset}"\n'
                ),
            )
            # Wrap mktemp so -d creates 0755 initially — only install.sh's explicit chmod 700 fixes it!
            wrap_bin = base_dir / "wrap-bin"
            wrap_bin.mkdir()
            real_mktemp = subprocess.check_output(["/usr/bin/which", "mktemp"], text=True).strip()
            _write_executable(
                wrap_bin / "mktemp",
                (
                    "#!/bin/sh\n"
                    f'out="$("{real_mktemp}" "$@")"\n'
                    'chmod 755 "$out" 2>/dev/null || true\n'
                    'printf "%s\\n" "$out"\n'
                ),
            )
            common_env = {
                "PATH": f"{wrap_bin}:{os.environ.get('PATH', '')}",
                "LANGTOOLCHAIN_REPO_URL": f"file://{bare_repo}",
                "LANGTOOLCHAIN_BRANCH": commit_sha,
            }

            install_result = subprocess.run(
                ["/bin/sh", "-s", "--", "--dry-run"],
                input=INSTALL_SH.read_text(encoding="utf-8"),
                env=common_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(install_result.returncode, 0, install_result.stderr)
            self.assertIn("WORKDIR_MODE=700", install_result.stdout)

            uninstall_result = subprocess.run(
                ["/bin/sh", "-s", "--", "--dry-run"],
                input=UNINSTALL_SH.read_text(encoding="utf-8"),
                env=common_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(uninstall_result.returncode, 0, uninstall_result.stderr)
            self.assertIn("ALLOW_TTY=1", uninstall_result.stdout)


if __name__ == "__main__":
    unittest.main()

# ======== 노트 ========
# 1 Round 4 쉘 보안·격리·시그널 9대 가드 회귀 봉인
#   설명: oss_sync.sh(SH02/06/08), install.sh(SH10), uninstall.sh(SH11),
#   lock_and_proc.sh(SH13), env_rc.sh(SH14), version_cache.sh(SH15), core.sh(SH17)의
#   각 보안·권한·시그널 가드를 실제 /bin/sh 실행으로 검증해 변이 생존을 차단한다.
#   관련: scripts/oss_sync.sh, install.sh, uninstall.sh, scripts/lib/
#   개념: Mutation Testing, CWE-22, POSIX Signals

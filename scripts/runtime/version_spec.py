# ---
# title: version_spec
# description: I/O 0% 순수 도메인 SemVer·JDK 벤더 버전 값 객체(ParsedVersion) 및 패치 선택 엔진
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-12'
# updated_date: '2026-12-12'
# ---
# [왜] 기존 resolver.py 는 순수 버전 정렬 로직과 asdf 서브프로세스 I/O 가 결합되어 있었고,
#   프리릴리스·빈 `latest:` 리터럴 통과와 선행 `-`/제어문자/NUL/메타문자 버전 스펙 허용(CWE-88) 결함이 있었다.
#   블라디미르 코리코프(유닛 테스팅 Ch.7 Humble Object), 최범균(도메인 주도 개발 시작하기 Value Object),
#   톰 롱(굳코드 배드코드 Ch.4 입력 방벽), 스티브 맥코넬(Code Complete 2 Ch.8), OWASP ASVS v5.0,
#   CWE-88(https://cwe.mitre.org/data/definitions/88.html), SemVer 2.0.0 §9에 근거해 보강한다.
# [동작] 입력: 후보 버전 목록 및 접두사·스펙 문자열 → 처리: 정규식 프리릴리스 필터링, 가변 길이 숫자 코어
#   정규화 및 결정론적 정렬 → 출력: ParsedVersion 또는 최고 안정 패치 문자열
# [확인] tests/test_runtime.py, tests/test_idempotency_and_properties.py, tests/test_advanced_quality.py
#   (test_mutation_version_spec_ge_85_percent,
#   test_mt01_and_mt02_permutation_and_prerelease_noise_invariance)로 검증한다.
# [한계] I/O 와 외부 프로세스 호출이 전혀 없는 순수 계산 모듈이다.
"""Pure-domain SemVer and vendor JDK version parser and stable patch selector (zero I/O)."""

from __future__ import annotations

import re
from typing import NamedTuple

from .errors import VersionResolveError

_VERSION_TOKEN_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9_-]*-)?"
    r"(\d+(?:\.\d+)*)"
    r"(?:\+([0-9]+(?:\.[0-9]+)*)(?:\.([A-Za-z0-9_-]+))?)?$"
)
_PRERELEASE_SUFFIX_RE = re.compile(
    r"^(?:a|b|rc|alpha|beta|pre|preview|ea|dev|snapshot|nightly)[0-9]*$",
    re.IGNORECASE,
)
_SUFFIX_TOKEN_SPLIT_RE = re.compile(r"[-_]+")
_VALID_SPEC_TOKEN_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:+-]*(?:\.\*)?\Z")
_VALID_LATEST_TAIL_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_SEMVER_CORE_PARTS = 3


class ParsedVersion(NamedTuple):
    """Comparable parsed version value object preserving 3-tuple compatibility."""

    vendor: str
    core_nums: tuple[int, ...]
    build_nums: tuple[int, ...]


def is_prerelease_suffix(suffix: str) -> bool:
    """Return True when any `-`/`_`-delimited token in build suffix marks a prerelease."""
    cleaned = suffix.strip()
    if not cleaned:
        return False
    return any(  # ---- 1
        _PRERELEASE_SUFFIX_RE.match(token)
        for token in _SUFFIX_TOKEN_SPLIT_RE.split(cleaned)
        if token
    )


def parse_sortable_version(raw_version: str) -> ParsedVersion | None:
    """Parse SemVer, 4-part/major-only JDK, or vendor-prefixed versions, rejecting prereleases."""
    version_match = _VERSION_TOKEN_RE.match(raw_version.strip())
    if not version_match:
        return None
    vendor = version_match.group(1) or ""
    raw_core = version_match.group(2)
    build_raw = version_match.group(3) or ""
    suffix = version_match.group(4) or ""
    if is_prerelease_suffix(suffix):
        return None

    core_parts = [int(segment) for segment in raw_core.split(".")]
    while len(core_parts) < _SEMVER_CORE_PARTS:  # ---- 2
        core_parts.append(0)
    build_nums = (
        tuple(int(build_segment) for build_segment in build_raw.split(".")) if build_raw else ()
    )
    return ParsedVersion(vendor=vendor, core_nums=tuple(core_parts), build_nums=build_nums)


def select_latest_patch(candidates: list[str], prefix_spec: str) -> str | None:
    """Select highest stable patch matching SemVer ('3.14') or vendor prefix ('temurin-25.0')."""
    cleaned_prefix = prefix_spec.strip()
    if not cleaned_prefix:
        return None
    prefix = cleaned_prefix if cleaned_prefix.endswith(".") else cleaned_prefix + "."
    required_vendor = ""
    if "-" in prefix:
        last_hyphen_index = prefix.rfind("-")
        required_vendor = prefix[: last_hyphen_index + 1]

    matched: list[tuple[tuple[int, ...], tuple[int, ...], str]] = []
    for raw_candidate in candidates:
        candidate_version = raw_candidate.strip()
        if not candidate_version.startswith(prefix):
            continue
        parsed = parse_sortable_version(candidate_version)
        if parsed is None or parsed.vendor != required_vendor:
            continue
        matched.append((parsed.core_nums, parsed.build_nums, candidate_version))

    if not matched:
        return None
    matched.sort(key=lambda item: (item[0], item[1], item[2]))
    return matched[-1][2]


def _parse_wildcard_spec(cleaned: str, raw_spec: str) -> tuple[str, str] | None:
    if cleaned.endswith((".x", ".*")):
        prefix = cleaned[:-1]
        if not prefix or prefix == "." or "*" in prefix or ":" in prefix:
            raise VersionResolveError(f"유효하지 않은 와일드카드 버전 스펙입니다: {raw_spec!r}")
        return "wildcard", prefix
    if cleaned.startswith("latest:"):
        tail = cleaned[len("latest:") :].strip()
        if not tail or not _VALID_LATEST_TAIL_RE.match(tail) or ".." in tail:
            raise VersionResolveError(
                "`latest:` 뒤에 유효한 버전 접두사(예: latest:3.14)를 지정해야 합니다"
            )
        normalized_prefix = tail if tail.endswith(".") else tail + "."
        return "wildcard", normalized_prefix
    if "*" in cleaned:
        raise VersionResolveError(f"유효하지 않은 와일드카드 버전 스펙입니다: {raw_spec!r}")
    return None


def parse_version_spec_intent(spec: str) -> tuple[str, str]:
    """Classify a user version spec into ('global'|'wildcard'|'exact', normalized_value)."""
    if any(forbidden in spec for forbidden in ("\n", "\r", "\x00")):
        raise VersionResolveError(f"유효하지 않은 버전 스펙입니다(개행·제어문자 금지): {spec!r}")
    cleaned = spec.strip()
    if not cleaned:
        raise VersionResolveError("목표 버전 스펙이 비어 있습니다")
    if not _VALID_SPEC_TOKEN_RE.match(cleaned) or ".." in cleaned:
        raise VersionResolveError(f"유효하지 않은 버전 스펙입니다(옵션·제어·메타문자 금지): {spec!r}")
    if cleaned in ("global", "ssot"):
        return "global", cleaned
    wildcard_result = _parse_wildcard_spec(cleaned, spec)
    if wildcard_result is not None:
        return wildcard_result
    return "exact", cleaned


# ======== 노트 ========
# 1 토큰 경계 기반 프리릴리스 접미사 판별(SemVer 2.0.0 §9)
#   설명: `LTS-ea`, `beta_2`, `RC1` 같이 하이픈·언더스코어로 연결된 복합 접미사도 토큰 단위로
#   검사해 안정 패치 선택에서 프리릴리스 후보가 통과하지 못하도록 차단한다.
#   관련: tests/test_advanced_quality.py (test_mt01_and_mt02_permutation_and_prerelease_noise_invariance)
#   개념: SemVer 2.0.0 §9
# 2 최소 3자리 코어 패딩으로 JDK 변형 버전 비교 정규화
#   설명: `25` 나 `25.0` 같은 단축 표기와 `25.0.2.1` 같은 4-part JDK 표기를 모두 정수 튜플로
#   비교 가능하도록 최소 3자리(`major.minor.patch`)로 정규화한다.
#   관련: tests/test_advanced_quality.py (test_mutation_version_spec_ge_85_percent)
#   개념: 값 객체 정규화

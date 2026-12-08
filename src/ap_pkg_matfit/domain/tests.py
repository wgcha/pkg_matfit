"""시험 정의 DTO와 TestDefinition Protocol (단계 2)."""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from .curves import FailureRule, FlexureGeometry
from .errors import ErrorCode, Issue
from .specimens import CaseSpec

# 표준 굽힘 프로필의 span 중앙 초기 gap(설계서 §1, 이슈 요구 0.01 mm)
STANDARD_BENDING_GAP_MM: float = 0.01


@dataclass(frozen=True, slots=True)
class JigProfile:
    profile_id: str
    kind: Literal["three_point", "four_point", "compact_impact"]
    support_radius_mm: float
    support_span_mm: float
    punch_radius_mm: float
    load_span_mm: float | None = None
    jig_length_mm: float = 0.0
    initial_gap_mm: float = 0.01
    gap_tolerance_mm: float = 1e-4
    penetration_tolerance_mm: float = 1e-6
    symmetry_tolerance_mm: float = 1e-6
    arc_divisions: int = 16
    radial_thickness_fraction: float = 0.2


@dataclass(frozen=True, slots=True)
class LoadSpec:
    kind: Literal["prescribed_velocity", "initial_velocity"]
    velocity_mm_s: float
    end_time_s: float
    impactor_mass_t: float | None = None


@dataclass(frozen=True, slots=True)
class ChannelRequest:
    name: str
    sampling_dt_s: float


@dataclass(frozen=True, slots=True)
class OutputRequest:
    channels: tuple[ChannelRequest, ...]


@dataclass(frozen=True, slots=True)
class MetricProfile:
    test_id: str
    curve: Literal["force_displacement", "force_time"]
    curves: tuple[str, ...]
    metrics: tuple[str, ...]
    failure_rule: FailureRule


@dataclass(frozen=True, slots=True)
class TestSetup:
    __test__ = False  # pytest 수집 대상 아님

    test_id: str
    case_id: str
    jig: JigProfile
    load: LoadSpec
    output_request: OutputRequest
    orientation: Literal["front", "rear"]
    flexure: FlexureGeometry | None


class TestDefinition(Protocol):
    __test__ = False

    test_ref: str

    def validate(self, case: CaseSpec) -> Sequence[Issue]: ...

    def setup(self, case: CaseSpec) -> TestSetup: ...

    def profile(self, case: CaseSpec) -> MetricProfile: ...


def _issue(path: str, msg: str) -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg)


def validate_case(
    case: CaseSpec,
    *,
    test_ref: str,
    profiles: Mapping[str, JigProfile],
    kind: str,
    load_keys: Sequence[str],
    required_gap_mm: float | None = None,
    jig_check: Callable[[JigProfile], Sequence[Issue]] | None = None,
) -> tuple[Issue, ...]:
    """시험 플러그인 공통 검증(모두 INVALID_INPUT): 시험 ID, 지그 프로필 존재·종류,
    (지정 시) 프로필 initial_gap_mm == required_gap_mm, 플러그인 고유 지그 검사, 필수 load 키 양수."""
    issues: list[Issue] = []
    if case.test_id != test_ref:
        issues.append(_issue("test_id", f"시험 ID 불일치: {case.test_id!r} != {test_ref!r}"))
    jig = profiles.get(case.jig_profile_id)
    if jig is None:
        issues.append(_issue("jig_profile_id", f"알 수 없는 지그 프로필: {case.jig_profile_id!r}"))
    elif jig.kind != kind:
        issues.append(_issue("jig_profile_id", f"프로필 종류 {jig.kind!r}는 {kind!r} 시험에 쓸 수 없다"))
    else:
        if required_gap_mm is not None and jig.initial_gap_mm != required_gap_mm:
            issues.append(_issue("jig_profile_id",
                                 f"표준 프로필 initial_gap_mm는 {required_gap_mm} mm여야 한다: "
                                 f"{jig.initial_gap_mm!r}"))
        if jig_check is not None:
            issues.extend(jig_check(jig))
    load = dict(case.load)
    for key in load_keys:
        v = load.get(key)
        if v is None:
            issues.append(_issue(f"load.{key}", "필수 load 키 누락"))
        elif not (math.isfinite(v) and v > 0):
            issues.append(_issue(f"load.{key}", f"양수여야 한다: {v!r}"))
    return tuple(issues)

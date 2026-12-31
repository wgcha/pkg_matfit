"""4점 굽힘 시험 정의 `bending.4point@1` (두 가압 지그는 같은 강체 운동, 반력 합산)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.curves import FailureRule, FlexureGeometry
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import FOUR_POINT
from ap_pkg_matfit.domain.tests import (
    STANDARD_BENDING_GAP_MM, ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest,
    TestSetup, apply_jig_overrides, load_dt2ms, validate_case,
)

JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    "jig.4pt.std@1": JigProfile(
        profile_id="jig.4pt.std@1", kind="four_point",
        support_radius_mm=1.0, support_span_mm=10.0, punch_radius_mm=1.0, load_span_mm=5.0,
        initial_gap_mm=0.01,
    ),
})

_KIND = FOUR_POINT.jig_kind
_LOAD_KEYS = ("velocity", "end_time")
_CHANNELS = ("punch_force", "punch_displacement")
_METRICS = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES
_SPAN_KEYS = ("load_span_mm", "support_span_mm")


def _check_load_span(jig: JigProfile, path: str = "jig_profile_id") -> list[Issue]:
    if jig.load_span_mm is None or not (0 < jig.load_span_mm < jig.support_span_mm):
        return [Issue(ErrorCode.INVALID_INPUT, path,
                      f"4점 하중 스팬은 0보다 크고 지지 스팬보다 작아야 한다: 하중 스팬 {jig.load_span_mm!r} / "
                      f"지지 스팬 {jig.support_span_mm!r}")]
    return []


def _jig(case: CaseSpec) -> tuple[JigProfile | None, tuple[Issue, ...]]:
    """프로필 지그 + 케이스 덮어쓰기, 덮어쓴 뒤 load_span < support_span 재검사."""
    base = JIG_PROFILES.get(case.jig_profile_id)
    if base is None or base.kind != _KIND:
        return None, ()
    jig, issues = apply_jig_overrides(base, case.jig_overrides)
    touched = [k for k, _ in case.jig_overrides if k in _SPAN_KEYS]
    if touched and not _check_load_span(base):   # 프로필 자체 오류는 validate_case가 보고한다
        issues += tuple(_check_load_span(jig, f"jig_overrides.{touched[0]}"))
    return jig, issues


class FourPointBending:
    kind = FOUR_POINT  # 시험 종류 설명서(domain/test_kinds.py)
    test_ref = FOUR_POINT.test_id
    jig_profiles = JIG_PROFILES  # 지그 프로필(0 = 프로필 기본값 안내 등 표시용 읽기)

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        issues = list(validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES, kind=_KIND,
                                    load_keys=_LOAD_KEYS, required_gap_mm=STANDARD_BENDING_GAP_MM,
                                    jig_check=_check_load_span))
        issues += _jig(case)[1]
        if case.impactor is not None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "impactor", "충격체는 impact.compact@1에서만 쓸 수 있다"))
        return tuple(issues)

    def setup(self, case: CaseSpec) -> TestSetup:
        issues = self.validate(case)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검사 실패", issues=tuple(issues))
        jig = _jig(case)[0]
        assert jig is not None
        load = dict(case.load)
        end = float(load["end_time"])
        return TestSetup(
            test_id=self.test_ref, case_id=case.case_id, jig=jig,
            load=LoadSpec("prescribed_velocity", float(load["velocity"]), end, dt2ms_s=load_dt2ms(load)),
            output_request=OutputRequest(tuple(ChannelRequest(n, end / _SAMPLES) for n in _CHANNELS)),
            orientation=case.orientation,
            flexure=FlexureGeometry(span_mm=jig.support_span_mm, width_mm=0.0, thickness_mm=0.0,
                                    load_span_mm=jig.load_span_mm),
            friction_static=float(case.friction_static),
            friction_dynamic=None if case.friction_dynamic is None else float(case.friction_dynamic),
            friction_decay=float(case.friction_decay), pkg_element=case.pkg_element,
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_displacement",
                             curves=("force_displacement",), metrics=_METRICS,
                             failure_rule=FailureRule())

"""4점 굽힘 시험 정의 `bending.4point@1` (두 가압 지그는 같은 강체 운동, 반력 합산)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.curves import FailureRule, FlexureGeometry
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tests import (
    STANDARD_BENDING_GAP_MM, ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest,
    TestSetup, validate_case,
)

JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    "jig.4pt.std@1": JigProfile(
        profile_id="jig.4pt.std@1", kind="four_point",
        support_radius_mm=1.0, support_span_mm=10.0, punch_radius_mm=1.0, load_span_mm=5.0,
        initial_gap_mm=0.01,
    ),
})

_KIND = "four_point"
_LOAD_KEYS = ("velocity", "end_time")
_CHANNELS = ("punch_force", "punch_displacement")
_METRICS = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES


def _check_load_span(jig: JigProfile) -> list[Issue]:
    if jig.load_span_mm is None or not (0 < jig.load_span_mm < jig.support_span_mm):
        return [Issue(ErrorCode.INVALID_INPUT, "jig_profile_id",
                      f"4점 하중 span은 0 < load_span < support_span: {jig.load_span_mm!r}")]
    return []


class FourPointBending:
    test_ref = "bending.4point@1"

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        return validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES, kind=_KIND,
                             load_keys=_LOAD_KEYS, required_gap_mm=STANDARD_BENDING_GAP_MM,
                             jig_check=_check_load_span)

    def setup(self, case: CaseSpec) -> TestSetup:
        issues = self.validate(case)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검증 실패", issues=tuple(issues))
        jig = JIG_PROFILES[case.jig_profile_id]
        load = dict(case.load)
        end = float(load["end_time"])
        return TestSetup(
            test_id=self.test_ref, case_id=case.case_id, jig=jig,
            load=LoadSpec("prescribed_velocity", float(load["velocity"]), end),
            output_request=OutputRequest(tuple(ChannelRequest(n, end / _SAMPLES) for n in _CHANNELS)),
            orientation=case.orientation,
            flexure=FlexureGeometry(span_mm=jig.support_span_mm, width_mm=0.0, thickness_mm=0.0,
                                    load_span_mm=jig.load_span_mm),
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_displacement",
                             curves=("force_displacement",), metrics=_METRICS,
                             failure_rule=FailureRule())

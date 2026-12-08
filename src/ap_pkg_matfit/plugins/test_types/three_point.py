"""3점 굽힘 시험 정의 `bending.3point@1`."""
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
    "jig.3pt.std@1": JigProfile(
        profile_id="jig.3pt.std@1", kind="three_point",
        support_radius_mm=1.0, support_span_mm=10.0, punch_radius_mm=1.0,
        initial_gap_mm=0.01,
    ),
})

_KIND = "three_point"
_LOAD_KEYS = ("velocity", "end_time")
_CHANNELS = ("punch_force", "punch_displacement")
_METRICS = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES


class ThreePointBending:
    test_ref = "bending.3point@1"

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        return validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES, kind=_KIND,
                             load_keys=_LOAD_KEYS, required_gap_mm=STANDARD_BENDING_GAP_MM)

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
            flexure=FlexureGeometry(span_mm=jig.support_span_mm, width_mm=0.0, thickness_mm=0.0),
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_displacement",
                             curves=("force_displacement",), metrics=_METRICS,
                             failure_rule=FailureRule())

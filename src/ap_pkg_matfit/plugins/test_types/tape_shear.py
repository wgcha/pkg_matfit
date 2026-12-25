"""테이프 고속 전단 시험 정의 `tape.shear@1`(세운 듀폰 지그, 계약 stage30-tape-shear §7). 케이스의 하중, 재는 값, 검사는 노멀
시험(`tape_impact`)과 같다.

지그·팁·메쉬는 확정한 시험 레시피(`application/tape_shear_recipes`)가 가진다. 케이스는 하중(팁 속도·질량, 종료 시간)과 레시피
연결(`test_recipe_id`·`test_recipe_hash`)만 가진다. 레시피가 있는지, 지금 값과 맞는지는 컴파일러가 본다.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TAPE_SHEAR
from ap_pkg_matfit.domain.tests import (
    ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest, TestSetup, load_dt2ms, validate_case,
)

# 자리만 채우는 프로필: 실제 치수와 팁의 처음 틈은 확정한 시험 레시피(DupontSpec)에 있다
JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    TAPE_SHEAR.default_jig: JigProfile(TAPE_SHEAR.default_jig, TAPE_SHEAR.jig_kind, 1.0, 1.0, 1.0, initial_gap_mm=0.0),
})

_LOAD_KEYS = ("velocity", "mass", "end_time")
_CHANNELS = ("contact_force", "impactor_displacement")
_METRICS = ("peak_force", "impulse", "rise_time", "contact_time", "loading_slope")
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES
_MAX_DT_S = 1.0e-6  # 출력 간격의 상한: 하중이 20 µs 만에 오르므로 오르는 동안 20점 이상이 되게


class TapeShear:
    kind = TAPE_SHEAR  # 시험 종류 설명서(domain/test_kinds.py)
    test_ref = TAPE_SHEAR.test_id
    jig_profiles = JIG_PROFILES

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        """공통 검사(케이스 마찰 거절 포함)에 더해: 시험 레시피 반영, 지그 덮어쓰기·충격체 거절."""
        issues = list(validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES, kind=TAPE_SHEAR.jig_kind,
                                    load_keys=_LOAD_KEYS))

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        if not (case.test_recipe_id and case.test_recipe_hash):
            bad("test_recipe_id", "확정한 시험 레시피가 반영되지 않았습니다 — 테이프 고속 전단 탭에서 [시험 레시피 확정]을 누르세요")
        if case.jig_overrides:
            bad("jig_overrides", "지그 치수는 케이스가 아니라 테이프 고속 전단 탭의 시험 레시피에서 고치세요")
        if case.impactor is not None:
            bad("impactor", "팁 재질은 케이스가 아니라 테이프 고속 전단 탭의 시험 레시피에서 고치세요")
        return tuple(issues)

    def setup(self, case: CaseSpec) -> TestSetup:
        issues = self.validate(case)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검사 실패", issues=tuple(issues))
        load = dict(case.load)
        end = float(load["end_time"])
        dt = min(end / _SAMPLES, _MAX_DT_S)
        return TestSetup(
            test_id=self.test_ref, case_id=case.case_id, jig=JIG_PROFILES[case.jig_profile_id],
            load=LoadSpec("initial_velocity", float(load["velocity"]), end, impactor_mass_t=float(load["mass"]),
                          dt2ms_s=load_dt2ms(load)),
            output_request=OutputRequest(tuple(ChannelRequest(n, dt) for n in _CHANNELS)),
            orientation=case.orientation, flexure=None,
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_time", curves=("force_time", "force_displacement"),
                             metrics=_METRICS, failure_rule=FailureRule())

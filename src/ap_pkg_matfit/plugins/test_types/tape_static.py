"""테이프 정적 시험 정의 `tape.static@1`(DCB·ENF, 계약 stage27c-tape-tab §3.1). 어느 쪽인지는 케이스의 시편이 정한다.

지그·마찰·메쉬는 확정한 시험 레시피(`application/tape_recipes`)가 가진다. 케이스는 하중(`load`)과 레시피 연결
(`test_recipe_id`·`test_recipe_hash`)만 가진다. 레시피가 있는지, 지금 값과 맞는지는 컴파일러가 본다.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.curves import ABSORBED_ENERGY, FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TAPE_STATIC
from ap_pkg_matfit.domain.tests import (
    ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest, TestSetup, load_dt2ms, validate_case,
)

# 자리만 채우는 프로필: 실제 치수는 확정한 시험 레시피(TapeStaticJig)에 있다
JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    "jig.tape.std@1": JigProfile("jig.tape.std@1", "tape_static", 1.0, 1.0, 1.0, initial_gap_mm=0.0),
})

_LOAD_KEYS = ("velocity", "end_time")
_CHANNELS = ("punch_force", "punch_displacement")
_METRICS = ("stiffness", "max_load", ABSORBED_ENERGY)
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES


class TapeStatic:
    kind = TAPE_STATIC  # 시험 종류 설명서(domain/test_kinds.py)
    test_ref = TAPE_STATIC.test_id
    jig_profiles = JIG_PROFILES

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        """공통 검사(케이스 마찰 거절 포함)에 더해: 시험 레시피 반영, 지그 덮어쓰기·충격체 거절."""
        issues = list(validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES, kind=TAPE_STATIC.jig_kind,
                                    load_keys=_LOAD_KEYS))

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        if not (case.test_recipe_id and case.test_recipe_hash):
            bad("test_recipe_id", "확정한 시험 레시피가 반영되지 않았습니다 — 테이프 정적 탭에서 [시험 레시피 확정]을 누르세요")
        if case.jig_overrides:
            bad("jig_overrides", "지그 치수는 케이스가 아니라 테이프 정적 탭의 시험 레시피에서 고치세요")
        if case.impactor is not None:
            bad("impactor", "테이프 정적 시험에는 충격체를 쓸 수 없습니다")
        return tuple(issues)

    def setup(self, case: CaseSpec) -> TestSetup:
        issues = self.validate(case)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검사 실패", issues=tuple(issues))
        load = dict(case.load)
        end = float(load["end_time"])
        return TestSetup(
            test_id=self.test_ref, case_id=case.case_id, jig=JIG_PROFILES[case.jig_profile_id],
            load=LoadSpec("prescribed_velocity", float(load["velocity"]), end, dt2ms_s=load_dt2ms(load)),
            output_request=OutputRequest(tuple(ChannelRequest(n, end / _SAMPLES) for n in _CHANNELS)),
            orientation=case.orientation, flexure=None,
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_displacement", curves=("force_displacement",),
                             metrics=_METRICS, failure_rule=FailureRule())

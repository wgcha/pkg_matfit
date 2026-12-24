"""충격 압축 시험 정의 `compression.impact@1`(계약 stage29-compression §16.3). 준정적 `compression.static@1`과 같은 압축 탭·같은
시험 레시피(평판 마찰·요소 크기, 시편마다 확정)를 쓰고, 케이스마다 두 방식 중 하나를 고른다.

위 평판은 처방 운동 없이 질량 m(케이스 하중 `mass`, 필수)·닿는 순간의 속도 v₀(`velocity`)로 시편을 누르며 느려지다 되튄다.
하중은 아래 평판(하중계) 값이고 가로축은 시간(F–t)이다. 덱·Mock은 하중 계획 종류(`LoadSpec.kind` = "initial_velocity")로 가른다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.compression_case import MASS_KEY, MASS_REQUIRED_MSG, platen_mass
from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT
from ap_pkg_matfit.domain.tests import (
    ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest, TestSetup, load_dt2ms, validate_case,
)

# 자리만 채우는 프로필(준정적과 같은 뜻): 평판 크기는 시편에서 자동으로 정하고 마찰·메쉬는 시험 레시피에 있다. 간극 0 = 위 평판이
# 시편 윗면에 닿은 채 시작한다
JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    "jig.compression.impact@1": JigProfile("jig.compression.impact@1", "compression_impact", 1.0, 1.0, 1.0,
                                           initial_gap_mm=0.0),
})

_LOAD_KEYS = ("velocity", "end_time")           # 질량은 쉬운 글로 따로 본다
_CHANNELS = ("contact_force", "impactor_displacement")   # CHIT와 같은 이름(Mock의 시간 축 매핑과 맞춘다)
_METRICS = ("peak_force", "impulse", "rise_time", "contact_time", "loading_slope")
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES


class CompressionImpact:
    kind = COMPRESSION_IMPACT  # 시험 종류 설명서(domain/test_kinds.py)
    test_ref = COMPRESSION_IMPACT.test_id
    jig_profiles = JIG_PROFILES

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        """공통 검사(케이스 마찰 거절 포함)에 더해: 시험 레시피 반영, 지그 덮어쓰기·충격체 거절, 위 평판 질량(필수) > 0."""
        issues = list(validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES,
                                    kind=COMPRESSION_IMPACT.jig_kind, load_keys=_LOAD_KEYS))

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        if not (case.test_recipe_id and case.test_recipe_hash):
            bad("test_recipe_id", "확정한 시험 레시피가 반영되지 않았습니다 — 압축 탭에서 [시험 레시피 확정]을 누르세요")
        if case.jig_overrides:
            bad("jig_overrides", "평판 마찰·요소 크기는 케이스가 아니라 압축 탭의 시험 레시피에서 고치세요")
        if case.impactor is not None:
            bad("impactor", "충격 압축의 위 평판은 강체입니다 — 질량은 하중 칸에 넣으세요")
        mass = dict(case.load).get(MASS_KEY)
        if mass is None:
            bad(f"load.{MASS_KEY}", MASS_REQUIRED_MSG)
        elif not (isinstance(mass, (int, float)) and not isinstance(mass, bool) and math.isfinite(mass) and mass > 0):
            bad(f"load.{MASS_KEY}", f"위 평판 질량은 0보다 커야 합니다(넣은 값 {mass!r})")
        return tuple(issues)

    def setup(self, case: CaseSpec) -> TestSetup:
        issues = self.validate(case)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검사 실패", issues=tuple(issues))
        load = dict(case.load)
        end = float(load["end_time"])
        return TestSetup(
            test_id=self.test_ref, case_id=case.case_id, jig=JIG_PROFILES[case.jig_profile_id],
            load=LoadSpec("initial_velocity", float(load["velocity"]), end, impactor_mass_t=platen_mass(load),
                          dt2ms_s=load_dt2ms(load)),
            output_request=OutputRequest(tuple(ChannelRequest(n, end / _SAMPLES) for n in _CHANNELS)),
            orientation=case.orientation, flexure=None,
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_time", curves=("force_time", "force_displacement"),
                             metrics=_METRICS, failure_rule=FailureRule())

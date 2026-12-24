"""압축 정적 시험 정의 `compression.static@1`(계약 stage29-compression §5.1). 원기둥·직육면체·원뿔대는 케이스의 시편이 정한다.

평판 마찰·메쉬는 확정한 시험 레시피(`application/compression_recipes`)가 가진다. 케이스는 하중(`load`: 속도·종료 시간,
있으면 위 평판 질량 `mass`·Time step)과 레시피 연결(`test_recipe_id`·`test_recipe_hash`)만 가진다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.curves import ABSORBED_ENERGY, FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_STATIC
from ap_pkg_matfit.domain.tests import (
    ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest, TestSetup, load_dt2ms, validate_case,
)

# 자리만 채우는 프로필: 평판 크기는 시편에서 자동으로 정하고(G4) 마찰·메쉬는 시험 레시피(CompressionJig)에 있다
JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    "jig.compression.std@1": JigProfile("jig.compression.std@1", "compression_platen", 1.0, 1.0, 1.0,
                                        initial_gap_mm=0.0),
})

_LOAD_KEYS = ("velocity", "end_time")
MASS_KEY = "mass"   # 위 평판 질량 t(D15). 비우면 위 평판은 강 밀도
_CHANNELS = ("punch_force", "punch_displacement")
_METRICS = ("stiffness", "max_load", ABSORBED_ENERGY)
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES


def platen_mass(load: Mapping[str, float]) -> float | None:
    """케이스 하중의 위 평판 질량 t(없으면 None)."""
    v = load.get(MASS_KEY)
    return None if v is None else float(v)


class CompressionStatic:
    kind = COMPRESSION_STATIC  # 시험 종류 설명서(domain/test_kinds.py)
    test_ref = COMPRESSION_STATIC.test_id
    jig_profiles = JIG_PROFILES

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        """공통 검사(케이스 마찰 거절 포함)에 더해: 시험 레시피 반영, 지그 덮어쓰기·충격체 거절, 위 평판 질량(있으면) > 0."""
        issues = list(validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES,
                                    kind=COMPRESSION_STATIC.jig_kind, load_keys=_LOAD_KEYS))

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        if not (case.test_recipe_id and case.test_recipe_hash):
            bad("test_recipe_id", "확정한 시험 레시피가 반영되지 않았습니다 — 압축 탭에서 [시험 레시피 확정]을 누르세요")
        if case.jig_overrides:
            bad("jig_overrides", "평판 마찰·요소 크기는 케이스가 아니라 압축 탭의 시험 레시피에서 고치세요")
        if case.impactor is not None:
            bad("impactor", "압축 시험에는 충격체를 쓸 수 없습니다 — 위 평판 질량은 하중 칸에 넣으세요")
        mass = dict(case.load).get(MASS_KEY)
        if mass is not None and not (isinstance(mass, (int, float)) and math.isfinite(mass) and mass > 0):
            bad(f"load.{MASS_KEY}", f"위 평판 질량은 0보다 커야 합니다(넣은 값 {mass!r}) — 비우면 강 밀도로 계산합니다")
        return tuple(issues)

    def setup(self, case: CaseSpec) -> TestSetup:
        issues = self.validate(case)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검사 실패", issues=tuple(issues))
        load = dict(case.load)
        end = float(load["end_time"])
        return TestSetup(
            test_id=self.test_ref, case_id=case.case_id, jig=JIG_PROFILES[case.jig_profile_id],
            load=LoadSpec("prescribed_velocity", float(load["velocity"]), end, impactor_mass_t=platen_mass(load),
                          dt2ms_s=load_dt2ms(load)),
            output_request=OutputRequest(tuple(ChannelRequest(n, end / _SAMPLES) for n in _CHANNELS)),
            orientation=case.orientation, flexure=None,
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_displacement", curves=("force_displacement",),
                             metrics=_METRICS, failure_rule=FailureRule())

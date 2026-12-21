"""CHIT 충격 시험 정의 `impact.chit@1` (시험기 고정 모델 + 파라미터 지그·PCB·PKG·팁, 계약 stage8-chit.md Q3).

지그·PCB·팁 치수와 팁 재질은 시험 레시피(`RigRecipe`)가 가진다. 케이스는 v0·질량·종료 시간(`load`)과
레시피 고정(`test_recipe_id`·`test_recipe_hash`)만 가진다. 레시피 존재·해시 일치는 컴파일러가 본다.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import CHIT_IMPACT
from ap_pkg_matfit.domain.tests import (
    ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest, TestSetup, load_dt2ms, validate_case,
)

# 자리표시 프로필: 실제 치수는 레시피(ChitSpec). initial_gap_mm는 레시피 팁 gap을 쓴다.
JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    "jig.chit@1": JigProfile("jig.chit@1", "chit_impact", 1.0, 1.0, 1.0, initial_gap_mm=0.0),
})

_KIND = CHIT_IMPACT.jig_kind
_LOAD_KEYS = ("velocity", "mass", "end_time")
_CHANNELS = ("contact_force", "impactor_displacement")
_METRICS = ("peak_force", "impulse", "rise_time", "contact_time",
            "stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def _recipe_issues(case: CaseSpec) -> list[Issue]:
    out: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    rid, rhash = case.test_recipe_id, case.test_recipe_hash
    if rid is None:
        bad("test_recipe_id", "시험 레시피 ID 누락")
    elif not (isinstance(rid, str) and _ID_RE.fullmatch(rid)):
        bad("test_recipe_id", f"시험 레시피 ID 형식 오류: {rid!r}")
    if rhash is None:
        bad("test_recipe_hash", "시험 레시피 식별값 누락")
    elif not (isinstance(rhash, str) and _HASH_RE.fullmatch(rhash)):
        bad("test_recipe_hash", f"시험 레시피 식별값은 64자 소문자 hex여야 한다: {rhash!r}")
    if case.impactor is not None:
        bad("impactor", "impact.chit@1의 충격체 재질은 시험 레시피(팁)가 정한다")
    if case.jig_overrides:
        bad("jig_overrides", "impact.chit@1은 지그 덮어쓰기를 쓰지 않는다(치수는 시험 레시피)")
    return out


class ChitImpact:
    kind = CHIT_IMPACT  # 시험 종류 설명서(domain/test_kinds.py)
    test_ref = CHIT_IMPACT.test_id
    jig_profiles = JIG_PROFILES  # 지그 프로필(0 = 프로필 기본값 안내 등 표시용 읽기)

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        issues = list(validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES, kind=_KIND,
                                    load_keys=_LOAD_KEYS))
        issues += _recipe_issues(case)
        return tuple(issues)

    def setup(self, case: CaseSpec) -> TestSetup:
        issues = self.validate(case)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검증 실패", issues=tuple(issues))
        jig = JIG_PROFILES[case.jig_profile_id]
        load = dict(case.load)
        end = float(load["end_time"])
        return TestSetup(
            test_id=self.test_ref, case_id=case.case_id, jig=jig,
            load=LoadSpec("initial_velocity", float(load["velocity"]), end,
                          impactor_mass_t=float(load["mass"]), dt2ms_s=load_dt2ms(load)),
            output_request=OutputRequest(tuple(ChannelRequest(n, end / _SAMPLES) for n in _CHANNELS)),
            orientation=case.orientation,
            flexure=None,
            impactor=None,
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_time",
                             curves=("force_time", "force_displacement"), metrics=_METRICS,
                             failure_rule=FailureRule())

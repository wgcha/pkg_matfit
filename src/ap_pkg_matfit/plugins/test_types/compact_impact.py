"""소형 충격 시험 정의 `impact.compact@1` (3점 지지 + 초기속도 임팩터).

임팩터 반경 R은 지그 `punch_radius_mm`(케이스 `jig_overrides`로 덮어쓰기), 초기속도·질량은 `load`,
재질은 `CaseSpec.impactor`(None·rigid = 강체, steel/aluminum/urethane = 프리셋 탄성체, custom = 사용자 E·ν).
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from ap_pkg_matfit.domain.curves import FailureRule, FlexureGeometry
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.domain.test_kinds import COMPACT_IMPACT
from ap_pkg_matfit.domain.tests import (
    ChannelRequest, JigProfile, LoadSpec, MetricProfile, OutputRequest,
    TestSetup, apply_jig_overrides, load_dt2ms, validate_case,
)

JIG_PROFILES: Mapping[str, JigProfile] = MappingProxyType({
    "jig.impact.std@1": JigProfile(
        profile_id="jig.impact.std@1", kind="compact_impact",
        support_radius_mm=1.0, support_span_mm=10.0, punch_radius_mm=1.0,
        initial_gap_mm=0.01,
    ),
})

_KIND = COMPACT_IMPACT.jig_kind
_LOAD_KEYS = ("velocity", "mass", "end_time")
_CHANNELS = ("contact_force", "impactor_displacement")
_METRICS = ("peak_force", "impulse", "rise_time", "contact_time",
            "stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_SAMPLES = 1000  # 출력 샘플 수: sampling_dt = end_time / _SAMPLES
_IMPACTOR_MATERIALS = ("rigid", "steel", "aluminum", "urethane", "custom")


def _jig(case: CaseSpec) -> tuple[JigProfile | None, tuple[Issue, ...]]:
    base = JIG_PROFILES.get(case.jig_profile_id)
    if base is None or base.kind != _KIND:
        return None, ()
    return apply_jig_overrides(base, case.jig_overrides)


def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _impactor_issues(imp: ImpactorSpec | None) -> list[Issue]:
    """custom은 e_mpa > 0·0 ≤ nu < 0.5 필수. 프리셋 재질에 준 값도 같은 범위여야 한다."""
    if imp is None:
        return []
    out: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    if imp.material not in _IMPACTOR_MATERIALS:
        bad("impactor.material", f"알 수 없는 충격체 재질: {imp.material!r}")
    if imp.material == "custom" or imp.e_mpa is not None:
        if not (_num(imp.e_mpa) and imp.e_mpa > 0):  # type: ignore[operator]
            bad("impactor.e_mpa", f"양수 유한값이어야 한다: {imp.e_mpa!r}")
    if imp.material == "custom" or imp.nu is not None:
        if not (_num(imp.nu) and 0 <= imp.nu < 0.5):  # type: ignore[operator]
            bad("impactor.nu", f"0 ≤ nu < 0.5여야 한다: {imp.nu!r}")
    if imp.hourglass is not None and not isinstance(imp.hourglass, bool):
        bad("impactor.hourglass", f"참/거짓 또는 None이어야 한다: {imp.hourglass!r}")
    return out


class CompactImpact:
    kind = COMPACT_IMPACT  # 시험 종류 설명서(domain/test_kinds.py)
    test_ref = COMPACT_IMPACT.test_id
    jig_profiles = JIG_PROFILES  # 지그 프로필(0 = 프로필 기본값 안내 등 표시용 읽기)

    def validate(self, case: CaseSpec) -> Sequence[Issue]:
        issues = list(validate_case(case, test_ref=self.test_ref, profiles=JIG_PROFILES, kind=_KIND,
                                    load_keys=_LOAD_KEYS))
        issues += _jig(case)[1]
        issues += _impactor_issues(case.impactor)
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
            load=LoadSpec("initial_velocity", float(load["velocity"]), end,
                          impactor_mass_t=float(load["mass"]), dt2ms_s=load_dt2ms(load)),
            output_request=OutputRequest(tuple(ChannelRequest(n, end / _SAMPLES) for n in _CHANNELS)),
            orientation=case.orientation,
            flexure=FlexureGeometry(span_mm=jig.support_span_mm, width_mm=0.0, thickness_mm=0.0),
            impactor=case.impactor,
        )

    def profile(self, case: CaseSpec) -> MetricProfile:
        return MetricProfile(test_id=self.test_ref, curve="force_time",
                             curves=("force_time", "force_displacement"), metrics=_METRICS,
                             failure_rule=FailureRule())

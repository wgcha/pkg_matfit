"""테이프 고속 전단의 되찾기 시험 장치(단계 30 B2): 전단 케이스와 정적 ENF 케이스에 `TRUTH`로 만든 잡음 1 %의 가상 측정 데이터를 붙인 프로젝트.
재료 표의 전단 값은 틀린 출발값이고 전단의 기준 속도 칸은 비어 있다. 치수·재료 값은 모두 일반 예시값이다."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np

from ap_pkg_matfit.application.dupont_fit import ShearFit, dupont_fit_for
from ap_pkg_matfit.application.speed_plan import RATES
from ap_pkg_matfit.application.tape_fit import TapeEstimate
from ap_pkg_matfit.application.tape_recipes import TAPE_LINK
from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_shear_calc import simulate
from ap_pkg_matfit.domain.dupont_shear_case import case_of
from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.geometry import tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_coupon import default_coupon, new_coupon
from ap_pkg_matfit.domain.test_kinds import TAPE_SHEAR
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures import tape_static as static
from tests.fixtures.tape_impact import MODES, ImpactProject
from tests.fixtures.tape_shear import (
    BASELINE, MASS, METHOD, SHEAR_A, SHEAR_CASES, SHEAR_KEYS, SHEAR_RATES, make_shear_project, shear_frames,
)

TRUTH = {k: BASELINE[k] for k in (*SHEAR_KEYS, *SHEAR_RATES)}
OWN_RATES = ("tape.coh_edot_s", "tape.coh_edot_g2")          # 전단이 자기 칸에 넣는 기준 속도
SLOW_MASS = 6.0e-4
START = {"tape.coh_s0": 9.0, "tape.coh_g2c": 0.9}            # 재료 표의 틀린 출발값


def make_flow_project(tmp_path: Path, *, enf: bool = False, slow: bool = False, seed: int = 1) -> tuple[ImpactProject, App]:
    """`enf` = 정적 ENF 케이스 `enf_1`을 더한다, `slow` = 테이프가 떨어지도록 무겁게 한 1 m/s 전단 케이스 `shear_1`을 더한다. 데이터는 모두
    속도에 따라 변하는 `TRUTH`로 푼다."""
    fx, app = make_shear_project(tmp_path)
    ps, links = app.project_service, app.recipe_links
    m = ps.load()
    gone = {*SHEAR_RATES, *OWN_RATES}
    ps.save(replace(m, baseline=ParameterSet.of({**{k: v for k, v in m.baseline.values if k not in gone}, **START})))
    if slow:
        case = links.service("tape_shear").case_for_condition(METHOD, "shear_1", f"spec_{SHEAR_A}")
        ps.add_case(replace(case, load=tuple({**dict(case.load), "velocity": 1000.0, "mass": SLOW_MASS}.items())), join_stages=False)
        assert [r.error for r in links.confirm_combos("tape_shear", METHOD, (SHEAR_A,))] == [None]
        register(app, "shear_1", *_shear(SHEAR_A, 1000.0, SLOW_MASS, 8.0e-4), seed)
    for k, (cid, (package_id, velocity)) in enumerate(SHEAR_CASES.items()):
        register(app, cid, *_shear(package_id, velocity), seed + 100 * (k + 1))
    if enf:
        m, coupon = ps.load(), new_coupon("enf", like=default_coupon("dcb"))
        arm = ParameterSet.of({k: v for k, v in static.BASELINE.items() if k.startswith("arm.")})
        ps.save(replace(m, packages=(*m.packages, tape_package("enf", coupon)), baseline=m.baseline.merged(arm),
                        specimens=(*m.specimens, Specimen("spec_enf", "enf"))))
        svc = links.service(TAPE_LINK.kind)
        svc.save_method(svc.new_method("tape_std", ("enf",)))
        ps.add_case(svc.case_for_condition("tape_std", "enf_1", "spec_enf"), join_stages=False)
        assert [r.error for r in links.confirm_combos(TAPE_LINK.kind, "tape_std", ("enf",))] == [None]
        register(app, "enf_1", *static.measured("enf", 2.5, {k: TRUTH[k] for k in SHEAR_KEYS}), seed + 900, AxisKind.DISPLACEMENT)
    return fx, app


def _shear(package_id: str, velocity: float, mass: float = MASS, end_time: float = 4.0e-4) -> tuple[np.ndarray, np.ndarray]:
    """`TRUTH`인 시편을 빠른 계산기로 푼 센서 힘(고른 시각 401개)."""
    frame = shear_frames()[package_id]
    state = PlasticErosion().resolve(ParameterSet.of(BASELINE), MODES, "dynamic")
    panel, law = laws_of(frame, {m.material: dict(m.fields) for m in state.materials})
    curve = simulate(case_of(frame, default_shear_spec(), panel, law.mode1, velocity, mass, end_time), law.mode2, rated=True)
    t = np.linspace(0.0, end_time, 401)
    return t, np.interp(t, curve.time, curve.force)


def register(app: App, case_id: str, x: np.ndarray, y: np.ndarray, seed: int, kind: AxisKind = AxisKind.TIME) -> None:
    """최대 하중의 1 %만큼 잡음을 더한 곡선을 등록하고 하중·종료 시간을 맞춘다."""
    noisy = y + 0.01 * float(np.abs(y).max()) * np.random.default_rng(seed).standard_normal(y.size)
    app.project_service._register_dataset(case_id, [CurveSeries(                 # noqa: SLF001 - 시험 보조
        x, noisy, kind, AxisKind.FORCE, "s" if kind == AxisKind.TIME else "mm", "N", source_sha256=None, synthetic=True,
        label="r01")], BandSpec())
    app.project_service.apply_auto_end_time(case_id)


def estimate(app: App, cases: Sequence[str], *, rates: bool = False) -> TapeEstimate:
    """[초기값 추정] 창과 같은 추정: 이 케이스들의 한 속도 카드 또는 속도 항까지."""
    fit = dupont_fit_for(app, TAPE_SHEAR.test_id)
    assert isinstance(fit, ShearFit)
    found = fit.fit_cases(cases)
    choices, _first = fit.speed_choices(found)
    return fit.estimate_for(next(c for c in choices if (c.key == RATES) == rates), found)


def apply(app: App, found: TapeEstimate, extra: Sequence[str] = ()) -> Mapping[str, float]:
    """창이 처음 체크하는 값(과 `extra`)을 재료 표에 저장한다."""
    picked = {v.key: v.value for v in found.values if v.suggested or v.key in extra}
    app.project_service.update_baseline(picked)
    return picked


__all__ = ["OWN_RATES", "START", "TRUTH", "apply", "estimate", "make_flow_project", "register"]

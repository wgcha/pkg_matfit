"""테이프 정적(DCB) → 테이프 고속(듀폰 프레임) 두 단계 피팅의 공용 시험 장치(단계 28 B4): DCB와 프레임의 금속 이름이 다르고 테이프는
같은 프로젝트, 계산기로 만들어 잡음 1 %를 더한 가상 측정 데이터, 두 단계 계획 파일. 재료·치수는 모두 일반 예시값이다."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np

from ap_pkg_matfit.application.project_service import ProjectManifest
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.application.tape_recipes import TAPE_LINK
from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.dupont_calc import simulate
from ap_pkg_matfit.domain.dupont_case import case_of
from ap_pkg_matfit.domain.dupont_case import laws_of as frame_laws
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, frame_package, tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_case import curve_of, laws_of
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tape_plan import plan_load
from ap_pkg_matfit.domain.tape_static import TapeStaticJig, build_assembly
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_STATIC
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.tape_impact import ImpactProject

DCB, FRAME = "dcb", "frame"                                 # 시편 ID
DCB_CASE, DCB_END = "dcb_1", 6.0                           # DCB 케이스와 데이터 끝 변위 mm
SPEEDS = {"imp_2": 2000.0, "imp_3": 3000.0}                 # 프레임 케이스 → 팁 속도 mm/s
MASS = dict(TAPE_IMPACT.load_defaults)["mass"]
STATIC_METHOD, IMPACT_METHOD = "tape_std", "dupont_std"
STATIC_KEYS, RATE_KEYS = ("tape.coh_t0", "tape.coh_g1c"), ("tape.coh_t1", "tape.coh_g1c_inf")
RECIPE = "recipes/two_step.yaml"
METALS = {"arm.rho": 7.8e-9, "arm.nu": 0.3, "arm.static_e": 2.0e5, "panel.rho": 2.7e-9, "panel.nu": 0.33, "panel.static_e": 7.0e4}
_TAPE = {"tape.rho": 1.2e-9, "tape.nu": 0.4, "tape.coh_edot_t": 2.0, "tape.coh_edot_g1": 2.0}
# 속도가 오르면 파괴 에너지가 커지는 테이프와 줄어드는 테이프
GROWS = {**_TAPE, "tape.static_e": 200.0, "tape.coh_e": 200.0, "tape.coh_g": 80.0, "tape.coh_t0": 3.0, "tape.coh_s0": 6.0,
         "tape.coh_g1c": 0.15, "tape.coh_g2c": 0.5, "tape.coh_t1": 0.3, "tape.coh_g1c_inf": 0.25}
SHRINKS = {**_TAPE, "tape.static_e": 120.0, "tape.coh_e": 50.0, "tape.coh_g": 18.0, "tape.coh_t0": 0.3, "tape.coh_s0": 0.6,
           "tape.coh_g1c": 0.3, "tape.coh_g2c": 0.6, "tape.coh_t1": 0.13, "tape.coh_g1c_inf": 0.15}


def coupons(metal: str = "panel", tape: str = "tape") -> tuple[PackageSpec, PackageSpec]:
    """(DCB, 프레임). DCB의 금속은 `arm`이다."""
    return (tape_package(DCB, default_coupon("dcb")),
            frame_package(FRAME, replace(new_frame(), panel_material=metal, tape_material=tape)))


def _fields(truth: Mapping[str, float], rate: str) -> dict[str, dict[str, float]]:
    values = ParameterSet.of({**METALS, **truth})
    state = PlasticErosion().resolve(values, (("arm", "elastic"), ("panel", "elastic"), ("tape", "cohesive")), rate)
    return {m.material: dict(m.fields) for m in state.materials}


def static_curve(truth: Mapping[str, float]) -> tuple[np.ndarray, np.ndarray]:
    asm = build_assembly(default_coupon("dcb"), TapeStaticJig())
    arm, law = laws_of(asm, _fields(truth, "static"))
    c = curve_of(asm, arm, law, plan_load(asm, arm, DCB_END))
    return c.displacement, c.force


def impact_curve(truth: Mapping[str, float], velocity: float, *, rated: bool = True, mass: float = MASS,
                 end_time: float = 4.0e-4) -> tuple[np.ndarray, np.ndarray]:
    frame = coupons()[1].frame
    panel, law = frame_laws(frame, _fields(truth, "dynamic"))
    c = simulate(case_of(frame, default_spec(), panel, velocity, mass, end_time), law.mode1, rated=rated)
    t = np.linspace(0.0, end_time, 401)
    return t, np.interp(t, c.time, c.force)


def register(app: App, case_id: str, x: np.ndarray, y: np.ndarray, *, noise: float = 0.01, seed: int = 1) -> None:
    """최대 하중의 `noise`만큼 잡음을 더한 곡선을 등록하고(가로축은 케이스의 시험을 따른다) 하중·종료 시간을 맞춘다."""
    impact = app.project_service.load().case(case_id).test_id == TAPE_IMPACT.test_id
    noisy = y + noise * float(np.abs(y).max()) * np.random.default_rng(seed).standard_normal(y.size)
    kind, unit = (AxisKind.TIME, "s") if impact else (AxisKind.DISPLACEMENT, "mm")
    app.project_service._register_dataset(case_id, [CurveSeries(                 # noqa: SLF001 - 시험 보조
        x, noisy, kind, AxisKind.FORCE, unit, "N", source_sha256=None, synthetic=True, label="r01")], BandSpec())
    app.project_service.apply_auto_end_time(case_id)


def make_two_step_project(tmp_path: Path, truth: Mapping[str, float], *, metal: str = "panel", tape: str = "tape",
                          baseline: Mapping[str, float] | None = None, speeds: Mapping[str, float] = SPEEDS,
                          ) -> tuple[ImpactProject, App]:
    """`truth`로 만든 데이터가 있고 모두 확정한 프로젝트. `baseline` = 재료 표의 값(없으면 `truth`), `metal`·`tape` = 프레임의
    재료 이름. 시험 종류가 등록되어 있어야 한다."""
    fx = ImpactProject(Path(tmp_path) / "two_step")
    app = fx.app()
    ps = app.project_service
    ps.init_project("two_step", "Two step")
    m = ps.load()
    ps.save(ProjectManifest(
        schema_version=m.schema_version, project_id=m.project_id, name=m.name, unit_system=m.unit_system,
        packages=(PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))), *coupons(metal, tape)),
        specimens=(Specimen("spec_a", "pkg_a"), Specimen("spec_dcb", DCB), Specimen("spec_frame", FRAME)), cases=(),
        baseline=ParameterSet.of({**METALS, **(truth if baseline is None else baseline)}), search_bounds=(),
        default_profile="mock_test"))
    static, impact = (app.recipe_links.service(k.kind) for k in (TAPE_LINK, TAPE_IMPACT_LINK))
    static.save_method(static.new_method(STATIC_METHOD, (DCB,)))
    impact.save_method(impact.new_method(IMPACT_METHOD, STANDIN_RIG_ID, (FRAME,)))
    ps.add_case(static.case_for_condition(STATIC_METHOD, DCB_CASE, "spec_dcb"), join_stages=False)
    for cid, velocity in speeds.items():
        case = impact.case_for_condition(IMPACT_METHOD, cid, "spec_frame")
        ps.add_case(replace(case, load=tuple({**dict(case.load), "velocity": velocity}.items())), join_stages=False)
    for link, method, target in ((TAPE_LINK, STATIC_METHOD, DCB), (TAPE_IMPACT_LINK, IMPACT_METHOD, FRAME)):
        for r in app.recipe_links.confirm_combos(link.kind, method, (target,)):
            assert r.error is None, r.error
    register(app, DCB_CASE, *static_curve(truth))
    for k, (cid, velocity) in enumerate(speeds.items()):
        register(app, cid, *impact_curve(truth, velocity), seed=2 + k)
    return fx, app


def write_two_step(root: Path, *, static: Sequence[str] = (DCB_CASE,), impact: Sequence[str] = tuple(SPEEDS), package: str = DCB,
                   evaluations: int = 20, optimizer: str = "adaptive_lhs@3", static_test: str = TAPE_STATIC.test_id) -> str:
    """정적 단계 → 확정값을 받는 고속 단계의 계획 파일을 쓰고 경로를 돌려준다."""
    def stage(sid: str, test: str, cases: Sequence[str], keys: Sequence[str], tail: str) -> str:
        kind = TAPE_IMPACT if test == TAPE_IMPACT.test_id else TAPE_STATIC
        return (f"  - id: {sid}\n    test: {test}\n    cases: [{', '.join(cases)}]\n    material_keys: [{', '.join(keys)}]\n"
                f"    optimizer: {{id: {optimizer}, max_evaluations: {evaluations}, batch_size: 4}}\n"
                f"    objective: {kind.objective}\n    gate: {{policy: continue_with_warning, profile: {kind.gate_profile}}}\n{tail}")
    text = f"""schema_version: 1
id: two_step
revision: 1
seed: 3
execution_profile: mock_test
project_inputs:
  package: {package}
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
{stage("static", static_test, static, STATIC_KEYS, "    outputs: {lock: static}" + chr(10))}\
{stage("high", TAPE_IMPACT.test_id, impact, RATE_KEYS, "    outputs: {lock: rated}" + chr(10) + "    lock_from: static.static" + chr(10))}\
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""
    path = root / RECIPE
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return RECIPE


__all__ = ["DCB", "DCB_CASE", "FRAME", "GROWS", "IMPACT_METHOD", "METALS", "RATE_KEYS", "RECIPE", "SHRINKS", "SPEEDS",
           "STATIC_KEYS", "coupons", "impact_curve", "make_two_step_project", "register", "static_curve", "write_two_step"]

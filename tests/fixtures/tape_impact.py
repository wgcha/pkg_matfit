"""테이프 고속 시험(단계 28)의 공용 시험 장치: 시험 종류·연결 등록(`tape_impact_registered`), 두 시편과 시험 레시피·케이스가 있는
프로젝트(`make_impact_project`), 계산기로 만든 가상 측정 데이터, 계획 파일. 치수·재료 값은 모두 일반 예시값이고 시험기는 내장
대역, 솔버는 Mock이다."""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from ap_pkg_matfit.application.project_service import ProjectManifest
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.dupont_calc import ImpactCurve, simulate
from ap_pkg_matfit.domain.dupont_case import case_of, laws_of
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, frame_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_frame import TapeFrame, new_frame
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TEST_KINDS
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.make_project import FakeClock, Sleeper

FRAME_A, FRAME_B = "frame_a", "frame_b"                     # 시편 ID(재료 이름이 같고 테이프 폭이 다르다)
METHOD = "dupont_std"
CASES = {"imp_a": (FRAME_A, 2000.0), "imp_b": (FRAME_B, 3000.0)}             # 케이스 → (시편, 팁 속도 mm/s)
MODES = (("panel", "elastic"), ("tape", "cohesive"))
BASELINE = {
    "panel.rho": 2.7e-9, "panel.nu": 0.33, "panel.static_e": 7.0e4,
    "tape.rho": 1.2e-9, "tape.nu": 0.4, "tape.static_e": 200.0, "tape.coh_e": 200.0, "tape.coh_g": 80.0,
    "tape.coh_t0": 3.0, "tape.coh_s0": 6.0, "tape.coh_g1c": 0.15, "tape.coh_g2c": 0.5,
    "tape.coh_t1": 0.3, "tape.coh_edot_t": 2.0, "tape.coh_g1c_inf": 0.25, "tape.coh_edot_g1": 2.0,
}
STATIC_KEYS, RATE_KEYS = ("tape.coh_t0", "tape.coh_g1c"), ("tape.coh_t1", "tape.coh_g1c_inf")
RECIPE = "recipes/tape_impact.yaml"


@contextmanager
def tape_impact_registered() -> Iterator[None]:
    """`TAPE_IMPACT`·`TAPE_IMPACT_LINK`를 전역 등록부에 넣었다가 되돌린다(이미 있으면 그대로)."""
    kind, link = TEST_KINDS.get(TAPE_IMPACT.test_id) is None, RECIPE_LINKS.get(TAPE_IMPACT_LINK.kind) is None
    TEST_KINDS.register(TAPE_IMPACT)
    RECIPE_LINKS.register(TAPE_IMPACT_LINK)
    try:
        yield
    finally:
        if link:
            RECIPE_LINKS.unregister(TAPE_IMPACT_LINK.kind)
        if kind:
            TEST_KINDS.unregister(TAPE_IMPACT.test_id)


def frames() -> dict[str, TapeFrame]:
    first = new_frame()
    return {FRAME_A: first, FRAME_B: replace(first, tape_width_mm=3.0)}


@dataclass
class ImpactProject:
    root: Path
    clock: FakeClock = field(default_factory=FakeClock)         # 앱을 다시 열어도 이어지는 시계(실행 ID가 시각에서 나온다)

    def app(self, mock_options: MockOptions | None = None) -> App:
        """새로 연 앱(시험 종류가 등록되어 있어야 한다)."""
        return build_app(self.root, "mock_test", AppOverrides(clock=self.clock, sleep=Sleeper(), launch_worker=False,
                                                              mock_options=mock_options))


def make_impact_project(tmp_path: Path, *, confirm: bool = True) -> tuple[ImpactProject, App]:
    """PKG `pkg_a`, 재료 이름이 같은 시편 `frame_a`·`frame_b`, 방법 `dupont_std`(두 시편), 케이스 `imp_a`·`imp_b`와 가상 측정
    데이터가 있는 프로젝트. confirm = 두 시편을 확정하고 케이스에 반영한 뒤 종료 시간을 맞춘다."""
    fx = ImpactProject(Path(tmp_path) / "impact")
    app = fx.app()
    ps, svc = app.project_service, app.recipe_links.service(TAPE_IMPACT_LINK.kind)
    ps.init_project("impact_demo", "Impact demo")
    m: ProjectManifest = ps.load()
    ps.save(ProjectManifest(
        schema_version=m.schema_version, project_id=m.project_id, name=m.name, unit_system=m.unit_system,
        packages=(PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))),
                  *(frame_package(k, f) for k, f in frames().items())),
        specimens=(Specimen("spec_a", "pkg_a"), *(Specimen(f"spec_{k}", k) for k in frames())), cases=(),
        baseline=ParameterSet.of(BASELINE), search_bounds=(), default_profile="mock_test"))
    svc.save_method(svc.new_method(METHOD, STANDIN_RIG_ID, (FRAME_A, FRAME_B)))
    for cid, (package_id, velocity) in CASES.items():
        case = svc.case_for_condition(METHOD, cid, f"spec_{package_id}")
        ps.add_case(replace(case, load=tuple({**dict(case.load), "velocity": velocity}.items())), join_stages=False)
        add_measured_dataset(app, cid, measured(package_id, velocity))
    if confirm:
        for r in app.recipe_links.confirm_combos(TAPE_IMPACT_LINK.kind, METHOD, (FRAME_A, FRAME_B)):
            assert r.error is None, r.error
        for cid in CASES:
            ps.apply_auto_end_time(cid)
    return fx, app


def add_measured_dataset(app: App, case_id: str, curve: ImpactCurve) -> None:
    """센서 힘으로 만든 반복 곡선 2개(±1 %, 합성)를 등록한다."""
    app.project_service._register_dataset(case_id, [                                     # noqa: SLF001 - 시험 보조
        CurveSeries(curve.time, curve.force * s, AxisKind.TIME, AxisKind.FORCE, "s", "N", source_sha256=None,
                    synthetic=True, label=f"r{k + 1:02d}") for k, s in enumerate((0.99, 1.01))], BandSpec())


def measured(package_id: str, velocity: float, *, rated: bool = True, end_time: float = 4.0e-4,
             values: Mapping[str, float] | None = None) -> ImpactCurve:
    """`BASELINE`(`values`로 바꾼 것) 재료의 시편을 빠른 계산기로 푼 센서 힘(고른 시각 401개)."""
    frame, spec = frames()[package_id], default_spec()
    state = PlasticErosion().resolve(ParameterSet.of({**BASELINE, **(values or {})}), MODES, "dynamic")
    panel, law = laws_of(frame, {m.material: dict(m.fields) for m in state.materials})
    mass = dict(TAPE_IMPACT.load_defaults)["mass"]
    curve = simulate(case_of(frame, spec, panel, velocity, mass, end_time), law.mode1, rated=rated)
    t = np.linspace(0.0, end_time, 401)
    return replace(curve, time=t, force=np.interp(t, curve.time, curve.force))


def stage_text(stage_id: str, cases: Sequence[str], keys: Sequence[str], *, evaluations: int = 12,
               lock: str = "", lock_from: str = "") -> str:
    """테이프 고속 피팅 단계 하나."""
    lines = [f"  - id: {stage_id}", f"    test: {TAPE_IMPACT.test_id}", f"    cases: [{', '.join(cases)}]",
             f"    material_keys: [{', '.join(keys)}]",
             f"    optimizer: {{id: lhs_search@1, max_evaluations: {evaluations}, batch_size: 4}}",
             f"    objective: {TAPE_IMPACT.objective}",
             f"    gate: {{policy: stop, profile: {TAPE_IMPACT.gate_profile}}}"]
    if lock:
        lines.append(f"    outputs: {{lock: {lock}}}")
    if lock_from:
        lines.append(f"    lock_from: {lock_from}")
    return "\n".join(lines) + "\n"


def write_impact_recipe(root: Path, stages: Sequence[str], *, package: str = FRAME_A, profile: str = "mock_test") -> str:
    """`stage_text`의 단계들로 계획 파일을 쓰고 경로를 돌려준다."""
    text = f"""schema_version: 1
id: tape_impact
revision: 1
seed: 3
execution_profile: {profile}
project_inputs:
  package: {package}
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
{"".join(stages)}publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""
    path = root / RECIPE
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return RECIPE


__all__ = ["BASELINE", "CASES", "FRAME_A", "FRAME_B", "METHOD", "RATE_KEYS", "RECIPE", "STATIC_KEYS", "ImpactProject",
           "add_measured_dataset", "frames", "make_impact_project", "measured", "stage_text", "tape_impact_registered",
           "write_impact_recipe"]

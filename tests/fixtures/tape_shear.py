"""테이프 고속 전단 시험(단계 30)의 공용 시험 장치: 시험 종류·연결 등록(`tape_shear_registered`), 노멀 시편과 전단 시편, 두 시험 레시피와
케이스가 있는 프로젝트(`make_shear_project`), 계산기로 만든 가상 측정 데이터. 치수·재료 값은 모두 일반 예시값이고 시험기는 내장 대역,
솔버는 Mock이다."""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import numpy as np

from ap_pkg_matfit.application.project_service import ProjectManifest
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.application.tape_shear_recipes import TAPE_SHEAR_LINK
from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_shear_calc import ShearCurve, simulate
from ap_pkg_matfit.domain.dupont_shear_case import case_of
from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.geometry import frame_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_frame import TapeFrame, new_frame
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TEST_KINDS, TestKind
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures import tape_impact as normal
from tests.fixtures.tape_impact import MODES, ImpactProject, add_measured_dataset

NORMAL_FRAME, SHEAR_A, SHEAR_B = "frame_a", "shear_a", "shear_b"        # 시편 ID(재료 이름이 같다. 전단 둘은 테이프 폭이 다르다)
NORMAL_METHOD, METHOD = "dupont_std", "shear_std"
SHEAR_CASES = {"shear_2": (SHEAR_A, 2000.0), "shear_3": (SHEAR_B, 3000.0)}      # 케이스 → (시편, 팁 속도 mm/s)
NORMAL_CASES = {"imp_2": 2000.0, "imp_3": 3000.0}
BASELINE = {**normal.BASELINE, "tape.coh_s1": 0.6, "tape.coh_edot_s": 2.0, "tape.coh_g2c_inf": 0.75, "tape.coh_edot_g2": 2.0}
NORMAL_KEYS, NORMAL_RATES = normal.STATIC_KEYS, normal.RATE_KEYS
SHEAR_KEYS, SHEAR_RATES = ("tape.coh_s0", "tape.coh_g2c"), ("tape.coh_s1", "tape.coh_g2c_inf")
MASS = dict(TAPE_SHEAR.load_defaults)["mass"]


@contextmanager
def tape_shear_registered() -> Iterator[None]:
    """`TAPE_SHEAR`·`TAPE_SHEAR_LINK`를 전역 등록부에 넣었다가 되돌린다(이미 있으면 그대로)."""
    kind, link = TEST_KINDS.get(TAPE_SHEAR.test_id) is None, RECIPE_LINKS.get(TAPE_SHEAR_LINK.kind) is None
    TEST_KINDS.register(TAPE_SHEAR)
    RECIPE_LINKS.register(TAPE_SHEAR_LINK)
    try:
        yield
    finally:
        if link:
            RECIPE_LINKS.unregister(TAPE_SHEAR_LINK.kind)
        if kind:
            TEST_KINDS.unregister(TAPE_SHEAR.test_id)


def shear_frames() -> dict[str, TapeFrame]:
    first = replace(new_frame(), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0)
    return {SHEAR_A: first, SHEAR_B: replace(first, tape_width_mm=2.5)}


def make_shear_project(tmp_path: Path) -> tuple[ImpactProject, App]:
    """노멀 시편 하나와 전단 시편 둘, 방법 둘, 확정하고 데이터를 붙인 케이스 넷이 있는 프로젝트."""
    fx = ImpactProject(Path(tmp_path) / "shear")
    app = fx.app()
    ps, links = app.project_service, app.recipe_links
    ps.init_project("shear_demo", "Shear demo")
    m: ProjectManifest = ps.load()
    frames = {NORMAL_FRAME: new_frame(), **shear_frames()}
    ps.save(replace(m, packages=tuple(frame_package(k, f) for k, f in frames.items()), default_profile="mock_test",
                    specimens=tuple(Specimen(f"spec_{k}", k) for k in frames), cases=(), baseline=ParameterSet.of(BASELINE)))
    for link, method, targets, cases in (
            (TAPE_IMPACT_LINK, NORMAL_METHOD, (NORMAL_FRAME,), {k: (NORMAL_FRAME, v) for k, v in NORMAL_CASES.items()}),
            (TAPE_SHEAR_LINK, METHOD, (SHEAR_A, SHEAR_B), SHEAR_CASES)):
        svc = links.service(link.kind)
        svc.save_method(svc.new_method(method, STANDIN_RIG_ID, targets))
        for cid, (package_id, velocity) in cases.items():
            case = svc.case_for_condition(method, cid, f"spec_{package_id}")
            ps.add_case(replace(case, load=tuple({**dict(case.load), "velocity": velocity}.items())), join_stages=False)
        for r in links.confirm_combos(link.kind, method, targets):
            assert r.error is None, r.error
    for cid, velocity in NORMAL_CASES.items():
        add_measured_dataset(app, cid, normal.measured(NORMAL_FRAME, velocity))
    for cid, (package_id, velocity) in SHEAR_CASES.items():
        add_measured_dataset(app, cid, measured(package_id, velocity))
    for cid in (*NORMAL_CASES, *SHEAR_CASES):
        ps.apply_auto_end_time(cid)
    return fx, app


def measured(package_id: str, velocity: float, *, rated: bool = True, end_time: float = 4.0e-4,
             values: Mapping[str, float] | None = None) -> ShearCurve:
    """`BASELINE`(`values`로 바꾼 것) 재료의 시편을 빠른 계산기로 푼 센서 힘(고른 시각 401개)."""
    frame = shear_frames()[package_id]
    state = PlasticErosion().resolve(ParameterSet.of({**BASELINE, **(values or {})}), MODES, "dynamic")
    panel, law = laws_of(frame, {m.material: dict(m.fields) for m in state.materials})
    curve = simulate(case_of(frame, default_shear_spec(), panel, law.mode1, velocity, MASS, end_time), law.mode2, rated=rated)
    t = np.linspace(0.0, end_time, 401)
    return replace(curve, time=t, force=np.interp(t, curve.time, curve.force))


def stage(kind: TestKind, stage_id: str, cases: Sequence[str], keys: Sequence[str], *, evaluations: int = 12, lock: str = "",
          lock_from: str = "") -> str:
    """`kind` 시험의 피팅 단계 하나(`tape_impact.write_impact_recipe`에 넣는다)."""
    text = normal.stage_text(stage_id, cases, keys, evaluations=evaluations, lock=lock, lock_from=lock_from)
    for name in ("test_id", "objective", "gate_profile"):
        text = text.replace(f"{getattr(TAPE_IMPACT, name)}\n" if name == "objective" else getattr(TAPE_IMPACT, name),
                            getattr(kind, name) + ("\n" if name == "objective" else ""))
    return text

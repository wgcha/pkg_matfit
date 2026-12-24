"""듀폰 지그 고속 케이스의 순수 변환(계약 stage28-tape-impact §8.1). 치수·재료는 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.dupont_case import case_of, laws_of, offset_note
from ap_pkg_matfit.domain.dupont_plate import plate_spring
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tape_plan import ArmElastic
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

FRAME, SPEC = new_frame(), default_spec()
PANEL = ArmElastic(7.0e4, 0.33, 2.7e-9)
VALUES = {
    "panel.static_e": 7.0e4, "panel.nu": 0.33, "panel.rho": 2.7e-9,
    "tape.static_e": 200.0, "tape.nu": 0.4, "tape.rho": 1.2e-9, "tape.coh_t0": 5.0, "tape.coh_s0": 10.0,
    "tape.coh_g1c": 0.4, "tape.coh_g2c": 1.0,
    "tape.coh_t1": 0.5, "tape.coh_edot_t": 2.0, "tape.coh_g1c_inf": 0.8, "tape.coh_edot_g1": 2.0}


def fields(rate: str = "dynamic", **changes: float):
    state = PlasticErosion().resolve(ParameterSet.of({**VALUES, **{f"tape.{k}": v for k, v in changes.items()}}),
                                     (("panel", "elastic"), ("tape", "cohesive")), rate)
    return {m.material: dict(m.fields) for m in state.materials}


def failure(call) -> MatfitError:
    with pytest.raises(MatfitError) as e:
        call()
    return e.value


def test_material_fields_become_the_panel_and_the_law():
    panel, law = laws_of(FRAME, fields())
    assert panel == PANEL and law.mode1 == ModeLaw(200.0, 5.0, 0.4, 0.0, 0.5, 2.0, 0.8, 2.0)
    assert laws_of(FRAME, fields("static"))[1].mode1 == ModeLaw(200.0, 5.0, 0.4)
    yielding = {**fields(), "panel": {"e": 7e4, "pr": 0.33, "ro": 2.7e-9, "sigy": 270.0}}
    assert laws_of(FRAME, yielding)[0] == replace(PANEL, yield_mpa=270.0)


def test_missing_and_impossible_values_say_what_to_do():
    got = fields()
    e = failure(lambda: laws_of(FRAME, {"tape": got["tape"], "panel": {"pr": 0.3}}))
    assert e.code is ErrorCode.INVALID_INPUT and "창판 재료의 탄성계수·밀도 값이 없습니다" in e.message
    e = failure(lambda: laws_of(FRAME, {"panel": got["panel"]}))
    assert e.code is ErrorCode.INVALID_INPUT and "테이프 재료의 최대 응력과 파괴 에너지가 없습니다" in e.message
    for changes, what in (({"coh_t0": 50.0}, "모드 I)"), ({"coh_s0": 50.0}, "모드 II)")):
        e = failure(lambda changes=changes: laws_of(FRAME, fields(**changes)))
        assert e.code is ErrorCode.NUMERICAL_FAILURE and what in e.message


def test_default_layout_becomes_masses_and_springs():
    case = case_of(FRAME, SPEC, PANEL, 4000.0, 5.0e-5, 6.0e-4)
    assert (case.tip_t, case.velocity_mm_s, case.end_time_s, case.area_mm2, case.tape_mm, case.damping) == (
        5.0e-5, 4000.0, 6.0e-4, 248.0, 0.1, 0.05)
    assert case.energy_mj == pytest.approx(400.0)
    assert (case.center_t, case.edge_t) == pytest.approx((3.969e-6, 5.9535e-6), rel=1e-9)      # 35×35×3 알루미늄 9.92 g
    # 접촉 2·E/(1−ν²)·10, 휨 E·t³/(12(1−ν²)) ÷ (0.0116·31²)
    assert case.contact_stiffness == pytest.approx(1.5711e6, rel=1e-4)
    assert case.panel_stiffness == pytest.approx(1.5855e4, rel=1e-3)
    plate = plate_spring(FRAME, SPEC)
    assert (case.plate_stiffness, case.plate_t) == (plate.stiffness, plate.mass_t)


def test_the_short_side_and_the_tip_material_count():
    base = case_of(FRAME, SPEC, PANEL, 4000.0, 5.0e-5, 6.0e-4)
    long_ = replace(FRAME, tape_b_mm=43.0, panel_b_mm=45.0)
    assert case_of(long_, SPEC, PANEL, 4000.0, 5.0e-5, 6.0e-4).panel_stiffness == base.panel_stiffness
    steel = replace(SPEC, tip=replace(SPEC.tip, material=ImpactorSpec("steel")))
    got = case_of(FRAME, steel, PANEL, 4000.0, 5.0e-5, 6.0e-4)
    added = (1 - 0.3 ** 2) / 2.1e5 / 20.0
    assert 1.0 / got.contact_stiffness == pytest.approx(1.0 / base.contact_stiffness + added, rel=1e-9)
    empty = replace(SPEC, tip=replace(SPEC.tip, material=ImpactorSpec("custom")))
    assert "팁 재질의 탄성계수와 푸아송비가 비어 있습니다" in failure(
        lambda: case_of(FRAME, empty, PANEL, 4000.0, 5.0e-5, 6.0e-4)).message


def test_only_an_off_centre_hit_is_noted():
    """구멍의 위치는 강성 식이 담으므로 알리지 않고, 지그 판과 시편을 반대로 옮겨 가운데로 돌아오면 벗어난 것이 아니다."""
    plate = replace(SPEC.jig_plate, offset_a_mm=1.0, opening=replace(SPEC.jig_plate.opening, offset_a_mm=-1.0))
    assert offset_note(SPEC) == "" and offset_note(replace(SPEC, jig_plate=plate, specimen_offset_a_mm=-1.0)) == ""
    assert "시편이 받침 가운데에서 1 mm 벗어나" in offset_note(replace(SPEC, jig_plate=plate))
    assert "팁이 시편 가운데에서 5 mm 벗어나" in offset_note(
        replace(SPEC, tip=replace(SPEC.tip, offset_a_mm=3.0, offset_b_mm=4.0)))

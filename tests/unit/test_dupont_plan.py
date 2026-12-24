"""테이프 고속 시험의 시간 간격 어림과 하중 경고(계약 stage28-tape-impact §5·§6). 재료값은 모두 일반 예시값이다."""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.cohesive import CohesiveLaw, ModeLaw
from ap_pkg_matfit.domain.dupont_calc import simulate
from ap_pkg_matfit.domain.dupont_case import case_of
from ap_pkg_matfit.domain.dupont_geometry import build_assembly
from ap_pkg_matfit.domain.dupont_mesh import mesh_dupont
from ap_pkg_matfit.domain.dupont_plan import _panel_stress, estimate_steps, load_issues, step_issues
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tape_plan import ArmElastic

PANEL = ArmElastic(7.0e4, 0.33, 2.7e-9)
MODE1 = ModeLaw(200.0, 5.0, 0.4, 0.0, 0.5, 2.0, 0.8, 1.0)
LAW = CohesiveLaw(1.1e-9, MODE1, ModeLaw(70.0, 8.0, 2.0))
SPEC = default_spec()


def assembled(spec=SPEC, **frame):
    parts, config = rig()
    fixed = fixed_parts(parts, config)
    asm = build_assembly(config, fixed, replace(new_frame(), **frame), spec)
    return asm, mesh_dupont(asm, IdPlan(), (), fixed)[0]


ASM, MESH = assembled()


def test_metal_sets_the_time_step():
    """기본 배치: 0.5 mm 창판 요소가 정한다. 0.9·0.5/√(E(1−ν)/((1+ν)(1−2ν)ρ)) = 7.26e-8 s, 1 ms에 약 1.4만 스텝."""
    est = estimate_steps(ASM, MESH, PANEL, LAW, 1.0e-3)
    speed = math.sqrt(7.0e4 * 0.67 / (1.33 * 0.34 * 2.7e-9))
    assert est.dt_s == pytest.approx(0.9 * 0.5 / speed, rel=1e-6) and est.part == "panel"
    assert est.steps == 13_773 and est.mass_added == 0.0


def test_thin_stiff_tape_sets_the_time_step():
    asm, mesh = assembled(tape_thickness_mm=0.05)
    law = replace(LAW, mode1=replace(MODE1, modulus=2000.0))
    est = estimate_steps(asm, mesh, PANEL, law, 1.0e-3)
    assert est.part == "tape" and est.dt_s == pytest.approx(0.9 * 0.05 * math.sqrt(1.1e-9 / 2000.0))
    # DT2MS 5e-8 s: 금속은 그대로이고 테이프만 (5e-8/3.71e-8)² − 1 = 82 % 늘어난다
    scaled = estimate_steps(asm, mesh, PANEL, law, 1.0e-3, -5.0e-8)
    assert scaled.dt_s == pytest.approx(4.5e-8) and scaled.mass_added == pytest.approx(0.8182, rel=1e-3)
    warning, = step_issues(scaled, -5.0e-8)
    assert warning.severity == "warning" and "DT2MS의 크기를 줄이세요" in warning.message
    assert step_issues(est, None) == ()
    small = estimate_steps(asm, mesh, PANEL, law, 1.0e-3, -3.75e-8)
    assert 0 < small.mass_added < 0.05 and step_issues(small, -3.75e-8) == ()
    assert estimate_steps(asm, mesh, PANEL, law, 1.0e-3, 2.0e-8).dt_s == pytest.approx(1.8e-8)      # 양수면 그 값으로 맞춘다


def test_elastic_tip_counts_and_rigid_tip_does_not():
    """팁 앞면 첫 층 0.25 mm: 강체면 상관없고, 강철이면 시간 간격을 정한다."""
    asm = replace(ASM, spec=replace(SPEC, tip=replace(SPEC.tip, material=ImpactorSpec("steel"))))
    est = estimate_steps(asm, MESH, PANEL, LAW, 1.0e-3)
    assert est.part == "tip" and est.dt_s < estimate_steps(ASM, MESH, PANEL, LAW, 1.0e-3).dt_s


LOAD = {"velocity": 4000.0, "mass_t": 5.0e-5, "end_time_s": 1.0e-3, "rated": True, "tape_rate": 1.0e4,
        "panel_travel_mm": 5.0, "panel_force_n": 3000.0}


def warnings(panel=PANEL, law=LAW, **load):
    found = load_issues(ASM, panel, law, **{**LOAD, **load})
    assert all(i.severity == "warning" for i in found)
    return [(i.path, i.message) for i in found]


def test_default_load_has_no_warning():
    assert warnings() == []


def test_energy_warning():
    """필요한 에너지 = 1.5 × G × 248 mm². 속도 항을 켜면 G1C_INF 0.8(297.6 mJ), 끄면 G1C 0.4(148.8 mJ)."""
    edge = 2.0 * 297.6 / 4000.0 ** 2
    assert warnings(mass_t=edge * 1.0001) == []
    (path, msg), = warnings(mass_t=edge * 0.99)
    assert path == "load.mass" and "198.4 mJ" in msg and "3.8e-05 t(38 g) 이상" in msg and "고속 파괴에너지" in msg
    (_path, msg), = warnings(velocity=2500.0, mass_t=5.6e-6)
    assert msg.startswith("충격 에너지(17.5 mJ)")
    assert warnings(mass_t=edge * 0.51, rated=False) == []
    (_path, msg), = warnings(mass_t=edge * 0.49, rated=False)
    assert "99.2 mJ" in msg and "고속" not in msg
    static = CohesiveLaw(1.1e-9, ModeLaw(200.0, 5.0, 0.4), LAW.mode2)        # 고속 값이 없으면 켜도 G1C
    assert warnings(law=static, mass_t=edge * 0.51) == []


def test_energy_at_the_speed_of_the_tape():
    """속도가 오르면 파괴 에너지가 0.4 → 0.15로 줄어드는 테이프: 빠르면 1.5·0.15·248 = 55.8 mJ, 1 /s에서는 0.4 − 0.25/e =
    0.308로 114.6 mJ이 필요하다. 항복하지 않아 속도를 모르면 큰 쪽(148.8 mJ)으로 본다."""
    law = replace(LAW, mode1=replace(MODE1, energy_inf=0.15))
    for rate, need in ((1.0e4, 55.8), (1.0, 114.6), (None, 148.8)):
        edge = 2.0 * need / 4000.0 ** 2
        assert warnings(law=law, tape_rate=rate, mass_t=1.01 * edge) == []
        assert [p for p, _m in warnings(law=law, tape_rate=rate, mass_t=0.99 * edge)] == ["load.mass"]


def test_travel_warning():
    assert warnings(panel_travel_mm=11.8) == []
    (path, msg), = warnings(panel_travel_mm=13.0)
    assert path == "load.end_time" and "어림 13 mm, 여유 11.9 mm" in msg and "0.00091 s 이하" in msg


def test_tape_element_warning():
    """강하고 잘 깨지는 테이프(T 60, G 0.2): 창판 쪽 진행대 (7e4·0.2/60²)^¼·3^¾ = 3.2 mm → 폭 2 mm에 3개 이상."""
    law = replace(LAW, mode1=ModeLaw(20000.0, 60.0, 0.2))
    assert warnings(law=law) == []
    asm = replace(ASM, spec=replace(SPEC, mesh=replace(SPEC.mesh, tape_width_elements=2)))
    issue, = load_issues(asm, PANEL, law, **LOAD)
    assert issue.path == "spec.mesh.tape_width_elements" and "3개 이상" in issue.message
    assert load_issues(asm, PANEL, LAW, **LOAD) == ()


def test_panel_yield_warning():
    """3F/(2πt²)·((1+ν)·ln(2a/(πr)) + 0.435), 휘는 힘 F 3 kN·t 3·a 31·r 10 → 213 MPa, 때리는 순간의 여유 1.7배 → 362 MPa."""
    assert warnings(replace(PANEL, yield_mpa=364.0)) == []
    (path, msg), = warnings(replace(PANEL, yield_mpa=360.0))
    assert path == "frame.panel_thickness_mm" and "362 MPa" in msg and "360 MPa" in msg


def test_the_example_tape_does_not_bend_the_panel_into_yield():
    """기본 배치·예시 테이프·50 g: 팁 접촉력으로 어림하면 1 m/s에서도 272 MPa가 나오지만, 판을 따로 푼 응력은 1·2·3 m/s에서
    83·128·130 MPa다. 어림은 그보다 작지 않고 2배를 넘지 않는다."""
    law = ModeLaw(200.0, 3.0, 0.15, 0.0, 0.3, 2.0, 0.25, 2.0)
    for velocity, solved in ((1000.0, 83.0), (2000.0, 128.0), (3000.0, 130.0)):
        force = simulate(case_of(ASM.frame, SPEC, PANEL, velocity, 5.0e-5, 6.0e-4), law, rated=True).bend_force_max
        assert solved <= _panel_stress(ASM, PANEL, force) <= 2.0 * solved

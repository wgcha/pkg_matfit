"""테이프 고속 탭의 화면 자료(계약 stage28-tape-impact §10): 도식 배치가 조립과 같은 자리인지, 칸마다의 치수선, 하중의 어림 줄.
치수·재료 값은 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import fields, replace

import pytest
from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain.dupont_calc import simulate
from ap_pkg_matfit.domain.dupont_case import case_of, laws_of
from ap_pkg_matfit.domain.dupont_geometry import build_assembly
from ap_pkg_matfit.domain.dupont_spec import DupontSpec, default_spec
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.ui import tape_impact_model as tm
from tests.fixtures.tape_impact import BASELINE, MODES

FRAME = new_frame()
MATERIALS = tm.material_fields(PlasticErosion(), ParameterSet.of(BASELINE), MODES)


def _shifted() -> DupontSpec:
    s = default_spec()
    return replace(s, supports=replace(s.supports, offset_a_mm=0.5, offset_b_mm=-0.5),
                   jig_plate=replace(s.jig_plate, offset_a_mm=1.0, offset_b_mm=0.25,
                                     opening=Opening("rect", None, 24.0, 20.0, -0.5, 0.75)),
                   specimen_offset_a_mm=0.5, specimen_offset_b_mm=1.0,
                   tip=replace(s.tip, diameter_mm=12.0, offset_a_mm=1.5, offset_b_mm=-1.0))


def _assembly(spec: DupontSpec):  # noqa: ANN202
    parts, config = rig()
    return build_assembly(config, fixed_parts(parts, config), FRAME, spec)


def test_offsets_add_up_in_assembly_order():
    at = tm.place(_shifted(), FRAME)
    assert at.base == (0.5, -0.5) and (at.plate.a, at.plate.b) == (1.5, -0.25)
    assert (at.hole.a, at.hole.b, at.hole.size_a, at.hole.size_b) == (1.0, 0.5, 24.0, 20.0) and not at.round_hole
    assert at.specimen == (2.0, 0.75) and (at.tip.a, at.tip.b) == (3.5, -0.25)
    assert at.supports[1].a - at.supports[0].a == default_spec().supports.span_mm
    assert at.panel_top == pytest.approx(at.top - FRAME.tape_thickness_mm)
    assert at.tip_low - at.panel_top == pytest.approx(default_spec().tip.initial_gap_mm)


def test_cut_goes_through_the_tip():
    at = tm.place(_shifted(), FRAME)
    assert at.hole_cut() == (-11.0, 13.0)
    (left, right) = at.tape_cut()
    assert left[1] - left[0] == pytest.approx(FRAME.tape_width_mm) and right[1] == pytest.approx(2.0 + FRAME.tape_a_mm / 2)
    round_ = tm.place(replace(default_spec(), tip=replace(default_spec().tip, offset_b_mm=6.0)), FRAME)
    r = default_spec().jig_plate.opening.diameter_mm / 2.0
    assert round_.hole_cut()[1] == pytest.approx((r ** 2 - 36.0) ** 0.5)                # 가운데를 벗어나면 좁아진다
    assert tm.place(default_spec(), None).tape_cut() == ()                              # 시편이 없어도 그린다


def test_every_length_field_has_a_dimension():
    dims = tm.dimensions(tm.place(_shifted(), FRAME))
    spec = default_spec()
    keys = {f"{part}.{f.name}" for part in ("supports", "jig_plate", "tip") for f in fields(getattr(spec, part))
            if f.name.endswith("_mm") and not f.name.startswith("pin_")}                # 돌출 핀은 소형충격 팁만 쓴다
    keys -= {"tip.cap_radius_mm"}                                                       # 끝 R은 팁 앞면을 칠한다
    keys |= {f"jig_plate.opening.{f.name}" for f in fields(Opening) if f.name.endswith("_mm")}
    assert keys | {"specimen_offset_a_mm", "specimen_offset_b_mm"} == set(dims)
    size = {"supports.span_mm": 50.0, "jig_plate.opening.size_b_mm": 20.0, "tip.diameter_mm": 12.0, "tip.offset_a_mm": 1.5,
            "specimen_offset_b_mm": 1.0}
    for key, want in size.items():
        (a0, b0), (a1, b1) = dims[key].start, dims[key].end
        assert abs(a1 - a0) + abs(b1 - b0) == pytest.approx(want), key
    assert dims["tip.diameter_mm"].view == "cut" and dims["jig_plate.opening.size_a_mm"].view == "top"


def test_missing_material_values_are_named():
    def head(p: str) -> str:
        return {"static_e": "E", "coh_t0": "수직 강도"}.get(p, p)
    assert tm.missing_values(FRAME, BASELINE, head) == ""
    known = {k: v for k, v in BASELINE.items() if k not in ("panel.static_e", "tape.coh_t0")}
    text = tm.missing_values(FRAME, known, head)
    assert text.startswith("창판(panel)의 E / 테이프(tape)의 수직 강도 값이 없어") and text.endswith("재료 표에 넣으세요")


def test_estimate_uses_the_quick_calculation():
    asm = _assembly(default_spec())
    v, m, end = 2000.0, 5.0e-5, 4.0e-4
    out = tm.estimate(asm, MATERIALS, v, m, end)
    panel, law = laws_of(FRAME, MATERIALS)
    curve = simulate(case_of(FRAME, asm.spec, panel, v, m, end), law.mode1, rated=True)
    assert out.line == (f"충격 에너지 {0.5 * m * v * v:.3g} mJ / 필요한 에너지 {law.mode1.energy_at(curve.rate) * FRAME.area_mm2:.3g} mJ / "
                        f"테이프 속도 {curve.rate:.3g} /s / 예상: {curve.break_time * 1e3:.3g} ms에 떨어짐")
    assert out.warnings == ()
    slow = tm.estimate(asm, MATERIALS, 300.0, m, end)
    assert "예상: 떨어지지 않음(끊어지는 벌어짐의" in slow.line and slow.warnings
    off = tm.estimate(_assembly(_shifted()), MATERIALS, v, m, end)
    assert any("빠른 계산이 부정확합니다" in w for w in off.warnings)


def test_same_values_are_not_solved_again(monkeypatch):
    calls = []
    real = tm.simulate
    monkeypatch.setattr(tm, "simulate", lambda *a, **k: calls.append(1) or real(*a, **k))
    asm = _assembly(default_spec())
    for _ in range(3):
        tm.estimate(asm, MATERIALS, 2345.0, 5.0e-5, 4.0e-4)
    assert len(calls) == 1
    tm.estimate(asm, MATERIALS, 2346.0, 5.0e-5, 4.0e-4)
    assert len(calls) == 2


def test_material_table_gaps_raise():
    with pytest.raises(MatfitError):
        tm.material_fields(PlasticErosion(), ParameterSet.of({k: v for k, v in BASELINE.items() if k != "panel.static_e"}), MODES)

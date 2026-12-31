"""층별 강도의 단면 계산(계약 stage38-bend-goals §7): 식, 배치·블록·스팬 이동, 계산하지 않는 경우, 알림, 반복 통계, 표(CSV).

치수와 재료값은 모두 지어낸 값이다."""
from __future__ import annotations

import csv
import dataclasses
import io

import numpy as np
import pytest
from test_overmold import multi, om
from test_pkg_blocks import _deck, _section_ei, _sim_case, pkg2, pkg3, setup

from ap_pkg_matfit.domain.bend_strength import (
    AT_LEAST, AT_PEAK, COMPRESSION, CSV_HEADER, ON_EDGE, REFERENCE, STRENGTH, UNKNOWN_STACK, BeamStress, BreakLoad,
    StageStrength, beam_stress, bend_strength_csv, case_strength, has_values,
)
from ap_pkg_matfit.domain.curves import FlexureGeometry, flexural_stress
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec, build_geometry

E = {"die": 120000.0, "emc": 18000.0, "film": 3000.0}
WIDTH = 5.0


def pkg(*layers: Layer) -> PackageSpec:
    return PackageSpec("p", 14.0, WIDTH, layers)


def geom(p: PackageSpec, test: str = "bending.3point@1", **kw):
    return build_geometry(p, setup(test, **kw))


def factors(p: PackageSpec, test: str = "bending.3point@1", **kw) -> dict[int, float | None]:
    b = beam_stress(geom(p, test, **kw), E)
    assert b.reason == ""
    return {la.layer: la.per_newton for la in b.layers}


def hand(rects, x_moment: float) -> list[float]:
    """변환 단면 손계산. rects = (E, 폭, z0, z1) → 각 사각형 아랫면의 응력(인장 +)."""
    ea = sum(e * w * (b - a) for e, w, a, b in rects)
    zn = sum(e * w * (b - a) * (a + b) / 2 for e, w, a, b in rects) / ea
    return [x_moment * e * (zn - a) / _section_ei(rects) for e, _w, a, _b in rects]


# ---------------------------------------------------------------- 어느 면이 인장인가

def test_punch_pushes_down_from_above_so_the_support_side_is_in_tension(tmp_path):
    """누르개는 시편 위에 있고 아래(-z)로 움직이며, 받침은 아래에 있다. 배치가 rear면 PKG의 맨 위층이 아래로 온다."""
    p = pkg(Layer("bottom", 0.2, "die"), Layer("top", 0.3, "emc"))
    for test in ("bending.3point@1", "bending.4point@1"):
        g = geom(p, test)
        assert all(j.center_z > g.layer_z[-1] for j in g.jigs if j.role == "punch")
        assert all(j.center_z < g.layer_z[0] for j in g.jigs if j.role == "support")
    _deck(tmp_path, _sim_case(p, setup()), "d")
    (deck,) = [t for f in tmp_path.rglob("*.k") if "*BOUNDARY_PRESCRIBED_MOTION_RIGID" in (t := f.read_text(encoding="utf-8").splitlines())]
    row = deck[deck.index("*BOUNDARY_PRESCRIBED_MOTION_RIGID") + 2].split()
    assert row[1] == "3" and float(row[4]) < 0                               # z 방향, 아래로
    assert [la.name for la in geom(p).layers] == ["bottom", "top"]
    assert [la.name for la in geom(p, orientation="rear").layers] == ["top", "bottom"]


# ---------------------------------------------------------------- 식

def test_one_layer_is_the_flexural_stress_formula():
    p = pkg(Layer("die", 0.4, "die"))
    g3 = geom(p)
    (k,) = factors(p).values()
    assert 25.0 * k == pytest.approx(3 * 25.0 * g3.flexure.span_mm / (2 * WIDTH * 0.4 ** 2)) == pytest.approx(flexural_stress(25.0, g3.flexure))
    g4 = geom(p, "bending.4point@1")
    (k4,) = factors(p, "bending.4point@1").values()
    assert g4.flexure.load_span_mm and k4 == pytest.approx(flexural_stress(1.0, g4.flexure)) and k4 < k


@pytest.mark.parametrize("layers", [
    ((0.2, "die"), (0.3, "emc")),
    ((0.15, "emc"), (0.2, "die"), (0.1, "film"))])
def test_layers_match_the_transformed_section(layers):
    p = pkg(*(Layer(f"l{i}", t, m) for i, (t, m) in enumerate(layers)))
    span = geom(p).flexure.span_mm
    z, rects = 0.0, []
    for t, m in layers:
        rects.append((E[m], WIDTH, z, z + t))
        z += t
    want = hand(rects, span / 4)
    got = factors(p)
    assert [got[i] for i in range(len(layers))] == [pytest.approx(w) if w > 0 else None for w in want]
    assert got[0] is not None and None in got.values()                       # 누르개 쪽 어느 층에는 인장이 없다


def test_turning_the_specimen_over_puts_the_other_face_in_tension():
    p = pkg(Layer("bottom", 0.2, "die"), Layer("top", 0.3, "emc"))
    front, rear = beam_stress(geom(p), E), beam_stress(geom(p, orientation="rear"), E)
    assert [la.name for la in front.layers] == ["bottom", "top"] and [la.name for la in rear.layers] == ["top", "bottom"]
    assert [la.layer for la in rear.layers] == [1, 0]                        # 층 번호는 PKG의 것 그대로
    want = hand([(E["emc"], WIDTH, 0.0, 0.3), (E["die"], WIDTH, 0.3, 0.5)], 2.5)
    assert [la.per_newton for la in rear.layers] == [pytest.approx(w) if w > 0 else None for w in want]
    flipped = pkg(Layer("top", 0.3, "emc"), Layer("bottom", 0.2, "die"))
    assert [la.per_newton for la in beam_stress(geom(flipped), E).layers] == [pytest.approx(la.per_newton) if la.per_newton else None
                                                                              for la in rear.layers]


def test_bend_line_along_the_length_uses_the_length_as_width():
    p = PackageSpec("p", 14.0, 12.0, (Layer("die", 0.4, "die"),))
    a, b = factors(p)[0], factors(p, bend_line="along_length")[0]
    assert a == pytest.approx(3 * 10 / (2 * 12 * 0.16)) and b == pytest.approx(3 * 10 / (2 * 14 * 0.16))


# ---------------------------------------------------------------- 블록·스팬 이동

def test_blocks_count_only_where_the_punch_is():
    """바닥 14×12 위 6×4 블록(중심 0.5): 누르개가 블록 위면 세 층, 옆으로 옮기면 바닥 층만."""
    over = factors(pkg2(), jig_overrides=(("support_span_mm", 6.0),))
    rects = [(E["die"], 12.0, 0.0, 0.2), (E["die"], 4.0, 0.2, 0.3), (E["emc"], 4.0, 0.3, 0.5)]
    assert [over[i] for i in range(3)] == [pytest.approx(w) if w > 0 else None for w in hand(rects, 1.5)]
    beside = factors(pkg2(top=(3.0, 4.0)), jig_overrides=(("support_span_mm", 6.0),), span_offset_mm=-2.5)
    assert set(beside) == {0} and beside[0] == pytest.approx(3 * 6 / (2 * 12 * 0.2 ** 2))
    turned = factors(pkg2(dx=0.5, dy=1.0), jig_overrides=(("support_span_mm", 6.0),), bend_line="along_length")
    want = hand([(E["die"], 14.0, 0.0, 0.2), (E["die"], 6.0, 0.2, 0.3), (E["emc"], 6.0, 0.3, 0.5)], 1.5)
    assert turned[0] == pytest.approx(want[0])                               # 폭 = 굽힘선 방향의 블록 길이


def test_blocks_side_by_side_along_the_punch_line_both_carry_load():
    p = PackageSpec("p", 14.0, 12.0, (Layer("sub", 0.2, "die"), Layer("a", 0.2, "emc", block=1), Layer("b", 0.2, "emc", block=2)),
                    blocks=(Block("base", 14.0, 12.0), Block("a", 6.0, 4.0, 0, 0.0, -3.0), Block("b", 6.0, 4.0, 0, 0.0, 3.0)))
    got = factors(p)
    want = hand([(E["die"], 12.0, 0.0, 0.2), (E["emc"], 8.0, 0.2, 0.4)], 2.5)
    assert got[0] == pytest.approx(want[0]) and set(got) == {0, 1, 2}


def test_mold_around_a_die_is_a_hollow_section():
    p = om()                                                                 # 기판 14, 다이 5 폭, 몰딩 9 폭
    span = (("support_span_mm", 6.0),)                                       # 뒤집으면 받침이 몰딩에 닿는 스팬
    got = beam_stress(geom(p, jig_overrides=span), E)
    sub, die, top = E["die"], E["die"], E["emc"]
    rects = [(sub, 14.0, 0.0, 0.2), (die, 5.0, 0.2, 0.4), (top, 4.0, 0.2, 0.4), (top, 9.0, 0.4, 0.65)]
    want = hand(rects, 1.5)
    by = {la.name: la.per_newton for la in got.layers}
    assert by["sub"] == pytest.approx(want[0])
    assert by["die"] == (pytest.approx(want[1]) if want[1] > 0 else None)
    assert by["mold"] == (pytest.approx(want[2]) if want[2] > 0 else None)
    rear = beam_stress(geom(p, orientation="rear", jig_overrides=span), E)
    h = 0.65
    want = hand([(e, w, h - b, h - a) for e, w, a, b in rects], 1.5)
    by = {la.name: la.per_newton for la in rear.layers}
    assert by["mold"] == pytest.approx(want[3]) and by["die"] == pytest.approx(want[1]) and rear.thickness_mm == pytest.approx(h)
    stacked = beam_stress(geom(multi(), span_offset_mm=0.5), E)              # 다이 접착층 포함 5층 + 몰딩 2층
    assert [la.name for la in stacked.layers] == ["sub", "daf", "mold_lo", "die1", "die2", "mold_hi"]


def test_a_thinner_place_with_higher_stress_is_pointed_out():
    """작은 블록 옆에서 바닥만 남는 자리는 모멘트가 작아도 응력이 더 클 수 있다."""
    span = (("support_span_mm", 6.0),)
    b = beam_stress(geom(pkg2(dx=0.0, dy=0.0, top=(1.0, 12.0)), jig_overrides=span), E)
    want = 3 * 6 / (2 * 12 * 0.2 ** 2) * (3.0 - 0.5) / 3.0 / b.layers[0].per_newton
    assert want > 1 and f"{want:.1f}배" in b.edge_note and "sub" in b.edge_note and "0.5 mm" in b.edge_note
    wide = beam_stress(geom(pkg2(dx=0.0, dy=0.0, top=(13.0, 12.0)), jig_overrides=span), E)
    assert wide.edge_note == "" and beam_stress(geom(pkg(Layer("d", 0.4, "die"))), E).edge_note == ""
    assert b.edge_note in case_strength("c", b, [BreakLoad("r01", 1.0, 0.01)]).notes


# ---------------------------------------------------------------- 계산하지 않는 경우

@pytest.mark.parametrize(("layers", "words"), [
    ((Layer("a", 0.2, "die"), Layer("tape", 0.05, "tape"), Layer("b", 0.2, "die")), ("연질층", "tape")),
    ((Layer("a", 0.2, "die"), Layer("b", 0.2, "emc", bonded_to_below=False)), ("붙지 않은 층", "(b)")),
    ((Layer("a", 0.2, "die"), Layer("card", 0.2, "raw")), ("탄성계수", "raw"))])
def test_no_number_when_the_formula_does_not_hold(layers, words):
    b = beam_stress(geom(pkg(*layers)), {**E, "tape": 1.0})
    c = case_strength("c1", b, [BreakLoad("r01", 10.0, 0.1)], chosen=0)
    assert all(w in c.reason for w in words) and c.layers == () and c.choices() == () and c.chosen is None and c.notes == ()
    assert not has_values([StageStrength("fit", (c,))]) and bend_strength_csv([StageStrength("fit", (c,))]) == ",".join(CSV_HEADER) + "\n"


def test_a_soft_outer_layer_is_not_an_interlayer():
    b = beam_stress(geom(pkg(Layer("a", 0.3, "die"), Layer("cover", 0.05, "tape"))), {**E, "tape": 1.0})
    assert b.reason == "" and len(b.layers) == 2


def test_unbonded_layer_is_found_after_turning_over():
    p = pkg(Layer("a", 0.2, "die"), Layer("b", 0.2, "emc", bonded_to_below=False), Layer("c", 0.2, "die"))
    for side in ("front", "rear"):
        assert "붙지 않은 층" in beam_stress(geom(p, orientation=side), E).reason
    first = pkg(Layer("a", 0.2, "die", bonded_to_below=False), Layer("b", 0.2, "emc"))       # 맨 아래층에는 아래층이 없다
    assert beam_stress(geom(first), E).reason == "" == beam_stress(geom(first, orientation="rear"), E).reason


@pytest.mark.parametrize("bad", [None, 0.0, float("nan"), -1.0])
def test_modulus_must_be_a_positive_number(bad):
    moduli = {**E, "emc": bad} if bad is not None else {"die": E["die"]}
    assert "emc" in beam_stress(geom(pkg(Layer("a", 0.2, "die"), Layer("b", 0.2, "emc"))), moduli).reason


def test_punch_on_a_block_edge_and_other_tests_have_no_section():
    assert beam_stress(geom(pkg3()), E).reason == ON_EDGE                    # x = 0에서 두 블록이 맞닿는다
    assert "3점·4점굽힘이 아니어서" in beam_stress(geom(pkg(Layer("a", 0.4, "die")), "impact.compact@1"), E).reason
    c = case_strength("c1", BeamStress(reason=UNKNOWN_STACK), [])
    assert "가져온 PKG" in c.reason and c.layers == ()


# ---------------------------------------------------------------- 하중·반복·고른 층

TWO = pkg(Layer("pcb", 0.4, "die"), Layer("mold", 0.4, "emc"))
THREE = pkg(Layer("pcb", 0.15, "die"), Layer("mid", 0.04, "emc"), Layer("mold", 0.4, "emc"))         # 중립축이 가운데 층 안
LOADS = (BreakLoad("r01", 100.0, 0.10), BreakLoad("r02", 110.0, 0.11), BreakLoad("r03", 120.0, 0.12))


def case(loads=LOADS, p: PackageSpec = TWO, **kw):
    return case_strength("c1", beam_stress(geom(p), E), loads, **kw)


def test_each_repeat_gives_a_value_then_mean_and_deviation():
    c = case()
    k = factors(TWO)[0]
    pcb = c.layer(0)
    assert pcb.stresses == pytest.approx([100 * k, 110 * k, 120 * k]) and pcb.mean == pytest.approx(110 * k)
    assert pcb.std == pytest.approx(10 * k) and pcb.title == "1 pcb"
    assert case(LOADS[:1]).layer(0).std is None and case(LOADS[:1]).layer(0).mean == pytest.approx(100 * k)
    assert c.notes == ()


def test_meaning_follows_the_layer_a_person_picked():
    p = THREE
    assert factors(p)[1] and factors(p)[2] is None
    assert [x.meaning for x in case(p=p).layers] == [AT_PEAK, AT_PEAK, COMPRESSION]
    c = case(p=p, chosen=1)
    assert [x.meaning for x in c.layers] == [AT_LEAST, STRENGTH, COMPRESSION] and [x.layer for x in c.choices()] == [0, 1]
    assert c.layer(2).stresses == () and c.layer(2).mean is None
    for gone in (2, 7):                                                      # 압축인 층·없는 층은 고르지 않은 것으로 본다
        again = case(p=p, chosen=gone)
        assert again.chosen is None and again.layers[0].meaning == AT_PEAK


def test_a_repeat_without_a_drop_is_only_a_lower_bound():
    loads = (LOADS[0], dataclasses.replace(LOADS[1], dropped=False))
    c = case(loads, chosen=0)
    assert c.layer(0).meaning == STRENGTH and any("r02" in n and "이 값 이상" in n and "r01" not in n for n in c.notes)
    rows = list(csv.DictReader(io.StringIO(bend_strength_csv([StageStrength("fit", (c,))]))))
    assert [(r["replicate"], r["meaning"]) for r in rows if r["layer"] == "1"] == [("r01", STRENGTH), ("r02", AT_LEAST)]
    none = case(tuple(dataclasses.replace(x, dropped=False) for x in loads), chosen=0)
    assert none.layer(0).meaning == AT_LEAST and any(n.startswith("모든 반복") for n in none.notes)


@pytest.mark.parametrize(("change", "words"), [
    ({"p": pkg(Layer("a", 0.7, "die"), Layer("b", 0.7, "emc"))}, ("7.1배", "8배 미만")),
    ({"loads": (LOADS[0], dataclasses.replace(LOADS[1], bend_ratio=0.8))}, ("r02", "80 %", "크게 나옵니다")),
    ({"loads": (dataclasses.replace(LOADS[0], displacement_mm=1.2),)}, ("r01", "12 %", "10 % 초과")),
    ({"gate_passed": False}, ("합격 기준에 못 미쳤습니다",)),
    ({"chosen": 0, "references": {"die": (1.0, 2.0)}}, ("1 ~ 2 MPa", "박리"))])
def test_values_come_with_the_reasons_to_doubt_them(change, words):
    c = case(**change)
    assert c.layer(0).mean and len(c.notes) == 1 and all(w in c.notes[0] for w in words)


def test_no_note_at_the_limits_and_inside_the_reference_range():
    k = factors(TWO)[0]
    ok = [dataclasses.replace(x, bend_ratio=0.9, displacement_mm=1.0) for x in LOADS]
    c = case(ok, chosen=0, references={"die": (100 * k, 120 * k)})
    assert c.notes == () and c.layer(0).reference == pytest.approx((100 * k, 120 * k)) and c.layer(1).reference is None
    assert case(references={"die": (1.0, 2.0)}).notes == ()                  # 고르지 않은 층은 견주지 않는다


def test_average_curve_is_only_a_reference():
    c = case((BreakLoad("평균 곡선", 90.0, 0.1),), averaged=True, chosen=0, notes=("원본이 없다",))
    assert {x.meaning for x in c.layers if x.stresses} == {REFERENCE} and c.chosen is None and c.choices() == ()
    assert c.notes == ("원본이 없다",) and not has_values([StageStrength("fit", (c,))])
    assert len(bend_strength_csv([StageStrength("fit", (c,))]).splitlines()) == 1


# ---------------------------------------------------------------- 표

def test_csv_has_one_row_per_repeat_and_tension_layer():
    p = THREE
    text = bend_strength_csv([StageStrength("bend", (case(p=p, chosen=1), case_strength("c2", BeamStress(reason="x"), [])))])
    rows = list(csv.DictReader(io.StringIO(text)))
    assert text.splitlines()[0] == "stage_id,case_id,replicate,force_n,layer,material,stress_mpa,meaning"
    assert [(r["replicate"], r["layer"], r["material"], r["meaning"]) for r in rows] == [
        (f"r0{i}", n, m, w) for i in (1, 2, 3) for n, m, w in (("1", "die", AT_LEAST), ("2", "emc", STRENGTH))]
    assert np.allclose([float(r["stress_mpa"]) for r in rows[::2]], [f * factors(p)[0] for f in (100, 110, 120)], rtol=1e-8)
    assert {r["force_n"] for r in rows} == {"100", "110", "120"} and {r["case_id"] for r in rows} == {"c1"}
    odd = case((BreakLoad('a,"b"', 1.0, 0.01),))
    assert next(csv.DictReader(io.StringIO(bend_strength_csv([StageStrength("s", (odd,))]))))["replicate"] == 'a,"b"'


def test_flexure_of_the_geometry_is_the_span_used():
    b = beam_stress(geom(pkg(Layer("d", 0.4, "die")), jig_overrides=(("support_span_mm", 8.0),)), E)
    assert (b.span_mm, b.thickness_mm) == (8.0, 0.4)
    assert b.layers[0].per_newton == pytest.approx(flexural_stress(1.0, FlexureGeometry(8.0, WIDTH, 0.4)))

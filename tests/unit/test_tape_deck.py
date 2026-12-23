"""DCB·ENF LS-DYNA 덱 글(계약 stage27-tape-static §4). 재료·치수는 모두 일반 예시값이다.

golden(`tests/fixtures/lsdyna/tape_*.k`): `main.k`는 전체 글, `model.k`는 긴 표(절점·요소·세그먼트·고정)의 가운데를 줄이고 끝에
전체 글의 sha256을 붙인 것. 덱을 일부러 바꾼 뒤에는 `PYTHONPATH=src python tests/unit/test_tape_deck.py`로 다시 만든다.
"""
from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import CardContext, ChannelMap
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import CheckResult
from ap_pkg_matfit.domain.tape_mesh import mesh_assembly
from ap_pkg_matfit.domain.tape_plan import JIG_DENSITY, ArmElastic, plan_load
from ap_pkg_matfit.domain.tape_static import (
    DcbJig,
    EnfJig,
    TapeMeshSpec,
    TapeStaticJig,
    build_assembly,
    default_coupon,
)
from ap_pkg_matfit.infrastructure.solvers.lsdyna import deck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.tape_deck import (
    TapeDeckInput,
    main_text,
    model_text,
    output_mapping,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna"
ARM = ArmElastic(70000.0, 0.33, 2.7e-9)
MIDS = (("arm", 1), ("tape", 2))
INCLUDES = ("model.k", "material.k")
END = {"dcb": 15.0, "enf": 1.9}


def deck_input(kind, jig=None, **kw):
    asm = build_assembly(default_coupon(kind), jig or TapeStaticJig())
    args = {"mid_map": MIDS, "load": plan_load(asm, ARM, END[kind])} | kw
    return TapeDeckInput(asm, mesh_assembly(asm), **args)


CASES = {
    "dcb": deck_input("dcb"),
    "enf": deck_input("enf"),
    "hinge": deck_input("dcb", TapeStaticJig(dcb=DcbJig("hinge", 20.0, 3.0, 3.0, "aluminum")), dt2ms=-1.6e-7),
    "elastic": deck_input("enf", TapeStaticJig(enf=EnfJig(support_radius_mm=4.0, load_radius_mm=6.0, specimen_offset_mm=4.0,
                                                          material="steel"),
                                               friction_static=0.2, friction_dynamic=0.1, friction_decay=0.5,
                                               crack_friction=0.3), end_time_s=0.03, mid_map=(("tape", 999), ("arm", 7))),
    "offset": deck_input("enf", TapeStaticJig(enf=EnfJig(specimen_offset_mm=-3.0),
                                              mesh=TapeMeshSpec(size_x_mm=1.5, size_y_mm=2.5, arm_elements=4))),
}
TEXTS = {name: (main_text(inp, INCLUDES), model_text(inp)) for name, inp in CASES.items()}


def blocks(text):
    """[(키워드, [주석이 아닌 줄])]."""
    out = []
    for ln in text.splitlines():
        if ln.startswith("*"):
            out.append((ln, []))
        elif not ln.startswith("$"):
            out[-1][1].append(ln)
    return out


def cards(text, keyword, width=10):
    """키워드마다의 줄을 고정 폭으로 잘라 숫자로."""
    return [[[float(ln[i:i + width]) for i in range(0, len(ln), width)] for ln in lines]
            for kw, lines in blocks(text) if kw == keyword]


def abridged(text):
    """긴 표는 앞 3줄과 마지막 줄만 남긴 글 + 전체 글의 sha256."""
    out = []
    for block in text.replace("\n*", "\n\0*").split("\0"):
        lines = block.splitlines()
        head = 1 + max((i for i, ln in enumerate(lines) if ln.startswith("$#")), default=0)
        if len(lines) - head > 12:
            lines = [*lines[:head + 3], f"$ ... {len(lines) - head - 4} lines ...", lines[-1]]
        out += lines
    return "\n".join([*out, f"$ sha256 {hashlib.sha256(text.encode()).hexdigest()}"]) + "\n"


def goldens():
    return {f"tape_{kind}_{part}.k": text for kind in ("dcb", "enf")
            for part, text in (("main", TEXTS[kind][0]), ("model", abridged(TEXTS[kind][1])))}


# ---------------------------------------------------------------- golden과 줄 형식

@pytest.mark.parametrize("name", sorted(goldens()))
def test_default_decks_match_golden(name):
    assert goldens()[name] == (GOLDEN / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", CASES)
def test_line_format_and_ids(name):
    inp = CASES[name]
    for text in TEXTS[name]:
        lines = text.splitlines()
        assert lines[0] == "*KEYWORD" and lines[-1] == "*END" and text.isascii() and "\t" not in text
        assert max(map(len, lines)) <= 80
    model = TEXTS[name][1]
    nodes, elements = (next(ls for kw, ls in blocks(model) if kw == name) for name in ("*NODE", "*ELEMENT_SOLID"))
    assert [int(ln[:8]) for ln in nodes] == inp.mesh.node_ids.tolist() and {len(ln) for ln in nodes} == {72}
    xyz = np.array([[float(ln[i:i + 16]) for i in (8, 24, 40)] for ln in nodes])
    assert np.allclose(xyz, inp.mesh.nodes, rtol=1e-6, atol=1e-9)
    table = np.array([[int(ln[i:i + 8]) for i in range(0, 80, 8)] for ln in elements])
    assert (table[:, 0] == inp.mesh.element_ids).all() and (table[:, 1] == inp.mesh.element_part_ids).all()
    assert (table[:, 2:] == inp.mesh.elements).all()


def test_same_input_gives_the_same_text():
    again = deck_input("dcb")
    assert (main_text(again, INCLUDES), model_text(again)) == TEXTS["dcb"]


def test_model_does_not_depend_on_the_load():
    inp = CASES["elastic"]
    other = dataclasses.replace(inp, load=plan_load(inp.assembly, ARM, 3.0, 0.5), dt2ms=-1e-6, end_time_s=None)
    assert model_text(other) == TEXTS["elastic"][1] and main_text(other, INCLUDES) != TEXTS["elastic"][0]


# ---------------------------------------------------------------- 파트·재료

def parts_of(model):
    ((*lines,),) = [ls for kw, ls in blocks(model) if kw == "*PART"]
    return {name: [int(row[i:i + 10]) for i in range(0, 80, 10)] for name, row in zip(lines[::2], lines[1::2])}


@pytest.mark.parametrize("name", CASES)
def test_every_part_has_its_section_hourglass_and_material(name):
    inp, (_, model) = CASES[name], TEXTS[name]
    dcb = inp.assembly.coupon.kind == "dcb"
    parts, mids = parts_of(model), dict(inp.mid_map)
    assert {n: p[0] for n, p in parts.items()} == {p.name: p.part_id for p in inp.mesh.parts}
    ((solid, cohesive),) = cards(model, "*SECTION_SOLID")
    assert (solid, cohesive) == ([1, 1, 0], [2, 19, 0])
    assert cards(model, "*HOURGLASS") == [[[1, 6, 1.0, 0, 1.5, 0.06, 0.1, 0.1]]]
    for n, (_pid, secid, mid, _eos, hgid, *_rest) in parts.items():
        roller = n in ("support_left", "support_right", "punch")
        assert secid == (2 if n == "tape" else 1) and hgid == (0 if n == "tape" or roller else 1)
        assert mid == {"arm_lower": mids["arm"], "arm_upper": mids["arm"], "tape": mids["tape"], "insert": 1101}.get(n, mid)
    own = [rows[0] for kw in ("*MAT_ELASTIC", "*MAT_RIGID") for rows in cards(model, kw)]
    assert sorted([r[0] for r in own] + sorted(mids.values())) == sorted({p[2] for p in parts.values()})
    if not dcb:
        assert [1101, 2.2e-9, 500.0, 0.4] in [r[:4] for r in own]


def test_jig_materials():
    steel, aluminum = [7.85e-9, 210000.0, 0.3], [2.7e-9, 70000.0, 0.33]
    assert [r[0][1:4] for r in cards(TEXTS["dcb"][1], "*MAT_ELASTIC")] == [steel, steel]
    assert [r[0][1:4] for r in cards(TEXTS["hinge"][1], "*MAT_ELASTIC")] == [aluminum, aluminum]
    assert [r[0][1:4] for r in cards(TEXTS["elastic"][1], "*MAT_ELASTIC")][1:] == [steel] * 3
    rigid = cards(TEXTS["enf"][1], "*MAT_RIGID")
    assert [(r[0][0], r[1]) for r in rigid] == [(1001, [1, 7, 7]), (1002, [1, 7, 7]), (1003, [1, 4, 7])]    # 누름 롤러는 z만 자유
    assert JIG_DENSITY == deck.JIG_DENSITY


@pytest.mark.parametrize("plastic", [False, True])
def test_material_cards_fit_the_model(plastic):
    """인코더가 쓴 재료 카드의 번호가 덱의 파트와 맞고, 정적 단계의 테이프 카드는 속도 칸이 모두 0이다."""
    values = {"arm.rho": 2.7e-9, "arm.nu": 0.33, "arm.static_e": 7e4, "tape.rho": 1e-9, "tape.nu": 0.45, "tape.static_e": 7.7,
              "tape.coh_t0": 0.48, "tape.coh_s0": 0.5, "tape.coh_g1c": 0.5, "tape.coh_g2c": 1.0, "tape.coh_t1": 0.1,
              "tape.coh_edot_t": 1.0} | ({"arm.sigma_y": 270.0, "arm.etan": 500.0} if plastic else {})
    state = PlasticErosion().resolve(ParameterSet.of(values), (("arm", "plastic" if plastic else "elastic"),
                                                               ("tape", "cohesive")), "static")
    text = Mat024ErosionEncoder().encode(state, CardContext("lsdyna@1", "ton-mm-s-N-MPa", MIDS)).text
    arm = "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE" if plastic else "*MAT_ELASTIC_TITLE"
    found = {kw: [[float(ln[i:i + 10]) for i in range(0, len(ln), 10)] for ln in lines[1:]] for kw, lines in blocks("*X\n" + text)}
    tape = found["*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE_TITLE"]
    assert (found[arm][0][0], tape[0][0]) == (1, 2)
    for row in tape[1:]:
        assert row[0] > 0 and row[3] > 0 and [row[i] for i in (1, 2, 4, 5)] == [0.0] * 4


# ---------------------------------------------------------------- 고정과 처방 운동

def boundary(name):
    """(절점 → 고정 방향, 절점 → 처방 방향, 처방 카드의 (번호, 배율))."""
    inp, (main, model) = CASES[name], TEXTS[name]
    ((*rows,),) = cards(model, "*BOUNDARY_SPC_NODE")
    fixed = {int(r[0]): {d for d in (1, 2, 3) if r[1 + d]} for r in rows}
    assert len(fixed) == len(rows) and all(fixed.values()) and not any(any(r[5:]) or r[1] for r in rows)
    sets = {int(rows[0][0]): {int(n) for r in rows[1:] for n in r} for rows in cards(model, "*SET_NODE_LIST")}
    moving, scales = {}, []
    for (row,) in cards(main, "*BOUNDARY_PRESCRIBED_MOTION_SET"):
        assert row[1:4] == [3, 0, 1]
        scales.append((int(row[0]), row[4]))
        moving |= {n: 3 for n in sets[int(row[0])]}
    for (row,) in cards(main, "*BOUNDARY_PRESCRIBED_MOTION_RIGID"):
        assert row[1:4] == [3, 0, 1]
        scales.append((int(row[0]), row[4]))
        moving |= {n: 3 for n in np.unique(inp.mesh.elements[inp.mesh.element_part_ids == row[0]]).tolist()}
    return fixed, moving, scales


def nodes_of(name, set_name):
    return set(next(s for s in CASES[name].mesh.node_sets if s.name == set_name).node_ids.tolist())


@pytest.mark.parametrize("name", CASES)
def test_fixed_and_moving_directions_never_meet(name):
    fixed, moving, scales = boundary(name)
    assert moving and not [n for n, d in moving.items() if d in fixed.get(n, set())]
    v = CASES[name].load.velocity_mm_s
    if CASES[name].assembly.coupon.kind == "dcb":
        assert scales == [(202, pytest.approx(v / 2)), (203, pytest.approx(-v / 2))]
    else:
        assert scales == [(303 if name == "elastic" else 103, pytest.approx(-v))]


@pytest.mark.parametrize("name", CASES)
def test_fixed_directions_are_the_union_of_the_sets(name):
    fixed, _, _ = boundary(name)
    want = {n: {2} for n in nodes_of(name, "sym_y")}
    rules = {"pin_upper": {1}, "pin_lower": {1}} if CASES[name].assembly.coupon.kind == "dcb" else {"mid_x": {1}}
    if name == "elastic":
        rules |= {"support_left_inner": {1, 2, 3}, "support_right_inner": {1, 2, 3}, "punch_inner": {1, 2}}
    for set_name, dofs in rules.items():
        for n in nodes_of(name, set_name):
            want[n] = want.get(n, set()) | dofs
    assert fixed == want and any(len(d) == 2 for d in fixed.values())             # 겹친 절점이 실제로 있다


@pytest.mark.parametrize("name", CASES)
def test_velocity_curve_gives_the_end_displacement(name):
    inp, main = CASES[name], TEXTS[name][0]
    ((_, *points),) = [ls for kw, ls in blocks(main) if kw == "*DEFINE_CURVE"]
    t, v = np.array([[float(ln[:20]), float(ln[20:])] for ln in points]).T
    upto = t <= inp.load.time_s * (1 + 1e-6)
    area = np.sum(np.diff(t[upto]) * (v[upto][1:] + v[upto][:-1]) / 2)
    scale = sum(abs(s) for _, s in boundary(name)[2])
    assert area * scale == pytest.approx(inp.load.end_mm, rel=1e-5) and v.max() == v[-1] == 1.0
    assert t[-1] == pytest.approx(max(inp.end_time_s or 0.0, inp.load.time_s)) and (np.diff(t) > 0).all()


# ---------------------------------------------------------------- 제어·출력·접촉

def test_control_and_output_cards():
    main = TEXTS["dcb"][0]
    end = CASES["dcb"].load.time_s
    assert cards(main, "*CONTROL_TERMINATION")[0][0][0] == pytest.approx(end)
    assert cards(main, "*CONTROL_TIMESTEP") == [[[0, 0.9, 0, 0, 0, 0, 0, 0]]]
    assert cards(main, "*CONTROL_ENERGY") == [[[2, 2, 2, 2]]]
    for kw in ("*DATABASE_GLSTAT", "*DATABASE_SECFORC", "*DATABASE_NODOUT"):
        ((row,),) = cards(main, kw)
        assert row[0] == pytest.approx(end / 1000, rel=1e-4) and row[1:] == [3, 0, 1]
    assert cards(main, "*DATABASE_BINARY_D3PLOT")[0][0][0] == pytest.approx(end / 40, rel=1e-4)
    assert "*DATABASE_RCFORC" not in main and "*DATABASE_SECFORC" not in TEXTS["enf"][0] and "*DATABASE_RCFORC" in TEXTS["enf"][0]
    assert [ls for kw, ls in blocks(main) if kw == "*INCLUDE"] == [["model.k"], ["material.k"]]


def test_time_step_and_end_time_options():
    assert cards(TEXTS["hinge"][0], "*CONTROL_TIMESTEP")[0][0][4] == pytest.approx(-1.6e-7)
    main = TEXTS["elastic"][0]                                                        # 하중 시간 0.0217 s보다 긴 0.03 s
    assert cards(main, "*CONTROL_TERMINATION")[0][0][0] == 0.03
    assert cards(main, "*DATABASE_RCFORC")[0][0][0] == pytest.approx(3e-5)
    short = main_text(dataclasses.replace(CASES["enf"], end_time_s=0.01), INCLUDES)
    assert cards(short, "*CONTROL_TERMINATION")[0][0][0] == 0.01
    ((_, *points),) = [ls for kw, ls in blocks(short) if kw == "*DEFINE_CURVE"]                # 곡선은 하중 시간까지 그대로
    assert len(points) == 12 and float(points[-1][:20]) == pytest.approx(CASES["enf"].load.time_s)


@pytest.mark.parametrize(("name", "z"), [("dcb", 7.2), ("hinge", 6.95)])
def test_section_plane_cuts_only_the_first_layer_of_the_upper_block(name, z):
    """블록 높이 12 mm(핀 6 mm)는 2 mm 요소, 힌지 판 3 mm는 1.5 mm 요소라 단면은 팔 위 1 mm·0.75 mm다."""
    inp, (main, model) = CASES[name], TEXTS[name]
    ((ident, plane, edge),) = [ls for kw, ls in blocks(main) if kw == "*DATABASE_CROSS_SECTION_PLANE_ID"]
    assert ident == "         1load_block"
    plane, edge = ([float(r[i:i + 10]) for i in range(0, len(r), 10)] for r in (plane, edge))
    assert plane == [1, 10.0, 0.0, z, 10.0, 0.0, z + 1.0, 0.0] and edge == [11.0, 0.0, z, 0, 0, 0, 0]
    assert cards(model, "*SET_PART_LIST") == [[[1, 0, 0, 0, 0], [102]]]
    index = inp.mesh.elements[inp.mesh.element_part_ids == 102] - 1
    heights = inp.mesh.nodes[index, 2]
    cut = (heights.min(axis=1) < z) & (z < heights.max(axis=1))
    assert np.abs((heights[cut].min(axis=1) + heights[cut].max(axis=1)) / 2 - z).max() < 1e-9
    assert cut.sum() == 20 * 7 and heights[cut].min() == pytest.approx(6.2)


def test_contacts():
    assert "*CONTACT" not in TEXTS["dcb"][1] and "*SET_SEGMENT" not in TEXTS["dcb"][1]
    for name, roller, crack in (("enf", [0, 0, 0], [0, 0, 0]), ("elastic", [0.2, 0.1, 0.5], [0.3, 0.3, 0.0])):
        model = TEXTS[name][1]
        found = [ls for kw, ls in blocks(model) if kw == "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID"]
        sets = [int(rows[0][0]) for rows in cards(model, "*SET_SEGMENT")]
        assert sets == [1, 2, 3, 4, 11, 12, 13]
        got = [(int(ls[0][:10]), ls[0][10:], [int(ls[1][i:i + 10]) for i in (0, 10, 20, 30)],
                [float(ls[2][i:i + 10]) for i in (0, 10, 20)]) for ls in found]
        assert got == [(1, "support_left", [11, 2, 0, 0], roller), (2, "support_right", [12, 2, 0, 0], roller),
                       (3, "punch", [13, 1, 0, 0], roller), (4, "crack_faces", [3, 4, 0, 0], crack)]


def test_output_mapping():
    dcb, enf, elastic = (output_mapping(CASES[n]) for n in ("dcb", "enf", "elastic"))
    pin, inner = min(nodes_of("dcb", "pin_upper")), min(nodes_of("enf", "punch_inner"))
    assert dcb.channels == (ChannelMap("punch_force", "secforc", 1, "z", 1.0, 2.0),
                            ChannelMap("punch_displacement", "nodout", pin, "z", 1.0, 2.0))
    assert enf.channels == (ChannelMap("punch_force", "rcforc", 3, "z", -1.0, 2.0),
                            ChannelMap("punch_displacement", "nodout", inner, "z", -1.0, rigid_pid=103))
    assert elastic.channels[1].rigid_pid == 0 and elastic.channels[1].entity_id == min(nodes_of("elastic", "punch_inner"))
    assert {m.curves for m in (dcb, enf, elastic)} == {(("force_displacement", "punch_displacement", "punch_force"),)}
    for name, mapping in (("dcb", dcb), ("enf", enf), ("elastic", elastic)):
        assert cards(TEXTS[name][0], "*DATABASE_HISTORY_NODE") == [[[mapping.channels[1].entity_id]]]
        assert mapping.channels[1].entity_id in boundary(name)[1]                      # 처방 속도가 걸린 절점


# ---------------------------------------------------------------- 거절

def replaced(**kw):
    return dataclasses.replace(CASES["dcb"], **kw)


BROKEN = dataclasses.replace(CASES["dcb"].mesh, checks=(CheckResult("aspect_ratio", False, 99.0, "<= 20", ""),))


@pytest.mark.parametrize("write", [model_text, lambda inp: main_text(inp, INCLUDES)])
@pytest.mark.parametrize(("inp", "code", "text"), [
    (replaced(mesh=BROKEN), ErrorCode.INVALID_INPUT, "aspect_ratio"),
    (replaced(mid_map=(("arm", 1),)), ErrorCode.CARD_INVALID, "tape"),
    (replaced(mid_map=(("arm", 1), ("tape", 1))), ErrorCode.CARD_INVALID, "서로 다른"),
    (replaced(mid_map=(("arm", 1), ("tape", 1001))), ErrorCode.CARD_INVALID, "999"),
])
def test_bad_model_input_is_rejected(write, inp, code, text):
    with pytest.raises(MatfitError) as e:
        write(inp)
    assert e.value.code is code and text in e.value.message


@pytest.mark.parametrize(("kw", "text"), [
    ({"end_time_s": 0.0}, "종료 시간"), ({"end_time_s": float("nan")}, "종료 시간"),
    ({"load": plan_load(CASES["dcb"].assembly, ARM, 0.0)}, "끝 변위"),
    ({"load": plan_load(CASES["dcb"].assembly, ARM, 15.0, -1.0)}, "하중 시간"),
])
def test_bad_load_is_rejected(kw, text):
    with pytest.raises(MatfitError) as e:
        main_text(replaced(**kw), INCLUDES)
    assert e.value.code is ErrorCode.INVALID_INPUT and text in e.value.message


def test_too_long_include_path_is_rejected():
    with pytest.raises(MatfitError) as e:
        main_text(CASES["dcb"], ["a" * 81])
    assert e.value.code is ErrorCode.CARD_INVALID


if __name__ == "__main__":
    for file_name, content in goldens().items():
        (GOLDEN / file_name).write_text(content, encoding="utf-8", newline="\n")
        print(GOLDEN / file_name)

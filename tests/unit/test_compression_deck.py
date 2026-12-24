"""압축 LS-DYNA 덱 글(계약 stage29-compression §6.2·D15): 평판 두 장의 강체 구속, 마찰이 든 접촉 둘(순서 고정), 위 평판 처방
속도, 위 평판 밀도 = 질량 / 부피(비우면 강), DT2MS, 출력 채널 부호, 80자 줄, 같은 입력이면 같은 글."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.compression_case import load_of
from ap_pkg_matfit.domain.compression_mesh import PART_IDS, mesh_assembly
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionSpecimen, build_assembly
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.solvers.lsdyna.chit_deck import STEEL
from ap_pkg_matfit.infrastructure.solvers.lsdyna.compression_deck import (
    CompressionDeckInput, main_text, meta_of, model_text, output_mapping, top_density, track_node,
)

CYL = CompressionSpecimen("cylinder", 10.0, 10.0, material="al")
MESHES: dict = {}


def deck_input(spec=CYL, jig=CompressionJig(), velocity=100.0, end_time=0.02, mass=None, dt2ms=None):  # noqa: ANN001, ANN201, B008
    asm = build_assembly(spec, jig)
    if asm not in MESHES:
        MESHES[asm] = mesh_assembly(asm)
    return CompressionDeckInput(asm, MESHES[asm], (("al", 7),), load_of(velocity, end_time, mass, dt2ms))


def cards(text: str, keyword: str) -> list[list[str]]:
    """그 키워드 카드마다 주석이 아닌 줄들."""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("*"):
            cur = [] if line == keyword else None
            if cur is not None:
                out.append(cur)
        elif cur is not None and not line.startswith("$"):
            cur.append(line)
    return out


def fields(line: str, width: int = 10) -> list[str]:
    return [line[i:i + width].strip() for i in range(0, len(line), width)]


def test_parts_and_rigid_platens():
    text = model_text(deck_input())
    parts = cards(text, "*PART")[0]
    assert parts[0::2] == ["specimen", "platen_bottom", "platen_top"]
    assert [fields(r)[:3] for r in parts[1::2]] == [["1", "1", "7"], ["2", "2", "1001"], ["3", "2", "1002"]]
    rigid = cards(text, "*MAT_RIGID")
    assert [fields(c[0])[:4] for c in rigid] == [["1001", "7.85e-9", "210000.0", "0.3"], ["1002", "7.85e-9", "210000.0", "0.3"]]
    assert [fields(c[1]) for c in rigid] == [["1.0", "7.0", "7.0"], ["1.0", "4.0", "7.0"]]   # 아래 고정, 위 z만
    assert cards(text, "*SECTION_SOLID")[0] == ["         1         1         0", "         2         1         0"]
    assert "*HOURGLASS" not in text and "*CONTROL_TERMINATION" not in text


def test_top_platen_density_follows_the_mass():
    inp = deck_input(mass=1.0e-3)
    assert top_density(inp) == pytest.approx(1.0e-3 / inp.assembly.platen_volume_mm3)
    rigid = cards(model_text(inp), "*MAT_RIGID")
    assert float(fields(rigid[1][0])[1]) == pytest.approx(2.5e-6) and fields(rigid[0][0])[1] == "7.85e-9"
    assert top_density(deck_input()) == STEEL[0]
    meta = meta_of(inp)["compression"]
    assert meta["platen_top_mass_t"] == 1.0e-3 and meta["platen_top_density"] == pytest.approx(2.5e-6)
    assert meta["platen_volume_mm3"] == 400.0 and meta_of(deck_input())["compression"]["platen_top_mass_t"] is None


def test_contacts_carry_the_friction_in_fixed_order():
    inp = deck_input(jig=CompressionJig(friction_static=0.2, friction_dynamic=0.15, friction_decay=0.5))
    text = model_text(inp)
    contacts = cards(text, "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID")
    assert [c[0] for c in contacts] == ["         1platen_top", "         2platen_bottom"]
    sets = {s.name: s.set_id for s in inp.mesh.segment_sets}
    assert [fields(c[1])[:4] for c in contacts] == [
        [str(sets["platen_top_face"]), str(sets["specimen_skin"]), "0", "0"],
        [str(sets["platen_bottom_face"]), str(sets["specimen_skin"]), "0", "0"]]
    assert [fields(c[2])[:3] for c in contacts] == [["0.2", "0.15", "0.5"]] * 2
    same = cards(model_text(deck_input()), "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID")
    assert [fields(c[2])[:3] for c in same] == [["0.1", "0.1", "0.0"]] * 2        # 운동 마찰을 비우면 정지 마찰
    segs = cards(text, "*SET_SEGMENT")
    assert [len(s) - 1 for s in segs] == [len(s.segments) for s in inp.mesh.segment_sets]


def test_main_file_moves_the_top_platen():
    inp = deck_input(velocity=50.0, end_time=0.04, dt2ms=-2e-7)
    text = main_text(inp, ("model.k", "material.k"))
    assert cards(text, "*BOUNDARY_PRESCRIBED_MOTION_RIGID") == [["         3         3         0         1     -50.0"]]
    assert fields(cards(text, "*CONTROL_TERMINATION")[0][0])[0] == "0.04"
    assert fields(cards(text, "*CONTROL_TIMESTEP")[0][0])[1::3] == ["0.9", "-2e-7", "0"]
    assert cards(text, "*DEFINE_CURVE")[0][1:] == [f"{'0.0':>20}{'1.0':>20}", f"{'0.04':>20}{'1.0':>20}"]
    for name in ("RCFORC", "RBDOUT", "GLSTAT", "NODOUT"):
        assert fields(cards(text, f"*DATABASE_{name}")[0][0]) == ["4e-5", "3", "0", "1"]
    assert cards(text, "*CONTROL_ENERGY") == [["         2         2         2         2"]]
    assert cards(text, "*DATABASE_HISTORY_NODE") == [[f"{track_node(inp):>10}"]]
    assert text.endswith("*INCLUDE\nmodel.k\n*INCLUDE\nmaterial.k\n*END\n")
    assert fields(cards(main_text(deck_input(), ()), "*CONTROL_TIMESTEP")[0][0])[4] == "0.0"     # 비우면 0


def test_track_node_is_on_the_top_platen():
    inp = deck_input()
    node = track_node(inp)
    mesh = inp.mesh
    top = np.unique(mesh.elements[mesh.element_part_ids == PART_IDS["platen_top"]])
    assert node == top.min()


def test_output_channels_and_signs():
    inp = deck_input()
    m = output_mapping(inp)
    force, moved = m.channels
    assert (force.channel, force.source, force.entity_id, force.component, force.sign) == (
        "punch_force", "rcforc", 2, "z", 1.0)                                    # 아래 평판(로드셀), 시편이 +z로 밀린다
    assert (moved.channel, moved.source, moved.entity_id, moved.component, moved.sign, moved.rigid_pid) == (
        "punch_displacement", "nodout", track_node(inp), "z", -1.0, 3)           # 위 평판이 −z로 내려온다
    assert m.curves == (("force_displacement", "punch_displacement", "punch_force"),)


@pytest.mark.parametrize("spec", [
    CYL, CompressionSpecimen("box", 10.0, length_mm=10.0, width_mm=8.0, material="al"),
    CompressionSpecimen("frustum", 10.0, 6.0, 10.0, material="al"),
])
def test_lines_fit_and_text_is_stable(spec):
    inp = deck_input(spec, mass=2e-3)
    model, main = model_text(inp), main_text(inp, ("model.k", "material.k"))
    for text in (model, main):
        assert all(len(ln) <= 80 and "\t" not in ln for ln in text.splitlines())
        assert text.startswith("*KEYWORD\n") and text.endswith("*END\n")
    again = deck_input(spec, mass=2e-3)
    assert model_text(again) == model and main_text(again, ("model.k", "material.k")) == main
    assert model_text(deck_input(spec, velocity=10.0, end_time=0.2, mass=2e-3)) == model   # 하중이 달라도 형상 글은 같다


def test_missing_material_number_is_refused():
    inp = deck_input()
    bad = CompressionDeckInput(inp.assembly, inp.mesh, (("steel", 1),), inp.load)
    with pytest.raises(MatfitError) as e:
        model_text(bad)
    assert e.value.code is ErrorCode.CARD_INVALID and "'al'" in e.value.message

"""충격 압축 LS-DYNA 덱 글(계약 stage29-compression §16.5): 위 평판은 처방 운동 없이 처음 속도 카드 하나(pid 3, vz = −v₀), 구속은
준정적과 같음(z만 움직임), 위 평판 밀도 = 질량 / 부피(질량 필수), 같은 질량이면 준정적·충격 model.k가 같은 글, 채널·부호·곡선,
80자 줄. 그리고 준정적 main.k·model.k·메타·출력 정의는 C1과 바이트까지 같다(C1 커밋에서 뜬 지문)."""
from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.compression_case import INITIAL, load_of
from ap_pkg_matfit.domain.compression_mesh import PART_IDS, mesh_assembly
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionMeshSpec, CompressionSpecimen, build_assembly
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, to_jsonable
from ap_pkg_matfit.infrastructure.solvers.lsdyna.compression_deck import (
    CompressionDeckInput, deck_input, main_text, meta_of, model_text, output_mapping, top_density, track_node,
)
from tests.fixtures.compression import compression_case, compression_registered

CYL = CompressionSpecimen("cylinder", 10.0, 10.0, material="al")
MESHES: dict = {}
MASS, V0, END = 5.0e-3, 5000.0, 1.5e-3


def deck(spec=CYL, jig=CompressionJig(mesh=CompressionMeshSpec(1.0)), load=None):  # noqa: ANN001, ANN201, B008
    asm = build_assembly(spec, jig)
    if asm not in MESHES:
        MESHES[asm] = mesh_assembly(asm)
    return CompressionDeckInput(asm, MESHES[asm], (("al", 7),), load or load_of(V0, END, MASS, kind=INITIAL))


def cards(text: str, keyword: str) -> list[list[str]]:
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


def test_top_platen_starts_with_an_initial_velocity_only():
    text = main_text(deck(), ("model.k", "material.k"))
    assert cards(text, "*INITIAL_VELOCITY_RIGID_BODY") == [["         3       0.0       0.0   -5000.0       0.0       0.0       0.0"]]
    assert "*BOUNDARY_PRESCRIBED_MOTION_RIGID" not in text and "*DEFINE_CURVE" not in text
    assert cards(text, "*TITLE") == [["matfit compression impact cylinder"]]
    assert [fields(r)[0] for r in cards(text, "*CONTROL_TERMINATION")[0]] == ["0.0015"]
    assert [fields(cards(text, f"*DATABASE_{n}")[0][0])[:2] for n in ("RCFORC", "NODOUT")] == [["1.5e-6", "3"]] * 2
    assert text.endswith("*INCLUDE\nmodel.k\n*INCLUDE\nmaterial.k\n*END\n")


def test_rigid_constraint_and_density_follow_the_mass():
    inp = deck()
    assert top_density(inp) == pytest.approx(MASS / inp.assembly.platen_volume_mm3)
    rigid = cards(model_text(inp), "*MAT_RIGID")
    assert float(fields(rigid[1][0])[1]) == pytest.approx(top_density(inp), rel=1e-5)
    assert [fields(c[1]) for c in rigid] == [["1.0", "7.0", "7.0"], ["1.0", "4.0", "7.0"]]   # 위 평판: z만 자유(준정적과 같음)


def test_same_mass_gives_the_same_model_file():
    """model.k는 위 평판 운동을 담지 않아 같은 시편·마찰·질량이면 준정적과 충격이 같은 글이다(실행 폴더에서 나눠 씀)."""
    hit, push = deck(), deck(load=load_of(100.0, 0.005, MASS))
    assert model_text(hit) == model_text(push)
    assert model_text(hit) != model_text(deck(load=load_of(V0, END, 2 * MASS, kind=INITIAL)))


def test_channels_signs_and_curves():
    inp = deck()
    m = output_mapping(inp)
    assert [(c.channel, c.source, c.entity_id, c.component, c.sign, c.rigid_pid) for c in m.channels] == [
        ("contact_force", "rcforc", 2, "z", 1.0, 0), ("impactor_displacement", "nodout", track_node(inp), "z", -1.0,
                                                       PART_IDS["platen_top"])]
    assert m.curves == (("force_time", "time", "contact_force"),
                        ("force_displacement", "impactor_displacement", "contact_force"))


def test_meta_records_the_load_kind_and_mass():
    c = meta_of(deck())["compression"]
    assert c["load"]["kind"] == "initial_velocity" and c["platen_top_mass_t"] == MASS
    assert c["platen_top_density"] == pytest.approx(MASS / c["platen_volume_mm3"])
    assert "kind" not in meta_of(deck(load=load_of(100.0, 0.005)))["compression"]["load"]


@pytest.mark.parametrize("spec", [CYL, CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material="al")])
def test_lines_fit_and_text_is_stable(spec):
    one = main_text(deck(spec), ("../../models/m-0123456789ab/model.k", "material.k"))
    two = main_text(deck(spec), ("../../models/m-0123456789ab/model.k", "material.k"))
    assert one == two and max(len(line) for line in one.splitlines()) <= 80


def test_mass_is_required_by_the_deck():
    with compression_registered():
        case = compression_case(impact=True, velocity=V0, mass=MASS, end_time=END)
    assert deck_input(case).load.kind == INITIAL
    no_mass = replace(case, setup=replace(case.setup, load=replace(case.setup.load, impactor_mass_t=None)))
    with pytest.raises(MatfitError) as e:
        deck_input(no_mass)
    assert e.value.code is ErrorCode.INVALID_INPUT and "위 평판 질량이 필요합니다" in e.value.message


def test_quasi_static_deck_is_byte_identical_to_c1():
    """C1(준정적)의 main.k·model.k·메타·출력 정의 지문: 처음 속도 갈래를 더한 뒤에도 그대로다."""
    h = hashlib.sha256()
    for spec in (CYL, CompressionSpecimen("box", 15, length_mm=10, width_mm=8, material="al"),
                 CompressionSpecimen("frustum", 10, 10, 8, material="al")):
        jig = CompressionJig(friction_static=0.2, friction_dynamic=0.1, friction_decay=0.5, mesh=CompressionMeshSpec(1.0))
        for load in (load_of(100.0, 0.005), load_of(50.0, 0.01, 1.0e-3, -1e-7)):
            inp = deck(spec, jig, load)
            for part in (model_text(inp), main_text(inp, ("../models/m-x/model.k", "material.k")),
                         canonical_json(meta_of(inp)).decode(), canonical_json(to_jsonable(output_mapping(inp))).decode()):
                h.update(part.encode())
    assert h.hexdigest() == "d030d6c9022e87ac012372d0b6087eb0ca5bf6708d48de72b1a6821aaf4ef185"

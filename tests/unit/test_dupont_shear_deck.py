"""테이프 고속 전단 시험의 LS-DYNA 덱과 가상 솔버(계약 stage30-tape-shear §5·§6). 치수·재료는 일반 예시값이고 시험기는 대역 모델이다.

golden(`tests/fixtures/lsdyna/dupont_shear_*.k`)은 노멀(`test_dupont_deck`)과 같은 형식이다. 덱을 일부러 바꾼 뒤에는
`PYTHONPATH=src:.:tests/unit python tests/unit/test_dupont_shear_deck.py`로 다시 만든다.
"""
from __future__ import annotations

import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from test_dupont_deck import FILES, GOLDEN, defined, refused
from test_tape_deck import abridged, blocks, cards

from ap_pkg_matfit.application.ports import ChannelMap
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_shear_calc import simulate
from ap_pkg_matfit.domain.dupont_shear_case import case_of
from ap_pkg_matfit.domain.dupont_shear_geometry import check
from ap_pkg_matfit.domain.dupont_shear_spec import TapeShearRecipe
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.tape_case import GPU_MSG
from ap_pkg_matfit.infrastructure.solvers.lsdyna.dupont_deck import SHEAR, load_recipe, recipe_dir
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import decode_cards
from ap_pkg_matfit.infrastructure.solvers.mock import MockDeckBuilder, MockMaterialEncoder, mock_response
from tests.fixtures.shear_cases import FRAME, RATES, SPECS, confirmed

LOAD = 2000.0, 1.0e-3


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """조건 둘의 확정본과 덱 {이름: (확정본, 덱, {파일: 글})}."""
    out = {}
    for name in SPECS:
        c = confirmed(tmp_path_factory.mktemp(name), name)
        deck = c.build(c.case(*LOAD, **RATES))
        out[name] = c, deck, {f: (c.files.root / "deck" / f).read_text(encoding="utf-8") for f in FILES}
    return out


@pytest.mark.parametrize("name", SPECS)
def test_model_matches_golden(built, name):
    assert not [i for i in check(FRAME, SPECS[name]) if i.severity == "error"]
    assert abridged(built[name][2]["model.k"]) == (GOLDEN / f"dupont_shear_{name}.k").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", SPECS)
def test_lines_ids_and_contacts(built, name):
    """줄 길이, 시험기까지 합쳐 겹치지 않는 번호, 접촉 넷의 짝과 마찰."""
    c, _deck, texts = built[name]
    for f in FILES[1:]:
        assert max(map(len, texts[f].splitlines())) <= 80 and texts[f].isascii()
    found = [key for f in FILES for key in defined(texts[f])]
    assert len(found) == len(set(found)) > 40
    names = {s.set_id: s.name for s in c.mesh.segment_sets}
    pairs = {}
    for kw, lines in blocks(texts["model.k"]):
        if kw.startswith("*CONTACT_"):
            first, second, _kind, part = (int(float(lines[1][i:i + 10])) for i in range(0, 40, 10))
            pairs[int(lines[0][:10]) - c.recipe.ids.contact] = (
                kw.split("_")[1], names[first], names[second] if part == 0 else "rig", float(lines[2][:10]))
    rub = 0.2 if name == "placed" else 0.0
    assert pairs == {0: ("TIED", "support_bottom", "rig", 0.0), 1: ("TIED", "plate_seat", "support_front", 0.0),
                     2: ("AUTOMATIC", "tip_front", "panel_edge", rub), 3: ("AUTOMATIC", "panel_back", "plate_front", rub)}


@pytest.mark.parametrize("name", SPECS)
def test_faces_of_the_contacts_meet(built, name):
    """맞닿거나 부딪칠 두 면은 바깥 법선이 서로를 보고, 붙인 면은 틈 0, 창판과 지그 판은 테이프 두께만큼 떨어져 있다."""
    mesh = built[name][0].mesh

    def face(set_name):
        quads = next(s.segments for s in mesh.segment_sets if s.name == set_name)
        p = mesh.nodes[np.searchsorted(mesh.node_ids, quads)]
        area = 0.5 * np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]).sum(axis=0)
        return p.reshape(-1, 3), area / np.linalg.norm(area)

    for first, second, gap in (("plate_seat", "support_front", 0.0), ("tip_front", "panel_edge", 0.01),
                               ("panel_back", "plate_front", 0.1)):
        (p, n), (q, m) = face(first), face(second)
        assert n @ m == pytest.approx(-1.0) and (q @ n).min() - (p @ n).max() == pytest.approx(gap, abs=1e-9)


def test_files_titles_and_channels(built):
    c, deck, texts = built["default"]
    assert type(load_recipe(c.files, c.case(*LOAD))) is TapeShearRecipe
    assert (c.files.root / recipe_dir(c.recipe.recipe_id, c.recipe.recipe_hash, SHEAR) / "recipe.json").exists()
    assert "$ matfit tape shear model" in texts["model.k"] and "$ matfit tape shear case" in texts["case.k"]
    tip = c.recipe.ids.part + 5
    assert cards(texts["case.k"], "*INITIAL_VELOCITY_RIGID_BODY") == [[[tip, -2000.0, 0.0, 0.0, 0.0, 0.0, 0.0]]]
    sets = {s.name: s.node_ids.tolist() for s in c.mesh.node_sets}
    ((first, second),) = cards(texts["model.k"], "*DATABASE_HISTORY_NODE")
    assert first + second == [*sets["tip_history"], *sets["tape_pairs"]]
    assert deck.output_mapping.channels == (
        ChannelMap("contact_force", "secforc", 1, "x", -1.0),
        ChannelMap("impactor_displacement", "nodout", sets["tip_history"][0], "x", -1.0, rigid_pid=tip))
    tape = dict(decode_cards(texts["material.k"])[1].values)
    assert [tape[k] for k in ("s0", "s1", "edot_s", "g2c_0", "g2c_inf", "edot_g2")] == [-6.0, -0.6, 2.0, -0.5, 0.75, 2.0]


def test_refusals(built):
    """노멀과 같은 자리에서 막는다: 바뀐 확정본, GPU, 성립하지 않는 전단 법칙."""
    c = built["default"][0]
    case = c.case(*LOAD)
    refused(lambda: c.build(case, "bad", gpu=True), ErrorCode.INVALID_INPUT, GPU_MSG)
    refused(lambda: c.build(c.case(*LOAD, coh_g2c=0.001), "bad"), ErrorCode.NUMERICAL_FAILURE, "전단 방향")
    other = replace(case, case=replace(case.case, test_recipe_hash="0" * 64))
    refused(lambda: c.build(other, "bad"), ErrorCode.NOT_FOUND, "확정 시험 레시피 없음")
    assert not (c.files.root / "bad").exists()


@pytest.mark.parametrize(("name", "velocity", "rated", "breaks"), [
    ("default", 2000.0, True, True), ("default", 2000.0, False, True), ("default", 1000.0, True, False), ("placed", 2000.0, True, True)])
def test_mock_response_is_the_sensor_force_of_the_calculator(built, name, velocity, rated, breaks):
    c = built[name][0]
    case = c.case(velocity, 1.0e-3, rated=rated, **RATES)
    panel, law = laws_of(FRAME, {m.material: dict(m.fields) for m in case.material.materials})
    want = simulate(case_of(FRAME, SPECS[name], panel, law.mode1, velocity, 2.0e-4, 1.0e-3), law.mode2, rated=rated)
    curves = {what: (np.array(x), np.array(y)) for what, _kind, x, y in mock_response(case).curves}
    t, force = curves["force_time"]
    assert (want.break_time is not None) == breaks and t[-1] == 1.0e-3
    assert np.allclose(force, np.interp(t, want.time, want.force), atol=1e-9 * want.force.max())
    assert curves["force_displacement"][0][-1] == pytest.approx(want.tip_x.max(), rel=1e-3)
    deck = MockDeckBuilder(c.files, MockMaterialEncoder()).build(case, case.setup.output_request, WorkspaceRef("mock"))
    assert [ch.channel for ch in deck.output_mapping.channels] == ["contact_force", "impactor_displacement"]


if __name__ == "__main__":
    for spec_name in SPECS:
        with tempfile.TemporaryDirectory() as folder:
            made = confirmed(Path(folder), spec_name)
            made.build(made.case(*LOAD, **RATES))
            content = abridged((Path(folder) / "deck" / "model.k").read_text(encoding="utf-8"))
        (GOLDEN / f"dupont_shear_{spec_name}.k").write_text(content, encoding="utf-8", newline="\n")
        print(GOLDEN / f"dupont_shear_{spec_name}.k", file=sys.stderr)

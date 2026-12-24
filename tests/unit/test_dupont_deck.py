"""테이프 고속 시험의 LS-DYNA 덱(계약 stage28-tape-impact §7). 치수·재료는 모두 일반 예시값이고 시험기는 대역 모델이다.

golden(`tests/fixtures/lsdyna/dupont_*.k`): `model.k`의 긴 표(절점·요소·세그먼트) 가운데를 줄이고 끝에 전체 글의 sha256을 붙인
것. 덱을 일부러 바꾼 뒤에는 `PYTHONPATH=src:. python tests/unit/test_dupont_deck.py`로 다시 만든다.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest
from test_tape_deck import abridged, blocks, cards

from ap_pkg_matfit.application.ports import ChannelMap
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.mesh import CheckResult
from ap_pkg_matfit.domain.rig_blocks import part_volume
from ap_pkg_matfit.domain.tape_case import GPU_MSG
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.dupont_deck import load_recipe, recipe_dir
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import KW_240, decode_cards
from tests.fixtures.dupont_cases import SPECS, confirmed

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna"
FILES = ("rig_fixed.k", "model.k", "case.k", "material.k")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """조건 셋의 확정본과 덱 글 {이름: (확정본, 덱, {파일: 글})}."""
    out = {}
    for name in SPECS:
        c = confirmed(tmp_path_factory.mktemp(name), name)
        deck = c.build(c.case())
        out[name] = c, deck, {f: (c.files.root / "deck" / f).read_text(encoding="utf-8") for f in ("main.k", *FILES)}
    return out


@pytest.fixture
def copy(built, tmp_path):
    """확정본을 바꿔 보는 시험용 사본."""
    c = built["tied"][0]
    shutil.copytree(c.files.root, tmp_path / "project")
    return replace(c, files=LocalProjectFiles(tmp_path / "project"))


def titled(text, keyword):
    """제목 줄이 있는 카드: [(제목 줄, 다음 줄들의 숫자)]."""
    return [(lines[0], [[float(ln[i:i + 10]) for i in range(0, len(ln), 10)] for ln in lines[1:]])
            for kw, lines in blocks(text) if kw == keyword]


def refused(call, code, *words):
    with pytest.raises(MatfitError) as e:
        call()
    assert e.value.code is code and all(w in e.value.message for w in words), e.value.message


# ---------------------------------------------------------------- 글

@pytest.mark.parametrize("name", SPECS)
def test_model_matches_golden(built, name):
    assert abridged(built[name][2]["model.k"]) == (GOLDEN / f"dupont_{name}.k").read_text(encoding="utf-8")


def defined(text):
    """[(종류, 번호)]. 세트는 종류마다 번호를 따로 센다."""
    out = []
    for kw, lines in blocks(text):
        if kw == "*PART":
            rows = lines[1::2]
        elif kw == "*SECTION_SOLID":
            rows = lines
        elif kw.startswith(("*SECTION_", "*MAT_", "*HOURGLASS", "*CONTACT_", "*SET_")):
            rows = [lines[1 if kw.endswith("_TITLE") else 0]]
        else:
            continue
        kind = kw.removesuffix("_TITLE") if kw.startswith("*SET_") else kw.split("_")[0]
        out += [(kind, int(row[:10])) for row in rows]
    return out


@pytest.mark.parametrize("name", SPECS)
def test_lines_are_short_and_ids_do_not_overlap(built, name):
    """시험기까지 합친 덱에서 같은 종류의 번호는 한 번만 정의된다."""
    texts = built[name][2]
    assert texts["main.k"] == "*KEYWORD\n" + "".join(f"*INCLUDE\n{f}\n" for f in FILES) + "*END\n"
    for f in FILES[1:]:
        assert max(map(len, texts[f].splitlines())) <= 80 and "\t" not in texts[f] and texts[f].isascii()
    found = [key for f in FILES for key in defined(texts[f])]
    assert len(found) == len(set(found)) > 40
    assert {kind for kind, _id in found} >= {"*PART", "*SECTION", "*MAT", "*HOURGLASS", "*CONTACT", "*SET_SEGMENT",
                                             "*SET_PART_LIST"}


def test_parts_sections_and_hourglass(built):
    c, _deck, texts = built["tied"]
    ids, model = c.recipe.ids, texts["model.k"]
    ((*lines,),) = [ls for kw, ls in blocks(model) if kw == "*PART"]
    parts = {name: [int(row[i:i + 10]) for i in range(0, 80, 10)] for name, row in zip(lines[::2], lines[1::2])}
    solid, cohesive, own, hg = ids.secid, ids.secid + 1, ids.mid + 100, ids.mid + 100
    assert {k: v[:3] + v[4:5] for k, v in parts.items()} == {
        "support_left": [ids.part, solid, own, 0], "support_right": [ids.part + 1, solid, own + 1, 0],
        "jig_plate": [ids.part + 2, solid, own + 2, hg], "panel": [ids.part + 3, solid, ids.mid, hg],
        "tape": [ids.part + 4, cohesive, ids.mid + 1, 0], "tip": [ids.part + 5, solid, own + 3, 0]}
    assert cards(model, "*SECTION_SOLID") == [[[solid, 1.0, 0.0], [cohesive, 19.0, 0.0]]]
    assert [row[0][:3] for row in cards(model, "*HOURGLASS")] == [[hg, 6.0, 1.0]]


def test_each_material_is_in_its_own_file(built):
    """받침과 지그 판은 확정본(model.k), 테이프와 창판은 material.k, 팁은 case.k."""
    c, _deck, texts = built["tied"]
    ids, steel = c.recipe.ids, [7.85e-9, 2.1e5, 0.3]
    assert titled(texts["model.k"], "*MAT_ELASTIC_TITLE") == [
        (f"matfit_{name}", [[ids.mid + 100 + k, *steel, 0.0, 0.0, 0.0]])
        for k, name in enumerate(("support_left", "support_right", "jig_plate"))]
    mats = {f: [kw for kw, _ in blocks(texts[f]) if kw.startswith("*MAT_")] for f in FILES[1:]}
    assert mats == {"model.k": ["*MAT_ELASTIC_TITLE"] * 3, "case.k": ["*MAT_RIGID"], "material.k": ["*MAT_ELASTIC_TITLE", KW_240]}
    panel, tape = decode_cards(texts["material.k"])[:2]
    assert (panel.mid, tape.mid) == (ids.mid, ids.mid + 1)
    rigid = cards(texts["case.k"], "*MAT_RIGID")[0]
    tip = next(p.part_id for p in c.mesh.parts if p.name == "tip")
    assert rigid[0][0] == ids.mid + 103 and rigid[0][1] * part_volume(c.mesh, tip) == pytest.approx(5.0e-5, rel=1e-5)


@pytest.mark.parametrize("name", SPECS)
def test_contacts(built, name):
    c, _deck, texts = built[name]
    ids, model, found = c.recipe.ids, texts["model.k"], []
    for kw, lines in blocks(model):
        if kw.startswith("*CONTACT_"):
            row, friction = ([float(ln[i:i + 10]) for i in range(0, 80, 10)] for ln in lines[1:3])
            found.append((kw[len("*CONTACT_"):-len("_SURFACE_TO_SURFACE_ID")], int(lines[0][:10]) - ids.contact, lines[0][10:],
                          [int(row[0]) - ids.set, int(row[1]) - ids.set, *row[2:4]], friction[:3]))
    none, rub = [0.0, 0.0, 0.0], [0.2, 0.1, 0.5] if name == "placed" else [0.0, 0.0, 0.0]
    assert found == [
        ("TIED", 0, "matfit_support_mount", [0, 8, 0.0, 2.0], none),                 # 받침 밑면 ↔ 스테이지(파트 세트)
        ("AUTOMATIC" if name == "placed" else "TIED", 1, "matfit_plate_support", [2, 1, 0.0, 0.0], rub),
        ("AUTOMATIC", 2, "matfit_tip_target", [5, 4, 0.0, 0.0], rub),
        ("AUTOMATIC", 3, "matfit_panel_plate", [4, 3, 0.0, 0.0], rub)]
    sets = {int(ls[0][:10]) - ids.set: len(ls) - 1 for kw, ls in blocks(model) if kw == "*SET_SEGMENT"}
    assert sets == {s.set_id - ids.set: len(s.segments) for s in c.mesh.segment_sets} and set(sets) == set(range(6))
    mount, sensor = cards(model, "*SET_PART_LIST")
    assert [mount[0][0] - ids.set, mount[1]] == [8, [c.recipe.rig.interface.mount_pid]]
    assert [sensor[0][0] - ids.set, sensor[1]] == [9, [c.recipe.rig.interface.force.entity_id]]


def test_case_file_and_channels(built):
    """팁은 −x로 날아가고, 하중은 시험기의 센서 단면, 이력 절점은 팁과 테이프 네 띠의 (창판, 지그 판)."""
    c, deck, texts = built["tied"]
    ids, case = c.recipe.ids, texts["case.k"]
    assert cards(case, "*INITIAL_VELOCITY_RIGID_BODY") == [[[ids.part + 5, -4000.0, 0.0, 0.0, 0.0, 0.0, 0.0]]]
    assert cards(case, "*CONTROL_TERMINATION")[0][0][0] == 6.0e-4
    assert {kw for kw, _ in blocks(case) if kw.startswith("*DATABASE_")} == {
        "*DATABASE_RCFORC", "*DATABASE_NODOUT", "*DATABASE_GLSTAT", "*DATABASE_SECFORC"}
    sets = {s.name: s.node_ids.tolist() for s in c.mesh.node_sets}
    ((first, second),) = cards(texts["model.k"], "*DATABASE_HISTORY_NODE")
    assert first + second == [*sets["tip_history"], *sets["tape_pairs"]] and len(first + second) == 9
    assert "*DATABASE_CROSS_SECTION_PLANE_ID" in texts["model.k"]
    assert deck.output_mapping.channels == (
        ChannelMap("contact_force", "secforc", 1, "x", -1.0),
        ChannelMap("impactor_displacement", "nodout", sets["tip_history"][0], "x", -1.0, rigid_pid=ids.part + 5))


def test_rate_terms_are_written_only_in_the_dynamic_stage(built):
    c, _deck, texts = built["tied"]
    fast = dict(decode_cards(texts["material.k"])[1].values)
    c.build(c.case(rated=False), "static")
    static = dict(decode_cards((c.files.root / "static" / "material.k").read_text(encoding="utf-8"))[1].values)
    names = ("t0", "t1", "edot_t", "g1c_0", "g1c_inf", "edot_g1", "s0", "s1", "g2c_0", "g2c_inf")
    assert [fast[n] for n in names] == [-3.0, -0.3, 2.0, -0.15, 0.25, 2.0, 6.0, 0.0, 0.5, 0.0]
    assert [static[n] for n in names] == [3.0, 0.0, 0.0, 0.15, 0.0, 0.0, 6.0, 0.0, 0.5, 0.0]


# ---------------------------------------------------------------- 잡 폴더

def test_jobs_share_the_model_and_the_time_step_changes_only_the_rig(copy):
    a = copy.build(copy.case(), "runs/r1/jobs/j1")
    b = copy.build(copy.case(2000.0, 1.0e-3, dt2ms=-1.0e-7), "runs/r1/jobs/j2")
    assert a.includes[1] == b.includes[1] and a.includes[1].path.startswith("runs/r1/models/m-")
    assert a.includes[0] != b.includes[0] and a.fingerprint != b.fingerprint
    old, new = ((copy.files.root / d.includes[0].path).read_text(encoding="utf-8").splitlines() for d in (a, b))
    ((before, after),) = [(x, y) for x, y in zip(old, new, strict=True) if x != y]
    assert float(after[40:50]) == -1.0e-7 and before[:40] + before[50:] == after[:40] + after[50:]
    main = (copy.files.root / "runs/r1/jobs/j2/main.k").read_text(encoding="utf-8")
    assert "\n../../models/m-" in main and "\n../../models/rig-" in main
    meta = json.loads((copy.files.root / "runs/r1/jobs/j2/deck_meta.json").read_text(encoding="utf-8"))
    assert (meta["dt2ms"], meta["end_time_s"], meta["recipe_hash"]) == (-1.0e-7, 1.0e-3, copy.recipe.recipe_hash)


# ---------------------------------------------------------------- 거절

def test_changed_files_are_refused(copy):
    case, folder = copy.case(), copy.files.root / recipe_dir(copy.recipe.recipe_id, copy.recipe.recipe_hash)
    assert load_recipe(copy.files, case) == copy.recipe
    swapped = replace(case.card_context, mid_map=tuple((k, 1 - (v - copy.recipe.ids.mid) + copy.recipe.ids.mid)
                                                       for k, v in case.card_context.mid_map))
    refused(lambda: copy.build(replace(case, card_context=swapped)), ErrorCode.HASH_MISMATCH, "model.k", "다시 하세요")
    rig = (folder / "rig_fixed.k").read_bytes()
    (folder / "rig_fixed.k").write_bytes(rig + b"$\n")
    refused(lambda: copy.build(case), ErrorCode.HASH_MISMATCH, "rig_fixed.k", "다시 하세요")
    (folder / "rig_fixed.k").unlink()
    refused(lambda: copy.build(case), ErrorCode.NOT_FOUND, "rig_fixed.k")
    data = json.loads((folder / "recipe.json").read_text(encoding="utf-8"))
    (folder / "recipe.json").write_text(json.dumps(data | {"recipe_hash": "0" * 64}), encoding="utf-8")
    refused(lambda: copy.build(case), ErrorCode.HASH_MISMATCH, "다시 하세요")
    (folder / "recipe.json").write_text(json.dumps(data | {"rig_has_mesh": False}), encoding="utf-8")
    refused(lambda: copy.build(case), ErrorCode.INVALID_INPUT, "시험기 메쉬 없음")
    unset = replace(case, case=replace(case.case, test_recipe_id=None, test_recipe_hash=None))
    refused(lambda: copy.build(unset), ErrorCode.INVALID_INPUT, "시험 레시피를 확정하세요")


def test_cases_that_cannot_run_are_refused(built):
    c = built["tied"][0]
    case = c.case()
    refused(lambda: c.build(case, gpu=True), ErrorCode.INVALID_INPUT, GPU_MSG)
    refused(lambda: c.build(c.case(coh_g1c=0.001), "bad"), ErrorCode.NUMERICAL_FAILURE, "성립하지 않습니다")
    broken = replace(case.mesh, checks=(CheckResult("volume", False, 1.0, "<= 1e-06", ""),))
    refused(lambda: c.build(replace(case, mesh=broken), "bad"), ErrorCode.INVALID_INPUT, "메쉬 검사")
    assert not (c.files.root / "bad").exists()


if __name__ == "__main__":
    for spec_name in SPECS:
        with tempfile.TemporaryDirectory() as folder:
            made = confirmed(Path(folder), spec_name)
            made.build(made.case())
            content = abridged((Path(folder) / "deck" / "model.k").read_text(encoding="utf-8"))
        (GOLDEN / f"dupont_{spec_name}.k").write_text(content, encoding="utf-8", newline="\n")
        print(GOLDEN / f"dupont_{spec_name}.k", file=sys.stderr)

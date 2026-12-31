from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from tests.fixtures.lsdyna_cases import card_ctx, small_case

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna" / "three_point_small_gpu.k"
ORDER = ("*KEYWORD", "*TITLE", "*CONTROL_TERMINATION", "*CONTROL_TIMESTEP", "*DATABASE_RCFORC",
         "*DATABASE_RBDOUT", "*DATABASE_GLSTAT", "*CONTROL_ENERGY", "*NODE", "*ELEMENT_SOLID", "*SECTION_SOLID", "*PART", "*MAT_RIGID", "*SET_SEGMENT",
         "*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE", "*DEFINE_CURVE", "*BOUNDARY_PRESCRIBED_MOTION_RIGID", "*END")


def _build(tmp_path, test_id="bending.3point@1", target="golden", gpu=False, **kw):
    files = LocalProjectFiles(tmp_path)
    case = small_case(test_id, **kw)
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder(), gpu).build(case, case.setup.output_request,
                                                                  WorkspaceRef(target))
    return files, case, deck


def _model(tmp_path, deck) -> str:
    return (tmp_path / deck.includes[0].path).read_text(encoding="utf-8")


def _keywords(text: str) -> list[str]:
    out: list[str] = []
    for ln in text.splitlines():
        if ln.startswith("*") and (not out or out[-1] != ln):
            out.append(ln)
    return out


def _section(text: str, kw: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index(kw) + 1
    out = []
    while not lines[i].startswith("*"):
        if not lines[i].startswith("$"):
            out.append(lines[i])
        i += 1
    return out


def test_three_point_model_matches_golden(tmp_path):
    """예전 카드 그대로인 GPU Dyna 덱. LS-DYNA 덱이 여기서 달라지는 줄은 test_bend_deck_elements가 본다."""
    _, _, deck = _build(tmp_path, gpu=True)
    assert (tmp_path / deck.includes[0].path).read_bytes() == GOLDEN.read_bytes()


def test_keyword_order_and_line_format(tmp_path):
    _, _, deck = _build(tmp_path)
    text = _model(tmp_path, deck)
    assert tuple(_keywords(text)) == ORDER
    for ln in text.splitlines():
        assert len(ln) <= 80 and "\t" not in ln
    assert any(ln.startswith("$#") for ln in text.splitlines())


def test_node_and_element_column_widths(tmp_path):
    _, case, deck = _build(tmp_path)
    text = _model(tmp_path, deck)
    nodes = _section(text, "*NODE")
    assert len(nodes) == case.mesh.node_ids.size
    for ln in nodes:
        assert len(ln) == 72
        int(ln[:8]), float(ln[8:24]), float(ln[24:40]), float(ln[40:56]), int(ln[56:64]), int(ln[64:72])
    assert float(nodes[0][8:24]) == pytest.approx(case.mesh.nodes[0, 0])
    elems = _section(text, "*ELEMENT_SOLID")
    assert len(elems) == case.mesh.element_ids.size
    for ln in elems:
        assert len(ln) == 80
        ids = [int(ln[i:i + 8]) for i in range(0, 80, 8)]
        assert all(v > 0 for v in ids)
    first = [int(elems[0][i:i + 8]) for i in range(0, 80, 8)]
    assert first[2:] == case.mesh.elements[0].tolist()


def test_parts_rigid_and_contacts(tmp_path):
    _, case, deck = _build(tmp_path)
    text = _model(tmp_path, deck)
    parts = _section(text, "*PART")
    pids = [(ln[:10].strip(), ln[20:30].strip()) for ln in parts if ln[:10].strip().isdigit()]
    assert pids == [("1", "1"), ("2", "2"), ("101", "1001"), ("102", "1002"), ("103", "1003")]
    assert text.count("*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE") == 3
    m = deck.output_mapping
    assert [(c.channel, c.source, c.entity_id, c.sign) for c in m.channels] == [
        ("punch_force", "rcforc", 3, -1.0), ("punch_displacement", "rbdout", 103, -1.0)]
    assert m.curves == (("force_displacement", "punch_displacement", "punch_force"),)
    bpm = _section(text, "*BOUNDARY_PRESCRIBED_MOTION_RIGID")
    assert [ln[:10].strip() for ln in bpm] == ["103"] and float(bpm[0][40:50]) == -100.0


def test_four_point_two_punches_and_impact_initial_velocity(tmp_path):
    _, _, deck = _build(tmp_path, "bending.4point@1", target="four")
    text = _model(tmp_path, deck)
    bpm = _section(text, "*BOUNDARY_PRESCRIBED_MOTION_RIGID")
    assert [ln[:10].strip() for ln in bpm] == ["103", "104"]
    forces = [c for c in deck.output_mapping.channels if c.channel == "punch_force"]
    assert [c.entity_id for c in forces] == [3, 4]
    _, case, deck = _build(tmp_path, "impact.compact@1", target="impact")
    text = _model(tmp_path, deck)
    assert "*BOUNDARY_PRESCRIBED_MOTION_RIGID" not in text and "*DEFINE_CURVE" not in text
    iv = _section(text, "*INITIAL_VELOCITY_RIGID_BODY")
    assert iv[0][:10].strip() == "103" and float(iv[0][30:40]) == -1000.0
    rigid = _section(text, "*MAT_RIGID")
    imp_ro = float(rigid[-3][10:20])   # 임팩터(마지막 지그) RO = 질량/체적
    assert 1e-6 < imp_ro < 1e-3
    assert [c[0] for c in deck.output_mapping.curves] == ["force_time", "force_displacement"]


def test_unit_system_mismatch_rejected(tmp_path):
    with pytest.raises(MatfitError) as e:
        _build(tmp_path, ctx=card_ctx(unit_system="kg-m-s"))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        _build(tmp_path, ctx=card_ctx(mid_map=(("die", 1),)))
    assert e.value.code == ErrorCode.CARD_INVALID


def test_main_include_paths_and_shared_model(tmp_path):
    files, _, deck = _build(tmp_path, target="runs/r1/jobs/s1.c0001.c1/attempt-0001")
    main = (tmp_path / deck.main.path).read_text(encoding="utf-8").splitlines()
    assert main[0] == "*KEYWORD" and main[1] == "*INCLUDE" and main[3:] == ["*INCLUDE", "material.k", "*END"]
    rel = main[2]
    assert rel.startswith("../../../models/m-") and rel.endswith("/model.k") and len(rel) <= 78 and "\\" not in rel
    assert deck.includes[0].path == "runs/r1/" + rel[len("../../../"):]
    _, _, deck2 = _build(tmp_path, target="runs/r1/jobs/s1.c0002.c1/attempt-0001")
    assert deck2.includes[0] == deck.includes[0]   # 같은 모델 지문 → model.k 공유
    assert (tmp_path / deck.includes[1].path).read_text(encoding="utf-8").startswith("$# matfit")


def test_lock_static_hash_mismatch_rejected(tmp_path):
    case = small_case()
    bad = dataclasses.replace(case, locked_keys=("die.static_e",), lock_static_hash="0" * 64)
    with pytest.raises(MatfitError) as e:
        LsDynaDeckBuilder(LocalProjectFiles(tmp_path), Mat024ErosionEncoder()).build(
            bad, bad.setup.output_request, WorkspaceRef("x"))
    assert e.value.code == ErrorCode.LOCK_MISMATCH

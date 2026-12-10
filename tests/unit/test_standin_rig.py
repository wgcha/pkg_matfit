"""단계 8 Q1: 대역 시험기 리소스."""
from __future__ import annotations

from pathlib import Path

import pytest

import ap_pkg_matfit
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import read_rig
from ap_pkg_matfit.infrastructure.solvers.lsdyna.standin_rig import _SKELETON_BODY, standin_rig_text

ROOT = Path(__file__).resolve().parents[2]
SKELETON = ROOT / "docs" / "reference" / "chit_rig_skeleton.k"
STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"


@pytest.fixture(scope="module")
def standin():
    return read_rig(STANDIN.read_bytes(), "rig.k")


def test_resource_is_generated_text():
    data = STANDIN.read_bytes()
    assert standin_rig_text().encode("utf-8") == data
    assert len(data) <= 300 * 1024


def test_body_is_skeleton_verbatim():
    lines = SKELETON.read_text(encoding="utf-8").splitlines(keepends=True)
    assert lines[31].startswith("*CONTROL_BULK_VISCOSITY") and lines[677].startswith("*END")
    assert _SKELETON_BODY == "".join(lines[31:677])


def test_bbox_matches_skeleton(standin):
    skel = read_rig(SKELETON.read_bytes(), "skel.k").model
    m = standin.model
    assert m.standin is True and m.has_mesh is True
    ref = {p.pid: p for p in skel.parts}
    assert [(p.pid, p.name, p.secid, p.mid) for p in m.parts] == [(p.pid, p.name, p.secid, p.mid) for p in skel.parts]
    for p in m.parts:
        assert p.bbox_source == "mesh" and p.element_kinds == ("hex8",)
        for a, b in zip(p.bbox.lo + p.bbox.hi, ref[p.pid].bbox.lo + ref[p.pid].bbox.hi):
            assert abs(a - b) <= 0.01
    assert {c.cid for c in m.contacts} == {c.cid for c in skel.contacts}
    assert m.end_time_s == skel.end_time_s


def test_mesh_rules(standin):
    m = standin.model
    parts = {p.pid: p for p in m.parts}
    assert parts[22].n_elements == 2 * 5 * 6                 # 0.8 mm PCB 2층, 50/10, 60/10
    assert parts[10007].n_elements == 4 * 7 * 11
    ids = standin.mesh
    assert ids.node_ids.min() == 1 and ids.element_ids.min() == 1
    assert ids.element_ids.max() == ids.element_ids.size


def test_element_size_parameter():
    coarse = read_rig(standin_rig_text(50.0).encode(), "c.k").model
    assert {p.pid: p.n_elements for p in coarse.parts}[6534842] == 2 * 2 * 3
    with pytest.raises(ValueError):
        standin_rig_text(0.0)

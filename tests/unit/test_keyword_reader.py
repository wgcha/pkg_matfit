"""단계 8 Q1: LS-DYNA rig 키워드 판독기."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import RigKeywordIO
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.rig import ELEMENT_KINDS, RigConfig, RigInterface
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO, read_rig

ROOT = Path(__file__).resolve().parents[2]
SKELETON = ROOT / "docs" / "reference" / "chit_rig_skeleton.k"
TET10_SMALL = ROOT / "tests" / "fixtures" / "lsdyna" / "rig_tet10_small.k"

_EXPECTED_PARTS = {
    22: ("PCB_BLR", 8096, 4), 10007: ("STAGE", 1, 3), 10011: ("POP_BODY", 2, 5),
    6534840: ("SENSOR", 2, 2), 6534842: ("SUPPORT", 1, 1), 6534843: ("JIG_SUPPORT_L", 2, 5),
    6534844: ("JIG_SUPPORT_R", 2, 5), 6534845: ("SENSOR_STEEL", 2, 6534843), 6534847: ("BENDING_JIG", 1, 5),
    6534850: ("Tip_200R", 8098, 6534839),
}


@pytest.fixture(scope="module")
def skeleton():
    return read_rig(SKELETON.read_bytes(), "chit_rig_skeleton.k")


def test_io_satisfies_protocol():
    io: RigKeywordIO = LsDynaRigIO()
    assert callable(io.read) and callable(io.write_fixed) and callable(io.write_model)


def test_skeleton_parts(skeleton):
    m = skeleton.model
    assert {p.pid: (p.name, p.secid, p.mid) for p in m.parts} == _EXPECTED_PARTS
    assert [p.pid for p in m.parts] == sorted(_EXPECTED_PARTS)
    assert m.has_mesh is False and skeleton.mesh is None
    assert m.standin is False
    pcb = next(p for p in m.parts if p.pid == 22)
    assert pcb.bbox_source == "header"
    assert pcb.bbox.lo[0] == pytest.approx(-3.01) and pcb.bbox.hi[0] == pytest.approx(-2.21)
    assert (pcb.n_elements, pcb.n_nodes) == (6008, 6286)
    assert all(p.bbox_source == "header" for p in m.parts)


def test_skeleton_cards(skeleton):
    m = skeleton.model
    assert {c.cid for c in m.contacts} == {101, 109, 110, 111, 391}
    c391 = next(c for c in m.contacts if c.cid == 391)
    assert (c391.title, c391.surfa, c391.surfb, c391.surfa_type, c391.surfb_type) == ("BGA_BLR", 1000000028, 22, 2, 3)
    assert c391.keyword == "*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID"
    assert m.end_time_s == 2.6e-4
    mats = {x.mid: x for x in m.materials}
    assert mats[6534843].e == 250000 and mats[6534843].ro == pytest.approx(7.8e-9)
    assert mats[6534843].title == "MAT_STEEL" and mats[3].title == "Stage_elastic"
    assert "*CONTROL_HOURGLASS" in m.controls and "*CONTROL_TERMINATION" in m.controls
    sets = {(s.kind, s.sid): s for s in m.sets}
    assert sets[("part", 16)].members == (6534843, 6534844)
    assert sets[("part", 9)].name == "SET-POP_BODY"
    assert sets[("part", 1000000028)].name == "AP_BOTTOM"
    assert sets[("segment", 18)].size == 64 and sets[("segment", 18)].name == "SET-POP_ELEM"
    assert sets[("node", 30)].size == 69 and sets[("node", 30)].members == ()
    assert ("node", 7) in sets and ("part", 7) in sets          # 종류별 SID 이름공간
    assert any(i.severity == "warning" and i.path == "sets.part.1000000028" for i in m.issues)


def test_skeleton_id_use(skeleton):
    use = {u.kind: u for u in skeleton.model.id_use}
    assert set(use) == {"node", "element", "part", "mid", "secid", "set", "contact"}
    assert use["element"].count == 0
    assert (use["node"].lo, use["node"].hi) == (1987905, 9161873)   # 메쉬 없음 → 세트 참조 절점
    assert use["node"].ids == ()
    assert set(_EXPECTED_PARTS) <= set(use["part"].ids)
    assert 5700957 in use["part"].ids                                 # 절점 강체 PID도 사용 중
    assert use["contact"].ids == (101, 109, 110, 111, 391)
    assert use["mid"].ids == (1, 2, 3, 4, 5, 6534839, 6534843)
    assert use["secid"].ids == (1, 2, 8096, 8098)


def test_tet10_two_card_and_hex8():
    r = read_rig(TET10_SMALL.read_bytes(), "rig_tet10_small.k")
    m = r.model
    parts = {p.pid: p for p in m.parts}
    assert parts[1].element_kinds == ("hex8",) and parts[1].n_nodes == 8
    assert parts[2].element_kinds == ("tet10",) and parts[2].n_nodes == 10
    assert m.has_mesh and parts[2].bbox_source == "mesh"
    assert parts[2].bbox.lo == (2.0, 0.0, 0.0) and parts[2].bbox.hi == (3.0, 1.0, 1.0)
    mesh = r.mesh
    assert mesh.element_ids.tolist() == [100, 200]
    assert mesh.conn[1].tolist() == list(range(11, 21))
    assert mesh.conn[0].tolist() == [1, 2, 3, 4, 5, 6, 7, 8, -1, -1]
    assert [ELEMENT_KINDS[k] for k in mesh.kinds] == ["hex8", "tet10"]
    assert m.end_time_s == 1e-4
    assert {c.cid for c in m.contacts} == {41}
    use = {u.kind: u for u in m.id_use}
    assert (use["node"].lo, use["node"].hi, use["node"].count) == (1, 20, 18)
    assert (use["element"].lo, use["element"].hi) == (100, 200)
    assert not [i for i in m.issues]


def _deck(*body: str) -> bytes:
    return ("\n".join(("*KEYWORD", *body, "*END")) + "\n").encode()


_PART = ("*PART", "P1", "         1         1         1")


def test_comma_node_and_element():
    data = _deck(*_PART, "*NODE", "1,0.0,0.0,0.0", "2, 1.5, 0, 0", "3,0,1,0", "4,0,0,1",
                 "*ELEMENT_SOLID", "10,1,1,2,3,4,4,4,4,4")
    r = read_rig(data, "comma.k")
    assert r.mesh.nodes[1].tolist() == [1.5, 0.0, 0.0]
    assert r.model.parts[0].element_kinds == ("tet4",)
    assert r.mesh.conn[0].tolist() == [1, 2, 3, 4, 4, 4, 4, 4, -1, -1]


def test_penta_and_tet4_patterns():
    nodes = ["*NODE"] + [f"{i:8d}{x:16.1f}{y:16.1f}{z:16.1f}" for i, (x, y, z) in enumerate(
        [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1)], 1)]
    elems = ["*ELEMENT_SOLID",
             "".join(f"{v:8d}" for v in (1, 1, 1, 2, 3, 4, 5, 5, 6, 6)),       # penta6
             "".join(f"{v:8d}" for v in (2, 1, 1, 2, 3, 4, 4, 4, 4, 4))]       # tet4
    r = read_rig(_deck(*_PART, *nodes, *elems), "p.k")
    assert [ELEMENT_KINDS[k] for k in r.mesh.kinds] == ["penta6", "tet4"]


def test_long_format_rejected():
    for head in ("*KEYWORD LONG=Y", "*KEYWORD long=y"):
        with pytest.raises(MatfitError) as e:
            read_rig(f"{head}\n*END\n".encode(), "l.k")
        assert e.value.code == ErrorCode.INVALID_INPUT and "긴 형식" in e.value.message
    with pytest.raises(MatfitError) as e:
        read_rig(_deck("*NODE +", "1 0 0 0"), "l.k")
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_broken_number_reports_line():
    data = _deck(*_PART, "*NODE", f"{1:8d}{0.0:16.1f}{0.0:16.1f}{0.0:16.1f}", f"{2:8d}{'1.0.0':>16}{0.0:16.1f}{0.0:16.1f}")
    with pytest.raises(MatfitError) as e:
        read_rig(data, "bad.k")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert ("line", "7") in e.value.detail and ("source", "bad.k") in e.value.detail
    data = _deck("*PART", "P1", "        1x         1         1")
    with pytest.raises(MatfitError) as e:
        read_rig(data, "bad.k")
    assert ("line", "4") in e.value.detail
    data = _deck(*_PART, "*ELEMENT_SOLID", "".join(f"{v:8d}" for v in (1, 1, 1, 2, 3, 4, 5, 6, 7)) + "      ab")
    with pytest.raises(MatfitError) as e:
        read_rig(data, "bad.k")
    assert ("line", "6") in e.value.detail


def test_undefined_node_rejected():
    data = _deck(*_PART, "*ELEMENT_SOLID", "".join(f"{v:8d}" for v in (1, 1, 1, 2, 3, 4, 4, 4, 4, 4)))
    with pytest.raises(MatfitError) as e:
        read_rig(data, "x.k")
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_include_resolution():
    main = _deck("*INCLUDE", "sub/parts.k")
    sub = "\n".join(("*KEYWORD", *_PART, "*INCLUDE", "mats.k", "*END")).encode() + b"\n"
    mats = _deck("*MAT_ELASTIC", "         17.80000E-9  210000.0       0.3")
    r = read_rig(main, "main.k", {"parts.k": sub, "mats.k": mats})
    assert [p.pid for p in r.model.parts] == [1]
    assert [m.mid for m in r.model.materials] == [1]
    assert [n for n, _ in r.model.includes] == ["mats.k", "parts.k"]
    with pytest.raises(MatfitError) as e:
        read_rig(main, "main.k", {})
    assert e.value.code == ErrorCode.NOT_FOUND
    loop = _deck("*INCLUDE", "a.k")
    with pytest.raises(MatfitError) as e:
        read_rig(loop, "main.k", {"a.k": loop})
    assert e.value.code == ErrorCode.INVALID_INPUT and "깊이" in e.value.message


def _big_deck(n_nodes: int = 45_000, n_tet10: int = 60_000, n_hex: int = 2_000) -> bytes:
    """원본 rig 규모(9 MB·16만 줄 남짓)의 합성 덱: tet10 2카드 + hex8 1줄."""
    rng = np.random.default_rng(7)
    xyz = rng.uniform(-100.0, 100.0, size=(n_nodes, 3))
    node_lines = "\n".join(f"{i + 1:8d}{x:16.6f}{y:16.6f}{z:16.6f}" for i, (x, y, z) in enumerate(xyz.tolist()))
    ids = np.arange(n_tet10)
    conn = (ids[:, None] * 10 + np.arange(10)[None, :]) % n_nodes + 1
    tet_lines = "\n".join(f"{e + 1:8d}{1 + e % 2:8d}\n" + "".join(f"{v:8d}" for v in row)
                          for e, row in enumerate(conn.tolist()))
    hconn = (np.arange(n_hex)[:, None] * 8 + np.arange(8)[None, :]) % n_nodes + 1
    hex_lines = "\n".join(f"{n_tet10 + e + 1:8d}{3:8d}" + "".join(f"{v:8d}" for v in row)
                          for e, row in enumerate(hconn.tolist()))
    parts = "\n".join(f"*PART\nP{p}\n{p:10d}{1:10d}{1:10d}" for p in (1, 2, 3))
    text = (f"*KEYWORD\n{parts}\n*NODE\n{node_lines}\n*ELEMENT_SOLID\n{tet_lines}\n"
            f"*ELEMENT_SOLID\n{hex_lines}\n*END\n")
    return text.encode()


def test_large_file_reads_in_seconds():
    data = _big_deck()
    assert len(data) > 8_000_000 and data.count(b"\n") > 165_000
    t0 = time.perf_counter()
    r = read_rig(data, "big.k")
    dt_read = time.perf_counter() - t0
    m = r.model
    assert m.has_mesh and r.mesh.element_ids.size == 62_000
    assert {p.pid: p.element_kinds for p in m.parts} == {1: ("tet10",), 2: ("tet10",), 3: ("hex8",)}
    assert dt_read < 6.0, f"판독 {dt_read:.2f} s"
    roles = ((1, "fixed"), (2, "replace"), (3, "fixed"))
    cfg = RigConfig("big", m.sha256, roles, RigInterface(mount_pid=1))
    t0 = time.perf_counter()
    out, rep = LsDynaRigIO().write_fixed(data, {}, cfg)
    dt_write = time.perf_counter() - t0
    assert dt_write < 8.0, f"작성 {dt_write:.2f} s"
    assert ("elements", 2, "replace 파트 요소 30000개") in rep.dropped


# ---------------------------------------------------------------- *PARAMETER (이슈 #19)

_PARAM_BLOCK = ("*PARAMETER",
                "$#   prmr1      val1     prmr2      val2     prmr3      val3     prmr4      val4",
                "R      E_A  111000.0R    RHO_A1.2300E-09I      PID         7",
                "R     VELO   -1500.0")


def _mat(*rows: str) -> tuple[str, ...]:
    return ("*MAT_ELASTIC", *rows)


def test_parameter_refs_resolved_in_material_and_ids():
    data = _deck(*_PARAM_BLOCK, "*PART", "P1", "      &PID         1         1",
                 *_mat("         1    &RHO_A      &e_a       0.3"),
                 "*NODE", f"{1:8d}{'-&VELO':>16}{0.0:16.1f}{0.0:16.1f}")
    r = read_rig(data, "param.k")
    assert [p.pid for p in r.model.parts] == [7]
    m = r.model.materials[0]
    assert (m.ro, m.e, m.pr) == (pytest.approx(1.23e-9), 111000.0, 0.3)
    assert not [i for i in r.model.issues if "PARAMETER" in i.message]


def test_parameter_comma_format_and_later_definition():
    data = _deck(*_mat("1,&RO,&E,0.3"), "*PARAMETER", "R RO,2.5e-9,R E,7.0e4", "*PARAMETER_LOCAL", "R,E,8.0e4")
    m = read_rig(data, "c.k").model.materials[0]
    assert m.ro == pytest.approx(2.5e-9) and m.e == 8.0e4


def test_parameter_expression_leaves_value_empty_with_warning():
    data = _deck("*PARAMETER_EXPRESSION", "R      E_X 2.0*1.0e5", *_mat("         1   7.8e-09      &E_X       0.3"))
    r = read_rig(data, "e.k")
    assert r.model.materials[0].e is None and r.model.materials[0].ro == pytest.approx(7.8e-9)
    assert any("E_X" in i.message and i.severity == "warning" for i in r.model.issues)


@pytest.mark.parametrize("body,needle", [
    (_mat("         1   &MISSING    1000.0       0.3"), "정의되지 않은"),
    (("*PARAMETER", "C     NAME      text", *_mat("         1     &NAME    1000.0       0.3")), "문자"),
    (("*PARAMETER", "R      PID       1.5", "*PART", "P1", "      &PID         1         1"), "정수"),
    (("*PARAMETER", "R        X      abc"), "값 형식"),
])
def test_parameter_errors_are_clear(body, needle):
    with pytest.raises(MatfitError) as e:
        read_rig(_deck(*body), "bad.k")
    assert e.value.code == ErrorCode.INVALID_INPUT and needle in e.value.message


def test_parameter_block_kept_in_rig_fixed():
    data = _deck(*_PARAM_BLOCK, "*PART", "P1", "         1         1         1",
                 *_mat("         1    &RHO_A      &E_A       0.3"))
    r = read_rig(data, "keep.k")
    cfg = RigConfig("r", r.model.sha256, ((1, "fixed"),), RigInterface())
    fixed, _rep = LsDynaRigIO().write_fixed(data, {}, cfg)
    assert b"*PARAMETER" in fixed and b"&RHO_A" in fixed

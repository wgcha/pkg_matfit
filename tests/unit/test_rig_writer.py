"""단계 8 Q1: rig_fixed.k 작성기."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

import ap_pkg_matfit
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.rig import (
    RigConfig, RigInterface, RigMaterial, base_fix_dof, default_base_fix, suggest_roles,
)
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO, read_rig, split_blocks

STANDIN = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna" / "chit_rig_skeleton10.k"   # 대체·삭제 규칙을 보는 10파트 덱(옛 대역 v2)
REPLACED = (22, 6534843, 6534844, 6534847, 6534850)


def _config(data: bytes, roles=None) -> RigConfig:
    m = read_rig(data, "rig.k").model
    return RigConfig("r", m.sha256, roles or suggest_roles(m.parts), RigInterface(mount_pid=10011))


def _block(data: bytes, keyword: str) -> bytes:
    b = next(b for b in split_blocks(data, "x") if b.keyword == keyword)
    return b.head + b"".join(b.lines)


@pytest.fixture(scope="module")
def standin():
    data = STANDIN.read_bytes()
    out, rep = LsDynaRigIO().write_fixed(data, {}, _config(data))
    return data, out, rep


def test_standin_default_roles(standin):
    data, out, rep = standin
    src = read_rig(data, "rig.k")
    fixed = read_rig(out, "rig_fixed.k")
    m = fixed.model
    assert [p.pid for p in m.parts] == [10007, 10011, 6534840, 6534842, 6534845]
    assert not set(fixed.mesh.element_part_ids.tolist()) & set(REPLACED)
    # 제외 파트 전용 절점 없음(대역 rig은 파트끼리 절점을 공유하지 않는다)
    src_nodes = {p.pid: p.n_nodes for p in src.model.parts}
    assert fixed.mesh.node_ids.size == sum(n for pid, n in src_nodes.items() if pid not in REPLACED)
    # 다시 판독한 fixed 파트 요소 수 = 원본
    assert {p.pid: p.n_elements for p in m.parts} == {p.pid: p.n_elements for p in src.model.parts
                                                       if p.pid not in REPLACED}
    part_sets = {s.sid for s in m.sets if s.kind == "part"}
    assert 16 not in part_sets and 23 not in part_sets and {9, 11, 15, 21} <= part_sets
    assert {c.cid for c in m.contacts} == {101, 109}
    assert b"*CONTROL_TERMINATION" not in out and b"*DATABASE_" not in out
    assert _block(out, "*CONTROL_HOURGLASS") == _block(data, "*CONTROL_HOURGLASS")
    assert _block(out, "*MAT_ELASTIC_TITLE") == _block(data, "*MAT_ELASTIC_TITLE")
    lines = out.split(b"\n")
    assert lines[0] == b"*KEYWORD"
    assert lines[1] == f"$ matfit rig_fixed source={src.model.sha256} roles={rep.roles_hash}".encode()
    assert out.endswith(b"*END\n") and out.count(b"*KEYWORD") == 1
    assert b"MATFIT STANDIN" not in out                      # *KEYWORD 블록 주석은 머리와 함께 빠진다


def test_report(standin):
    data, out, rep = standin
    from ap_pkg_matfit.domain.hashing import sha256_bytes
    assert rep.source_sha256 == sha256_bytes(data) and rep.fixed_sha256 == sha256_bytes(out)
    assert rep.roles_hash == content_hash(_config(data).roles)
    assert rep.kept_parts == (10007, 10011, 6534840, 6534842, 6534845)
    assert list(rep.dropped) == sorted(rep.dropped)
    d = set(rep.dropped)
    for pid in REPLACED:
        assert ("part", pid, "replace") in d
    assert ("elements", 22, "replace 파트 요소 60개") in d
    for sid in (16, 23, 24, 1000000028):
        assert ("set_part", sid, "빈 세트 삭제") in d
    assert {x[1] for x in d if x[0] == "contact"} == {110, 111, 391}
    assert ("keyword", 0, "*CONTROL_TERMINATION") in d and ("keyword", 0, "*DATABASE_RCFORC") in d
    assert any(x[0] == "nodes" for x in d)


def test_deterministic(standin):
    data, out, rep = standin
    out2, rep2 = LsDynaRigIO().write_fixed(data, {}, _config(data))
    assert out2 == out and rep2 == rep


def test_all_fixed_keeps_everything_but_owned():
    data = STANDIN.read_bytes()
    m = read_rig(data, "rig.k").model
    roles = tuple((p.pid, "fixed") for p in sorted(m.parts, key=lambda p: p.pid))
    out, rep = LsDynaRigIO().write_fixed(data, {}, _config(data, roles))
    m2 = read_rig(out, "f.k").model
    assert [(p.pid, p.n_elements) for p in m2.parts] == [(p.pid, p.n_elements) for p in m.parts]
    # 391은 rig에 없는 파트만 가진 세트 1000000028을 참조하므로 여전히 삭제
    assert {c.cid for c in m2.contacts} == {101, 109, 110, 111}
    assert {x[0] for x in rep.dropped} == {"keyword", "set_part", "contact"}


_SHARED = """*KEYWORD
*PART
A
         1         1         1
*PART
B
         2         1         1
*SET_NODE_LIST
         5
         1         9        12         0         0         0         0         0
*SET_SEGMENT
         6
         1         2         3         4
         9        10        11        12
*SET_PART_LIST
         7
         1         2         0         0         0         0         0         0
*CONSTRAINED_NODAL_RIGID_BODY
        77         0         5
*NODE
{nodes}
*ELEMENT_SOLID
       1       1       1       2       3       4       5       6       7       8
       2       2       5       6       7       8       9      10      11      12
*END
"""


def _shared_deck() -> bytes:
    pts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
           (0, 0, 2), (1, 0, 2), (1, 1, 2), (0, 1, 2)]
    nodes = "\n".join(f"{i:8d}{x:16.1f}{y:16.1f}{z:16.1f}" for i, (x, y, z) in enumerate(pts, 1))
    return _SHARED.format(nodes=nodes).encode()


def test_shared_nodes_and_set_rewrite():
    data = _shared_deck()
    cfg = _config(data, ((1, "fixed"), (2, "drop")))
    out, rep = LsDynaRigIO().write_fixed(data, {}, cfg)
    r = read_rig(out, "f.k")
    # 공유 절점 5~8은 남고, B 전용 9~12만 삭제
    assert sorted(r.mesh.node_ids.tolist()) == list(range(1, 9))
    sets = {(s.kind, s.sid): s for s in r.model.sets}
    assert sets[("part", 7)].members == (1,)
    assert sets[("node", 5)].size == 1                       # 9·12 제거
    assert sets[("segment", 6)].size == 1                    # 9..12 세그먼트 제거
    assert b"         1         0         0         0         0         0         0         0\n" in out
    assert b"CONSTRAINED_NODAL_RIGID_BODY" in out             # 절점 세트가 남아 강체 유지
    d = set(rep.dropped)
    assert ("part", 2, "drop") in d and ("elements", 2, "drop 파트 요소 1개") in d
    assert ("nodes", 0, "제외 파트 전용 절점 4개") in d
    assert ("set_node", 5, "절점 2개 제거: [9, 12]") in d
    assert ("set_part", 7, "PID 1개 제거: [2]") in d


def test_emptied_node_set_drops_rigid_body():
    data = _shared_deck().replace(b"         5\n         1         9", b"         5\n        10         9")
    out, rep = LsDynaRigIO().write_fixed(data, {}, _config(data, ((1, "fixed"), (2, "replace"))))
    assert b"CONSTRAINED_NODAL_RIGID_BODY" not in out
    assert ("set_node", 5, "빈 세트 삭제") in rep.dropped
    assert any(x[0] == "constrained" and x[1] == 77 for x in rep.dropped)


def test_includes_are_inlined():
    main = b"*KEYWORD\n*INCLUDE\nparts.k\n*CONTROL_HOURGLASS\n         5       0.1\n*END\n"
    sub = (b"*KEYWORD\n*PART\nA\n         1         1         1\n*PART\nB\n         2         1         1\n"
           b"*MAT_ELASTIC\n         17.80000E-9  210000.0       0.3\n*END\n")
    m = read_rig(main, "main.k", {"parts.k": sub}).model
    cfg = RigConfig("r", m.sha256, ((1, "fixed"), (2, "replace")), RigInterface(mount_pid=1))
    out, rep = LsDynaRigIO().write_fixed(main, {"parts.k": sub}, cfg)
    assert b"*INCLUDE" not in out and out.count(b"*KEYWORD") == 1 and out.count(b"*END") == 1
    r = read_rig(out, "f.k").model
    assert [p.pid for p in r.parts] == [1] and [x.mid for x in r.materials] == [1]


def test_config_checks():
    data = STANDIN.read_bytes()
    cfg = _config(data)
    with pytest.raises(MatfitError) as e:
        LsDynaRigIO().write_fixed(data, {}, RigConfig("r", "0" * 64, cfg.roles, cfg.interface))
    assert e.value.code == ErrorCode.HASH_MISMATCH
    with pytest.raises(MatfitError) as e:
        LsDynaRigIO().write_fixed(data, {}, RigConfig("r", cfg.rig_sha256, cfg.roles[1:], cfg.interface))
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_write_model_needs_q4():
    try:
        from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck  # noqa: F401
    except ImportError:
        with pytest.raises(NotImplementedError):
            LsDynaRigIO().write_model(None, None, ())  # type: ignore[arg-type]
    else:
        pytest.skip("Q4 chit_deck 병합됨: write_model은 test_lsdyna_chit_deck.py가 검사")


# ---------------------------------------------------------------- 밑면 구속(*BOUNDARY_SPC_NODE)

RIG = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"     # 내장 표준 시험기
SUPPORT_PID, STAGE_PID = 6534842, 10007


def _spc(out: bytes) -> dict[int, tuple[int, ...]]:
    rows = [ln.split() for ln in _block(out, "*BOUNDARY_SPC_NODE").decode().splitlines()[1:] if ln[:1] != "$"]
    assert all(int(r[1]) == 0 and len(r) == 8 for r in rows) and len({r[0] for r in rows}) == len(rows)
    return {int(r[0]): tuple(int(v) for v in r[2:]) for r in rows}


def _write(data: bytes, axis: str = "-x", roles=None, fix=((STAGE_PID, "slide"), (SUPPORT_PID, "all"))) -> bytes:
    m = read_rig(data, "rig.k").model
    itf = RigInterface(axis, 10011, base_fix=fix)
    return LsDynaRigIO().write_fixed(data, {}, RigConfig("r", m.sha256, roles or suggest_roles(m.parts), itf))[0]


def _bottom(out: bytes, pid: int) -> set[int]:
    """요소에서 다시 센 파트 밑면 절점(전역 z 최소)."""
    mesh = read_rig(out, "rig_fixed.k").mesh
    xyz = dict(zip(mesh.node_ids.tolist(), mesh.nodes.tolist()))
    used = {n for n in mesh.conn[mesh.element_part_ids == pid].ravel().tolist() if n > 0}
    low = min(xyz[n][2] for n in used)
    return {n for n in used if abs(xyz[n][2] - low) < 1e-6}


def test_tester_bottom_faces_are_fixed():
    """SUPPORT 밑면은 모든 자유도, STAGE 밑면은 충격 방향(x) 병진만 빼고 고정. 다른 절점은 건드리지 않고 시험기 카드도 그대로다."""
    data = RIG.read_bytes()
    out, plain = _write(data), _write(data, fix=())
    spc = _spc(out)
    assert {n for n, d in spc.items() if d == (1, 1, 1, 1, 1, 1)} == _bottom(out, SUPPORT_PID)
    assert {n for n, d in spc.items() if d == (0, 1, 1, 1, 1, 1)} == _bottom(out, STAGE_PID)
    assert len(spc) == len(_bottom(out, SUPPORT_PID)) + len(_bottom(out, STAGE_PID)) > 0
    assert b"*BOUNDARY" not in plain and out.startswith(plain.removesuffix(b"*END\n")) and out.endswith(b"*END\n")
    assert max(map(len, out.splitlines())) <= max(80, *map(len, plain.splitlines()))
    assert out == _write(data)                                                   # 같은 입력 → 같은 바이트


def test_bottom_fix_follows_the_impact_axis_and_roles():
    data = RIG.read_bytes()
    assert (base_fix_dof("slide", "+y"), base_fix_dof("slide", "-z"), base_fix_dof("all", "-x")) == (
        (1, 0, 1, 1, 1, 1), (1, 1, 0, 1, 1, 1), (1,) * 6)
    assert set(_spc(_write(data, "+y")).values()) == {(1,) * 6, (1, 0, 1, 1, 1, 1)}
    roles = {**dict(suggest_roles(read_rig(data, "rig.k").model.parts)), STAGE_PID: "drop"}
    assert set(_spc(_write(data, roles=tuple(sorted(roles.items())))).values()) == {(1,) * 6}       # 뺀 파트는 고정하지 않는다
    assert set(_spc(_write(data, fix=((SUPPORT_PID, "slide"), (SUPPORT_PID, "all")))).values()) == {(1,) * 6}    # 겹치면 합친다


def test_default_bottom_fix_by_part_name():
    m = read_rig(RIG.read_bytes(), "rig.k").model
    assert default_base_fix(m) == ((STAGE_PID, "slide"), (SUPPORT_PID, "all"))
    mid = next(p.mid for p in m.parts if p.pid == SUPPORT_PID)
    rigid = tuple(RigMaterial(x.mid, "*MAT_RIGID_TITLE", x.title, x.ro, x.e, x.pr) if x.mid == mid else x for x in m.materials)
    assert default_base_fix(replace(m, materials=rigid)) == ((STAGE_PID, "slide"),)      # 강체는 재료 카드가 구속을 정한다
    renamed = tuple(replace(p, name=f" {p.name.lower()} " if p.pid == STAGE_PID else "JIG_SUPPORT_L") for p in m.parts)
    assert default_base_fix(replace(m, parts=renamed)) == ((STAGE_PID, "slide"),)        # 이름 전체가 같아야 한다

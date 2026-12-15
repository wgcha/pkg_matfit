"""단계 18 D2 마찰(계약 stage18-recipe-combos §5): 검사 표, 기본값 생략(JSON·해시), 덱 FS·FD·DC 칸
(굽힘 AUTOMATIC 접촉 전부·CHIT 4종 접촉), TIED 0."""
from __future__ import annotations

import dataclasses
import math

import pytest
from chit_block_helpers import deep, mid_map, standin_bundle

from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition, case_from_condition
from ap_pkg_matfit.domain.chit_geometry import FRICTION_PATH, build_assembly, validate_chit
from ap_pkg_matfit.domain.chit_spec import ContactOptions, recipe_hash
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.friction import friction_fields, friction_issues
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec, build_geometry
from ap_pkg_matfit.domain.hashing import canonical_json, content_hash, to_jsonable
from ap_pkg_matfit.domain.mesh import MeshSpec, mesh_hexa
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.plugins.test_types.chit_impact import ChitImpact
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
from tests.fixtures import legacy_chit as LC

from conftest import make_case

NAN = float("nan")
DC0 = "감쇠 DC = 0이라 LS-DYNA는 μd를 쓰지 않는다"
UP = "동적 μd가 정적 μs보다 크다"


# ---------------------------------------------------------------- (4) 검사 표

@pytest.mark.parametrize("fs, fd, dc, errors, warnings", [
    (0.0, None, 0.0, [], []),
    (0.3, None, 0.0, [], []),
    (1.0, 1.0, 0.0, [], []),
    (0.3, 0.3, 0.0, [], []),                       # μd = μs: DC는 쓰이지 않지만 경고 없음
    (0.3, 0.2, 0.01, [], []),
    (-0.1, None, 0.0, ["μs = -0.1"], []),
    (1.2, None, 0.0, ["μs = 1.2"], []),
    (NAN, None, 0.0, ["μs = nan"], []),
    (math.inf, None, 0.0, ["μs = inf"], []),
    (True, None, 0.0, ["μs = True"], []),
    (0.3, -0.2, 0.0, ["μd = -0.2"], []),
    (0.3, 1.5, 0.0, ["μd = 1.5"], []),
    (0.3, NAN, 0.0, ["μd = nan"], []),
    (0.3, None, -1.0, ["감쇠 계수(DC)는 0 이상이어야 한다"], []),
    (0.3, 0.2, NAN, ["감쇠 계수(DC)는 0 이상이어야 한다"], []),
    (0.3, 0.2, 0.0, [], [DC0]),
    (0.2, 0.3, 0.01, [], [UP]),
    (0.2, 0.3, 0.0, [], [DC0, UP]),
    (1.5, 0.3, 0.0, ["μs = 1.5"], []),             # 오류가 있으면 경고는 보지 않는다
])
def test_friction_issue_table(fs, fd, dc, errors, warnings):
    issues = friction_issues(fs, fd, dc, "p")
    errs = [i for i in issues if i.severity == "error"]
    warns = [i for i in issues if i.severity == "warning"]
    assert len(errs) == len(errors) and len(warns) == len(warnings), issues
    for i, want in zip(errs, errors):
        assert want in i.message and i.code == ErrorCode.INVALID_INPUT and i.path == "p"
        if "μs" in want or "μd" in want:
            assert i.message.startswith("마찰계수는 0 이상 1 이하여야 한다(")
    for i, want in zip(warns, warnings):
        assert want in i.message and i.path == "p"
    if fd is not None and DC0 in warnings:
        assert warns[0].message == (f"동적 마찰계수 μd({fd:.6g})가 정적 μs({fs:.6g})와 다른데 감쇠 DC = 0이라 LS-DYNA는 "
                                    "μd를 쓰지 않는다 — μd를 쓰려면 DC > 0")
    if UP in warnings:
        assert warns[-1].message == "동적 μd가 정적 μs보다 크다(보통 μd ≤ μs) — 값 확인"


def test_friction_fields_fd_none_is_fs():
    assert friction_fields(0.3, None, 0.0) == (0.3, 0.3, 0.0)
    assert friction_fields(0.3, 0.2, 0.05) == (0.3, 0.2, 0.05)


def test_bend_case_validation_and_only_bend_tests():
    three, four = ThreePointBending(), FourPointBending()
    ok = dataclasses.replace(make_case("bending.3point@1"), friction_static=0.3, friction_dynamic=0.2,
                             friction_decay=0.01)
    assert three.validate(ok) == ()
    assert four.validate(dataclasses.replace(make_case("bending.4point@1"), friction_static=0.2)) == ()
    bad = dataclasses.replace(ok, friction_static=1.5)
    assert [i.path for i in three.validate(bad)] == ["friction"]
    with pytest.raises(Exception) as ei:
        three.setup(dataclasses.replace(ok, friction_decay=-1.0))
    assert ei.value.code == ErrorCode.INVALID_INPUT                     # type: ignore[attr-defined]
    # 경고(μd ≠ μs ∧ DC = 0)는 검증 오류가 아니다(컴파일 경고·화면 글)
    assert three.validate(dataclasses.replace(ok, friction_decay=0.0)) == ()
    # 굽힘 레시피 연결 시험이 아니면 기본값만(CHIT 마찰은 시험 레시피, 간이 충격은 0)
    chit = CaseSpec("k", "s", "impact.chit@1", "jig.chit@1", "front", None, "fit",
                    (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0)))
    for plugin, c in ((CompactImpact(), make_case("impact.compact@1")), (ChitImpact(), chit)):
        c = dataclasses.replace(c, friction_static=0.2)
        msgs = [i.message for i in plugin.validate(c) if i.path == "friction"]
        assert msgs and "bending.3point@1·bending.4point@1 케이스에서만" in msgs[0]


def test_setup_carries_friction_and_compact_is_zero():
    c = dataclasses.replace(make_case("bending.3point@1"), friction_static=0.3, friction_dynamic=0.2,
                            friction_decay=0.01)
    s = ThreePointBending().setup(c)
    assert (s.friction_static, s.friction_dynamic, s.friction_decay) == (0.3, 0.2, 0.01)
    s4 = FourPointBending().setup(dataclasses.replace(make_case("bending.4point@1"), friction_static=0.25))
    assert (s4.friction_static, s4.friction_dynamic, s4.friction_decay) == (0.25, None, 0.0)
    sc = CompactImpact().setup(make_case("impact.compact@1"))
    assert (sc.friction_static, sc.friction_dynamic, sc.friction_decay) == (0.0, None, 0.0)


# ---------------------------------------------------------------- (1)·(3) 기본값 생략: JSON·해시

def test_defaults_are_omitted_from_json_and_hashes():
    case = make_case("bending.3point@1")
    for obj in (case, ThreePointBending().setup(case), BendMethod("m", "bending.3point@1", "jig.3pt.std@1", (),
                                                                  "aligned_hexa_v1"),
                BendMethodCondition("front", "front")):
        d = to_jsonable(obj)
        assert not any(k.startswith("friction") for k in d), d          # type: ignore[union-attr]
    assert to_jsonable(ContactOptions()) == {"board": "tied", "friction": 0.0}   # 정적 μs는 예전처럼 늘 저장
    assert to_jsonable(ContactOptions(friction=0.1)) == {"board": "tied", "friction": 0.1}
    # -0.0도 기본값(생략)
    s0 = ThreePointBending().setup(case)
    s1 = ThreePointBending().setup(dataclasses.replace(case, friction_static=-0.0, friction_decay=-0.0))
    assert canonical_json(s1) == canonical_json(s0)
    s2 = ThreePointBending().setup(dataclasses.replace(case, friction_static=0.3))
    assert content_hash(s2) != content_hash(s0)
    s3 = ThreePointBending().setup(dataclasses.replace(case, friction_static=0.3, friction_dynamic=0.3))
    assert content_hash(s3) != content_hash(s2)        # μd = μs도 명시하면 다른 설정(덱 칸 값은 같다)


def test_chit_recipe_hash_default_unchanged_and_new_fields_change_it():
    b = LC.bundle(LC.deck_configs()["compression_front_alu_cap"])
    r = b.recipe
    args = (r.rig, r.rig_fixed_sha256, r.package_geometry_hash)
    h0 = recipe_hash(*args, r.chit, r.ids)
    assert h0 == r.recipe_hash
    same = dataclasses.replace(r.chit, contacts=ContactOptions(friction=0.0, friction_dynamic=None, friction_decay=0.0))
    assert recipe_hash(*args, same, r.ids) == h0
    for co in (ContactOptions(friction=0.2), ContactOptions(friction_dynamic=0.1, friction_decay=0.01),
               ContactOptions(friction_decay=0.01)):
        assert recipe_hash(*args, dataclasses.replace(r.chit, contacts=co), r.ids) != h0


def test_method_condition_friction_falls_back_to_method():
    m = BendMethod("m", "bending.3point@1", "jig.3pt.std@1", (), "aligned_hexa_v1",
                   conditions=(BendMethodCondition("front", "front"),
                               BendMethodCondition("rear", "rear", friction_dynamic=0.1, friction_decay=0.02)),
                   friction_static=0.3)
    base = make_case("bending.3point@1")
    a = case_from_condition(m, "front", base)
    b = case_from_condition(m, "rear", base)
    assert (a.friction_static, a.friction_dynamic, a.friction_decay) == (0.3, None, 0.0)
    assert (b.friction_static, b.friction_dynamic, b.friction_decay) == (0.3, 0.1, 0.02)
    assert to_jsonable(m)["friction_static"] == 0.3                  # type: ignore[index]


# ---------------------------------------------------------------- (2) 덱 칸

SPEC = MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0, max_size_z_mm=0.1)
BLOCKS = PackageSpec("pkg_c", 14.0, 12.0, (   # 단계 16 시험의 3블록(4점 두 가압선 높이 같음): 블록 TIED 3개
    Layer("sub", 0.2, "die"),
    Layer("a_die", 0.1, "die", block=1), Layer("a_emc", 0.15, "emc", block=1),
    Layer("b_emc", 0.2, "emc", block=2),
    Layer("c_die", 0.1, "die", block=3), Layer("c_emc", 0.2, "emc", block=3)),
    blocks=(Block("base", 14.0, 12.0), Block("a", 3.0, 4.0, 0, -1.5, -3.0), Block("b", 3.0, 4.0, 0, 1.5, -3.0),
            Block("c", 6.0, 4.0, 0, 0.0, 3.0)))
FS_HDR = ["$#", "fs", "fd", "dc", "vc", "vdc", "penchk", "bt", "dt"]


def _fric_rows(text: str, kw_prefix: str) -> list[tuple[str, tuple[float, ...], str]]:
    """(키워드, fs·fd·dc·vc·vdc, 제목) — 접촉 카드마다. 제목 = 굽힘 '$# contact …' 줄, CHIT `_ID` 카드는 cid·제목 줄의
    제목 부분. fs 줄 = 'fs fd dc …' 머리 다음 줄."""
    lines = text.splitlines()
    out = []
    for i, ln in enumerate(lines):
        if ln.startswith(kw_prefix):
            h = next(j for j in range(i + 1, i + 8) if lines[j].split() == FS_HDR)
            row = lines[h + 1]
            title = lines[i + 2][10:] if ln.endswith("_ID") else lines[i + 1]
            out.append((ln, tuple(float(row[k * 10:(k + 1) * 10]) for k in range(5)), title))
    return out


def _bend_deck(tmp_path, test: str, pkg: PackageSpec, name: str, **friction) -> str:
    from ap_pkg_matfit.application.ports import SimulationCase
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.domain.refs import WorkspaceRef
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
    from tests.fixtures.lsdyna_cases import BASE, card_ctx

    plugin = ThreePointBending() if test == "bending.3point@1" else FourPointBending()
    case = dataclasses.replace(make_case(test), **friction)
    s = plugin.setup(case)
    geo = build_geometry(pkg, s)
    mesh = mesh_hexa(geo, SPEC)
    assert mesh.ok
    sc = SimulationCase("job.c1", case, s, geo, mesh, PlasticErosion().resolve(ParameterSet.of(BASE)), card_ctx())
    deck = LsDynaDeckBuilder(LocalProjectFiles(tmp_path), Mat024ErosionEncoder()).build(
        sc, s.output_request, WorkspaceRef(name))
    return (tmp_path / deck.includes[0].path).read_text(encoding="utf-8")


@pytest.mark.parametrize("test, n_jigs", [("bending.3point@1", 3), ("bending.4point@1", 4)])
def test_bend_deck_friction_on_every_automatic_contact_tied_zero(tmp_path, test, n_jigs):
    t0 = _bend_deck(tmp_path, test, BLOCKS, "d0")
    t1 = _bend_deck(tmp_path, test, BLOCKS, "d1", friction_static=0.3, friction_dynamic=0.2, friction_decay=0.05)
    t2 = _bend_deck(tmp_path, test, BLOCKS, "d2", friction_static=0.15)
    auto0 = _fric_rows(t0, "*CONTACT_AUTOMATIC")
    auto1 = _fric_rows(t1, "*CONTACT_AUTOMATIC")
    auto2 = _fric_rows(t2, "*CONTACT_AUTOMATIC")
    assert len(auto1) == n_jigs and all(v == (0.0,) * 5 for _k, v, _t in auto0)
    assert [v for _k, v, _t in auto1] == [(0.3, 0.2, 0.05, 0.0, 0.0)] * n_jigs
    assert [v for _k, v, _t in auto2] == [(0.15, 0.15, 0.0, 0.0, 0.0)] * n_jigs       # μd 비움 = μs
    for t in (t0, t1, t2):
        tied = _fric_rows(t, "*CONTACT_TIED")
        assert len(tied) == 3 and all(v == (0.0,) * 5 for _k, v, _t in tied)
    # 마찰 줄만 다르다(줄 수·나머지 줄 같음)
    diff = [(a, b) for a, b in zip(t0.splitlines(), t1.splitlines()) if a != b]
    assert len(t0.splitlines()) == len(t1.splitlines()) and len(diff) == n_jigs
    assert all(ln.startswith("       0.3       0.2      0.05") for _a, ln in diff)


def test_bend_deck_default_friction_bytes_unchanged(tmp_path):
    flat = PackageSpec("p", 14.0, 12.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    a = _bend_deck(tmp_path, "bending.3point@1", flat, "a")
    b = _bend_deck(tmp_path, "bending.3point@1", flat, "b", friction_static=0.0, friction_dynamic=None,
                   friction_decay=0.0)
    assert a == b


def _chit_text(b, contacts: ContactOptions) -> str:
    r = dataclasses.replace(b.recipe, chit=dataclasses.replace(b.recipe.chit, contacts=contacts))
    return chit_deck.model_text(r, b.mesh, mid_map(r.ids.mid))


def test_chit_deck_friction_on_four_contact_kinds_tied_zero():
    """후면 압축 + 비접합 3층 + PCB↔고정구 automatic: 팁↔대상·비접합 층·후면 홈·PCB↔고정구 = (μs, μd, DC)."""
    cfg = dict(LC.deck_configs()["compression_rear_unbonded3"], board="automatic")
    b = LC.bundle(cfg)
    base = _chit_text(b, ContactOptions(board="automatic"))
    text = _chit_text(b, ContactOptions(board="automatic", friction=0.3, friction_dynamic=0.2, friction_decay=0.05))
    auto = _fric_rows(text, "*CONTACT_AUTOMATIC")
    titles = [t for _k, _v, t in auto]
    assert titles == ["matfit_pcb_fixture", "matfit_tip_target", "matfit_layer_die_daf", "matfit_package_groove"]
    assert all(v == (0.3, 0.2, 0.05, 0.0, 0.0) for _k, v, _t in auto)
    tied = _fric_rows(text, "*CONTACT_TIED")
    assert [t for _k, _v, t in tied] == ["matfit_fixture_mount", "matfit_package_pcb"]
    assert all(v == (0.0,) * 5 for _k, v, _t in tied)
    assert all(v == (0.0,) * 5 for _k, v, _t in _fric_rows(base, "*CONTACT_"))
    # μd 비움 = μs, 기본값(μd None·DC 0)은 예전 덱 바이트 그대로
    only = _chit_text(b, ContactOptions(board="automatic", friction=0.1))
    assert all(v[:3] == (0.1, 0.1, 0.0) for _k, v, _t in _fric_rows(only, "*CONTACT_AUTOMATIC"))
    assert chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid)) == \
        _chit_text(b, ContactOptions(board="automatic", friction=0.0, friction_dynamic=None, friction_decay=0.0))


def test_chit_deck_board_tied_keeps_pcb_fixture_frictionless():
    b = LC.bundle(LC.deck_configs()["compression_front_alu_cap"])
    text = _chit_text(b, ContactOptions(friction=0.3, friction_dynamic=0.2, friction_decay=0.05))
    by_title = {t: (k, v) for k, v, t in _fric_rows(text, "*CONTACT_")}
    assert by_title["matfit_pcb_fixture"] == ("*CONTACT_TIED_SURFACE_TO_SURFACE_ID", (0.0,) * 5)
    assert by_title["matfit_tip_target"][1][:3] == (0.3, 0.2, 0.05)


def test_chit_block_tied_stays_frictionless():
    b = standin_bundle(deep(), "compression", "rear",
                       contacts=ContactOptions(friction=0.3, friction_dynamic=0.2, friction_decay=0.05))
    text = chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid))
    rows = _fric_rows(text, "*CONTACT_")
    blocks = [v for _k, v, t in rows if t.startswith("matfit_block_")]
    assert blocks and all(v == (0.0,) * 5 for v in blocks)
    autos = [v for k, v, _t in rows if k.startswith("*CONTACT_AUTOMATIC")]
    assert autos and all(v[:3] == (0.3, 0.2, 0.05) for v in autos)


def test_validate_chit_friction_errors_and_warnings():
    b = LC.bundle(LC.deck_configs()["compression_front_alu_cap"])
    spec, pkg = b.recipe.chit, b.recipe.package
    assert validate_chit(spec, pkg) == ()

    def check(**co):
        return validate_chit(dataclasses.replace(spec, contacts=ContactOptions(**co)), pkg)

    for co in ({"friction": -0.1}, {"friction": 1.2}, {"friction": NAN}, {"friction_dynamic": 2.0},
               {"friction_decay": -1.0}):
        bad = [i for i in check(**co) if i.severity == "error"]
        assert [i.path for i in bad] == [FRICTION_PATH], co
    w = check(friction=0.3, friction_dynamic=0.2)
    assert [(i.path, i.severity) for i in w] == [(FRICTION_PATH, "warning")] and DC0 in w[0].message
    # 경고만으로는 조립을 막지 않는다
    s2 = dataclasses.replace(spec, contacts=ContactOptions(friction=0.3, friction_dynamic=0.2))
    build_assembly(b.recipe.rig, b.recipe.rig_parts, s2, pkg)


def test_normalize_mu_d_equal_mu_s_to_empty():
    """저장 경로 정규화: μd = μs → None(덱 칸은 같다), 다르면·비움·NaN은 그대로."""
    from ap_pkg_matfit.domain.chit_geometry import normalized_friction
    from ap_pkg_matfit.domain.friction import normalize_friction

    assert normalize_friction(0.2, 0.2, 0.01) == (0.2, None, 0.01)
    assert normalize_friction(0.0, 0.0, 0.0) == (0.0, None, 0.0)
    assert normalize_friction(0.2, 0.15, 0.0) == (0.2, 0.15, 0.0)
    assert normalize_friction(0.2, None, 0.0) == (0.2, None, 0.0)
    nan = normalize_friction(NAN, NAN, 0.0)
    assert nan[1] is not None                                   # NaN ≠ NaN: 그대로 두고 검사가 거절한다
    assert friction_fields(0.2, 0.2, 0.01) == friction_fields(*normalize_friction(0.2, 0.2, 0.01))
    spec = LC.bundle(LC.deck_configs()["compression_front_alu_cap"]).recipe.chit
    same = dataclasses.replace(spec, contacts=ContactOptions(friction=0.3, friction_dynamic=0.3))
    assert normalized_friction(same).contacts == ContactOptions(friction=0.3)
    other = dataclasses.replace(spec, contacts=ContactOptions(friction=0.3, friction_dynamic=0.2))
    assert normalized_friction(other) is other

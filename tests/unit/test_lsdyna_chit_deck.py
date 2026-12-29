"""단계 8 Q4: CHIT LS-DYNA 덱(rig_fixed.k + model.k + case.k + material.k).

대역 rig(`resources/rigs/chit_standin/rig.k`) + Q2 메쉬(성긴 크기)로 만든 `RigRecipe`를 스냅샷 폴더에 두고
`LsDynaDeckBuilder`로 덱을 만든다. golden: `tests/fixtures/lsdyna/chit_small_model.k`, `chit_small_case.k`
(재생성: `REGEN_CHIT_GOLDEN=1`).
"""
from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path

import numpy as np
import pytest

import ap_pkg_matfit
from ap_pkg_matfit.application.ports import CardContext, SimulationCase
from ap_pkg_matfit.application.rig_service import default_interface
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.chit_geometry import build_assembly, chit_geometry, default_spec
from ap_pkg_matfit.domain.chit_mesh import part_volume, mesh_chit
from ap_pkg_matfit.domain.chit_spec import (
    ChitMeshSpec, ContactOptions, ElasticSpec, IdPlan, RigRecipe, package_geometry_hash, recipe_hash,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, suggest_roles
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO, read_rig
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import parse_nodout, parse_rcforc
from ap_pkg_matfit.infrastructure.solvers.lsdyna.provider import LsDynaProvider
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.test_types.chit_impact import ChitImpact

STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"
FIX = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna"
GOLDEN_MODEL = FIX / "chit_small_model.k"
GOLDEN_CASE = FIX / "chit_small_case.k"
COARSE = ChitMeshSpec(fixture_size_mm=10.0, pcb_size_mm=5.0, pcb_min_layers=2, pkg_size_mm=1.0,
                      pkg_max_size_n_mm=0.15, min_elements_per_layer=1, tip_quadrant_divisions=2,
                      tip_radial_divisions=1, tip_axial_size_mm=20.0)
BASE = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
        "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4}


def _pkg(bonded_emc: bool = True) -> PackageSpec:
    return PackageSpec("pkg_pop", 6.0, 6.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc", bonded_emc)))


def _mid_map(mid: int) -> tuple[tuple[str, int], ...]:
    return tuple((k, mid + j) for j, k in enumerate(sorted({"die", "emc"})))


@dataclasses.dataclass
class Bundle:
    recipe: RigRecipe
    mesh: object
    rig_fixed: bytes
    rig_model: object       # 원본 rig RigModel


# 센서 단면 전환(이슈 #24) 이전 레시피의 하중 채널: 기존 프로젝트 덱이 바이트 그대로인지 golden으로 지킨다.
LEGACY_FORCE = ForceChannelSpec("rig", 109, "x", 1.0)


def _recipe(load_type="compression", side="rear", tip=ImpactorSpec("aluminum"), bonded_emc=True,
            board="tied", has_mesh=True, axis_force=LEGACY_FORCE, groove_offset=0.0) -> Bundle:
    """axis_force None → 현재 기본 인터페이스(센서 단면)."""
    data = STANDIN.read_bytes()
    src = read_rig(data, "rig.k").model
    roles = suggest_roles(src.parts)
    cfg = RigConfig("chit_standin", src.sha256, roles, default_interface(src, roles))
    if axis_force is not None:
        cfg = dataclasses.replace(cfg, interface=dataclasses.replace(cfg.interface, force=axis_force))
    fixed_bytes, _rep = LsDynaRigIO().write_fixed(data, {}, cfg)
    role = dict(roles)
    fixed = tuple(p for p in src.parts if role[p.pid] == "fixed")
    spec = default_spec(src.parts, cfg, load_type, side, src.materials)
    spec = dataclasses.replace(spec, mesh=COARSE, contacts=ContactOptions(board=board),
                               tip=dataclasses.replace(spec.tip, material=tip),
                               plate=dataclasses.replace(spec.plate, groove_offset_mm=groove_offset))
    pkg = _pkg(bonded_emc)
    asm = build_assembly(cfg, fixed, spec, pkg)
    mesh, ids = mesh_chit(asm, spec.mesh, IdPlan(), src.id_use, fixed, package=pkg)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    fsha = sha256_bytes(fixed_bytes)
    pgh = package_geometry_hash(pkg)
    rh = recipe_hash(cfg, fsha, pgh, spec, ids)
    recipe = RigRecipe("chit_rear_comp", rh, cfg, fsha, has_mesh, src.standin, fixed, src.id_use, pkg, pgh,
                       spec, ids, mesh.fingerprint(), mesh.checks, "")
    text = chit_deck.model_text(recipe, mesh, _mid_map(ids.mid))
    recipe = dataclasses.replace(recipe, model_sha256=sha256_bytes(text.encode("utf-8")))
    return Bundle(recipe, mesh, fixed_bytes, src)


@pytest.fixture(scope="module")
def rb() -> Bundle:
    return _recipe()


def _snapshot(root: Path, b: Bundle) -> LocalProjectFiles:
    files = LocalProjectFiles(root)
    d = chit_deck.recipe_dir(b.recipe.recipe_id, b.recipe.recipe_hash)
    files.write_bytes_atomic(f"{d}/rig_fixed.k", b.rig_fixed, kind="lsdyna_rig")
    files.write_json_atomic(f"{d}/recipe.json", b.recipe, kind="rig_recipe")
    return files


def _case(b: Bundle, v=2500.0, m=5.6e-6, end=2.6e-4, case_id="chit_25", params=None) -> SimulationCase:
    r = b.recipe
    spec = CaseSpec(case_id, "s1", "impact.chit@1", "jig.chit@1", r.chit.side, None, "fit",
                    (("end_time", end), ("mass", m), ("velocity", v)),
                    test_recipe_id=r.recipe_id, test_recipe_hash=r.recipe_hash)
    setup = ChitImpact().setup(spec)
    geo = chit_geometry(r, setup)
    state = PlasticErosion().resolve(ParameterSet.of(params or BASE))
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, _mid_map(r.ids.mid), (r.ids.mid, r.ids.mid + 99))
    return SimulationCase(f"job.{case_id}", spec, setup, geo, b.mesh, state, ctx)


def _build(files: LocalProjectFiles, case: SimulationCase, target: str):
    return LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request,
                                                                  WorkspaceRef(target))


def _kw_lines(text: str, kw: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index(kw) + 1
    out = []
    while not lines[i].startswith("*"):
        if not lines[i].startswith("$"):
            out.append(lines[i])
        i += 1
    return out


def _keywords(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith("*")]


# ---------------------------------------------------------------- 덱 구조

def test_main_include_order_and_files(tmp_path, rb):
    files = _snapshot(tmp_path, rb)
    deck = _build(files, _case(rb), "d")
    main = (tmp_path / deck.main.path).read_text(encoding="utf-8")
    assert main == "*KEYWORD\n*INCLUDE\nrig_fixed.k\n*INCLUDE\nmodel.k\n*INCLUDE\ncase.k\n*INCLUDE\nmaterial.k\n*END\n"
    assert [Path(r.path).name for r in deck.includes] == ["rig_fixed.k", "model.k", "case.k", "material.k"]
    assert (tmp_path / "d" / "rig_fixed.k").read_bytes() == rb.rig_fixed
    meta = files.read_json("d/deck_meta.json")
    assert meta["recipe_id"] == rb.recipe.recipe_id and meta["recipe_hash"] == rb.recipe.recipe_hash
    assert meta["rig_fixed_sha256"] == rb.recipe.rig_fixed_sha256


def test_all_lines_fit_80_columns(tmp_path, rb):
    files = _snapshot(tmp_path, rb)
    deck = _build(files, _case(rb), "d")
    for ref in (deck.main, *deck.includes[1:]):
        for ln in (tmp_path / ref.path).read_text(encoding="utf-8").splitlines():
            assert len(ln) <= 80 and "\t" not in ln, (ref.path, ln)


@pytest.mark.parametrize("load_type,side,group,parts", [
    ("compression", "rear", "plate", ("bending_jig",)),
    ("bending", "front", "supports", ("jig_support_l", "jig_support_r"))])
def test_fixture_material_is_written(load_type, side, group, parts):
    """받침(받침판·지지 L/R)의 E·ν·ρ가 그 파트의 *MAT_ELASTIC 카드에만 들어간다."""
    b = _recipe(load_type, side)
    spec = b.recipe.chit
    new = dataclasses.replace(getattr(spec, group), material=ElasticSpec(2.0e5, 0.3, 7.85e-9))
    recipe = dataclasses.replace(b.recipe, chit=dataclasses.replace(spec, **{group: new}))
    before, after = (chit_deck.model_text(r, b.mesh, _mid_map(r.ids.mid)).splitlines() for r in (b.recipe, recipe))
    changed = [i for i, (x, y) in enumerate(zip(before, after)) if x != y]
    assert len(before) == len(after) and [after[i - 2] for i in changed] == [f"matfit_{n}" for n in parts]
    for i in changed:
        assert [float(after[i][k:k + 10]) for k in (10, 20, 30)] == [7.85e-9, 2.0e5, 0.3]


def test_model_keywords(rb):
    text = chit_deck.model_text(rb.recipe, rb.mesh, _mid_map(rb.recipe.ids.mid))
    kws = _keywords(text)
    assert kws[0] == "*KEYWORD" and kws[-1] == "*END"
    for kw in ("*NODE", "*ELEMENT_SOLID", "*SECTION_SOLID", "*PART", "*MAT_ELASTIC_TITLE", "*SET_PART_LIST",
               "*SET_SEGMENT", "*DATABASE_HISTORY_NODE", "*CONTACT_TIED_SURFACE_TO_SURFACE_ID",
               "*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID", "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID"):
        assert kw in kws, kw
    for kw in ("*CONTROL_TERMINATION", "*DATABASE_RCFORC", "*INITIAL_VELOCITY_RIGID_BODY",
               "*INITIAL_VELOCITY_GENERATION", "*MAT_RIGID", "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE"):
        assert kw not in kws, kw
    ids = rb.recipe.ids
    cids = [int(m.group(1)) for m in re.finditer(r"^\s*(\d+)matfit_", text, re.M)]
    assert cids == [ids.contact + k for k in range(5)]          # 고정 4 + 후면 압축 홈 접촉
    # 장착 파트 세트는 rig mount PID, 대상 세트 = 층 + PCB
    sets = {}
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if ln == "*SET_PART_LIST":
            sid = int(lines[i + 3][:10])
            sets[sid] = [int(lines[i + 5][k:k + 10]) for k in range(0, len(lines[i + 5]), 10)]
    pid = {p.name: p.part_id for p in rb.mesh.parts}
    assert sets[ids.set + 103] == [10011]
    assert sets[ids.set + 102] == [pid["die"], pid["emc"], pid["pcb"]]
    assert sets[ids.set + 100] == [pid["bending_jig"]]
    assert sets[ids.set + 104] == [pid["die"], pid["emc"]]       # 홈 접촉: 패키지 층 ↔ 받침판
    row = _contact_row(text, "matfit_package_groove")
    assert [int(row[k:k + 10]) for k in range(0, 40, 10)] == [ids.set + 104, ids.set + 100, 2, 2]


def test_groove_offset_only_lowers_the_groove_floor(rb):
    """음각 오프셋: 받침판 절점만 달라지고 접촉은 그대로다(패키지 ↔ 받침판은 붙이지 않는 자동 접촉이라 틈이 닫힌 뒤에 받친다)."""
    deep = _recipe(groove_offset=0.05)
    old, new = (chit_deck.model_text(b.recipe, b.mesh, _mid_map(b.recipe.ids.mid)).splitlines() for b in (rb, deep))
    assert len(old) == len(new)
    plate = next(p.part_id for p in deep.mesh.parts if p.name == "bending_jig")
    ids = set(np.unique(deep.mesh.elements[deep.mesh.element_part_ids == plate]).tolist())
    moved = [int(b[:8]) for a, b in zip(old, new) if a != b]
    assert moved and set(moved) <= ids
    i = next(k for k, ln in enumerate(new) if ln.endswith("matfit_package_groove"))
    assert new[i - 2] == "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID"


def _contact_row(text: str, title: str) -> str:
    lines = text.splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.endswith(title))
    return lines[i + 2]


@pytest.mark.parametrize("load_type,side", [("compression", "front"), ("compression", "rear"),
                                            ("bending", "front"), ("bending", "rear")])
def test_pcb_fixture_contact_uses_pcb_bottom_segments(load_type, side):
    """이슈 #15: PCB↔고정구 접촉은 PCB 바닥면 segment set(sstyp 0) ↔ 고정구 part set(mstyp 2)."""
    b = _recipe(load_type=load_type, side=side)
    seg = {s.name: s for s in b.mesh.segment_sets}["pcb_bottom"]
    pcb = next(p for p in b.mesh.parts if p.role == "board")
    fixtures = [p.part_id for p in b.mesh.parts if p.role == "fixture"]
    idx = {int(n): k for k, n in enumerate(b.mesh.node_ids)}
    pts = b.mesh.nodes[[idx[int(n)] for n in np.asarray(seg.segments).ravel()]]
    pcb_nodes = b.mesh.nodes[[idx[int(n)] for n in np.unique(b.mesh.elements[b.mesh.element_part_ids == pcb.part_id])]]
    fx_nodes = b.mesh.nodes[[idx[int(n)] for n in np.unique(b.mesh.elements[np.isin(b.mesh.element_part_ids, fixtures)])]]
    ax = int(np.argmax(np.ptp(pcb_nodes, axis=0) == np.ptp(pcb_nodes, axis=0).min()))   # PCB 두께 축
    assert np.ptp(pts[:, ax]) == pytest.approx(0.0, abs=1e-9)
    plane = pts[0, ax]
    assert plane in (pcb_nodes[:, ax].min(), pcb_nodes[:, ax].max())
    assert np.isclose(fx_nodes[:, ax], plane).any()            # 고정구 윗면과 같은 평면
    text = chit_deck.model_text(b.recipe, b.mesh, _mid_map(b.recipe.ids.mid))
    row = _contact_row(text, "matfit_pcb_fixture")
    assert int(row[:10]) == seg.set_id and int(row[20:30]) == 0 and int(row[30:40]) == 2


def test_legacy_recipe_without_pcb_bottom_keeps_part_set():
    b = _recipe()
    mesh = dataclasses.replace(b.mesh, segment_sets=tuple(s for s in b.mesh.segment_sets if s.name != "pcb_bottom"))
    text = chit_deck.model_text(b.recipe, mesh, _mid_map(b.recipe.ids.mid))
    row = _contact_row(text, "matfit_pcb_fixture")
    assert int(row[:10]) == b.recipe.ids.set + 101 and int(row[20:30]) == 2 and "$# pcb_bottom" not in text


def test_unbonded_layer_and_automatic_board_contacts():
    b = _recipe(bonded_emc=False, board="automatic")
    text = chit_deck.model_text(b.recipe, b.mesh, _mid_map(b.recipe.ids.mid))
    ids = b.recipe.ids
    cids = [int(m.group(1)) for m in re.finditer(r"^\s*(\d+)matfit_", text, re.M)]
    assert cids == [ids.contact + k for k in range(6)]
    assert text.count("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID") == 4
    assert text.count("*CONTACT_TIED_SURFACE_TO_SURFACE_ID") == 1


def test_generated_ids_do_not_overlap_rig(tmp_path, rb):
    files = _snapshot(tmp_path, rb)
    deck = _build(files, _case(rb), "d")
    rig = read_rig(rb.rig_fixed, "rig_fixed.k")
    gen_nodes = set(rb.mesh.node_ids.tolist())
    gen_elems = set(rb.mesh.element_ids.tolist())
    assert not gen_nodes & set(rig.mesh.node_ids.tolist())
    assert not gen_elems & set(rig.mesh.element_ids.tolist())
    use = {u.kind: u for u in rb.rig_model.id_use}
    model = (tmp_path / deck.includes[1].path).read_text(encoding="utf-8")
    part_ids = [int(_kw_lines(model, "*PART")[k][:10]) for k in range(1, len(rb.mesh.parts) * 2, 2)]
    assert not set(part_ids) & set(use["part"].ids)
    lines = model.splitlines()
    mids = {int(lines[i + 1][:10]) for i, ln in enumerate(lines) if ln.startswith("$#     mid")}
    assert mids and not mids & set(use["mid"].ids)
    assert not {rb.recipe.ids.contact + k for k in range(4)} & set(use["contact"].ids)
    # 생성 ID 자릿수: 절점·요소·파트 i8
    for arr in (rb.mesh.node_ids, rb.mesh.element_ids, rb.mesh.element_part_ids):
        assert len(str(int(arr.max()))) <= 8


def test_model_shared_case_differs(tmp_path, rb):
    """두 케이스(v0·질량)·두 후보: model.k 바이트 동일, case.k만 다르다. 잡 폴더면 공유 경로 하나."""
    files = _snapshot(tmp_path, rb)
    p2 = dict(BASE, **{"emc.static_e": 3.0e4})
    cases = [("runs/r1/jobs/s1.c0001.chit_25/attempt-0001", _case(rb)),
             ("runs/r1/jobs/s1.c0002.chit_32/attempt-0001", _case(rb, v=3200.0, m=7.0e-6, case_id="chit_32",
                                                                   params=p2))]
    decks = [_build(files, c, t) for t, c in cases]
    models = {d.includes[1].path for d in decks}
    rigs = {d.includes[0].path for d in decks}
    assert len(models) == 1 and len(rigs) == 1
    assert next(iter(rigs)).startswith("runs/r1/models/rig-")
    assert next(iter(models)).startswith("runs/r1/models/m-")
    assert decks[0].includes[2].sha256 != decks[1].includes[2].sha256
    assert decks[0].includes[3].sha256 != decks[1].includes[3].sha256
    main = (tmp_path / decks[0].main.path).read_text(encoding="utf-8").splitlines()
    assert main[2].startswith("../../../models/rig-") and main[4].startswith("../../../models/m-")
    # 같은 rig 사본이 다르면 HASH_MISMATCH
    (tmp_path / next(iter(rigs))).write_bytes(b"*KEYWORD\n*END\n")
    with pytest.raises(MatfitError) as e:
        _build(files, _case(rb), "runs/r1/jobs/s1.c0003.chit_25/attempt-0001")
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_case_text_velocity_mass_and_material(rb):
    c = _case(rb, v=2500.0, m=5.6e-6)
    text = chit_deck.case_text(c, rb.recipe, c.setup.output_request)
    kws = _keywords(text)
    assert kws == ["*KEYWORD", "*CONTROL_TERMINATION", "*DATABASE_RCFORC", "*DATABASE_NODOUT",
                   "*DATABASE_GLSTAT", "*MAT_ELASTIC", "*INITIAL_VELOCITY_GENERATION", "*END"]
    row = _kw_lines(text, "*MAT_ELASTIC")[0]
    mid, ro = row[:10], row[10:20]
    tip = next(p for p in rb.mesh.parts if p.role == "impactor")
    assert int(mid) == rb.recipe.ids.mid + 100 + 2          # 받침판, PCB 다음 팁
    assert float(ro) * part_volume(rb.mesh, tip.part_id) == pytest.approx(5.6e-6, rel=1e-4)
    vel = _kw_lines(text, "*INITIAL_VELOCITY_GENERATION")[0]
    assert int(vel[:10]) == tip.part_id and int(vel[10:20]) == 2
    assert float(vel[30:40]) == -2500.0 and float(vel[40:50]) == 0.0 and float(vel[50:60]) == 0.0
    assert float(_kw_lines(text, "*CONTROL_TERMINATION")[0][:10]) == 2.6e-4


def test_case_material_line_fixed_width_10(rb):
    """이슈 #15·#43: 쉼표 형식이라도 숫자는 10자 칸을 넘으면 Error 10459. 팁 재료 카드는 10자 고정폭으로 쓴다."""
    for v, m in ((2500.0, 5.6e-6), (1234.5678, 3.048872014576385e-6), (1.0, 1.0 / 3.0 * 1e-5)):
        c = _case(rb, v=v, m=m)
        text = chit_deck.case_text(c, rb.recipe, c.setup.output_request)
        row = _kw_lines(text, "*MAT_ELASTIC")[0]
        assert "," not in row and len(row) == 70, row
        items = [row[i:i + 10] for i in range(0, 70, 10)]
        assert all(it.strip() and " " not in it.strip() for it in items), row
        tip = next(p for p in rb.mesh.parts if p.role == "impactor")
        assert float(items[1]) * part_volume(rb.mesh, tip.part_id) == pytest.approx(m, rel=1e-4)


def test_rigid_tip_material_line_fixed_width_10():
    rig = _recipe(tip=ImpactorSpec("rigid"))
    c = _case(rig, m=5.6e-6)
    text = chit_deck.case_text(c, rig.recipe, c.setup.output_request)
    row = _kw_lines(text, "*MAT_RIGID")[0]
    assert "," not in row and len(row) == 70, row
    tip = next(p for p in rig.mesh.parts if p.role == "impactor")
    assert float(row[10:20]) * part_volume(rig.mesh, tip.part_id) == pytest.approx(5.6e-6, rel=1e-4)


def test_rigid_and_urethane_tip():
    rig = _recipe(tip=ImpactorSpec("rigid"))
    c = _case(rig)
    text = chit_deck.case_text(c, rig.recipe, c.setup.output_request)
    assert "*MAT_RIGID" in text and "*INITIAL_VELOCITY_RIGID_BODY" in text and "*HOURGLASS" not in text
    assert _kw_lines(text, "*MAT_RIGID")[1] == "       1.0       5.0       7.0"     # −x: y·z 이동 구속
    ure = _recipe(tip=ImpactorSpec("urethane"))
    c = _case(ure)
    text = chit_deck.case_text(c, ure.recipe, c.setup.output_request)
    assert "*HOURGLASS" in text and "*MAT_ELASTIC" in text
    model = chit_deck.model_text(ure.recipe, ure.mesh, _mid_map(ure.recipe.ids.mid))
    tip_row = _kw_lines(model, "*PART")[-1]
    assert int(tip_row[40:50]) == int(_kw_lines(text, "*HOURGLASS")[0][:10])


def test_material_mids_start_at_mid_base(tmp_path, rb):
    files = _snapshot(tmp_path, rb)
    deck = _build(files, _case(rb), "d")
    mat = (tmp_path / deck.includes[3].path).read_text(encoding="utf-8")
    lines = mat.splitlines()
    mids = sorted({int(next(x for x in lines[i + 2:] if not x.startswith("$"))[:10])
                   for i, ln in enumerate(lines) if ln.startswith("*MAT_") and ln.endswith("_TITLE")})
    assert mids == [rb.recipe.ids.mid, rb.recipe.ids.mid + 1]
    model = (tmp_path / deck.includes[1].path).read_text(encoding="utf-8")
    part_rows = _kw_lines(model, "*PART")
    layer_mids = {int(part_rows[2 * k + 1][20:30]) for k, p in enumerate(rb.mesh.parts) if p.role == "layer"}
    assert layer_mids == set(mids)


def test_output_mapping(rb):
    m = chit_deck.output_mapping(_case(rb), rb.recipe)
    force, disp = m.channels
    assert (force.channel, force.source, force.entity_id, force.component) == ("contact_force", "rcforc", 109, "x")
    tip_node = int(next(s for s in rb.mesh.node_sets if s.name == "tip_history").node_ids[0])
    assert (disp.source, disp.entity_id, disp.component, disp.sign) == ("nodout", tip_node, "x", -1.0)
    assert [c[0] for c in m.curves] == ["force_time", "force_displacement"]
    from ap_pkg_matfit.domain.rig import ForceChannelSpec
    tipf = _recipe(axis_force=ForceChannelSpec("tip", 0, "x", -1.0))
    f2 = chit_deck.output_mapping(_case(tipf), tipf.recipe).channels[0]
    assert f2.entity_id == tipf.recipe.ids.contact + 3 and f2.sign == -1.0


def test_model_tamper_hash_mismatch(tmp_path, rb):
    bad = dataclasses.replace(rb, recipe=dataclasses.replace(rb.recipe, model_sha256="0" * 64))
    files = _snapshot(tmp_path, bad)
    with pytest.raises(MatfitError) as e:
        _build(files, _case(bad), "d")
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_rig_fixed_tamper_hash_mismatch(tmp_path, rb):
    bad = dataclasses.replace(rb, rig_fixed=rb.rig_fixed + b"$ x\n")
    files = _snapshot(tmp_path, bad)
    with pytest.raises(MatfitError) as e:
        _build(files, _case(bad), "d")
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_rig_without_mesh_invalid(tmp_path, rb):
    nomesh = dataclasses.replace(rb, recipe=dataclasses.replace(rb.recipe, rig_has_mesh=False))
    files = _snapshot(tmp_path, nomesh)
    with pytest.raises(MatfitError) as e:
        _build(files, _case(nomesh), "d")
    assert e.value.code == ErrorCode.INVALID_INPUT and "메쉬 없음" in e.value.message


def test_missing_recipe_not_found(tmp_path, rb):
    with pytest.raises(MatfitError) as e:
        _build(LocalProjectFiles(tmp_path), _case(rb), "d")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_write_model_via_rig_io(rb):
    out = LsDynaRigIO().write_model(rb.recipe, rb.mesh, _mid_map(rb.recipe.ids.mid))
    assert sha256_bytes(out) == rb.recipe.model_sha256


def test_model_text_deterministic(rb):
    a = chit_deck.model_text(rb.recipe, rb.mesh, _mid_map(rb.recipe.ids.mid))
    assert a == chit_deck.model_text(rb.recipe, rb.mesh, _mid_map(rb.recipe.ids.mid))


def test_provider_lists_chit():
    assert "impact.chit@1" in LsDynaProvider(None, None).capabilities().tests  # type: ignore[arg-type]


def test_output_reads_x_component():
    rc = ("  master   9001 time  1.00000E-06 x  1.50000E+01 y  2.0E+00 z  3.0E+00\n"
          "  master   9001 time  2.00000E-06 x  2.50000E+01 y  2.0E+00 z  3.0E+00\n")
    arr = parse_rcforc(rc)[("master", 9001)]
    assert arr[:, 1].tolist() == [15.0, 25.0]
    nd = (" n o d a l   p r i n t   o u t   for time step       1   ( at time 1.0000000E-06 )\n"
          " 90000001 -1.0000E-03  2.0000E-04  0.0000E+00\n")
    assert parse_nodout(nd)[90000001][0, 1] == -1.0e-3


# ---------------------------------------------------------------- golden

def test_golden_model_and_case(rb):
    model = chit_deck.model_text(rb.recipe, rb.mesh, _mid_map(rb.recipe.ids.mid))
    c = _case(rb)
    case = chit_deck.case_text(c, rb.recipe, c.setup.output_request)
    if os.environ.get("REGEN_CHIT_GOLDEN"):
        GOLDEN_MODEL.write_bytes(model.encode("utf-8"))
        GOLDEN_CASE.write_bytes(case.encode("utf-8"))
    assert model.encode("utf-8") == GOLDEN_MODEL.read_bytes()
    assert case.encode("utf-8") == GOLDEN_CASE.read_bytes()
    assert np.isfinite(rb.mesh.nodes).all()

"""단계 8 Q0: 공용 DTO·순수 함수(frame·좌표 변환·역할 추천·해시·종료 시간)."""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.ports import RigFixedReport, RigKeywordIO, RigReadResult
from ap_pkg_matfit.application.project_service import PROJECT_SCHEMA, ProjectManifest
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.chit_spec import (
    ChitSpec, ElasticSpec, IdPlan, PcbSpec, PlacementSpec, PlateSpec, RigRecipe, TipSpec,
    package_geometry_hash, recipe_hash,
)
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import Geometry, Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import CheckResult, PartInfo
from ap_pkg_matfit.domain.rig import (
    IMPACT_AXES, Bbox, IdUse, RigConfig, RigInterface, RigMesh, RigPart, frame, mount_face,
    suggest_roles, to_canonical, to_global,
)
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec, Specimen
from ap_pkg_matfit.domain.tests import auto_end_time_s

# 요약본(docs/reference/chit_rig_skeleton.k) 머리 표의 10파트: (pid, name, secid, mid, x, y, z)
_SKELETON = (
    (22, "PCB_BLR", 8096, 4, (-3.01, -2.21), (15.00, 65.00), (3.39, 63.39)),
    (10007, "STAGE", 1, 3, (-57.51, -22.51), (5.00, 75.00), (-38.00, 66.00)),
    (10011, "POP_BODY", 2, 5, (-22.51, -10.01), (0.23, 79.78), (-1.38, 78.17)),
    (6534840, "SENSOR", 2, 2, (-42.37, -34.51), (32.75, 47.24), (33.02, 47.51)),
    (6534842, "SUPPORT", 1, 1, (-142.37, -42.37), (4.99, 74.99), (-59.73, 55.27)),
    (6534843, "JIG_SUPPORT_L", 2, 5, (-10.01, -5.01), (15.00, 25.00), (8.39, 68.39)),
    (6534844, "JIG_SUPPORT_R", 2, 5, (-10.01, -5.01), (55.00, 65.00), (8.39, 68.39)),
    (6534845, "SENSOR_STEEL", 2, 6534843, (-42.37, -34.51), (37.02, 42.98), (37.33, 43.20)),
    (6534847, "BENDING_JIG", 1, 5, (-10.01, -3.01), (15.00, 65.00), (13.39, 63.40)),
    (6534850, "Tip_200R", 8098, 6534839, (-2.12, 58.12), (30.00, 50.00), (28.41, 48.39)),
)


def _parts() -> tuple[RigPart, ...]:
    return tuple(
        RigPart(pid, name, secid, mid, 0, 0, (), Bbox((x[0], y[0], z[0]), (x[1], y[1], z[1])), "header")
        for pid, name, secid, mid, x, y, z in _SKELETON)


def _pkg(**layer_kw) -> PackageSpec:
    return PackageSpec("pkg_a", 14.0, 14.0, (Layer("die", 0.2, "die", **layer_kw), Layer("emc", 0.3, "emc")))


def _chit() -> ChitSpec:
    al = ElasticSpec(7.0e4, 0.33, 2.7e-9)
    return ChitSpec(
        load_type="compression", side="rear", supports=None,
        plate=PlateSpec(7.0, 50.0, 50.0, al), pcb=PcbSpec(0.8, 50.0, 60.0, ElasticSpec(2.5e4, 0.3, 1.9e-9)),
        placement=PlacementSpec(), tip=TipSpec(20.0, 60.25, 100.0, ImpactorSpec("aluminum")),
    )


def _config(roles=None) -> RigConfig:
    return RigConfig("chit_standin", "a" * 64, roles or suggest_roles(_parts()), RigInterface(mount_pid=10011))


# ---------------------------------------------------------------- 옛 JSON 호환

def test_old_project_json_decodes_with_defaults():
    case = CaseSpec("c1", "spec_a", "impact.compact@1", "jig.compact@1", "front", None, "fit",
                    (("velocity", 2500.0),))
    m = ProjectManifest(PROJECT_SCHEMA, "p1", "Demo", U.REQUIRED_UNIT_SYSTEM, (_pkg(),), (Specimen("spec_a", "pkg_a"),),
                        (case,), ParameterSet.of({"emc.e": 1.0e4}), (), "mock_test")
    data = to_jsonable(m)
    for c in data["cases"]:
        del c["test_recipe_id"]
        del c["test_recipe_hash"]
    got = decode(ProjectManifest, data)
    assert got.cases[0].test_recipe_id is None and got.cases[0].test_recipe_hash is None
    assert got == m


def test_new_field_defaults():
    pi = PartInfo(1, "tip", "impactor", None, None)
    assert pi.role == "impactor"
    assert "chit" in {f.name for f in dataclasses.fields(Geometry)}
    assert next(f for f in dataclasses.fields(Geometry) if f.name == "chit").default is None


def test_rig_recipe_roundtrip_decode():
    chit = _chit()
    pkg = _pkg()
    ids = IdPlan(90_000_001, 90_000_001, 9_000_001, 9_000_001, 9_000_001, 9_000_001, 9_001)
    cfg = _config()
    rec = RigRecipe("chit_rear_comp", "h" * 64, cfg, "b" * 64, False, True,
                    tuple(p for p in _parts() if dict(cfg.roles)[p.pid] == "fixed"),
                    (IdUse("node", 1, 10, 10), IdUse("part", 22, 6534850, 2, (22, 6534850))),
                    pkg, package_geometry_hash(pkg), chit, ids, "f" * 64,
                    (CheckResult("tip_gap", True, 0.0, "<= 1e-4", ""),), "m" * 64)
    assert decode(RigRecipe, to_jsonable(rec)) == rec


# ---------------------------------------------------------------- 정준 프레임

@pytest.mark.parametrize("axis", IMPACT_AXES)
def test_frame_is_proper_rotation(axis):
    r = np.array(frame(axis))
    assert np.linalg.det(r) == pytest.approx(1.0, abs=1e-15)
    np.testing.assert_allclose(r @ r.T, np.eye(3), atol=1e-15)
    # e_n = −(충격 방향)
    sign = -1.0 if axis[0] == "-" else 1.0
    impact = np.zeros(3)
    impact["xyz".index(axis[1])] = sign
    np.testing.assert_array_equal(r[0], -impact)


@pytest.mark.parametrize("axis", IMPACT_AXES)
def test_to_global_to_canonical_identity(axis):
    rng = np.random.default_rng(0)
    origin = (1.5, -2.25, 30.0)
    nab = rng.normal(size=(50, 3)) * 20
    xyz = to_global(axis, origin, nab)
    np.testing.assert_allclose(to_canonical(axis, origin, xyz), nab, atol=1e-12)
    np.testing.assert_allclose(to_global(axis, origin, to_canonical(axis, origin, xyz)), xyz, atol=1e-12)


def test_frame_unknown_axis():
    with pytest.raises(MatfitError):
        frame("x")  # type: ignore[arg-type]


def test_mount_face():
    pop = next(p for p in _parts() if p.pid == 10011)
    assert mount_face(pop, "-x") == pytest.approx(-10.01)
    assert mount_face(pop, "+x") == pytest.approx(22.51)
    with pytest.raises(MatfitError):
        mount_face(dataclasses.replace(pop, bbox=None, bbox_source="none"), "-x")


# ---------------------------------------------------------------- 역할 추천

def test_suggest_roles_skeleton():
    roles = suggest_roles(_parts())
    assert [pid for pid, _ in roles] == sorted(p[0] for p in _SKELETON)
    replace = {pid for pid, r in roles if r == "replace"}
    assert replace == {6534843, 6534844, 6534847, 22, 6534850}
    assert {r for pid, r in roles if pid not in replace} == {"fixed"}


def test_suggest_roles_drops_package_parts():
    """이슈 #15: 전체 모델 파일의 패키지 파트가 fixed로 남지 않는다(장착 몸체 POP_BODY는 fixed 유지)."""
    extra = tuple(RigPart(pid, name, 2, 5, 0, 0, (), None, "none")
                  for pid, name in ((901, "PKG_DIE"), (902, " emc_mold "), (903, "Package"), (904, "SOLDER_BALL")))
    roles = dict(suggest_roles(_parts() + extra))
    assert all(roles[pid] == "drop" for pid in (901, 902, 903, 904))
    assert roles[10011] == "fixed" and roles[22] == "replace"


def test_suggest_roles_strips_and_ignores_case():
    p = RigPart(1, "  pcb_main ", 1, 1, 0, 0, (), None, "none")
    assert suggest_roles([p]) == ((1, "replace"),)


# ---------------------------------------------------------------- 해시

def test_package_geometry_hash_ignores_material_model():
    base = package_geometry_hash(_pkg())
    assert package_geometry_hash(_pkg(material_model="plastic")) == base
    thick = PackageSpec("pkg_a", 14.0, 14.0, (Layer("die", 0.25, "die"), Layer("emc", 0.3, "emc")))
    assert package_geometry_hash(thick) != base
    assert package_geometry_hash(_pkg(bonded_to_below=False)) != base
    assert package_geometry_hash(dataclasses.replace(_pkg(), package_id="other")) == base


def test_recipe_hash_inputs():
    pg = package_geometry_hash(_pkg())
    h = recipe_hash(_config(), "b" * 64, pg, _chit(), IdPlan())
    assert len(h) == 64
    assert recipe_hash(_config(), "b" * 64, pg, _chit(), IdPlan()) == h
    assert recipe_hash(_config(), "c" * 64, pg, _chit(), IdPlan()) != h
    assert recipe_hash(_config(), "b" * 64, pg, _chit(), IdPlan(node=1)) != h
    chit2 = dataclasses.replace(_chit(), tip=dataclasses.replace(_chit().tip, initial_gap_mm=0.02))
    assert recipe_hash(_config(), "b" * 64, pg, chit2, IdPlan()) != h


# ---------------------------------------------------------------- 종료 시간·포트

def test_auto_end_time_chit():
    assert auto_end_time_s("chit_impact", 0, 2e-4, 2500, 0.09) == pytest.approx(1.5 * 2e-4 + 3.6e-5, rel=1e-12)
    assert auto_end_time_s("chit_impact", 0, 2e-4, 2500, 0.09) == auto_end_time_s(
        "compact_impact", 0, 2e-4, 2500, 0.09)


def test_rig_mesh_arrays_read_only():
    m = RigMesh([1, 2], [[0, 0, 0], [1, 0, 0]], [1], [5], [[1, 2] + [-1] * 8], [2])
    assert m.conn.shape == (1, 10) and m.kinds.dtype == np.int8
    assert not m.nodes.flags.writeable


def test_ports_shapes():
    r = RigFixedReport("a", "b", "c", (1,), (("contact", 110, "제외 파트 참조"),))
    assert r.kept_parts == (1,)
    assert RigReadResult.__dataclass_fields__.keys() == {"model", "mesh"}
    assert {"read", "write_fixed", "write_model"} <= set(dir(RigKeywordIO))

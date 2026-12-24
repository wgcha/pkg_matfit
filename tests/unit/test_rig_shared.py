"""시험기 시험의 공용 모듈(계약 stage28-tape-impact §4): `rig_blocks`·`rig_deck`·`rig_methods`가 소형충격의 조립 형상·시험
레시피 없이 돌고, 소형충격 쪽 예전 이름은 같은 객체이거나 같은 결과다."""
from __future__ import annotations

import inspect
from dataclasses import dataclass, replace
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.application import rig_methods, rig_recipes
from ap_pkg_matfit.application.method_store import RecipeFolder
from ap_pkg_matfit.domain import chit_mesh, rig_blocks
from ap_pkg_matfit.domain.chit_spec import ChitAssembly, ChitMeshSpec, IdPlan, TipPart
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.mesh import MeshQuality, MeshResult, PartInfo
from ap_pkg_matfit.domain.rig import Bbox, ForceChannelSpec, IdUse, RigConfig, RigInterface, RigPart
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tests import ChannelRequest, LoadSpec, OutputRequest
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck, rig_deck
from chit_block_helpers import sim_case, standin_bundle, tower

SENSOR = RigPart(7, "SENSOR", 1, 1, 0, 0, (), Bbox((-10.0, 0.0, 0.0), (-6.0, 4.0, 8.0)), "mesh")
MOUNT = RigPart(9, "STAGE", 1, 1, 0, 0, (), Bbox((-6.0, -20.0, -20.0), (0.0, 20.0, 20.0)), "mesh")
RIG = RigConfig("r", "a" * 64, ((7, "fixed"), (8, "replace"), (9, "fixed")),
                RigInterface("-x", 9, (0.0, 0.0, 0.0), ForceChannelSpec("section", 7, "x", 1.0)))
TIP = TipPart(1.0, 0.5, -0.5, 10.0, 6.0, 50.0)
MESH = ChitMeshSpec()


# ---------------------------------------------------------------- rig_blocks

BLOCK_NAMES = ("ID_KINDS", "DEFAULT_ID_BASE", "ID_LIMIT", "TIP_MAX_DIVISIONS", "TIP_GROWTH", "TipMeshPlan", "_axis",
               "_box_block", "_disk", "tip_mesh_plan", "_fix_orientation", "_hex_volumes", "part_volume", "resolve_ids",
               "_overlaps")


def test_blocks_keep_their_old_names():
    for name in BLOCK_NAMES:
        assert getattr(chit_mesh, name) is getattr(rig_blocks, name), name
    asm = ChitAssembly("-x", (0.0, 0.0, 0.0), (), TIP, (0.0, 1.0), "package", 9)
    for old, new in zip(chit_mesh._tip_block(asm, MESH), rig_blocks._tip_block(TIP, MESH)):
        assert np.array_equal(old, new)


def test_blocks_and_ids_without_an_assembly():
    axes = (rig_blocks._axis(0.0, 2.0, 1.0), rig_blocks._axis(-5.0, 5.0, 2.0, (-2.0, 3.0)),
            rig_blocks._axis(-4.0, 4.0, 2.0, (-1.0, 1.0)))
    pts, hexa = rig_blocks._box_block(*axes, (-2.0, 3.0, -1.0, 1.0))
    assert rig_blocks._hex_volumes(pts, hexa).sum() == pytest.approx(2.0 * (10.0 * 8.0 - 5.0 * 2.0), rel=1e-12)
    ids = rig_blocks.resolve_ids(IdPlan(part=100), {"part": 3, "node": 10},
                                 [IdUse("part", 50, 102, 2, (50, 102)), IdUse("node", 1, 900, 900)])
    assert (ids.part, ids.node) == (1_000_001, rig_blocks.DEFAULT_ID_BASE["node"])


# ---------------------------------------------------------------- rig_deck

def _tip_case() -> SimpleNamespace:
    """팁만 있는 메쉬(파트 5)와 하중. `case_text`는 케이스에서 메쉬와 하중만 읽는다."""
    pts, hexa, _center, _front = rig_blocks._tip_block(TIP, MESH)
    n, e = np.arange(1, len(pts) + 1), np.arange(1, len(hexa) + 1)
    mesh = MeshResult(pts, n, hexa + 1, e, np.full(len(hexa), 5), (PartInfo(5, "tip", "impactor", "impactor:tip", None),),
                      (), (), MeshQuality(len(pts), len(hexa), 1.0, 1.0), ())
    return SimpleNamespace(mesh=mesh, setup=SimpleNamespace(load=LoadSpec("initial_velocity", 4000.0, 1e-3, 5e-5)))


REQUEST = OutputRequest((ChannelRequest("contact_force", 1e-6),))


def test_deck_parts_without_a_recipe():
    parts = (SENSOR, MOUNT)
    assert rig_deck.section_plane(RIG, parts) == (-8.0, 2.0, 4.0, -7.0, 2.0, 4.0, -8.0, 3.0, 4.0)     # 센서 bbox 중심
    assert rig_deck.section_sign(RIG, parts) == -1.0
    assert rig_deck._sensor_section(RIG, parts, 44)[3].split() == ["44", "0.0", "0.0", "0.0", "0.0"]
    assert rig_deck._velocity(RIG, 4000.0) == (-4000.0, 0.0, 0.0)
    case = _tip_case()
    ro = rig_deck.tip_density(case, 5)
    assert ro * rig_blocks.part_volume(case.mesh, 5) == pytest.approx(5e-5, rel=1e-12)
    for impactor, card in ((ImpactorSpec("rigid"), "*INITIAL_VELOCITY_RIGID_BODY"),
                           (ImpactorSpec("urethane"), "*HOURGLASS")):
        text = rig_deck.case_text(case, RIG, impactor, REQUEST, title="matfit other case", tip_pid=5, tip_mid=1002)
        assert text.startswith("*KEYWORD\n$ matfit other case: termination,") and f"\n{card}\n" in text
        assert "*DATABASE_SECFORC" in text and "*CONTROL_TIMESTEP" not in text
    m = rig_deck.output_mapping(RIG, parts, ImpactorSpec("rigid"), tip_pid=5, tip_node=33, tip_cid=2)
    assert [(c.source, c.entity_id, c.sign, c.rigid_pid) for c in m.channels] == [("secforc", 1, -1.0, 0),
                                                                                 ("nodout", 33, -1.0, 5)]
    by_tip = replace(RIG, interface=replace(RIG.interface, force=ForceChannelSpec("tip", 0, "x", 1.0)))
    assert rig_deck._sensor_section(by_tip, parts, 44) == []
    assert rig_deck.output_mapping(by_tip, parts, ImpactorSpec("rigid"), tip_pid=5, tip_node=33,
                                   tip_cid=2).channels[0].entity_id == 2
    with pytest.raises(MatfitError) as e:
        rig_deck._sensor_section(RIG, (MOUNT,), 44)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_chit_deck_gives_the_same_result_from_a_recipe():
    for name in ("STEEL", "HOURGLASS", "SECTION_CSID", "_contact", "_part_list", "_shared", "_artifact", "rig_with_dt2ms",
                 "TIMESTEP_KEYWORD"):
        assert getattr(chit_deck, name) is getattr(rig_deck, name), name
    b = standin_bundle(tower(), legacy_force=False)
    r, case = b.recipe, sim_case(b)
    lay, tip = chit_deck._Parts(r, case.mesh), r.chit.tip.material
    assert chit_deck.section_plane(r) == rig_deck.section_plane(r.rig, r.rig_parts)
    assert chit_deck.section_sign(r) == rig_deck.section_sign(r.rig, r.rig_parts)
    assert chit_deck._sensor_section(r) == rig_deck._sensor_section(r.rig, r.rig_parts, r.ids.set + 4)
    assert chit_deck._velocity(r, 2500.0) == rig_deck._velocity(r.rig, 2500.0)
    assert chit_deck.tip_elastic(r) == rig_deck.tip_elastic(tip)
    assert chit_deck.tip_density(case, r) == rig_deck.tip_density(case, lay.tip.part_id)
    request = case.setup.output_request
    text = rig_deck.case_text(case, r.rig, tip, request, -1e-7, title="matfit chit case", tip_pid=lay.tip.part_id,
                              tip_mid=lay.tip_mid(), output_dt_s=r.chit.output_dt_s)
    assert chit_deck.case_text(case, r, request, -1e-7) == text
    assert chit_deck.output_mapping(case, r) == rig_deck.output_mapping(
        r.rig, r.rig_parts, tip, tip_pid=lay.tip.part_id, tip_node=lay.tip_node(), tip_cid=lay.cid[chit_deck.K_TIP])


# ---------------------------------------------------------------- rig_methods

@dataclass(frozen=True, slots=True)
class _Method:
    """시험 사양이 다른 종류의 방법: 시험기 설정 사본과 ID 기저만 갖는다."""
    method_id: str
    rig: RigConfig
    ids: IdPlan = IdPlan()


class _Rigs:
    def __init__(self, config: RigConfig) -> None:
        self.config = config

    def get(self, rig_id: str) -> SimpleNamespace:
        if rig_id != self.config.rig_id:
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험기 없음: {rig_id}")
        return SimpleNamespace(config=self.config, model=SimpleNamespace(parts=(MOUNT, SENSOR)))


class _Store(rig_methods.RigMethodStore):
    kind = "other"
    link = SimpleNamespace(noun="시편")
    folder = RecipeFolder("other_recipes", "other_index", "other_method", "other_recipe", "다른 시험 레시피")
    method_type = _Method


def test_methods_follow_the_current_rig_without_a_chit_spec(tmp_path):
    now = replace(RIG, interface=replace(RIG.interface, impact_axis="+z"))
    store = _Store(LocalProjectFiles(tmp_path), SimpleNamespace(), _Rigs(now))
    old = _Method("m", RIG)
    store._write_method(old)
    why = "시험기 설정(충격 축)이 확정 때와 다르다"
    assert store._current(old) == replace(old, rig=now) and store._current(replace(old, rig=now)).rig == now
    [warn] = store._refresh_issues(old, store._current(old))
    assert warn.severity == "warning" and warn.message.startswith(why)

    def fail(_m: _Method) -> None:
        raise MatfitError(ErrorCode.MESH_INVALID, "실패")

    with pytest.raises(MatfitError) as e:
        store._confirm_current("m", "m--p", fail)
    assert e.value.message == f"{why} — 지금 시험기 설정으로 시편별 시험 모델 m--p를 확정할 수 없다: 실패"
    assert store.method("m") == old                             # 실패하면 저장하지 않는다
    assert store._confirm_current("m", "m--p", lambda m: m.rig) == now and store.method("m").rig == now
    other = store.with_rigs(_Rigs(RIG))
    assert (other.current_rig_config("r"), store.current_rig_config("r"), store.current_rig_config("x")) == (RIG, now, None)
    with pytest.raises(MatfitError) as e:
        store._current(replace(old, rig=replace(RIG, rig_id="gone")))
    assert e.value.code == ErrorCode.NOT_FOUND and "gone" in e.value.message


def test_reasons_fixed_parts_and_ids():
    m = _Method("m", RIG, IdPlan(node=5))
    rec = SimpleNamespace(package_geometry_hash="h", rig=RIG, ids=IdPlan(node=5, part=3))
    now = replace(RIG, roles=((7, "fixed"), (8, "replace"), (9, "replace")))

    def why(method=m, pgh="h", cur=RIG, same=True):  # noqa: ANN001, ANN202
        return rig_methods._combo_mismatch(method, "p", pgh, rec, cur, same_spec=same)

    assert why() is None and why(cur=None) is None
    assert why(pgh="x") and why(same=False) and why(method=replace(m, ids=IdPlan(node=6)))
    assert why(cur=now) == why(method=replace(m, rig=now), cur=now) == "시험기 설정(파트 역할)이 확정 때와 다르다"
    record = _Rigs(RIG).get("r")
    assert rig_methods._fixed_parts(record, RIG) == [SENSOR, MOUNT] and rig_methods._fixed_parts(record, now) == [SENSOR]
    assert [i.path for i in rig_methods._id_issues(IdPlan(node=-1, part=True, set=1.5))] == ["ids.node", "ids.part", "ids.set"]


def test_chit_service_uses_the_shared_store():
    svc, base = rig_recipes.RigRecipeService, rig_methods.RigMethodStore
    assert issubclass(svc, base)
    assert rig_recipes.rig_config_change is rig_methods.rig_config_change
    assert rig_recipes.rig_refresh_reason is rig_methods.rig_refresh_reason
    for name in ("with_rigs", "current_rig_config", "_current", "_confirm_current", "_refresh_issues"):
        assert inspect.getattr_static(svc, name) is inspect.getattr_static(base, name), name
    assert "_with_rig" in vars(svc)                             # 시험기 PCB 사용 여부는 소형충격만 따라간다

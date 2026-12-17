"""단계 18 D2 마찰(계약 stage18-recipe-combos §5) 통합: 조합 상태(마찰을 바꾼 방법 열만 재확정 필요), 방법 검사
(save_method·method_issues), 조건 사본·자동 연결, 컴파일 경고(`cases.<id>.friction`), 케이스 마찰 저장 규칙.

프로젝트: 템플릿 `chit_impact`(PKG pkg_pop, 대역 시험기) + PKG pkg_pop2 — `test_recipe_combos`와 같은 구성.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition, setup_hash
from ap_pkg_matfit.domain.chit_geometry import FRICTION_PATH
from ap_pkg_matfit.domain.chit_spec import ContactOptions
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from tests.fixtures.chit_project import make_chit_project

A, B = "pkg_pop", "pkg_pop2"
PKG_B = PackageSpec(B, 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.4, "emc")))
BEND = (("end_time", 0.015), ("velocity", 100.0))
DC0 = "감쇠 DC = 0이라 LS-DYNA는 μd를 쓰지 않는다"


def _bend_method(mid: str, **kw) -> BendMethod:
    args = dict(method_id=mid, test_id="bending.3point@1", jig_profile_id="jig.3pt.std@1", jig_overrides=(),
                mesh_id="aligned_hexa_v1",
                conditions=(BendMethodCondition("front", "front"), BendMethodCondition("rear", "rear")),
                applies_to=(A, B))
    args.update(kw)
    return BendMethod(**args)  # type: ignore[arg-type]


@pytest.fixture()
def env(tmp_path):
    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    ps = app.project_service
    ps.update_package(PKG_B)
    m = ps.load()
    ps.save(replace(m, specimens=m.specimens + (Specimen("spec_b", B),)))
    app.bend_recipes.save_method(_bend_method("bend_m"))
    app.bend_recipes.save_method(_bend_method("bend_n", jig_overrides=(("support_span_mm", 9.0),)))
    rig = app.rig_recipes
    rig.save_method(rig.new_method("chit_m", "chit_standin", "compression", "rear", applies_to=(A, B)))
    return fx, app


def _dataset(app, case_id: str) -> None:  # noqa: ANN001
    """반복 2개(같은 합성 F–δ) 데이터셋: 레시피(recipe) 모드 컴파일의 관측 검사를 통과시킨다."""
    i = np.arange(21, dtype=np.float64)
    curves = [CurveSeries(i * 0.0625, i * 2.5, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None,
                          synthetic=True, label=f"r{k:02d}") for k in (1, 2)]
    app.project_service._register_dataset(case_id, curves, BandSpec())  # noqa: SLF001 - 시험 보조


MINE = ("bend_m", "bend_n", "chit_m")      # 이 시험이 만든 방법(템플릿 방법 chit_rear_comp는 표에서 뺀다)


def _table(app) -> dict[tuple[str, str], tuple[str, str]]:  # noqa: ANN001
    return {(s.method_id, s.package_id): (s.state, s.reason) for s in app.recipe_links.combo_table()
            if s.method_id in MINE}


# ---------------------------------------------------------------- (3) 해시·조합 상태: 그 방법 열만

def test_friction_change_flips_only_that_methods_combos(env):
    _fx, app = env
    links, bend, rig = app.recipe_links, app.bend_recipes, app.rig_recipes
    for kind, m in (("bend", "bend_m"), ("bend", "bend_n"), ("rig", "chit_m")):
        assert [r.error for r in links.confirm_combos(kind, m, [A, B])] == [None, None]
    cells = [(m, p) for m in ("bend_m", "bend_n", "chit_m") for p in (A, B)]
    assert _table(app) == {k: ("확정", "") for k in cells}
    h0 = {k: bend.confirmed(f"{k}--{A}").recipe_hash for k in ("bend_m", "bend_n")}

    # 기본값을 명시해 저장해도(0, None, 0) 해시·상태 그대로
    m0 = bend.method("bend_m")
    bend.save_method(replace(m0, friction_static=0.0, friction_dynamic=None, friction_decay=0.0))
    assert _table(app) == {k: ("확정", "") for k in cells}

    # 굽힘 방법 bend_m 마찰 → bend_m 열만 재확정 필요(사유 = 시험 레시피 조건)
    bend.save_method(replace(m0, friction_static=0.3, friction_dynamic=0.2, friction_decay=0.05))
    why = "시험 레시피 bend_m 조건이 확정 때와 다르다"
    want = {k: ("확정", "") for k in cells}
    want.update({("bend_m", A): ("재확정 필요", why), ("bend_m", B): ("재확정 필요", why)})
    assert _table(app) == want
    # 다시 확정 = 새 해시(조합 bend_m만), 다른 방법 확정본 그대로
    res = links.confirm_combos("bend", "bend_m", [A, B])
    assert [r.error for r in res] == [None, None]
    assert res[0].snapshot.recipe_hash != h0["bend_m"]
    assert bend.confirmed(f"bend_n--{A}").recipe_hash == h0["bend_n"]
    assert _table(app) == {k: ("확정", "") for k in cells}
    # 되돌리면 예전 확정본과 다시 같다(해시 기준)
    bend.save_method(m0)
    assert _table(app)[("bend_m", A)] == ("확정", "")

    # CHIT 방법 마찰(동적 μd·감쇠 DC, 정적 μs) → chit_m 열만
    c0 = rig.method("chit_m")
    for co in (replace(c0.chit.contacts, friction_dynamic=0.1, friction_decay=0.02),
               replace(c0.chit.contacts, friction=0.25)):
        rig.save_method(replace(c0, chit=replace(c0.chit, contacts=co)))
        why = "시험 레시피 chit_m 조건이 확정 때와 다르다"
        want = {k: ("확정", "") for k in cells}
        want.update({("chit_m", A): ("재확정 필요", why), ("chit_m", B): ("재확정 필요", why)})
        assert _table(app) == want
    rig.save_method(c0)
    assert _table(app) == {k: ("확정", "") for k in cells}


def test_condition_copy_writes_friction_and_autolinks(env):
    _fx, app = env
    links, ps, bend = app.recipe_links, app.project_service, app.bend_recipes
    bend.save_method(replace(bend.method("bend_m"), friction_static=0.3, friction_dynamic=0.2, friction_decay=0.05))
    ps.add_case(CaseSpec("b_front", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND,
                         condition_id="bend_m:front"), join_stages=False)
    new = links.case_for_condition("bend", "bend_m:rear", "b_rear", "spec_pop")
    assert (new.friction_static, new.friction_dynamic, new.friction_decay) == (0.3, 0.2, 0.05)
    [ra, _rb] = links.confirm_combos("bend", "bend_m", [A, B])
    assert ra.error is None and ra.linked == ("b_front",)
    c = ps.load().case("b_front")
    assert (c.friction_static, c.friction_dynamic, c.friction_decay) == (0.3, 0.2, 0.05)   # 사본 동기화
    assert setup_hash(app.registry, c) in {x.setup_hash for x in ra.snapshot.conditions}
    assert links.case_status(c).startswith(f"✓ bend_m--{A}@")
    # 케이스 마찰만 바꾸면 연결이 재확정 필요(지그·위치 조건 사유)
    ps.set_friction(["b_front"], 0.1, None, 0.0)
    assert "b_front" in links.stale("bend")


# ---------------------------------------------------------------- 검사: save_method·method_issues

def test_bend_method_friction_checks(env):
    _fx, app = env
    bend = app.bend_recipes
    m0 = bend.method("bend_m")
    with pytest.raises(MatfitError) as ei:
        bend.save_method(replace(m0, friction_static=1.5))
    assert ei.value.code == ErrorCode.INVALID_INPUT
    assert [i.path for i in ei.value.issues] == ["friction"]          # 조건마다 되풀이하지 않는다
    with pytest.raises(MatfitError) as ei:
        bend.save_method(replace(m0, conditions=(BendMethodCondition("front", "front", friction_decay=-1.0),)))
    assert [i.path for i in ei.value.issues] == ["conditions.front.friction"]
    assert "조건 front: 감쇠 계수(DC)는 0 이상이어야 한다" == ei.value.issues[0].message
    # 경고는 저장을 막지 않고 method_issues에 한 번
    bend.save_method(replace(m0, friction_static=0.3, friction_dynamic=0.2))
    warns = [i for i in bend.method_issues("bend_m") if i.severity == "warning" and "friction" in i.path]
    assert [(i.path, DC0 in i.message) for i in warns] == [("friction", True)]
    assert not [i for i in bend.method_issues("bend_m") if i.severity == "error"]


def test_chit_method_friction_checks(env):
    _fx, app = env
    rig = app.rig_recipes
    c0 = rig.method("chit_m")
    for co in (ContactOptions(friction=1.2), ContactOptions(friction_dynamic=2.0), ContactOptions(friction_decay=-1.0)):
        with pytest.raises(MatfitError) as ei:          # 적용 PKG가 없어도(방법만) 마찰 값 오류는 거절
            rig.save_method(replace(c0, applies_to=(), chit=replace(c0.chit, contacts=co)))
        assert ei.value.code == ErrorCode.INVALID_INPUT and FRICTION_PATH in [i.path for i in ei.value.issues]
    rig.save_method(replace(c0, chit=replace(c0.chit, contacts=ContactOptions(friction=0.3, friction_dynamic=0.2))))
    fr = [i for i in rig.method_issues("chit_m") if "friction" in i.path]
    assert [(i.path, i.severity) for i in fr] == [(FRICTION_PATH, "warning")]    # PKG 2개여도 한 번
    assert DC0 in fr[0].message


# ---------------------------------------------------------------- 컴파일 경고·케이스 저장 규칙

_RECIPE = """schema_version: 1
id: friction_check
revision: 1
seed: 7
execution_profile: mock_test
project_inputs:
  package: pkg_pop
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: bend_fit
    test: bending.3point@1
    cases: [k_warn, k_ok]
    material_keys: [emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 4
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
publish:
  approval_mode: manual
  outputs: [html]
  retention_profile: keep_best_and_failed
"""


def test_compile_friction_warning_and_error_paths(env):
    _fx, app = env
    ps = app.project_service
    for cid in ("k_warn", "k_ok"):
        ps.add_case(CaseSpec(cid, "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND),
                    join_stages=False)
        _dataset(app, cid)
    ps.set_friction(["k_warn"], 0.2, 0.3, 0.0)          # μd > μs, DC = 0: 경고 2개
    ps.set_friction(["k_ok"], 0.3, 0.2, 0.01)
    rel = "recipes/friction_check.yaml"
    ps.save_recipe(rel, _RECIPE)
    issues = app.run_service.validate_recipe(rel)
    fr = [i for i in issues if i.path.endswith(".friction")]
    assert {(i.path, i.severity) for i in fr} == {("cases.k_warn.friction", "warning")}
    assert len(fr) == 2 and all(i.message.startswith("케이스 k_warn: ") for i in fr)
    # 값 오류는 저장에서 막고(서비스), 직접 넣은 오류는 검증 오류(경로 …friction)
    with pytest.raises(MatfitError):
        ps.set_friction(["k_ok"], 1.5, None, 0.0)
    ps.update_case(replace(ps.load().case("k_ok"), friction_static=1.5))
    errs = [i for i in app.run_service.validate_recipe(rel) if i.severity == "error" and "friction" in i.path]
    assert errs and errs[0].path.endswith(".friction") and "μs = 1.5" in errs[0].message


def test_set_friction_only_bend_cases_and_default_json(env):
    fx, app = env
    ps = app.project_service
    raw0 = (fx.root / "project.json").read_bytes()
    chit_ids = [c.case_id for c in ps.load().cases if c.test_id == "impact.chit@1"]
    assert chit_ids
    with pytest.raises(MatfitError) as ei:
        ps.set_friction(chit_ids, 0.2, None, 0.0)
    assert ei.value.code == ErrorCode.INVALID_INPUT and "케이스에서만" in ei.value.message
    ps.set_friction(chit_ids, 0.0, None, 0.0)           # 기본값은 어느 케이스든(바뀌는 것 없음)
    assert (fx.root / "project.json").read_bytes() == raw0


# ---------------------------------------------------------------- μd = μs: 저장 = 비움(JSON에 없음), 해시 그대로

def test_mu_d_equal_mu_s_is_stored_empty_hash_unchanged(env):
    import json

    fx, app = env
    ps, bend, rig, links = app.project_service, app.bend_recipes, app.rig_recipes, app.recipe_links

    # 굽힘 케이스(set_friction): μd = μs → friction_dynamic 없음, setup_hash = μd 비움일 때와 같다
    ps.add_case(CaseSpec("k_eq", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND),
                join_stages=False)
    ps.set_friction(["k_eq"], 0.2, None, 0.0)
    raw0 = (fx.root / "project.json").read_bytes()
    h0 = setup_hash(app.registry, ps.load().case("k_eq"))
    ps.set_friction(["k_eq"], 0.2, 0.2, 0.0)
    assert (fx.root / "project.json").read_bytes() == raw0
    row = next(c for c in json.loads(raw0)["cases"] if c["case_id"] == "k_eq")
    assert "friction_dynamic" not in row and row["friction_static"] == 0.2
    assert ps.load().case("k_eq").friction_dynamic is None and setup_hash(app.registry, ps.load().case("k_eq")) == h0

    # 굽힘 방법(save_method): μd = μs → 비움, 확정 상태 그대로
    m0 = bend.method("bend_m")
    bend.save_method(replace(m0, friction_static=0.2))
    assert [r.error for r in links.confirm_combos("bend", "bend_m", [A, B])] == [None, None]
    mpath = fx.root / "bend_recipes" / "bend_m" / "method.json"
    before = mpath.read_bytes()
    bend.save_method(replace(m0, friction_static=0.2, friction_dynamic=0.2))
    assert mpath.read_bytes() == before and "friction_dynamic" not in json.loads(before)
    assert bend.method("bend_m").friction_dynamic is None
    assert _table(app)[("bend_m", A)] == ("확정", "")
    # 조건 사본: 조건 μd(자기 칸)가 방법 μs와 같으면 케이스 사본도 비움
    bend.save_method(replace(m0, friction_static=0.2,
                             conditions=(BendMethodCondition("front", "front", friction_dynamic=0.2),
                                         BendMethodCondition("rear", "rear"))))
    new = links.case_for_condition("bend", "bend_m:front", "k_cond", "spec_pop")
    assert (new.friction_static, new.friction_dynamic) == (0.2, None)

    # CHIT 방법(save_method)·조합 확정: μd = μs → 비움, 확정 해시 그대로
    c0 = rig.method("chit_m")
    rig.save_method(replace(c0, chit=replace(c0.chit, contacts=ContactOptions(friction=0.2))))
    cpath = fx.root / "test_recipes" / "chit_m" / "method.json"
    before = cpath.read_bytes()
    rig.save_method(replace(c0, chit=replace(c0.chit, contacts=ContactOptions(friction=0.2, friction_dynamic=0.2))))
    assert cpath.read_bytes() == before and "friction_dynamic" not in cpath.read_text(encoding="utf-8")
    rig.save_method(rig.new_method("chit_eq", "chit_standin", "compression", "rear", applies_to=(A,)))
    e0 = rig.method("chit_eq")
    rig.save_method(replace(e0, chit=replace(e0.chit, contacts=ContactOptions(friction=0.2))))
    r1 = rig.confirm_combo("chit_eq", A)
    rig.save_method(replace(e0, chit=replace(e0.chit, contacts=ContactOptions(friction=0.2, friction_dynamic=0.2))))
    assert "friction_dynamic" not in (fx.root / "test_recipes" / "chit_eq" / "method.json").read_text(encoding="utf-8")
    assert rig.method("chit_eq").chit.contacts.friction_dynamic is None
    assert rig.confirm_combo("chit_eq", A).recipe_hash == r1.recipe_hash


# ---------------------------------------------------------------- 중간 굽힘 화면: 조건 케이스 마찰 → 방법(조합 확정이 버리지 않음)

def test_set_friction_on_condition_case_follows_into_method(env, monkeypatch):
    _fx, app = env
    ps, bend, links = app.project_service, app.bend_recipes, app.recipe_links
    ps.add_case(CaseSpec("b_front", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND,
                         condition_id="bend_m:front"), join_stages=False)
    assert [r.error for r in links.confirm_combos("bend", "bend_m", [A, B])] == [None, None]
    assert [r.error for r in links.confirm_combos("bend", "bend_n", [A, B])] == [None, None]
    n0 = bend.method("bend_n")

    # 화면(케이스 지그 칸 저장)이 조건 케이스에 마찰을 쓰면 같은 값이 방법에도 저장된다
    ps.set_friction(["b_front"], 0.3, 0.2, 0.05)
    assert ps.last_friction_methods == ("bend_m",) and ps.last_friction_warnings == ()
    m = bend.method("bend_m")
    assert (m.friction_static, m.friction_dynamic, m.friction_decay) == (0.3, 0.2, 0.05)
    assert bend.method("bend_n") == n0                              # 다른 방법은 그대로
    why = "시험 레시피 bend_m 조건이 확정 때와 다르다"
    assert _table(app)[("bend_m", A)] == ("재확정 필요", why) and _table(app)[("bend_n", A)] == ("확정", "")

    # 조합 확정(confirm → sync_cases → autolink)이 사용자가 적은 값을 버리지 않는다
    [ra, rb] = links.confirm_combos("bend", "bend_m", [A, B])
    assert ra.error is None and rb.error is None and ra.linked == ("b_front",)
    c = ps.load().case("b_front")
    assert (c.friction_static, c.friction_dynamic, c.friction_decay) == (0.3, 0.2, 0.05)
    assert setup_hash(app.registry, c) in {x.setup_hash for x in ra.snapshot.conditions}
    assert links.case_status(c).startswith(f"✓ bend_m--{A}@") and "b_front" not in links.stale("bend")

    # 같은 값이면 방법을 다시 쓰지 않는다
    ps.set_friction(["b_front"], 0.3, 0.2, 0.05)
    assert ps.last_friction_methods == ()

    # 조건 자기 마찰 칸(v1 변환)은 비워 방법 값을 따르게 한다(그 조건만)
    bend.save_method(replace(bend.method("bend_m"), conditions=(
        BendMethodCondition("front", "front", friction_static=0.1),
        BendMethodCondition("rear", "rear", friction_static=0.15))))
    ps.set_friction(["b_front"], 0.4, None, 0.0)
    m = bend.method("bend_m")
    assert (m.friction_static, m.friction_dynamic, m.friction_decay) == (0.4, None, 0.0)
    assert [(k.key, k.friction_static) for k in m.conditions] == [("front", None), ("rear", 0.15)]
    [ra, _rb] = links.confirm_combos("bend", "bend_m", [A, B])
    assert ra.error is None and ps.load().case("b_front").friction_static == 0.4

    # 방법에 쓸 수 없으면 케이스에는 쓰고 경고(조용히 버리지 않는다)
    def refuse(_m):
        raise MatfitError(ErrorCode.INVALID_STATE, "막힘")
    monkeypatch.setattr(bend, "save_method", refuse)
    ps.set_friction(["b_front"], 0.5, None, 0.0)
    assert ps.load().case("b_front").friction_static == 0.5 and ps.last_friction_methods == ()
    [w] = ps.last_friction_warnings
    assert (w.path, w.severity) == ("cases.b_front.friction", "warning")
    assert w.message == ("이 케이스는 시험 레시피(방법) bend_m의 조건을 따릅니다 — 마찰은 방법 값으로 덮어써질 수 "
                         "있습니다 (막힘)")
    monkeypatch.undo()

    # 조건 없는 케이스·없는 방법의 조건은 방법을 건드리지 않는다(경고도 없음)
    ps.add_case(CaseSpec("b_free", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND),
                join_stages=False)
    before = bend.method("bend_m")
    ps.set_friction(["b_free"], 0.25, None, 0.0)
    assert ps.last_friction_methods == () and ps.last_friction_warnings == () and bend.method("bend_m") == before

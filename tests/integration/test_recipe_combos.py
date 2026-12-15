"""단계 17 D1 §6-3~6: 시험 레시피(방법) × PKG N:M 조합 — 상태(행·열), 확정·조건 사본·자동 연결, 컴파일러 조합 검사,
S9 조합 = 파생 해시, 적용 PKG·삭제 거절. Mock 프로필·model_only 경로만(솔버 실행 없음).

프로젝트: 템플릿 `chit_impact`(PKG pkg_pop, 대역 시험기 chit_standin) + 두 번째 PKG pkg_pop2(emc만 두께가 다름).
"""
from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.bend_recipes import (
    BendMethod, BendMethodCondition, confirmed_index_path, load_bend_recipe, setup_hash, snapshot_path,
)
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.application.rig_recipes import load_recipe
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from tests.fixtures.chit_project import make_chit_project

A, B = "pkg_pop", "pkg_pop2"
PKG_B = PackageSpec(B, 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.4, "emc")))
PKG_TINY = PackageSpec("pkg_tiny", 8.0, 8.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
BEND = (("end_time", 0.015), ("velocity", 100.0))


def _bend_method(mid: str = "bend_m", applies=(A, B), **kw) -> BendMethod:
    args = dict(method_id=mid, test_id="bending.3point@1", jig_profile_id="jig.3pt.std@1", jig_overrides=(),
                mesh_id="aligned_hexa_v1",
                conditions=(BendMethodCondition("front", "front"), BendMethodCondition("rear", "rear")),
                applies_to=applies)
    args.update(kw)
    return BendMethod(**args)  # type: ignore[arg-type]


@pytest.fixture()
def env(tmp_path):
    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    ps = app.project_service
    ps.update_package(PKG_B)
    ps.update_package(PKG_TINY)
    m = ps.load()
    ps.save(replace(m, specimens=m.specimens + (Specimen("spec_b", B), Specimen("spec_tiny", "pkg_tiny"))))
    app.bend_recipes.save_method(_bend_method())
    rig = app.rig_recipes
    rig.save_method(rig.new_method("chit_m", "chit_standin", "compression", "rear", applies_to=(A, B)))
    return fx, app


def _table(app) -> dict[tuple[str, str], tuple[str, str]]:  # noqa: ANN001
    return {(s.method_id, s.package_id): (s.state, s.reason) for s in app.recipe_links.combo_table()}


def _thicker(app, pid: str, f: float = 1.5) -> PackageSpec:  # noqa: ANN001
    ps = app.project_service
    old = ps.load().package(pid)
    la = old.layers[1]
    ps.update_package(replace(old, layers=(old.layers[0], replace(la, thickness_mm=la.thickness_mm * f))))
    return old


def _add(app, case: CaseSpec) -> None:  # noqa: ANN001
    app.project_service.add_case(case, join_stages=False)


def _dataset(app, case_id: str) -> None:  # noqa: ANN001
    """반복 2개(같은 합성 F–δ) 데이터셋: 레시피(recipe) 모드 컴파일의 관측 검사를 통과시킨다."""
    i = np.arange(21, dtype=np.float64)
    curves = [CurveSeries(i * 0.0625, i * 2.5, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None,
                          synthetic=True, label=f"r{k:02d}") for k in (1, 2)]
    app.project_service._register_dataset(case_id, curves, BandSpec())  # noqa: SLF001 - 시험 보조


# ---------------------------------------------------------------- 3. N:M 상태(PKG 행·방법 열)

def test_n_by_m_status_rows_and_columns(env):
    fx, app = env
    links = app.recipe_links
    cells = [("bend_m", A), ("bend_m", B), ("chit_m", A), ("chit_m", B)]
    assert _table(app) == {k: ("미확정", "") for k in cells}
    for kind, m in (("bend", "bend_m"), ("rig", "chit_m")):
        res = links.confirm_combos(kind, m, [A, B])
        assert [r.error for r in res] == [None, None], res
        assert [r.combo_id for r in res] == [f"{m}--{A}", f"{m}--{B}"]
        assert all(r.snapshot.method_id == m for r in res)
    assert _table(app) == {k: ("확정", "") for k in cells}
    rows = {(s.method_id, s.package_id): s for s in links.combo_table()}
    assert rows[("bend_m", A)].recipe_hash == app.bend_recipes.confirmed(f"bend_m--{A}").recipe_hash

    # PKG A 층 두께 → A 행만(두 방법 모두) 재확정 필요, 사유 = PKG
    old = _thicker(app, A)
    pkg_reason = f"PKG {A} 형상이 확정 때와 다르다"
    assert _table(app) == {("bend_m", A): ("재확정 필요", pkg_reason), ("chit_m", A): ("재확정 필요", pkg_reason),
                           ("bend_m", B): ("확정", ""), ("chit_m", B): ("확정", "")}
    app.project_service.update_package(old)                   # 되돌리면 그 확정본과 다시 같다(해시 기준)
    assert _table(app) == {k: ("확정", "") for k in cells}

    # 굽힘 방법 조건 → bend_m 열만, 사유 = 시험 레시피
    bend = app.bend_recipes
    m0 = bend.method("bend_m")
    bend.save_method(replace(m0, conditions=(BendMethodCondition("front", "front", span_offset_mm=0.5),
                                             m0.conditions[1])))
    why = "시험 레시피 bend_m 조건이 확정 때와 다르다"
    assert _table(app) == {("bend_m", A): ("재확정 필요", why), ("bend_m", B): ("재확정 필요", why),
                           ("chit_m", A): ("확정", ""), ("chit_m", B): ("확정", "")}
    bend.save_method(m0)

    # CHIT 방법(팁 초기 간극) → chit_m 열만
    rig = app.rig_recipes
    c0 = rig.method("chit_m")
    tip = replace(c0.chit.tip, initial_gap_mm=c0.chit.tip.initial_gap_mm * 2)
    rig.save_method(replace(c0, chit=replace(c0.chit, tip=tip)))
    why = "시험 레시피 chit_m 조건이 확정 때와 다르다"
    assert _table(app) == {("chit_m", A): ("재확정 필요", why), ("chit_m", B): ("재확정 필요", why),
                           ("bend_m", A): ("확정", ""), ("bend_m", B): ("확정", "")}
    rig.save_method(c0)
    assert _table(app) == {k: ("확정", "") for k in cells}
    # 상태 판정은 쓰기 없음: 조합 목록에는 확정한 4개만
    idx = json.loads((fx.root / "test_recipes" / "index.json").read_text(encoding="utf-8"))
    assert {f"chit_m--{A}", f"chit_m--{B}"} <= set(idx["recipes"]) and idx["methods"] == ["chit_m"]
    idx = json.loads((fx.root / "bend_recipes" / "index.json").read_text(encoding="utf-8"))
    assert idx == {"methods": ["bend_m"], "recipes": [f"bend_m--{A}", f"bend_m--{B}"]}


# ---------------------------------------------------------------- 4. confirm_combos → sync_cases → autolink

def test_confirm_combos_sync_autolink_and_failure_isolated(env):
    _fx, app = env
    links, ps, bend = app.recipe_links, app.project_service, app.bend_recipes
    # 다른 방법 조합에 연결된 케이스(건드리지 않음)
    bend.save_method(_bend_method("bend_m2", applies=(A,), jig_overrides=(("support_span_mm", 9.0),)))
    [r2] = links.confirm_combos("bend", "bend_m2", [A])
    assert r2.error is None
    _add(app, CaseSpec("b_front", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "rear", None, "fit", BEND,
                       span_offset_mm=0.3, condition_id="bend_m:front"))          # 사본이 어긋난 미연결 케이스
    _add(app, CaseSpec("b_b", "spec_b", "bending.3point@1", "jig.3pt.std@1", "rear", None, "fit", BEND,
                       condition_id="bend_m:rear"))
    _add(app, CaseSpec("b_other", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "rear", None, "fit", BEND,
                       condition_id="bend_m:rear"))
    ps.link_recipe("bend", ["b_other"], f"bend_m2--{A}")
    other_before = ps.load().case("b_other")
    _add(app, CaseSpec("c_new", "spec_pop", "impact.chit@1", "jig.chit@1", "front", None, "fit",
                       (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0)), condition_id="chit_m"))
    assert links.case_status(ps.load().case("b_front")) == f"미확정 bend_m--{A}"

    bend.set_applies_to("bend_m", [A, "pkg_tiny", B])
    res = links.confirm_combos("bend", "bend_m", [A, "pkg_tiny", B])
    assert [r.combo_id for r in res] == [f"bend_m--{A}", "bend_m--pkg_tiny", f"bend_m--{B}"]
    assert res[1].error is not None and res[1].snapshot is None and res[1].error.code == ErrorCode.INVALID_INPUT
    assert "지지 스팬" in res[1].error.message
    assert (res[0].error, res[0].linked) == (None, ("b_front",))
    assert (res[2].error, res[2].linked) == (None, ("b_b",))
    m = ps.load()
    f = m.case("b_front")
    assert (f.orientation, f.span_offset_mm, f.condition_id) == ("front", 0.0, "bend_m:front")   # 사본 동기화
    assert (f.bend_recipe_id, f.bend_recipe_hash) == (f"bend_m--{A}", res[0].snapshot.recipe_hash)
    assert setup_hash(app.registry, f) in {c.setup_hash for c in res[0].snapshot.conditions}
    assert m.case("b_other") == other_before                                     # 다른 조합 연결은 그대로
    assert links.case_status(f) == f"✓ bend_m--{A}@{res[0].snapshot.recipe_hash[:8]}"
    # 같은 조합 다시: 새로 연결할 케이스 없음, 같은 해시
    again = links.confirm_combos("bend", "bend_m", [A])
    assert again[0].snapshot.recipe_hash == res[0].snapshot.recipe_hash and again[0].linked == ()
    # CHIT: condition = m인 케이스를 연결(방향 = 방법 side)
    [rc] = links.confirm_combos("rig", "chit_m", [A])
    assert rc.error is None and rc.linked == ("c_new",)
    c = ps.load().case("c_new")
    assert (c.test_recipe_id, c.test_recipe_hash, c.orientation) == (f"chit_m--{A}", rc.snapshot.recipe_hash, "rear")
    assert ps.load().case("chit_25").test_recipe_id == "chit_rear_comp"          # 조건 없는 케이스는 그대로


def test_case_status_and_case_for_condition(env):
    _fx, app = env
    links, ps = app.recipe_links, app.project_service
    new = links.case_for_condition("bend", "bend_m:rear", "b_new", "spec_b")
    assert (new.case_id, new.specimen_id, new.orientation, new.condition_id) == ("b_new", "spec_b", "rear",
                                                                                "bend_m:rear")
    assert new.bend_recipe_id is None and ps.load().case("b_new") is None        # 저장 안 함
    assert links.case_combo(new) == f"bend_m--{B}"                                # 조건의 방법 × 시편 PKG
    assert links.case_combo(replace(new, condition_id=None)) is None
    _add(app, new)
    assert links.case_combo(ps.load().case("b_new")) == f"bend_m--{B}"
    chit = links.case_for_condition("rig", "chit_m", "c_new", "spec_pop")
    assert (chit.test_id, chit.orientation, chit.condition_id, chit.jig_profile_id) == \
        ("impact.chit@1", "rear", "chit_m", "jig.chit@1")
    links.confirm_combos("bend", "bend_m", [B])
    b = ps.load().case("b_new")
    assert links.case_status(b).startswith(f"✓ bend_m--{B}@")
    ps.update_case(replace(b, bend_recipe_id=None, bend_recipe_hash=None))
    _thicker(app, B)
    assert links.case_status(ps.load().case("b_new")) == f"⚠ 재확정 필요 bend_m--{B}"
    plain = ps.load().case("chit_25")                                             # 조건 없는 케이스 = 지금 status
    assert links.case_status(plain) == RECIPE_LINKS.require("rig").status(plain)


# ---------------------------------------------------------------- 5. 컴파일러

_RECIPE = """schema_version: 1
id: combo_check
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
    cases: [@CASES@]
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


def test_compiler_combo_checks(env):
    _fx, app = env
    links, ps, bend = app.recipe_links, app.project_service, app.bend_recipes
    bend.save_method(_bend_method("bend_m2", applies=(A,)))
    links.confirm_combos("bend", "bend_m", [A, B])
    links.confirm_combos("bend", "bend_m2", [A])
    ra, rb = bend.confirmed(f"bend_m--{A}"), bend.confirmed(f"bend_m--{B}")
    for cid, spec, cond in (("k_plan", "spec_b", "bend_m:front"), ("k_spec", "spec_b", "bend_m:front"),
                            ("k_cond", "spec_pop", "bend_m:front"), ("k_ok", "spec_pop", "bend_m:front"),
                            ("k_free", "spec_b", None)):
        _add(app, CaseSpec(cid, spec, "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND,
                           condition_id=cond))
        _dataset(app, cid)
    ps.link_recipe("bend", ["k_plan"], rb.recipe_id, rb.recipe_hash)       # 조합 PKG B ≠ 계획 PKG A
    ps.link_recipe("bend", ["k_spec", "k_ok"], ra.recipe_id, ra.recipe_hash)   # k_spec: 시편 PKG B ≠ 조합 PKG A
    ps.link_recipe("bend", ["k_cond"], f"bend_m2--{A}")                     # 조건 방법 bend_m ≠ 조합 bend_m2
    rel = "recipes/combo_check.yaml"
    ps.save_recipe(rel, _RECIPE.replace("@CASES@", "k_plan, k_spec, k_cond, k_ok, k_free"))
    issues = app.run_service.validate_recipe(rel)
    errs = {(i.path, i.message) for i in issues if i.severity == "error"}
    paths = {p for p, _ in errs}
    assert any(p == "cases.k_plan.bend_recipe" and f"조합 bend_m--{B}의 PKG {B} ≠ 레시피 PKG {A}" in msg
               for p, msg in errs)
    assert any(p == "cases.k_spec.bend_recipe" and f"≠ 시편 spec_b의 PKG {B}" in msg for p, msg in errs)
    assert any(p == "cases.k_cond.condition_id" and f"≠ 연결된 조합 bend_m2--{A}" in msg for p, msg in errs)
    assert not any(p.startswith("cases.k_ok.") for p in paths)
    assert "cases.k_plan.condition_id" not in paths     # 조건의 조합 = 연결된 조합(bend_m--pkg_pop2)
    assert not any(p.startswith("stages[0].cases[") and "k_plan" in m for p, m in errs)
    # 비조합(미연결) 케이스는 지금 경고 그대로: 시편 PKG 경고 + 미연결 경고(오류 없음)
    ps.save_recipe(rel, _RECIPE.replace("@CASES@", "k_ok, k_free"))
    issues = app.run_service.validate_recipe(rel)
    assert not [i for i in issues if i.severity == "error"], issues
    free = [(i.path, i.message) for i in issues if "k_free" in i.message]
    assert any(p == "bend.recipe_unlinked" for p, _ in free)
    assert any(p == "stages[0].cases[1]" and f"패키지 {B}" in m for p, m in free)   # 시편 PKG ≠ 레시피 PKG 경고
    assert not any("k_ok" in i.message for i in issues)


# ---------------------------------------------------------------- 6. S9·적용 PKG·삭제

def test_s9_combo_hash_equals_derive_and_applies_guard(env):
    _fx, app = env
    links, ps, rig = app.recipe_links, app.project_service, app.rig_recipes
    rig.set_applies_to("chit_m", [A])
    [r] = links.confirm_combos("rig", "chit_m", [A])
    assert r.error is None
    _add(app, links.case_for_condition("rig", "chit_m", "c_s9", "spec_pop"))
    links.confirm_combos("rig", "chit_m", [A])                      # 새 케이스 자동 연결
    case = ps.load().case("c_s9")
    assert case.test_recipe_id == f"chit_m--{A}"
    link = RECIPE_LINKS.require("rig")
    case_b, rb = link.for_package(rig, case, B)
    assert (rb.recipe_id, rb.method_id, rb.package.package_id) == (f"chit_m--{B}", "chit_m", B)
    assert (case_b.test_recipe_id, case_b.test_recipe_hash) == (rb.recipe_id, rb.recipe_hash)
    derived = rig.derive_for_package(rig.confirmed(case.test_recipe_id, case.test_recipe_hash), B)
    assert derived.recipe_id != rb.recipe_id and derived.recipe_hash == rb.recipe_hash   # 조합 해시 = 파생 해시
    assert link.for_package(rig, case, A)[1].recipe_hash == case.test_recipe_hash        # 같은 PKG는 그 확정본
    # 예전 레시피 연결은 예전처럼 파생
    old = ps.load().case("chit_25")
    assert link.for_package(rig, old, B)[1].recipe_id == f"chit_rear_comp--{B}"
    # 적용 PKG: 중복 제거·순서 유지, 모르는 PKG·긴 조합 ID 거절, 연결 케이스가 있는 PKG는 뺄 수 없다
    assert links.set_applies_to("rig", "chit_m", [B, A, B]) == (B, A)
    for bad in (["nope"], ["x" * 30]):
        with pytest.raises(MatfitError) as e:
            links.set_applies_to("rig", "chit_m", [A, *bad])
        assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        links.set_applies_to("rig", "chit_m", [B])
    assert e.value.code == ErrorCode.INVALID_INPUT and "c_s9" in e.value.message
    assert rig.applies_to("chit_m") == (B, A)                       # 거절되면 그대로
    _add(app, links.case_for_condition("bend", "bend_m:front", "b_g", "spec_b"))
    with pytest.raises(MatfitError) as e:                           # 굽힘도 같은 규칙(조건 케이스, 미연결)
        links.set_applies_to("bend", "bend_m", [A])
    assert e.value.code == ErrorCode.INVALID_INPUT and "b_g" in e.value.message


def test_methods_delete_copy_and_id_rules(env):
    fx, app = env
    links, rig, bend = app.recipe_links, app.rig_recipes, app.bend_recipes
    with pytest.raises(MatfitError) as e:                           # 예전 레시피와 같은 ID
        rig.new_method("chit_rear_comp", "chit_standin", "compression", "rear")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert rig.copy_method("chit_m").method_id == "chit_m_t2"
    assert rig.copy_method("chit_m").method_id == "chit_m_t3"
    assert rig.methods() == ("chit_m", "chit_m_t2", "chit_m_t3")
    long_id = "c" * 38
    rig.save_method(replace(rig.method("chit_m"), method_id=long_id, applies_to=()))
    with pytest.raises(MatfitError) as e:                           # <m>_t2 = 41자
        rig.copy_method(long_id)
    assert e.value.code == ErrorCode.INVALID_INPUT and "40자" in e.value.message
    # 삭제: 연결 케이스가 있으면 거절, 없으면 방법만 지우고 조합 확정본은 남긴다
    [r] = links.confirm_combos("rig", "chit_m_t2", [A])
    _add(app, links.case_for_condition("rig", "chit_m_t2", "c_t2", "spec_pop"))
    links.confirm_combos("rig", "chit_m_t2", [A])
    with pytest.raises(MatfitError) as e:
        rig.delete_method("chit_m_t2")
    assert e.value.code == ErrorCode.INVALID_INPUT and "c_t2" in e.value.message
    app.project_service.delete_case("c_t2")
    rig.attach_run_usage(lambda rid: ("run-x",) if rid == f"chit_m_t2--{A}" else ())   # 끝나지 않은 실행이 그 조합을 쓴다
    with pytest.raises(MatfitError) as e:
        rig.delete_method("chit_m_t2")
    assert e.value.code == ErrorCode.INVALID_INPUT and "run-x" in e.value.message
    rig.attach_run_usage(lambda rid: ())
    rig.delete_method("chit_m_t2")
    assert "chit_m_t2" not in rig.methods() and not (fx.root / "test_recipes" / "chit_m_t2").exists()
    assert rig.confirmed(f"chit_m_t2--{A}").recipe_hash == r.snapshot.recipe_hash
    with pytest.raises(MatfitError) as e:
        rig.method("chit_m_t2")
    assert e.value.code == ErrorCode.NOT_FOUND
    # 굽힘: 같은 ID의 예전 레시피 거절, 삭제 후 목록
    bend.save_method(_bend_method("bend_tmp", applies=()))
    assert bend.methods() == ("bend_m", "bend_tmp")
    bend.delete_method("bend_tmp")
    assert bend.methods() == ("bend_m",)
    issues = bend.method_issues("bend_m")
    assert not [i for i in issues if i.severity == "error"]
    n_files = sorted(p.relative_to(fx.root) for p in fx.root.rglob("*") if p.is_file())
    models = bend.preview_combo("bend_m", A)                       # 미리보기·생성은 쓰기 없음
    assert [mm.case.condition_id for mm in models] == ["bend_m:front", "bend_m:rear"]
    assert all(mm.mesh.ok for mm in models)
    assert rig.generate_combo("chit_m", B).ok
    assert sorted(p.relative_to(fx.root) for p in fx.root.rglob("*") if p.is_file()) == n_files
    bad = _bend_method("bend_bad", applies=("pkg_tiny",), conditions=(BendMethodCondition("front", "front"),
                                                                       BendMethodCondition("front", "rear")))
    with pytest.raises(MatfitError) as e:
        bend.save_method(bad)
    assert any(i.path == "conditions.front" for i in e.value.issues)
    bend.save_method(replace(bad, conditions=bad.conditions[:1]))
    assert any(i.path.startswith("applies_to.pkg_tiny.conditions.front.geometry") and i.severity == "error"
               for i in bend.method_issues("bend_bad"))


def test_combo_snapshot_method_id_checked_on_read(env):
    fx, app = env
    [r] = app.recipe_links.confirm_combos("bend", "bend_m", [A])
    rid, h = r.combo_id, r.snapshot.recipe_hash
    p = fx.root / snapshot_path(rid, h)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["method_id"] == "bend_m"
    data["method_id"] = "bend_x"                      # 해시 밖 칸이라 재해시로는 못 잡는다 → 조합 ID 검사
    raw = (json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    p.write_bytes(raw)
    ci = fx.root / confirmed_index_path(rid)
    rows = json.loads(ci.read_text(encoding="utf-8"))
    rows["confirmed"][0]["recipe_sha256"] = sha256_bytes(raw)
    ci.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_bend_recipe(app.project_service._files, rid, h)  # noqa: SLF001
    assert e.value.code == ErrorCode.HASH_MISMATCH
    [rc] = app.recipe_links.confirm_combos("rig", "chit_m", [A])
    files = app.project_service._files  # noqa: SLF001
    assert load_recipe(files, rc.combo_id, rc.snapshot.recipe_hash).method_id == "chit_m"

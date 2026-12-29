"""단계 18 D1 §6-3~6: 시험 레시피(방법) × PKG N:M 조합 — 상태(행·열), 확정·조건 사본·자동 연결, 컴파일러 조합 검사,
S9 조합 = 방법 확정 해시, 적용 PKG·삭제 거절, 조합 폴더의 v1 확정본 거절(단계 18 D3 §1.2). Mock 프로필·model_only
경로만(솔버 실행 없음).

프로젝트: 템플릿 `chit_impact`(PKG pkg_pop, 대역 시험기 chit_standin, 템플릿 방법 chit_rear_comp × pkg_pop 확정)
+ 두 번째 PKG pkg_pop2(emc만 두께가 다름). 조합 표 비교는 이 시험이 만든 방법만 본다.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application import project_templates as pt, rig_service
from ap_pkg_matfit.application.bend_recipes import (
    BendMethod, BendMethodCondition, confirmed_index_path, load_bend_recipe, setup_hash, snapshot_path,
)
from ap_pkg_matfit.application.bend_recipes import method_path as bend_method_path
from ap_pkg_matfit.application.recipe_combos import COMBO_STATES
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.application.rig_recipes import confirmed_hashes as rig_confirmed_hashes
from ap_pkg_matfit.application.rig_recipes import load_recipe
from ap_pkg_matfit.application.rig_recipes import method_path as rig_method_path
from ap_pkg_matfit.domain.chit_mesh import DEFAULT_ID_BASE
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.rig import IdUse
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
    """조합 표(템플릿 방법 chit_rear_comp 행은 뺀다)."""
    return {(s.method_id, s.package_id): (s.state, s.reason) for s in app.recipe_links.combo_table()
            if s.method_id != pt.CHIT_METHOD_ID}


def _thicker(app, pid: str, f: float = 1.5) -> PackageSpec:  # noqa: ANN001
    ps = app.project_service
    old = ps.load().package(pid)
    la = old.layers[1]
    ps.update_package(replace(old, layers=(old.layers[0], replace(la, thickness_mm=la.thickness_mm * f))))
    return old


def _add(app, case: CaseSpec) -> None:  # noqa: ANN001
    app.project_service.add_case(case, join_stages=False)


def _dataset(app, case_id: str) -> None:  # noqa: ANN001
    """반복 2개(같은 합성 F–δ, 끝에서 파손) 데이터셋: 레시피(recipe) 모드 컴파일의 관측 검사를 통과시킨다."""
    i = np.arange(21, dtype=np.float64)
    curves = [CurveSeries(i * 0.0625, np.where(i < 20, i * 2.5, 0.0), AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None,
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
    assert {f"chit_m--{A}", f"chit_m--{B}"} <= set(idx["recipes"]) and idx["methods"] == ["chit_m", pt.CHIT_METHOD_ID]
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
    assert ps.load().case("chit_25").test_recipe_id == pt.CHIT_COMBO_ID          # 다른 방법 조건 케이스는 그대로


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
    plain = replace(ps.load().case("chit_25"), condition_id=None)                 # 조건 없는 케이스 = 지금 status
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
                            ("k_free", "spec_b", None), ("k_relink", "spec_pop", "bend_m:front")):
        _add(app, CaseSpec(cid, spec, "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND,
                           condition_id=cond))
        _dataset(app, cid)
    ps.link_recipe("bend", ["k_plan"], rb.recipe_id, rb.recipe_hash)       # 조합 PKG B ≠ 계획 PKG A(시편 B)
    ps.link_recipe("bend", ["k_relink"], rb.recipe_id, rb.recipe_hash)     # 조합 PKG B ≠ 계획·시편 PKG A
    ps.link_recipe("bend", ["k_spec", "k_ok"], ra.recipe_id, ra.recipe_hash)   # k_spec: 시편 PKG B ≠ 조합 PKG A
    ps.link_recipe("bend", ["k_cond"], f"bend_m2--{A}")                     # 조건 방법 bend_m ≠ 조합 bend_m2
    rel = "recipes/combo_check.yaml"
    ps.save_recipe(rel, _RECIPE.replace("@CASES@", "k_plan, k_spec, k_cond, k_ok, k_free, k_relink"))
    issues = app.run_service.validate_recipe(rel)
    errs = {(i.path, i.message) for i in issues if i.severity == "error"}
    paths = {p for p, _ in errs}
    # 계획 PKG ≠ 조합 PKG는 오류 하나(연결 검사의 이슈 76 안내와 겹치지 않음): 시편이 조합 PKG면 계획 PKG를 바꾸라고
    plan = [i.message for i in issues if i.severity == "error" and i.path == "cases.k_plan.bend_recipe"]
    assert len(plan) == 1 and f"시험 레시피 bend_m--{B}는 패키지 {B}로 확정" in plan[0], plan
    assert f"계획 패키지를 {B}로 바꾸세요" in plan[0] and "다시 확정" not in plan[0] and "연결하세요" not in plan[0]
    # 시편이 계획 PKG면 그 PKG의 조합에 연결하라고(시편 오류를 따로 내지 않음)
    relink = [i.message for i in issues if i.severity == "error" and i.path == "cases.k_relink.bend_recipe"]
    assert len(relink) == 1 and f"≠ 계획·시편 spec_pop의 PKG {A}" in relink[0], relink
    assert f"이 PKG의 PKG별 시험 모델(bend_m--{A})에 반영하세요" in relink[0] and "계획 패키지를" not in relink[0]
    assert any(p == "cases.k_spec.bend_recipe" and f"≠ 시편 spec_b의 PKG {B}" in msg for p, msg in errs)
    assert any(p == "cases.k_cond.condition_id" and f"≠ 반영된 PKG별 시험 모델 bend_m2--{A}" in msg for p, msg in errs)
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


def test_compiler_combo_plan_package_follows_combo_chit(env):
    """PR 78(이슈 76) × 조합(CHIT): 조합 연결 케이스의 계획 PKG ≠ 조합 PKG는 `.test_recipe` 오류 하나(연결 검사의
    '계획 PKG를 바꾸라'와 조합 검사의 '다른 조합에 연결하라'가 겹치거나 엇갈리지 않음).
    4번 계획 PKG는 조합 PKG를 따른다."""
    fx, app = env
    links, ps = app.recipe_links, app.project_service
    _add(app, links.case_for_condition("rig", "chit_m", "c_b", "spec_b"))
    _add(app, links.case_for_condition("rig", "chit_m", "c_a", "spec_pop"))
    assert [r.error for r in links.confirm_combos("rig", "chit_m", [A, B])] == [None, None]
    m = ps.load()
    assert (m.case("c_b").test_recipe_id, m.case("c_a").test_recipe_id) == (f"chit_m--{B}", f"chit_m--{A}")
    assert links.plan_package(["c_b"]).package_id == B             # 계획 PKG는 조합 PKG를 따른다(이슈 76)
    text = (fx.root / fx.recipe_path).read_text(encoding="utf-8")
    assert f"package: {A}" in text
    rel = "recipes/combo_plan.yaml"

    def errors(cases: str, plan: str = A) -> list[tuple[str, str]]:
        ps.save_recipe(rel, re.sub(r"cases: \[[^\]]*\]", f"cases: [{cases}]", text)
                       .replace(f"package: {A}", f"package: {plan}"))
        return [(i.path, i.message) for i in app.run_service.validate_recipe(rel)
                if i.severity == "error" and i.path.startswith(("cases.c_a.", "cases.c_b."))]

    # 시편·조합 PKG B, 계획 PKG A → 계획 PKG를 B로 바꾸라는 오류 하나
    [(path, msg)] = errors("c_b")
    assert path == "cases.c_b.test_recipe"
    assert f"시험 레시피 chit_m--{B}는 패키지 {B}로 확정" in msg and f"계획 패키지를 {B}로 바꾸세요" in msg
    assert "재확정" not in msg and "연결하세요" not in msg
    assert errors("c_b", plan=B) == []                               # 계획 PKG를 맞추면 통과
    # 시편·계획 PKG A인데 조합 B에 연결 → 그 PKG의 조합에 연결하라는 오류 하나(+ 조건 조합 불일치)
    rb = app.rig_recipes.confirmed(f"chit_m--{B}")
    ps.link_recipe("rig", ["c_a"], rb.recipe_id, rb.recipe_hash)
    errs = errors("c_a")
    recipe = [msg for p, msg in errs if p == "cases.c_a.test_recipe"]
    assert len(recipe) == 1 and f"≠ 계획·시편 spec_pop의 PKG {A}" in recipe[0], errs
    assert f"이 PKG의 PKG별 시험 모델(chit_m--{A})에 반영하세요" in recipe[0] and "계획 패키지를" not in recipe[0]
    assert {p for p, _ in errs} == {"cases.c_a.test_recipe", "cases.c_a.condition_id"}


# ---------------------------------------------------------------- 6. S9·적용 PKG·삭제

def test_s9_combo_hash_equals_method_confirm_and_applies_guard(env):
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
    assert rig.confirm_combo("chit_m", B).recipe_hash == rb.recipe_hash   # S9 조합 해시 = 방법으로 확정한 해시
    assert link.for_package(rig, case, A)[1].recipe_hash == case.test_recipe_hash        # 같은 PKG는 그 확정본
    # 템플릿 방법 조합에 연결된 케이스도 같은 규칙(그 방법 × 설계안 PKG 조합)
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
    with pytest.raises(MatfitError) as e:                           # 이미 있는 방법(템플릿)과 같은 ID
        rig.new_method(pt.CHIT_METHOD_ID, "chit_standin", "compression", "rear")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert rig.copy_method("chit_m").method_id == "chit_m_t2"
    assert rig.copy_method("chit_m").method_id == "chit_m_t3"
    assert rig.methods() == ("chit_m", "chit_m_t2", "chit_m_t3", pt.CHIT_METHOD_ID)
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
    # 굽힘: 저장·삭제 후 목록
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


@pytest.mark.parametrize("kind,mid", [("bend", "bend_m"), ("rig", "chit_m")])
def test_library_ref_is_outside_hash_status_and_default_file_bytes(env, kind, mid):
    """라이브러리 버전 참조(단계 25 §3): 빈 값은 저장에서 빠지고, 있어도 확정 해시·조합 상태·확정본 파일은 그대로다."""
    fx, app = env
    links, svc = app.recipe_links, app.recipe_links.service(kind)
    path = fx.root / (bend_method_path(mid) if kind == "bend" else rig_method_path(mid))
    plain = path.read_bytes()
    assert b"library_ref" not in plain
    links.save_method(kind, svc.method(mid))
    assert path.read_bytes() == plain
    res = links.confirm_combos(kind, mid, [A, B])
    assert [r.error for r in res] == [None, None], res
    hashes = [r.snapshot.recipe_hash for r in res]
    before = [svc.combo_status(mid, p) for p in (A, B)]
    issues = svc.method_issues(mid)

    ref = "comp_rear@2:0123456789ab"
    links.save_method(kind, replace(svc.method(mid), library_ref=ref))
    assert svc.method(mid).library_ref == ref and [svc.combo_status(mid, p) for p in (A, B)] == before
    assert [s.state for s in before] == ["확정", "확정"] and svc.method_issues(mid) == issues
    again = links.confirm_combos(kind, mid, [A, B])
    assert [(r.error, r.snapshot.recipe_hash) for r in again] == [(None, h) for h in hashes]
    folder = path.parents[1] / f"{mid}--{A}"
    assert sorted(p.name for p in folder.iterdir()) == sorted([hashes[0][:12], "confirmed.json"])
    assert b"library_ref" not in (folder / hashes[0][:12] / "recipe.json").read_bytes()
    svc.set_applies_to(mid, [A])                                              # 적용 PKG를 바꿔도 참조는 남는다
    assert svc.method(mid).library_ref == ref
    links.save_method(kind, replace(svc.method(mid), library_ref="", applies_to=(A, B)))
    assert path.read_bytes() == plain


def test_library_ref_follows_method_copy_and_rig_setting_refresh(env):
    """방법 복사는 참조를 물려받고, 재확정이 시험기 설정 사본을 갱신해도 참조는 그대로다."""
    _fx, app = env
    links, rig = app.recipe_links, app.rig_recipes
    ref = "comp_rear@2:0123456789ab"
    links.save_method("rig", replace(rig.method("chit_m"), library_ref=ref))
    assert rig.copy_method("chit_m").library_ref == ref
    ifc = app.rigs.get("chit_standin").config.interface
    app.rigs.set_interface("chit_standin", replace(ifc, force=replace(ifc.force, sign=-ifc.force.sign)))
    [r] = links.confirm_combos("rig", "chit_m", [A])
    assert r.error is None and rig.method("chit_m").rig == app.rigs.get("chit_standin").config
    assert rig.method("chit_m").library_ref == ref


def test_draft_method_is_new_method_without_duplicate_check_and_packages(env):
    fx, app = env
    rig = app.rig_recipes
    files = sorted(p for p in fx.root.rglob("*") if p.is_file())
    for load, side in (("compression", "front"), ("compression", "rear"), ("bending", "front"), ("bending", "rear")):
        assert rig.draft_method("m1", "chit_standin", load, side) == rig.new_method("m1", "chit_standin", load, side)
    draft = rig.draft_method("chit_m", "chit_standin", "compression", "rear")   # 있는 ID도 된다(new_method는 거절)
    assert draft == replace(rig.method("chit_m"), applies_to=())
    with pytest.raises(MatfitError):
        rig.new_method("chit_m", "chit_standin", "compression", "rear")
    for args in (("m1", "chit_standin", "pull", "rear"), ("m1", "chit_standin", "bending", "side"),
                 ("m--1", "chit_standin", "bending", "rear")):
        with pytest.raises(MatfitError) as e:
            rig.draft_method(*args)
        assert e.value.code == ErrorCode.INVALID_INPUT
    assert sorted(p for p in fx.root.rglob("*") if p.is_file()) == files


def test_package_issues_of_unsaved_method_equal_method_issues_of_saved_one(env):
    """저장하지 않은 방법 × PKG 치수 검사 = 저장한 방법의 `method_issues`가 그 PKG에 다는 줄(글·경로·순서 그대로)."""
    _fx, app = env
    ps, bend, rig = app.project_service, app.bend_recipes, app.rig_recipes
    pkgs = {p: ps.load().package(p) for p in (A, "pkg_tiny")}
    b = _bend_method("bend_t", applies=tuple(pkgs))
    pcb = rig.method("chit_m").chit.pcb
    r0 = replace(rig.method("chit_m"), method_id="chit_t", applies_to=tuple(pkgs))
    r = replace(r0, chit=replace(r0.chit, pcb=replace(pcb, size_a_mm=10.0, size_b_mm=10.0)))
    for svc, m in ((bend, b), (rig, r)):
        got = {p: svc.package_issues(m, pkg) for p, pkg in pkgs.items()}
        assert m.method_id not in svc.methods()
        svc.save_method(m)
        rows = [i for i in svc.method_issues(m.method_id) if i.path.startswith("applies_to.")]
        assert rows == [i for p in pkgs for i in got[p]]
        assert any(i.severity == "error" for v in got.values() for i in v)
        assert all(i.path.startswith(f"applies_to.{p}.") and f"PKG {p}" in i.message for p, v in got.items() for i in v)
    assert bend.package_issues(b, pkgs[A]) == ()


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


# ---------------------------------------------------------------- 검증 지적 보완(단계 18 D1)

def _err(fn) -> MatfitError:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        fn()
    return e.value


def test_hyphen_method_ids_refused_and_downstream_split(env):
    """지적 1: '-'로 끝나는 방법 ID(`bz-` → 조합 `bz---pkg_pop`)는 어디서도 만들 수 없고, 방법 ID 안쪽 '-'는 자동 연결·
    컴파일 조합 검사·삭제 실행 검사가 조합을 바르게 나눈다."""
    _fx, app = env
    links, ps, bend, rig = app.recipe_links, app.project_service, app.bend_recipes, app.rig_recipes
    for fn in (lambda: bend.save_method(_bend_method("bz-", applies=(A,))),
               lambda: rig.new_method("bz-", "chit_standin", "compression", "rear"),
               lambda: rig.save_method(replace(rig.method("chit_m"), method_id="bz-", applies_to=())),
               lambda: rig.copy_method("chit_m", "chit_m-"),
               lambda: links.case_for_condition("bend", "bz-:front", "x", "spec_pop")):
        e = _err(fn)
        assert e.code == ErrorCode.INVALID_INPUT and e.issues[0].path == "method_id"
    assert "bz-" not in bend.methods() and "bz-" not in rig.methods()
    # 굽힘 `b-z`: 자동 연결(1) + 컴파일 조합 검사에 거짓 오류 없음(2)
    bend.save_method(_bend_method("b-z", applies=(A,)))
    _add(app, CaseSpec("h_b", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND,
                       condition_id="b-z:front"))
    _dataset(app, "h_b")
    [rb] = links.confirm_combos("bend", "b-z", [A])
    assert (rb.error, rb.combo_id, rb.linked) == (None, f"b-z--{A}", ("h_b",))
    rel = "recipes/combo_hyphen.yaml"
    ps.save_recipe(rel, _RECIPE.replace("@CASES@", "h_b"))
    assert not [i for i in app.run_service.validate_recipe(rel) if i.severity == "error"]
    # CHIT `c-x`: 자동 연결(1) + 삭제 때 그 조합을 쓰는 실행을 찾는다(3)
    rig.save_method(replace(rig.method("chit_m"), method_id="c-x", applies_to=(A,)))
    _add(app, links.case_for_condition("rig", "c-x", "h_c", "spec_pop"))
    [rc] = links.confirm_combos("rig", "c-x", [A])
    assert (rc.error, rc.combo_id, rc.linked) == (None, f"c-x--{A}", ("h_c",))
    ps.delete_case("h_c")
    rig.attach_run_usage(lambda rid: ("run-h",) if rid == f"c-x--{A}" else ())
    e = _err(lambda: rig.delete_method("c-x"))
    assert e.code == ErrorCode.INVALID_INPUT and "run-h" in e.message


def test_rig_config_change_reconfirm_refreshes_method(env):
    """지적 2: 시험기 설정을 바꾼 뒤 재확정하면 방법의 시험기 설정을 지금 설정으로 갱신·저장하고 새 확정본을 만든다
    (그 조합만 확정, 다른 조합은 그대로). 갱신할 수 없으면(시험기 없음) 같은 해시를 조용히 돌려주지 않고 오류."""
    _fx, app = env
    links, rig = app.recipe_links, app.rig_recipes
    files = app.project_service._files  # noqa: SLF001
    res = links.confirm_combos("rig", "chit_m", [A, B])
    assert [r.error for r in res] == [None, None]
    ha, hb = (r.snapshot.recipe_hash for r in res)
    rec = app.rigs.get("chit_standin")
    force = replace(rec.config.interface.force, contact="tip", entity_id=0, section_plane=())
    app.rigs.set_interface("chit_standin", replace(rec.config.interface, force=force))
    cur = app.rigs.get("chit_standin").config
    why = "시험기 설정(하중 채널)이 확정 때와 다르다"
    t = _table(app)
    assert (t[("chit_m", A)], t[("chit_m", B)]) == (("재확정 필요", why), ("재확정 필요", why))
    issues = rig.method_issues("chit_m")
    assert not [i for i in issues if i.severity == "error"]
    warn = [i for i in issues if i.path == "rig"]
    assert len(warn) == 1 and warn[0].severity == "warning" and why in warn[0].message
    [ra] = links.confirm_combos("rig", "chit_m", [A])
    assert ra.error is None and ra.snapshot.recipe_hash != ha and ra.snapshot.rig == cur
    assert rig.method("chit_m").rig == cur                                     # 방법 저장(시험기 설정 갱신)
    t = _table(app)
    assert t[("chit_m", A)] == ("확정", "") and t[("chit_m", B)] == ("재확정 필요", why)   # B는 그대로
    assert rig_confirmed_hashes(files, f"chit_m--{A}") == (ha, ra.snapshot.recipe_hash)
    assert rig_confirmed_hashes(files, f"chit_m--{B}") == (hb,)
    assert t[("bend_m", A)] == ("미확정", "")
    assert not [i for i in rig.method_issues("chit_m") if i.path == "rig"]     # 갱신했으니 경고 없음
    [again] = links.confirm_combos("rig", "chit_m", [A])                       # 바뀐 것 없음: 같은 해시
    assert again.error is None and again.snapshot.recipe_hash == ra.snapshot.recipe_hash
    # 시험기를 읽을 수 없으면 갱신할 수 없다 → 오류(사유에 시험기 ID)
    gone = replace(rig.method("chit_m"), rig=replace(cur, rig_id="gone_rig"))
    files.write_json_atomic(rig_method_path("chit_m"), gone, kind="rig_method")
    [rb] = links.confirm_combos("rig", "chit_m", [B])
    assert rb.snapshot is None and rb.error is not None and rb.error.code == ErrorCode.NOT_FOUND
    assert "gone_rig" in rb.error.message and "갱신할 수 없다" in rb.error.message
    assert rig_confirmed_hashes(files, f"chit_m--{B}") == (hb,)


@pytest.mark.parametrize("before_sets", [False, True])
def test_recipe_confirmed_before_base_fix_asks_for_reconfirm(tmp_path, monkeypatch, before_sets):
    """밑면 구속이 생기기 전이나 그 절점을 세트로 묶기 전(`before_sets`)에 확정한 조합: 확정본·해시는 그대로 읽히고, 표와 4번
    검사는 재확정을 알리고, 다시 확정하면 덱에 세트로 묶은 구속이 든다."""
    if before_sets:
        monkeypatch.setattr(rig_service, "free_set_ids", lambda _used, _n: ())
    else:
        monkeypatch.setattr(rig_service, "default_base_fix", lambda _m: ())
    fx = make_chit_project(tmp_path, datasets=False)
    old_app = fx.app()
    files = old_app.project_service._files  # noqa: SLF001
    rid = f"{pt.CHIT_METHOD_ID}--{A}"
    before = {p: p.read_bytes() for p in sorted((fx.root / "test_recipes").rglob("*")) if p.is_file()}
    (h0,) = rig_confirmed_hashes(files, rid)
    assert (b"*BOUNDARY_SPC" in files.read_bytes(f"test_recipes/{rid}/{h0[:12]}/rig_fixed.k")) == before_sets
    monkeypatch.undo()

    app = fx.app()
    why = "시험기 설정(밑면 고정)이 확정 때와 다르다"
    state = {(s.method_id, s.package_id): (s.state, s.reason) for s in app.recipe_links.combo_table()}
    assert state[(pt.CHIT_METHOD_ID, A)] == ("재확정 필요", why)
    old = load_recipe(files, rid, h0)
    assert old.rig.interface.base_sets == () and bool(old.rig.interface.base_fix) == before_sets
    assert {p: p.read_bytes() for p in before} == before
    linked = [c.case_id for c in app.project_service.load().cases if c.test_recipe_hash == h0]
    assert RECIPE_LINKS.get("rig").stale(app.recipe_links.env(), rid) == dict.fromkeys(linked, why)

    [res] = app.recipe_links.confirm_combos("rig", pt.CHIT_METHOD_ID, [A])
    assert res.error is None and res.snapshot.recipe_hash != h0
    base = f"test_recipes/{rid}/{res.snapshot.recipe_hash[:12]}"
    fixed = files.read_bytes(f"{base}/rig_fixed.k")
    assert fixed.count(b"*BOUNDARY_SPC_SET") == 1
    assert files.read_bytes(f"{base}/model.k") == files.read_bytes(f"test_recipes/{rid}/{h0[:12]}/model.k")   # 생성 파트는 그대로
    state = {(s.method_id, s.package_id): s.state for s in app.recipe_links.combo_table()}
    assert state[(pt.CHIT_METHOD_ID, A)] == "확정"


def test_reconfirm_failure_after_rig_refresh_names_default_reason(env, monkeypatch):
    """검증 지적(b): 방법의 시험기 설정 사본이 지금 설정과 다른데 `rig_config_change`가 사유를 못 찾는 경우(rig 원본 sha만
    다름)에 갱신한 설정으로 확정이 실패하면, 오류 앞에 method_issues 경고와 같은 기본 사유를 붙인다."""
    _fx, app = env
    rig = app.rig_recipes
    files = app.project_service._files  # noqa: SLF001
    m0 = rig.method("chit_m")
    stored = replace(m0, rig=replace(m0.rig, rig_sha256="0" * 64))              # 원본 sha만 다른 사본
    files.write_json_atomic(rig_method_path("chit_m"), stored, kind="rig_method")
    reason = f"시험기 {m0.rig.rig_id} 설정이 시험 레시피 저장 때와 다르다"
    [warn] = [i for i in rig.method_issues("chit_m") if i.path == "rig"]
    assert warn.severity == "warning" and warn.message.startswith(reason)

    def fail(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise MatfitError(ErrorCode.MESH_INVALID, "메쉬 검사 실패(시험)")
    monkeypatch.setattr(rig, "_confirm", fail)
    e = _err(lambda: rig.confirm_combo("chit_m", B))
    assert e.code == ErrorCode.MESH_INVALID
    assert e.message == f"{reason} — 지금 시험기 설정으로 PKG별 시험 모델 chit_m--{B}를 확정할 수 없다: 메쉬 검사 실패(시험)"
    assert rig.method("chit_m") == stored                                       # 실패하면 방법을 저장하지 않는다
    monkeypatch.undo()
    files.write_json_atomic(rig_method_path("chit_m"), m0, kind="rig_method")   # 갱신할 것 없음: 오류 그대로
    monkeypatch.setattr(rig, "_confirm", fail)
    assert _err(lambda: rig.confirm_combo("chit_m", B)).message == "메쉬 검사 실패(시험)"


def test_v1_snapshot_in_combo_folder_is_not_a_combo(env):
    """엄격한 판독(D3 §1.2): 조합 폴더의 확정본이 method_id 없는 v1 모양이면(손으로 옮겨 온 경우) 판독은 INVALID_STATE
    "조합 확정본이 아니다(v1 확정본)", 조합 상태는 재확정 필요 + 사유, 같은 해시 확정·컴파일은 그 오류로 막힌다.
    v1 프로젝트는 변환(`convert-v1`)으로만 연다 — 옛 레시피 충돌 검사는 없다."""
    fx, app = env
    links, bend = app.recipe_links, app.bend_recipes
    files = app.project_service._files  # noqa: SLF001
    [rb] = links.confirm_combos("bend", "bend_m", [A])
    rid, h = rb.combo_id, rb.snapshot.recipe_hash
    p = fx.root / snapshot_path(rid, h)
    data = json.loads(p.read_text(encoding="utf-8"))
    data.pop("method_id")
    raw = (json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    p.write_bytes(raw)
    ci = fx.root / confirmed_index_path(rid)
    ci.write_text(json.dumps({"confirmed": [{"recipe_hash": h, "recipe_sha256": sha256_bytes(raw)}]}),
                  encoding="utf-8")
    e = _err(lambda: load_bend_recipe(files, rid, h))
    assert e.code == ErrorCode.INVALID_STATE and f"PKG별 확정 모델이 아니다(v1 확정 모델): bend_recipes/{rid}/" in e.message
    st = bend.combo_status("bend_m", A)
    assert (st.state, st.recipe_hash) == ("재확정 필요", h) and "v1 확정 모델" in st.reason
    assert _err(lambda: bend.confirm_combo("bend_m", A)).code == ErrorCode.INVALID_STATE
    [rb2] = links.confirm_combos("bend", "bend_m", [A])
    assert rb2.snapshot is None and rb2.error.code == ErrorCode.INVALID_STATE and rb2.linked == ()
    bend.save_method(bend.method("bend_m"))                 # 방법 저장은 조합 폴더를 보지 않는다
    # CHIT 조합도 같다
    [rc] = links.confirm_combos("rig", "chit_m", [B])
    rp = fx.root / "test_recipes" / rc.combo_id / rc.snapshot.recipe_hash[:12] / "recipe.json"
    data = json.loads(rp.read_text(encoding="utf-8"))
    data["method_id"] = ""
    rp.write_text(json.dumps(data), encoding="utf-8")
    (rp.parent.parent / "confirmed.json").write_text(json.dumps({"confirmed": [
        {"recipe_hash": rc.snapshot.recipe_hash}]}), encoding="utf-8")
    e = _err(lambda: load_recipe(files, rc.combo_id, rc.snapshot.recipe_hash))
    assert e.code == ErrorCode.INVALID_STATE and "v1 확정 모델" in e.message
    st = app.rig_recipes.combo_status("chit_m", B)
    assert st.state == "재확정 필요" and "v1 확정 모델" in st.reason


def test_s9_combo_requests_method_ids_not_relocated_r0_ids(env):
    """지적 4: S9 조합 확정은 r0의 확정 ID(시험기 ID와 겹쳐 옮겨진 기저일 수 있다)가 아니라 방법 ID 기저(자동)를 요청한다
    → 그 PKG 조합을 방법으로 확정한 것과 해시가 같다(옮김이 PKG마다 다를 때도)."""
    _fx, app = env
    links, ps, rig = app.recipe_links, app.project_service, app.rig_recipes
    n = {p: len(rig.generate_combo("chit_m", p).mesh.nodes) for p in (A, B)}
    assert n[B] > n[A] + 100
    lo = DEFAULT_ID_BASE["node"] + (n[A] + n[B]) // 2       # B 메쉬 절점 범위만 이 시험기 절점과 겹친다

    class _Rigs:
        def __init__(self, inner) -> None:  # noqa: ANN001
            self._inner = inner

        def get(self, rig_id: str):  # noqa: ANN202
            rec = self._inner.get(rig_id)
            return replace(rec, model=replace(rec.model, id_use=(*rec.model.id_use, IdUse("node", lo, lo + 10, 11))))

        def __getattr__(self, name: str):  # noqa: ANN204
            return getattr(self._inner, name)

    rig._rigs = _Rigs(rig._rigs)  # noqa: SLF001 - 시험기 ID 사용 범위만 바꾼다
    _add(app, links.case_for_condition("rig", "chit_m", "c_b", "spec_b"))
    [rb] = links.confirm_combos("rig", "chit_m", [B])
    assert rb.error is None and rb.linked == ("c_b",)
    assert rb.snapshot.ids.node == 91_000_001                 # B는 시험기 ID와 겹쳐 옮겨졌다
    case = ps.load().case("c_b")
    _case_a, ra = RECIPE_LINKS.require("rig").for_package(rig, case, A)
    assert (ra.recipe_id, ra.method_id) == (f"chit_m--{A}", "chit_m")
    assert ra.ids.node == DEFAULT_ID_BASE["node"]             # A는 겹치지 않아 기본 기저(r0의 91000001이 아님)
    direct = rig.confirm_combo("chit_m", A)
    assert direct.ids == ra.ids and direct.recipe_hash == ra.recipe_hash


def test_orphan_method_json_guards(env, caplog):
    """지적 6: 목록에 없는 method.json(고아) — new_method·copy_method는 그 폴더를 밝혀 거절, save_method는 목록에 넣는다
    (경고 로그, 깨진 고아는 덮어씀)."""
    fx, app = env
    rig, bend = app.rig_recipes, app.bend_recipes
    files = app.project_service._files  # noqa: SLF001
    m0 = rig.method("chit_m")
    files.write_json_atomic(rig_method_path("chit_o"), replace(m0, method_id="chit_o", applies_to=(A,)),
                            kind="rig_method")
    assert "chit_o" not in rig.methods()
    for fn in (lambda: rig.new_method("chit_o", "chit_standin", "compression", "rear"),
               lambda: rig.copy_method("chit_m", "chit_o")):
        e = _err(fn)
        assert e.code == ErrorCode.INVALID_INPUT and "test_recipes/chit_o/" in e.message and "method.json" in e.message
    with caplog.at_level(logging.WARNING):
        rig.save_method(rig.method("chit_o"))
    assert "chit_o" in rig.methods() and rig.applies_to("chit_o") == (A,)
    assert any("test_recipes/chit_o/" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)
    files.write_json_atomic(bend_method_path("bend_o"), _bend_method("bend_o", applies=(A,)), kind="bend_method")
    files.write_json_atomic(bend_method_path("bend_p"), {"method_id": "bend_p"}, kind="bend_method")   # 깨진 고아
    assert bend.methods() == ("bend_m",)
    bend.save_method(_bend_method("bend_o", applies=(A,)))
    bend.save_method(_bend_method("bend_p", applies=()))
    assert bend.methods() == ("bend_m", "bend_o", "bend_p") and bend.applies_to("bend_p") == ()


def test_combo_table_unreadable_method_row_and_internal_error_logged(env, caplog, monkeypatch):
    """지적 5: 목록에 있는데 읽을 수 없는 방법은 조합 표에 사유가 있는 행으로 남고(상태는 Literal 안), 예기치 않은 예외는
    추적 정보를 로그에 남기면서 그 조합만 INTERNAL 오류가 된다."""
    _fx, app = env
    links = app.recipe_links
    files = app.project_service._files  # noqa: SLF001
    files.write_json_atomic(rig_method_path("chit_m"), {"method_id": "chit_m"}, kind="rig_method")
    rows = [s for s in links.combo_table() if s.method_id == "chit_m"]
    assert len(rows) == 1
    row = rows[0]
    assert (row.kind, row.package_id, row.combo_id, row.state, row.recipe_hash) == ("rig", "", "", "미확정", None)
    assert row.state in COMBO_STATES and "시험 레시피 chit_m을 읽을 수 없다" in row.reason
    assert {(s.method_id, s.package_id) for s in links.combo_table("bend")} == {("bend_m", A), ("bend_m", B)}

    def boom(method_id: str, package_id: str) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(app.bend_recipes, "confirm_combo", boom)
    with caplog.at_level(logging.ERROR, logger="ap_pkg_matfit.application.recipe_links"):
        res = links.confirm_combos("bend", "bend_m", [A, B])
    assert [r.error.code for r in res] == [ErrorCode.INTERNAL, ErrorCode.INTERNAL]
    assert "RuntimeError: boom" in res[0].error.message
    logged = [r for r in caplog.records if r.exc_info and f"bend_m--{A}" in r.getMessage()]
    assert logged and logged[0].exc_info[0] is RuntimeError

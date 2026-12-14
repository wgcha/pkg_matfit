"""단계 연결 끊김 수정(PR 1) 통합 시험: 화면·계획·실행 사이에서 값이 사라지거나 무시되던 경로."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.make_project import BASELINE, make_project, submit_and_run


def _model_e(root, run_id) -> dict[str, dict[str, float]]:
    """model_only 실행의 케이스별 재료 e(재료 키 → e)."""
    out: dict[str, dict[str, float]] = {}
    for d in (root / "runs" / run_id / "models").iterdir():
        case = json.loads((d / "model_summary.json").read_text(encoding="utf-8"))["case"]["case_id"]
        text = json.loads(json.loads((d / "material.json").read_text(encoding="utf-8"))["text"])
        out[case] = {m["title"]: m["fields"]["e"] for m in text["materials"]}
    return out


# ---------------------------------------------------------------- 5. 정적 Stage는 static_e

def test_resolve_rate_picks_static_or_dynamic_e():
    vals = ParameterSet.of({**BASELINE, "emc.dynamic_e": 3.5e4})
    e = lambda st: dict(next(m for m in st.materials if m.material == "emc").fields)["e"]  # noqa: E731
    assert e(PlasticErosion().resolve(vals, (), "static")) == BASELINE["emc.static_e"]
    assert e(PlasticErosion().resolve(vals, (), "dynamic")) == 3.5e4
    assert e(PlasticErosion().resolve(vals)) == 3.5e4          # 기본은 예전 동작(동적 우선)


def test_static_stage_deck_uses_static_e_even_with_dynamic_e(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    app.project_service.update_baseline({"emc.dynamic_e": 3.5e4})
    rid = submit_and_run(app, fx.recipe_path, "model_only", ("bend_a_front", "impact_a_30"))
    es = _model_e(fx.root, rid)
    assert es["bend_a_front"]["emc"] == BASELINE["emc.static_e"]
    assert es["impact_a_30"]["emc"] == 3.5e4


# ---------------------------------------------------------------- 7. 굽힘 하중 변경은 재확정 불필요

BENDS = ("bend_a_front", "bend_a_rear")


def _bend_confirmed(tmp_path):
    fx = make_project(tmp_path, budgets=(4, 3))
    app = fx.app()
    r = app.bend_recipes.confirm("bend_std", fx.recipe_path, BENDS)
    app.project_service.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    return fx, app


def _set_load(app, case_id, **kv):
    ps = app.project_service
    c = ps.load().case(case_id)
    ld = dict(c.load)
    ld.update(kv)
    ps.update_case(replace(c, load=tuple(sorted(ld.items()))))


def _bend_errors(app, fx):
    return [i for i in app.run_service.validate_recipe(fx.recipe_path)
            if i.severity == "error" and "bend_recipe" in i.path]


def test_bend_load_change_keeps_recipe_valid(tmp_path):
    fx, app = _bend_confirmed(tmp_path)
    _set_load(app, "bend_a_front", velocity=50.0, end_time=0.03)
    assert app.bend_recipes.stale() == {}
    assert _bend_errors(app, fx) == []
    # 지그 변경은 여전히 재확정 필요
    app.project_service.set_jig_overrides(["bend_a_front"], {"support_span_mm": 9.0})
    assert "bend_a_front" in app.bend_recipes.stale()
    assert _bend_errors(app, fx)


def test_bend_recipe_confirmed_with_legacy_hash_stays_valid(tmp_path, monkeypatch):
    """예전(하중 포함) 설정 해시로 확정한 레시피도 조건이 같거나 하중만 바뀌면 유효하다."""
    from ap_pkg_matfit.application import bend_recipes as br

    fx = make_project(tmp_path, budgets=(4, 3))
    app = fx.app()
    with monkeypatch.context() as mp:
        mp.setattr(br, "setup_hash", br.legacy_setup_hash)
        r = app.bend_recipes.confirm("bend_std", fx.recipe_path, BENDS)
    app.project_service.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    assert br.load_bend_recipe(app.project_service._files, "bend_std", r.recipe_hash).recipe_hash == r.recipe_hash
    assert app.bend_recipes.stale() == {}
    _set_load(app, "bend_a_rear", velocity=40.0)
    assert app.bend_recipes.stale() == {}
    assert _bend_errors(app, fx) == []
    app.project_service.set_jig_overrides(["bend_a_rear"], {"support_span_mm": 9.0})
    assert "bend_a_rear" in app.bend_recipes.stale()


# ---------------------------------------------------------------- 1. 케이스 역할(피팅/검증)

def test_role_validation_cases_get_validation_stage_without_recipe_block(tmp_path):
    from ap_pkg_matfit.application.run_service import RunRequest

    fx = make_project(tmp_path, n_cases=1, budgets=(2, 2), validation=False)
    app = fx.app()
    plan = app.run_service._compile(RunRequest("recipe", fx.recipe_path))[3]
    v = [s for s in plan.stages if s.kind == "validate"]
    assert len(v) == 1 and {c.case_id for c in v[0].cases} == {"drop_a", "drop_b"}
    assert [cs.set_id for cs in plan.comparison_sets] == ["role.impact.compact@1"]
    assert plan.validation_required is False
    rid = submit_and_run(app, fx.recipe_path)
    assert str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings")
    rank = json.loads((fx.root / "runs" / rid / "results/validation/rank_summary.json").read_text(encoding="utf-8"))
    assert rank["rank_summaries"][0]["set_id"] == "role.impact.compact@1"
    assert rank["rank_summaries"][0]["status"] == "evaluated"      # 두 시편 순위 비교됨


def test_validation_case_in_fit_stage_warns_and_is_not_revalidated(tmp_path):
    from ap_pkg_matfit.application.run_service import RunRequest

    fx = make_project(tmp_path, n_cases=1, budgets=(2, 2), validation=False)
    app = fx.app()
    ps = app.project_service
    ps.update_case(replace(ps.load().case("bend_a_front"), role="validation"))
    issues = app.run_service.validate_recipe(fx.recipe_path)
    w = [i for i in issues if i.severity == "warning" and "bend_a_front" in i.message and "검증 역할" in i.message]
    assert w, issues
    plan = app.run_service._compile(RunRequest("recipe", fx.recipe_path))[3]
    v = next(s for s in plan.stages if s.kind == "validate")
    assert "bend_a_front" not in {c.case_id for c in v.cases}     # 피팅에 쓴 케이스는 검증에 다시 넣지 않는다


def test_validation_case_without_data_is_dropped_with_warning(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=(2, 2), validation=False)
    app = fx.app()
    ps = app.project_service
    ps.update_case(replace(ps.load().case("drop_b"), dataset_id=None))
    issues = app.run_service.validate_recipe(fx.recipe_path)
    assert not [i for i in issues if i.severity == "error"], issues
    assert any(i.severity == "warning" and "drop_b" in i.message for i in issues)


# ---------------------------------------------------------------- 8. PKG 여러 개

def _two_packages(app):
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    from ap_pkg_matfit.domain.specimens import Specimen

    ps = app.project_service
    ps.update_package(PackageSpec("pkg_b", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("cu", 0.1, "cu"))))
    m = ps.load()
    ps.save(replace(m, specimens=m.specimens + (Specimen("spec_b2", "pkg_b"),)))


def test_fit_key_candidates_limited_to_recipe_package(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    _two_packages(app)
    allk = {o.key for o in app.project_service.fit_key_options("static")}
    mine = {o.key for o in app.project_service.fit_key_options("static", "pkg_a")}
    assert "cu.static_e" in allk and "cu.static_e" not in mine and "emc.static_e" in mine


def test_case_of_other_package_is_flagged(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    _two_packages(app)
    ps = app.project_service
    ps.update_case(replace(ps.load().case("bend_a_rear"), specimen_id="spec_b2"))
    ws = [i for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity == "warning"]
    assert any("bend_a_rear" in i.message and "pkg_b" in i.message for i in ws), ws


# ---------------------------------------------------------------- 9. 실행에서 실패하거나 효과 없는 피팅 키

def _set_stage_keys(app, fx, old: str, new: str) -> None:
    text = (fx.root / fx.recipe_path).read_text(encoding="utf-8")
    assert old in text
    app.project_service.save_recipe(fx.recipe_path, text.replace(old, new))


def test_hardening_material_sigma_y_key_grayed_and_compile_error(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    app.project_service.update_baseline({"emc.swift_k": 300.0, "emc.swift_e0": 0.01, "emc.swift_n": 0.2})
    o = {x.key: x for x in app.project_service.fit_key_options("static")}
    assert not o["emc.sigma_y"].enabled and "Swift" in o["emc.sigma_y"].reason
    assert not o["emc.etan"].enabled
    assert o["die.sigma_y"].enabled and o["emc.static_e"].enabled
    _set_stage_keys(app, fx, "material_keys: [die.static_e, emc.static_e]",
                    "material_keys: [die.static_e, emc.static_e, emc.sigma_y]")
    errs = [i for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity == "error"]
    assert any("emc.sigma_y" in i.message for i in errs), errs


def test_plastic_mode_erosion_key_grayed_and_compile_error(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    ps = app.project_service
    ps.update_baseline({"emc.sigma_y": 500.0})
    pkg = ps.load().packages[0]
    ps.update_package(replace(pkg, layers=tuple(replace(la, material_model="plastic") if la.material == "emc" else la
                                                for la in pkg.layers)))
    o = {x.key: x for x in ps.fit_key_options("dynamic")}
    assert not o["emc.tens_strain"].enabled and "plastic" in o["emc.tens_strain"].reason
    assert o["emc.dynamic_e"].enabled
    _set_stage_keys(app, fx, "material_keys: [emc.dynamic_e]", "material_keys: [emc.dynamic_e, emc.tens_strain]")
    errs = [i for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity == "error"]
    assert any("emc.tens_strain" in i.message for i in errs), errs


# ---------------------------------------------------------------- 3·4. CHIT 방향·시험기 설정

def _chit(tmp_path, datasets=True):
    from tests.fixtures.chit_project import make_chit_project

    fx = make_chit_project(tmp_path, datasets=datasets)
    return fx, fx.app()


def test_chit_rig_interface_change_after_confirm_is_stale_and_compile_error(tmp_path):
    fx, app = _chit(tmp_path)
    c = next(c for c in app.project_service.load().cases if c.test_id == "impact.chit@1")
    r = app.rig_recipes.confirmed(c.test_recipe_id)
    assert app.rig_recipes.stale_cases() == ()
    rec = app.rigs.get(r.rig.rig_id)
    force = replace(rec.config.interface.force, contact="tip", entity_id=0, section_plane=())
    app.rigs.set_interface(rec.model.rig_id, replace(rec.config.interface, force=force))
    assert c.case_id in app.rig_recipes.stale_cases()
    errs = [i for i in app.run_service.validate_recipe(fx.recipe_path, None, False) if i.severity == "error"]
    assert any("시험기 설정" in i.message and "하중 채널" in i.message for i in errs), errs
    app.rigs.set_interface(rec.model.rig_id, rec.config.interface)       # 되돌리면 다시 유효
    assert app.rig_recipes.stale_cases() == ()


def test_chit_front_recipe_link_sets_orientation_and_end_time(tmp_path):
    fx, app = _chit(tmp_path)
    ps = app.project_service
    r0 = app.rig_recipes.confirmed("chit_rear_comp")
    d = app.rig_recipes.new_draft("chit_front_comp", r0.rig.rig_id, r0.package.package_id, "compression", "front")
    app.rig_recipes.save_draft(d)
    r = app.rig_recipes.confirm("chit_front_comp")
    ps.update_case(replace(ps.load().case("chit_25"),
                           load=tuple(sorted({**dict(ps.load().case("chit_25").load), "end_time": 1.0}.items()))))
    ps.link_rig_recipe(["chit_25"], r.recipe_id, r.recipe_hash)
    c = ps.load().case("chit_25")
    assert c.orientation == "front"
    assert dict(c.load)["end_time"] != 1.0                   # 데이터가 있으면 새 레시피 간극으로 다시 계산
    errs = [i for i in app.run_service.validate_recipe(fx.recipe_path, None, False)
            if i.severity == "error" and "chit_25" in i.path]
    assert errs == [], errs


def test_chit_autolink_takes_unlinked_case_of_side_without_recipe(tmp_path):
    from ap_pkg_matfit.application import project_templates as pt

    fx, app = _chit(tmp_path, datasets=False)
    ps = app.project_service
    r0 = app.rig_recipes.confirmed("chit_rear_comp")
    m = ps.load()     # 모든 chit 케이스를 미연결 + front로(3단계에서 front로 만든 경우)
    ps.save(replace(m, cases=tuple(replace(c, test_recipe_id=None, test_recipe_hash=None, orientation="front")
                                   if c.case_id in pt.CHIT_CASE_IDS else c for c in m.cases)))
    moved = app.rig_recipes.autolink(r0)                     # front 확정 레시피가 없으니 rear 레시피에 연결
    assert set(moved) == set(pt.CHIT_CASE_IDS)
    assert {ps.load().case(cid).orientation for cid in moved} == {"rear"}


# ---------------------------------------------------------------- 12. 굽힘 형상 검사는 실행 전에

def test_bend_geometry_invalid_is_compile_error_and_reported_on_save(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    ps = app.project_service
    assert ps.case_geometry_issues("bend_a_front") == ()
    ps.update_case(replace(ps.load().case("bend_a_front"), bend_line="along_length"))  # span > PKG 폭
    assert any("span" in i.message for i in ps.case_geometry_issues("bend_a_front"))
    errs = [i for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity == "error"]
    assert any("bend_a_front" in i.message and ".geometry." in i.path for i in errs), errs


# ---------------------------------------------------------------- 14. 산포 대표 케이스 구분

def test_representative_tag_needs_scatter_source(tmp_path):
    from ap_pkg_matfit.application.scatter_service import representative_tag

    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    ps = app.project_service
    ps.copy_case("bend_a_front", "bend_a_front_p05")
    ps.copy_case("bend_a_front", "bend_a_front_p10")      # 굽힘 위치 조건 복사본 같은 이름(산포 출처 없음)
    curves = ps.dataset_curves("bend_a_front")
    ps.register_curves("bend_a_front_p05", curves[:1],
                       import_meta={"scatter": {"source_case": "bend_a_front", "quantile": 0.05}})
    ids = [c.case_id for c in ps.load().cases]
    assert representative_tag("bend_a_front_p05", ids, app.scatter.source_of) == "p05"
    assert representative_tag("bend_a_front_p10", ids, app.scatter.source_of) is None
    assert representative_tag("bend_a_front_p10", ids) == "p10"          # 이름만 보면 대표로 보인다


# ---------------------------------------------------------------- 13. 복제 케이스의 원본 데이터 공유

def test_copied_case_shares_data_until_own_data_registered(tmp_path):
    from ap_pkg_matfit.application import curve_table as ct

    fx = make_project(tmp_path, budgets=(2, 2))
    ps = fx.app().project_service
    orig = ps.load().case("bend_a_front").dataset_id
    n_orig = len(ps.dataset_curves("bend_a_front"))
    ps.copy_case("bend_a_front", "bend_a_front_p2")
    assert ps.dataset_shared_from("bend_a_front_p2") == "bend_a_front"
    assert ps.dataset_shared_from("bend_a_front") is None
    x = [0.01 * i for i in range(40)]
    src = tmp_path / "own.csv"
    src.write_text("disp,load\n" + "".join(f"{a},{1000.0 * a}\n" for a in x), encoding="utf-8")
    mp = ct.TableMapping("disp", "load", "displacement", "mm", "N")
    obs = ps.import_table([src], mp, "bend_a_front_p2", end_indices=(39,), update_end_time=False, append=True)
    assert len(ps.dataset_curves("bend_a_front_p2")) == 1             # 원본 곡선에 덧붙이지 않았다
    assert ps.dataset_shared_from("bend_a_front_p2") is None and obs.dataset_id != orig
    assert ps.load().case("bend_a_front").dataset_id == orig and len(ps.dataset_curves("bend_a_front")) == n_orig

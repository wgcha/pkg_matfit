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

    fx = make_project(tmp_path, n_cases=1, budgets=(4, 3), validation=False)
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


def test_role_validation_rank_pairs_are_labelled_by_case_on_one_specimen(tmp_path):
    from ap_pkg_matfit.application.run_service import RunRequest

    fx = make_project(tmp_path, n_cases=1, budgets=(4, 3), validation=False)
    app = fx.app()
    ps = app.project_service
    m = ps.load()                                     # 3단계 기본: 모든 케이스가 첫 시편에
    ps.save(replace(m, cases=tuple(replace(c, specimen_id=m.cases[0].specimen_id) for c in m.cases)))
    plan = app.run_service._compile(RunRequest("recipe", fx.recipe_path))[3]   # noqa: SLF001
    assert [[e.specimen_id for e in cs.entries] for cs in plan.comparison_sets] == [["drop_a", "drop_b"]]
    rid = submit_and_run(app, fx.recipe_path)
    rank = json.loads((fx.root / "runs" / rid / "results/validation/rank_summary.json").read_text(encoding="utf-8"))
    pairs = rank["rank_summaries"][0]["pairs"]
    assert [(p["a"], p["b"]) for p in pairs] == [("drop_a", "drop_b")]          # 'spec_a vs spec_a'가 아니다
    assert rank["rank_summaries"][0]["status"] == "evaluated"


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

    fx = make_chit_project(tmp_path, datasets=datasets, v1=True)   # 옛 레시피 API 시험(D3b에서 조합 API로)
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


def test_chit_autolink_leaves_other_side_case_unlinked_and_reports(tmp_path):
    from ap_pkg_matfit.application import project_templates as pt

    fx, app = _chit(tmp_path, datasets=False)
    ps = app.project_service
    r0 = app.rig_recipes.confirmed("chit_rear_comp")
    m = ps.load()     # 모든 chit 케이스를 미연결 + front로(3단계에서 front로 만든 경우)
    ps.save(replace(m, cases=tuple(replace(c, test_recipe_id=None, test_recipe_hash=None, orientation="front")
                                   if c.case_id in pt.CHIT_CASE_IDS else c for c in m.cases)))
    moved = app.rig_recipes.autolink(r0)                     # front 확정 레시피가 없어도 rear로 몰래 바꾸지 않는다
    assert moved == ()
    assert set(app.rig_recipes.last_unmatched) == set(pt.CHIT_CASE_IDS)
    for cid in pt.CHIT_CASE_IDS:
        c = ps.load().case(cid)
        assert c.orientation == "front" and c.test_recipe_id is None
    # front 레시피를 확정하면 그 케이스들이 연결되고 남은 미연결은 없다
    d = app.rig_recipes.new_draft("chit_front_comp", r0.rig.rig_id, r0.package.package_id, "compression", "front")
    app.rig_recipes.save_draft(d)
    r = app.rig_recipes.confirm("chit_front_comp")
    assert set(app.rig_recipes.autolink(r)) == set(pt.CHIT_CASE_IDS)
    assert app.rig_recipes.last_unmatched == ()
    assert {ps.load().case(cid).orientation for cid in pt.CHIT_CASE_IDS} == {"front"}


def test_chit_relink_keeps_user_set_end_time(tmp_path):
    fx, app = _chit(tmp_path)
    ps = app.project_service
    auto = dict(ps.load().case("chit_25").load)["end_time"]
    ps.set_end_time("chit_25", 5.0e-4)                       # 사용자가 직접 정한 종료 시간
    assert ps.load().case("chit_25").end_time_manual
    # 팁 간극을 바꿔 같은 레시피를 다시 확정(새 해시) → autolink가 다시 연결해도 직접 정한 값은 그대로
    draft = app.rig_recipes.draft("chit_rear_comp")
    tip = draft.chit.tip
    app.rig_recipes.save_draft(replace(draft, chit=replace(draft.chit, tip=replace(
        tip, initial_gap_mm=tip.initial_gap_mm * 2))))
    r1 = app.rig_recipes.confirm("chit_rear_comp")
    assert {"chit_25", "chit_32"} <= set(app.rig_recipes.autolink(r1))
    c25, c32 = ps.load().case("chit_25"), ps.load().case("chit_32")
    assert c25.test_recipe_hash == r1.recipe_hash and dict(c25.load)["end_time"] == 5.0e-4
    assert ps.last_end_time_kept == ("chit_25",)
    assert c32.test_recipe_hash == r1.recipe_hash and not c32.end_time_manual
    # 데이터 등록 등 자동 계산 호출도 직접 정한 값을 바꾸지 않는다
    assert ps.apply_auto_end_time("chit_25") == 5.0e-4
    # 비우면 자동으로 돌아가 새 간극으로 다시 계산
    ps.set_end_time("chit_25", None)
    c25 = ps.load().case("chit_25")
    assert not c25.end_time_manual and dict(c25.load)["end_time"] not in (5.0e-4, auto)
    with pytest.raises(MatfitError):
        ps.set_end_time("chit_25", -1.0)


def test_last_end_time_kept_is_reset_by_each_link(tmp_path):
    """`last_end_time_kept`는 마지막 연결 호출의 결과다: 종료 시간을 다시 계산하지 않는 굽힘 연결이나 실패한 호출 뒤에
    앞선 CHIT 연결의 케이스가 남으면 굽힘 확정 안내에 CHIT 케이스가 "직접 정한 종료 시간"으로 나온다."""
    fx, app = _chit(tmp_path)
    ps = app.project_service
    ps.set_end_time("chit_25", 5.0e-4)
    r = app.rig_recipes.confirmed("chit_rear_comp")
    ps.link_rig_recipe(["chit_25"], r.recipe_id, r.recipe_hash)
    assert ps.last_end_time_kept == ("chit_25",)
    with pytest.raises(MatfitError):
        ps.link_recipe("bend", ["chit_25"], None)            # 굽힘 케이스가 아니어서 거절
    assert ps.last_end_time_kept == ()
    bend = make_project(tmp_path / "bend", budgets=(2, 2))
    app2 = bend.app()
    ps2 = app2.project_service
    r2 = app2.bend_recipes.confirm("bend_std", bend.recipe_path, ("bend_a_front",))
    ps2.last_end_time_kept = ("chit_25",)                    # 같은 세션의 앞선 CHIT 연결 결과
    ps2.link_bend_recipe(["bend_a_front"], "bend_std", r2.recipe_hash)
    assert ps2.last_end_time_kept == ()


def test_end_time_manual_flag_is_omitted_by_default(tmp_path):
    from ap_pkg_matfit.domain.hashing import to_jsonable

    fx = make_project(tmp_path, budgets=(2, 2))
    ps = fx.app().project_service
    raw = json.loads((fx.root / "project.json").read_text(encoding="utf-8"))
    assert all("end_time_manual" not in c for c in raw["cases"])          # 예전 프로젝트·해시 불변
    assert "end_time_manual" not in to_jsonable(ps.load().case("bend_a_front"))
    ps.set_end_time("bend_a_front", 0.02)
    raw = json.loads((fx.root / "project.json").read_text(encoding="utf-8"))
    assert next(c for c in raw["cases"] if c["case_id"] == "bend_a_front")["end_time_manual"] is True


# ---------------------------------------------------------------- 12. 굽힘 형상 검사는 실행 전에

def test_bend_geometry_invalid_is_compile_error_and_reported_on_save(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    ps = app.project_service
    assert ps.case_geometry_issues("bend_a_front") == ()
    ps.update_case(replace(ps.load().case("bend_a_front"), bend_line="along_length"))  # span > PKG 폭
    assert any("스팬" in i.message for i in ps.case_geometry_issues("bend_a_front"))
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


def test_representative_tag_accepts_fractional_and_full_quantiles(tmp_path):
    from ap_pkg_matfit.application.scatter_service import representative_case_id, representative_tag

    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    ps = app.project_service
    curves = ps.dataset_curves("bend_a_front")
    for q in (0.025, 0.005, 1.0, 0.975):
        cid = representative_case_id("bend_a_front", q)
        ps.copy_case("bend_a_front", cid)
        ps.register_curves(cid, curves[:1], import_meta={"scatter": {"source_case": "bend_a_front", "quantile": q}})
    ps.copy_case("bend_a_front", "bend_a_front_p2_5x")                   # 태그 모양이 아님
    ps.copy_case("bend_a_front", "bend_a_front_p0_5_copy")
    ids = [c.case_id for c in ps.load().cases]
    src = app.scatter.source_of
    assert [representative_tag(f"bend_a_front_{t}", ids, src) for t in ("p2_5", "p0_5", "p100", "p97_5")] == \
        ["p2_5", "p0_5", "p100", "p97_5"]
    assert representative_tag("bend_a_front_p2_5x", ids, src) is None
    assert representative_tag("bend_a_front_p0_5_copy", ids, src) is None
    # 이름은 대표 모양이지만 산포 출처가 없는 복사본(굽힘 위치 조건 복사)은 대표가 아니다
    ps.copy_case("bend_a_front", "bend_a_front_p1_5")
    ids = [c.case_id for c in ps.load().cases]
    assert representative_tag("bend_a_front_p1_5", ids) == "p1_5"
    assert representative_tag("bend_a_front_p1_5", ids, src) is None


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


# ---------------------------------------------------------------- 2. 1. 환경 기본 프로필 → 템플릿 레시피(4번을 열지 않아도)

def test_default_profile_reaches_template_recipes_without_plan(tmp_path):
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.application.run_service import RunRequest
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from tests.fixtures.make_project import FakeClock, Sleeper

    root = tmp_path / "t"
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, "bending_3point", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    rel = "recipes/bending_3point.yaml"
    before = (root / rel).read_text(encoding="utf-8")
    pinned = before.replace("execution_profile: mock_test", "execution_profile: local_dyna_mpp  # 직접 고름")
    (root / "recipes" / "pinned.yaml").write_text(pinned, encoding="utf-8")
    assert app.run_service.profile_for(rel).profile_id == "mock_test"     # 레시피 값이 프로젝트 기본보다 앞선다

    app.project_service.set_default_profile("local_dyna")
    assert app.project_service.load().default_profile == "local_dyna"
    assert app.project_service.last_profile_retargets == (rel,)
    assert app.run_service.profile_for(rel).profile_id == "local_dyna"
    assert app.run_service._compile(RunRequest("model_only", rel))[2].profile_id == "local_dyna"  # noqa: SLF001
    after = (root / rel).read_text(encoding="utf-8")
    assert after == before.replace("execution_profile: mock_test", "execution_profile: local_dyna")  # 한 줄만
    assert app.run_service.profile_for("recipes/pinned.yaml").profile_id == "local_dyna_mpp"         # 직접 고른 값 유지
    assert "# 직접 고름" in (root / "recipes" / "pinned.yaml").read_text(encoding="utf-8")

    # 되돌리면 다시 따라간다(같은 값이면 아무것도 고치지 않음)
    app.project_service.set_default_profile("mock_test")
    assert app.run_service.profile_for(rel).profile_id == "mock_test"
    app.project_service.set_default_profile("mock_test")
    assert app.project_service.last_profile_retargets == ()


def test_retarget_profile_refs_handles_quoted_empty_and_json(tmp_path):
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.files.recipe_io import retarget_profile_refs

    (tmp_path / "recipes").mkdir()
    (tmp_path / "recipes" / "a.yaml").write_text("id: a\nexecution_profile: 'old'  # 템플릿\nstages: []\n",
                                                 encoding="utf-8")
    (tmp_path / "recipes" / "b.yaml").write_text('id: b\nexecution_profile: ""\nstages: []\n', encoding="utf-8")
    (tmp_path / "recipes" / "c.json").write_text('{"id": "c", "execution_profile": "old", "stages": []}',
                                                 encoding="utf-8")
    (tmp_path / "recipes" / "d.yaml").write_text("id: d\nexecution_profile: other\nstages: []\n", encoding="utf-8")
    done = retarget_profile_refs(LocalProjectFiles(tmp_path), "old", "new")
    assert done == ("recipes/a.yaml", "recipes/b.yaml", "recipes/c.json")
    assert (tmp_path / "recipes" / "a.yaml").read_text(encoding="utf-8") == \
        "id: a\nexecution_profile: new # 템플릿\nstages: []\n"
    assert "execution_profile: new" in (tmp_path / "recipes" / "b.yaml").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "recipes" / "c.json").read_text(encoding="utf-8"))["execution_profile"] == "new"
    assert "execution_profile: other" in (tmp_path / "recipes" / "d.yaml").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 5. 설계 스터디 굽힘도 static_e

def test_design_study_bending_uses_static_e_even_with_dynamic_e(tmp_path):
    from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant
    from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
    from tests.fixtures.cards import EMC, card_text, write_card_folder

    fx = make_project(tmp_path / "p", budgets=(2, 2))
    app = fx.app()
    app.project_service.update_baseline({"emc.dynamic_e": 3.5e4})    # 동적 E가 있어도 굽힘 카드 static_e를 써야 한다
    cards = {}
    for vid, e in (("v1", 1.5e4), ("v2", 3.0e4)):
        folder = write_card_folder(tmp_path / "dl" / vid, card_text({**EMC, "emc.static_e": e}), name=vid,
                                   materials={"emc": 1})
        cards[vid] = app.library.import_folder(str(folder)).card_id
    spec = DesignStudySpec(study_id="rate", test_id="bending.3point@1", case_ids=("bend_a_front",),
                           package_id="pkg_a", mesh_id="aligned_hexa_v1",
                           variants=tuple(DesignVariant(v, (c,)) for v, c in cards.items()),
                           metrics=("stiffness",), objective_id="bending_stiffness_v1", profile_id="mock_test")
    res = app.virtual_test_service.run_comparison(spec, FileProfileCatalog(fx.root).execution("mock_test"))
    assert [v.status for v in res.variants] == ["ok", "ok"]
    s1, s2 = (dict(v.cases[0].values)["stiffness"] for v in res.variants)
    assert s1 < s2                                                       # 카드 E 순서 = 강성 순서(동적 E 하나로 같아지지 않음)

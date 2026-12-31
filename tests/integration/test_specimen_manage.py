"""단계 41: PKG·시편 ID 바꾸기·복사·삭제(`SpecimenManager`). 적층 PKG, 가져온 PKG, 테이프·듀폰·압축 시편이 같은 규칙을 따른다.
값은 모두 예시 값이고 실제 LS-DYNA 실행은 없다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.compression_recipes import COMPRESSION_LINK
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.recipe_combos import split_combo
from ap_pkg_matfit.application.recipe_links import link_for
from ap_pkg_matfit.application.specimen_manage import new_id_problem
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.package_import import PartLink, package_store_dir
from ap_pkg_matfit.domain.specimen_library import SpecimenLink
from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
from tests.fixtures.chit_project import make_chit_project, register_truth
from tests.fixtures.combo_project import RECIPE_PATH, confirm_bend_method, make_combo_project, thicker
from tests.fixtures.compression import CYL, compression_registered, make_compression_project
from tests.fixtures.make_project import BASELINE, make_project, submit_and_run
from tests.fixtures.package_models import synthetic_package_bytes
from tests.fixtures.tape_impact import FRAME_A, make_impact_project, tape_impact_registered
from tests.fixtures.tape_shear import SHEAR_A, make_shear_project, tape_shear_registered
from tests.fixtures.tape_static import DCB, make_tape_project, write_tape_recipe

NEW = "renamed_1"
LINKS = {31: "die", 32: "emc"}


@pytest.fixture(autouse=True)
def _kinds():
    with compression_registered(), tape_impact_registered(), tape_shear_registered():
        yield


def _combos(app, package_id):
    """이 PKG·시편의 시험 모델 상태 {(종류, 방법): (상태, 해시, 케이스)}."""
    return {(s.kind, s.method_id): (s.state, s.recipe_hash, s.cases) for s in app.recipe_links.combo_table()
            if s.package_id == package_id}


def _same_but_id(before, after, old, new, names):
    """두 매니페스트가 ID와 케이스 이름(`names`) 말고는 같은가(케이스의 확정본 연결은 방법과 해시가 같은지)."""
    for a, b in zip(before.packages, after.packages, strict=True):
        assert b == (replace(a, package_id=new) if a.package_id == old else a)
    assert [(s.specimen_id, new if s.package_id == old else s.package_id) for s in before.specimens] == [
        (s.specimen_id, s.package_id) for s in after.specimens]
    for a, b in zip(before.cases, after.cases, strict=True):
        link = link_for(a)
        pair_a, pair_b = link.linked(a), link.linked(b)
        if pair_a and split_combo(pair_a[0])[1] == old:
            assert pair_b == (f"{split_combo(pair_a[0])[0]}--{new}", pair_a[1])
            b = link.with_link(b, *pair_a)
        assert b == replace(a, case_id=names.get(a.case_id, a.case_id))
    assert (after.baseline, after.search_bounds, after.material_cards) == (before.baseline, before.search_bounds, before.material_cards)


def _project(tmp_path, kind):
    """(프로젝트, 앱, 확정하고 케이스에 이은 PKG·시편)."""
    if kind == "layered":
        fx = make_combo_project(tmp_path)
        app = fx.app()
        confirm_bend_method(app)
        return fx, app, "pkg_a"
    if kind == "tape":
        return *make_tape_project(tmp_path), DCB
    if kind == "frame":
        return *make_impact_project(tmp_path), FRAME_A
    if kind == "shear":
        return *make_shear_project(tmp_path), SHEAR_A
    return *make_compression_project(tmp_path), CYL


@pytest.mark.parametrize("kind", ["layered", "tape", "frame", "shear", "compression"])
def test_rename_keeps_confirmed_models_and_cases_of_every_kind(tmp_path, kind):
    fx, app, old = _project(tmp_path, kind)
    before, combos = app.project_service.load(), _combos(app, old)
    assert combos and all(state == "확정" for state, _h, _c in combos.values())
    used = app.specimens.usage(old)
    assert used.cases and used.methods and used.noun == ("PKG" if kind == "layered" else "시편")

    done = app.specimens.change_id(old, NEW)

    names = dict(done.cases)
    assert done.unlinked == () and all(cid.startswith(old) and new == cid.replace(old, NEW) for cid, new in names.items())
    app = fx.app()                                                                  # 새로 연 앱도 같다
    _same_but_id(before, app.project_service.load(), old, NEW, names)
    assert _combos(app, old) == {} and _combos(app, NEW) == {
        key: (state, h, tuple(names.get(c, c) for c in cases)) for key, (state, h, cases) in combos.items()}
    assert app.recipe_links.stale() == {}
    for case in app.project_service.load().cases:                                   # 케이스가 가리키는 확정본을 끝까지 읽을 수 있다
        link = link_for(case)
        assert link.load(app.project_files, *link.linked(case)).recipe_hash == link.linked(case)[1]
    assert app.specimens.usage(NEW).methods == used.methods


def _chit_imported(tmp_path):
    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    pkg = app.packages.import_package(synthetic_package_bytes("a"), "imp_a", name="synthetic_a.k")
    app.packages.set_links("imp_a", [PartLink(p.pid, "link", LINKS[p.pid]) if p.pid in LINKS else PartLink(p.pid, "keep", "")
                                     for p in pkg.imported.parts])
    app.recipe_links.save_method("rig", app.rig_recipes.new_method("imp_rear", "chit_standin", "compression", "rear",
                                                                   applies_to=("imp_a",)))
    app.rig_recipes.confirm_combo("imp_rear", "imp_a")
    svc = app.recipe_links.service(COMPRESSION_LINK.kind)
    svc.save_method(svc.new_method("comp_std", ("imp_a",)))
    svc.confirm_combo("comp_std", "imp_a")
    return fx, app


def test_rename_imported_package_carries_the_source_and_still_solves(tmp_path):
    """가져온 PKG는 원본 보관 폴더도 새 ID로 따라간다. 확정한 모델의 메쉬가 그대로여서 실행까지 된다."""
    fx, app = _chit_imported(tmp_path)
    for cid in ("chit_25", "chit_32"):
        app.recipe_links.assign_case(cid, "imp_rear", "imp_a")
    register_truth(app)
    plan = fx.root / fx.recipe_path
    plan.write_text(plan.read_text(encoding="utf-8").replace("package: pkg_pop", "package: imp_a")
                    + "# 손으로 적은 메모\n", encoding="utf-8")
    sha = app.project_service.load().package("imp_a").imported.source_sha256
    combos = _combos(app, "imp_a")
    assert {k[0] for k in combos} == {"rig", "compression"} and all(v[0] == "확정" for v in combos.values())
    commented = plan.read_text(encoding="utf-8")

    app.specimens.change_id("imp_a", NEW)

    app = fx.app()
    assert _combos(app, NEW) == combos
    assert plan.read_text(encoding="utf-8") == commented.replace("imp_a", NEW)
    for name in ("package.k", "mesh.npz", "model.json"):
        a, b = (fx.root / package_store_dir(p, sha) / name for p in ("imp_a", NEW))
        assert a.read_bytes() == b.read_bytes()
    assert not [i for i in app.run_service.validate_recipe(fx.recipe_path, None) if i.severity == "error"]
    run = submit_and_run(app, fx.recipe_path, mode="model_only")
    assert app.run_service.status(run).status == RunStatus.SUCCEEDED
    (preview,) = [r.snapshot for r in app.recipe_links.confirm_snapshots("compression", "comp_std", [NEW])]
    assert preview.recipe_hash == combos[("compression", "comp_std")][1]              # 다시 확정해도 같은 확정본(메쉬 지문까지)


def test_rename_follows_plan_study_library_link_and_unlinks_what_it_cannot_read(tmp_path):
    fx = make_combo_project(tmp_path)
    app = fx.app()
    recipe = confirm_bend_method(app, packages=("pkg_a", "pkg_b"))
    app.project_service.set_library_link(SpecimenLink("pkg_a", "lib_x@1:0123456789ab", (("emc", "emc_2"),)))
    app.verify.save_study(VerifyStudy((VerifyVariant("v1", "기본", "pkg_a"), VerifyVariant("v2", "두꺼움", "pkg_b")), ("bend_a_front",)))
    used = app.specimens.usage("pkg_a")
    assert (used.cases, used.plans, used.variants) == (("bend_a_front", "bend_a_rear"), (RECIPE_PATH.split("/")[-1],), ("기본",))
    assert used.methods == (("3점굽힘", "bend_std"),)

    assert app.specimens.change_id("pkg_a", NEW).unlinked == ()
    m = app.project_service.load()
    assert m.library_link(NEW) == SpecimenLink(NEW, "lib_x@1:0123456789ab", (("emc", "emc_2"),)) and m.library_link("pkg_a") is None
    assert [v.package_id for v in app.verify.load_study().variants] == [NEW, "pkg_b"]
    assert f"package: {NEW}\n" in (fx.root / RECIPE_PATH).read_text(encoding="utf-8")
    assert app.recipe_links.service("bend").applies_to("bend_std") == (NEW, "pkg_b")

    for p in (fx.root / "bend_recipes" / f"bend_std--{NEW}").rglob("recipe.json"):    # 확정본이 망가진 뒤 다시 바꾸면
        p.write_text(p.read_text(encoding="utf-8").replace(recipe.recipe_hash, "0" * 64), encoding="utf-8")
    assert app.specimens.change_id(NEW, "pkg_a").unlinked == ()                          # 옛 이름의 확정본이 남아 있어 이어 쓴다
    for p in (fx.root / "bend_recipes" / "bend_std--pkg_a").rglob("recipe.json"):
        p.write_text("{", encoding="utf-8")
    assert app.specimens.change_id("pkg_a", "pkg_c").unlinked == ("bend_a_front", "bend_a_rear")
    assert all(link_for(c).linked(c) is None for c in app.project_service.load().cases)


# ---------------------------------------------------------------- 케이스 이름

def test_case_names_follow_the_package_id_everywhere(tmp_path):
    fx = make_combo_project(tmp_path, cases=False)
    app = fx.app()
    ps, links = app.project_service, app.recipe_links
    for cid, cond in (("front_pkg_a", "front"), ("front_pkg_a_l2", "front"), ("my_pkg_ab", "rear")):
        ps.add_case(links.case_for_condition("bend", f"bend_std:{cond}", cid, ps.specimen_for("pkg_a")))
    ps.add_case(links.case_for_condition("bend", "bend_std:front", "front_pkg_u", ps.specimen_for("pkg_b")))
    plan = fx.root / RECIPE_PATH
    head = "# 메모\n"
    plan.write_text(head + plan.read_text(encoding="utf-8"), encoding="utf-8")
    app.verify.save_study(VerifyStudy((VerifyVariant("v1", "기본", "pkg_a"),), ("front_pkg_a", "my_pkg_ab")))
    names = {"front_pkg_a": "front_pkg_u_l2", "front_pkg_a_l2": "front_pkg_u_l3"}      # pkg_b의 케이스가 먼저 쓰던 이름과 겹치면 번호
    assert app.specimens.case_names("pkg_a", "pkg_u") == names

    assert dict(app.specimens.change_id("pkg_a", "pkg_u").cases) == names

    assert [c.case_id for c in ps.load().cases] == ["front_pkg_u_l2", "front_pkg_u_l3", "my_pkg_ab", "front_pkg_u"]
    text = plan.read_text(encoding="utf-8")
    assert "pkg_a" not in text.replace("my_pkg_ab", "") and app.verify.load_study().case_ids == ("front_pkg_u_l2", "my_pkg_ab")

    plan.write_text(text + "# 끝 메모\n", encoding="utf-8")
    app.specimens.rename_case("my_pkg_ab", "rear_2")
    assert ps.load().case("rear_2").condition_id == "bend_std:rear" and app.verify.load_study().case_ids[1] == "rear_2"
    assert plan.read_text(encoding="utf-8") == text.replace("my_pkg_ab", "rear_2") + "# 끝 메모\n"
    before = _files(fx.root)
    for name, code in (("front_pkg_u", ErrorCode.INVALID_INPUT), ("한글", ErrorCode.INVALID_INPUT), ("", ErrorCode.INVALID_INPUT)):
        with pytest.raises(MatfitError) as e:
            app.specimens.rename_case("rear_2", name)
        assert e.value.code == code
    with pytest.raises(MatfitError) as e:
        app.specimens.rename_case("nope", "x")
    assert e.value.code == ErrorCode.NOT_FOUND and _files(fx.root) == before


def test_renamed_case_keeps_its_own_test_data(tmp_path):
    fx, app = make_tape_project(tmp_path)
    ps = app.project_service
    ps.copy_case("dcb_1", "dcb_copy")
    app.specimens.rename_case("dcb_1", "peel_1")
    assert ps.dataset_shared_from("peel_1") is None and ps.dataset_shared_from("dcb_copy") == "peel_1"
    assert ps.observation("peel_1").dataset_id == ps.observation("dcb_copy").dataset_id


def test_an_earlier_run_can_be_continued_after_the_names_changed(tmp_path):
    fx = make_project(tmp_path, budgets=(8, 8), true_params={**BASELINE, "die.dynamic_e": 1.75e5})
    app = fx.app()
    parent = submit_and_run(app, fx.recipe_path)
    (old,) = {p.package_id for p in app.project_service.load().packages}
    app.specimens.change_id(old, NEW)
    for case in app.project_service.load().cases:
        app.specimens.rename_case(case.case_id, f"case_{case.case_id}")
    last = app.run_service.continue_stages(parent)[-1].stage_id
    child = app.run_service.continue_run(parent, last)
    assert app.worker.run_once() == child
    assert app.run_service.status(child).status in (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)
    plan = json.loads((fx.root / "runs" / child / "snapshot" / "plan.json").read_bytes())["plan"]
    assert all(c["case_id"].startswith("case_") for st in plan["stages"] for c in st["cases"])


# ---------------------------------------------------------------- 되돌리기·복사·삭제

def _files(root):
    """프로젝트 설정 파일 → 내용(확정본·원본 폴더와 실행 기록은 뺀다)."""
    keep = [root / "project.json", root / "verify" / "study.json", *(root / "recipes").glob("*"),
            *(p for d in root.glob("*_recipes") for p in d.rglob("method.json"))]
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in keep if p.exists()}


@pytest.mark.parametrize("action", ["rename", "delete"])
def test_a_failure_in_the_middle_restores_every_file(tmp_path, monkeypatch, action):
    fx = make_combo_project(tmp_path)
    app = fx.app()
    confirm_bend_method(app, packages=("pkg_a", "pkg_b"))
    app.verify.save_study(VerifyStudy((VerifyVariant("v1", "기본", "pkg_a"),), ("bend_a_front",)))
    before = _files(fx.root)
    write = type(app.project_files).write_json_atomic

    def broken(self, rel, obj, kind):
        if kind == ("verify_study" if action == "rename" else "bend_method"):
            raise OSError("디스크가 가득 찼습니다")
        return write(self, rel, obj, kind)
    monkeypatch.setattr(type(app.project_files), "write_json_atomic", broken)
    with pytest.raises(OSError):
        app.specimens.change_id("pkg_a", NEW) if action == "rename" else app.specimens.delete("pkg_a", with_cases=True)
    assert _files(fx.root) == before
    assert app.recipe_links.combo_status("bend", "bend_std", "pkg_a").state == "확정"


def test_copy_makes_the_same_package_with_its_source_but_no_cases(tmp_path):
    fx, app = _chit_imported(tmp_path)
    src = app.project_service.load().package("imp_a")
    app.project_service.set_library_link(SpecimenLink("imp_a", "lib_x@1:0123456789ab"))
    assert app.specimens.copy("imp_a", "imp_b") == replace(src, package_id="imp_b")
    assert app.project_service.load().library_link("imp_b") is None and app.specimens.usage("imp_b").methods == ()
    assert app.packages.source(app.project_service.load().package("imp_b")) == app.packages.source(src)
    app.recipe_links.set_applies_to("rig", "imp_rear", ["imp_a", "imp_b"])
    (r,) = app.recipe_links.confirm_snapshots("rig", "imp_rear", ["imp_b"])              # 복사본으로도 확정된다
    assert r.error is None and r.snapshot.package.package_id == "imp_b"


@pytest.mark.parametrize("kind", ["layered", "tape", "frame", "compression"])
def test_delete_takes_cases_and_targets_along_but_only_when_asked(tmp_path, kind):
    fx, app, pid = _project(tmp_path, kind)
    before, used = app.project_service.load(), app.specimens.usage(pid)
    files = _files(fx.root)
    with pytest.raises(MatfitError) as e:
        app.specimens.delete(pid)
    assert e.value.code == ErrorCode.INVALID_INPUT and all(c in e.value.message for c in used.cases)
    assert _files(fx.root) == files

    assert app.specimens.delete(pid, with_cases=True) == used

    app = fx.app()
    m = app.project_service.load()
    assert m.package(pid) is None and {c.case_id for c in before.cases} - {c.case_id for c in m.cases} == set(used.cases)
    assert all(s.package_id != pid for s in m.specimens) and m.baseline == before.baseline
    links = app.recipe_links
    assert all(pid not in svc.applies_to(method) for svc in links.services.values() for method in svc.methods())
    assert all(s.state == "확정" for s in links.combo_table() if s.package_id != pid and s.cases)
    app.project_service.update_package(before.package(pid))                             # 같은 ID로 다시 만들 수 있다
    assert app.specimens.usage(pid).cases == ()


def test_delete_drops_the_cases_from_the_plan_and_reports_what_is_left(tmp_path):
    fx, app = make_tape_project(tmp_path)
    write_tape_recipe(fx.root)
    app.specimens.delete(DCB, with_cases=True)
    assert "cases: [enf_1]" in (fx.root / "recipes" / "tape.yaml").read_text(encoding="utf-8")
    assert "dcb_1" not in app.project_service.recipe_refs_note() or "tape" in app.project_service.recipe_refs_note()
    for p in [x.package_id for x in app.project_service.load().packages]:
        app.specimens.delete(p, with_cases=True)                                        # 마지막 것까지 지울 수 있다
    assert app.project_service.load().packages == () and app.project_service.load().cases == ()


@pytest.mark.parametrize("new, why", [("", "입력"), ("Pkg", "형식"), ("a" * 22, "21자"), ("pkg_b", "이미 있는"), ("con", "예약"),
                                      ("pkg_a", "이미 있는")])
def test_ids_that_cannot_be_used_are_refused_without_writing(tmp_path, new, why):
    fx = make_combo_project(tmp_path)
    app = fx.app()
    before = _files(fx.root)
    assert why in new_id_problem(new, {"pkg_a", "pkg_b"})
    for act in (app.specimens.check_rename, app.specimens.change_id, app.specimens.copy):
        with pytest.raises(MatfitError) as e:
            act("pkg_a", new)
        assert why in e.value.message
    with pytest.raises(MatfitError) as e:
        app.specimens.change_id("nope", "ok")
    assert e.value.code == ErrorCode.NOT_FOUND and _files(fx.root) == before


def test_rename_gives_an_id_to_a_package_saved_without_one(tmp_path):
    fx = make_combo_project(tmp_path, cases=False)
    app = fx.app()
    m = app.project_service.load()
    app.project_service.save(replace(m, packages=(replace(m.packages[0], package_id=""), m.packages[1]),
                                     specimens=(replace(m.specimens[0], package_id=""), m.specimens[1])))
    app.specimens.change_id("", NEW)
    m = app.project_service.load()
    assert [p.package_id for p in m.packages] == [NEW, "pkg_b"] and m.specimens[0].package_id == NEW


def test_out_of_date_model_stays_out_of_date_after_rename(tmp_path):
    fx = make_combo_project(tmp_path)
    app = fx.app()
    confirm_bend_method(app)
    thicker(app, "pkg_a")
    before = app.recipe_links.combo_status("bend", "bend_std", "pkg_a")
    app.specimens.change_id("pkg_a", NEW)
    after = app.recipe_links.combo_status("bend", "bend_std", NEW)
    assert (before.state, before.recipe_hash) == (after.state, after.recipe_hash) == ("재확정 필요", before.recipe_hash)


def test_a_renamed_case_and_a_copy_are_fitted_under_their_own_names(tmp_path):
    """시험 데이터에는 등록할 때의 케이스 이름이 남는다. 이름을 바꾼 케이스와 데이터를 함께 쓰는 복제 케이스도 자기 이름으로 평가한다."""
    fx, app = make_tape_project(tmp_path)
    app.project_service.copy_case("dcb_1", "dcb_copy")
    write_tape_recipe(fx.root, ("dcb_1", "dcb_copy", "enf_1"), evaluations=4)
    app.specimens.rename_case("dcb_1", "peel_1")
    run = submit_and_run(app, "recipes/tape.yaml")
    assert app.run_service.status(run).status in (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)
    (result,) = (fx.root / "runs" / run / "results").rglob("stage_result.json")
    best = json.loads(result.read_bytes())["candidates"][0]["evaluations"]
    assert [e["case_id"] for e in best] == ["peel_1", "dcb_copy", "enf_1"]

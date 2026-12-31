"""단계 40: 시편 라이브러리 서비스 — 등록·불러오기·상태·새 버전으로 바꾸기(PKG·블록 PKG·가져온 PKG·테이프·압축 시편).

프로젝트마다 폴더가 다르고 라이브러리 폴더만 같이 쓴다(= 같은 PC의 다른 프로젝트). 치수·값은 모두 예시다."""
from __future__ import annotations

import json
import shutil
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.specimen_library import SpecimenPick
from ap_pkg_matfit.application.specimen_library_builtin import builtin_specimens
from ap_pkg_matfit.domain.compression_spec import default_specimen
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (Layer, compression_package, frame_package, package_test_issue,
                                           tape_package)
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.package_import import ImportedPlacement, PartLink
from ap_pkg_matfit.domain.specimen_library import SpecimenLink, material_names, specimen_kind
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame
from tests.fixtures.combo_project import BEND_METHOD
from tests.fixtures.material_card_files import ERODING_C, JH1_H
from tests.fixtures.package_models import synthetic_package_bytes
from tests.fixtures.specimen_library import BLOCKS, PKG, VALUES, Pc, load, project_of, register


@pytest.fixture()
def pc(tmp_path) -> Pc:
    return Pc(tmp_path)


# ---------------------------------------------------------------- 기본 시편

def test_builtin_specimens_load_into_an_empty_project(pc):
    app = pc.project("p1")
    rows = app.specimen_library.specimens()
    assert [r.entry.recipe_id for r in rows] == [b["recipe_id"] for b in builtin_specimens()] and not any(r.error for r in rows)
    assert {r.entry.kind for r in rows} == {"layered", "dcb", "enf", "dupont", "cylinder", "box", "frustum"}
    assert not pc.lib.joinpath("specimens").exists()                   # 읽기만 하면 라이브러리에 아무것도 쓰지 않는다
    out = load(app, *(r.entry.recipe_id for r in rows))
    m = project_of(app)
    assert [p.package_id for p in m.packages] == [r.package_id for r in out] == [r.entry.recipe_id for r in rows]
    assert m.baseline.as_dict() == {}                                   # 기본 시편에는 재료 값이 없다
    assert {k.package_id for k in m.library_specimens} == {p.package_id for p in m.packages}
    assert app.specimen_library.status("dcb_basic").state == "same"
    # 테이프 시편 셋은 테이프 재료를 함께 쓰고, 전단용 프레임은 전단 시험에 쓸 수 있다
    tapes = [m.package(i) for i in ("dcb_basic", "enf_basic", "dupont_basic", "dupont_shear_basic")]
    assert {(p.tape or p.frame).tape_material for p in tapes} == {"tape"}
    assert package_test_issue(tapes[3], "tape.shear@1") is None
    assert [r.loaded for r in app.specimen_library.specimens(["dcb"])] == [("dcb_basic",)]


# ---------------------------------------------------------------- 등록 → 다른 프로젝트에서 불러오기

@pytest.mark.parametrize("package", [
    PKG, BLOCKS, tape_package("dcb", replace(default_coupon("dcb"), width_mm=20.0)),
    frame_package("dup", replace(new_frame(), panel_shift_b_mm=0.5)),
    compression_package("cone", replace(default_specimen("frustum"), height_mm=6.0))], ids=lambda p: p.package_id)
def test_specimen_round_trip_between_projects(pc, package):
    a = pc.project("a", package, values={f"{m}.static_e": 100.0 * (i + 1) for i, m in enumerate(material_names(package))})
    v = register(a, package.package_id, "std", note="첫 등록")
    assert (v.rev, v.note) == (1, "첫 등록")
    assert a.specimen_library.status(package.package_id).state == "same"      # 등록한 쪽도 그 버전에 연결된다
    b = pc.project("b")
    (got,) = load(b, "std")
    m = project_of(b)
    assert m.packages == (replace(package, package_id="std"),) == (got.package,)
    assert m.baseline == project_of(a).baseline
    assert m.library_specimens == (SpecimenLink("std", project_of(a).library_specimens[0].ref),)
    body = json.loads((pc.lib / "specimens" / "std" / "v0001.json").read_text(encoding="utf-8"))["body"]
    assert body["package"]["package_id"] == "" and set(body) == {"package", "materials"}


def test_register_keeps_only_the_specimen(pc):
    """탐색 범위·절대 한계·케이스·다른 PKG의 재료는 넣지 않는다."""
    a = pc.project("a", PKG, compression_package("cyl", default_specimen("cylinder")), values={**VALUES, "metal.static_e": 7e4})
    a.project_service.set_search_bounds([("die.static_e", 1e5, 2e5)])
    a.project_service.set_search_limits([("die.static_e", 9e4, None)])
    register(a, "pkg_a")
    text = (pc.lib / "specimens" / "pkg_a" / "v0001.json").read_text(encoding="utf-8")
    assert "metal" not in text and "200000" not in text and "90000" not in text
    assert [x.name for x in a.specimen_library.specimen("pkg_a").materials] == ["die", "emc"]


def test_imported_package_keeps_source_links_and_placement(pc):
    a = pc.project("a")
    pkg = a.packages.import_package(synthetic_package_bytes("a"), "imp", name="synthetic_a.k")
    links = {31: "die", 32: "emc"}
    a.packages.set_links("imp", [PartLink(p.pid, "link", links[p.pid]) if p.pid in links else PartLink(p.pid, "keep")
                                 for p in pkg.imported.parts])
    a.packages.set_placement("imp", ImportedPlacement(90, 0.5, 0.0))
    a.packages.set_material_mode("imp", "emc", "plastic")
    want = a.packages.get("imp")
    register(a, "imp")
    (blob,) = (pc.lib / "specimens" / "imp" / "files").iterdir()
    assert blob.name == f"{want.imported.source_sha256}.k" and blob.read_bytes() == synthetic_package_bytes("a")
    shutil.rmtree(pc.tmp / "a" / "inputs")                               # 등록한 프로젝트의 원본이 없어도 불러온다
    b = pc.project("b", PKG, values=VALUES)
    (got,) = load(b, "imp", rename_materials=True)                       # 값이 없는 라이브러리 재료는 이름을 바꾸지 않는다
    assert got.package == want
    assert b.packages.mesh("imp").nodes.shape[0] > 0 and b.packages.model("imp").parts
    # 이름을 바꿔 넣어도 연결·재료 칸·모델이 함께 바뀐다
    c = pc.project("c", tape_package("dcb", replace(default_coupon("dcb"), tape_material="emc")))
    (got,) = load(c, "imp")
    assert got.package.imported.link_of(32).material == "emc_2"
    assert [(la.name, la.material_model) for la in got.package.layers] == [("die", "auto"), ("emc_2", "plastic")]
    assert c.specimen_library.status("imp").state == "same"
    # 원본이 깨지면 이유를 알리고 프로젝트는 그대로다
    blob.write_bytes(b"*KEYWORD\n*END\n")
    before = pc.files(pc.tmp / "b")
    (bad,) = b.specimen_library.load([SpecimenPick("imp")])
    assert "원본 파일이 등록 때와 다릅니다" in bad.error and pc.files(pc.tmp / "b") == before


# ---------------------------------------------------------------- 재료 규칙

def test_material_values_of_the_project_are_kept_by_default(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b", replace(PKG, package_id="mine"), values={**VALUES, "emc.static_e": 2.5e4})
    (plan,) = b.specimen_library.plan_load([SpecimenPick("std")])
    die, emc = plan.materials
    assert (die.action, emc.action, emc.use) == ("same", "keep", "emc")
    assert [(c.path, c.old, c.new) for c in emc.changes] == [("materials.emc.static_e", 2.5e4, 2.0e4)]
    load(b, "std")
    m = project_of(b)
    assert m.baseline.as_dict()["emc.static_e"] == 2.5e4 and [p.package_id for p in m.packages] == ["mine", "std"]
    st = b.specimen_library.status("std")
    assert st.state == "same" and [c.path for c in st.material_changes] == ["materials.emc.static_e"]


def test_material_can_come_under_a_new_name(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b", replace(PKG, package_id="mine"), values={**VALUES, "emc.static_e": 2.5e4})
    load(b, "std", rename_materials=True)
    m = project_of(b)
    assert [la.material for la in m.package("std").layers] == ["die", "emc_2"]
    base = m.baseline.as_dict()
    assert (base["emc.static_e"], base["emc_2.static_e"], base["emc_2.rho"]) == (2.5e4, 2.0e4, 1.9e-9)
    assert m.library_link("std").materials == (("emc", "emc_2"),)
    st = b.specimen_library.status("std")
    assert st.state == "same" and not st.material_changes                 # 새 이름은 바뀐 값이 아니다
    # 고쳐서 갱신하면 라이브러리에는 원래 이름으로 들어가고, 이 프로젝트의 이름은 그대로다
    b.project_service.update_package(replace(m.package("std"), width_mm=3.0))
    plan = b.specimen_library.plan_register("std", "std", False)
    assert [c.path for c in plan.changes] == ["pkg.width_mm"] and any("emc_2" in n for n in plan.notes)
    assert register(b, "std", new=False).rev == 2
    assert material_names(b.specimen_library.specimen("std").package) == ("die", "emc")
    assert project_of(b).library_link("std").materials == (("emc", "emc_2"),)
    # 새 시편으로 등록하면 지금 이름 그대로다
    register(b, "std", "other")
    assert material_names(b.specimen_library.specimen("other").package) == ("die", "emc_2")
    assert project_of(b).library_link("std").materials == ()


def test_material_used_without_values_gets_library_values(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b", replace(PKG, package_id="mine"))                  # 시편은 있지만 재료 값은 아직 저장하지 않았다
    (plan,) = b.specimen_library.plan_load([SpecimenPick("std")])
    assert [p.action for p in plan.materials] == ["new", "new"]
    load(b, "std")
    assert project_of(b).baseline.as_dict() == VALUES


def test_tape_and_other_materials_never_share_a_name(pc):
    a = pc.project("a", tape_package("dcb", default_coupon("dcb")), values={"tape.coh_t0": 10.0, "arm.static_e": 7e4})
    register(a, "dcb", "std")
    b = pc.project("b", replace(PKG, layers=(Layer("die", 0.2, "tape"), Layer("emc", 0.3, "emc"))))
    (plan,) = b.specimen_library.plan_load([SpecimenPick("std")])
    arm, tape = plan.materials
    assert (arm.action, tape.action, tape.use) == ("new", "rename", "tape_2") and "점착" in tape.reason
    load(b, "std")
    m = project_of(b)
    assert m.package("std").tape.tape_material == "tape_2" and m.baseline.as_dict()["tape_2.coh_t0"] == 10.0
    assert "tape.coh_t0" not in m.baseline.as_dict()


def _card(app, tmp, text: str, name: str):  # noqa: ANN001, ANN202
    p = tmp / "downloads" / name
    p.parent.mkdir(exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return app.material_cards.commit(p)[0]


@pytest.mark.parametrize("text", [ERODING_C, JH1_H], ids=["value", "raw"])
def test_material_card_comes_along_or_is_reported(pc, text):
    a = pc.project("a", PKG, values=VALUES)
    card = _card(a, pc.tmp, text, "card.k")
    a.project_service.apply_material_card("emc", card.card_id)
    a.project_service.set_material_families({"die": ("metal.aluminum", "user")})
    register(a, "pkg_a", "std")
    b = pc.project("b")
    load(b, "std")
    want, got = project_of(a), project_of(b)
    assert (got.material_cards, got.baseline) == (want.material_cards, want.baseline)
    assert b.project_service.material_card("emc")[1].card_id == card.card_id
    assert got.family_of("die") == "metal.aluminum"
    # 같은 카드가 라이브러리에 없으면 값만 넣고 알린다
    shutil.rmtree(pc.lib / "materials")
    c = pc.project("c")
    (plan,) = c.specimen_library.plan_load([SpecimenPick("std")])
    assert plan.error == "" and any(card.name in w for w in plan.warnings), plan
    load(c, "std")
    assert project_of(c).material_cards == () and project_of(c).baseline == want.baseline


def test_card_linked_name_is_not_given_to_a_tape(pc):
    a = pc.project("a", tape_package("dcb", replace(default_coupon("dcb"), tape_material="emc")), values={"emc.coh_t0": 5.0})
    register(a, "dcb", "std")
    b = pc.project("b", values=VALUES)
    ps = b.project_service
    ps.update_package(PKG)
    ps.apply_material_card("emc", _card(b, pc.tmp, ERODING_C, "c.k").card_id)
    load(b, "std")
    assert project_of(b).package("std").tape.tape_material == "emc_2"


# ---------------------------------------------------------------- 이름·여러 개·실패

def test_same_name_gets_a_number_and_stays_within_the_id_limit(pc):
    a = pc.project("a", PKG)
    long = "p" * 21
    register(a, "pkg_a", long)
    b = pc.project("b", replace(PKG, package_id=long))
    before = project_of(b).packages
    first, second = b.specimen_library.load([SpecimenPick(long), SpecimenPick(long)])
    assert (first.package_id, second.package_id) == ("p" * 19 + "_2", "p" * 19 + "_3")
    assert project_of(b).packages[:1] == before                          # 있던 PKG는 그대로다


def test_plan_equals_result_for_several_picks(pc):
    a = pc.project("a", PKG, tape_package("dcb", default_coupon("dcb")), values={**VALUES, "tape.coh_t0": 9.0, "arm.nu": 0.33})
    register(a, "pkg_a", "std")
    register(a, "dcb", "dcb_std")
    b = pc.project("b", replace(PKG, package_id="mine"), values={"emc.static_e": 1.0})
    picks = [SpecimenPick("std", rename_materials=True), SpecimenPick("std", rename_materials=True), SpecimenPick("dcb_std"),
             SpecimenPick("enf_basic"), SpecimenPick("nope")]
    before = pc.files(pc.tmp / "b", pc.lib)
    plans = b.specimen_library.plan_load(picks)
    assert pc.files(pc.tmp / "b", pc.lib) == before                      # 계획은 쓰지 않는다
    results = b.specimen_library.load(picks)
    assert [(p.package_id, p.rev, p.error) for p in plans] == [(r.package_id, r.rev, r.error) for r in results]
    assert "라이브러리에 없는 시편" in results[-1].error and all(not r.error for r in results[:-1])
    m = project_of(b)
    for plan in plans[:-1]:
        assert {p.use for p in plan.materials} == set(material_names(m.package(plan.package_id)))
    assert m.package("std_2").layers[1].material == "emc_3"


def test_failed_save_leaves_the_project_as_it_was(pc, monkeypatch):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b", replace(PKG, package_id="mine"), values={"emc.nu": 0.2})
    before = pc.files(pc.tmp / "b")

    def fail(_m):  # noqa: ANN001, ANN202
        raise OSError(28, "No space left on device", str(pc.tmp / "b" / "project.json"))
    monkeypatch.setattr(b.project_service, "save", fail)
    (r,) = b.specimen_library.load([SpecimenPick("std")])
    assert "No space left" in r.error and str(pc.tmp) not in r.error and r.package is None
    assert pc.files(pc.tmp / "b") == before


# ---------------------------------------------------------------- 상태·새 버전

def test_status_and_update_to_a_new_version(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b")
    load(b, "std")
    lib, ps = b.specimen_library, b.project_service
    ps.update_package(replace(project_of(b).package("std"), length_mm=15.0))
    st = lib.status("std")
    assert st.state == "changed" and [(c.path, c.old, c.new) for c in st.changes] == [("pkg.length_mm", 14.0, 15.0)]
    a.project_service.update_package(replace(PKG, layers=(*PKG.layers, Layer("film", 0.05, "film"))))
    a.project_service.update_baseline({"emc.static_e": 2.2e4, "film.static_e": 3e3})
    assert register(a, "pkg_a", "std", new=False).rev == 2
    st = lib.status("std")
    assert (st.newer, st.latest_rev, st.ref.rev) == (True, 2, 1) and project_of(b).package("std").length_mm == 15.0
    plan = lib.plan_update("std")
    assert plan.error == "" and plan.rev == 2 and plan.affected == ()
    assert {c.path for c in plan.changes} >= {"pkg.length_mm", "layers.3.name", "layers.3.material"}
    assert [(c.path, c.old, c.new) for c in plan.material_changes] == [("materials.emc.static_e", 2.0e4, 2.2e4)]
    assert lib.update("std").error == ""
    m = project_of(b)
    assert m.package("std") == replace(a.project_service.load().package("pkg_a"), package_id="std")
    base = m.baseline.as_dict()
    assert (base["emc.static_e"], base["film.static_e"]) == (2.0e4, 3e3)  # 있던 재료 값은 두고 새 재료만 넣는다
    assert lib.status("std").state == "same" and not lib.status("std").newer
    # 재료 초기값까지 바꾸기: 같은 재료를 쓰는 다른 PKG를 알린다
    ps.update_package(replace(PKG, package_id="mine"))
    plan = lib.plan_update("std", with_values=True)
    assert plan.shared == ("mine",) and lib.update("std", with_values=True).error == ""
    assert project_of(b).baseline.as_dict()["emc.static_e"] == 2.2e4 and not lib.status("std").material_changes
    assert lib.plan_update("mine").error and lib.update("mine").error     # 라이브러리에서 온 것이 아니다


def test_update_reports_confirmed_models(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b", values=VALUES)
    load(b, "std")
    b.recipe_links.save_method("bend", replace(BEND_METHOD, applies_to=("std",)))
    assert [r.error for r in b.recipe_links.confirm_combos("bend", "bend_std", ("std",))] == [None]
    a.project_service.update_package(replace(PKG, width_mm=3.0))
    register(a, "pkg_a", "std", new=False)
    assert b.specimen_library.plan_update("std").affected == ("bend_std--std",)
    # 재료 모델만 바뀐 버전은 확정을 풀지 않는다
    assert b.specimen_library.update("std").error == ""
    b.recipe_links.confirm_combos("bend", "bend_std", ("std",))
    a.project_service.update_package(replace(PKG, width_mm=3.0, layers=(replace(PKG.layers[0], material_model="elastic"),
                                                                       PKG.layers[1])))
    register(a, "pkg_a", "std", new=False)
    plan = b.specimen_library.plan_update("std")
    assert [c.path for c in plan.changes] == ["layers.1.material_model"] and plan.affected == ()


def test_register_same_content_links_without_a_new_version(pc):
    a, b = pc.project("a", PKG, values=VALUES), pc.project("b", replace(PKG, package_id="mine"), values=VALUES)
    register(a, "pkg_a", "std")
    before = pc.files(pc.lib)
    plan = b.specimen_library.plan_register("mine", "std", False)
    assert plan.same and plan.changes == ()
    assert register(b, "mine", "std", new=False).rev == 1 and pc.files(pc.lib) == before
    assert b.specimen_library.status("mine").state == "same"
    # 재료 값만 달라도 새 버전이다
    b.project_service.update_baseline({"emc.nu": 0.31})
    plan = b.specimen_library.plan_register("mine", "std", False)
    assert not plan.same and [c.path for c in plan.changes] == ["materials.emc.nu"]


def test_register_refusals(pc):
    a = pc.project("a", PKG, tape_package("dcb", default_coupon("dcb")), values=VALUES)
    lib = a.specimen_library
    register(a, "pkg_a", "std")
    for sid, part in (("", "입력"), ("Std", "형식"), ("a-", "형식"), ("x" * 22, "21자"), ("con", "예약"), ("std", "이미 있는"),
                      ("dcb_basic", "이미 있는")):
        plan = lib.plan_register("pkg_a", sid, True)
        assert part in plan.error, (sid, plan)
        with pytest.raises(MatfitError):
            lib.register("pkg_a", sid, True, None)
    assert "종류가 다른" in lib.plan_register("dcb", "std", False).error
    assert lib.register_targets("dcb") == ("dcb_basic",) and lib.register_targets("pkg_a")[0] == "std"
    a.project_service.update_baseline({"emc.nu": 0.31})
    register(a, "pkg_a", "std", new=False)
    a.project_service.update_baseline({"emc.nu": 0.32})
    with pytest.raises(MatfitError) as e:                                # 그 사이 v2가 생겼다
        lib.register("pkg_a", "std", False, 1)
    assert e.value.code is ErrorCode.CONFLICT and dict(e.value.detail)["reason"] == "newer_version"


def test_builtin_is_updated_as_v2_and_hidden_ones_leave_the_list(pc):
    a = pc.project("a")
    load(a, "cyl_basic")
    pkg = project_of(a).package("cyl_basic")
    a.project_service.update_package(compression_package("cyl_basic", replace(pkg.compression, height_mm=12.0)))
    assert register(a, "cyl_basic", new=False).rev == 2
    b = pc.project("b")
    (row,) = b.specimen_library.specimens(["cylinder"])
    assert [v.rev for v in row.entry.versions] == [1, 2] and row.specimen.package.compression.height_mm == 12.0
    load(b, "cyl_basic", rev=1)
    assert project_of(b).package("cyl_basic").compression.height_mm == 10.0 and b.specimen_library.status("cyl_basic").newer
    b.specimen_library.set_hidden("cyl_basic", True)
    assert b.specimen_library.specimens(["cylinder"]) == ()
    assert b.specimen_library.specimens(["cylinder"], include_hidden=True)[0].entry.hidden


# ---------------------------------------------------------------- 참조·손상

def test_link_follows_the_specimen(pc):
    a = pc.project("a", tape_package("dcb", default_coupon("dcb")))
    text = (pc.tmp / "a" / "project.json").read_text(encoding="utf-8")
    assert "library_specimens" not in text                               # 라이브러리를 안 쓰는 프로젝트는 파일이 그대로다
    register(a, "dcb", "std")
    ps = a.project_service
    ps.update_package(tape_package("dcb", replace(default_coupon("dcb"), width_mm=20.0)))
    assert project_of(a).library_link("dcb") is not None                 # 치수를 고쳐도 연결은 남는다
    ps.update_package(tape_package("dcb", default_coupon("enf")))
    assert project_of(a).library_link("dcb") is None                     # 다른 종류가 됐다
    register(a, "dcb", "enf_std")
    a.specimens.delete("dcb")
    assert (pc.tmp / "a" / "project.json").read_text(encoding="utf-8") == text.replace(
        text[text.index('"packages"'):text.index('"project_id"')], "") or project_of(a).library_specimens == ()


def test_unreadable_versions_do_not_block_the_rest(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    register(a, "pkg_a", "std2")
    v1 = pc.lib / "specimens" / "std" / "v0001.json"
    v1.write_bytes(v1.read_bytes().replace(b"14.0", b"15.0"))
    rows = {r.entry.recipe_id: r for r in a.specimen_library.specimens(["layered"])}
    assert "등록 때와" in rows["std"].error and rows["std2"].error == ""
    (r,) = a.specimen_library.load([SpecimenPick("std")])
    assert r.error and str(pc.tmp) not in r.error
    a.project_service.set_library_link(SpecimenLink("pkg_a", "gone@3:0123456789ab"))
    st = a.specimen_library.status("pkg_a")
    assert (st.state, st.error, st.can_register) == ("unknown", "", True)      # 이 PC에 없을 뿐이다


def test_version_from_a_newer_program_is_reported(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    store = a.specimen_library._store                                    # noqa: SLF001
    body = json.loads((pc.lib / "specimens" / "std" / "v0001.json").read_text(encoding="utf-8"))["body"]
    newer = json.loads(json.dumps(body))
    newer["package"]["kind"] = "woven"
    store.add_version("woven", "layered", newer, {}, "", None)
    extra = json.loads(json.dumps(body))
    extra["materials"][0]["values"].append(["future_e", 1.0])
    extra["materials"][0]["family"] = "future.kind"
    store.add_version("extra", "layered", extra, {}, "", None)
    b = pc.project("b")
    rows = {r.entry.recipe_id: r for r in b.specimen_library.specimens(["layered"])}
    assert "더 새 버전" in rows["woven"].error
    (plan,) = b.specimen_library.plan_load([SpecimenPick("extra")])
    assert plan.error == "" and any("future_e" in w for w in plan.warnings) and any("future.kind" in w for w in plan.warnings)
    load(b, "extra")
    assert project_of(b).baseline.as_dict() == VALUES and project_of(b).family_of("die") is None


def test_kind_names_cover_every_kind():
    from ap_pkg_matfit.domain.specimen_library import KIND_KO, SIDE_KINDS
    kinds = {k for ks in SIDE_KINDS.values() for k in ks}
    assert kinds == set(KIND_KO) >= {specimen_kind(p) for p in (PKG, BLOCKS, frame_package("f", new_frame()))}


# ---------------------------------------------------------------- 재료가 섞이거나 사라지지 않는다

def _emc2(pc):  # noqa: ANN001, ANN202
    """b = 라이브러리의 emc를 emc_2로 불러온 프로젝트, a = 라이브러리 v2에 다른 재료 emc_2를 더한 프로젝트."""
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b", replace(PKG, package_id="mine"), values={**VALUES, "emc.static_e": 2.5e4})
    load(b, "std", rename_materials=True)
    a.project_service.update_package(replace(PKG, layers=(*PKG.layers, Layer("film", 0.05, "emc_2"))))
    a.project_service.update_baseline({"emc_2.static_e": 5e3, "emc_2.nu": 0.4})
    register(a, "pkg_a", "std", new=False)
    return a, b


@pytest.mark.parametrize("with_values", [False, True])
def test_update_never_merges_two_materials(pc, with_values):
    _a, b = _emc2(pc)
    lib = b.specimen_library
    plan = lib.plan_update("std", with_values=with_values)
    assert plan.error == "" and plan.material_changes == ()
    before = project_of(b).baseline.as_dict()
    assert lib.update("std", with_values=with_values).error == ""
    m = project_of(b)
    assert [la.material for la in m.package("std").layers] == ["die", "emc_2", "emc_2_2"]
    base = m.baseline.as_dict()
    assert {k: base[k] for k in before} == before and (base["emc_2_2.static_e"], base["emc_2_2.nu"]) == (5e3, 0.4)
    # 라이브러리 이름으로는 서로 엇갈려도 바뀐 값이 없고, 다시 등록하면 원래 이름으로 들어간다
    assert m.library_link("std").materials == (("emc", "emc_2"), ("emc_2", "emc_2_2"))
    assert lib.status("std").state == "same" and lib.plan_register("std", "std", False).same
    b.project_service.update_package(replace(m.package("std"), width_mm=3.0))
    register(b, "std", new=False)
    assert material_names(lib.specimen("std").package) == ("die", "emc", "emc_2")
    assert dict(next(x for x in lib.specimen("std").materials if x.name == "emc_2").values) == {"static_e": 5e3, "nu": 0.4}


def test_values_are_not_cleared_when_the_library_has_none_to_give(pc):
    """원본 카드가 이 PC에 없으면 '재료 초기값도 바꾸기'를 켜도 있던 값을 지우지 않는다."""
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b")
    load(b, "std")
    a.project_service.apply_material_card("emc", _card(a, pc.tmp, JH1_H, "card.k").card_id)
    register(a, "pkg_a", "std", new=False)
    plan = b.specimen_library.plan_update("std", with_values=True)
    assert [c.path for c in plan.material_changes if c.path.endswith(".card")] == ["materials.emc.card"]
    shutil.rmtree(pc.lib / "materials")
    plan = b.specimen_library.plan_update("std", with_values=True)
    assert plan.material_changes == () and plan.shared == () and "그대로 둡니다" in " ".join(plan.warnings)
    assert b.specimen_library.update("std", with_values=True).error == ""
    assert project_of(b).baseline.as_dict() == VALUES


def test_update_lists_everything_it_changes_in_a_material(pc):
    """켰을 때 바뀌는 재료 종류·재료카드도 보이고, 라이브러리에 없는 값은 지우지 않는다."""
    a = pc.project("a", PKG, values=VALUES)
    a.project_service.set_material_families({"emc": ("metal.aluminum", "user")})
    register(a, "pkg_a", "std")
    b = pc.project("b")
    load(b, "std")
    ps = b.project_service
    ps.set_material_families({"emc": ("metal.stainless_steel", "user")})
    ps.apply_material_card("emc", _card(b, pc.tmp, ERODING_C, "card.k").card_id)
    a.project_service.update_package(replace(PKG, width_mm=3.0))
    register(a, "pkg_a", "std", new=False)
    was = project_of(b).baseline.as_dict()
    paths = {c.path.rpartition(".")[2] for c in b.specimen_library.plan_update("std").material_changes}
    assert {"card", "family", "static_e"} <= paths
    assert b.specimen_library.update("std", with_values=True).error == ""
    m = project_of(b)
    assert m.material_cards == () and m.family_of("emc") == "metal.aluminum"
    assert m.baseline.as_dict() == {**was, **VALUES}


def test_empty_material_is_filled_only_when_asked(pc):
    a = pc.project("a", PKG)
    register(a, "pkg_a", "std")
    b = pc.project("b", replace(PKG, package_id="mine"))
    load(b, "std")
    a.project_service.update_baseline(VALUES)
    register(a, "pkg_a", "std", new=False)
    lib = b.specimen_library
    plan = lib.plan_update("std")
    assert {c.old for c in plan.material_changes} == {None} and len(plan.material_changes) == len(VALUES)
    assert plan.shared == ("mine",)
    assert lib.update("std").error == "" and not project_of(b).baseline.as_dict()
    assert lib.update("std", with_values=True).error == "" and project_of(b).baseline.as_dict() == VALUES


def test_card_is_not_linked_where_another_specimen_cannot_use_it(pc):
    """값이 빈 이름에 카드를 넣을 때도 그 이름을 함께 쓰는 테이프 시편을 본다."""
    a = pc.project("a", replace(PKG, layers=(Layer("die", 0.2, "arm"), PKG.layers[1])))
    a.project_service.apply_material_card("arm", _card(a, pc.tmp, JH1_H, "card.k").card_id)
    register(a, "pkg_a", "std")
    b = pc.project("b", tape_package("dcb", default_coupon("dcb")))
    (plan,) = b.specimen_library.plan_load([SpecimenPick("std")])
    arm = plan.materials[0]
    assert (arm.action, arm.use) == ("rename", "arm_2") and "dcb" in arm.reason
    load(b, "std")
    m = project_of(b)
    assert [lk.material for lk in m.material_cards] == ["arm_2"]
    b.project_service.update_package(m.package("dcb"))                    # 있던 시편은 그대로 저장된다


def test_filling_a_shared_empty_material_is_told(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b", replace(PKG, package_id="mine"))
    (plan,) = b.specimen_library.plan_load([SpecimenPick("std")])
    assert len([w for w in plan.warnings if "mine" in w]) == 2


def test_unknown_field_from_a_newer_program_is_refused(pc):
    a = pc.project("a", PKG, values=VALUES)
    lib = a.specimen_library
    body = to_jsonable(lib.specimen("pkg_2layer"))
    body["package"]["taper_deg"] = 3.0
    lib._store.add_version("newer", "layered", body, {}, "", None)
    (plan,) = lib.plan_load([SpecimenPick("newer")])
    assert "더 새 버전" in plan.error and lib.load([SpecimenPick("newer")])[0].error == plan.error

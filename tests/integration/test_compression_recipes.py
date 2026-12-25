"""압축 시험 레시피(계약 stage29-compression §5.2·§3·D13): 방법 저장, 세 모양의 미리보기·확정, 케이스 연결, 확정 뒤 바뀐 값의
재확정 안내, 시험과 시편의 짝 거절, 시편 저장·삭제 규칙, 피팅 키 후보, 한 계획에 섞기. 값은 교과서 예시값(알루미늄), 솔버는 Mock."""
from __future__ import annotations

import shutil
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.compression_recipes import (
    COMPRESSION_FOLDER, CompressionMethod, compression_recipe_hash, load_compression_recipe,
)
from ap_pkg_matfit.application.recipe_links import plan_package
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionMeshSpec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    COMPRESSION_ONLY_MSG, MIXED_SPECIMEN_MSG, compression_package, tape_package,
)
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_STATIC
from tests.fixtures.compression import (
    BOX, CASES, CYL, FRU, METHOD, SPECIMENS, CompressionProject, compression_registered, make_compression_project,
)


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


@pytest.fixture(scope="module")
def template(tmp_path_factory):  # noqa: ANN001, ANN201
    base = tmp_path_factory.mktemp("compression_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, _app = make_compression_project(base)
    return fx.root


@pytest.fixture()
def env(template, tmp_path):  # noqa: ANN001, ANN201
    root = shutil.copytree(template, tmp_path / "compression", ignore=shutil.ignore_patterns(".runtime"))
    app = CompressionProject(root).app()
    return SimpleNamespace(root=root, app=app, ps=app.project_service, links=app.recipe_links,
                           svc=app.recipe_links.service("compression"))


def rejected(fn, *args, **kw) -> MatfitError:  # noqa: ANN001, ANN002, ANN003
    with pytest.raises(MatfitError) as e:
        fn(*args, **kw)
    return e.value


# ---------------------------------------------------------------- 확정·연결

def test_every_shape_is_confirmed_and_linked(env):
    m = env.ps.load()
    for cid, (package_id, _end) in CASES.items():
        case = m.case(cid)
        assert case.test_recipe_id == f"{METHOD}--{package_id}"
        r = env.svc.confirmed(case.test_recipe_id, case.test_recipe_hash)
        assert r.package == m.package(package_id) and r.package_geometry_hash == package_geometry_hash(r.package)
        assert r.jig == CompressionJig() and all(c.passed for c in r.mesh_checks)
        assert r.recipe_hash == compression_recipe_hash(r.package_geometry_hash, r.jig) == case.test_recipe_hash
        assert load_compression_recipe(env.app.project_files, r.recipe_id, r.recipe_hash) == r
    assert env.links.stale("compression") == {}
    assert {s.state for s in env.links.combo_table("compression")} == {"확정"}
    assert env.links.status(m.case("cyl_1")).startswith("✓ comp_std--cyl@")


def test_preview_of_each_shape(env):
    method = env.svc.method(METHOD)
    for package_id, spec in SPECIMENS.items():
        p = env.svc.generate(method, env.ps.load().package(package_id))
        assert p.ok and p.assembly.specimen == spec and p.warnings == ()
        assert p.mesh.element_ids.size > 1000 and {c.name for c in p.checks} >= {"jacobian_positive", "platen_gap"}
    again = env.svc.generate_combo(METHOD, FRU)                  # 저장한 방법의 미리보기 = 같은 값으로 만든 것
    assert again.mesh.fingerprint() == p.mesh.fingerprint() and again.assembly == p.assembly


def test_confirming_again_reuses_the_snapshot(env):
    case = env.ps.load().case("cyl_1")
    again = env.svc.confirm_combo(METHOD, CYL)
    assert (again.recipe_id, again.recipe_hash) == (case.test_recipe_id, case.test_recipe_hash)
    assert COMPRESSION_FOLDER.confirmed_hashes(env.app.project_files, again.recipe_id) == (again.recipe_hash,)


def test_new_case_for_the_method(env):
    c = env.svc.case_for_condition(METHOD, "cyl_9", "spec_cyl")
    assert (c.test_id, c.jig_profile_id, c.condition_id, dict(c.load)) == (
        COMPRESSION_STATIC.test_id, "jig.compression.std@1", METHOD, {"end_time": 0.03, "velocity": 100.0})
    assert c.test_recipe_id is None


# ---------------------------------------------------------------- 재확정 안내

def test_friction_change_asks_to_confirm_again(env):
    env.svc.save_method(replace(env.svc.method(METHOD), jig=CompressionJig(friction_static=0.2)))
    stale = env.links.stale("compression")
    assert set(stale) == set(CASES)
    assert stale["cyl_1"] == "시험 레시피 comp_std의 평판 마찰·요소 크기 값이 확정 때와 다릅니다"
    assert {s.state for s in env.links.combo_table("compression")} == {"재확정 필요"}
    for r in env.links.confirm_combos("compression", METHOD, tuple(SPECIMENS)):
        assert r.error is None
    assert env.links.stale("compression") == {}
    case = env.ps.load().case("box_1")
    assert env.svc.confirmed(case.test_recipe_id, case.test_recipe_hash).jig.friction_static == 0.2


def test_mesh_size_change_asks_to_confirm_again(env):
    env.svc.save_method(replace(env.svc.method(METHOD), jig=CompressionJig(mesh=CompressionMeshSpec(1.0))))
    assert set(env.links.stale("compression")) == set(CASES)


def test_specimen_change_asks_to_confirm_again_only_for_that_specimen(env):
    env.ps.update_package(compression_package(FRU, replace(SPECIMENS[FRU], top_diameter_mm=7.0)))
    assert env.links.stale("compression") == {"fru_1": "시편 fru의 모양·치수나 재료 이름이 확정 때와 다릅니다"}
    # 모양이 쓰지 않는 칸은 저장할 때 지워지므로 확정이 풀리지 않는다
    env.ps.update_package(compression_package(CYL, replace(SPECIMENS[CYL], length_mm=33.0)))
    assert "cyl_1" not in env.links.stale("compression")


# ---------------------------------------------------------------- 짝·저장 규칙

def test_packages_are_not_compression_targets(env):
    method = env.svc.method(METHOD)
    pkg = env.ps.load().package("pkg_a")
    issues = env.svc.package_issues(method, pkg)
    assert [i.message for i in issues] == [f"pkg_a: {COMPRESSION_ONLY_MSG}"]
    e = rejected(env.svc.generate, method, pkg)
    assert e.code is ErrorCode.INVALID_INPUT and COMPRESSION_ONLY_MSG in e.message
    assert rejected(env.svc.set_applies_to, METHOD, (CYL, "pkg_a")).code is ErrorCode.INVALID_INPUT
    tape = tape_package("dcb", default_coupon("dcb"))
    env.ps.update_package(tape)
    assert "테이프 시편은 이 시험에 쓸 수 없습니다" in env.svc.package_issues(method, tape)[0].message


def test_specimen_issues_and_too_many_elements(env):
    tall = compression_package("tall", replace(SPECIMENS[CYL], height_mm=30.0))
    env.ps.update_package(tall)
    method = env.svc.method(METHOD)
    found = env.svc.package_issues(method, tall)
    assert [i.severity for i in found] == ["warning"] and "좌굴" in found[0].message
    assert found[0].path == "applies_to.tall.package.compression.height_mm"
    big = compression_package("big", replace(SPECIMENS[CYL], height_mm=200.0, diameter_mm=200.0))
    env.ps.update_package(big)
    found = env.svc.package_issues(method, big)
    assert found[0].severity == "error" and "만 개를 넘습니다" in found[0].message


def test_saving_specimens(env):
    ps = env.ps
    e = rejected(ps.update_package, compression_package("pkg_a", SPECIMENS[CYL]))
    assert "pkg_a는 이미 PKG가 쓰는 ID입니다" in e.message
    e = rejected(ps.update_package, tape_package(CYL, default_coupon("dcb")))
    assert f"{CYL}는 이미 압축 시편이 쓰는 ID입니다" in e.message
    e = rejected(ps.update_package, compression_package("bad", replace(SPECIMENS[CYL], height_mm=-1.0)))
    assert e.message.startswith("시편 검사 실패:") and "높이 값은 0보다 큰 수" in e.message
    ps.update_package(compression_package("new_one", SPECIMENS[BOX]))
    assert ps.load().package("new_one").compression == SPECIMENS[BOX]


def test_deleting_specimens(env):
    ps = env.ps
    e = rejected(ps.delete_package, CYL)
    assert "쓰는 케이스가 있어 지울 수 없습니다: cyl_1" in e.message
    ps.update_package(compression_package("spare", SPECIMENS[BOX]))
    env.svc.set_applies_to(METHOD, (*SPECIMENS, "spare"))
    e = rejected(ps.delete_package, "spare")
    assert e.message == ("시편 spare를 대상으로 켠 시험 레시피가 있어 지울 수 없습니다: comp_std. "
                         "압축 탭의 대상 시편에서 먼저 끄세요")
    before = ps.load()
    for gone, err in ((CYL, rejected(ps.delete_package, CYL)), ("spare", e)):    # 화면이 묻기 전에 쓰는 같은 검사, 쓰지 않는다
        assert rejected(ps.check_delete_package, gone).message == err.message
    assert ps.load() == before
    env.svc.set_applies_to(METHOD, tuple(SPECIMENS))
    assert ps.check_delete_package("spare") is None
    ps.delete_package("spare")
    assert ps.load().package("spare") is None
    assert "테이프 시편이 아니어서" in rejected(ps.delete_package, "pkg_a").message       # PKG는 지우지 않는다(글 그대로)


def test_fit_keys_do_not_take_specimen_modes_for_packages(env):
    """같은 재료 이름을 PKG가 쓰면 압축 시편의 "plastic" 모드로 덮이지 않는다."""
    ps = env.ps
    keys = {o.key for o in ps.fit_key_options("static")}            # 계획 전체 = PKG(pkg_a: die·emc)만 본다
    assert keys and not any(k.startswith("al.") for k in keys)
    only = {o.key for o in ps.fit_key_options("static", package_id=CYL)}
    assert {"al.sigma_y", "al.etan"} <= only and not any(k.startswith(("die.", "emc.")) for k in only)


# ---------------------------------------------------------------- 한 계획에 섞기(D13)

def test_plan_package_is_the_confirmed_specimen(env):
    pp = env.links.plan_package(tuple(CASES))
    assert pp.package_id == CYL and not pp.conflict and set(pp.cases) == set(SPECIMENS)


def test_plan_package_refuses_specimens_with_packages(env):
    """굽힘 케이스가 PKG에 연결돼 있으면 압축 시편과 한 계획에 들 수 없다."""
    m = env.ps.load()
    links = env.links
    fake = SimpleNamespace(package_of=lambda snap: "pkg_a", linked=lambda c: ("x", "y"), load=lambda *a: object(),
                           by_materials=True)
    real = links.env()
    case = CaseSpec("bend_1", "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", (("velocity", 1.0),))
    project = replace(m, cases=(*m.cases, case))
    from ap_pkg_matfit.application import recipe_links as rl

    old = rl.link_for

    def link_for(c):  # noqa: ANN001, ANN202
        return fake if c.case_id == "bend_1" else old(c)

    rl.link_for = link_for
    try:
        pp = plan_package(replace(real, project=project), (*CASES, "bend_1"))
    finally:
        rl.link_for = old
    assert pp.conflict and pp.message == MIXED_SPECIMEN_MSG and pp.package_id is None


def test_different_materials_need_one_name(env):
    env.ps.update_package(compression_package(BOX, replace(SPECIMENS[BOX], material="steel")))
    for r in env.links.confirm_combos("compression", METHOD, (BOX,)):
        assert r.error is None
    pp = env.links.plan_package(tuple(CASES))
    assert pp.conflict and "압축 시편의 재료 이름을 맞추세요" in pp.message and "box(steel)" in pp.message


def test_method_values_are_checked(env):
    bad = CompressionMethod("bad_one", CompressionJig(friction_static=-0.1))
    e = rejected(env.svc.save_method, bad)
    assert e.code is ErrorCode.INVALID_INPUT
    assert env.svc.method_issues(METHOD) == ()
    assert rejected(env.svc.new_method, METHOD).code is ErrorCode.INVALID_INPUT          # 이미 있는 ID

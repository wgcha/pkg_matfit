"""테이프 정적 시험 레시피(계약 stage27c-tape-tab §3·§4.2의 `build_model`): 저장·미리보기·확정·다시 확정 사유, 대상 켜고 끄기, 삭제,
고아 폴더, 재료 이름이 같은 시편을 한 계획에 쓰기(D4), 하중 자동 계산, 확정본으로 만든 모델.

치수·재료 값은 일반 예시값이다."""
from __future__ import annotations

import json
import shutil
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import tape_recipes as tr
from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.recipe_combos import check_combo_compile, linked_combo, specimen_package
from ap_pkg_matfit.application.recipe_links import CompileScope, LinkEnv, assign_needs_confirm
from ap_pkg_matfit.application.tape_recipes import TAPE_LINK, TapeMethod
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_plan import ArmElastic, plan_load
from ap_pkg_matfit.domain.tape_static import DcbJig, EnfJig, TapeMeshSpec, TapeStaticJig, build_assembly
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.plugins.test_types.tape_static import TapeStatic
from tests.fixtures.tape_static import (
    BASELINE, CASES, DCB, ENF, METHOD, TapeProject, make_tape_project,
)

RDCB, RENF = f"{METHOD}--{DCB}", f"{METHOD}--{ENF}"
ARM = ArmElastic(7.0e4, 0.33, 2.7e-9)


@pytest.fixture(scope="module")
def template(tmp_path_factory):  # noqa: ANN001, ANN201
    base = tmp_path_factory.mktemp("tape_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, _app = make_tape_project(base)
    return fx.root


@pytest.fixture()
def env(template, tmp_path):  # noqa: ANN001, ANN201
    root = tmp_path / "tape"
    shutil.copytree(template, root, ignore=shutil.ignore_patterns(".runtime"))
    fx = TapeProject(root)
    app = fx.app()
    return SimpleNamespace(root=root, fx=fx, app=app, ps=app.project_service, links=app.recipe_links,
                           svc=app.recipe_links.service("tape"))


def rejected(fn, *args, **kw) -> MatfitError:  # noqa: ANN001, ANN002, ANN003
    with pytest.raises(MatfitError) as e:
        fn(*args, **kw)
    return e.value


def coupon(env, package_id: str = DCB):  # noqa: ANN001, ANN201
    return env.ps.load().package(package_id).tape


def edit_coupon(env, package_id: str, **changes) -> None:  # noqa: ANN001, ANN003
    env.ps.update_package(tape_package(package_id, replace(coupon(env, package_id), **changes)))


def edit_jig(env, **changes) -> None:  # noqa: ANN001, ANN003
    m = env.svc.method(METHOD)
    env.svc.save_method(replace(m, jig=replace(m.jig, **changes)))


def states(env) -> dict[str, tuple[str, str]]:  # noqa: ANN001
    return {s.package_id: (s.state, s.reason) for s in env.links.combo_table("tape")}


def tree(env) -> dict[str, bytes]:  # noqa: ANN001
    base = env.root / "tape_recipes"
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def linked(env, case_id: str):  # noqa: ANN001, ANN201
    return TAPE_LINK.linked(env.ps.load().case(case_id))


def compile_case(env, case_id: str, plan: str):  # noqa: ANN001, ANN201
    """컴파일러가 케이스 하나에 하는 연결 검사 둘. (오류, 경고, 확정본)."""
    m, errors, warnings = env.ps.load(), [], []
    scope = CompileScope(LinkEnv(env.app.project_files, env.app.registry, m, env.links.services), m.package(plan), None,
                         FileProfileCatalog(env.root).execution("mock_test"), "recipe", lambda path, msg, *_code: errors.append((path, msg)),
                         lambda path, msg: warnings.append((path, msg)))
    case = m.case(case_id)
    snap = TAPE_LINK.check_compile(scope, case, "stages[0].cases[0]")
    check_combo_compile(scope, TAPE_LINK, case, linked_combo(env.app.project_files, TAPE_LINK, case),
                        specimen_package(m, case))
    return errors, warnings, snap


# ---------------------------------------------------------------- 저장과 확정

def test_the_files_have_the_same_layout_as_the_impact_recipes(env):
    hd, he = linked(env, "dcb_1")[1], linked(env, "enf_1")[1]
    assert set(tree(env)) == {"index.json", f"{METHOD}/method.json", f"{RDCB}/confirmed.json", f"{RENF}/confirmed.json",
                              f"{RDCB}/{hd[:12]}/recipe.json", f"{RENF}/{he[:12]}/recipe.json"}
    assert not (env.root / "test_recipes").exists()
    index = json.loads(tree(env)["index.json"])
    assert index == {"methods": [METHOD], "recipes": [RDCB, RENF]}
    method = json.loads(tree(env)[f"{METHOD}/method.json"])
    assert set(method) == {"method_id", "jig", "applies_to", "note"}               # 라이브러리 참조는 있을 때만 적는다
    assert states(env) == {DCB: ("확정", ""), ENF: ("확정", "")}
    assert linked(env, "dcb_1") == (RDCB, hd) and env.links.stale() == {}
    assert env.links.case_status(env.ps.load().case("enf_1")) == f"✓ {RENF}@{he[:8]}"


def test_confirming_again_writes_nothing(env):
    before = tree(env)
    done = env.links.confirm_combos("tape", METHOD, (DCB, ENF))
    assert [r.error for r in done] == [None, None] and tree(env) == before
    env.svc.save_method(replace(env.svc.method(METHOD), note="메모"))               # 메모·대상 목록은 확정과 무관하다
    env.svc.set_applies_to(METHOD, (ENF, DCB))
    assert states(env) == {ENF: ("확정", ""), DCB: ("확정", "")}
    assert env.fx.app().recipe_links.stale() == {}                                  # 다시 열어도 같다


def test_the_preview_is_what_gets_confirmed(env):
    before = tree(env)
    p = env.svc.generate_combo(METHOD, ENF)
    r = env.svc.confirmed(RENF)
    assert p.ok and tree(env) == before and p.warnings == ()
    assert (p.mesh.fingerprint(), p.checks) == (r.mesh_fingerprint, r.mesh_checks)
    assert p.assembly.jig == r.jig and p.package == r.package and len(p.assembly.rollers) == 3
    unsaved = replace(env.svc.method(METHOD), jig=TapeStaticJig(enf=EnfJig(span_mm=80.0)))
    assert env.svc.generate(unsaved, p.package).assembly.jig.enf.span_mm == 80.0 and tree(env) == before


def test_bad_values_are_not_saved(env):
    before = tree(env)
    m = env.svc.method(METHOD)
    bad = replace(m, jig=TapeStaticJig(dcb=DcbJig(block_height_mm=-1.0), enf=EnfJig(span_mm=5.0)))
    e = rejected(env.svc.save_method, bad)
    assert [i.path for i in e.issues] == ["jig.dcb.block_height_mm", "jig.enf.support_radius_mm"]
    odd = replace(m, jig=TapeStaticJig(mesh=TapeMeshSpec(arm_elements=2.5)))              # type: ignore[arg-type]
    assert "2 ~ 8 사이의 정수여야 합니다(넣은 값 2.5)" in rejected(env.svc.save_method, odd).message
    assert rejected(env.svc.save_method, replace(m, applies_to=("pkg_x",))).message == "알 수 없는 시편: 'pkg_x'"
    assert "이미 있는 시험 레시피 ID" in rejected(env.svc.new_method, METHOD).message
    assert tree(env) == before


def test_sizes_are_checked_against_each_target(env):
    """시편과 맞지 않는 지그는 저장은 되고 그 시편의 확정만 막는다. 시편과 무관한 값은 한 번만 알린다."""
    edit_jig(env, enf=EnfJig(span_mm=130.0), dcb=DcbJig(block_length_mm=25.0))
    (issue,) = env.svc.method_issues(METHOD)
    assert issue.path == f"applies_to.{ENF}.jig.enf.span_mm" and issue.message.startswith("시편 enf: 받침이 시편 밖에 있습니다")
    done = env.links.confirm_combos("tape", METHOD, (DCB, ENF))
    assert done[0].error is None and "받침이 시편 밖에" in done[1].error.message
    bad = TapeMethod("t", TapeStaticJig(mesh=TapeMeshSpec(arm_elements=1)))
    assert env.svc.package_issues(bad, env.ps.load().package(DCB)) == ()


def test_a_package_is_not_a_target(env):
    """PKG를 대상으로 켜면 방법 검사와 확정이 쉬운 말로 알린다. 확정에 성공한 시편은 그대로다."""
    env.svc.set_applies_to(METHOD, (DCB, ENF, "pkg_a"))
    why = "pkg_a: PKG는 이 시험에 쓸 수 없습니다 — 테이프 시편(DCB·ENF)을 고르세요"
    assert [(i.path, i.message) for i in env.svc.method_issues(METHOD)] == [("applies_to.pkg_a", why)]
    done = env.links.confirm_combos("tape", METHOD, ("pkg_a", DCB))
    assert done[0].error.message == why and done[1].error is None
    assert states(env)["pkg_a"][0] == "미확정"


# ---------------------------------------------------------------- 다시 확정해야 하는 때

def test_enf_values_do_not_undo_the_dcb(env):
    edit_jig(env, enf=EnfJig(span_mm=90.0), crack_friction=0.1)
    now = states(env)
    assert now[DCB] == ("확정", "")
    assert now[ENF] == ("재확정 필요", f"시험 레시피 {METHOD}의 ENF 지그·마찰·메쉬 값이 확정 때와 다릅니다")
    assert env.links.stale() == {"enf_1": now[ENF][1]}
    env.links.confirm_combos("tape", METHOD, (DCB, ENF))
    assert states(env) == {DCB: ("확정", ""), ENF: ("확정", "")} and env.links.stale() == {}
    assert len(json.loads(tree(env)[f"{RENF}/confirmed.json"])["confirmed"]) == 2
    edit_jig(env, enf=EnfJig(), crack_friction=0.0)                                 # 되돌리면 예전 확정이 다시 맞는다
    assert states(env)[ENF] == ("확정", "")


def test_dcb_values_do_not_undo_the_enf_but_the_mesh_undoes_both(env):
    edit_jig(env, dcb=DcbJig(pin_height_mm=5.0))
    assert {p: s for p, (s, _r) in states(env).items()} == {DCB: "재확정 필요", ENF: "확정"}
    edit_jig(env, dcb=DcbJig(), mesh=TapeMeshSpec(size_x_mm=1.5))
    assert {p: s for p, (s, _r) in states(env).items()} == {DCB: "재확정 필요", ENF: "재확정 필요"}


@pytest.mark.parametrize("change", [{"arm_thickness_mm": 4.0}, {"crack_length_mm": 55.0}, {"tape_material": "psa"},
                                    {"arm_material": "plate"}])
def test_coupon_sizes_and_material_names_need_a_new_confirmation(env, change):
    edit_coupon(env, DCB, **change)
    why = "시편 dcb의 치수나 재료 이름이 확정 때와 다릅니다"
    assert states(env) == {DCB: ("재확정 필요", why), ENF: ("확정", "")} and env.links.stale() == {"dcb_1": why}
    errors, _w, _s = compile_case(env, "dcb_1", DCB)
    assert errors == [("cases.dcb_1.test_recipe",
                       f"케이스 dcb_1: {why} — 테이프 정적 탭에서 [시험 레시피 확정]을 다시 하세요")]
    old = linked(env, "dcb_1")
    env.links.confirm_combos("tape", METHOD, (DCB,))
    assert linked(env, "dcb_1") != old and env.links.stale() == {} and compile_case(env, "dcb_1", DCB)[0] == []


def test_material_values_and_loads_do_not_matter(env):
    m = env.ps.load()
    env.ps.save(replace(m, baseline=ParameterSet.of({**BASELINE, "arm.static_e": 2.0e5, "tape.coh_g1c": 0.7})))
    c = env.ps.load().case("dcb_1")
    env.ps.update_case(replace(c, load=(("end_time", 0.05), ("velocity", 10.0))))
    assert states(env) == {DCB: ("확정", ""), ENF: ("확정", "")} and env.links.stale() == {}
    assert compile_case(env, "dcb_1", DCB)[0] == []


def test_a_new_mesher_needs_a_new_confirmation(env, monkeypatch):
    """프로그램이 만드는 메쉬가 달라지면 같은 값이어도 다시 확정해야 하고, 다시 확정하면 그 메쉬로 바뀐다."""
    pair = linked(env, "dcb_1")
    build = tr.mesh_assembly

    def moved(asm):  # noqa: ANN001, ANN202
        mesh = build(asm)
        nodes = mesh.nodes.copy()
        nodes[0, 0] -= 1e-3
        return replace(mesh, nodes=nodes)

    monkeypatch.setattr(tr, "mesh_assembly", moved)
    tr._mesh_fingerprint.cache_clear()  # noqa: SLF001 - 새 프로그램을 연 것과 같게
    try:
        assert states(env)[DCB] == ("재확정 필요", "이 프로그램이 만드는 메쉬가 확정 때와 다릅니다")
        assert set(env.links.stale()) == set(CASES)
        assert len(compile_case(env, "dcb_1", DCB)[0]) == 1
        assert rejected(builder(env, DCB).build, env.ps.load().case("dcb_1")).code is ErrorCode.HASH_MISMATCH
        env.links.confirm_combos("tape", METHOD, (DCB, ENF))
        assert env.links.stale() == {} and linked(env, "dcb_1") == pair and compile_case(env, "dcb_1", DCB)[0] == []
    finally:
        tr._mesh_fingerprint.cache_clear()  # noqa: SLF001


def test_a_tampered_recipe_is_refused_and_can_be_confirmed_again(env):
    rid, h = linked(env, "dcb_1")
    path = env.root / "tape_recipes" / rid / h[:12] / "recipe.json"
    good = path.read_bytes()
    path.write_bytes(good.replace(b'"block_length_mm":20.0', b'"block_length_mm":21.0'))
    assert path.read_bytes() != good
    assert rejected(env.svc.confirmed, rid).code is ErrorCode.HASH_MISMATCH
    assert states(env)[DCB][0] == "재확정 필요" and env.links.stale() == {}
    (error,) = compile_case(env, "dcb_1", DCB)[0]
    assert error[0] == "cases.dcb_1.test_recipe" and "확정한 시험 레시피를 쓸 수 없습니다" in error[1]
    env.links.confirm_combos("tape", METHOD, (DCB,))
    assert path.read_bytes() == good and states(env)[DCB] == ("확정", "")


@pytest.mark.parametrize("lost", ["list", "cut", "index"])
def test_confirming_again_restores_a_lost_list(env, monkeypatch, lost):
    """확정 목록을 잃었거나(`list`) 확정본만 쓰고 끊긴(`cut`) 뒤, 목록 파일에서만 빠진(`index`) 뒤에도 다시 확정하면 목록까지
    돌아오고 새 케이스가 연결된다."""
    if lost == "cut":
        write = env.svc._files.write_json_atomic                                  # noqa: SLF001

        def cut(rel, obj, kind):  # noqa: ANN001, ANN202
            if rel.endswith("confirmed.json"):
                raise OSError("끊김")
            return write(rel, obj, kind)
        edit_jig(env, dcb=DcbJig(block_length_mm=25.0))
        with monkeypatch.context() as mp:
            mp.setattr(env.svc._files, "write_json_atomic", cut)                  # noqa: SLF001
            with pytest.raises(OSError):
                env.svc.confirm_combo(METHOD, DCB)
        assert states(env)[DCB][0] == "재확정 필요"
    elif lost == "list":
        (env.root / "tape_recipes" / RDCB / "confirmed.json").unlink()
        assert states(env)[DCB][0] == "미확정"
    index = env.root / "tape_recipes" / "index.json"
    if lost != "cut":
        index.write_text(json.dumps({"methods": [METHOD], "recipes": [RENF]}), encoding="utf-8")
    assert env.links.confirm_combos("tape", METHOD, (DCB,))[0].error is None
    assert states(env)[DCB] == ("확정", "") and json.loads(index.read_text(encoding="utf-8"))["recipes"] == [RDCB, RENF]
    r = env.svc.confirmed(RDCB)
    assert linked(env, "dcb_1") == (RDCB, r.recipe_hash) and compile_case(env, "dcb_1", DCB)[0] == []
    env.ps.add_case(env.links.case_for_condition("tape", METHOD, "dcb_2", "spec_dcb"), join_stages=False)
    env.links.autolink_new_case("dcb_2")
    assert linked(env, "dcb_2") == (RDCB, r.recipe_hash)
    path = env.root / "tape_recipes" / RDCB / r.recipe_hash[:12] / "recipe.json"   # 채운 목록의 sha도 맞다: 고친 파일은 거절한다
    path.write_bytes(path.read_bytes().replace(b'"mesh_checks":[', b'"mesh_checks": ['))
    assert rejected(env.svc.confirmed, RDCB).code is ErrorCode.HASH_MISMATCH


def test_the_latest_is_the_one_confirmed_last(env):
    """A → B → A로 되돌려 확정하면 최신은 A다: 식별값 없이 연결해도 지금 값의 확정본에 이어진다."""
    first, a = env.svc.method(METHOD), linked(env, "dcb_1")
    edit_jig(env, dcb=DcbJig(block_length_mm=25.0))
    env.links.confirm_combos("tape", METHOD, (DCB,))
    b = linked(env, "dcb_1")
    env.svc.save_method(first)
    env.links.confirm_combos("tape", METHOD, (DCB,))
    assert a != b and linked(env, "dcb_1") == a and env.svc.confirmed(RDCB).recipe_hash == a[1]
    env.ps.link_recipe("tape", ["dcb_1"], RDCB)
    assert linked(env, "dcb_1") == a and compile_case(env, "dcb_1", DCB)[0] == []
    before = tree(env)
    env.links.confirm_combos("tape", METHOD, (DCB,))
    assert tree(env) == before
    env.svc.confirm_combo(METHOD, DCB, source=env.svc.confirmed(*b).jig)          # 설계안 비교가 옛 지그로 확정해도 최신은 그대로
    assert tree(env) == before


# ---------------------------------------------------------------- 대상·복사·삭제·고아

def test_a_target_with_cases_cannot_be_turned_off(env):
    e = rejected(env.svc.set_applies_to, METHOD, (ENF,))
    assert e.message.startswith(f"시험 레시피 {METHOD}의 적용 시편에서 뺄 수 없다 — 그 시편별 시험 모델에") and "dcb_1" in e.message
    env.ps.delete_case("dcb_1")
    assert env.svc.set_applies_to(METHOD, (ENF,)) == (ENF,) and set(states(env)) == {ENF}
    assert env.svc.set_applies_to(METHOD, (DCB, ENF, DCB)) == (DCB, ENF)
    assert states(env)[DCB] == ("확정", "")                                          # 다시 켜면 예전 확정이 그대로 맞는다
    env.ps.delete_case("enf_1")
    env.svc.set_applies_to(METHOD, (DCB,))
    before = tree(env)
    e = rejected(env.ps.delete_package, DCB)
    assert e.message == (f"시편 {DCB}를 대상으로 켠 시험 레시피가 있어 지울 수 없습니다: {METHOD}. 테이프 정적 탭의 대상 시편에서 "
                         "먼저 끄세요") and tree(env) == before
    # 다른 프로그램이 project.json에서 지운 시편: 상태와 검사가 이름을 알린다
    m = env.ps.load()
    env.ps.save(replace(m, packages=tuple(p for p in m.packages if p.package_id != DCB)))
    assert states(env)[DCB] == ("재확정 필요", "알 수 없는 시편: dcb")
    assert env.svc.method_issues(METHOD)[0].message == "알 수 없는 시편: dcb"


def test_copy_and_delete(env):
    copy = env.svc.copy_method(METHOD)
    assert copy == replace(env.svc.method(METHOD), method_id=f"{METHOD}_t2")
    assert states(env)[DCB][0] == "미확정" and env.svc.methods() == (METHOD, f"{METHOD}_t2")
    assert "dcb_1, enf_1" in rejected(env.svc.delete_method, METHOD).message
    env.svc.delete_method(f"{METHOD}_t2")
    for cid in CASES:
        env.ps.delete_case(cid)
    env.svc.attach_run_usage(lambda rid: ("run-0001",) if rid == RENF else ())
    e = rejected(env.svc.delete_method, METHOD)
    assert f"시험 레시피 {METHOD}의 시편별 시험 모델을 쓰는 끝나지 않은 실행" in e.message and "run-0001" in e.message
    env.svc.attach_run_usage(lambda rid: ())
    env.svc.delete_method(METHOD)
    assert env.svc.methods() == () and f"{RDCB}/confirmed.json" in tree(env)        # 확정본은 남긴다


def test_a_folder_missing_from_the_list_is_adopted_on_save(env):
    index = env.root / "tape_recipes" / "index.json"
    index.write_text(json.dumps({"recipes": [RDCB, RENF]}), encoding="utf-8")
    assert env.svc.methods() == ()
    e = rejected(env.svc.new_method, METHOD)
    assert f"폴더 tape_recipes/{METHOD}/에 목록에 없는 시험 레시피 파일" in e.message
    env.svc.save_method(TapeMethod(METHOD, applies_to=(DCB, ENF)))
    assert env.svc.methods() == (METHOD,) and states(env) == {DCB: ("확정", ""), ENF: ("확정", "")}


# ---------------------------------------------------------------- 케이스 연결

def test_a_new_case_follows_the_confirmed_recipe(env):
    case = env.links.case_for_condition("tape", METHOD, "dcb_2", "spec_dcb")
    assert (case.test_id, case.orientation, case.condition_id, case.load) == (
        "tape.static@1", "front", METHOD, (("end_time", 0.03), ("velocity", 100.0)))
    env.ps.add_case(case, join_stages=False)
    assert env.links.autolink_new_case("dcb_2").strip() == f"시편별 시험 모델 {RDCB}를 케이스에 반영했습니다."
    assert linked(env, "dcb_2") == linked(env, "dcb_1")
    assert env.links.assign_case("dcb_2", METHOD, ENF) == f"시편별 시험 모델 {RENF}를 케이스에 반영했습니다."
    assert env.ps.load().case("dcb_2").specimen_id == "spec_enf"
    edit_jig(env, enf=EnfJig(span_mm=90.0))
    env.ps.add_case(replace(case, case_id="enf_2", specimen_id="spec_enf"), join_stages=False)
    note = env.links.autolink_new_case("enf_2")
    assert "시편별 시험 모델" in note and assign_needs_confirm(note) and linked(env, "enf_2") is None
    env.svc.save_method(TapeMethod("other"))
    assert rejected(env.links.assign_case, "dcb_2", "other", DCB).message == (
        "dcb: 시험 레시피 other의 대상이 아닙니다 — 대상 시편 탭에서 먼저 켜세요")


def test_a_case_of_another_test_is_not_linked(env):
    env.ps.add_case(CaseSpec("bend", "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                             (("end_time", 0.015), ("velocity", 100.0))), join_stages=False)
    e = rejected(env.ps.link_recipe, "tape", ["bend"], RDCB)
    assert e.message.startswith("테이프 정적 케이스가 아니어서 테이프 시험 레시피를 연결할 수 없다")


# ---------------------------------------------------------------- D4: 한 계획에 시편 여럿

def test_coupons_with_the_same_material_names_share_a_plan(env):
    pick = env.links.plan_package(["enf_1", "dcb_1"])
    assert (pick.package_id, pick.conflict, pick.message) == (DCB, False, "")       # 프로젝트에서 먼저 있는 시편
    assert dict(pick.cases) == {DCB: ("dcb_1",), ENF: ("enf_1",)}
    assert env.links.plan_package(["enf_1"]).package_id == ENF
    for cid in CASES:
        for plan in (DCB, ENF):
            errors, warnings, snap = compile_case(env, cid, plan)
            assert errors == [] and warnings == [] and snap.package.package_id == CASES[cid][0]


def test_coupons_with_other_material_names_do_not(env):
    edit_coupon(env, ENF, tape_material="psa")
    env.links.confirm_combos("tape", METHOD, (ENF,))
    pick = env.links.plan_package(["dcb_1", "enf_1"])
    assert pick.conflict and pick.package_id is None
    assert pick.message == ("단계의 시편들이 서로 다른 재료 이름을 씁니다: dcb(arm·tape), enf(arm·psa). 시편 설계 탭에서 "
                            "판·테이프 재료 이름을 맞추세요")
    ((path, msg),) = compile_case(env, "enf_1", DCB)[0]
    assert path == "cases.enf_1.test_recipe" and "시편 enf(arm·psa)와 계획의 시편 dcb(arm·tape)" in msg
    assert compile_case(env, "enf_1", ENF)[0] == [] and compile_case(env, "dcb_1", DCB)[0] == []


def test_a_case_must_use_the_recipe_of_its_own_coupon(env):
    """이름이 같아도 확정한 시편과 케이스의 시편이 다르면 오류다."""
    env.ps.link_recipe("tape", ["enf_1"], RDCB)
    for plan in (DCB, ENF):
        errors = dict(compile_case(env, "enf_1", plan)[0])
        assert set(errors) == {"cases.enf_1.test_recipe", "cases.enf_1.condition_id"}
        assert f"시험 모델 {RDCB}의 시편 dcb가 이 케이스의 시편 enf와 다릅니다" in errors["cases.enf_1.test_recipe"]
        assert f"{RENF}를 확정해 반영하세요" in errors["cases.enf_1.test_recipe"]


def test_a_package_in_the_plan_is_reported_once(env):
    """계획의 PKG가 이 시험에 쓸 수 없는 것이면 컴파일러가 알리므로 재료 이름은 따지지 않는다."""
    assert compile_case(env, "dcb_1", "pkg_a")[0] == []


# ---------------------------------------------------------------- 하중

def test_the_load_follows_the_data_and_the_confirmed_model(env):
    m = env.ps.load()
    for (cid, (pid, end)), periods in zip(CASES.items(), (30.0, 15.0)):
        load = TAPE_LINK.auto_load(env.app.project_files, m, m.case(cid), end)
        want = plan_load(build_assembly(m.package(pid).tape, TapeStaticJig()), ARM, end)
        assert load == {"end_time": want.time_s, "velocity": want.velocity_mm_s}
        assert load["end_time"] == pytest.approx(periods * want.period_s)
        assert 0.95 * load["velocity"] * load["end_time"] == pytest.approx(end)
    kept = replace(m.case("dcb_1"), load=(("end_time", 0.05), ("velocity", 1.0)), end_time_manual=True)
    load = TAPE_LINK.auto_load(env.app.project_files, m, kept, 10.0)
    assert load["end_time"] == 0.05 and load["velocity"] == pytest.approx(10.0 / (0.95 * 0.05))


def test_the_load_needs_a_confirmed_recipe_and_the_plate_values(env):
    m = env.ps.load()
    free = TAPE_LINK.with_link(m.case("dcb_1"), None, None)
    assert "확정한 시험 레시피가 없어" in rejected(TAPE_LINK.auto_load, env.app.project_files, m, free, 10.0).message
    bare = replace(m, baseline=ParameterSet.of({k: v for k, v in BASELINE.items() if k not in ("arm.rho", "arm.nu")}))
    e = rejected(TAPE_LINK.auto_load, env.app.project_files, bare, m.case("dcb_1"), 10.0)
    assert e.code is ErrorCode.INVALID_INPUT and "판 재료 'arm'의 푸아송비·밀도 값이 없어" in e.message
    assert "0보다 커야" in rejected(TAPE_LINK.auto_load, env.app.project_files, m, m.case("dcb_1"), 0.0).message


# ---------------------------------------------------------------- 모델

def builder(env, plan: str) -> ModelBuilder:  # noqa: ANN001
    m = env.ps.load()
    snaps = {h: env.svc.confirmed(rid, h) for rid, h in (TAPE_LINK.linked(m.case(c)) for c in CASES)}
    return ModelBuilder(env.app.registry, m.package(plan), FileProfileCatalog(env.root).mesh("aligned_hexa_v1"), snaps)


def test_the_model_comes_from_the_confirmed_coupon(env):
    """계획의 시편이 무엇이든 케이스마다 확정한 시편의 모델이 나온다."""
    m = env.ps.load()
    ids = set()
    for cid, (pid, _end) in CASES.items():
        built = [builder(env, plan).build(m.case(cid)) for plan in (DCB, ENF)]
        geo, recipe = built[0].geometry, env.svc.confirmed(f"{METHOD}--{pid}")
        assert built[0].model_id == built[1].model_id and built[0].fingerprint == built[1].fingerprint
        assert built[0].mesh.fingerprint() == recipe.mesh_fingerprint
        assert geo.package_id == pid and geo.tape.coupon == m.package(pid).tape and geo.tape.jig == recipe.jig
        assert geo.flexure is None and geo.jigs == () and geo.layer_z == pytest.approx((0.0, 3.0, 3.2, 6.2))
        assert built[0].profile == TapeStatic().profile(m.case(cid))
        ids.add(built[0].model_id)
    assert len(ids) == 2
    slow = replace(m.case("dcb_1"), load=(("end_time", 0.2), ("velocity", 5.0)))
    assert builder(env, DCB).build(slow).model_id in ids                            # 하중은 모델을 바꾸지 않는다


def test_dcb_and_enf_peaks_are_not_ranked_together(env):
    groups = [TAPE_LINK.rank_group(env.svc.confirmed(rid)) for rid in (RDCB, RENF)]
    assert groups == ["dcb", "enf"]


def test_the_same_jig_on_another_coupon(env):
    """설계안: 저장한 방법이 그 뒤 바뀌어도 케이스의 확정본과 같은 지그로 다른 시편을 확정한다."""
    env.ps.update_package(tape_package("dcb_w", replace(coupon(env), width_mm=20.0)))
    old = env.svc.confirmed(RDCB)
    edit_jig(env, dcb=DcbJig(block_length_mm=30.0))
    case, recipe = TAPE_LINK.for_package(env.svc, env.ps.load().case("dcb_1"), "dcb_w")
    assert TAPE_LINK.linked(case) == (f"{METHOD}--dcb_w", recipe.recipe_hash)
    assert recipe.jig == old.jig and recipe.package.tape.width_mm == 20.0
    same, again = TAPE_LINK.for_package(env.svc, env.ps.load().case("dcb_1"), DCB)
    assert (same, again) == (env.ps.load().case("dcb_1"), old)

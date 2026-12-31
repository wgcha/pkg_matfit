"""테이프 시편을 저장한 프로젝트(계약 stage27b-coupon-tab §1~§6): 저장·다시 열기·저장 거절, 재료 처음 값·재료카드 거절·피팅
후보, 삭제, 테이프 시편을 받지 않는 시험들, 에이전트의 읽기·고치기. 치수는 모두 일반 예시값이고 솔버는 Mock이다.

프로젝트: `tests/fixtures/verify_project.py`(PKG 2개, 굽힘 방법 bend_m, CHIT 방법 chit_m, 카드 4장) — 한 번 만들고 복사한다.
"""
from __future__ import annotations

import dataclasses
import json

import pytest

from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application.project_service import without_package
from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import TAPE_UNSUPPORTED_MSG, is_tape, tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_coupon import ARM_DEFAULTS, default_coupon, new_coupon
from ap_pkg_matfit.domain.verify import VerifyVariant
from tests.fixtures.agent_host import make_host
from tests.fixtures.package_models import synthetic_package_bytes
from tests.fixtures.verify_project import A, B, Env, VerifyTemplate, copy_env, study_of, verify_template

DCB, ENF = default_coupon("dcb"), default_coupon("enf")
CARD_TAPE = "테이프 재료에는 재료카드를 쓸 수 없습니다 — 값을 직접 넣으세요"
CARD_ARM = "시편의 판에는 원본 카드를 쓸 수 없습니다 — 값 카드를 고르거나 값을 직접 넣으세요"
REG = build_toolset()


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VerifyTemplate:
    return verify_template(tmp_path_factory.mktemp("tape_tpl"))


@pytest.fixture()
def env(template, tmp_path, monkeypatch) -> Env:
    return copy_env(template, tmp_path, monkeypatch)


@pytest.fixture()
def app(env):  # noqa: ANN201
    a = env.app()
    a.project_service.update_package(tape_package("dcb", DCB))
    return a


def rejected(fn, *args, **kw) -> MatfitError:  # noqa: ANN001, ANN002, ANN003
    with pytest.raises(MatfitError) as e:
        fn(*args, **kw)
    return e.value


def path_of(e: MatfitError) -> str:
    (issue,) = e.issues
    return issue.path


# ---------------------------------------------------------------- 저장·다시 열기

def test_saved_coupons_come_back(env, app):
    enf = tape_package("enf", new_coupon("enf", like=DCB))
    app.project_service.update_package(enf)
    again = env.app().project_service.load()
    assert again.package("dcb") == tape_package("dcb", DCB) and again.package("enf") == enf
    assert [p.package_id for p in again.packages if is_tape(p)] == ["dcb", "enf"]
    text = (env.root / "project.json").read_text(encoding="utf-8")
    assert text.count('"tape":{') + text.count('"tape": {') == 2          # PKG에는 새 칸이 없다


def test_a_project_without_coupons_is_written_as_before(env):
    app = env.app()
    before = (env.root / "project.json").read_bytes()
    app.project_service.update_package(tape_package("dcb", DCB))
    app.specimens.delete("dcb")
    assert (env.root / "project.json").read_bytes() == before


def test_a_short_bond_is_saved(app):
    short = dataclasses.replace(DCB, crack_length_mm=135.0)               # 붙은 길이 15 mm: 경고일 뿐이다
    app.project_service.update_package(tape_package("dcb", short))
    assert app.project_service.load().package("dcb").tape == short


@pytest.mark.parametrize(("pid", "change", "path"), [
    ("dcb", {"crack_length_mm": 150.0}, "package.tape.crack_length_mm"),
    ("dcb", {"width_mm": 0.0}, "package.tape.width_mm"),
    ("dcb", {"tape_material": "arm"}, "package.tape.tape_material"),
    ("DCB 1", {}, "package.package_id"),
    ("d" * 22, {}, "package.package_id"),
    (A, {}, "package.package_id"),                                        # PKG가 쓰는 ID
])
def test_bad_coupons_are_not_saved(env, app, pid, change, path):
    before = (env.root / "project.json").read_bytes()
    e = rejected(app.project_service.update_package, tape_package(pid, dataclasses.replace(DCB, **change)))
    assert e.code is ErrorCode.INVALID_INPUT and path_of(e) == path
    assert (env.root / "project.json").read_bytes() == before


def test_a_package_does_not_replace_a_coupon(app):
    ps = app.project_service
    e = rejected(ps.update_package, dataclasses.replace(ps.load().package(B), package_id="dcb"))
    assert path_of(e) == "package.package_id" and "이미 테이프 시편이 쓰는 ID" in e.message
    assert is_tape(ps.load().package("dcb"))


def test_a_rejected_import_leaves_no_files(env, app):
    """시편이 쓰는 ID·너무 긴 새 ID로 가져오면 거절하고, 원본·판독 파일도 남기지 않는다."""
    before = (env.root / "project.json").read_bytes()
    for pid, why in (("dcb", "dcb는 이미 테이프 시편이 쓰는 ID입니다"), ("p" * 22, "21자 이하여야 한다")):
        assert why in str(rejected(app.packages.import_package, synthetic_package_bytes("a"), pid, name="a.k"))
        assert not (env.root / "inputs" / "packages" / pid).exists()
    assert (env.root / "project.json").read_bytes() == before


def test_stray_blocks_in_a_coupon_do_not_block_saving(env, app):
    """손으로 고친 파일의 시편에 블록 정보가 섞여 있어도 저장되고(블록은 지운다), PKG와 겹친 ID에는 겹쳤다고 알린다."""
    doc = json.loads((env.root / "project.json").read_text(encoding="utf-8"))
    for p in doc["packages"]:
        if p["package_id"] == "dcb":
            p["blocks"] = [{"name": "b", "length_mm": 10.0, "width_mm": 10.0}]
    (env.root / "project.json").write_text(json.dumps(doc), encoding="utf-8")
    ps = env.app().project_service
    assert ps.load().package("dcb").blocks
    wide = tape_package("dcb", dataclasses.replace(DCB, width_mm=20.0))
    ps.update_package(wide)
    assert ps.load().package("dcb") == wide
    assert f"{A}는 이미 PKG가 쓰는 ID입니다" in str(rejected(ps.update_package, tape_package(A, DCB)))


# ---------------------------------------------------------------- 재료

def test_first_values_come_from_the_reference_table(app):
    got = app.knowledge.coupon_defaults(dataclasses.replace(DCB, arm_material="plate", tape_material="psa"))
    fam = app.knowledge.family("polymer.psa")
    typical = {p.name: p.typical for p in fam.params}
    assert set(got) == {"plate", "psa"} and got["plate"] == ARM_DEFAULTS
    assert set(got["psa"]) == {"rho", "nu", "static_e", "coh_t0", "coh_s0", "coh_g1c"}      # 파괴에너지 II는 공개 값이 없다
    assert got["psa"] == {k: typical[k] for k in got["psa"]}


@pytest.mark.parametrize(("material", "card", "why"), [
    ("tape", "elastic", CARD_TAPE), ("tape", "soil", CARD_TAPE), ("arm", "soil", CARD_ARM)])
def test_cards_a_coupon_cannot_use(env, app, material, card, why):
    before = (env.root / "project.json").read_bytes()
    for call in (app.project_service.check_material_card, app.project_service.apply_material_card):
        e = rejected(call, material, env.cards[card])
        assert (path_of(e), e.message) == ("material", why)
    assert (env.root / "project.json").read_bytes() == before


def test_the_arm_takes_a_value_card(env, app):
    ps = app.project_service
    ps.apply_material_card("arm", env.cards["elastic"])
    assert ps.load().baseline.as_dict()["arm.static_e"] == 210000.0
    ps.update_package(tape_package("dcb", dataclasses.replace(DCB, width_mm=20.0)))           # 다시 저장할 수 있다
    assert ps.load().card_link("arm") is not None


def test_a_name_with_a_card_cannot_become_the_tape(env, app):
    ps = app.project_service
    m = ps.load()
    emc = m.package(A).layers[-1].material
    ps.apply_material_card(emc, env.cards["elastic"])
    e = rejected(ps.update_package, tape_package("dcb", dataclasses.replace(DCB, tape_material=emc)))
    assert path_of(e) == "package.tape.tape_material"
    assert f"재료 {emc}에 재료카드가 연결돼 있습니다 — 다른 재료 이름을 쓰세요" in e.message
    ps.update_package(tape_package("dcb", dataclasses.replace(DCB, arm_material=emc)))        # 값 카드는 판에 쓸 수 있다
    ps.apply_material_card(ps.load().package(B).layers[0].material, env.cards["soil"])
    raw = ps.load().package(B).layers[0].material
    e = rejected(ps.update_package, tape_package("dcb", dataclasses.replace(DCB, arm_material=raw)))
    assert path_of(e) == "package.tape.arm_material"


def test_fit_keys_of_a_coupon(app):
    ps = app.project_service
    keys = {o.key: o for o in ps.fit_key_options("static", "dcb")}
    assert {"tape.coh_t0", "tape.coh_s0", "tape.coh_g1c", "tape.coh_g2c"} <= set(keys)
    assert keys["tape.coh_t0"].enabled
    assert not keys["arm.static_e"].enabled and "탄성으로 계산해" in keys["arm.static_e"].reason
    assert {k.split(".")[0] for k in keys} == {"arm", "tape"}
    assert not {k.split(".")[0] for k in (o.key for o in ps.fit_key_options("static"))} & {"arm", "tape"}


def test_a_shared_name_keeps_the_package_model(app):
    """PKG와 같은 재료 이름을 테이프로 써도 PKG의 피팅 후보가 점착 요소로 바뀌지 않는다."""
    ps = app.project_service
    before = ps.fit_key_options("static")
    emc = ps.load().package(A).layers[-1].material
    ps.update_package(tape_package("dcb", dataclasses.replace(DCB, tape_material=emc)))
    assert ps.fit_key_options("static") == before


# ---------------------------------------------------------------- 삭제

def test_delete_a_coupon(app):
    ps = app.project_service
    m = ps.load()
    ps.save(dataclasses.replace(m, baseline=ParameterSet.of({**m.baseline.as_dict(), "tape.coh_t0": 0.6}),
                                specimens=(*m.specimens, Specimen("spec_dcb", "dcb"))))
    app.specimens.delete("dcb")
    after = ps.load()
    assert after.package("dcb") is None and after.packages == m.packages[:-1]
    assert after.baseline.as_dict()["tape.coh_t0"] == 0.6                 # 재료 값은 남는다
    assert after.specimens == m.specimens                                 # 쓰지 않는 연결은 같이 지운다


def test_a_used_coupon_is_not_deleted_without_its_cases(app):
    ps = app.project_service
    assert rejected(app.specimens.delete, "nope").code is ErrorCode.NOT_FOUND
    m = ps.load()
    ps.save(dataclasses.replace(
        m, specimens=(*m.specimens, Specimen("spec_dcb", "dcb")),
        cases=(*m.cases, dataclasses.replace(m.case("b_front"), case_id="t_1", specimen_id="spec_dcb", condition_id=None,
                                             bend_recipe_id=None, bend_recipe_hash=None))))
    e = rejected(app.specimens.delete, "dcb")
    assert e.code is ErrorCode.INVALID_INPUT and "t_1" in e.message and ps.load().package("dcb") is not None


# ---------------------------------------------------------------- 테이프 시편을 받지 않는 시험

def test_bending_and_impact_methods_reject_a_coupon(app):
    pkg = app.project_service.load().package("dcb")
    bend, rig = app.bend_recipes, app.rig_recipes
    (issue,) = bend.package_issues(bend.method("bend_m"), pkg)
    assert (issue.path, issue.message) == ("applies_to.dcb", f"PKG dcb: {TAPE_UNSUPPORTED_MSG}")
    assert any(TAPE_UNSUPPORTED_MSG in i.message for i in rig.package_issues(rig.method("chit_m"), pkg))
    assert TAPE_UNSUPPORTED_MSG in str(rejected(bend.confirm_combo, "bend_m", "dcb"))
    assert TAPE_UNSUPPORTED_MSG in str(rejected(rig.confirm_combo, "chit_m", "dcb"))


def test_recipes_reject_a_coupon(env, app):
    text = (env.root / env.fx.recipe_path).read_text(encoding="utf-8")
    assert f"package: {A}" in text
    rel = "recipes/on_tape.yaml"
    (env.root / rel).write_text(text.replace(f"package: {A}", "package: dcb"), encoding="utf-8")
    found = [i for i in app.run_service.validate_recipe(rel, None) if i.path == "package.kind"]
    assert found and all(i.severity == "error" and TAPE_UNSUPPORTED_MSG in i.message for i in found)


@pytest.mark.parametrize(("test_id", "case"), [("bending.3point@1", "b_front"), ("impact.chit@1", "c_new")])
def test_virtual_tests_reject_a_coupon(app, test_id, case):
    spec = DesignStudySpec("on_tape", test_id, (case,), A, "aligned_hexa_v1", (DesignVariant("v", ("card",), "", "dcb"),),
                           ("peak_force",), "mock_test")
    e = rejected(app.virtual_test_service.run_comparison, spec, app.profile_catalog.execution("mock_test"))
    assert any(TAPE_UNSUPPORTED_MSG in i.message for i in e.issues)


def test_verify_rejects_a_coupon(env, app):
    found = app.verify.check(study_of(env, ("b_front", "b_rear", "c_new"), VerifyVariant("t", "테이프", "dcb")))
    assert [(i.path, i.message) for i in found] == [("variants.t.package_id", TAPE_UNSUPPORTED_MSG)]


def test_the_recipe_library_leaves_coupons_out(app):
    for kind in ("bend", "rig"):
        assert app.recipe_library.packages(kind) == (A, B)


# ---------------------------------------------------------------- 에이전트

class Agent:
    def __init__(self, ctx, app) -> None:  # noqa: ANN001
        self.ctx, self.app, self.ps = ctx, app, app.project_service

    def call(self, name: str, **args):  # noqa: ANN003, ANN201
        return REG.call(self.ctx, name, args)

    def get(self, **args) -> dict:  # noqa: ANN003
        out = self.call("package_get", **args)
        assert out["ok"], out.get("error")
        return out["data"]

    def patch(self, pid: str = "dcb", **args) -> dict:  # noqa: ANN003
        return self.call("package_patch", package_id=pid, expected_manifest_hash=self.ps.manifest_hash(), **args)


@pytest.fixture()
def agent(env, tmp_path, monkeypatch) -> Agent:
    host = make_host(tmp_path, monkeypatch)
    a = host.host.open_project(env.root)
    a.project_service.update_package(tape_package("dcb", DCB))
    return Agent(host.ctx(a, Mode.ASSIST), a)


def test_agent_reads_and_patches_a_coupon(agent):
    row = next(p for p in agent.get()["packages"] if p["package_id"] == "dcb")
    assert (row["kind"], row["layers_n"], row["materials"]) == ("tape", 3, ["arm", "tape"])
    one = agent.get(package_id="dcb")
    assert one["tape"] == dataclasses.asdict(DCB)
    want = {**one["tape"], "crack_length_mm": 135.0, "tape_material": "psa"}
    out = agent.patch(tape={k: v for k, v in want.items() if k != "kind"})
    assert out["ok"], out.get("error")
    assert out["data"]["changed"] == ["tape.crack_length_mm", "tape.tape_material"]
    (warning,) = out["data"]["warnings"]
    assert "15 mm" in warning
    again = agent.get(package_id="dcb")
    assert again["tape"] == want and again["layers"][1]["material"] == "psa"
    same = agent.patch(tape={k: v for k, v in want.items() if k != "kind"})
    assert same["data"]["changed"] == [] and same["data"]["manifest_hash"] == out["data"]["manifest_hash"]


@pytest.mark.parametrize(("pid", "args", "message"), [
    ("dcb", {"width_mm": 20.0}, "테이프 시편은 tape 칸으로 고칩니다"),
    ("dcb", {"layers": [{"index": 1, "thickness_mm": 0.3}]}, "테이프 시편은 tape 칸으로 고칩니다"),
    (B, {"tape": {"width_mm": 20.0}}, f"PKG {B}는 테이프 시편이 아닙니다"),
    ("dcb", {"tape": {"crack_length_mm": 150.0}}, "시편 길이 150 mm보다 짧아야 합니다"),
])
def test_agent_patch_is_rejected(agent, pid, args, message):
    before = agent.ps.manifest_hash()
    err = agent.patch(pid, **args)["error"]
    assert err["code"] == "INVALID_INPUT" and message in err["message"]
    assert agent.ps.manifest_hash() == before


def test_agent_says_a_coupon_has_no_information(agent, env):
    """`tape`가 빈 손상 파일: "테이프 시편이 아닙니다"가 아니라 정보가 없다고 알리고 사람에게 넘긴다."""
    path = env.root / "project.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    next(p for p in doc["packages"] if p["package_id"] == "dcb")["tape"] = None
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert agent.get(package_id="dcb")["kind"] == "tape"
    for args in ({"tape": {"width_mm": 20.0}}, {"width_mm": 20.0}):
        err = agent.patch(**args)["error"]
        assert err["code"] == "INVALID_INPUT" and "테이프 시편 dcb에 치수와 재료 정보가 없어" in err["message"], args
    agent.app.specimens.delete("dcb")
    assert agent.ps.load().package("dcb") is None


def test_agent_cannot_rename_a_classified_tape(agent):
    agent.ps.set_material_families({"tape": "polymer.psa"})
    err = agent.patch(tape={"tape_material": "psa"})["error"]
    assert err["code"] == "POLICY_DENIED" and err["issues"][0]["path"] == "tape.tape_material"
    assert err["detail"]["reason"] == "MATERIAL_CLASSIFIED" and "index" not in err["detail"]


@pytest.mark.parametrize(("kind", "method"), [("bend", "bend_m"), ("rig", "chit_m")])
def test_agent_confirm_does_not_leave_a_rejected_target(env, tmp_path, monkeypatch, kind, method):
    """combo_confirm이 거절한 테이프 시편·그 시험에 못 쓰는 가져온 PKG는 대상 PKG에 남지 않는다. 원래 있던 대상은 그대로."""
    host = make_host(tmp_path, monkeypatch)
    app = host.host.open_project(env.root)
    app.project_service.update_package(tape_package("dcb", DCB))
    app.packages.import_package(synthetic_package_bytes("a"), "pkg_imp", name="a.k")
    agent = Agent(host.ctx(app, Mode.OPERATE), app)
    svc = app.recipe_links.service(kind)
    for pid in ("dcb", "pkg_imp") if kind == "bend" else ("dcb",):
        out = agent.call("combo_confirm", kind=kind, method_id=method, package_ids=[pid],
                         expected_manifest_hash=agent.ps.manifest_hash())
        assert out["ok"], out.get("error")
        (row,) = out["data"]["results"]
        assert not row["ok"] and row["message"] and out["data"]["added_applies_to"] == []
        assert tuple(svc.applies_to(method)) == (A, B)
        assert not list(env.root.glob(f"**/*--{pid}*"))


def test_a_removed_target_does_not_block_saving_the_method(env, app):
    """대상 PKG에 남아 있던 ID를 프로젝트에서 지웠어도 그 시험 레시피를 저장할 수 있고, 저장하면 그 ID는 빠진다."""
    svc = app.recipe_links.service("bend")
    app.recipe_links.set_applies_to("bend", "bend_m", [A, B, "dcb"])
    ps = app.project_service
    ps.save(without_package(ps.load(), "dcb"))                            # 대상은 그대로 두고 project.json에서만 뺀다
    m = svc.method("bend_m")
    assert "dcb" in m.applies_to
    app.recipe_links.save_method("bend", m)
    assert tuple(svc.applies_to("bend_m")) == (A, B)
    assert "알 수 없는 패키지" in str(rejected(app.recipe_links.set_applies_to, "bend", "bend_m", [A, B, "dcb"]))


def test_agent_answers_for_packages_do_not_change(agent):
    with_coupon = [agent.get(package_id=p) for p in (A, B)]
    listed = [p for p in agent.get()["packages"] if p["package_id"] != "dcb"]
    agent.app.specimens.delete("dcb")
    assert [agent.get(package_id=p) for p in (A, B)] == with_coupon and agent.get()["packages"] == listed
    assert not any("tape" in p for p in with_coupon)
    out = agent.patch(B, width_mm=13.0)
    assert out["ok"] and "warnings" not in out["data"]

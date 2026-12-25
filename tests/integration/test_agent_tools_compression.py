"""에이전트 도구의 압축 시험(단계 29 C3b, 계약 stage29 §11, toolset 0.13.0): 압축 시편 package_get·package_patch(모양·치수·
재료), 압축 시험 레시피 method_get·method_patch(평판 마찰·요소 크기), case_add의 방식(준정적·충격)·속도·질량, 속도 고르기에
쓰는 fit_key_options의 test·role joint. 합격 기준은 도구로 바꾸지 못한다는 규칙은 그대로다(plan_draft 입력에 gate가 없음).

치수·재료 값은 교과서 예시값(tests/fixtures/compression.py)이다.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, dumps
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC
from tests.fixtures.agent_host import make_host
from tests.fixtures.compression import CYL, METHOD, compression_registered, make_compression_project

REG = build_toolset()
KIND = "compression"


def _call(ctx, name, args):
    env = REG.call(ctx, name, args)
    assert len(dumps(env).encode("utf-8")) <= MAX_RESULT_BYTES + 400
    return env


def _ok(ctx, name, args):
    env = _call(ctx, name, args)
    assert env["ok"], env.get("error")
    return env["data"]


def _err(ctx, name, args):
    env = _call(ctx, name, args)
    assert not env["ok"], env.get("data")
    return env["error"]


def _state(root: Path) -> dict[str, bytes]:
    """프로젝트의 저장 내용(기록·잠금 파일은 뺀다)."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
            and not {"agent", ".runtime"} & set(p.relative_to(root).parts) and not p.name.startswith(".lock")}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """(문맥, App, 프로젝트 폴더): PKG `pkg_a`, 압축 시편 cyl·box·fru(재료 al), 방법 comp_std(확정), 케이스 3개."""
    with compression_registered():
        fx, _ = make_compression_project(tmp_path)
        hf = make_host(tmp_path, monkeypatch)
        app = hf.host.open_project(fx.root)
        yield hf.ctx(app, Mode.ASSIST), app, Path(fx.root)


def _hash(app) -> str:
    return app.project_service.manifest_hash()


# ---------------------------------------------------------------- package_get · package_patch

def test_package_get_shows_the_shape_and_only_its_sizes(world):
    ctx, _app, root = world
    before = _state(root)
    rows = {r["package_id"]: r for r in _ok(ctx, "package_get", {})["packages"]}
    assert rows[CYL]["kind"] == "compression" and rows["pkg_a"]["kind"] == "layered"
    cyl = _ok(ctx, "package_get", {"package_id": CYL})
    assert cyl["compression"] == {"shape": "cylinder", "height_mm": 10.0, "diameter_mm": 10.0, "material": "al"}
    assert _ok(ctx, "package_get", {"package_id": "box"})["compression"] == {
        "shape": "box", "height_mm": 10.0, "length_mm": 10.0, "width_mm": 8.0, "material": "al"}
    assert _ok(ctx, "package_get", {"package_id": "fru"})["compression"] == {
        "shape": "frustum", "height_mm": 10.0, "diameter_mm": 10.0, "top_diameter_mm": 8.0, "material": "al"}
    assert "compression" not in _ok(ctx, "package_get", {"package_id": "pkg_a"})
    assert _state(root) == before


def test_package_patch_changes_the_shape_and_unconfirms_the_combo(world):
    ctx, app, _root = world
    d = _ok(ctx, "package_patch", {"package_id": CYL, "expected_manifest_hash": _hash(app),
                                   "compression": {"shape": "frustum", "top_diameter_mm": 6.0, "height_mm": 12.0}})
    assert d["changed"] == ["compression.shape", "compression.height_mm", "compression.top_diameter_mm"]
    assert d["height_mm"] == 12.0 and [r["state"] for r in d["stale_combos"]] == ["reconfirm"]
    c = app.project_service.load().package(CYL).compression
    assert (c.shape, c.height_mm, c.diameter_mm, c.top_diameter_mm, c.material) == ("frustum", 12.0, 10.0, 6.0, "al")
    got = _ok(ctx, "package_get", {"package_id": CYL})["compression"]
    assert got["shape"] == "frustum" and got["top_diameter_mm"] == 6.0
    same = _ok(ctx, "package_patch", {"package_id": CYL, "expected_manifest_hash": _hash(app),
                                      "compression": {"height_mm": 12.0}})
    assert same["changed"] == []                                     # 같은 값 = 쓰지 않음


def test_package_patch_warns_about_a_squat_specimen(world):
    """H/D가 낮은 시편(마찰이 결과를 크게 바꿈)은 쓰되 경고를 돌려준다(화면 시편 설계 탭과 같은 검사)."""
    ctx, app, _root = world
    d = _ok(ctx, "package_patch", {"package_id": CYL, "expected_manifest_hash": _hash(app),
                                   "compression": {"height_mm": 3.0}})
    assert d["changed"] == ["compression.height_mm"] and d["warnings"]


@pytest.mark.parametrize("args, path", [
    ({"package_id": CYL, "compression": {"shape": "cone"}}, "compression.shape"),
    ({"package_id": CYL, "compression": {"diameter_mm": -1.0}}, "compression.diameter_mm"),
    ({"package_id": CYL, "compression": {"height_mm": 0.0}}, "compression.height_mm"),
    ({"package_id": CYL, "layers": [{"index": 0, "thickness_mm": 1.0}]}, "compression"),
    ({"package_id": "pkg_a", "compression": {"height_mm": 5.0}}, "compression"),
])
def test_package_patch_refuses_wrong_values_and_writes_nothing(world, args, path):
    ctx, app, root = world
    before = _state(root)
    err = _err(ctx, "package_patch", {**args, "expected_manifest_hash": _hash(app)})
    assert err["code"] == "INVALID_INPUT" and path in [i["path"] for i in err["issues"]]
    assert _state(root) == before


def test_package_patch_refuses_renaming_a_classified_specimen_material(world):
    """종류가 지정된 압축 시편 재료 이름 바꾸기는 POLICY_DENIED `MATERIAL_CLASSIFIED`(층 번호 없음)이고 파일은 한 바이트도 바뀌지
    않는다. 바꾸면 그 시편이 재료 종류(물리 타당성 검사·참고값표의 물리 한계)를 잃는다 — 이름 바꾸기는 사람이 GUI에서 한다."""
    ctx, app, root = world
    app.project_service.set_material_families({"al": "metal.aluminum"})
    before = _state(root)
    err = _err(ctx, "package_patch", {"package_id": CYL, "expected_manifest_hash": _hash(app),
                                      "compression": {"material": "al_new", "height_mm": 12.0}})
    assert err["code"] == "POLICY_DENIED" and err["hint"] == ["request_human_action"]
    assert err["detail"] == {"reason": "MATERIAL_CLASSIFIED", "material": "al", "family_id": "metal.aluminum",
                             "new_material": "al_new"}
    assert [i["path"] for i in err["issues"]] == ["compression.material"]
    assert _state(root) == before
    m = app.project_service.load()
    assert m.package(CYL).compression.material == "al" and m.family_of("al") == "metal.aluminum"


# ---------------------------------------------------------------- method_get · method_patch

def test_method_get_and_patch_friction_and_element_size(world):
    ctx, app, _root = world
    got = _ok(ctx, "method_get", {"kind": KIND, "method_id": METHOD})
    paths = [v["path"] for v in got["values"]]
    assert {"jig.friction_static", "jig.mesh.size_mm"} <= set(paths)
    labels = {v["path"]: v["label"] for v in got["values"]}
    assert labels["jig.friction_static"] == "평판 정지 마찰 μs" and labels["jig.mesh.size_mm"] == "요소 크기"
    d = _ok(ctx, "method_patch", {"kind": KIND, "method_id": METHOD, "base_hash": got["base_hash"],
                                  "changes": [{"path": "jig.friction_static", "value": "0.2"},
                                              {"path": "jig.mesh.size_mm", "value": "0.4"}],
                                  "expected_manifest_hash": _hash(app), "reconfirm": True})
    assert {r["path"]: r["new"] for r in d["changed"]} == {"jig.friction_static": 0.2, "jig.mesh.size_mm": 0.4}
    assert sorted(d["reconfirm_packages"]) == ["box", CYL, "fru"]
    method = app.recipe_links.service(KIND).method(METHOD)
    assert method.jig.friction_static == 0.2 and method.jig.mesh.size_mm == 0.4
    assert _ok(ctx, "combo_status", {"kind": KIND})["combos"][0]["state"] != "confirmed"


def test_method_patch_refuses_friction_out_of_range(world):
    ctx, app, root = world
    got = _ok(ctx, "method_get", {"kind": KIND, "method_id": METHOD})
    before = _state(root)
    err = _err(ctx, "method_patch", {"kind": KIND, "method_id": METHOD, "base_hash": got["base_hash"],
                                     "changes": [{"path": "jig.friction_static", "value": "5"}],
                                     "expected_manifest_hash": _hash(app)})
    assert err["code"] == "INVALID_INPUT" and _state(root) == before


# ---------------------------------------------------------------- case_add

def test_case_add_picks_impact_with_speed_and_mass(world):
    ctx, app, _root = world
    d = _ok(ctx, "case_add", {"kind": KIND, "condition_id": METHOD, "package_id": CYL, "case_id": "cyl_hit",
                              "test": COMPRESSION_IMPACT.test_id, "velocity_mm_s": 4000.0, "mass_g": 7.5,
                              "expected_manifest_hash": _hash(app)})
    assert d["test_id"] == COMPRESSION_IMPACT.test_id and d["linked"] is True
    case = app.project_service.load().case("cyl_hit")
    load = dict(case.load)
    assert case.test_id == COMPRESSION_IMPACT.test_id
    assert load["velocity"] == 4000.0 and load["mass"] == pytest.approx(7.5e-6)
    plain = _ok(ctx, "case_add", {"kind": KIND, "condition_id": METHOD, "package_id": CYL, "case_id": "cyl_slow",
                                  "velocity_mm_s": 0.5, "expected_manifest_hash": _hash(app)})
    assert plain["test_id"] == COMPRESSION_STATIC.test_id                 # test를 안 주면 처음 방식(준정적)
    assert dict(app.project_service.load().case("cyl_slow").load)["velocity"] == 0.5


@pytest.mark.parametrize("extra, path", [
    ({"mass_g": 5.0}, "mass_g"),                                          # 준정적에는 질량 칸이 없다
    ({"test": "tape.impact@1"}, "test"),                                  # 다른 연결의 시험
    ({"test": COMPRESSION_IMPACT.test_id, "mass_g": -1.0}, "mass_g"),
    ({"velocity_mm_s": 0.0}, "velocity_mm_s"),
])
def test_case_add_refuses_wrong_mode_values_and_writes_nothing(world, extra, path):
    ctx, app, root = world
    before = _state(root)
    err = _err(ctx, "case_add", {"kind": KIND, "condition_id": METHOD, "package_id": CYL, "case_id": "cyl_new",
                                 **extra, "expected_manifest_hash": _hash(app)})
    assert err["code"] == "INVALID_INPUT" and path in [i["path"] for i in err["issues"]]
    assert _state(root) == before


# ---------------------------------------------------------------- 속도 고르기(fit_key_options)

def test_fit_key_options_offers_rate_terms_for_the_joint_stage(world):
    """속도 항(cs_c·cs_p)은 기준값에 없어도 그 시험이 속도 값으로 쓰면 후보에 나온다. joint = 정적 값과 함께 찾는다."""
    ctx, _app, root = world
    before = _state(root)
    plain = {r["key"]: r for r in _ok(ctx, "fit_key_options", {"role": "static", "package_id": CYL})["keys"]}
    assert "al.sigma_y" in plain and "al.cs_c" not in plain
    joint = {r["key"]: r for r in _ok(ctx, "fit_key_options", {"role": "joint", "package_id": CYL,
                                                                "test": COMPRESSION_IMPACT.test_id})["keys"]}
    assert all(joint[k]["enabled"] for k in ("al.sigma_y", "al.etan", "al.cs_c", "al.cs_p"))
    dyn = {r["key"]: r for r in _ok(ctx, "fit_key_options", {"role": "dynamic", "package_id": CYL,
                                                              "test": COMPRESSION_IMPACT.test_id})["keys"]}
    assert dyn["al.cs_c"]["enabled"] and not dyn["al.sigma_y"]["enabled"]
    static = {r["key"]: r for r in _ok(ctx, "fit_key_options", {"role": "static", "package_id": CYL,
                                                                 "test": COMPRESSION_STATIC.test_id})["keys"]}
    assert "al.cs_c" not in static                                        # 준정적은 속도 값을 쓰지 않는다
    assert _state(root) == before

"""에이전트 도구가 테이프 시편에서도 되는가(계약 stage27c-tape-tab §9): PKG와 시편이 함께 있는 프로젝트에서 탐색 범위(`coh_*`),
재료 이름이 다른 시편을 한 단계에 넣을 때의 안내, 확정·미리보기의 거절. 지그 값·케이스 도구는 `test_agent_tools_method.py`."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.domain.geometry import tape_package
from tests.fixtures.agent_host import make_host
from tests.fixtures.tape_static import DCB, ENF, METHOD, make_tape_project

REG = build_toolset()


@pytest.fixture
def world(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    hf = make_host(tmp_path, monkeypatch)
    fx, _ = make_tape_project(tmp_path)
    app = hf.host.open_project(fx.root)
    ctx = hf.ctx(app, Mode.OPERATE)

    def call(name: str, **args):  # noqa: ANN003, ANN202
        spec = REG.get(name).input_schema["properties"]
        if "expected_manifest_hash" in spec:
            args.setdefault("expected_manifest_hash", app.project_service.manifest_hash())
        env = REG.call(ctx, name, args)
        return env["data"] if env["ok"] else env["error"]
    return SimpleNamespace(app=app, ps=app.project_service, call=call)


def _plan(w, *cases: str):  # noqa: ANN001, ANN202
    return w.call("plan_draft", recipe_id="t", stages=[{"stage_id": "fit", "test": "tape.static@1", "cases": ", ".join(cases),
                                                        "material_keys": "tape.coh_g1c", "max_evaluations": 4}])


def test_bounds_take_tape_and_pkg_values_together(world):
    data = world.call("bounds_set", bounds=[{"key": "tape.coh_g2c", "lower": 0.5, "upper": 2.0},
                                            {"key": "emc.static_e", "lower": 1.0e4, "upper": 3.0e4}],
                      limits=[{"key": "tape.coh_t0", "lower": 1.0, "upper": 50.0}])
    assert "code" not in data, data
    m = world.ps.load()
    assert dict((k, (lo, hi)) for k, lo, hi in m.search_bounds)["tape.coh_g2c"] == (0.5, 2.0)
    keys = {k["key"] for k in world.call("fit_key_options", role="static", package_id=DCB)["keys"]}
    assert {"tape.coh_t0", "tape.coh_g1c", "tape.coh_s0", "tape.coh_g2c"} <= keys
    # 점착 값은 테이프 재료에만 있다: PKG 재료와 판에는 없는 이름이다
    for key in ("emc.coh_t0", "arm.coh_t0", "tape.nope"):
        err = world.call("bounds_set", bounds=[{"key": key, "lower": 1.0, "upper": 2.0}])
        assert err["code"] == "INVALID_INPUT" and "모르는 재료 이름" in err["message"], key


def test_a_stage_of_both_coupons_uses_the_first_one(world):
    data = _plan(world, "dcb_1", "enf_1")
    assert "code" not in data, data
    text = world.app.project_files.read_bytes(data["recipe_path"]).decode("utf-8")
    assert f"package: {DCB}\n" in text


def test_coupons_with_other_material_names_are_explained(world):
    coupon = world.ps.load().package(ENF).tape
    world.ps.update_package(tape_package(ENF, replace(coupon, tape_material="tape_b")))
    assert world.app.recipe_links.confirm_combos("tape", METHOD, [ENF])[0].error is None
    err = _plan(world, "dcb_1", "enf_1")
    assert err["code"] == "INVALID_INPUT" and "단계의 시편들이 서로 다른 재료 이름을 씁니다: dcb(arm·tape), enf(arm·tape_b)" in err["message"]


def test_a_package_cannot_be_confirmed_for_the_tape_test(world):
    data = world.call("combo_confirm", kind="tape", method_id=METHOD, package_ids=["pkg_a"])
    [row] = data["results"]
    assert not row["ok"] and "테이프 시편(DCB·ENF)을 고르세요" in row["message"]
    assert world.app.recipe_links.service("tape").applies_to(METHOD) == (DCB, ENF)
    assert "테이프 시편(DCB·ENF)" in world.call("model_preview", kind="tape", method_id=METHOD, package_id="pkg_a")["message"]

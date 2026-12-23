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
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.tape_static import BASELINE, CASES, DCB, ENF, METHOD, TRUTH, add_measured_dataset, make_tape_project, write_tape_recipe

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


# ---------------------------------------------------------------- fit_advise의 재료 시작값(0.10.0)

KEYS = "tape.coh_t0, tape.coh_g1c, tape.coh_s0, tape.coh_g2c"


@pytest.fixture
def measured(world):  # noqa: ANN001, ANN201
    for cid, (kind, end) in CASES.items():
        add_measured_dataset(world.app, cid, end, kind)
    return world


def _advise(w, cases: str, test: str = "tape.static@1", keys: str = KEYS):  # noqa: ANN001, ANN202
    return w.call("fit_advise", stage_id="fit", test=test, keys=keys, case_ids=cases)


def test_fit_advise_gives_start_values_from_the_data(measured):
    data = _advise(measured, "dcb_1, enf_1")
    rows = {r["key"]: r for r in data["start_values"]}
    assert set(rows) == {*TRUTH, "tape.coh_e", "tape.coh_g"}
    assert all(set(r) == {"key", "value", "can_fit", "suggested", "note"} for r in rows.values())
    # 창과 같은 판정: 강도는 조심할 이유를 붙여 제안하고, 변위 오차에 약한 강성은 제안하지 않는다
    assert {k for k, r in rows.items() if r["suggested"]} == set(TRUTH)
    assert rows["tape.coh_g1c"]["note"] == "" and not rows["tape.coh_e"]["can_fit"]
    assert rows["tape.coh_g"]["can_fit"] and rows["tape.coh_g"]["note"].startswith("주의: 변위")
    for key, truth in TRUTH.items():
        assert rows[key]["value"] == pytest.approx(truth, rel=0.15 if rows[key]["can_fit"] else 2.0), key
    # 도구는 아무것도 쓰지 않는다: 재료 값은 material_propose로 제안하고 사람이 적용한다
    assert measured.ps.load().baseline.as_dict()["tape.coh_t0"] == BASELINE["tape.coh_t0"]


def test_fit_advise_only_estimates_the_named_cases(measured):
    data = _advise(measured, "dcb_1")
    assert {r["key"] for r in data["start_values"]} == {"tape.coh_e", "tape.coh_t0", "tape.coh_g1c"}
    by = {k["key"]: k for k in data["keys"]}
    assert by["tape.coh_s0"]["action"] == "either" and by["tape.coh_s0"]["reasons"] == ["TAPE_NO_COUPON"]


def test_fit_advise_of_a_run_uses_its_cases(measured):
    """실행을 주면 그 단계의 케이스로 추정한다. 표본이 모자라 DOE 근거가 없으면 이유도 시편 곡선으로 낸다."""
    rid = submit_and_run(measured.app, write_tape_recipe(measured.app.project_root, ("dcb_1",), keys=("tape.coh_g1c", "tape.coh_g2c"),
                                                         evaluations=2, batch=2))
    data = measured.call("fit_advise", stage_id="tape_fit", run_id=rid)
    assert {r["key"] for r in data["start_values"]} == {"tape.coh_e", "tape.coh_t0", "tape.coh_g1c"}
    by = {k["key"]: k for k in data["keys"]}
    assert by["tape.coh_g1c"]["reasons"] == ["IDENTIFIED"] and by["tape.coh_g2c"]["reasons"] == ["TAPE_NO_COUPON"]


def test_pkg_answers_have_no_start_values(measured):
    data = _advise(measured, "", "bending.3point@1", "emc.static_e")
    assert "code" not in data, data
    assert "start_values" not in data
    assert "start_values" not in _advise(measured, "")            # 케이스를 주지 않으면 추정하지 않는다

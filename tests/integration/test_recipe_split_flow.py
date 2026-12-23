"""시험 레시피(방법)·PKG 분리 끝까지 흐름(단계 18 E3, 계약 stage18e-recipe-split-ui.md §7): Mock 솔버·worker.

PKG 2(pkg_a·pkg_b) × 굽힘 방법 `bend_std`(front·rear) + CHIT 방법 `chit_rear` → [모두 확정](방법마다 `confirm_combos`)
→ 2단계 케이스별 하중에서 pkg_b 케이스 3개(`case_for_condition` → add_case → `autolink_new_case`) → 합성 데이터(Mock 참값)
→ 4단계 Stage에 pkg_b 케이스 → 계획 PKG 자동 맞춤(`plan_package`, 4단계 sync_package와 같은 규칙) → recipe 실행 worker →
succeeded, 동결 계획 스냅샷의 조합 = `bend_std--pkg_b`·`chit_rear--pkg_b`. 그다음 PKG 수정 → 컴파일 막힘 → [모두 확정] →
다시 실행. 화면이 부르는 입구(`App.recipe_links`)만 쓴다. 값은 모두 예시 값이다.
"""
from __future__ import annotations

import json
from collections import defaultdict

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.chit_project import chit_truth_curve
from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project, thicker
from tests.fixtures.make_project import TRUE_PARAMS, truth_curve

RECIPE = "recipes/split_flow.yaml"
# 하중 탭에서 pkg_b에 만드는 케이스: (케이스, 연결 종류, 조건)
PKG_B_CASES = (("bend_b_front", "bend", "bend_std:front"), ("bend_b_rear", "bend", "bend_std:rear"),
               ("chit_b_rear", "rig", CHIT_METHOD_ID))
_RECIPE = """schema_version: 1
id: split_flow
revision: 1
seed: 7
execution_profile: mock_test
project_inputs:
  package: @PKG@
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: static_fit
    test: bending.3point@1
    cases: [bend_b_front, bend_b_rear]
    material_keys: [die.static_e, emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 4
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
  - id: chit_fit
    test: impact.chit@1
    cases: [chit_b_rear]
    material_keys: [emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 4
    objective: impact_curve_damage_v1
    gate: {policy: stop, profile: impact_qualification_v1}
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""


@pytest.fixture()
def flow(tmp_path):
    fx = make_combo_project(tmp_path, cases=False, chit=True)
    return fx, fx.app()


def _confirm_all(app) -> dict[str, str]:  # noqa: ANN001
    """조합 현황 [모두 확정]: 이 탭(연결 종류)의 모든 방법 × 적용 PKG 중 확정이 아닌 칸 → 방법별 `confirm_combos`."""
    links = app.recipe_links
    out: dict[str, str] = {}
    for kind in ("bend", "rig"):
        todo: dict[str, list[str]] = defaultdict(list)
        for st in links.combo_table(kind):
            if st.package_id and st.state != "확정":
                todo[st.method_id].append(st.package_id)
        for m, pkgs in todo.items():
            for r in links.confirm_combos(kind, m, pkgs):
                assert r.error is None, r.error
                out[r.combo_id] = r.snapshot.recipe_hash
    return out


def _states(app) -> dict[str, str]:  # noqa: ANN001
    return {s.combo_id: s.state for s in app.recipe_links.combo_table()}


def _register_truth(app) -> None:  # noqa: ANN001
    """합성 시험 데이터: Mock 참값 곡선(굽힘 = 그 PKG 형상, CHIT = 연결 확정본) ±1% 반복 2개."""
    ps = app.project_service
    m = ps.load()
    params = m.baseline.merged(ParameterSet.of({k: v for k, v in TRUE_PARAMS.items() if k != "emc.dynamic_e"}))
    for cid, kind, _cond in PKG_B_CASES:
        case = m.case(cid)
        if kind == "bend":
            c = truth_curve(app, m.package("pkg_b"), case, params)
        else:
            rec = app.rig_recipes.confirmed(case.test_recipe_id, case.test_recipe_hash)
            c = chit_truth_curve(app, case, rec, params)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None, synthetic=True,
                            label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(cid, reps, BandSpec())  # noqa: SLF001 - 시험 보조(3단계 데이터 등록과 같은 저장)


def _errors(app) -> list[tuple[str, str]]:  # noqa: ANN001
    return [(i.path, i.message) for i in app.run_service.validate_recipe(RECIPE) if i.severity == "error"]


def _plan(root, run_id: str) -> dict:  # noqa: ANN001
    return json.loads((root / "runs" / run_id / "snapshot/plan.json").read_bytes())["plan"]


def _run(fx, app) -> dict:  # noqa: ANN001
    run_id = app.run_service.submit(RunRequest("recipe", RECIPE))
    assert app.worker.run_once() == run_id
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.SUCCEEDED, st
    return _plan(fx.root, run_id)


def _plan_combos(plan: dict) -> tuple[set[str], set[str]]:
    """동결 계획의 조합: 굽힘 케이스 연결(bend_recipe_id), CHIT 스냅샷(rig_recipes의 recipe_id)."""
    bend = {c.get("bend_recipe_id") for s in plan["stages"] for c in s["cases"] if c.get("bend_recipe_id")}
    rig = {r["recipe_id"] for r in plan["rig_recipes"]}
    return bend, rig


def test_split_flow_confirm_cases_data_plan_package_run_and_reconfirm(flow):
    fx, app = flow
    links, ps = app.recipe_links, app.project_service
    # 2단계: PKG 2 × 굽힘 방법(front·rear) + CHIT 방법 → 조합 4칸 모두 미확정 → [모두 확정]
    assert set(_states(app).values()) == {"미확정"} and len(_states(app)) == 4
    first = _confirm_all(app)
    assert set(first) == {"bend_std--pkg_a", "bend_std--pkg_b", "chit_rear--pkg_a", "chit_rear--pkg_b"}
    assert set(_states(app).values()) == {"확정"}
    # 2단계 케이스별 하중: pkg_b 케이스 3개 → 확정 조합이라 바로 연결
    spec = ps.specimen_for("pkg_b")
    for cid, kind, cond in PKG_B_CASES:
        ps.add_case(links.case_for_condition(kind, cond, cid, spec), join_stages=False)
        assert "반영했습니다" in links.autolink_new_case(cid), cid
    m = ps.load()
    assert {cid: links.case_combo(m.case(cid)) for cid, _k, _c in PKG_B_CASES} == {
        "bend_b_front": "bend_std--pkg_b", "bend_b_rear": "bend_std--pkg_b", "chit_b_rear": "chit_rear--pkg_b"}
    assert all(links.case_status(m.case(cid)).startswith("✓ ") for cid, _k, _c in PKG_B_CASES)
    # 3단계: 합성 데이터 등록
    _register_truth(app)
    # 4단계: Stage에 pkg_b 케이스(계획 PKG는 아직 pkg_a) → 컴파일이 계획 PKG를 막는다 → 자동 맞춤 = pkg_b
    ps.save_recipe(RECIPE, _RECIPE.replace("@PKG@", "pkg_a"))
    assert any("계획 패키지를 pkg_b로 바꾸세요" in msg for _p, msg in _errors(app)), _errors(app)
    pick = links.plan_package([cid for cid, _k, _c in PKG_B_CASES])
    assert (pick.package_id, pick.conflict) == ("pkg_b", False)
    ps.save_recipe(RECIPE, _RECIPE.replace("@PKG@", pick.package_id))
    assert _errors(app) == []
    # 실행(Mock worker) → 동결 계획 스냅샷 = 그 조합
    plan = _run(fx, app)
    assert plan["package"]["package_id"] == "pkg_b"
    assert _plan_combos(plan) == ({"bend_std--pkg_b"}, {"chit_rear--pkg_b"})
    assert {r["recipe_hash"] for r in plan["rig_recipes"]} == {first["chit_rear--pkg_b"]}

    # PKG 수정(pkg_b 형상) → pkg_b 행만 재확정 필요 → 컴파일 막힘
    thicker(app, "pkg_b")
    st = _states(app)
    assert {k: v for k, v in st.items() if k.endswith("--pkg_b")} == {"bend_std--pkg_b": "재확정 필요",
                                                                      "chit_rear--pkg_b": "재확정 필요"}
    assert {k: v for k, v in st.items() if k.endswith("--pkg_a")} == {"bend_std--pkg_a": "확정",
                                                                      "chit_rear--pkg_a": "확정"}
    stale = set(links.stale_cases())
    m = ps.load()
    assert all(links.case_status(m.case(cid), stale).startswith("⚠ 재확정 필요 ") for cid, _k, _c in PKG_B_CASES)
    errs = _errors(app)
    assert errs and {p.split(".")[1] for p, _msg in errs if p.startswith("cases.")} >= {"bend_b_front", "chit_b_rear"}
    with pytest.raises(MatfitError):
        app.run_service.submit(RunRequest("recipe", RECIPE))
    # [모두 확정] → pkg_b 조합만 새 확정본, 케이스는 새 확정본으로 다시 연결 → 다시 실행
    again = _confirm_all(app)
    assert set(again) == {"bend_std--pkg_b", "chit_rear--pkg_b"}
    assert again["chit_rear--pkg_b"] != first["chit_rear--pkg_b"]
    assert set(_states(app).values()) == {"확정"}
    m = ps.load()
    assert {m.case(cid).test_recipe_hash for cid, k, _c in PKG_B_CASES if k == "rig"} == {again["chit_rear--pkg_b"]}
    assert {m.case(cid).bend_recipe_hash for cid, k, _c in PKG_B_CASES if k == "bend"} == {again["bend_std--pkg_b"]}
    assert _errors(app) == []
    _register_truth(app)          # 바꾼 PKG로 다시 잰 시료(합성 데이터도 새 형상)
    plan = _run(fx, app)
    assert _plan_combos(plan) == ({"bend_std--pkg_b"}, {"chit_rear--pkg_b"})
    assert {r["recipe_hash"] for r in plan["rig_recipes"]} == {again["chit_rear--pkg_b"]}
    assert plan["package"]["layers"][1]["thickness_mm"] == pytest.approx(0.6)

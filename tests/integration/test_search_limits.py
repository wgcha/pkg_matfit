"""단계 17 A — 사용자 절대 한계: 저장·검사, 계획(hard 경계·limited), mock 실행에서 후보가 한계를 넘지 않음, 리포트."""
from __future__ import annotations

import dataclasses
import json

import pytest

from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from tests.fixtures.make_project import BASELINE, make_project, recipe_text, submit_and_run

F = 2.5          # 정답 = 초기값 × 2.5(자동 범위 ×0.5~×2 밖)
TRUTH = {"die.static_e": BASELINE["die.static_e"] * F, "emc.static_e": BASELINE["emc.static_e"] * F,
         "emc.dynamic_e": BASELINE["emc.static_e"] * F}
CAP = BASELINE["emc.static_e"] * 1.6      # emc 정적 E 절대 상한(정답보다 낮다)


def _project(tmp_path, budgets=(16, 12)):
    fx = make_project(tmp_path, true_params=TRUTH, n_cases=1, budgets=budgets, validation=False,
                      optimizer="adaptive_lhs@3")
    ps = fx.app().project_service
    ps.save(dataclasses.replace(ps.load(), search_bounds=()))          # 자동 범위(초기값 ×0.5~×2)
    return fx


def _plan(fx, budgets=(16, 12)):
    app = fx.app()
    catalog = FileProfileCatalog(fx.root)
    c = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(fx.root))
    return c.compile(load_recipe_text(recipe_text(1, budgets, False, optimizer="adaptive_lhs@3"), "yaml"),
                     catalog.execution("mock_test"), recipe_sha256="0" * 64)


def _static_space(plan):
    return next(st.search for st in plan.stages if st.stage_id == "static_fit")


def test_limits_save_load_and_validate(tmp_path):
    fx = _project(tmp_path)
    ps = fx.app().project_service
    m = ps.set_search_limits([("emc.static_e", None, CAP), ("die.static_e", 1.0e5, None), ("emc.nu", None, None)])
    assert ps.load().limits() == {"emc.static_e": (None, CAP), "die.static_e": (1.0e5, None)}   # 둘 다 빈 키는 버림
    assert m.search_limits == ps.load().search_limits
    for bad in ([("emc.static_e", 2.0, 1.0)], [("emc static_e", None, 1.0)],
                [("emc.static_e", None, 1.0), ("emc.static_e", None, 2.0)], [("emc.static_e", float("nan"), None)]):
        with pytest.raises(MatfitError):
            ps.set_search_limits(bad)
    raw = json.loads((fx.root / "project.json").read_text(encoding="utf-8"))
    assert raw["search_limits"] == [["die.static_e", 1.0e5, None], ["emc.static_e", None, CAP]]
    ps.set_search_limits([])
    assert ps.load().limits() == {} and ps.load().search_limits == ()


def test_plan_hard_bounds_follow_limits_and_old_plan_is_unchanged(tmp_path):
    fx = _project(tmp_path)
    ps = fx.app().project_service
    before = _plan(fx)
    sp0 = _static_space(before)
    assert sp0.limited == () and sp0.hard_upper == (5e5, 5e5)
    ps.set_search_limits([("emc.static_e", None, CAP)])
    sp = _static_space(_plan(fx))
    i = sp.keys.index("emc.static_e")
    assert sp.hard_upper[i] == CAP and sp.upper[i] == CAP                # 자동 범위도 한계로 자름
    assert sp.limited[i] == "upper" and sp.limited[1 - i] == ""
    ps.set_search_limits([])
    assert _plan(fx).plan_hash() == before.plan_hash()                    # 한계를 지우면 예전 계획과 같다


@pytest.mark.parametrize("limits, word", [
    ([("emc.static_e", None, BASELINE["emc.static_e"] * 0.9)], "절대 한계"),        # 초기값이 한계 밖
    ([("emc.static_e", 6.0e5, None)], "겹치지"),                                      # 모델 한계와 안 겹침
])
def test_bad_limit_blocks_compile(tmp_path, limits, word):
    fx = _project(tmp_path)
    fx.app().project_service.set_search_limits(limits)
    with pytest.raises(MatfitError) as e:
        _plan(fx)
    assert word in str(e.value) or any(word in i.message for i in (e.value.issues or ()))


def test_mock_run_never_crosses_limit_and_reports_it(tmp_path):
    fx = _project(tmp_path)
    app = fx.app()
    free = submit_and_run(app, fx.recipe_path)
    s_free = json.loads((fx.root / "runs" / free / "results/stage1/stage_result.json").read_bytes())
    vals_free = [dict(c["parameters"]["values"])["emc.static_e"] for c in s_free["candidates"]]
    assert max(vals_free) > CAP                                           # 한계가 없으면 넘어간다(지금 동작)
    app.project_service.set_search_limits([("emc.static_e", None, CAP)])
    rid = submit_and_run(app, fx.recipe_path)
    s1 = json.loads((fx.root / "runs" / rid / "results/stage1/stage_result.json").read_bytes())
    vals = [dict(c["parameters"]["values"])["emc.static_e"] for c in s1["candidates"]]
    assert len(vals) > 4 and max(vals) <= CAP
    notes = [e.detail for e in app.run_service.events(rid, 0) if e.message_code == MessageCode.SEARCH_SHIFTED]
    assert any("절대 한계" in n for n in notes)
    plan = json.loads((fx.root / "runs" / rid / "snapshot" / "plan.json").read_bytes())["plan"]
    sp = next(s["search"] for s in plan["stages"] if s["stage_id"] == "static_fit")
    assert "upper" in sp["limited"]
    html = (fx.root / "runs" / rid / "publish" / "report.html").read_text(encoding="utf-8")
    assert "절대 한계" in html
    html_free = (fx.root / "runs" / free / "publish" / "report.html").read_text(encoding="utf-8")
    assert "<th>절대 한계</th>" not in html_free

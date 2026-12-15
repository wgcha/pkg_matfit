"""절대 한계(stage17) 화면 끝-끝: 2. 모델 PKG 표에 넣은 절대 상한이 [PKG 저장] → 4. 최적화 Stage 탭 피팅 키 범위 →
[실행] 동결 계획(hard 경계) → 최적화기(adaptive_lhs@3) 실제 후보까지 전달되는지 본다."""
from __future__ import annotations

import dataclasses
import json

from ap_pkg_matfit.application.events import MessageCode
from tests.fixtures.make_project import BASELINE, make_project

F = 2.5          # 정답 = 초기값 × 2.5(자동 범위 ×0.5~×2 밖) → 한계가 없으면 최적화기가 범위를 넘어 따라간다
TRUTH = {"die.static_e": BASELINE["die.static_e"] * F, "emc.static_e": BASELINE["emc.static_e"] * F,
         "emc.dynamic_e": BASELINE["emc.static_e"] * F}
KEY = "emc.static_e"


def _run_from_stage_tab(win, app, fx) -> tuple[str, list[float], dict]:
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    page.picker.choose(fx.recipe_path)
    rid = page.run_plan()
    assert rid, page.message.text()
    assert app.worker.run_once() == rid
    s1 = json.loads((fx.root / "runs" / rid / "results/stage1/stage_result.json").read_bytes())
    vals = [dict(c["parameters"]["values"])[KEY] for c in s1["candidates"]]
    plan = json.loads((fx.root / "runs" / rid / "snapshot" / "plan.json").read_bytes())["plan"]
    sp = next(s["search"] for s in plan["stages"] if s["stage_id"] == "static_fit")
    return rid, vals, sp


def test_pkg_limit_reaches_stage4_plan_and_optimizer(make_window, tmp_path, pump):
    fx = make_project(tmp_path / "e", true_params=TRUTH, n_cases=1, budgets=(16, 12), validation=False,
                      optimizer="adaptive_lhs@3")
    app = fx.app()
    ps = app.project_service
    ps.save(dataclasses.replace(ps.load(), search_bounds=()))           # 자동 범위(초기값 ×0.5~×2)
    win = make_window(app)

    # 한계 없음: 4번 탭 [실행] → 최적화기가 시작 범위를 넘어 정답 쪽으로 간다(지금 동작)
    _free, vals_free, sp_free = _run_from_stage_tab(win, app, fx)
    i = sp_free["keys"].index(KEY)
    start_hi = sp_free["upper"][i]
    assert max(vals_free) > start_hi * 1.05
    assert "limited" not in sp_free

    # 2. 모델 > PKG 재료 표에 절대 상한(시작 범위 상한보다 조금 위, 정답보다 아래) 입력 → [PKG 저장]
    mp, mt = win.pages["model"], win.pages["model"].material_table
    mp.reload_project()
    cap = start_hi * 1.2
    assert cap < TRUTH[KEY]
    mt.set_limit(KEY, "", f"{cap:g}")
    assert pump(lambda: mt.key_bounds()[KEY][1].limited)
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().limits() == {KEY: (None, float(f"{cap:g}"))}
    cap = float(f"{cap:g}")

    # 4. 최적화 탭 피팅 키 후보 범위도 한계 안
    opt = next(o for o in ps.fit_key_options("static") if o.key == KEY)
    assert opt.upper <= cap

    # 4번 탭 [실행] → 동결 계획 hard 경계 = 한계, 모든 후보 ≤ 한계, 모니터 기록
    rid, vals, sp = _run_from_stage_tab(win, app, fx)
    assert sp["hard_upper"][i] == cap and sp["limited"][i] == "upper"
    assert sp["upper"][i] <= cap
    assert len(vals) > 4 and max(vals) <= cap
    assert max(vals) > start_hi                                          # 한계까지는 넓혀 간다(시작 상자에 갇히지 않음)
    notes = [e.detail for e in app.run_service.events(rid, 0) if e.message_code == MessageCode.SEARCH_SHIFTED]
    assert any("절대 한계" in n for n in notes), notes

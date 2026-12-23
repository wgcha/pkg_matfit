"""테이프 정적 시험을 화면으로 처음부터 끝까지(계약 stage27c-tape-tab §10 완료 기준 ①): 템플릿 → 지그 고침 → 확정 → 실행 → 합격 →
승인·발행, 그리고 빈 프로젝트에서 시편·시험 레시피·케이스·CSV 데이터·초기값 추정·새 계획·실행까지. 치수·재료 값은 예시 값이고 솔버는 Mock이다."""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.ui.pages.recipe_steps import DONE
from ap_pkg_matfit.ui.pages.stage_page import C_EVALS
from tests.fixtures.make_project import FakeClock, Sleeper
from tests.fixtures.tape_static import BASELINE, TRUTH, measured

SPAN = "enf.span_mm"
KEYS = ("tape.coh_t0", "tape.coh_g1c", "tape.coh_s0", "tape.coh_g2c")


def _open(root: Path):  # noqa: ANN202
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


def _go(win, key: str):  # noqa: ANN001, ANN202
    page = win.pages[key]
    win.tabs.setCurrentWidget(page)
    return page


def _press(button, tp, pump) -> None:  # noqa: ANN001
    """시험 탭의 단추를 누르고 배경 작업이 끝날 때까지 기다린다."""
    assert button.isEnabled(), button.toolTip()
    button.click()
    assert pump(lambda: not tp.task_busy(), 60), tp.message.text()


def _loads(app) -> dict[str, dict[str, float]]:  # noqa: ANN001
    return {c.case_id: dict(c.load) for c in app.project_service.load().cases}


def test_template_to_published_card(make_window, tmp_path, pump):
    # 1번: 템플릿으로 새 프로젝트
    from ap_pkg_matfit.ui.main_window import MainWindow
    first = MainWindow(_open(tmp_path / "start"), poll_interval_ms=50, app_factory=_open)
    env = first.pages["env"]
    env.new_location.setText(str(tmp_path / "work"))
    env.new_id.setText("tape_demo")
    env.template_combo.setCurrentIndex(env.template_combo.findData("tape_static"))
    root = env.create_from_template()
    first.close()
    assert root, env.template_message.text()
    app = _open(Path(root))
    win = make_window(app)

    # 2번: ENF 스팬을 고치면 ENF만 다시 확정하고, 그 케이스의 하중만 다시 계산한다
    mp = _go(win, "model")
    mp.sub_tabs.setCurrentIndex(mp.tab_index["tape"])
    tp = mp.test_panels["tape"]
    before = _loads(app)
    tp.method_editor.fields[SPAN].setValue(101.0)
    _press(tp.generate_btn, tp, pump)
    assert tp.message.text().startswith("미리보기 완료 · 통과 2/2")
    assert {k: s.state for k, s in tp._mine().items()} == {"dcb_demo": "확정", "enf_demo": "재확정 필요"}     # noqa: SLF001
    _press(tp.confirm_btn, tp, pump)
    assert tp.steps.states == [DONE, DONE, DONE], tp.message.text()
    after = _loads(app)
    assert after["dcb_1"] == before["dcb_1"] and after["enf_1"]["end_time"] != before["enf_1"]["end_time"]

    # 4번: 저장된 변수 넷을 모두 정할 수 있다 → 실행
    st = _go(win, "stage")
    st.picker.choose("recipes/tape_static.yaml")
    dlg = st.picker_dialog(0)
    assert pump(lambda: not dlg._judging, 60)                                                    # noqa: SLF001
    assert set(dlg.checked_keys()) == set(KEYS) and "정하기 어려움" not in " ".join(
        dlg.key_list.item(i).text() for i in range(dlg.key_list.count()))
    dlg.reject()
    st.table.cellWidget(0, C_EVALS).setValue(12)
    st.run_btn.click()
    rid = win.pages["auto"].panel.run_id
    assert rid, st.message.text() + st.result_label.text()

    # 5·6번: 합격 → 승인 → 물성 카드
    worker = threading.Thread(target=app.worker.run_once, daemon=True)
    worker.start()
    assert pump(lambda: not worker.is_alive(), 60)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    rep = _go(win, "report")
    rep.set_run(rid)
    rep.reviewer_edit.setText("eng.kim")
    rep.reason_edit.setPlainText("예시 데이터로 확인")
    assert rep.approve_btn.isEnabled()
    rep.approve_btn.click()
    rep.publish_btn.click()
    assert rep.message.text().startswith("물성 카드 내보내기 완료(승인"), rep.message.text()
    assert "*MAT_COHESIVE" in (Path(root) / "runs" / rid / "publish" / "material.k").read_text(encoding="utf-8")


def test_from_nothing_to_a_finished_run(make_window, tmp_path, pump):
    app = _open(tmp_path / "blank")
    app.project_service.init_project("blank", "Blank")
    app.project_service.enable_test("bending")                   # 3점굽힘만 켠 빈 프로젝트(아무 시험도 없으면 탭을 모두 보인다)
    win = make_window(app)

    # 2번 시편 설계: 시편을 만들고 판·테이프의 재료 값을 넣어 저장
    mp = _go(win, "model")
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("tape"))
    mp.coupon_editor.new_btn.click()
    (coupon,) = app.project_service.load().packages
    table = mp.material_table
    for key, value in BASELINE.items():
        table.set_value(*key.split("."), f"{value * 1e9 if key.endswith('.rho') else value:g}")       # 표의 밀도 단위는 g/cm³
    assert mp.save_package(), mp.pkg_message.text()

    # [+ 시험] → 시험 레시피 → 확정 → 하중 케이스
    act = next(a for a in mp.test_tabs.menu.actions() if a.text() == "테이프 정적")
    act.trigger()
    tp = mp.test_panels["tape"]
    assert mp.sub_tabs.currentIndex() == mp.tab_index["tape"]
    tp.new_btn.click()
    _press(tp.confirm_btn, tp, pump)
    tp.show_tab("loads")
    tp.loads.add_btn.click()
    (case,) = app.project_service.load().cases
    assert case.test_recipe_id == f"{tp.method_id}--{coupon.package_id}"

    # 3번: 시험기가 저장한 CSV(압축이 음수)를 부호를 바꿔 등록
    x, y = measured("dcb", 10.0)
    src = tmp_path / "dcb.csv"
    src.write_text("displacement (mm),force (N)\n" + "\n".join(f"{a:.6g},{-b:.6g}" for a, b in zip(x, y)), encoding="utf-8")
    data = _go(win, "data")
    data.select_case(case.case_id)
    data.path_edit.setText(str(src))
    data.path_edit.editingFinished.emit()
    data.flip_y.setChecked(True)
    data.import_btn.click()
    obs = app.project_service.observation(case.case_id)
    assert obs.target.x[-1] == pytest.approx(10.0, rel=1e-3) and np.max(obs.target.y) == pytest.approx(np.max(y), rel=0.02)
    load = _loads(app)[case.case_id]
    assert 0.95 * load["velocity"] * load["end_time"] == pytest.approx(obs.target.x[-1], rel=1e-3)       # 하중이 데이터를 따라간다

    # 2번으로 돌아와 [초기값 추정] → 적용 → 저장
    _go(win, "model")
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)

    def look(dlg) -> None:  # noqa: ANN001
        dlg.show()
        assert pump(lambda: not dlg.busy.isVisible(), 60)
        dlg.apply_btn.click()
    table._estimator.run_dialog = look                                                            # noqa: SLF001
    assert table.estimate_btn.isEnabled(), table.estimate_btn.toolTip()
    table.estimate_btn.click()
    assert mp.save_package(), mp.pkg_message.text()
    base = app.project_service.load().baseline.as_dict()
    assert base["tape.coh_g1c"] == pytest.approx(TRUTH["tape.coh_g1c"], rel=0.05)
    assert base["tape.coh_t0"] == pytest.approx(TRUTH["tape.coh_t0"], rel=0.10)
    assert base["tape.coh_s0"] == BASELINE["tape.coh_s0"]                                         # DCB로 정하지 못하는 값은 그대로

    # 4번: 계획 파일이 없는 프로젝트에서 [+ 단계 추가]로 새 계획을 만들어 저장하고 실행
    st = _go(win, "stage")
    st.add_btn.click()
    assert [(r.test, r.cases) for r in st.model.rows] == [("tape.static@1", (case.case_id,))]
    dlg = st.picker_dialog(0)
    assert pump(lambda: not dlg._judging, 60)                                                    # noqa: SLF001
    assert st.apply_pick(0, dlg.checked_cases(), ("tape.coh_t0", "tape.coh_g1c"))
    dlg.reject()
    assert not st.keys_warn.isVisible()
    assert st.set_profile("mock_test")
    st.save_btn.click()
    assert st.verdict.text() == "검사 통과", [st.issue_table.item(r, 1).text() for r in range(st.issue_table.rowCount())]
    st.table.cellWidget(0, C_EVALS).setValue(12)
    st.run_btn.click()
    rid = win.pages["auto"].panel.run_id
    assert rid, st.message.text() + st.result_label.text()
    row = next(r for r, c in enumerate(tp.loads.cases) if c.case_id == case.case_id)             # 2번 하중 표도 파일과 같다
    assert float(tp.loads.table.item(row, tp.loads.col["velocity"]).text()) == pytest.approx(
        _loads(app)[case.case_id]["velocity"], rel=1e-3)
    worker = threading.Thread(target=app.worker.run_once, daemon=True)
    worker.start()
    assert pump(lambda: not worker.is_alive(), 60)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED

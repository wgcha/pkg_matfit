"""2번 탭 [예제 하중 추가]와 3번 탭 [예제 데이터 넣기]를 화면에서: 먼저 할 일 안내, 만든 케이스·재료 값·정답 보기, 실제 파일 등록.
빈 프로젝트에서 시작하고 버튼을 실제로 누른다. 치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.example_mark import DEMO_TEXT
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.ui.pages.stage_page import C_EVALS, C_GATE
from ap_pkg_matfit.ui.pages.test_data_page import C_DATA
from tests.fixtures.fake_lsdyna_any import register_fake
from tests.fixtures.make_project import FakeClock, Sleeper

SHORT = {"bending": ("ex_bend",), "compression": ("ex_comp", "ex_hit30", "ex_hit50")}


def _open(tmp_path: Path, make_window):  # noqa: ANN001, ANN202
    app = build_app(tmp_path / "p", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False,
                                                              library_root=tmp_path / "library"))
    app.project_service.init_project("p", "P")
    win = make_window(app)
    return SimpleNamespace(app=app, win=win, ps=app.project_service, mp=win.pages["model"], dp=win.pages["data"])


@pytest.fixture
def blank(tmp_path, make_window, pump):  # noqa: ANN001, ANN201
    e = _open(tmp_path, make_window)
    e.pump = pump
    e.win.tabs.setCurrentWidget(e.mp)
    return e


def _add(e, tab: str):  # noqa: ANN001, ANN202
    """[+ 시험]에서 시험을 고르고 그 탭의 '케이스별 하중'을 연다."""
    e.mp._add_test(tab)
    panel = e.mp.test_panels[tab]
    e.mp.sub_tabs.setCurrentIndex(e.mp.tab_index[tab])
    panel.show_tab("loads")
    return panel


def _confirm(e, panel) -> None:  # noqa: ANN001
    panel.new_btn.click()
    panel.confirm_btn.click()
    assert e.pump(lambda: not panel.task_busy(), 60)
    panel.show_tab("loads")


def _data(e, case_id: str):  # noqa: ANN001, ANN202
    e.win.tabs.setCurrentWidget(e.dp)
    e.dp.select_case(case_id)
    return e.dp


def _data_cell(dp, case_id: str):  # noqa: ANN001, ANN202
    t = dp.case_table
    row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == case_id)
    return t.item(row, C_DATA)


def _csv(path: Path) -> Path:
    x = np.linspace(0.0, 1.0, 101)
    path.write_text("displacement (mm),force (N)\n" + "\n".join(f"{a:.6g},{300 * a:.6g}" for a in x), encoding="utf-8")
    return path


def _pick(dp, path: Path) -> None:  # noqa: ANN001
    dp.path_edit.setText(str(path))
    dp.path_edit.editingFinished.emit()


def test_the_button_says_what_to_do_before_the_recipe_is_confirmed(blank):
    panel = _add(blank, "bending")
    btn = panel.loads.example_btn
    assert btn.isVisible() and btn.isEnabled()
    panel.new_btn.click()
    panel.show_tab("loads")
    btn.click()
    assert "먼저 [시험 레시피 확정]을 누르세요" in panel.load_message.text()
    panel.confirm_delete = lambda _text: True
    for _method in blank.app.recipe_links.service("bend").methods():
        panel.delete_method()
    panel.show_tab("loads")
    btn.click()
    assert "먼저 [새로 만들기]로 시험 레시피를 만들고 확정하세요" in panel.load_message.text()
    assert not blank.ps.load().cases


@pytest.mark.parametrize("tab", tuple(SHORT))
def test_examples_from_a_blank_project_to_the_data_tab(blank, tab):
    panel = _add(blank, tab)
    _confirm(blank, panel)
    panel.loads.example_btn.click()
    note = panel.load_message.text()
    assert note.startswith(f"예제 하중 추가: {', '.join(SHORT[tab])}.")
    # 처음 PKG에는 확정할 때 파손 값을 뺀 시작값이 들어가 있다
    assert f"재료 표의 빈칸에 시작값을 넣음: {'metal' if tab == 'compression' else 'emc.tens_strain'}." in note
    assert tuple(c.case_id for c in panel.loads.cases) == SHORT[tab]
    mt = blank.mp.material_table                                    # 채운 시작값이 시편 설계 탭에도 바로 보인다
    base = blank.ps.load().baseline.as_dict()
    shown = {f"{mt.table.item(r, 0).text()}" for r in range(mt.table.rowCount())}
    assert base and {k.partition(".")[0] for k in base} <= shown

    dp = _data(blank, SHORT[tab][0])
    cell = _data_cell(dp, SHORT[tab][0])
    assert cell.text() == "예제" and "실제 시험값 아님" in cell.toolTip() and "찾아야 할 값" in cell.toolTip()
    assert dp.view_badge.text().startswith("예제 데이터(가상)") and "찾아야 할 값" in dp.message.text()
    assert dp.example_btn.isVisible()                               # 하중을 바꾼 뒤 다시 만들 수 있다

    blank.win.tabs.setCurrentWidget(blank.mp)
    panel.loads.example_btn.click()                                 # 다시 눌러도 그대로
    assert panel.load_message.text() == f"이미 있어 그대로 둠: {', '.join(SHORT[tab])}."


def test_fill_a_case_made_by_hand(blank):
    panel = _add(blank, "compression")
    _confirm(blank, panel)
    cid = panel.loads.add_load_case()
    dp = _data(blank, cid)
    assert dp.example_btn.isVisible() and _data_cell(dp, cid).text() == "없음"
    dp.example_btn.click()
    assert _data_cell(dp, cid).text() == "예제" and "재료 표의 빈칸에 시작값을 넣었습니다" in dp.message.text()
    assert all(c.synthetic for c in blank.ps.dataset_curves(cid))


def test_filling_before_the_recipe_is_confirmed_is_a_hint_not_an_error(blank):
    panel = _add(blank, "bending")
    panel.new_btn.click()
    panel.show_tab("loads")
    cid = panel.loads.add_load_case()
    dp = _data(blank, cid)
    dp.example_btn.click()
    assert "먼저 2. 모델에서 [시험 레시피 확정]을 누르세요" in dp.message.text()
    assert dp.message.property("tone") == "warning" and not dp.view_badge.text().startswith("예제")


def test_a_real_file_replaces_the_example_and_hides_the_button(blank, tmp_path):
    panel = _add(blank, "bending")
    _confirm(blank, panel)
    panel.loads.example_btn.click()
    dp = _data(blank, "ex_bend")
    _pick(dp, _csv(tmp_path / "real.csv"))
    assert dp.import_btn.isEnabled() and dp.import_btn.text() == "데이터 등록" and not dp.replace_btn.isVisible()
    dp.import_btn.click()
    assert "등록(예제 데이터는 뺌) 완료: ex_bend" in dp.message.text()
    (curve,) = blank.ps.dataset_curves("ex_bend")
    assert not curve.synthetic and _data_cell(dp, "ex_bend").text() != "예제"
    assert not dp.example_btn.isVisible()                           # 실제 시험 데이터는 이 버튼으로 바꿀 수 없다
    _pick(dp, _csv(tmp_path / "second.csv"))
    assert dp.import_btn.text() == "이 케이스에 추가" and dp.replace_btn.isVisible()


def test_the_plan_of_the_examples_passes_with_the_default_settings(blank):
    """4번 탭 [+ 단계 추가]가 예제 케이스를 고르고, 3번 탭이 알려 준 값을 찾는 계획이 처음 설정 그대로 합격한다."""
    panel = _add(blank, "bending")
    _confirm(blank, panel)
    panel.loads.example_btn.click()
    st = blank.win.pages["stage"]
    blank.win.tabs.setCurrentWidget(st)
    st.add_btn.click()
    (row,) = st.model.rows
    assert tuple(row.cases) == ("ex_bend",)
    assert st.apply_pick(0, row.cases, tuple(k for k, _v in blank.app.example_loads.info("ex_bend").answer))
    st.profile_combo.setCurrentIndex(st.profile_combo.findData("mock_test"))
    st.save_btn.click()
    assert st.verdict.text() == "검사 통과", st.result_label.text()
    st.run_btn.click()
    blank.app.worker.run_once()
    assert blank.app.run_service.status(blank.win.pages["monitor"].run_id).status == RunStatus.SUCCEEDED


@pytest.fixture
def dyna(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """이 PC에 등록한 LS-DYNA(가짜 명령). 앱을 열기 전에 등록한다."""
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(register_fake(tmp_path)))


def test_the_examples_run_on_a_real_solver_up_to_the_card_library(dyna, blank):
    """등록한 LS-DYNA로 예제를 돌리고 승인·내보내기·라이브러리 등록까지 화면에서 한다. 막는 곳은 없고 예제 표시가 따라간다."""
    panel = _add(blank, "bending")
    _confirm(blank, panel)
    panel.loads.example_btn.click()
    st = blank.win.pages["stage"]
    blank.win.tabs.setCurrentWidget(st)
    st.add_btn.click()
    st.profile_combo.setCurrentIndex(st.profile_combo.findData("local_dyna"))
    st.table.cellWidget(0, C_EVALS).setValue(2)
    gate = st.table.cellWidget(0, C_GATE)
    gate.setCurrentIndex(gate.findText("경고만 하고 계속"))                    # 검사 경고가 알려 주는 대로
    st.save_btn.click()
    issues = [st.issue_table.item(r, 1).text() for r in range(st.issue_table.rowCount())]
    assert any("결과에 예제 표시가 붙습니다(케이스 ex_bend)" in t and "실제 솔버(local_dyna)" in t and "'경고만 하고 계속'" in t for t in issues)
    st.run_btn.click()
    rid = blank.win.pages["monitor"].run_id
    blank.app.worker.run_once()
    assert blank.app.run_service.status(rid).status == RunStatus.COMPLETED_WITH_WARNINGS
    rp = blank.win.pages["report"]
    blank.win.tabs.setCurrentWidget(rp)
    rp.set_run(rid)
    assert rp.demo_banner.isVisibleTo(rp) and DEMO_TEXT in rp.demo_banner.text()
    rp.reviewer_edit.setText("eng.kim")
    rp.reason_edit.setPlainText("기능 점검")
    rp.approve_btn.click()
    rp.publish_btn.click()
    rp.register_btn.click()
    assert rp.wait_register(20_000), rp.message.text()
    assert {e.name.partition("_fit_")[0] for e in rp.registered} == {"die_예제", "emc_예제"}, rp.message.text()

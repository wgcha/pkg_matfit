"""4번 탭의 '맞출 목표' 줄과 5번 탭의 [기울기로 다시 고르기](계약 docs/contracts/stage38-bend-goals.md §8). 값은 모두 지어낸 값(가상 솔버)."""
from __future__ import annotations

import shutil
import threading
from pathlib import Path

import pytest
import yaml
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QScrollArea

from ap_pkg_matfit.application.goal_advisor import REPICK, RERUN_SLOPE, RunAdvice
from ap_pkg_matfit.application.repick import PickedCandidate
from ap_pkg_matfit.application.run_service import RepickPreview
from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE, STRENGTH
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT
from ap_pkg_matfit.ui.pages import run_panel as RP
from ap_pkg_matfit.ui.pages import stage_page as SP
from ap_pkg_matfit.ui.pages.auto_page import C_TIME
from ap_pkg_matfit.ui.pages.repick_dialog import NO_CURRENT, RepickDialog, preview_lines
from ap_pkg_matfit.ui.widgets import UNTIL_TEXT
from tests.fixtures.broken_bend import broken_project, register_broken, set_baseline, write_recipe
from tests.fixtures.make_project import RECIPE_PATH, FakeClock, ProjectFixture, Sleeper, submissions, submit_and_run

STAGE, BEND, E, STRAIN = "static_fit", "bending.3point@1", "emc.static_e", "emc.tens_strain"


# ---------------------------------------------------------------- 4번 탭

@pytest.fixture
def plan(make_window, tmp_path, pump):
    """시험이 해석보다 먼저 파손하는 굽힘 + 충격 두 단계 계획('파손까지')을 연 4번 탭: (프로젝트, 창, 페이지)."""
    fx = broken_project(tmp_path / "plan", stages=2, cases=2)
    win = make_window(fx.app())
    win.resize(1280, 800)
    return fx, win, _open(win, pump)


def _open(win, pump):
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    page.picker.choose(RECIPE_PATH)
    page.load_recipe()
    pump(lambda: False, 0.1)
    return page


def _pick(page, text: str) -> None:
    i = page.goal_combo.findText(text)
    assert i >= 0, text
    page.goal_combo.setCurrentIndex(i)
    page.goal_combo.activated.emit(i)
    assert page.goal_combo.currentText() == text


def _set_test(page, row: int, test_id: str) -> None:
    combo = page.table.cellWidget(row, SP.C_TEST)
    combo.setCurrentIndex(combo.findData(test_id))


def _saved(fx, stage: int = 0) -> tuple[str, str]:
    st = yaml.safe_load((fx.root / RECIPE_PATH).read_text(encoding="utf-8"))["stages"][stage]
    return st["objective"], st["gate"]["profile"]


def _pair(goal) -> tuple[str, str]:
    return goal.objective, goal.gate


def test_goal_row_follows_the_selected_bending_stage(plan, pump):
    _fx, _win, page = plan
    assert page.goal_row.isVisible() and page._table_hint.isHidden()
    assert [page.goal_combo.itemText(i) for i in range(page.goal_combo.count())] == ["기울기만", "기울기와 강도", "파손까지"]
    assert (page.goal_label.text(), page.goal_combo.currentText()) == ("맞출 목표", "파손까지")
    assert page.table.verticalScrollBar().maximum() == page.table.horizontalScrollBar().maximum() == 0        # 1280×800에서 두 단계가 다 보인다
    page.table.selectRow(1)                                                # 충격 줄을 골라도 첫 굽힘 줄의 목표
    assert (page.goal_label.text(), page.goal_combo.currentText()) == ("맞출 목표", "파손까지")

    _set_test(page, 1, BEND)                                               # 굽힘 줄이 둘이면 단계 ID를 앞에
    assert page.goal_label.text() == "impact_fit · 맞출 목표"
    page.table.selectRow(0)
    assert page.goal_label.text() == f"{STAGE} · 맞출 목표"

    _set_test(page, 1, COMPRESSION_IMPACT.test_id)                         # 속도 줄까지 보여도 표에 두 줄이 남는다
    pump(lambda: False, 0.2)
    assert page.goal_row.isVisible() and page.speed_row.isVisible() and page.table.verticalScrollBar().maximum() == 0
    _set_test(page, 1, "impact.compact@1")
    page.table.selectRow(0)
    page.remove_stage()
    assert page.goal_row.isHidden() and not page._table_hint.isHidden() and page.table.minimumHeight() == 0


def test_picked_goal_is_written_to_the_plan(plan):
    fx, _win, page = plan
    page.save_and_validate()
    assert page.verdict.text() == "검사 통과"
    _pick(page, "파손까지")                                                # 지금과 같은 목표: 바뀐 것이 없다
    assert page.verdict.text() == "검사 통과"
    _pick(page, STRENGTH.label)
    assert page.verdict.text() == "저장 안 된 변경" and _saved(fx) == _pair(FULL)
    assert STRENGTH.objective in page.table.cellWidget(0, SP.C_TEST).toolTip()
    assert (page.goal_note.text(), page.goal_note.property("tone")) == (STRENGTH.tip, "")
    impact = _saved(fx, 1)
    assert page.save_and_validate() and _saved(fx) == _pair(STRENGTH) and _saved(fx, 1) == impact
    texts = [page.issue_table.item(r, 1).text() for r in range(page.issue_table.rowCount())]
    assert not any("맞출 목표" in t for t in texts)


def test_goal_follows_the_fit_variables_until_someone_picks_one(plan, pump):
    fx, win, page = plan
    write_recipe(fx, "slope", stages=2, cases=2)
    _open(win, pump)
    cases = page.model.rows[0].cases
    page.apply_pick(0, cases, (E, STRAIN))                                 # 파손값도 찾으면 '파손까지'
    assert page.goal_combo.currentText() == "파손까지" and page.goal_note.property("tone") == ""
    page.apply_pick(0, cases, (E,))
    assert page.goal_combo.currentText() == "기울기만"
    _pick(page, STRENGTH.label)
    page.apply_pick(0, cases, (E, STRAIN))
    assert page.goal_combo.currentText() == STRENGTH.label                 # 사람이 고른 목표는 그대로

    page.new_plan()                                                        # 새 단계: 넣은 변수에 맞는 기본 목표
    row = next(r for r in page.model.rows if r.test == BEND)
    page.apply_pick(page.model.rows.index(row), row.cases, (E,))
    assert _pair(SLOPE) == (row.objective, row.gate_profile)
    i = page.model.rows.index(row)
    _set_test(page, i, "impact.compact@1")
    assert row.goal is None and row.objective.startswith("impact")
    _set_test(page, i, BEND)
    assert _pair(SLOPE) == (row.objective, row.gate_profile)


def test_saved_goal_stays_when_variables_change(plan):
    fx, _win, page = plan
    assert page.model.rows[0].goal == FULL and page.model.rows[0].material_keys == (E,)
    page.apply_pick(0, page.model.rows[0].cases, ("die.static_e",))
    assert page.goal_combo.currentText() == "파손까지"
    assert page._save_recipe() and _saved(fx) == _pair(FULL)


def test_reason_is_the_advice_or_the_goal(plan, pump):
    fx, win, page = plan
    note = page.goal_note
    assert "파손값을 찾지 않습니다" in note.text() and "'기울기만'으로 바꾸세요" in note.text() and note.property("tone") == "warning"
    assert "다른 방법: 강도도 필요하면" in note.toolTip()
    assert note.height() >= note.heightForWidth(note.width())              # 글이 잘리지 않는다
    for case in ("bend_a_front", "bend_a_rear"):
        register_broken(win.app, case, residual=None)                      # 다른 탭에서 데이터를 바꾸고 돌아온다
    win.tabs.setCurrentWidget(win.pages["data"])
    win.tabs.setCurrentWidget(page)
    assert "데이터에 파손" in note.text()

    text = (fx.root / RECIPE_PATH).read_text(encoding="utf-8")             # 목적함수만 직접 고친 계획
    (fx.root / RECIPE_PATH).write_text(text.replace(FULL.objective, SLOPE.objective), encoding="utf-8")
    _open(win, pump)
    assert page.goal_combo.currentIndex() == -1 and page.goal_combo.placeholderText() == "직접 고름"
    assert (note.text(), note.property("tone")) == (SP.OWN_GOAL_NOTE, "")
    _pick(page, SLOPE.label)
    assert note.text() == SLOPE.tip and page.model.rows[0].goal == SLOPE
    _pick(page, FULL.label)
    page.apply_pick(0, page.model.rows[0].cases, ())                       # 변수를 고르기 전에는 제안하지 않는다
    assert (note.text(), note.property("tone")) == (FULL.tip, "")


# ---------------------------------------------------------------- 5번 탭

@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """'파손까지'로 맞춰 기울기가 어긋난 채 끝난 실행: (프로젝트 폴더, 실행 ID)."""
    fx = broken_project(tmp_path_factory.mktemp("goal_run"), stages=2)
    return fx.root, submit_and_run(fx.app(), RECIPE_PATH)


@pytest.fixture
def ended(made, tmp_path):
    root, run = made
    fx = ProjectFixture(Path(shutil.copytree(root, tmp_path / "p")), RECIPE_PATH, {}, FakeClock(), Sleeper())
    return fx, fx.app(), run


def _watch(make_window, app, run, pump):
    win = make_window(app)
    win.attach_run(run, 0)
    win.tabs.setCurrentWidget(win.pages["monitor"])
    panel = win.pages["auto"].panel
    assert pump(lambda: panel._ended != "" and panel._goal_asked == run)
    return win, panel


def _until(panel) -> bool:
    return any(t.get_text() == UNTIL_TEXT for t in panel.overlay.figure.axes[0].texts)


def test_advice_opens_a_new_run_without_solving(make_window, ended, pump, monkeypatch):
    fx, app, run = ended
    win, panel = _watch(make_window, app, run, pump)
    assert pump(lambda: panel.repick_row.isVisible())
    text = panel.repick_label.text()
    assert text.startswith(f"{STAGE}: ") and "해석을 다시 하지 않고" in text and text.endswith(RP.OTHER_WAY)
    assert panel.repick_btn.isVisible() and panel.repick_btn.text() == "기울기로 다시 고르기" and not _until(panel)

    seen = []

    def accept(dlg):
        assert not dlg.run_btn.isEnabled() and pump(lambda: dlg.preview is not None)
        t = dlg.table
        seen.append([[t.item(r, c).text() for c in range(3)] for r in range(t.rowCount())])
        seen.append(dlg.notes.text())
        dlg.run_btn.click()
        assert not dlg.run_btn.isEnabled()
        dlg.reject()                                                       # 새 실행을 만드는 동안에는 닫히지 않는다
        assert pump(lambda: dlg.run_id is not None)
        return int(dlg.result())
    monkeypatch.setattr(RepickDialog, "exec", lambda self: 0)              # [닫기]: 새 실행이 없다
    panel.repick_btn.click()
    assert len(app.run_service.list_runs()) == 1 and panel.run_id == run

    monkeypatch.setattr(RepickDialog, "exec", accept)
    plan_text = (fx.root / RECIPE_PATH).read_bytes()
    panel.repick_btn.click()
    child = app.run_service.list_runs()[-1].run_id
    assert child != run and panel.run_id == child and win.tabs.currentWidget() is win.pages["monitor"]
    assert panel.repick_row.isHidden() and child in win.pages["auto"].run_ids()
    rows, notes = seen
    pv = app.goal_advisor.after(run, STAGE)
    assert rows[0] == ["후보", pv.current.candidate_id, pv.better.candidate_id] and rows[1][0] == f"{E} [MPa]"
    assert rows[2] == ["기울기 오차", f"{pv.current.error_pct:.1f} %", f"{pv.better.error_pct:.1f} %"]
    for part in ("이미 푼 후보 24개를 모두", "새 해석은 0회", "impact_fit, 검증", "층별 강도도", "계획 파일은 바뀌지 않습니다"):
        assert part in notes, part
    assert (fx.root / RECIPE_PATH).read_bytes() == plan_text

    assert app.worker.run_once() == child                                  # 다시 고른 실행도 보통 실행처럼 보인다
    assert pump(lambda: panel._ended != "" and panel.tracker._by[STAGE].state == "done", 20.0)
    assert not [j for j in submissions(fx.root, child) if f".{STAGE}." in j]
    panel.stage_combo.setCurrentIndex(0)
    panel.stage_combo.activated.emit(0)
    assert pump(lambda: _until(panel))
    assert panel.params.candidate_id == pv.better.candidate_id and panel.params.rows[0].key == E
    assert panel.search_label.text().startswith(f"{STAGE}: 다시 고르기: ") and "이전 해석 재사용" in panel.log.toPlainText()
    assert pump(lambda: panel._goal_asked == child) and not pump(lambda: panel.repick_row.isVisible(), 0.3)


def _room(win) -> tuple[int, QScrollArea]:
    """5번 탭이 옆으로 넘친 폭과 그 스크롤 영역."""
    w = win.pages["auto"]
    while not isinstance(w, QScrollArea):
        w = w.parentWidget()
    return w.horizontalScrollBar().maximum(), w


@pytest.mark.parametrize("size", [(1280, 800), (1440, 900)])
def test_demo_run_with_a_long_status_fits_the_window(make_window, ended, pump, size):
    """예제 표시·긴 '합격 기준 미달' 배지·제안이 함께 있어도 화면이 옆으로 넘치지 않고 단추와 시작 시각이 다 보인다."""
    _fx, app, run = ended
    win, panel = _watch(make_window, app, run, pump)
    win.resize(*size)
    assert pump(lambda: panel.repick_row.isVisible() and win.width() == size[0])
    pump(lambda: False, 0.3)
    over, area = _room(win)
    btn, view = panel.repick_btn, area.viewport()
    corner = btn.mapTo(view, btn.rect().bottomRight())
    assert over == 0 and view.rect().contains(corner) and view.rect().contains(btn.mapTo(view, btn.rect().topLeft()))

    banner, badge = panel.demo_banner, panel.status_label
    assert banner.isVisible() and banner.width() == panel.width() and banner.y() > badge.geometry().bottom()
    assert banner.height() < 2 * banner.fontMetrics().height() + 8                       # 한 줄
    assert "합격 기준 미달" in badge.displayed() and badge.toolTip() == badge.text() and "GATE_FAILED" in badge.text()
    table = win.pages["auto"].run_table
    assert table.columnWidth(C_TIME) >= table.sizeHintForColumn(C_TIME) and table.horizontalScrollBar().maximum() == 0
    assert table.viewport().width() > table.columnWidth(C_TIME)

    top = panel.repick_row.y()                                                           # 예제가 아니면 줄 자체가 없다
    gone = banner.height() + panel.layout().spacing()
    banner.setVisible(False)
    pump(lambda: False, 0.1)
    assert panel.repick_row.y() == top - gone


def test_run_without_advice_shows_nothing(make_window, tmp_path, pump):
    fx = broken_project(tmp_path / "ok", scale=1.0)                        # 시험과 해석이 같은 변위에서 깨진다
    app = fx.app()
    _win, panel = _watch(make_window, app, submit_and_run(app, RECIPE_PATH), pump)
    assert not pump(lambda: panel.repick_row.isVisible(), 0.5)


def test_rerun_advice_has_no_button(make_window, tmp_path, pump):
    fx = broken_project(tmp_path / "far")
    app = fx.app()
    set_baseline(app, emc_static_e=1.2e4)
    app.project_service.set_search_bounds([(E, 1.0e4, 1.5e4)])             # 맞는 기울기가 없던 범위
    _win, panel = _watch(make_window, app, submit_and_run(app, RECIPE_PATH), pump)
    assert pump(lambda: panel.repick_row.isVisible())
    assert "'기울기만'으로 바꿔 새로 실행하세요" in panel.repick_label.text() and panel.repick_btn.isHidden()
    assert not panel.repick_label.text().startswith(STAGE) and panel.repick() is None       # 단계가 하나면 이름을 적지 않는다


def _advice(stage: str, code: str = REPICK) -> RunAdvice:
    c = PickedCandidate("c0001", 20.0, ((E, 1.5e4),))
    return RunAdvice(code, stage, f"{stage} 제안", STRENGTH.key, 10.0, c, c, 1, 0)       # type: ignore[arg-type]


def test_late_advice_of_another_run_is_dropped(qapp, ended, pump):
    """결과를 다시 재는 동안 화면이 멈추지 않고, 그 사이 다른 실행을 고르면 늦게 온 제안을 버린다."""
    fx, app, run = ended
    other = str(app.run_service.repick_run(run, STAGE))
    assert app.worker.run_once() == other
    gate, asked = threading.Event(), []

    def slow(rid: str, stage: str) -> RunAdvice | None:
        asked.append((rid, stage, threading.current_thread() is threading.main_thread()))
        if rid == run:
            gate.wait(10.0)
            return _advice(stage)
        return None
    panel = RP.RunPanel(app.run_service, root=fx.root, monitor=True, goal_advice=slow)
    panel.show()

    def end(rid: str) -> None:
        panel.set_run(rid)
        for _ in range(3):                                                 # 상태는 여러 번 온다: 한 번만 묻는다
            panel.on_summary(app.run_service.status(rid))
    end(run)
    assert pump(lambda: len(asked) == 1) and panel.repick_row.isHidden()
    end(other)
    gate.set()
    assert pump(lambda: len(asked) == 2 and not any(t.isRunning() for t in panel.findChildren(QThread)))
    assert not pump(lambda: panel.repick_row.isVisible(), 0.2)
    assert asked == [(run, STAGE, False), (other, STAGE, False)]           # 굽힘이 아닌 단계는 묻지 않는다
    end(run)
    assert pump(lambda: panel.repick_row.isVisible()) and len(asked) == 3


def test_selected_stage_advice_comes_first(qapp, ended):
    fx, app, run = ended
    panel = RP.RunPanel(app.run_service, root=fx.root, monitor=True)
    panel.set_run(run)
    panel._goal_loaded((run, {STAGE: _advice(STAGE), "impact_fit": _advice("impact_fit", RERUN_SLOPE)}))
    assert panel.repick_label.text().startswith(f"{STAGE}: ") and not panel.repick_btn.isHidden()
    panel.stage_combo.setCurrentIndex(1)
    panel.stage_combo.activated.emit(1)
    assert panel.repick_label.text().startswith("impact_fit: ") and panel.repick_btn.isHidden()
    panel.set_run(None)
    assert panel.repick_row.isHidden()


def test_preview_text_counts_what_is_solved_again():
    c = PickedCandidate("c0002", None, ((E, 1.5e4),))
    pv = RepickPreview("r", STAGE, STRENGTH.key, 23, 1, None, c, (), True, ("해석 결과가 없어 뺀 후보 1개",))
    text = "\n".join(preview_lines(pv))
    assert "24개 가운데 23개를" in text and "뺀 후보 1개" in text and "이어서 해석하는 단계는 없습니다" in text
    assert "LS-DYNA로 한 번 더 풀어 확인합니다" in text and "층별 강도도" in text
    slope = RepickPreview("r", STAGE, SLOPE.key, 24, 0, None, c, ("impact_fit",), False)
    text = "\n".join(preview_lines(slope))
    assert "층별 강도" not in text and "LS-DYNA" not in text


def test_dialog_without_a_current_best_and_when_it_fails(qapp, pump):
    c = PickedCandidate("c0002", None, ((E, 1.5e4),))

    class Service:
        def preview_repick(self, *_a):
            return RepickPreview("r", STAGE, STRENGTH.key, 24, 0, None, c, (), False)

        def repick_run(self, *_a):
            raise RuntimeError("결과 파일을 읽지 못했습니다")
    dlg = RepickDialog(Service(), "r", STAGE, units={E: "MPa"})
    assert pump(lambda: dlg.preview is not None)
    cells = [[dlg.table.item(r, k).text() for k in range(3)] for r in range(3)]
    assert cells == [["후보", NO_CURRENT, "c0002"], [f"{E} [MPa]", NO_CURRENT, "15,000"], ["기울기 오차", NO_CURRENT, "계산 못 함"]]
    dlg.submit()
    assert pump(lambda: not dlg._sending)
    assert "결과 파일을 읽지 못했습니다" in dlg.error.text() and dlg.run_btn.isEnabled() and dlg.run_id is None
    assert "층별 강도도" in dlg.notes.text()

    Service.preview_repick = Service.repick_run
    dlg = RepickDialog(Service(), "r", STAGE)
    assert pump(lambda: dlg.error.text() != "") and not dlg.run_btn.isEnabled() and dlg.table.rowCount() == 0
    dlg.submit()
    assert not dlg._sending and dlg.run_id is None

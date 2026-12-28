"""단계 27 T2-2: 시편 설계 탭 테이프 쪽의 [초기값 추정] — 단추가 켜지는 때, 창, 적용과 저장, 늦게 온 결과."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from ap_pkg_matfit.application import tape_fit
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.pages import material_table
from ap_pkg_matfit.ui.pages.tape_estimate import C_CASES, C_FIT, C_NEW, C_NOW, CHANGED, MEASURE_TEXT
from tests.fixtures.tape_static import CASES, TRUTH, add_measured_dataset, make_tape_project, measured


def register(app, case_id, x, y):
    curve = CurveSeries(x, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None, synthetic=True, label="r01")
    app.project_service._register_dataset(case_id, [curve], BandSpec())  # noqa: SLF001 - 시험 보조


class Screen:
    """시편 설계 탭의 테이프 쪽. `estimate(보기)`는 단추를 누르고 계산이 끝난 창을 `보기`에 넘긴 뒤 닫는다."""

    def __init__(self, app, win, pump) -> None:
        self.app, self.win, self.pump = app, win, pump
        self.page = win.pages["model"]
        win.tabs.setCurrentWidget(self.page)
        self.page.kind_combo.setCurrentIndex(self.page.kind_combo.findData("tape"))
        self.table, self.editor = self.page.material_table, self.page.coupon_editor
        self.button = self.table.estimate_btn

    def estimate(self, look, wait=True):
        ran = []

        def run(dlg):                          # 단추가 부른 함수의 예외는 Qt가 삼키므로 받아 두었다가 다시 낸다
            try:
                dlg.show()
                if wait:
                    assert self.pump(lambda: not dlg.busy.isVisible(), 60)
                look(dlg)
                ran.append(None)
            except Exception as e:  # noqa: BLE001
                ran.append(e)
            if dlg.isVisible():
                dlg.reject()
        self.table._estimator.run_dialog = run
        self.button.click()
        assert ran, "창이 열리지 않았다"
        if ran[0] is not None:
            raise ran[0]

    def cells(self, dlg, key):
        r = [v.key for v in dlg._rows].index(key)
        return [dlg.table.item(r, c).text() for c in range(dlg.table.columnCount())]


@pytest.fixture
def screen(tmp_path, make_window, pump):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    for cid, (kind, end) in CASES.items():
        add_measured_dataset(app, cid, end, kind)
    return Screen(app, make_window(app), pump)


# ---------------------------------------------------------------- 단추

def test_the_button_is_only_on_the_tape_side(screen):
    assert screen.button.isVisible() and screen.button.isEnabled()
    screen.page.show_side("pkg")
    assert not screen.button.isVisible()


def test_a_pkg_project_never_sees_it(make_window, project):
    table = make_window(project.app()).pages["model"].material_table
    assert table.estimate_btn is None


def test_the_button_is_off_with_the_reason_until_there_is_data(tmp_path, make_window, pump):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    s = Screen(app, make_window(app), pump)
    assert not s.button.isEnabled() and "시험 데이터가 없습니다" in s.button.toolTip()
    add_measured_dataset(app, "dcb_1", 10.0, "dcb")
    s.win.tabs.setCurrentWidget(s.win.pages["data"])
    s.win.tabs.setCurrentWidget(s.page)                                  # 3번 탭에서 등록하고 돌아왔다
    assert s.button.isEnabled() and "시작값을 추정" in s.button.toolTip()
    assert s.editor.select_kind("enf")
    assert not s.button.isEnabled()                                     # ENF에는 아직 데이터가 없다


def test_a_changed_coupon_turns_it_off(screen):
    screen.editor.width_spin.setValue(30.0)
    assert screen.pump(lambda: not screen.button.isEnabled())
    assert "확정 때와 다릅니다" in screen.button.toolTip()
    screen.editor.width_spin.setValue(25.0)
    assert screen.pump(lambda: screen.button.isEnabled())
    screen.table.set_value("arm", "static_e", "")
    assert not screen.button.isEnabled() and "판 재료의 탄성계수가 비어 있습니다" in screen.button.toolTip()


# ---------------------------------------------------------------- 창과 적용

def test_names_are_the_table_heads():
    assert tape_fit.LABELS == {p: h.split(" [")[0] for p, h, _s in material_table.COLUMNS if p.startswith("coh_")}


def test_apply_puts_checked_values_and_save_keeps_them(screen):
    """추정 → 적용 → 저장. 정하기 어려운 강성은 체크가 꺼져 있어 넣지 않는다."""
    def look(dlg):
        assert screen.cells(dlg, "tape.coh_t0")[1:C_NEW + 1] == ["수직 강도 [MPa]", "4", "5"]
        assert screen.cells(dlg, "tape.coh_e")[C_FIT] == "어려움 — 곡선이 거의 바뀌지 않음"
        assert re.fullmatch(r"주의 — 변위가 5 % 어긋나면 약 1\d % 달라짐", screen.cells(dlg, "tape.coh_t0")[C_FIT])
        assert screen.cells(dlg, "tape.coh_g1c")[C_FIT] == "예"
        assert dlg.selected() == {"tape.coh_t0": 5.0, "tape.coh_g1c": 0.4}
        assert dlg.table.isColumnHidden(C_CASES)                         # 케이스가 하나뿐이다
        assert "평탄 비율 I는 맞추지 않고 0에 고정했습니다" in dlg.notes.text()
        dlg.apply_btn.click()
    screen.estimate(look)
    t = screen.table
    assert (t.cell_text("tape", "coh_t0"), t.cell_text("tape", "coh_g1c")) == ("5", "0.4")
    assert t.dirty and "초기값 추정에서 넣은 값" in t.table.item(1, 2 + material_table.PARAMS.index("coh_t0")).toolTip()
    assert "[시편 저장]" in screen.editor.note.text()
    assert screen.app.project_service.load().baseline.as_dict()["tape.coh_t0"] == 4.0       # 아직 저장 전
    assert screen.page.save_package()
    base = screen.app.project_service.load().baseline.as_dict()
    assert (base["tape.coh_t0"], base["tape.coh_g1c"], base["tape.coh_e"]) == (TRUTH["tape.coh_t0"], TRUTH["tape.coh_g1c"], 200.0)


def test_the_window_always_says_where_to_measure(screen):
    """변위 오차는 곡선으로 알아낼 수 없다: 계산 중에도, 값이 모두 멀쩡해 보여도 같은 줄이 보인다."""
    seen = []

    def look(dlg):
        seen.append(dlg.measure.isVisible())
        assert screen.pump(lambda: not dlg.busy.isVisible(), 60)
        seen.append(dlg.measure.isVisible())
        assert dlg.measure.text() == MEASURE_TEXT and "하중점에서 잰 값" in MEASURE_TEXT
    screen.estimate(look, wait=False)
    assert seen == [True, True]


def test_a_stiffness_is_not_checked_at_first(screen):
    """강성은 최적화에서 고쳐지지 않는다: 곡선으로 정할 수 있어도 변위를 확인한 사람이 켠다."""
    assert screen.editor.select_kind("enf")
    x, y = measured("enf", 2.5)
    register(screen.app, "enf_1", x + 0.3 * y * x[1] / y[1], y)          # 장비가 휜 양이 섞인 변위
    screen.table.refresh_estimate()

    def look(dlg):
        assert set(dlg.selected()) == {"tape.coh_s0", "tape.coh_g2c"}
        assert all(screen.cells(dlg, k)[C_FIT].startswith("주의 — 변위") for k in ("tape.coh_g", "tape.coh_s0", "tape.coh_g2c"))
        assert "전단 강성: 추정값이 지금 재료 값 80의 0." in dlg.notes.text()
    screen.estimate(look)


def test_closing_changes_nothing(screen):
    screen.estimate(lambda dlg: None)
    assert not screen.table.dirty and screen.table.cell_text("tape", "coh_t0") == "4"


def test_applying_a_stiffness_shows_its_column(screen):
    def look(dlg):
        dlg.set_checked("tape.coh_e", True)
        dlg.set_checked("tape.coh_t0", False)
        dlg.apply_btn.click()
    assert not screen.table.extra_check.isChecked()
    screen.estimate(look)
    assert screen.table.extra_check.isChecked() and screen.table.cell_text("tape", "coh_t0") == "4"


def test_an_empty_stiffness_is_shown_as_empty(screen):
    screen.table.set_value("tape", "coh_e", "")
    seen = []
    screen.estimate(lambda dlg: seen.append(screen.cells(dlg, "tape.coh_e")[C_NOW]))
    assert seen == ["비어 있음"]


def test_a_manual_range_is_kept_and_told(screen):
    t = screen.table
    t.set_bound("tape.coh_t0", "3", "4.5")

    def look(dlg):
        assert "수직 강도: 초기값 5이 탐색 범위 [3, 4.5] 밖입니다" in dlg.warn.text()
        dlg.set_checked("tape.coh_t0", False)
        assert not dlg.warn.isVisible()
        dlg.set_checked("tape.coh_t0", True)
        dlg.apply_btn.click()
    screen.estimate(look)
    assert t.manual_bounds()[0] == {"tape.coh_t0": (3.0, 4.5)} and t.cell_text("tape", "coh_t0") == "5"


def test_values_that_do_not_belong_together_are_told(screen):
    """강도만 넣으면 지금 파괴 에너지와 맞지 않는 경우."""
    screen.table.set_value("tape", "coh_g1c", "0.001")

    def look(dlg):
        assert "함께 쓸 수 없습니다" not in dlg.warn.text()
        dlg.set_checked("tape.coh_g1c", False)
        assert "함께 쓸 수 없습니다" in dlg.warn.text()
    screen.estimate(look)


def test_suspicious_units_are_told_in_the_window(screen):
    """반폭 하중과, 장비가 휜 양이 섞인 변위."""
    x, y = measured("dcb", 10.0)
    for d, p in ((x, y / 2), (x + y * 0.03, y)):
        register(screen.app, "dcb_1", d, p)
        screen.table.refresh_estimate()
        seen = []
        screen.estimate(lambda dlg: seen.append(dlg.notes.text()))
        assert "하중이 반폭 값이거나 변위에 장비가 휜 양이 섞였는지 확인하세요" in seen[0]


def test_several_cases_show_each_value(screen):
    ps = screen.app.project_service
    ps.add_case(replace(ps.load().case("dcb_1"), case_id="dcb_2", dataset_id=None), join_stages=False)
    x, y = measured("dcb", 10.0)
    register(screen.app, "dcb_2", x, y * 1.5)
    screen.table.refresh_estimate()

    def look(dlg):
        assert not dlg.table.isColumnHidden(C_CASES)
        cells = screen.cells(dlg, "tape.coh_g1c")
        assert cells[C_CASES].startswith("dcb_1 0.4 · dcb_2 0.")
        assert 0.4 < float(cells[C_NEW]) < float(cells[C_CASES].split()[-1])
        assert "파괴에너지 I: 케이스마다 추정값이" in dlg.notes.text()
    screen.estimate(look)


def test_a_failed_estimate_leaves_the_reason(screen, monkeypatch):
    x, y = measured("dcb", 10.0)
    register(screen.app, "dcb_1", x, -y)
    screen.table.refresh_estimate()

    def look(dlg):
        assert "하중의 최댓값이 0보다 커야 합니다" in dlg.status.text() and not dlg.apply_btn.isEnabled()
    screen.estimate(look)

    def broken(*_a, **_k):
        raise RuntimeError("계산기가 멈췄습니다")
    add_measured_dataset(screen.app, "dcb_1", 9.0, "dcb")
    monkeypatch.setattr(tape_fit, "estimate", broken)
    seen = []
    screen.estimate(lambda dlg: seen.append((dlg.status.text(), dlg.apply_btn.isEnabled())))
    assert seen[0][0].startswith("추정하지 못했습니다:") and "계산기가 멈췄습니다" in seen[0][0] and not seen[0][1]


# ---------------------------------------------------------------- 늦게 온 결과

@pytest.fixture
def held(monkeypatch):
    """계산을 붙잡아 두었다가 `go.set()`으로 놓는다."""
    go, real = threading.Event(), tape_fit.estimate
    calls = []

    def slow(*a, **k):
        calls.append(1)
        assert go.wait(30)
        return real(*a, **k)
    monkeypatch.setattr(tape_fit, "estimate", slow)
    tape_fit._estimated.cache_clear()
    go.calls = calls
    yield go
    go.set()


def _threads(screen):
    return [t for t in screen.win.findChildren(BackgroundTask) if t.isRunning()]


def test_a_result_after_closing_is_dropped(screen, held):
    """계산 중에 닫고, 시편을 바꾸고, 다시 연 창에는 앞 창의 결과가 나오지 않는다."""
    screen.estimate(lambda dlg: screen.pump(lambda: bool(held.calls)), wait=False)
    assert _threads(screen)
    assert screen.editor.select_kind("enf")
    shown = []

    def look(dlg):
        held.set()
        assert screen.pump(lambda: not dlg.busy.isVisible(), 60)
        shown.extend(v.key for v in dlg._rows)
    screen.estimate(look, wait=False)
    assert shown == ["tape.coh_g", "tape.coh_s0", "tape.coh_g2c"]
    assert screen.pump(lambda: not _threads(screen))
    assert not screen.table.dirty


def test_closing_skips_the_cases_that_are_left(screen, held):
    """계산 중에 닫으면 하던 케이스까지만 계산한다."""
    ps = screen.app.project_service
    ps.add_case(replace(ps.load().case("dcb_1"), case_id="dcb_2", dataset_id=None), join_stages=False)
    add_measured_dataset(screen.app, "dcb_2", 9.0, "dcb")
    screen.table.refresh_estimate()
    screen.estimate(lambda dlg: screen.pump(lambda: bool(held.calls)), wait=False)
    held.set()
    assert screen.pump(lambda: not _threads(screen), 60) and len(held.calls) == 1


def test_opening_again_does_not_start_over(screen, held):
    screen.estimate(lambda dlg: screen.pump(lambda: bool(held.calls)), wait=False)

    def look(dlg):
        held.set()
        assert screen.pump(lambda: bool(dlg._rows), 60)
    screen.estimate(look, wait=False)
    assert len(held.calls) == 1


@pytest.mark.parametrize("change", ["data", "coupon", "gone"])
def test_values_are_not_applied_after_a_change(screen, change):
    """창이 열려 있는 동안 밖(에이전트·다른 창)에서 데이터나 시편이 바뀌었다."""
    def look(dlg):
        if change == "data":
            x, y = measured("dcb", 8.0)
            register(screen.app, "dcb_1", x, y)
        elif change == "coupon":
            screen.editor.width_spin.setValue(30.0)
        else:
            screen.app.project_service.delete_case("dcb_1")
        dlg.apply_btn.click()
        assert dlg.isVisible() and CHANGED in dlg.warn.text() and not dlg.apply_btn.isEnabled()
    screen.estimate(look)
    assert screen.table.cell_text("tape", "coh_t0") == "4"


def test_closing_the_program_during_the_calculation(screen, held):
    screen.estimate(lambda dlg: None, wait=False)
    screen.win.close()
    held.set()
    assert screen.pump(lambda: True)


def test_the_screen_keeps_answering_while_estimating(screen, qapp):
    """추정하는 동안 화면이 멈추지 않는다: 이벤트를 처리하는 간격이 짧다."""
    x, y = measured("dcb", 10.0)
    d = np.linspace(0.0, 10.0, 2000)
    register(screen.app, "dcb_1", d, np.interp(d, x, y) + 0.01 * y.max() * np.random.default_rng(1).normal(size=d.size))
    screen.table.refresh_estimate()
    for _ in range(3):
        qapp.processEvents()            # 창을 열며 밀린 그래프 그리기를 먼저 끝낸다(추정과 무관한데 첫 간격에 들어간다)
    gaps = []

    def look(dlg):
        last = time.perf_counter()
        while dlg.busy.isVisible():
            qapp.processEvents()
            now = time.perf_counter()
            gaps.append(now - last)
            last = now
            time.sleep(0.002)
    screen.estimate(look, wait=False)
    assert len(gaps) > 50 and max(gaps) < 0.5, (len(gaps), max(gaps))


def test_the_window_fits_1280x720(screen):
    def look(dlg):
        assert dlg.width() <= 1000 and dlg.height() <= 640
        assert [b.text() for b in dlg.findChildren(QPushButton)] == ["적용", "닫기"]
        assert dlg.table.horizontalScrollBar().maximum() == 0
        assert dlg.table.item(0, 0).flags() & Qt.ItemIsUserCheckable
    screen.win.resize(1280, 720)
    screen.estimate(look)

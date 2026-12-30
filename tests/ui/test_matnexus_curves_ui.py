"""단계 32 화면(계약 stage32-matnexus-curves.md §3): 3번 탭 → 시험 찾기 → 고르기 → 미리보기 → 등록. 흉내 서버, 지어낸 값만."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from ap_pkg_matfit.domain.test_kinds import CHIT_IMPACT, THREE_POINT
from ap_pkg_matfit.ui.pages.matnexus_curves_dialog import MatNexusCurvesDialog
from ap_pkg_matfit.ui.pages.matnexus_dialog import MatNexusAccountDialog
from ap_pkg_matfit.ui.pages.test_data_page import TestDataPage
from tests.fixtures.matnexus_server import TOKEN, bending, serve

BEND = THREE_POINT.test_id


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with serve() as s:
        yield s


@pytest.fixture
def page(project, qapp):
    p = TestDataPage(project.app())
    p.resize(1280, 720)
    p.show()
    cid = next(c for c, case in p._cases.items() if case.test_id == BEND)
    p.case_table.selectRow(p._row_of(cid))
    return p


def _connect(page, site) -> None:  # noqa: ANN001
    service = page._app.matnexus_curves
    service.save(service.check(site.url, TOKEN))


def _dialog(page, site, pump, test_id: str = BEND) -> MatNexusCurvesDialog:  # noqa: ANN001
    _connect(page, site)
    dlg = MatNexusCurvesDialog(page._app.matnexus_curves, page, test_id)
    dlg.show()
    assert pump(lambda: not dlg._searching.busy)
    return dlg


def _codes(dlg) -> list[str]:  # noqa: ANN001
    return [dlg.table.item(r, 0).text() for r in range(dlg.table.rowCount())]


def _pick(dlg, pump, *codes: str) -> None:  # noqa: ANN001
    dlg.table.clearSelection()
    model = dlg.table.selectionModel()
    for code in codes:
        model.select(dlg.table.model().index(_codes(dlg).index(code), 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    assert pump(lambda: not dlg._fetching.busy)


def test_first_use_connects_picks_repeats_and_registers(page, site, pump):
    def account(dlg: QDialog) -> int:
        assert isinstance(dlg, MatNexusAccountDialog)
        dlg.show()
        dlg.server_edit.setText(site.url)
        dlg.token_edit.setText(TOKEN)
        QTest.mouseClick(dlg.save_btn, Qt.LeftButton)
        assert pump(lambda: not dlg.isVisible())
        return dlg.result()

    def use(dlg: MatNexusCurvesDialog) -> None:
        dlg.show()
        dlg.run_dialog = account
        assert dlg.table.rowCount() == 0 and not dlg.import_btn.isEnabled()
        QTest.mouseClick(dlg.search_btn, Qt.LeftButton)
        assert pump(lambda: not dlg._searching.busy)
        assert dlg.type_combo.currentText() == "굽힘시험" and [dlg.type_combo.itemText(i) for i in range(2)] == ["모든 시험 종류", "굽힘시험"]
        assert dlg.status.text() == "시험 4건 (하중–변위 기록이 없는 1건은 뺌)."
        assert dlg.table.item(0, 3).text() == "ISO 178 (플라스틱 3점 굽힘)" and dlg.table.item(0, 5).text() == "시험 온도 25 °C, 시험 속도 0.1 mm/s"
        _pick(dlg, pump, "T-000202", "T-000201")
        assert dlg.verdict.text() == "받았습니다 — T-000201: 점 41개, T-000202: 점 41개" and dlg.import_btn.text() == "2개 가져오기"
        assert not dlg.x_combo.isVisible() and not dlg.reduced_check.isVisible()
        assert len(dlg.figure.axes[0].lines) == 2
        QTest.mouseClick(dlg.import_btn, Qt.LeftButton)
        assert dlg.result() == QDialog.Accepted

    page.run_dialog = use
    QTest.mouseClick(page.matnexus_btn, Qt.LeftButton)
    assert [Path(p).name for p in page._sources] == ["MatNexus_T-000201.csv", "MatNexus_T-000202.csv"]
    assert page.files_label.text().startswith("파일 2개 선택") and page.view_mode == "preview"
    assert (page.x_col.currentText(), page.x_unit.currentText(), page.y_unit.currentText()) == ("변위 [m]", "m", "N")
    folder, cid = Path(page._sources[0]).parent, page.case_id()
    page.import_selected(append=False)
    assert "완료" in page.message.text() and not folder.exists() and page.path_edit.text() == ""
    curves = page._app.project_service.dataset_curves(cid)
    assert [round(float(c.y.max()), 6) for c in curves] == [38.0, 41.8] and curves[0].x_unit == "mm"


def test_closing_changes_nothing(page, site):
    page.run_dialog = lambda dlg: dlg.reject()
    text = page.path_edit.text()
    assert not page.pick_matnexus() and page.path_edit.text() == text and page._matnexus_files is None


def test_opens_with_a_search_and_type_can_change(page, site, pump):
    dlg = _dialog(page, site, pump, CHIT_IMPACT.test_id)
    assert dlg.type_combo.currentData() == "" and "T-000206" in _codes(dlg)
    dlg.type_combo.setCurrentIndex(dlg.type_combo.findData("drop_small"))
    dlg.type_combo.activated.emit(dlg.type_combo.currentIndex())
    assert pump(lambda: not dlg._searching.busy)
    assert _codes(dlg) == ["T-000206"] and dlg.type_combo.currentText() == "소형 낙하"
    _pick(dlg, pump, "T-000206")
    assert dlg.import_btn.isEnabled() and dlg.figure.axes[0].get_xlabel() == "시간 [s]"


def test_held_run_cannot_be_picked(page, site, pump):
    dlg = _dialog(page, site, pump)
    r = _codes(dlg).index("T-000204")
    assert dlg.table.item(r, 7).text() == "사용 보류: 지그 어긋남"
    dlg.table.selectRow(r)
    assert not dlg.picked() and not dlg._fetching.busy and not dlg.import_btn.isEnabled()


def test_axis_choice_only_when_there_are_two(page, site, pump):
    dlg = _dialog(page, site, pump)
    _pick(dlg, pump, "T-000203")
    assert dlg.x_combo.isVisible() and dlg.x_combo.currentText() == "처짐(처짐계)" and not dlg.y_combo.isVisible()
    first = dlg._got[dlg._key(dlg.picked()[0])]
    dlg.x_combo.setCurrentIndex(1)
    dlg.x_combo.activated.emit(1)
    assert not dlg.import_btn.isEnabled() and pump(lambda: not dlg._fetching.busy)
    second = dlg._got[dlg._key(dlg.picked()[0])]
    assert (first.x_key, second.x_key) == ("deflection", "displacement") and second.x[-1] > first.x[-1]
    _pick(dlg, pump, "T-000203", "T-000201")                       # 함께 고르면 둘 다 가진 채널로
    assert not dlg.x_combo.isVisible() and dlg.x_combo.currentData() == "displacement"
    assert "재료가 다른 시험이 섞여 있습니다" in dlg.verdict.text() and dlg.import_btn.isEnabled()
    assert "맞췄습니다" not in dlg.verdict.text()                   # 크로스헤드 변위는 직접 고른 것이다
    _pick(dlg, pump, "T-000203")
    assert dlg.x_combo.currentData() == "displacement"


def test_deflection_stays_the_default_after_a_run_without_it(page, site, pump):
    dlg = _dialog(page, site, pump)
    _pick(dlg, pump, "T-000201")
    assert dlg.x_combo.currentData() == "displacement" and "맞췄습니다" not in dlg.verdict.text()
    _pick(dlg, pump, "T-000203")
    assert dlg.x_combo.currentData() == "deflection"
    _pick(dlg, pump, "T-000201", "T-000203")
    assert dlg.x_combo.currentData() == "displacement"
    assert "처짐(처짐계) 기록이 없는 시험이 섞여 있어 크로스헤드 변위(으)로 맞췄습니다." in dlg.verdict.text()


def test_opposite_signs_block_the_import(page, site, pump):
    flipped = bending()
    flipped["force"] = [-v for v in flipped["force"]]
    site.runs[1].curves = [("raw", "measured", flipped)]
    dlg = _dialog(page, site, pump)
    _pick(dlg, pump, "T-000201", "T-000202")
    assert "하중 부호가 T-000201와(과) 반대인 시험이 있습니다: T-000202" in dlg.verdict.text() and not dlg.import_btn.isEnabled()
    _pick(dlg, pump, "T-000202")                                   # 하나만 고르면 부호 설정이 맞춘다
    assert dlg.import_btn.isEnabled()


def test_other_server_starts_with_the_type_of_the_case(page, site, pump):
    dlg = _dialog(page, site, pump)
    dlg.type_combo.setCurrentIndex(0)
    dlg.search()
    assert pump(lambda: not dlg._searching.busy) and dlg.type_combo.currentData() == ""
    dlg.run_dialog = lambda _dlg: QDialog.Accepted
    assert dlg.open_account() and pump(lambda: not dlg._searching.busy)
    assert dlg.type_combo.currentData() == "flexural"


def test_reduced_curve_needs_a_tick_each_time(page, site, pump):
    site.runs[0].curves = [("raw", "measured", bending(n=12_001))]
    dlg = _dialog(page, site, pump)
    _pick(dlg, pump, "T-000201")
    assert "점 12,001개 가운데 4,001개만 받았습니다" in dlg.verdict.text()
    assert dlg.reduced_check.isVisible() and not dlg.import_btn.isEnabled()
    dlg.reduced_check.setChecked(True)
    assert dlg.import_btn.isEnabled()
    _pick(dlg, pump, "T-000202")
    assert not dlg.reduced_check.isVisible() and dlg.import_btn.isEnabled()
    _pick(dlg, pump, "T-000201")
    assert not dlg.reduced_check.isChecked() and not dlg.import_btn.isEnabled()


def test_problem_blocks_the_import_and_names_the_run(page, site, pump):
    dlg = _dialog(page, site, pump)
    site.runs[1].extra["hold_reason"] = "다시 재야 함"               # 찾은 뒤에 보류
    _pick(dlg, pump, "T-000201", "T-000202")
    assert "T-000202: MatNexus에서 사용을 보류한 시험입니다(다시 재야 함)" in dlg.verdict.text() and not dlg.import_btn.isEnabled()
    _pick(dlg, pump, "T-000201")
    assert dlg.import_btn.isEnabled()


def test_curves_are_asked_one_at_a_time(page, site, pump, monkeypatch):
    """고르는 동안 여러 번 바뀌어도 한 번에 한 건만 묻고, 마지막에 고른 것까지 다 받는다."""
    dlg = _dialog(page, site, pump)
    service, busy, most = page._app.matnexus_curves, [], []
    real = service.fetch

    def fetch(*args):  # noqa: ANN002, ANN202
        busy.append(1)
        most.append(len(busy))
        try:
            return real(*args)
        finally:
            busy.pop()

    monkeypatch.setattr(service, "fetch", fetch)
    for r in (0, 1, 2):
        dlg.table.selectRow(r)
    dlg.table.selectAll()
    assert pump(lambda: not dlg._fetching.busy)
    assert set(most) == {1} and len(dlg.picked()) == 3 and dlg.import_btn.isEnabled()


def test_failure_is_shown_and_next_pick_works(page, site, pump):
    dlg = _dialog(page, site, pump)
    site.override["/api/test-runs/run-T-000201"] = (500, b"", {})
    _pick(dlg, pump, "T-000201")
    assert "HTTP 500" in dlg.verdict.text() and not dlg.import_btn.isEnabled()
    _pick(dlg, pump, "T-000202")
    assert dlg.import_btn.isEnabled() and not dlg.retry_btn.isVisible()


def test_failure_stays_until_asked_again(page, site, pump):
    """받지 못한 시험이 있으면 줄인 곡선 체크를 켜도 그 까닭이 남고, [다시 받기]로 그것만 다시 묻는다."""
    site.runs[0].curves = [("raw", "measured", bending(n=12_001))]
    dlg = _dialog(page, site, pump)
    site.override["/api/test-runs/run-T-000202"] = (500, b"", {})
    _pick(dlg, pump, "T-000201", "T-000202")
    dlg.reduced_check.setChecked(True)
    assert dlg.verdict.text().startswith("T-000202: ") and "HTTP 500" in dlg.verdict.text() and not dlg.import_btn.isEnabled()
    site.override.clear()
    site.requests.clear()
    QTest.mouseClick(dlg.retry_btn, Qt.LeftButton)
    assert pump(lambda: not dlg._fetching.busy)
    assert not any("T-000201" in p for p in site.paths()) and not dlg.retry_btn.isVisible()
    assert not dlg.import_btn.isEnabled() and dlg.reduced_check.isVisible()
    dlg.reduced_check.setChecked(True)
    assert dlg.import_btn.isEnabled()


def test_button_needs_a_case(page):
    assert page.matnexus_btn.isEnabled()
    page.case_table.clearSelection()
    page.case_table.setCurrentCell(-1, -1)
    page.show_registered(None)
    assert not page.matnexus_btn.isEnabled() and not page.pick_matnexus()

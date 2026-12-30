"""단계 31 MatNexus 화면(계약 stage31-matnexus.md §4): 연결 설정 → 찾기 → 고르기 → 등록 → 라이브러리 목록. 흉내 서버, 합성 카드만."""
from __future__ import annotations

import dataclasses
import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel

from ap_pkg_matfit.application.ports import MatNexusAccount
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.ui.pages.material_cards_page import MaterialCardsPanel
from ap_pkg_matfit.ui.pages.matnexus_dialog import MatNexusAccountDialog, MatNexusDialog
from tests.fixtures.matnexus_server import CARD_A, TOKEN, serve


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with serve() as s:
        yield s


@pytest.fixture
def panel(project, qapp):
    p = MaterialCardsPanel(project.app())
    p.resize(1240, 640)
    p.show()
    return p


def _connect(panel, site) -> None:  # noqa: ANN001
    service = panel._app.matnexus_cards
    service.save(service.check(site.url, TOKEN))


def _connected(panel, site) -> MatNexusDialog:  # noqa: ANN001
    _connect(panel, site)
    dlg = MatNexusDialog(panel._app.matnexus_cards, panel)
    dlg.show()
    return dlg


def _search(dlg, pump, text: str = "") -> None:  # noqa: ANN001
    dlg.search_edit.setText(text)
    QTest.mouseClick(dlg.search_btn, Qt.LeftButton)
    assert pump(lambda: not dlg._searching.busy)


def _pick(dlg, pump, row: int) -> None:  # noqa: ANN001
    dlg.table.selectRow(row)
    assert pump(lambda: not dlg._fetching.busy)


def _column(dlg, col: int) -> list[str]:  # noqa: ANN001
    return [dlg.table.item(r, col).text() for r in range(dlg.table.rowCount())]


def test_first_use_connects_searches_and_registers(panel, site, pump):
    """처음: [MatNexus에서 가져오기…] → [찾기]가 연결 설정을 열고, 저장하면 이어서 찾는다. 등록한 카드가 목록에 보인다."""
    changed = []
    panel.changed.connect(lambda: changed.append(1))

    def account(dlg: QDialog) -> int:
        assert isinstance(dlg, MatNexusAccountDialog) and dlg.token_edit.echoMode() == dlg.token_edit.EchoMode.Password
        dlg.show()
        dlg.server_edit.setText(site.url)
        dlg.token_edit.setText("wrong")
        QTest.mouseClick(dlg.save_btn, Qt.LeftButton)
        assert not dlg.save_btn.isEnabled() and pump(lambda: dlg.save_btn.isEnabled())
        assert "토큰을 받지 않았습니다" in dlg.message.text() and dlg.isVisible()
        for lab in dlg.findChildren(QLabel):                       # 안내·오류 글이 잘리지 않는다
            assert lab.height() >= lab.heightForWidth(lab.width()), lab.text()
        dlg.token_edit.setText(TOKEN)
        QTest.mouseClick(dlg.save_btn, Qt.LeftButton)
        assert pump(lambda: not dlg.isVisible())
        return dlg.result()

    def use(dlg: MatNexusDialog) -> None:
        dlg.show()
        dlg.run_dialog = account
        assert not dlg.register_btn.isEnabled()
        _search(dlg, pump)
        assert dlg.status.text() == "받을 수 있는 카드 3개"
        assert _column(dlg, 2) == ["LS-DYNA (속도 의존)", "LS-DYNA (선형)", "LS-DYNA (선형)", ""]
        assert _column(dlg, 3) == ["낙하 · 충격", "구조 강도(간이)", "구조 강도(간이)", "없는 물성: 경화 곡선, 밀도"]
        assert _column(dlg, 5) == ["확정", "확정", "초안", ""]
        _pick(dlg, pump, 1)
        assert dlg.chip.text() == "값을 읽은 카드 · 탄성" and "간이 카드" in dlg.verdict.text()
        assert dlg.body.toPlainText() == site.cards[(CARD_A, "dyna_elastic")].text
        dlg.name_edit.setText("폴리머 A 탄성")
        QTest.mouseClick(dlg.register_btn, Qt.LeftButton)
        assert "등록했습니다: 폴리머 A 탄성" in dlg.verdict.text() and not dlg.register_btn.isEnabled()
        _pick(dlg, pump, 2)                                       # 창을 닫지 않고 다음 카드
        assert "초안" in dlg.verdict.text() and dlg.name_edit.text() == "시험용 유리 B_C-000012"
        QTest.mouseClick(dlg.register_btn, Qt.LeftButton)
        _pick(dlg, pump, 1)
        assert "이미 등록된 카드입니다: 폴리머 A 탄성" in dlg.verdict.text() and not dlg.register_btn.isEnabled()
        QTest.mouseClick(dlg.close_btn, Qt.LeftButton)

    panel.run_dialog = use
    QTest.mouseClick(panel.matnexus_btn, Qt.LeftButton)
    assert changed == [1] and [e.name for e in panel.rows] == ["시험용 유리 B_C-000012", "폴리머 A 탄성"]
    assert [panel.table.item(r, 3).text() for r in range(2)] == ["MatNexus C-000012 (초안)", "MatNexus C-000011"]
    assert panel.current().name == "폴리머 A 탄성"
    assert panel.source_label.text().startswith("MatNexus C-000011 · ")
    assert panel.origin_label.isVisible() and "탄성계수: 시험" in panel.origin_label.text()
    assert "M-000101 시험용 폴리머 A · LS-DYNA (선형)" in panel.origin_label.text()


def test_closing_without_register_changes_nothing(panel, site):
    panel.run_dialog = lambda dlg: dlg.reject()
    changed = []
    panel.changed.connect(lambda: changed.append(1))
    assert not panel.import_matnexus() and not changed


def test_row_without_card_cannot_be_picked(panel, site, pump):
    dlg = _connected(panel, site)
    _search(dlg, pump)
    dlg.table.selectRow(3)
    assert dlg.card is None and not dlg.register_btn.isEnabled() and not dlg._fetching.busy


def test_unusable_card_shows_reason(panel, site, pump):
    site.cards[(CARD_A, "dyna_rate")].filename = "CARD_rate_si.k"
    dlg = _connected(panel, site)
    _search(dlg, pump)
    _pick(dlg, pump, 0)
    assert dlg.chip.text() == "등록할 수 없음" and "다른 단위계" in dlg.verdict.text()
    assert not dlg.register_btn.isEnabled() and not dlg.name_edit.isEnabled()


def test_search_error_keeps_the_dialog_usable(panel, site, pump):
    dlg = _connected(panel, site)
    site.override["/api/materials"] = (500, b"", {})
    _search(dlg, pump)
    assert "HTTP 500" in dlg.status.text() and dlg.search_btn.isEnabled()
    del site.override["/api/materials"]
    _search(dlg, pump, "없는 재료")
    assert dlg.status.text() == "찾은 재료가 없습니다."


class _SlowService:
    """`fetch`·`check`가 신호를 줄 때까지 답하지 않는 서비스(답 순서가 바뀌는 경우)."""

    def __init__(self, real) -> None:  # noqa: ANN001
        self._real = real
        self.gates: dict[str, threading.Event] = {}

    def __getattr__(self, name: str):  # noqa: ANN204
        return getattr(self._real, name)

    def fetch(self, row):  # noqa: ANN001, ANN201
        self.gates.setdefault(row.format_key, threading.Event()).wait(10)
        return self._real.fetch(row)

    def check(self, server, token):  # noqa: ANN001, ANN201
        self.gates.setdefault("check", threading.Event()).wait(10)
        return self._real.check(server, token)


def test_late_answer_of_the_previous_row_is_dropped(panel, site, pump):
    _connect(panel, site)
    slow = _SlowService(panel._app.matnexus_cards)
    slow.gates = {"dyna_rate": threading.Event(), "dyna_elastic": threading.Event()}
    dlg = MatNexusDialog(slow, panel)
    dlg.show()
    _search(dlg, pump)
    dlg.table.selectRow(0)
    dlg.table.selectRow(1)
    slow.gates["dyna_elastic"].set()
    assert pump(lambda: dlg.card is not None) and dlg.card.row.format_key == "dyna_elastic"
    slow.gates["dyna_rate"].set()
    pump(lambda: False, 0.3)
    assert dlg.card.row.format_key == "dyna_elastic"


def test_closing_while_waiting_is_safe(panel, site, pump):
    _connect(panel, site)
    slow = _SlowService(panel._app.matnexus_cards)
    gate = slow.gates["dyna_rate"] = threading.Event()
    dlg = MatNexusDialog(slow, panel)
    dlg.show()
    _search(dlg, pump)
    dlg.table.selectRow(0)
    dlg.reject()
    gate.set()
    pump(lambda: False, 0.3)
    assert dlg.card is None and dlg.registered == []


def test_register_failure_stays_inline(panel, site, pump):
    dlg = _connected(panel, site)
    _search(dlg, pump)
    _pick(dlg, pump, 1)
    dlg.name_edit.setText("a/b")
    QTest.mouseClick(dlg.register_btn, Qt.LeftButton)
    assert "재료카드 이름 오류" in dlg.verdict.text() and dlg.registered == [] and dlg.register_btn.isEnabled()


def test_saved_token_is_reused_but_never_shown(panel, site, pump):
    service = panel._app.matnexus_cards
    _connect(panel, site)
    dlg = MatNexusAccountDialog(service, panel)
    assert dlg.server_edit.text() == site.url and dlg.token_edit.text() == ""
    assert "저장된 토큰" in dlg.token_edit.placeholderText()
    dlg.show()
    QTest.mouseClick(dlg.save_btn, Qt.LeftButton)
    assert pump(lambda: not dlg.isVisible()) and service.account() == MatNexusAccount(site.url, TOKEN)


def test_cancel_while_checking_saves_nothing(panel, site, pump):
    slow = _SlowService(panel._app.matnexus_cards)
    gate = slow.gates["check"] = threading.Event()
    dlg = MatNexusAccountDialog(slow, panel)
    dlg.show()
    dlg.server_edit.setText(site.url)
    dlg.token_edit.setText(TOKEN)
    QTest.mouseClick(dlg.save_btn, Qt.LeftButton)
    QTest.mouseClick(dlg.cancel_btn, Qt.LeftButton)
    gate.set()
    assert pump(lambda: bool(site.requests))
    pump(lambda: False, 0.3)
    assert not slow.account().ready


def test_failed_save_stays_in_the_dialog(panel, site, pump, monkeypatch):
    service = panel._app.matnexus_cards

    def refuse(_account):  # noqa: ANN001, ANN202
        raise MatfitError(ErrorCode.INVALID_STATE, "접속 정보를 저장하지 못했습니다")

    monkeypatch.setattr(service, "save", refuse)
    dlg = MatNexusAccountDialog(service, panel)
    dlg.show()
    dlg.server_edit.setText(site.url)
    dlg.token_edit.setText(TOKEN)
    QTest.mouseClick(dlg.save_btn, Qt.LeftButton)
    assert pump(lambda: dlg.save_btn.isEnabled())
    assert dlg.isVisible() and "저장하지 못했습니다" in dlg.message.text()


def test_damaged_library_card_is_offered_again(panel, site, pump):
    dlg = _connected(panel, site)
    _search(dlg, pump)
    _pick(dlg, pump, 1)
    QTest.mouseClick(dlg.register_btn, Qt.LeftButton)
    library = panel._app.material_cards
    (library._files.root / "materials" / dlg.registered[0].card_id / "card.k").unlink()
    dlg.table.clearSelection()
    _pick(dlg, pump, 1)
    assert "손상됐습니다" in dlg.verdict.text() and dlg.register_btn.isEnabled()
    QTest.mouseClick(dlg.register_btn, Qt.LeftButton)
    assert "등록했습니다" in dlg.verdict.text() and library.card_files(dlg.registered[0].card_id)


def test_server_names_are_shown_as_plain_text(panel, site, pump):
    name = "<img src='file://x/y.png'> A & B"
    site.materials["m-1"]["material_name"] = name
    dlg = _connected(panel, site)
    _search(dlg, pump)
    it = dlg.table.item(0, 1)
    assert it.text() == name and "<img" not in it.toolTip() and "&lt;img" in it.toolTip()


def test_button_is_off_without_the_service(project, qapp):
    p = MaterialCardsPanel(dataclasses.replace(project.app(), matnexus_cards=None))
    assert not p.matnexus_btn.isEnabled() and not p.import_matnexus() and p.import_btn.isEnabled()


def test_unexpected_error_is_shown(panel, site, pump):
    class Broken:
        def account(self):  # noqa: ANN202
            return MatNexusAccount("http://a", "t")

        def search(self, _text):  # noqa: ANN001, ANN202
            raise MatfitError(ErrorCode.NOT_FOUND, "없음")

    dlg = MatNexusDialog(Broken(), panel)
    dlg.show()
    _search(dlg, pump)
    assert "없음" in dlg.status.text() and dlg.search_btn.isEnabled()

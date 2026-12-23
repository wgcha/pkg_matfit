"""단계 27 화면(offscreen): 탄성 + 침식 값 카드(mode auto)의 1. 환경 종류·키워드 글, 가져오기 판정 칩, 2. 모델 › PKG
적용(값·층 모델 '자동'·탐색 범위·저장), 결정 1(최적화 결과 fit_values = 정적·동적 E) 적용·표시, 6 › 등록 글.
합성 카드만(지어낸 값)."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ap_pkg_matfit.application.ports import CardContext
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.ui.pages.material_cards_page import (FIT_NOTE, CardImportDialog, CardInfo, CardPickDialog,
                                                        kind_text, list_keyword, value_kind)
from ap_pkg_matfit.ui.pages.report_page import REGISTER_DONE, REGISTER_EXISTING, REGISTER_OTHER_RUN

EE = ("*MAT_ELASTIC_TITLE\nee_card\n"
      "       701   2.0e-09   21500.0       0.3       0.0       0.0       0.0\n"
      "*MAT_ADD_EROSION\n"
      "       701       0.0     150.0       0.0       0.0       0.0       1.0       1.0\n"
      "       0.0       0.0       0.0      0.03       0.0       0.0       0.0       0.0\n")
RID = "run-20261214T090000Z-a1b2c3"
FIT = {"emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 21234.5678, "emc.dynamic_e": 30123.4,
       "emc.tens_strain": 0.0312345}


def _src(tmp_path, text: str, name: str):  # noqa: ANN001, ANN202
    p = tmp_path / "downloads" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _published(params: dict[str, float]) -> bytes:
    state = PlasticErosion().resolve(ParameterSet.of(params))
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, (("emc", 2),))
    return Mat024ErosionEncoder().encode(state, ctx).text.encode("utf-8")


def _settle(pump) -> None:  # noqa: ANN001
    pump(lambda: False, 0.05)


def _model(make_window, app):  # noqa: ANN001, ANN202
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    return win, mp, mp.material_table


def _picker(card_id: str):  # noqa: ANN202
    def run(dlg: CardPickDialog) -> None:
        assert dlg.select(card_id)
        QTest.mouseClick(dlg.apply_btn, Qt.LeftButton)
    return run


# ---------------------------------------------------------------- §5.3-1 종류·키워드 글, 가져오기 칩

def test_kind_and_keyword_texts_and_import_chip(qapp, project, tmp_path):
    app = project.app()
    assert value_kind("auto", {}) == "탄성+파단"
    assert kind_text("value", "auto", {"tens_strain": 0.03}) == "값을 읽은 카드 · 탄성+파단"
    src = _src(tmp_path, EE, "ee.k")
    dlg = CardImportDialog(app.material_cards, str(src))
    assert dlg.status(701) == "value" and dlg.checkable(701)
    assert dlg.table.item(dlg.row_of(701), 5).text() == "값을 읽은 카드 · 탄성+파단"
    (e,) = app.material_cards.commit(src)
    assert list_keyword(e) == "MAT_001 + ADD_EROSION" and CardInfo.from_entry(e).label == "값을 읽은 카드 · 탄성+파단"
    assert list_keyword(SimpleNamespace(keyword="*MAT_ELASTIC_TITLE", mode="elastic", kind="value", curves=())) == \
        "MAT_001"


# ---------------------------------------------------------------- §5.3-2 PKG 표 적용 → 저장

def test_pkg_apply_elastic_erosion_card_then_save(make_window, project, tmp_path, pump):
    app = project.app()
    ps = app.project_service
    (card,) = app.material_cards.commit(_src(tmp_path, EE, "ee.k"))
    _win, mp, mt = _model(make_window, app)
    ed = mp.package_editor
    assert ed.set_material_mode("emc", "elastic")                       # 적용 전 층 모델 = 탄성
    emc_layer = next(i for i, la in enumerate(ed.layers()) if la.material == "emc")
    assert ed.layers()[emc_layer].material_model == "elastic"
    mp.run_pick = _picker(card.card_id)
    QTest.mouseClick(mt.card_button("emc"), Qt.LeftButton)
    _settle(pump)
    assert mt.card_text("emc") == "ee_card · 값"
    assert float(mt.cell_text("emc", "static_e")) == 21500.0 and float(mt.cell_text("emc", "nu")) == 0.3
    assert float(mt.cell_text("emc", "tens_strain")) == 0.03 and float(mt.cell_text("emc", "comp_pressure")) == 150.0
    assert ed.layers()[emc_layer].material_model == "auto"              # 층 재료 모델 = 자동
    r = mt.materials().index("emc")
    assert mt.table.item(r, 1).text() == "자동"
    keys = mt.key_bounds()
    assert "emc.static_e" in keys and "emc.tens_strain" in keys and "emc.comp_pressure" in keys
    assert not any("원본 그대로 넣는 카드 고정" in t for t in mt.bound_row_texts())
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    lk = m.card_link("emc")
    assert (lk.kind, lk.mode, lk.edited) == ("value", "auto", False)
    assert next(la for la in m.packages[0].layers if la.material == "emc").material_model == "auto"
    assert m.baseline.get("emc.tens_strain") == 0.03 and m.baseline.get("emc.comp_pressure") == 150.0


# ---------------------------------------------------------------- 결정 1: 최적화 결과 fit_values

def test_pkg_apply_registered_fit_card_fills_static_and_dynamic_e(make_window, project, tmp_path, pump):
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])                                            # 범위 = 초기값 기준 자동
    (card,) = app.material_cards.register_approved(_published(FIT), RID, FIT)
    assert dict(card.fit_values) == {k.partition(".")[2]: v for k, v in FIT.items()}
    _win, mp, mt = _model(make_window, app)
    mp.run_pick = _picker(card.card_id)
    QTest.mouseClick(mt.card_button("emc"), Qt.LeftButton)
    _settle(pump)
    assert mt.card_text("emc") == "emc_fit_1214 · 값"                    # 수정됨 아님(적용 값 = fit_values)
    r = mt.materials().index("emc")
    # 칸은 반올림해 보이지만 저장 값은 정확한 fit 값(EXACT 역할)
    assert float(mt.cell_text("emc", "static_e")) == pytest.approx(FIT["emc.static_e"], rel=1e-4)
    assert float(mt.cell_text("emc", "dynamic_e")) == pytest.approx(FIT["emc.dynamic_e"], rel=1e-4)
    assert r >= 0 and not mt.card_edited("emc")
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    assert m.baseline.get("emc.static_e") == FIT["emc.static_e"]
    assert m.baseline.get("emc.dynamic_e") == FIT["emc.dynamic_e"]
    assert not m.card_link("emc").edited
    dy = {o.key: o for o in ps.fit_key_options("dynamic")}
    assert (dy["emc.dynamic_e"].reason, dy["emc.dynamic_e"].has_baseline) == ("", True)


def test_env_detail_shows_fit_values(make_window, project):
    app = project.app()
    (card,) = app.material_cards.register_approved(_published(FIT), RID, FIT)
    win = make_window(app)
    env = win.pages["env"]
    win.tabs.setCurrentWidget(env)
    env.sub_tabs.setCurrentIndex(env.cards_tab_index)
    panel = env.material_cards
    panel.refresh()
    assert panel.select(card.card_id)
    assert panel.kind_chip.text() == "값을 읽은 카드 · 탄성+파단"
    assert FIT_NOTE in panel.reasons_label.text()
    names = {panel.values_table.item(r, 0).text() for r in range(panel.values_table.rowCount())}
    assert names == {"rho", "nu", "static_e", "dynamic_e", "tens_strain"}


def test_register_message_marks_existing_cards(make_window, project):
    rep = make_window(project.app()).pages["report"]
    rep.run_id = rep._register_rid = RID                                          # noqa: SLF001
    rep._register_ok([SimpleNamespace(name="die_fit_1214", kind="value", source_file=f"최적화 승인 {RID}"),
                      SimpleNamespace(name="가져온 emc", kind="value", source_file="published.k")])  # noqa: SLF001
    msg = rep.message.text()
    assert "die_fit_1214, 가져온 emc" + REGISTER_EXISTING in msg and "die_fit_1214" + REGISTER_EXISTING not in msg
    assert "(원본 카드)" not in msg


def test_register_result_follows_started_run_after_switching(make_window, project, monkeypatch):
    """등록하는 동안 다른 실행을 골라도 "(이미 있음)"은 등록을 시작한 실행 기준이고(그 실행에서 새로 등록한 카드에는
    붙지 않음), 결과 글은 어느 실행의 결과인지 앞에 밝힌다(지금 보는 실행의 결과처럼 보이지 않게). 실패도 같다."""
    app = project.app()
    rep = make_window(app).pages["report"]
    gate, fail = threading.Event(), threading.Event()

    def approved_card(rid: str) -> SimpleNamespace:
        assert gate.wait(10) and rid == RID
        if fail.is_set():
            raise MatfitError(ErrorCode.INVALID_STATE, "승인 뒤 결과가 바뀌었다")
        return SimpleNamespace(data=_published(FIT), fit_values=FIT)

    monkeypatch.setattr(app.approval_service, "approved_card", approved_card)
    other = "run-20261215T090000Z-d4e5f6"
    rep.set_run(RID)
    assert rep.register_cards()
    rep.set_run(other)                                                          # 끝나기 전에 다른 실행
    gate.set()
    assert rep.wait_register() and rep.run_id == other
    assert [e.source_file for e in rep.registered] == [f"최적화 승인 {RID}"]
    assert rep.message.text() == REGISTER_OTHER_RUN.format(run_id=RID) + REGISTER_DONE.format(names="emc_fit_1214")
    assert rep.message.property("tone") == "success"
    # 실패 결과도 시작한 실행의 것임을 밝힌다
    gate.clear()
    fail.set()
    rep.set_run(RID)
    assert rep.register_cards()
    rep.set_run(other)
    gate.set()
    assert rep.wait_register() and rep.registered == []
    msg = rep.message.text()
    assert msg.startswith(REGISTER_OTHER_RUN.format(run_id=RID)) and "승인 뒤 결과가 바뀌었다" in msg, msg
    assert rep.message.property("tone") == "danger"

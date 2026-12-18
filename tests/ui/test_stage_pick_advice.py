"""단계 22 K3 화면(§7.7): 피팅 키 창 [변수 추천](예전 [시험 맞춤 제안] 자리 — 버튼 수 그대로) → fit만 체크, 고정 추천은
회색, 행 툴팁에 이유·고정값, 위 한 줄에 요약·근거. 모니터 변수 판별 한 줄(DOE 표본이 다 찼을 때). 값은 모두 합성."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from ap_pkg_matfit.domain.geometry import Layer
from ap_pkg_matfit.ui.pages.run_panel import IDENT_TAIL, RunPanel, ident_text
from ap_pkg_matfit.ui.pages.stage_pick import ADVICE_TEXT
from tests.fixtures.make_project import make_project, submit_and_run


def _row(dlg, key):
    w = dlg.key_list
    return next(w.item(i) for i in range(w.count()) if w.item(i).data(Qt.UserRole) == key)


def _dialog(win, project):
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    return page, page.picker_dialog(0)


def test_advice_button_replaces_test_suggestion_and_checks_fit_only(make_window, project):
    app = project.app()
    win = make_window(app)
    page, dlg = _dialog(win, project)
    texts = [b.text() for b in dlg.findChildren(QPushButton)]
    assert "시험 맞춤 제안" not in texts and texts.count(ADVICE_TEXT) == 1 == texts.count("케이스 모두")
    assert len(texts) == 4                                              # 변수 추천·케이스 모두·확인·취소(버튼 수 그대로)
    assert not dlg.advice_line.isVisibleTo(dlg)
    assert dlg.set_checked("keys", "emc.sigma_y", True)
    dlg.suggest_btn.click()
    # 실행 없음 → 카탈로그·적층(사전) 근거: 2층 PKG 하나는 탄성계수 한 조합만 정한다 → 몫이 큰 emc만 fit
    assert dlg.checked_keys() == ("emc.static_e",)
    adv = dlg.advice
    assert adv is not None and adv.basis == "prior"
    die = _row(dlg, "die.static_e")
    assert "선택 추천(함께 움직임)" in die.text()
    tip = die.toolTip()
    assert "함께 움직임" in tip and "고정값 130000 (기준값)" in tip and "추정" in tip
    assert "피팅 추천" in _row(dlg, "emc.static_e").text()
    line = dlg.advice_line.text()
    assert dlg.advice_line.isVisibleTo(dlg)
    assert line.startswith("추천: 변수 1개(정해지는 방향 1, 예산 기준 1)")  # 계획 평가 수 6 → ⌊6/10⌋ → 1
    assert "함께 움직임 die.static_e~emc.static_e" in line and "근거: 카탈로그·적층, 추정" in line
    assert page.apply_pick(0, dlg.checked_cases(), dlg.checked_keys())
    assert page.model.rows[0].material_keys == ("emc.static_e",)
    dlg.close()


def test_insensitive_key_greyed_and_doe_basis_after_run(make_window, tmp_path):
    """얇고 무른 접착층(daf)은 굽힘 강성 몫이 아주 작아 둔감 → 고정 추천(회색). 실행 뒤에는 최근 실행 DOE 근거
    (4번 탭이 레시피를 adaptive_lhs로 올림: 굽힘 24회 → 첫 DOE 라운드 12 − 초기점 1 = 11 ≥ max(8, 3 × 2))."""
    project = make_project(tmp_path / "doe", budgets=(24, 4))
    app = project.app()
    ps = app.project_service
    pkg = ps.load().packages[0]
    ps.update_package(replace(pkg, layers=(Layer("die", 0.2, "die"), Layer("daf", 0.05, "daf"),
                                           Layer("emc", 0.3, "emc"))))
    ps.update_baseline({"daf.static_e": 200.0, "daf.rho": 1.2e-9, "daf.nu": 0.3})
    win = make_window(app)
    page, dlg = _dialog(win, project)
    assert dlg.set_checked("keys", "daf.static_e", True)
    dlg.apply_suggestion()
    adv = dlg.advice
    daf = _row(dlg, "daf.static_e")
    assert adv.key("daf.static_e").action == "fix" and adv.key("daf.static_e").reasons == ("INSENSITIVE",)
    assert daf.checkState() == Qt.Unchecked and "고정 추천(둔감)" in daf.text()
    assert daf.foreground().color().name().lower() == "#9ca3af"          # 회색(theme.TEXT_FAINT)
    assert "둔감" in daf.toolTip() and "고정값 200" in daf.toolTip()
    assert "고정 1개" in dlg.advice_line.text()
    dlg.close()
    # DOE 근거: 같은 Stage·시험·케이스로 실행한 뒤
    rid = submit_and_run(app, project.recipe_path)
    page, dlg = _dialog(win, project)
    dlg.apply_suggestion()
    assert dlg.advice.basis == "doe" and dlg.advice.notes[0] == f"최근 실행 {rid} DOE 기준"
    assert "근거: 최근 실행 DOE n=" in dlg.advice_line.text()
    dlg.close()


def test_without_advisor_falls_back_to_test_keys(make_window, project):
    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    dlg = page.picker_dialog(0)
    dlg._advise = None
    assert dlg.set_checked("keys", "emc.sigma_y", True)
    dlg.apply_suggestion()
    assert set(dlg.checked_keys()) == set(dlg.suggested) and dlg.advice is None
    assert not dlg.advice_line.isVisibleTo(dlg)
    dlg.close()


def test_monitor_identifiability_line(qapp, project):
    app = project.app()
    rid = submit_and_run(app, project.recipe_path)
    from ap_pkg_matfit.application.fit_advisor import advisor_for

    fa = advisor_for(app)
    panel = RunPanel(app.run_service, root=app.project_root, monitor=True, advisor=fa.monitor_advice)
    panel.set_run(rid)
    panel.stage_combo.setCurrentIndex(panel.stage_combo.findText("static_fit"))
    panel.refresh_graphics()
    text = panel.ident_label.text()
    assert panel.ident_label.isVisibleTo(panel)
    n = app.run_reader.stage_digest(rid, "static_fit")["identifiability"]["n"]
    assert text.startswith(f"변수 판별(추정, DOE n={n}): ")
    assert text.endswith(f"— {IDENT_TAIL}") and "4. 최적화 계획" in text
    assert text == ident_text(fa.advise_run(rid, "static_fit"))
    assert not panel.findChildren(QPushButton, "ident")                    # 버튼 없음
    panel.set_advisor(None)
    assert not panel.ident_label.isVisibleTo(panel)
    plain = RunPanel(app.run_service, root=app.project_root, monitor=True)
    plain.set_run(rid)
    assert not plain.ident_label.isVisibleTo(plain)

"""단계 22 K3 화면(§7.7): 피팅 키 창 [변수 추천](예전 [시험 맞춤 제안] 자리 — 버튼 수 그대로) → fit만 체크, 고정 추천은
회색, 행 툴팁에 이유·고정값, 위 한 줄에 요약·근거. 모니터 변수 판별 한 줄(DOE 표본이 다 찼을 때). 값은 모두 합성."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from ap_pkg_matfit.application.fit_advisor import WHY_NO_FEATURES, advisor_for
from ap_pkg_matfit.domain.geometry import Layer
from ap_pkg_matfit.domain.knowledge import identify as I
from ap_pkg_matfit.domain.knowledge.identify import min_samples
from ap_pkg_matfit.ui.pages.run_panel import IDENT_PRIOR, IDENT_RULE, IDENT_TAIL, RunPanel, ident_text
from ap_pkg_matfit.ui.pages.stage_pick import ADVICE_TEXT, advice_summary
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
    assert "선택 추천(다른 변수와 효과가 겹침)" in die.text()
    tip = die.toolTip()
    assert "다른 변수와 효과가 겹침" in tip and "고정값 130000 (기준값)" in tip and "추정" in tip
    assert "피팅 추천" in _row(dlg, "emc.static_e").text()
    line = dlg.advice_line.text()
    assert dlg.advice_line.isVisibleTo(dlg)
    assert line.startswith("추천: 변수 1개(데이터로 정할 수 있는 변수 1개, 시도 횟수 기준 1)")  # 계획 평가 수 6 → ⌊6/10⌋ → 1
    assert "효과가 겹침 die.static_e~emc.static_e" in line and "근거: 참고값표·적층 계산, 추정" in line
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
    assert daf.checkState() == Qt.Unchecked and "고정 추천(영향 작음)" in daf.text()
    assert daf.foreground().color().name().lower() == "#9ca3af"          # 회색(theme.TEXT_FAINT)
    assert "영향 작음" in daf.toolTip() and "고정값 200" in daf.toolTip()
    assert "고정 1개" in dlg.advice_line.text()
    dlg.close()
    # DOE 근거: 같은 Stage·시험·케이스로 실행한 뒤
    rid = submit_and_run(app, project.recipe_path)
    page, dlg = _dialog(win, project)
    dlg.apply_suggestion()
    assert dlg.advice.basis == "doe" and dlg.advice.notes[0] == f"최근 실행 {rid} DOE 기준"
    assert "근거: 최근 실행의 첫 DOE 결과 n=" in dlg.advice_line.text()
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


def _monitor(app, rid, advisor):
    panel = RunPanel(app.run_service, root=app.project_root, monitor=True, advisor=advisor)
    panel.set_run(rid)
    panel.stage_combo.setCurrentIndex(panel.stage_combo.findText("static_fit"))
    panel.refresh_graphics()
    return panel


def test_monitor_identifiability_line(qapp, project):
    app = project.app()
    rid = submit_and_run(app, project.recipe_path)
    fa = advisor_for(app)
    plain = RunPanel(app.run_service, root=app.project_root, monitor=True)
    plain.set_run(rid)
    assert not plain.ident_label.isVisibleTo(plain)
    panel = _monitor(app, rid, fa.monitor_advice)
    text = panel.ident_label.text()
    assert panel.ident_label.isVisibleTo(panel)
    n = app.run_reader.stage_digest(rid, "static_fit")["identifiability"]["n"]
    assert text.startswith(f"변수 판별(추정, DOE n={n}): ")
    assert text.endswith(f"— {IDENT_TAIL}") and "4. 최적화 계획" in text
    assert text == ident_text(fa.advise_run(rid, "static_fit"))
    # 굽힘 6회 < 8 → 사전(카탈로그·적층) 근거: 문구가 그 근거를 밝히고 사전 근거의 방향 수를 보인다(검증 지적 L2)
    adv = fa.advise_run(rid, "static_fit")
    assert n < min_samples(2) and adv.basis == "prior" and adv.r_eff == 1
    assert f"DOE 점 부족(필요 8) → {IDENT_PRIOR} 데이터로 정할 수 있는 변수 1개 / 전체 2개 · " in text and IDENT_RULE not in text
    assert "효과가 겹침 die.static_e~emc.static_e" in text
    # 충격 4회 < 8, 충격은 사전 근거 없음 → 규칙만: 방향 판정 안 함, 카탈로그·적층 문구 없음
    imp = fa.monitor_advice(rid, "impact_fit")
    assert imp is not None and imp.basis == "rule"
    assert f"DOE 점 부족(필요 8) → {IDENT_RULE}" in ident_text(imp) and IDENT_PRIOR not in ident_text(imp)
    # 버튼 없음: 추천기가 있어도 버튼(개수·문구)이 추천기 없는 패널과 같다
    labels = [b.text() for b in panel.findChildren(QPushButton)]
    assert labels and labels == [b.text() for b in plain.findChildren(QPushButton)]
    assert not any("변수" in t or "추천" in t or "판별" in t for t in labels)
    panel.set_advisor(None)
    assert not panel.ident_label.isVisibleTo(panel)


def test_monitor_line_shows_actual_fallback_reason(qapp, project, monkeypatch):
    """검증 지적 L2: 표본은 충분한데(n ≥ 8) 지표가 모두 유한하지 않아 DOE 특징이 없으면 "표본 부족"이 아니라 그
    이유("DOE 특징 없음…")를 보인다. DOE 판독은 실제 표본을 늘리고 지표를 지운 합성값."""
    app = project.app()
    rid = submit_and_run(app, project.recipe_path)
    real = app.run_reader.doe_data(rid, "static_fit")
    need = min_samples(len(real.keys))
    k = -(-need // real.n)
    fake = replace(real, points=real.points * k, candidate_ids=real.candidate_ids * k, complete=True,
                   evaluations=tuple(tuple({**e, "metrics": []} for e in evs) for evs in real.evaluations) * k)
    monkeypatch.setattr(app.run_reader, "doe_data", lambda run_id, stage_id: fake)
    fa = advisor_for(app)
    adv = fa.monitor_advice(rid, "static_fit")
    assert adv is not None and adv.basis == "prior" and adv.n_samples >= need and adv.notes[0] == WHY_NO_FEATURES
    panel = _monitor(app, rid, fa.monitor_advice)
    text = panel.ident_label.text()
    assert text == ident_text(adv) and f"{WHY_NO_FEATURES} → {IDENT_PRIOR} 데이터로 정할 수 있는 변수" in text
    assert "DOE 점 부족" not in text


def test_advice_line_labels_cap_by_its_source():
    """검증 지적 L1(화면): 위 한 줄의 "예산 기준"은 예산이 허락하는 변수 수 ⌊budget/10⌋. cap을 r_eff가 정했을 때
    (예산 40 → 4 ≥ r_eff 1) cap 값 1을 "예산 기준"으로 붙이지 않는다. 넘는 키 이유도 RANK(예산이 정하면 BUDGET)."""
    S = np.array([[10.0, 10.0], [0.0, 1.2]])                      # r_eff 1, 두 키 모두 잔차 ≥ 1 (합성)
    rank = I.advise(S, ["m.p", "m.q"], budget=40, basis="prior")
    assert rank.cap == rank.r_eff == 1 and rank.key("m.p").reasons[0] == "RANK"
    assert advice_summary(rank).startswith("추천: 변수 1개(데이터로 정할 수 있는 변수 1개, 시도 횟수 기준 4)")
    auto = I.advise(S, ["m.p", "m.q"], budget=None, basis="prior")
    assert advice_summary(auto).startswith("추천: 변수 1개(데이터로 정할 수 있는 변수 1개, 시도 횟수 자동)")
    tight = I.advise(np.diag([5.0, 4.0, 3.0]), ["a.x", "b.x", "c.x"], budget=20, basis="prior")
    assert tight.cap == 2 < tight.r_eff and tight.key("c.x").reasons == ("BUDGET",)
    assert advice_summary(tight).startswith("추천: 변수 2개(데이터로 정할 수 있는 변수 3개, 시도 횟수 기준 2)")

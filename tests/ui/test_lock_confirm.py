"""단계 22 K1 화면: Lock 확정 창(이유 필수, 비물리면 늘 꺼짐 + 안내), 모니터 guard 줄(물리 타당성 확인 필요 → 창 →
확정), 파라미터 카드 등급 표시, 리포트 페이지 승인 단추. 값은 합성."""
from __future__ import annotations

import json

import yaml

from ap_pkg_matfit.application.knowledge_service import UNPHYSICAL_GUIDE
from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.knowledge.plausibility import Finding, Grade, Verdict
from ap_pkg_matfit.domain.run_view import ParamRow
from ap_pkg_matfit.ui.pages.lock_confirm import LockConfirmDialog
from ap_pkg_matfit.ui.pages.monitor_page import GUARD_TEXT
from ap_pkg_matfit.ui.widgets import ParamCard

SYN_MOLD = {"schema": 1, "units": "ton-mm-s",
            "sources": {"syn_src": {"kind": "internal_test", "note": "합성 시험 출처"}},
            "families": {"polymer.local_syn_mold": {
                "label_ko": "합성 몰드", "aliases": ["syn_mold_x"],
                "params": {"static_e": {"typical": 4.0e4, "range": [3.5e4, 4.5e4], "limit": [1.0e4, 1.0e5],
                                        "limit_basis": "source", "src": ["syn_src"]}}}}}


def _verdict(grade: Grade, value: float) -> Verdict:
    f = Finding("emc.static_e", value, "MPa", grade, "limit" if grade == Grade.UNPHYSICAL else "range",
                range=(3.5e4, 4.5e4), limit=(1.0e4, 1.0e5), limit_layer="user", limit_src=("syn_src",),
                family_id="polymer.local_syn_mold")
    return Verdict(grade, (f,), unclassified=("die",), labels=(("polymer.local_syn_mold", "합성 몰드"),))


def test_dialog_requires_note(qapp):
    dlg = LockConfirmDialog("static_fit", _verdict(Grade.CAUTION, 2.0e4))
    assert dlg.table.columnCount() == 6
    assert [dlg.table.horizontalHeaderItem(c).text() for c in range(6)] == ["변수", "값", "범위", "한계(출처)", "판정", "원인"]
    (row,) = dlg.row_texts()
    assert row.startswith("emc.static_e | 20000 MPa | 35000 ~ 45000 | 10000 ~ 100000 (내 참고값표: syn_src) | 주의")
    assert not dlg.confirm_btn.isEnabled() and not dlg.guide.isVisibleTo(dlg)
    assert "상온" in dlg.temperature.text() and "die" in dlg.unclassified.text()
    dlg.note_edit.setPlainText("  ")
    assert not dlg.confirm_btn.isEnabled()
    dlg.note_edit.setPlainText("합성 확인")
    assert dlg.confirm_btn.isEnabled() and dlg.note() == "합성 확인"
    dlg.deleteLater()


def test_dialog_unphysical_always_disabled_with_guide(qapp):
    dlg = LockConfirmDialog("static_fit", _verdict(Grade.UNPHYSICAL, 2.0e5))
    assert dlg.guide.isVisibleTo(dlg) and dlg.guide.text() == UNPHYSICAL_GUIDE
    assert not dlg.note_edit.isEnabled()
    dlg.note_edit.setPlainText("이유")
    assert not dlg.confirm_btn.isEnabled()
    dlg.deleteLater()


def test_param_card_grade_marks(qapp):
    card = ParamCard()
    card.resize(360, 200)
    card.set_rows([ParamRow("emc.static_e", 2.0e4, "MPa", 1.5e4, 2.5e4, grade="caution", grade_tip="tip"),
                   ParamRow("die.static_e", 1.3e5, "MPa", 1.0e5, 1.6e5, grade="unphysical"),
                   ParamRow("emc.dynamic_e", 3.0e4, "MPa", 2.0e4, 4.0e4)], "c0001")
    assert card.grade_marks() == [("emc.static_e", "주의"), ("die.static_e", "물리적으로 불가능")]
    assert not card.grab().isNull()                         # 그리기(테두리·등급 글)
    card.deleteLater()


def test_monitor_guard_row_opens_dialog_then_confirms(make_window, project):
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    (d / "catalog.local.yaml").write_text(yaml.safe_dump(SYN_MOLD, allow_unicode=True), encoding="utf-8")
    app = project.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    from ap_pkg_matfit.application.run_service import RunRequest
    rid = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    assert app.worker.run_once() == rid
    assert str(app.run_service.status(rid).status) == "awaiting_lock"
    win = make_window(app)
    mon = win.pages["monitor"]
    mon.attach_run(rid)
    mon.on_summary(app.run_service.status(rid))
    assert list(mon.confirm_buttons) == ["static_fit"] and mon.guard_stages == ["static_fit"]
    infos = [mon._grid.itemAt(i).widget().text() for i in range(mon._grid.count())
             if hasattr(mon._grid.itemAt(i).widget(), "text")]
    assert any(t.endswith(GUARD_TEXT) for t in infos)
    btn = mon.confirm_buttons["static_fit"]
    assert btn.isEnabled()
    # 파라미터 카드 등급(계획 근거)
    rows = mon.panel._graded("static_fit", [ParamRow("emc.static_e", 2.0e4, "MPa", 1.5e4, 2.5e4)])
    assert rows[0].grade == "caution" and "합성 몰드" in rows[0].grade_tip
    seen = []
    mon.open_dialog = lambda dlg: (seen.append(dlg.row_texts()), None)[1]      # 취소
    mon.reviewer_edit.setText("eng.kim")
    btn.click()
    assert seen and seen[0][0].startswith("emc.static_e") and "취소" in mon.message.text()
    assert str(app.run_service.status(rid).status) == "awaiting_lock"
    mon.open_dialog = lambda dlg: "합성 확인"
    btn.click()
    assert str(app.run_service.status(rid).status) == "queued", mon.message.text()
    conf = json.loads((project.root / "runs" / rid / "locks/static_fit.confirmed.json").read_bytes())
    assert conf["note"] == "합성 확인" and conf["plausibility"]["worst"] == "caution"


def test_report_page_disables_approve_for_unphysical(make_window, project):
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    syn = dict(SYN_MOLD, families={"polymer.local_syn_mold": dict(
        SYN_MOLD["families"]["polymer.local_syn_mold"],
        params={"static_e": {"typical": 4.0e5, "range": [3.5e5, 4.5e5], "limit": [3.0e5, 5.0e5],
                             "limit_basis": "source", "src": ["syn_src"]}})})
    (d / "catalog.local.yaml").write_text(yaml.safe_dump(syn, allow_unicode=True), encoding="utf-8")
    app = project.app()
    from tests.fixtures.make_project import submit_and_run
    rid = submit_and_run(app, project.recipe_path)              # 분류 없이 실행(멈추지 않음)
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    win = make_window(app)
    page = win.pages["report"]
    page.set_run(rid)
    assert page.plaus_label.isVisibleTo(page) and page.plaus_label.text().startswith("물리 타당성: 물리적으로 불가능")
    assert not page.approve_btn.isEnabled() and page.hold_btn.isEnabled()
    # 판정을 못 내면 줄을 숨기지 않고 이유를 보인다(승인 때 서비스가 다시 판정 — K1 수정)

    def boom(_rid):
        raise RuntimeError("합성 판정 오류")

    app.approval_service.plausibility = boom
    page.set_run(rid)
    text = page.plaus_label.text()
    assert page.plaus_label.isVisibleTo(page) and text.startswith("물리 타당성: 판정하지 못했습니다")
    assert "승인할 때 다시 판정합니다" in text


def test_dialog_marks_rule_based_limit(qapp):
    """`limit_basis: rule`(범위 ÷2·×2) 한계는 표·문구에 "규칙 한계"로 보인다(K1 수정 — 바깥 한계 출처가 없어 규칙 한계를 씀)."""
    from dataclasses import replace
    v = _verdict(Grade.UNPHYSICAL, 2.0e5)
    v = replace(v, findings=tuple(replace(f, limit_basis=("rule", "rule"), limit_layer="builtin") for f in v.findings))
    dlg = LockConfirmDialog("static_fit", v)
    (row,) = dlg.row_texts()
    assert "10000 ~ 100000 (기본 참고값표: syn_src) · 규칙 한계 | 물리적으로 불가능" in row
    dlg.deleteLater()


def test_dialog_shows_reason_needed_without_grade(qapp):
    """재검증 D-1: 판정 등급과 별도로 이유가 필요한 Stage(판정할 수 없음)도 창을 열고 까닭을 보인다(판정 없음도 됨)."""
    dlg = LockConfirmDialog("dyn_first", None, why="물리 타당성을 판정할 수 없습니다 — 받은 Lock을 확인할 수 없음")
    assert dlg.why.isVisibleTo(dlg) and dlg.why.text().startswith("물리 타당성을 판정할 수 없습니다")
    assert dlg.head.text() == "dyn_first 결과의 물리 타당성: 판정하지 못함"
    assert not dlg.confirm_btn.isEnabled() and dlg.table.rowCount() == 0 and not dlg.guide.isVisibleTo(dlg)
    dlg.note_edit.setPlainText("합성 확인")
    assert dlg.confirm_btn.isEnabled()
    dlg.deleteLater()
    plain = LockConfirmDialog("static_fit", _verdict(Grade.CAUTION, 2.0e4))
    assert not plain.why.isVisibleTo(plain)
    plain.deleteLater()


def test_monitor_lists_every_stage_the_run_waits_for_and_asks_reason(make_window, tmp_path):
    """재검증 D-1(c3 화면): 같은 Wave의 manual Stage를 기다리는 동안 받은 프로젝트 Lock 파일을 다시 저장하면, 모니터는
    그 auto Stage도 확정 줄(물리 타당성 확인 필요)로 켜고 이유 창을 연다. manual만 확정해서는 다시 큐에 넣지 않고, 둘 다
    확정하면 끝까지 간다(합성 값)."""
    from ap_pkg_matfit.application.run_service import RunRequest
    from tests.fixtures.make_project import make_project
    from tests.integration.test_plausibility_guard import PROJECT_LOCK_PATH, project_lock_setup, resave_lock
    fx = make_project(tmp_path / "mon", n_cases=1, budgets=(4, 3))
    app = fx.app()
    lp = project_lock_setup(fx, app, manual_wait=True)
    rid = app.run_service.submit(RunRequest("recipe", PROJECT_LOCK_PATH))
    assert app.worker.run_once() == rid
    resave_lock(lp)
    win = make_window(app)
    mon = win.pages["monitor"]
    mon.attach_run(rid)
    mon.on_summary(app.run_service.status(rid))
    assert list(mon.confirm_buttons) == ["dyn_first", "man_die"] and mon.guard_stages == ["dyn_first"]
    assert mon.confirm_buttons["dyn_first"].isEnabled() and mon.confirm_buttons["man_die"].isEnabled()
    mon.reviewer_edit.setText("eng.kim")
    mon.open_dialog = lambda dlg: None                       # man_die는 창 없이(정상·manual) 확정
    mon.confirm_buttons["man_die"].click()
    assert str(app.run_service.status(rid).status) == "awaiting_lock", mon.message.text()
    assert app.worker.run_once() is None
    assert mon.confirm_buttons["dyn_first"].isEnabled() and not mon.confirm_buttons["man_die"].isEnabled()
    seen = []
    mon.open_dialog = lambda dlg: (seen.append(dlg.why.text()), "합성: 같은 값 다시 저장")[1]
    mon.confirm_buttons["dyn_first"].click()
    assert seen and seen[0].startswith("물리 타당성을 판정할 수 없습니다")
    assert str(app.run_service.status(rid).status) == "queued", mon.message.text()
    assert app.worker.run_once() == rid
    assert str(app.run_service.status(rid).status) == "succeeded"

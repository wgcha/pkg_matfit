"""단계 연결 끊김 수정(PR 1) 화면 시험: 4번 프로필·Lock 참조, 3번 데이터 공유 표시, CHIT 패키지 콤보 등."""
from __future__ import annotations

from dataclasses import replace

import pytest

from tests.fixtures.chit_project import make_chit_project


def _idle(panel, pump) -> None:
    assert pump(lambda: not panel.busy, 60)
    pump(lambda: False, 0.05)


# ---------------------------------------------------------------- 11. CHIT 패키지 콤보만 바꿔도 재확정 가능

def test_chit_package_combo_change_alone_allows_reconfirm(qapp, tmp_path, pump):
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
    from tests.fixtures.chit_project import link_summary_rig

    app = make_chit_project(tmp_path, datasets=False).app()
    r = link_summary_rig(app)
    pkg = app.project_service.load().package(r.package.package_id)
    app.project_service.update_package(PackageSpec("pkg_other", pkg.length_mm, pkg.width_mm,
                                                   (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))))
    panel = ChitPanel(app)
    panel.show()
    try:
        panel.reload()
        panel.select_recipe(r.recipe_id)
        assert "확정됨" in panel.state_badge.text() and not panel.confirm_btn.isEnabled()
        panel.package_combo.setCurrentIndex(panel.package_combo.findData("pkg_other"))
        assert panel.state_badge.text() == "미확정 변경"
        assert panel.confirm_btn.isEnabled()
        assert not panel._already_confirmed(panel.values())        # noqa: SLF001 - 확정 거부 조건
    finally:
        panel.wait()
        panel.close()


# ---------------------------------------------------------------- 3. 3단계 chit 케이스 방향 기본값

def test_new_chit_case_defaults_to_confirmed_recipe_side(qapp, tmp_path):
    from ap_pkg_matfit.ui.main_window import MainWindow

    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    r0 = app.rig_recipes.confirmed("chit_rear_comp")
    d = app.rig_recipes.new_draft("chit_front_comp", r0.rig.rig_id, r0.package.package_id, "compression", "front")
    app.rig_recipes.save_draft(d)
    app.rig_recipes.confirm("chit_front_comp")
    win = MainWindow(app, poll_interval_ms=50)
    try:
        page = win.pages["data"]
        assert page._chit_default_side() == "rear"            # noqa: SLF001 - 두 방향이 다 있으면 기본 rear
        # rear 레시피 확정본을 지우면(front만 남음) 기본은 front
        idx = app.project_service._files.root / "test_recipes" / "chit_rear_comp" / "confirmed.json"  # noqa: SLF001
        idx.write_text('{"confirmed": []}', encoding="utf-8")
        assert page._chit_default_side() == "front"           # noqa: SLF001
        page.new_id.setText("chit_new")
        page.new_test.setCurrentIndex(page.new_test.findData("impact.chit@1"))
        page.add_case()
        c = app.project_service.load().case("chit_new")
        assert c is not None and c.orientation == "front" and c.test_recipe_id == "chit_front_comp"
    finally:
        win.close()


# ---------------------------------------------------------------- 1·14. 4번 자동 채움·고르기 창 표시

def test_stage_autofill_skips_validation_and_representative_cases(make_window, project):
    app = project.app()
    ps = app.project_service
    ps.copy_case("impact_a_30", "impact_a_30_p50")
    ps.register_curves("impact_a_30_p50", ps.dataset_curves("impact_a_30")[:1],
                       import_meta={"scatter": {"source_case": "impact_a_30", "quantile": 0.5}})
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    assert set(page.cases_for("impact.compact@1")) == {"impact_a_30", "impact_a_44"}   # drop_a·b(검증)·p50 제외
    combo = page.table.cellWidget(0, 1)
    combo.setCurrentIndex(combo.findData("impact.compact@1"))
    assert set(page.model.rows[0].cases) == {"impact_a_30", "impact_a_44"}
    dlg = page.picker_dialog(0)
    texts = {dlg.case_list.item(i).data(0x0100): dlg.case_list.item(i).text() for i in range(dlg.case_list.count())}
    assert "대표(p50)" in texts["impact_a_30_p50"] and "검증" in texts["drop_a"]
    dlg.close()


# ---------------------------------------------------------------- 12. 위치 조건 저장 때 형상 문제 알림

def test_bend_condition_save_reports_geometry_problem(qapp, project):
    from ap_pkg_matfit.ui.pages.bend_conditions import BendConditionTable

    app = project.app()
    t = BendConditionTable(app.project_service)
    t.load(app.project_service.load().cases)
    t.set_row("bend_a_front", line="along_length")
    assert "모델을 만들 수 없습니다" in t.message.text() and "span" in t.message.text()
    t.set_row("bend_a_front", line="along_width")
    assert t.message.text() == "저장: bend_a_front"
    t.close()


# ---------------------------------------------------------------- 13. 원본 데이터 공유 표시

def test_shared_dataset_badge_in_case_and_condition_tables(make_window, project):
    app = project.app()
    app.project_service.copy_case("bend_a_front", "bend_a_front_p2")
    win = make_window(app)
    page = win.pages["data"]
    page.refresh_cases()
    t = page.case_table
    row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == "bend_a_front_p2")
    assert "원본 데이터 공유" in t.item(row, 3).text() and "bend_a_front" in t.item(row, 3).text()
    orig = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == "bend_a_front")
    assert "공유" not in t.item(orig, 3).text()
    cond = win.pages["model"].bend_conditions
    cond.load(app.project_service.load().cases)
    r = cond.row_of("bend_a_front_p2")
    assert "원본 데이터 공유" in cond.table.item(r, 0).text()
    assert cond.table.item(r, 0).data(0x0100) == "bend_a_front_p2"


# ---------------------------------------------------------------- 10. Lock 참조 콤보·고정 키 표시·규칙 일치

def test_lock_reference_combo_shows_locked_keys_and_matches_compiler(make_window, project):
    from PySide6.QtWidgets import QComboBox

    from ap_pkg_matfit.ui.pages.stage_page import C_FROM, C_KEYS
    from tests.fixtures.make_project import submit_and_run

    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    combo = page.table.cellWidget(1, C_FROM)
    assert isinstance(combo, QComboBox)
    assert [combo.itemData(k) for k in range(combo.count())] == ["", "static_fit.static_properties"]
    assert combo.currentData() == "static_fit.static_properties"
    assert page.locked_keys(1) == ("die.static_e", "emc.static_e")
    assert "die.static_e" in combo.toolTip() and "emc.static_e" in combo.toolTip()
    first = page.table.cellWidget(0, C_FROM)
    assert [first.itemData(k) for k in range(first.count())] == [""]          # 첫 Stage는 참조할 Lock 없음
    # Lock으로 받은 키를 다시 탐색하면: 화면 검사와 컴파일러가 같은 판정(오류)
    page.table.item(1, C_KEYS).setText("emc.dynamic_e, emc.static_e")
    assert "emc.static_e" in page.key_problems().get(1, {})
    assert "Lock" in page.key_problems()[1]["emc.static_e"]
    page.save_path.setText("recipes/lock_overlap.yaml")
    assert not page.save_and_validate()
    issues = app.run_service.validate_recipe("recipes/lock_overlap.yaml", None)
    assert any(i.severity == "error" and "emc.static_e" in (i.path + i.message) for i in issues), issues
    # Lock 출력 이름을 바꾸면 참조 목록이 따라간다
    page.table.item(1, C_KEYS).setText("emc.dynamic_e")
    page.table.item(0, 7).setText("props")
    combo = page.table.cellWidget(1, C_FROM)
    assert "static_fit.props" in [combo.itemData(k) for k in range(combo.count())]
    assert page.set_lock_from(1, "static_fit.props") and page.model.rows[1].lock_from == "static_fit.props"
    # 실행 뒤에는 확정 값이 툴팁에 보인다
    page.table.item(0, 7).setText("static_properties")
    assert page.set_lock_from(1, "static_fit.static_properties")
    submit_and_run(app, project.recipe_path)
    page.picker.choose(project.recipe_path)
    tip = page.table.cellWidget(1, C_FROM).toolTip()
    assert "고정 값" in tip and "die.static_e =" in tip, tip


# ---------------------------------------------------------------- 2. 1. 환경 프로필 → 4번 계획 → 실행

def test_env_profile_reaches_plan_profile_combo_and_run(make_window, project):
    app = project.app()
    win = make_window(app)
    env, page = win.pages["env"], win.pages["stage"]
    page.picker.choose(project.recipe_path)
    assert page.profile_combo.currentData() == "mock_test"
    assert "(기본)" in page.profile_combo.currentText()
    env.profile_combo.setCurrentText("local_dyna")
    assert env.set_project_profile()
    assert app.project_service.load().default_profile == "local_dyna"
    assert page.profile_combo.currentData() == "local_dyna"            # 예전 기본을 쓰던 계획은 따라간다
    assert page.verdict.text() == "저장 안 된 변경"
    page.save_and_validate()
    assert app.run_service.profile_for(project.recipe_path).profile_id == "local_dyna"
    assert page.set_profile("mock_test")                                 # 계획에서 직접 고르면 그 값으로 실행
    assert page.save_and_validate(), page.result_label.text()
    assert app.run_service.profile_for(project.recipe_path).profile_id == "mock_test"
    assert "ncpu" in page.profile_combo.toolTip()


# ---------------------------------------------------------------- 6. 굽힘 저장 안 된 편집 보존

def test_bend_unsaved_jig_edits_survive_reload_triggers(make_window, project):
    from ap_pkg_matfit.ui.pages.recipe_steps import REDO

    app = project.app()
    win = make_window(app)
    mp = win.pages["model"]
    ps = app.project_service
    spin = mp.jig_editor.spins["bending.3point@1"]["support_span_mm"]
    spin.setValue(9.0)
    assert mp.unsaved and mp.bend_steps.states[1] == REDO and "미저장" in mp.bend_steps.text()
    # 위치 조건 변경(다시 읽기) → 편집을 먼저 저장하고 화면 값 유지
    mp.bend_conditions.set_row("bend_a_front", offset=0.5)
    assert dict(ps.load().case("bend_a_front").jig_overrides).get("support_span_mm") == 9.0
    assert ps.load().case("bend_a_front").span_offset_mm == 0.5          # 조건 변경도 남는다
    assert spin.value() == 9.0 and not mp.unsaved
    # 3단계 데이터 등록 등으로 다시 읽기 → 하중 편집도 먼저 저장
    mp.jig_editor.loads.set_cell("bend_a_rear", "velocity", "55")
    win.pages["data"].project_changed.emit()
    assert dict(ps.load().case("bend_a_rear").load)["velocity"] == 55.0
    # 잘못된 값이면 저장하지 않고 화면 값을 그대로 두고 경고
    mp.jig_editor.loads.set_cell("bend_a_rear", "velocity", "abc")
    mp.reload_project()
    assert "저장하지 못해" in mp.apply_message.text()
    r = next(i for i, c in enumerate(mp.jig_editor.loads.cases) if c.case_id == "bend_a_rear")
    assert mp.jig_editor.load_table.item(r, 2).text() == "abc" and mp.unsaved


def test_unsaved_pkg_edits_kept_on_reload(make_window, project):
    app = project.app()
    win = make_window(app)
    mp = win.pages["model"]
    saved = app.project_service.load().packages[0].length_mm
    mp.package_editor.length_spin.setValue(saved + 1.0)
    win.pages["data"].project_changed.emit()
    assert mp.package_editor.length_spin.value() == saved + 1.0
    assert "PKG 편집이 아직 저장되지 않았습니다" in mp.pkg_message.text()
    assert app.project_service.load().packages[0].length_mm == saved
    assert mp.save_package() and not mp.unsaved

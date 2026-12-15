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


# ---------------------------------------------------------------- 3. 새 chit 케이스 방향 기본값(2단계 [하중 추가])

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
        links = app.recipe_links
        assert links.new_case_orientation("impact.chit@1") == "rear"    # 두 방향이 다 있으면 기본 rear
        # rear 레시피 확정본을 지우면(front만 남음) 기본은 front
        idx = app.project_service._files.root / "test_recipes" / "chit_rear_comp" / "confirmed.json"  # noqa: SLF001
        idx.write_text('{"confirmed": []}', encoding="utf-8")
        assert links.new_case_orientation("impact.chit@1") == "front"
        loads = win.pages["model"].chit.loads                          # 케이스(하중) 추가는 2단계 케이스별 하중에서
        for c in list(app.project_service.load().cases):               # 표가 비면 기본 하중·연결 방향으로 새로 만든다
            if c.test_id == "impact.chit@1":
                app.project_service.delete_case(c.case_id)
        loads.load(app.project_service.load().cases)
        loads.new_id.setText("chit_new")
        assert loads.add_load_case() == "chit_new"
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

def test_bend_condition_save_reports_geometry_problem(make_window, project):
    """위치 조건은 바로 저장하고, 적용 PKG에 맞지 않으면(형상 오류) 그 자리에서 한국어로 알린다."""
    page = make_window(project.app()).pages["model"].bend
    assert page.new_method() == "bend_std"
    t = page.conditions
    line = t.table.cellWidget(0, 2)
    line.setCurrentIndex(line.findData("along_length"))
    msg = t.message.text()
    assert "모델을 만들 수 없습니다" in msg and "지지 스팬" in msg and "span" not in msg     # 화면 문구는 한국어
    t.table.cellWidget(0, 2).setCurrentIndex(line.findData("along_width"))
    assert t.message.text() == "저장: 조건 front."


# ---------------------------------------------------------------- 13. 원본 데이터 공유 표시

def test_shared_dataset_badge_in_case_table(make_window, project):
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
    assert page.verdict.text() != "저장 안 된 변경"                      # 파일도 이미 새 기본 → 다시 읽음
    assert app.run_service.profile_for(project.recipe_path).profile_id == "local_dyna"
    # 편집 중인 계획: 화면 값도 따라가고 저장 안 된 변경으로 남는다(파일은 서비스가 이미 고침)
    page._mark_dirty()                                                   # noqa: SLF001
    env.profile_combo.setCurrentText("mock_test")
    assert env.set_project_profile()
    assert page.profile_combo.currentData() == "mock_test" and page.verdict.text() == "저장 안 된 변경"
    assert app.run_service.profile_for(project.recipe_path).profile_id == "mock_test"
    assert page.save_and_validate(), page.result_label.text()
    # 계획에서 직접 고른 다른 프로필은 1. 환경 변경을 따라가지 않는다
    assert page.set_profile("local_dyna_mpp")
    page.save_and_validate()
    env.profile_combo.setCurrentText("local_dyna")
    assert env.set_project_profile()
    assert app.run_service.profile_for(project.recipe_path).profile_id == "local_dyna_mpp"
    assert page.profile_combo.currentData() == "local_dyna_mpp"
    assert "ncpu" in page.profile_combo.toolTip()


def test_env_profile_reaches_recipe_without_opening_plan(make_window, project):
    app = project.app()
    win = make_window(app)
    env = win.pages["env"]
    env.profile_combo.setCurrentText("local_dyna")
    assert env.set_project_profile()
    assert app.run_service.profile_for(project.recipe_path).profile_id == "local_dyna"


# ---------------------------------------------------------------- 6. 굽힘 저장 안 된 편집 보존

def test_bend_unsaved_jig_edits_survive_reload_triggers(make_window, project):
    """지그 폼은 다시 읽기 때 저장한다(위치 조건은 바로 저장하고 폼 편집은 그대로 둔다). 하중 편집도 다시 읽기 때 저장,
    잘못된 값이면 저장하지 않고 화면 값을 그대로 둔 채 경고."""
    from ap_pkg_matfit.ui.pages.recipe_steps import REDO

    app = project.app()
    win = make_window(app)
    mp = win.pages["model"]
    ps = app.project_service
    bend = mp.bend
    assert bend.new_method() == "bend_std"
    svc = app.recipe_links.service("bend")
    spin = bend.method_editor.spins["bending.3point@1"]["support_span_mm"]
    spin.setValue(9.0)
    assert mp.unsaved and bend.steps.states[0] == REDO and "미저장" in bend.steps.text()
    # 위치 조건 변경 = 바로 저장(조건만), 지그 폼 편집은 화면에 그대로(아직 미저장)
    bend.conditions.table.cellWidget(0, 3).setValue(0.5)
    assert svc.method("bend_std").conditions[0].span_offset_mm == 0.5
    assert svc.method("bend_std").jig_overrides == () and spin.value() == 9.0 and mp.unsaved
    # 3단계 데이터 등록 등으로 다시 읽기 → 지그 폼·하중 편집을 먼저 저장
    bend.loads.set_cell("bend_a_rear", "velocity", "55")
    win.pages["data"].project_changed.emit()
    assert dict(svc.method("bend_std").jig_overrides) == {"support_span_mm": 9.0}
    assert svc.method("bend_std").conditions[0].span_offset_mm == 0.5           # 조건 변경도 남는다
    assert dict(ps.load().case("bend_a_rear").load)["velocity"] == 55.0
    assert spin.value() == 9.0 and not mp.unsaved
    # 잘못된 값이면 저장하지 않고 화면 값을 그대로 두고 경고
    bend.loads.set_cell("bend_a_rear", "velocity", "abc")
    mp.reload_project()
    assert "저장하지 못해" in bend.message.text()
    r = next(i for i, c in enumerate(bend.loads.cases) if c.case_id == "bend_a_rear")
    assert bend.loads.table.item(r, bend.loads.col["velocity"]).text() == "abc" and mp.unsaved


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


# ---------------------------------------------------------------- 6. 편집 중 조건 삭제 → 미리보기

def test_bend_unsaved_jig_edits_survive_condition_delete_then_preview(make_window, project, pump):
    app = project.app()
    ps = app.project_service
    win = make_window(app)
    mp = win.pages["model"]
    bend = mp.bend
    assert bend.new_method() == "bend_std"
    svc = app.recipe_links.service("bend")
    cond = bend.conditions
    cond.table.selectRow(0)
    assert cond.add_condition() == "front_2"
    spin = bend.method_editor.spins["bending.3point@1"]["support_span_mm"]
    spin.setValue(9.0)
    bend.loads.set_cell("bend_a_front", "velocity", "44")
    cond.confirm = lambda *_a: True
    cond.table.setCurrentCell(cond.row_of("front_2"), 0)
    assert cond.delete_selected()                        # 2단계에서 조건 삭제(바로 저장)
    assert [c.key for c in svc.method("bend_std").conditions] == ["front"]
    assert "저장하지 못해" not in bend.message.text(), bend.message.text()
    assert mp.unsaved and spin.value() == 9.0            # 폼·하중 편집은 화면에 그대로
    spin.setValue(9.5)
    assert bend.apply_and_generate(), bend.message.text()  # [미리보기]가 폼·하중을 먼저 저장
    assert dict(svc.method("bend_std").jig_overrides)["support_span_mm"] == 9.5
    assert dict(ps.load().case("bend_a_front").load)["velocity"] == 44.0 and not mp.unsaved
    assert pump(lambda: not bend.task_busy(), 60)


def test_bend_unsaved_jig_edits_survive_case_delete_in_data_step(make_window, project, pump):
    app = project.app()
    ps = app.project_service
    win = make_window(app)
    mp, data = win.pages["model"], win.pages["data"]
    assert mp.bend.new_method() == "bend_std"
    mp.bend.method_editor.spins["bending.3point@1"]["support_span_mm"].setValue(9.0)
    ps.delete_case("bend_a_rear")                        # 3단계 [삭제]: 서비스에서 지운 뒤 project_changed
    data.project_changed.emit()
    assert "저장하지 못해" not in mp.bend.message.text(), mp.bend.message.text()
    assert dict(app.recipe_links.service("bend").method("bend_std").jig_overrides)["support_span_mm"] == 9.0
    assert "bend_a_rear" not in [c.case_id for c in mp.bend.loads.cases]
    assert mp.bend.apply_and_generate(), mp.bend.message.text()
    assert pump(lambda: not mp.bend.task_busy(), 60)


def test_jig_editor_not_found_keeps_values_and_reloads_case_list(qapp, project):
    from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
    from ap_pkg_matfit.ui.pages.model_editors import JigEditor

    app = project.app()
    ps = app.project_service
    ed = JigEditor()
    ed.load(ps.load().cases)
    ed.spins["bending.3point@1"]["support_span_mm"].setValue(9.0)
    ed.loads.set_cell("bend_a_front", "velocity", "44")
    real = ps.set_jig_overrides
    calls = []

    def flaky(ids, ov):                                  # 저장 직전에 케이스가 사라진 경우(경쟁)
        calls.append(list(ids))
        if len(calls) == 1:
            ps.delete_case("bend_a_rear")
            raise MatfitError(ErrorCode.NOT_FOUND, "알 수 없는 케이스: ['bend_a_rear']")
        return real(ids, ov)

    ps.set_jig_overrides = flaky
    try:
        with pytest.raises(MatfitError):
            ed.apply(ps)
        assert [c.case_id for c in ed.cases] == [c.case_id for c in ps.load().cases]   # 목록만 다시 읽음
        assert ed.spins["bending.3point@1"]["support_span_mm"].value() == 9.0                     # 화면 값은 그대로
        r = next(i for i, c in enumerate(ed.loads.cases) if c.case_id == "bend_a_front")
        assert ed.load_table.item(r, 2).text() == "44"
        ed.apply(ps)                                     # 다음 저장은 된다
    finally:
        ps.set_jig_overrides = real
        ed.close()
    front = ps.load().case("bend_a_front")
    assert dict(front.jig_overrides)["support_span_mm"] == 9.0 and dict(front.load)["velocity"] == 44.0


# ---------------------------------------------------------------- 7. 굽힘 하중만 고치면 재확정 안내 없음

def test_bend_load_edit_does_not_show_reconfirm_banner(make_window, tmp_path):
    """하중(속도)만 고치면 조합은 확정 그대로(재확정 안내 없음), 지그 치수를 고쳐 저장하면 재확정 필요."""
    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO
    from tests.fixtures.combo_project import make_combo_project

    app = make_combo_project(tmp_path, rig=False).app()
    links = app.recipe_links
    assert all(r.error is None for r in links.confirm_combos("bend", "bend_std", ["pkg_a", "pkg_b"]))
    win = make_window(app)
    mp = win.pages["model"]
    mp.reload_project()
    bend = mp.bend
    assert bend.notice.isHidden() and bend.steps.states[2] == DONE
    bend.loads.set_cell("bend_a_front", "velocity", "55")      # 하중만 고침
    assert mp.unsaved and bend.notice.isHidden() and bend.steps.states[2] == DONE
    assert bend.flush("시험")
    assert {s.state for s in links.combo_table("bend")} == {"확정"} and bend.notice.isHidden()
    bend.method_editor.spins["bending.3point@1"]["support_span_mm"].setValue(9.0)      # 지그 치수는 재확정 대상
    mp.reload_project()
    assert {s.state for s in links.combo_table("bend")} == {"재확정 필요"}
    assert not bend.notice.isHidden() and bend.steps.states[2] == REDO


# ---------------------------------------------------------------- 10. project: Lock 파일 참조도 같은 키 검사

def test_project_lock_reference_keys_match_compiler(make_window, project):
    import hashlib
    import shutil

    from ap_pkg_matfit.ui.pages.stage_page import C_KEYS
    from tests.fixtures.make_project import submit_and_run

    app = project.app()
    rid = submit_and_run(app, project.recipe_path)
    src = project.root / "runs" / rid / "results" / "stage1" / "locked_material.json"
    (project.root / "locks").mkdir()
    shutil.copyfile(src, project.root / "locks" / "static.json")
    sha = hashlib.sha256((project.root / "locks" / "static.json").read_bytes()).hexdigest()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    page.model.rows[1].lock_from = f"project:locks/static.json#sha256={sha}"
    page.rebuild_table()
    assert page.locked_keys(1) == ("die.static_e", "emc.static_e")      # 파일의 keys
    page.table.item(1, C_KEYS).setText("emc.dynamic_e, emc.static_e")
    assert "Lock" in page.key_problems().get(1, {}).get("emc.static_e", "")
    page.save_path.setText("recipes/project_lock.yaml")
    assert not page.save_and_validate()
    issues = app.run_service.validate_recipe("recipes/project_lock.yaml", None)
    assert any(i.code == "KEY_OVERLAP" and "emc.static_e" in i.path for i in issues), issues
    page.table.item(1, C_KEYS).setText("emc.dynamic_e")
    assert 1 not in page.key_problems()
    page.save_and_validate()
    issues = app.run_service.validate_recipe("recipes/project_lock.yaml", None)
    assert not any(i.code == "KEY_OVERLAP" for i in issues), issues
    assert "고정 값" in page.lock_tooltip(1, page.model.rows[1].lock_from)



def test_lock_order_marks_row_red_like_compiler(make_window, project):
    """4단계: 행을 옮겨 Lock 참조가 앞 Stage가 아니게 되면 그 행을 바로 빨갛게 + 사유. 판정은 컴파일러와 같다
    (`stages[i].lock_from` '선행 단계의 outputs.lock이 아니다')."""
    from PySide6.QtCore import Qt

    from ap_pkg_matfit.ui.pages.stage_page import BAD_FG, BAD_ROW_BG, C_FROM, C_ID

    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    ref = page.model.rows[1].lock_from
    assert ref and page.lock_problems() == {}
    page.table.selectRow(1)
    page.move_stage(-1)                                              # Lock을 받는 Stage를 위로
    assert page.model.rows[0].lock_from == ref
    bad = page.lock_problems()
    assert list(bad) == [0] and ref in bad[0] and "뒤(행 2)" in bad[0]
    assert page.table.item(0, C_ID).background().color() == BAD_ROW_BG and page.table.item(0, C_ID).toolTip() == bad[0]
    combo = page.table.cellWidget(0, C_FROM)
    assert combo.currentData() == ref and combo.toolTip() == bad[0] and BAD_FG in combo.styleSheet()
    assert page.table.item(1, C_ID).background().style() == Qt.NoBrush
    assert "뒤(행 2)" in page.message.text()
    page.save_path.setText("recipes/lock_order.yaml")
    assert not page.save_and_validate()
    issues = app.run_service.validate_recipe("recipes/lock_order.yaml", None)
    compiler = {int(i.path.partition("[")[2].partition("]")[0]) for i in issues
                if i.severity == "error" and i.path.endswith("].lock_from") and "선행 단계" in i.message}
    assert compiler == set(bad), issues
    page.table.selectRow(0)
    page.move_stage(1)                                               # 순서를 되돌리면 바로 풀린다
    assert page.lock_problems() == {}
    assert page.table.item(1, C_ID).background().style() == Qt.NoBrush
    assert page.table.cellWidget(1, C_FROM).styleSheet() == ""
    assert page.save_and_validate()


# ---------------------------------------------------------------- 3. CHIT 하중 표: 종료 시간 직접 입력·질량 경고

def test_chit_load_table_manual_end_time_and_mass_warning(qapp, tmp_path):
    from ap_pkg_matfit.ui import chit_model as cm
    from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel

    app = make_chit_project(tmp_path).app()
    ps = app.project_service
    panel = ChitPanel(app)
    panel.show()
    loads = panel.loads

    def row(cid):
        return next(i for i, c in enumerate(loads.cases) if c.case_id == cid)

    try:
        panel.reload_loads()
        auto = dict(ps.load().case("chit_25").load)["end_time"]
        loads.set_cell("chit_25", "end_time", "0.0005")
        assert panel.load_save_btn.isEnabled()
        assert panel.save_loads(), panel.load_message.text()
        c = ps.load().case("chit_25")
        assert c.end_time_manual and dict(c.load)["end_time"] == 5.0e-4
        assert loads.table.item(row("chit_25"), 4).toolTip() == loads.END_TIP_MANUAL
        loads.set_cell("chit_25", "velocity", "2600")              # 속도를 바꿔도 직접 정한 종료 시간은 그대로
        assert panel.save_loads()
        assert dict(ps.load().case("chit_25").load)["end_time"] == 5.0e-4
        loads.set_cell("chit_25", "end_time", "")                  # 비우면 자동으로 다시 계산
        assert panel.save_loads()
        c = ps.load().case("chit_25")
        assert not c.end_time_manual and dict(c.load)["end_time"] not in (5.0e-4, auto)
        # 팁 계산 질량과 10 % 넘게 다르면 질량 칸·메시지에 경고
        tip = cm.recipe_tip_mass_g(app.rig_recipes.confirmed(c.test_recipe_id, c.test_recipe_hash).chit)
        assert tip and tip > 0
        loads.set_cell("chit_25", "mass", f"{tip * 2:.6g}")                 # 질량 칸 = g
        assert panel.save_loads()
        assert "chit_25(+100%)" in panel.load_message.text(), panel.load_message.text()
        assert "팁 계산 질량" in loads.table.item(row("chit_25"), 3).toolTip()
        loads.set_cell("chit_25", "mass", f"{tip * 1.05:.6g}")
        assert panel.save_loads()
        assert "chit_25(" not in panel.load_message.text()
        assert "팁 계산 질량" not in loads.table.item(row("chit_25"), 3).toolTip()
    finally:
        panel.wait()
        panel.close()


# ---------------------------------------------------------------- 이슈 76: 4번 계획 PKG = 시험 레시피 확정 PKG

def _imported_chit_app(tmp_path):
    from ap_pkg_matfit.domain.package_import import PartLink
    from tests.fixtures.package_models import synthetic_package_bytes

    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    pkg = app.packages.import_package(synthetic_package_bytes("a"), "pkg_imp_a", name="synthetic_a.k")
    app.packages.set_links("pkg_imp_a", [PartLink(p.pid, "link", {31: "die", 32: "emc"}[p.pid])
                                         if p.pid in (31, 32) else PartLink(p.pid, "keep", "")
                                         for p in pkg.imported.parts])
    svc = app.rig_recipes
    svc.save_draft(svc.new_draft("imp_rear", "chit_standin", "pkg_imp_a", "compression", "rear"))
    return fx, app, svc.confirm("imp_rear")


def _recipe_issue_rows(page) -> list[str]:
    t = page.issue_table
    return [t.item(r, 1).text() for r in range(t.rowCount()) if t.item(r, 0).text().endswith(".test_recipe")]


def test_stage_plan_package_follows_linked_recipe_issue76(make_window, tmp_path):
    """가져온 PKG로 확정·연결한 CHIT 케이스의 계획을 4번에서 불러오면 계획 PKG가 그 PKG로 맞춰져 저장되고
    형상 불일치 오류가 없다(템플릿 PKG pkg_pop 그대로 남아 막히던 문제)."""
    fx, app, r = _imported_chit_app(tmp_path)
    app.project_service.link_rig_recipe(["chit_25", "chit_32"], r.recipe_id, r.recipe_hash)
    path = fx.root / fx.recipe_path
    assert "package: pkg_pop" in path.read_text(encoding="utf-8")
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(fx.recipe_path)
    assert "package: pkg_imp_a" in path.read_text(encoding="utf-8")
    assert page.recipe_package() == "pkg_imp_a" and not page._dirty                # noqa: SLF001
    assert "pkg_imp_a로 맞췄습니다(이전 pkg_pop)" in page.message.text()
    assert _recipe_issue_rows(page) == []
    # 다시 불러와도 그대로(이미 맞음: 저장하지 않는다)
    page.picker.choose(fx.recipe_path)
    assert "맞췄습니다" not in page.message.text() and _recipe_issue_rows(page) == []


def test_stage_plan_package_conflict_warns_without_change(make_window, tmp_path):
    """Stage 케이스가 서로 다른 PKG로 확정한 레시피에 연결되면 PKG를 바꾸지 않고 경고, 컴파일은 ID 차이 글로 막는다."""
    fx, app, r = _imported_chit_app(tmp_path)
    svc = app.rig_recipes
    svc.save_draft(svc.new_draft("pop_rear", "chit_standin", "pkg_pop", "compression", "rear"))
    rp = svc.confirm("pop_rear")
    app.project_service.link_rig_recipe(["chit_25"], r.recipe_id, r.recipe_hash)
    app.project_service.link_rig_recipe(["chit_32"], rp.recipe_id, rp.recipe_hash)
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(fx.recipe_path)
    assert page.recipe_package() == "pkg_pop"
    assert "package: pkg_pop" in (fx.root / fx.recipe_path).read_text(encoding="utf-8")
    assert "⚠ Stage 케이스의 시험 레시피 PKG가 서로 다릅니다" in page.message.text()
    rows = _recipe_issue_rows(page)
    assert len(rows) == 1 and "pkg_imp_a로 확정" in rows[0]

"""테이프 정적 시험의 화면 흐름에서 빠지기 쉬운 자리: 하중을 맞추지 못한 데이터 등록, 파일이 바뀐 뒤의 하중 표, PKG 시험과 섞은 계획,
케이스 이름, 복사할 때 함께 저장한 칸, 고친 뒤에 남는 오류 글. 치수·재료 값은 예시 값이고 솔버는 Mock이다."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.ui.pages.stage_page import C_TEST
from tests.fixtures.chit_project import make_chit_project
from tests.fixtures.tape_static import make_tape_project, measured, write_tape_recipe


def _go(win, key: str):  # noqa: ANN001, ANN202
    page = win.pages[key]
    win.tabs.setCurrentWidget(page)
    return page


def _tape(win):  # noqa: ANN001, ANN202
    mp = _go(win, "model")
    mp.sub_tabs.setCurrentIndex(mp.tab_index["tape"])
    return mp.test_panels["tape"]


def _baseline(app, **values: float | None) -> None:  # noqa: ANN001
    """재료 값을 저장한다(None = 비움). 키의 점은 밑줄 둘로 쓴다: arm__static_e."""
    ps = app.project_service
    m = ps.load()
    new = m.baseline.as_dict()
    for key, v in values.items():
        name = key.replace("__", ".")
        new.pop(name, None)
        if v is not None:
            new[name] = v
    ps.save(replace(m, baseline=ParameterSet.of(new)))


def _csv(path: Path, kind: str, end_mm: float) -> Path:
    x, y = measured(kind, end_mm)
    path.write_text("displacement (mm),force (N)\n" + "\n".join(f"{a:.6g},{b:.6g}" for a, b in zip(x, y)), encoding="utf-8")
    return path


def _import(win, case_id: str, src: Path):  # noqa: ANN001, ANN202
    data = _go(win, "data")
    data.select_case(case_id)
    data.path_edit.setText(str(src))
    data.path_edit.editingFinished.emit()
    data.import_btn.click()
    return data


# ---------------------------------------------------------------- 데이터 등록
def test_import_without_arm_values_registers_and_says_why_the_load_stayed(make_window, tmp_path, qapp):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    _baseline(app, arm__static_e=None, arm__nu=None, arm__rho=None)
    win = make_window(app)
    changed: list[int] = []
    win.pages["data"].project_changed.connect(lambda: changed.append(1))
    before = dict(app.project_service.load().case("dcb_1").load)

    data = _import(win, "dcb_1", _csv(tmp_path / "dcb.csv", "dcb", 10.0))

    case = app.project_service.load().case("dcb_1")
    assert case.dataset_id and dict(case.load) == before
    text = data.message.text()
    assert text.startswith("등록 완료: dcb_1") and "INVALID_INPUT" not in text and "입력 오류" not in text
    assert "예전 값 그대로" in text and "탄성계수·푸아송비·밀도" in text and "해석 종료 시간" not in text
    assert data.message.property("tone") == "warning"
    assert data.view_badge.text().startswith("등록됨") and not data.import_btn.isEnabled()
    assert data.case_table.item(0, 3).text() == case.dataset_id[:16]
    assert changed == [1]

    # 2번에서 값을 넣고 돌아오면 이유는 사라진다
    _go(win, "model")
    _baseline(app, arm__static_e=7.0e4, arm__nu=0.33, arm__rho=2.7e-9)
    _go(win, "data")
    qapp.processEvents()
    assert "예전 값 그대로" not in data.message.text() and data.message.text().startswith("등록 완료")


# ---------------------------------------------------------------- 하중 표와 파일
def _tape_plan(tmp_path):  # noqa: ANN001, ANN202
    fx, app = make_tape_project(tmp_path)
    return app, "tape", write_tape_recipe(fx.root), ("dcb_1", "enf_1")


def _chit_plan(tmp_path):  # noqa: ANN001, ANN202
    app = make_chit_project(tmp_path).app()
    return app, "impact", "recipes/chit_impact.yaml", ("chit_25", "chit_32")


def _bend_plan(tmp_path):  # noqa: ANN001, ANN202
    from tests.fixtures.make_project import make_project
    fx = make_project(tmp_path / "bend", budgets=(4, 4), validation=False)
    return fx.app(), "bending", fx.recipe_path, ("bend_a_front", "bend_a_rear")


@pytest.mark.parametrize("plan", [_tape_plan, _bend_plan, _chit_plan])
def test_load_table_follows_the_end_time_recalculated_by_the_plan(make_window, tmp_path, plan):
    app, tab, recipe, (one, two) = plan(tmp_path)
    ps = app.project_service
    for cid in (one, two):                                  # 예전에 계산한 종료 시간이 남아 있는 케이스
        case = ps.load().case(cid)
        ps.update_case(replace(case, load=tuple(sorted({**dict(case.load), "end_time": 0.5}.items()))))
    win = make_window(app)
    panel = win.pages["model"].test_panels[tab]
    table, col = panel.loads.table, panel.loads.col["end_time"]
    row = {c.case_id: r for r, c in enumerate(panel.loads.cases)}
    old = table.item(row[one], col).text()

    st = _go(win, "stage")
    st.picker.choose(recipe)
    st.save_btn.click()

    new = dict(ps.load().case(one).load)["end_time"]
    assert new != 0.5
    assert table.item(row[one], col).text() != old
    shown = table.item(row[one], col).text()
    panel.loads.load(ps.load().cases)                       # 파일을 새로 읽은 글과 같다
    assert table.item(row[one], col).text() == shown


def test_load_cell_being_edited_survives_the_refresh(make_window, tmp_path):
    app, tab, recipe, (one, two) = _tape_plan(tmp_path)
    ps = app.project_service
    for cid in (one, two):
        case = ps.load().case(cid)
        ps.update_case(replace(case, load=tuple(sorted({**dict(case.load), "end_time": 0.5}.items()))))
    win = make_window(app)
    panel = win.pages["model"].test_panels[tab]
    panel.loads.set_cell(two, "end_time", "0.77")
    st = _go(win, "stage")
    st.picker.choose(recipe)
    st.save_btn.click()
    r = next(i for i, c in enumerate(panel.loads.cases) if c.case_id == two)
    assert panel.loads.table.item(r, panel.loads.col["end_time"]).text() == "0.77"
    assert panel.load_save_btn.isEnabled() and [c.case_id for c in panel.loads.changed_cases()] == [two]


# ---------------------------------------------------------------- PKG 시험과 테이프 시험을 섞은 계획
def _add_stage(st, test: str) -> int:  # noqa: ANN001
    st.add_btn.click()
    row = st.table.rowCount() - 1
    combo = st.table.cellWidget(row, C_TEST)
    combo.setCurrentIndex(combo.findData(test))
    return row


def _mixed_project(tmp_path):  # noqa: ANN001, ANN202
    """PKG 굽힘 케이스 하나와 확정한 테이프 케이스 둘."""
    fx, app = make_tape_project(tmp_path)
    app.project_service.add_case(CaseSpec("bend_1", "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                                          (("end_time", 0.015), ("velocity", 100.0))), join_stages=False)
    return fx, app


@pytest.mark.parametrize("first,second", [("bending.3point@1", "tape.static@1"), ("tape.static@1", "bending.3point@1")])
def test_plan_mixing_tape_and_package_stages_says_to_split_it(make_window, tmp_path, first, second):
    _fx, app = _mixed_project(tmp_path)
    st = _go(make_window(app), "stage")
    keys = {"bending.3point@1": ("emc.static_e",), "tape.static@1": ("tape.coh_t0",)}
    for test in (first, second):
        row = _add_stage(st, test)
        dlg = st.picker_dialog(row)
        offered = " ".join(dlg.key_list.item(i).text() for i in range(dlg.key_list.count()))
        assert keys[test][0] in offered                                # 그 단계 대상의 변수가 나온다
        dlg.reject()
        st.apply_pick(row, st.model.rows[row].cases, keys[test])
    assert "함께 넣을 수 없습니다" in st.message.text() and "계획 파일을 따로" in st.message.text()
    assert "저장하면 반영" not in st.message.text()
    assert not st.keys_warn.isVisible()
    st.save_btn.click()
    texts = [st.issue_table.item(r, 1).text() for r in range(st.issue_table.rowCount())]
    assert len(texts) == 1 and "PKG 시험과 테이프 시험은 한 계획에" in texts[0]
    # 한쪽을 지우면 남은 단계만으로 다시 쓸 수 있는 계획이 된다
    st.table.selectRow(0)
    st.remove_btn.click()
    st.save_btn.click()
    assert st.recipe_package() == ("dcb" if second.startswith("tape") else "pkg_a")
    assert "함께 넣을 수 없습니다" not in st.message.text() + st.result_label.text()


def test_plan_package_reports_the_mix_before_comparing_targets(tmp_path):
    _fx, app = _mixed_project(tmp_path)
    pick = app.recipe_links.plan_package(("bend_1", "dcb_1"))
    assert pick.package_id is None and pick.conflict and "계획 파일을 따로" in pick.message
    assert not app.recipe_links.plan_package(("dcb_1", "enf_1")).conflict


# ---------------------------------------------------------------- 새 케이스의 이름
def test_new_case_is_named_after_the_chosen_coupon(make_window, tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    tp = _tape(make_window(app))
    tp.show_tab("loads")
    loads, ps = tp.loads, app.project_service

    def add(row_of: str, coupon: str) -> str:
        loads.select_case(row_of)
        loads.new_pkg.setCurrentIndex(loads.new_pkg.findData(coupon))
        known = {c.case_id for c in ps.load().cases}
        loads.add_btn.click()
        (new,) = {c.case_id for c in ps.load().cases} - known
        return new

    enf = add("dcb_1", "enf")                          # DCB 행을 고른 채 ENF 시편으로 추가
    assert enf == "tape_std_enf" and ps.load().case(enf).test_recipe_id == "tape_std--enf"
    assert add("dcb_1", "enf") == "tape_std_enf_l2"
    assert add("dcb_1", "dcb") == "dcb_1_l2"              # 같은 시편이면 고른 행의 이름을 잇는다


# ---------------------------------------------------------------- 복사가 먼저 저장한 칸
def test_copy_says_that_the_edited_original_was_saved(make_window, tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    tp = _tape(make_window(app))
    tp.copy_btn.click()
    assert "tape_std_2" in tp.message.text() and "먼저 저장" not in tp.message.text()        # 고친 칸이 없을 때
    tp.select_method("tape_std")
    tp.method_editor.fields["enf.span_mm"].setValue(96.0)
    tp.copy_btn.click()
    assert app.recipe_links.service("tape").method("tape_std").jig.enf.span_mm == 96.0
    assert "tape_std_3" in tp.message.text() and "저장 안 된 편집을 먼저 저장했습니다(시험 레시피 tape_std" in tp.message.text()


def test_bending_copy_says_that_the_edited_original_was_saved(make_window, tmp_path):
    from tests.fixtures.make_project import make_project
    app = make_project(tmp_path / "bend", budgets=(4, 4), validation=False).app()
    mp = _go(make_window(app), "model")
    mp.sub_tabs.setCurrentIndex(mp.tab_index["bending"])
    panel = mp.test_panels["bending"]
    if panel.method() is None:
        panel.new_btn.click()
    old = panel.method_id
    spin = panel.method_editor.spins["bending.3point@1"]["support_radius_mm"]
    spin.setValue(spin.value() + 0.5)
    panel.copy_btn.click()
    assert panel.method_id != old and f"저장 안 된 편집을 먼저 저장했습니다(시험 레시피 {old}" in panel.message.text()


# ---------------------------------------------------------------- 고친 뒤에 남는 오류 글
def test_failed_preview_goes_away_once_the_jig_is_changed(make_window, tmp_path, pump):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    tp = _tape(make_window(app))
    span = tp.method_editor.fields["enf.span_mm"]
    good = span.value()
    span.setValue(200.0)
    tp.generate_btn.click()
    assert pump(lambda: not tp.task_busy(), 60)
    assert "받침이 시편 밖에" in tp.message.text() and tp.issue_list.count()

    span.setValue(good)
    assert "받침이 시편 밖에" not in tp.message.text() and not tp.issue_list.count()
    assert "[미리보기]" in tp.message.text() and tp.message.property("tone") != "danger"
    tp.confirm_btn.click()
    assert pump(lambda: not tp.task_busy(), 60)
    assert tp.state_badge.text().startswith("확정됨"), tp.message.text()


def test_load_error_goes_away_once_the_cell_is_fixed(make_window, tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    tp = _tape(make_window(app))
    tp.show_tab("loads")
    cell = tp.loads.table.item(0, tp.loads.col["dt2ms"])
    good = cell.text()
    cell.setText("abc")
    tp.save_loads()
    assert "케이스 dcb_1의 Time step [s]: 숫자여야 합니다" in tp.load_message.text()     # 어느 케이스의 어느 칸인지
    tp.loads.table.item(0, tp.loads.col["dt2ms"]).setText(good)
    assert "숫자여야" not in tp.load_message.text()


def test_material_error_goes_away_once_the_value_is_fixed(make_window, tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    mp = _go(make_window(app), "model")
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mp.show_side("tape")
    table = mp.material_table
    table.set_value("arm", "static_e", "abc")
    mp.pkg_save_btn.click()
    assert "숫자가 아닙니다(abc)" in mp.pkg_message.text()
    table.set_value("arm", "static_e", "70000")
    assert "숫자가 아닙니다" not in mp.pkg_message.text()


def test_blocked_run_message_goes_away_once_the_plan_is_saved_clean(make_window, tmp_path):
    fx, app = make_tape_project(tmp_path)
    rel = write_tape_recipe(fx.root)
    e = app.project_service.load().baseline.as_dict()["arm.static_e"]
    _baseline(app, arm__static_e=None)
    st = _go(make_window(app), "stage")
    st.picker.choose(rel)
    st.run_btn.click()
    assert "실행하지 않았습니다" in st.message.text()
    _baseline(app, arm__static_e=e)
    st.save_btn.click()
    assert st.verdict.text() == "검사 통과" and "실행하지 않았습니다" not in st.message.text()


# ---------------------------------------------------------------- 변수 이름
def test_variable_window_shows_the_names_used_by_the_estimate_window(make_window, tmp_path):
    from ap_pkg_matfit.application.tape_fit import LABELS
    _fx, app = _mixed_project(tmp_path)
    st = _go(make_window(app), "stage")

    def rows(test: str) -> dict[str, str]:
        dlg = st.picker_dialog(_add_stage(st, test))
        texts = [dlg.key_list.item(i).text() for i in range(dlg.key_list.count())]
        dlg.reject()
        return {next(w for w in t.split() if "." in w): t for t in texts}

    bend, tape = rows("bending.3point@1"), rows("tape.static@1")
    assert "tape.coh_t0 · 수직 강도  [MPa]" in tape["tape.coh_t0"]
    for key, name in LABELS.items():
        assert f"tape.{key} · {name}" in tape[f"tape.{key}"]
    assert " · " not in bend["emc.static_e"].partition("[")[0]           # PKG 변수의 글은 그대로

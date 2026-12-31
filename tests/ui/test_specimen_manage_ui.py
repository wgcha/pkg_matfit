"""단계 41: 2. 모델 › 시편 설계의 [새로 만들기]·[복사]·[ID 변경]·[삭제]와 케이스 이름이 PKG 이름을 따라가는 것. PKG를 보고, 테이프·압축
시편이 같은 동작인지는 test_specimen_kinds_tour·test_coupon_tab·test_compression_tab이 본다. 치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
from ap_pkg_matfit.ui.pages.case_loads import C_CASE, C_COND, C_PKG
from ap_pkg_matfit.ui.pages.stage_page import C_EVALS
from tests.fixtures.combo_project import RECIPE_PATH, confirm_bend_method, make_combo_project
from tests.fixtures.package_models import synthetic_package_bytes
from tests.fixtures.specimen_dialogs import cancel_manage, confirm_manage

FRONT, REAR = "front_pkg_a", "rear_pkg_a"
NEW = "pkg_sample"


@pytest.fixture
def app(tmp_path):
    """확정한 굽힘 시험 레시피와 이름이 `조건_PKG`인 케이스 둘(pkg_a), 케이스 없는 pkg_b."""
    app = make_combo_project(tmp_path).app()
    confirm_bend_method(app, packages=("pkg_a", "pkg_b"))
    for old, new in (("bend_a_front", FRONT), ("bend_a_rear", REAR)):
        app.specimens.rename_case(old, new)
    return app


def _ids(app) -> list[str]:
    return [p.package_id for p in app.project_service.load().packages]


def _cases(app) -> list[str]:
    return [c.case_id for c in app.project_service.load().cases]


def _shown(loads) -> list[str]:
    return [loads.table.item(r, C_CASE).text() for r in range(loads.table.rowCount())]


def _plan_package(stage) -> str:
    return stage.model.recipe["project_inputs"]["package"]


def _pick(loads, case_id: str, col: int, value: str) -> None:
    """목록에서 고른 것처럼 칸 콤보를 바꾼다."""
    w = loads.table.cellWidget(_shown(loads).index(case_id), col)
    assert w.findData(value) >= 0, [w.itemData(i) for i in range(w.count())]
    w.setCurrentIndex(w.findData(value))


def _type_name(loads, case_id: str, text: str, pump) -> None:
    """[케이스] 칸을 두 번 눌러 고친 것처럼."""
    told = []
    loads.notice.connect(lambda *_a: told.append(1))
    loads.table.item(_shown(loads).index(case_id), C_CASE).setText(text)
    pump(lambda: bool(told))                                                     # 저장은 편집이 끝난 뒤에 한다


# ------------------------------------------------------------------------------ ID 변경
def test_rename_carries_cases_plan_and_every_screen(make_window, app):
    """PKG ID를 바꾸면 케이스 이름, 하중 표, 3번 탭 목록, 4번 탭의 계획과 저장 안 한 편집, 가상검증 설계안이 새 이름이 된다."""
    app.verify.save_study(VerifyStudy((VerifyVariant("v1", "안 1", "pkg_a"),), (FRONT,)))
    win = make_window(app)
    mp, stage, data = win.pages["model"], win.pages["stage"], win.pages["data"]
    stage.picker.set_path(str(app.project_root / RECIPE_PATH))
    stage.load_recipe()
    win.tabs.setCurrentWidget(stage)
    stage.mode_tabs.setCurrentIndex(1)
    assert stage.verify.study() is not None and stage.verify.wait_preview()
    stage.table.cellWidget(0, C_EVALS).setValue(9)                              # 저장 안 한 편집
    confirm_manage(mp, new_id=NEW)
    mp.pkg_rename_btn.click()
    assert _ids(app) == [NEW, "pkg_b"] and _cases(app) == [f"front_{NEW}", f"rear_{NEW}"]
    assert mp.pkg_message.text() == f"pkg_a의 ID를 {NEW}(으)로 바꿨습니다. 케이스 이름 2개도 함께 바꿨습니다."
    assert mp.pkg_combo.currentData() == NEW and not mp.unsaved_package()
    assert _shown(mp.bend.loads) == _cases(app)
    assert {s.state for s in app.recipe_links.combo_table() if s.package_id == NEW} == {"확정"}
    t = data.case_table
    assert [t.item(r, 0).text() for r in range(t.rowCount())] == _cases(app)
    assert stage.unsaved_edits() and stage.table.cellWidget(0, C_EVALS).value() == 9
    stage.sync_from_table()
    assert stage.model.rows[0].cases == tuple(_cases(app)) and _plan_package(stage) == NEW
    assert [v.package_id for v in stage.verify.study().variants] == [NEW] and stage.verify.study().case_ids == (f"front_{NEW}",)
    assert "pkg_a" not in (app.project_root / RECIPE_PATH).read_text(encoding="utf-8")


def test_the_window_says_what_changes_and_refuses_bad_ids(make_window, app):
    mp = make_window(app).pages["model"]
    seen = cancel_manage(mp)
    mp.pkg_rename_btn.click()
    dlg = seen[0]
    assert dlg.id_edit.text() == "pkg_a" and not dlg.ok_btn.isEnabled()
    for bad, why in (("Pkg A", "형식 오류"), ("pkg_b", "이미 있는 PKG ID"), ("con", "쓸 수 없습니다")):
        dlg.id_edit.setText(bad)
        assert why in dlg.message.text() and not dlg.ok_btn.isEnabled() and not dlg.submit()
    dlg.id_edit.setText(NEW)
    assert f"{FRONT} → front_{NEW}" in dlg.names.text() and dlg.ok_btn.isEnabled() and not dlg.message.text()
    assert _ids(app) == ["pkg_a", "pkg_b"] and _cases(app) == [FRONT, REAR]          # 취소했으니 그대로


def test_unsaved_edits_are_settled_first(make_window, app):
    """고치던 치수는 저장·버림·취소를 묻고, 시험 탭에서 고치던 하중은 저장한 뒤 이름을 바꾼다."""
    mp = make_window(app).pages["model"]
    seen = cancel_manage(mp)
    mp.package_editor.length_spin.setValue(9.0)
    mp.confirm_switch = lambda _t: "cancel"
    assert mp.rename_open() is None and not mp.delete_open() and not seen and mp.unsaved_package()
    mp.confirm_switch = lambda _t: "save"
    loads = mp.bend.loads
    loads.table.item(0, loads.col["velocity"]).setText("7.5")
    confirm_manage(mp, new_id=NEW)
    assert mp.rename_open() == NEW
    m = app.project_service.load()
    assert m.package(NEW).length_mm == 9.0 and dict(m.case(f"front_{NEW}").load)["velocity"] == 7.5


# ------------------------------------------------------------------------------ 만들기·복사·삭제
def test_new_copy_and_delete(make_window, app):
    app.packages.import_package(synthetic_package_bytes("a"), "imp_a", name="a.k")
    win = make_window(app)
    mp, stage = win.pages["model"], win.pages["stage"]
    stage.picker.set_path(str(app.project_root / RECIPE_PATH))
    stage.load_recipe()
    mp.pkg_new_id.setText("fresh")
    mp.pkg_new_btn.click()
    assert _ids(app)[-1] == "fresh" and mp.pkg_combo.currentData() == "fresh" and mp.pkg_new_id.text() == ""
    # 가져온 PKG도 원본까지 복사된다
    assert mp.select_package("imp_a") and mp.kind_combo.currentData() == "imported"
    mp.pkg_copy_btn.click()
    assert _ids(app)[-1] == "imp_a_2" == mp.pkg_combo.currentData(), mp.pkg_message.text()
    assert app.packages.get("imp_a_2").imported == app.packages.get("imp_a").imported
    # 쓰지 않는 것은 바로, 케이스가 쓰는 것은 체크해야 지워진다
    confirm_manage(mp)
    mp.pkg_delete_btn.click()
    assert "imp_a_2" not in _ids(app) and mp.pkg_message.text() == "PKG imp_a_2을(를) 삭제했습니다."
    assert mp.pkg_combo.currentData() in _ids(app)
    mp.select_package("pkg_a")
    assert mp.pkg_combo.currentData() == "pkg_a" and mp.kind_combo.currentData() == "layered"
    seen = cancel_manage(mp)
    mp.pkg_delete_btn.click()
    dlg = seen[0]
    assert "케이스 2개도 함께 삭제" in dlg.cases_check.text() and FRONT in dlg.cases_note.text() and not dlg.ok_btn.isEnabled()
    assert "3점굽힘 bend_std" in dlg.notes.text() and "combo_bend.yaml" in dlg.notes.text() and not dlg.submit()
    assert "pkg_a" in _ids(app)
    confirm_manage(mp)
    mp.pkg_delete_btn.click()
    assert "pkg_a" not in _ids(app) and _cases(app) == [] and "케이스 2개도 함께 지웠습니다" in mp.pkg_message.text()
    assert mp.bend.method().applies_to == ("pkg_b",) and _shown(mp.bend.loads) == []
    # 4번 탭: 없어진 대상 대신 남은 PKG로 바꾸고 알린다
    assert _plan_package(stage) in _ids(app) and "pkg_a" in stage.message.text(), stage.message.text()


def test_every_package_can_be_deleted(make_window, app):
    mp = make_window(app).pages["model"]
    confirm_manage(mp)
    while _ids(app):
        left = len(_ids(app))
        assert mp.delete_open() and len(_ids(app)) == left - 1, mp.pkg_message.text()
    assert not mp.pkg_delete_btn.isEnabled() and not mp.pkg_rename_btn.isEnabled() and mp.pkg_new_btn.isEnabled()
    mp.pkg_new_id.setText(NEW)
    mp.pkg_new_btn.click()
    assert _ids(app) == [NEW]


# ------------------------------------------------------------------------------ 케이스 이름(하중 표)
def test_case_name_follows_the_package_and_condition_cells(make_window, app):
    mp = make_window(app).pages["model"]
    loads = mp.bend.loads
    loads.table.item(1, loads.col["velocity"]).setText("6.5")                    # 고치던 하중은 남는다
    _pick(loads, FRONT, C_PKG, "pkg_b")
    assert _shown(loads) == ["front_pkg_b", REAR] == _cases(app)
    assert f"케이스 이름도 {FRONT}에서 바꿨습니다" in mp.bend.load_message.text()
    assert loads.table.item(1, loads.col["velocity"]).text() == "6.5"
    _pick(loads, REAR, C_COND, "bend_std:front")
    assert _shown(loads) == ["front_pkg_b", FRONT] == _cases(app)
    _pick(loads, FRONT, C_PKG, "pkg_b")                                          # 이미 있는 이름이면 번호
    assert _shown(loads) == ["front_pkg_b", "front_pkg_b_l2"] == _cases(app)


def test_added_case_is_named_after_the_chosen_package(make_window, app):
    mp = make_window(app).pages["model"]
    loads = mp.bend.loads
    loads.select_case(FRONT)
    loads.new_cond.setCurrentIndex(loads.new_cond.findData("bend_std:front"))
    loads.new_pkg.setCurrentIndex(loads.new_pkg.findData("pkg_b"))
    assert loads.add_load_case() == "front_pkg_b"
    loads.select_case(FRONT)
    loads.new_pkg.setCurrentIndex(loads.new_pkg.findData("pkg_a"))
    assert loads.add_load_case() == f"{FRONT}_l2"                                # 같은 조건·PKG면 번호


def test_an_old_name_is_not_passed_on(make_window, app):
    """사용자 보고: PKG가 pkg_sample인데 케이스 이름이 계속 front_pkg_a. 전에 어긋난 채 남은 이름이 새 케이스로 번지지 않는다."""
    ps = app.project_service
    m = ps.load()
    ps.save(replace(m, specimens=tuple(replace(s, package_id="pkg_b") if s.specimen_id == "spec_a" else s for s in m.specimens)))
    loads = make_window(app).pages["model"].bend.loads
    loads.select_case(FRONT)
    loads.new_cond.setCurrentIndex(loads.new_cond.findData("bend_std:front"))
    loads.new_pkg.setCurrentIndex(loads.new_pkg.findData("pkg_b"))
    assert loads.add_load_case() == "front_pkg_b"


def test_case_name_can_be_typed(make_window, app, pump):
    mp = make_window(app).pages["model"]
    loads = mp.bend.loads
    loads.table.item(0, loads.col["velocity"]).setText("8.5")
    _type_name(loads, FRONT, "my_front", pump)
    assert _cases(app) == ["my_front", REAR] == _shown(loads)
    assert mp.bend.load_message.text() == f"케이스 이름을 바꿨습니다: {FRONT} → my_front."
    assert loads.table.item(0, loads.col["velocity"]).text() == "8.5"
    for bad in ("Bad Name", REAR, ""):
        _type_name(loads, "my_front", bad, pump)
        assert _cases(app) == ["my_front", REAR] == _shown(loads)
        assert "케이스 이름을 바꾸지 않았습니다" in mp.bend.load_message.text()

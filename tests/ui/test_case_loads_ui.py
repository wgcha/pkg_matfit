"""2. 모델 > 시험 탭 > 케이스별 하중: [하중 추가]·[하중 삭제]·Time step 열·일괄 편집, 3단계 목록 연동.

케이스(하중 조건) 추가·삭제는 이 탭에서 하고, 3. 시험 케이스·데이터는 그 목록에 데이터를 할당만 한다.
"""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.application.recipe_links import ASSIGN_LINKED, ASSIGN_REDO, ASSIGN_TODO
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.tests import DT2MS_KEY
from ap_pkg_matfit.ui.pages.case_loads import COL as PLAIN_COL
from ap_pkg_matfit.ui.pages.case_loads import COLUMNS as PLAIN_COLUMNS
from ap_pkg_matfit.ui.pages.case_loads import COMBO_COL as COL
from ap_pkg_matfit.ui.pages.case_loads import COMBO_COLUMNS as COLUMNS
from ap_pkg_matfit.ui.pages.test_data_page import CASES_EMPTY


def _ids(table) -> list[str]:  # noqa: ANN001 - CaseLoadTable
    return [c.case_id for c in table.cases]


def _data_ids(page) -> list[str]:  # noqa: ANN001 - TestDataPage
    t = page.case_table
    return [t.item(r, 0).text() for r in range(t.rowCount())]


def _select(table, *case_ids: str) -> None:  # noqa: ANN001
    table.table.clearSelection()
    from PySide6.QtCore import QItemSelectionModel

    sm = table.table.selectionModel()
    for cid in case_ids:
        r = _ids(table).index(cid)
        sm.select(table.table.model().index(r, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)


def test_data_tab_has_no_case_editing_and_points_to_model_tab(make_window):
    data = make_window().pages["data"]
    for name in ("add_btn", "copy_btn", "delete_btn", "new_id", "new_test"):
        assert not hasattr(data, name)
    assert "케이스별 하중" in CASES_EMPTY and "[하중 추가]" in CASES_EMPTY


def test_bend_add_load_case_copies_load_and_takes_condition(make_window, project):
    """굽힘(방법 화면) [하중 추가]: 조건(시험 레시피:조건)이 있어야 만든다. 고른 행의 하중을 복사하고(데이터·연결 비움)
    추가 줄의 조건·PKG를 쓴다(조건 사본·시편 = 그 PKG 시편)."""
    app = project.app()
    win = make_window(app)
    bend, data = win.pages["model"].bend, win.pages["data"]
    loads = bend.loads
    assert loads.edit_row.isVisibleTo(loads) and loads.add_btn.text() == "하중 추가" and loads.delete_btn.text() == "하중 삭제"
    assert tuple(loads.table.horizontalHeaderItem(c).text().replace("\n", " ") for c in range(len(COLUMNS))) == COLUMNS
    assert loads.add_load_case() is None and "조건" in bend.load_message.text()     # 시험 레시피가 아직 없다
    assert bend.new_method() == "bend_std"
    assert loads.new_cond.currentData() == "bend_std:front" and loads.new_pkg.currentData() == "pkg_a"
    src = app.project_service.load().case("bend_a_front")
    _select(loads, "bend_a_front")
    loads.new_id.setText("bend_a_front_v50")
    assert loads.add_load_case() == "bend_a_front_v50"
    new = app.project_service.load().case("bend_a_front_v50")
    assert new.dataset_id is None and new.condition_id == "bend_std:front" and new.orientation == "front"
    assert new.specimen_id == "spec_a" and new.bend_recipe_id is None
    assert dict(new.load) == dict(src.load)
    # 3단계 목록에 바로 보인다(데이터 할당은 3단계)
    assert "bend_a_front_v50" in _data_ids(data)
    assert loads.selected_rows() == [_ids(loads).index("bend_a_front_v50")]
    # 비우면 자동 ID, 미확정 조합 안내
    assert loads.add_load_case() == "bend_a_front_v50_l2"
    assert "하중 추가" in bend.load_message.text() and "bend_std--pkg_a 미확정" in bend.load_message.text()
    # 잘못된 ID는 만들지 않고 안내
    loads.new_id.setText("Bad Id!")
    assert loads.add_load_case() is None and "INVALID_INPUT" in bend.load_message.text()


def test_assign_notice_tone_follows_recipe_link_message(make_window, project, monkeypatch):
    """조건·PKG 적용과 [하중 추가] 안내: 다시 확정·확정이 필요하면 경고 색, 케이스에 반영했으면 성공 색."""
    app = project.app()
    win = make_window(app)
    bend = win.pages["model"].bend
    loads = bend.loads
    assert bend.new_method() == "bend_std"
    tones: list[tuple[str, str]] = []
    loads.notice.connect(lambda text, tone: tones.append((text, tone)))
    for template, want in ((ASSIGN_REDO, "warning"), (ASSIGN_TODO, "warning"), (ASSIGN_LINKED, "success")):
        note = template.format(rid="bend_std--pkg_a")
        monkeypatch.setattr(app.recipe_links, "assign_case", lambda *_a, note=note: note)
        monkeypatch.setattr(app.recipe_links, "autolink_new_case", lambda *_a, note=note: f" {note}")
        tones.clear()
        cid = loads.add_load_case()
        assert cid
        assert [t for text, t in tones if note.rstrip(".") in text] == [want], (note, tones)
        tones.clear()
        # 조건이 아직 없는 케이스의 조건 칸에서 조건을 고르면 바로 적용(`assign_case`)
        combo = loads.table.cellWidget(_ids(loads).index("bend_a_front"), COLUMNS.index("조건"))
        combo.setCurrentIndex(combo.findData("bend_std:front"))
        assert [t for text, t in tones if note in text] == [want], (note, tones)


def test_delete_load_cases_removes_from_stage_and_data(make_window, project):
    app = project.app()
    win = make_window(app)
    stage, data = win.pages["stage"], win.pages["data"]
    stage.picker.set_path(project.recipe_path)
    stage.load_recipe()
    bend = win.pages["model"].bend
    loads = bend.loads
    assert bend.new_method() == "bend_std"
    before = set(_ids(loads))
    loads.add_load_case()
    loads.add_load_case()
    extra = [c for c in _ids(loads) if c not in before]
    assert len(extra) == 2
    _select(loads, *extra)
    asked: list[str] = []
    loads.confirm = lambda text: asked.append(text) or True
    assert loads.delete_selected() == extra
    assert all(c in asked[0] for c in extra)
    ids = [c.case_id for c in app.project_service.load().cases]
    assert not set(extra) & set(ids) and not set(extra) & set(_data_ids(data))
    assert all(not set(extra) & set(r.cases) for r in stage.model.rows)
    # 확인창에서 아니요면 지우지 않는다
    _select(loads, _ids(loads)[0])
    loads.confirm = lambda _t: False
    assert loads.delete_selected() == [] and len(app.project_service.load().cases) == len(ids)


def test_delete_case_used_by_stage_prunes_recipe(make_window, project):
    """케이스별 하중에서 지운 케이스는 4. Stage 케이스 열과 레시피 파일에서도 빠진다."""
    app = project.app()
    win = make_window(app)
    stage = win.pages["stage"]
    stage.picker.set_path(project.recipe_path)
    stage.load_recipe()
    victim = stage.model.rows[0].cases[-1]
    assert len(stage.model.rows[0].cases) >= 2
    bend = win.pages["model"].bend
    loads = bend.loads
    _select(loads, victim)
    loads.confirm = lambda _t: True
    assert loads.delete_selected() == [victim]
    assert all(victim not in r.cases for r in stage.model.rows)
    assert victim not in (project.root / project.recipe_path).read_text(encoding="utf-8")
    assert "계획 파일의 단계에서도 뺐습니다" in bend.load_message.text()


def test_timestep_column_bulk_edit_and_save(make_window, project):
    app = project.app()
    win = make_window(app)
    bend = win.pages["model"].bend
    loads = bend.loads
    ids = _ids(loads)
    assert len(ids) >= 2
    ts = COL[DT2MS_KEY]
    assert all(loads.table.item(r, ts).text() == "" for r in range(len(ids)))       # 지정 안 함 = 빈 칸
    assert loads.table.item(0, ts).flags() & Qt.ItemIsEditable                     # 편집 가능
    # 일괄 편집: 고른 행만
    _select(loads, ids[0])
    loads.bulk_key.setCurrentIndex(loads.bulk_key.findData(DT2MS_KEY))
    loads.bulk_value.setText("-1e-7")
    assert loads.bulk_apply() == 1 and bend.load_save_btn.isEnabled()
    assert [loads.table.item(r, ts).text() for r in range(len(ids))] == ["-1e-7"] + [""] * (len(ids) - 1)
    # 고른 행이 없으면 전체, 질량 칸이 없는 굽힘 행은 건너뛴다
    loads.table.clearSelection()
    assert loads.bulk_apply("velocity", "77") == len(ids)
    with_mass = sum("mass" in dict(c.load) for c in loads.cases)                    # 굽힘 행은 질량 칸이 없다
    assert with_mass < len(ids) and loads.bulk_apply("mass", "10") == with_mass      # 질량 칸 = g
    assert loads.bulk_apply("velocity", "abc") == 0 and "숫자가 아닙니다" in bend.load_message.text()
    assert bend.save_loads()
    saved = {c.case_id: dict(c.load) for c in app.project_service.load().cases if c.case_id in ids}
    assert saved[ids[0]][DT2MS_KEY] == -1e-7 and all(DT2MS_KEY not in saved[c] for c in ids[1:])
    assert all(v["velocity"] == 77.0 for v in saved.values())
    assert sorted(v["mass"] for v in saved.values() if "mass" in v) == [1e-5] * with_mass   # 저장·해석은 ton
    mrow = next(r for r, c in enumerate(loads.cases) if "mass" in dict(c.load))
    assert loads.table.item(mrow, COL["mass"]).text() == "10"                        # 다시 읽어도 g로 보인다
    assert loads.table.item(0, ts).text() == "-1e-07"                               # 작은 값도 0으로 반올림 안 함
    # 비우면 지정 안 함으로 돌아간다
    loads.set_cell(ids[0], DT2MS_KEY, "")
    assert bend.save_loads()
    assert DT2MS_KEY not in dict(app.project_service.load().case(ids[0]).load)


def test_timestep_rejects_text(make_window, project):
    app = project.app()
    bend = make_window(app).pages["model"].bend
    cid = _ids(bend.loads)[0]
    bend.loads.set_cell(cid, DT2MS_KEY, "abc")
    assert not bend.save_loads() and "Time step" in bend.load_message.text()
    assert DT2MS_KEY not in dict(app.project_service.load().case(cid).load)


def test_chit_add_load_case_from_template_links_and_joins_stage(make_window, tmp_path):
    """CHIT 템플릿(케이스 없음, 방법 chit_rear_comp·조합 확정 — 단계 18 D3 v2 템플릿): 소형충격 탭 [하중 추가](조건 = 방법, PKG) → 그 조합에 연결, 방법
    방향, 피팅 단계, 3단계 목록."""
    from ap_pkg_matfit.application import project_templates as pt
    from tests.fixtures.chit_project import RECIPE_PATH, ChitProject
    from tests.fixtures.make_project import FakeClock, Sleeper

    fx = ChitProject(tmp_path / "chit_ui", RECIPE_PATH, FakeClock(), Sleeper())
    app = fx.app()
    m = pt.create_project(app.project_service, "chit_impact", "chit_demo", "CHIT demo", profile="mock_test", links=app.recipe_links)
    assert m.cases == ()
    assert [s.state for s in app.recipe_links.combo_table("rig")] == ["확정"]
    win = make_window(app)
    chit, data = win.pages["model"].chit, win.pages["data"]
    loads = chit.loads
    assert loads.edit_row.isVisibleTo(loads) and not loads.new_test.isVisibleTo(loads)           # 시험 하나 = 콤보 숨김
    assert (loads.new_cond.currentData(), loads.new_pkg.currentData()) == (pt.CHIT_METHOD_ID, "pkg_pop")
    loads.new_id.setText("cond_a")
    assert loads.add_load_case() == "cond_a"
    msg = chit.load_message.text()
    assert pt.CHIT_COMBO_ID in msg and "케이스에 반영했습니다" in msg, msg
    case = app.project_service.load().case("cond_a")
    assert case.orientation == "rear" and case.test_recipe_id == pt.CHIT_COMBO_ID and case.condition_id == pt.CHIT_METHOD_ID
    assert _data_ids(data) == ["cond_a"]
    stage = win.pages["stage"]
    stage.picker.set_path(fx.recipe_path)
    stage.load_recipe()
    assert list(stage.model.rows[0].cases) == ["cond_a"]
    # CHIT Time step 칸도 편집·저장된다(시험기 카드 DT2MS를 덮어씀)
    loads.set_cell("cond_a", DT2MS_KEY, "-2e-8")
    assert chit.save_loads()
    assert dict(app.project_service.load().case("cond_a").load)[DT2MS_KEY] == -2e-8


def test_mass_column_is_grams_and_saves_tons(qapp):  # noqa: ANN001
    """질량 칸은 g으로 보이고 받는다. 케이스(→ 덱)에는 ton으로 저장. 안 고친 칸은 변환 반올림 없이 그대로."""
    from ap_pkg_matfit.domain.specimens import CaseSpec
    from ap_pkg_matfit.ui.pages.case_loads import G_PER_TON, CaseLoadTable

    mass_t = 5.6e-6 / 3.0                       # g ↔ ton 왕복에서 반올림이 생기는 값
    case = CaseSpec(case_id="c1", specimen_id="s", test_id="impact.chit@1", jig_profile_id="j", orientation="rear",
                    dataset_id=None, role="fit",
                    load=(("end_time", 2.6e-4), ("mass", mass_t), ("velocity", 2500.0)))
    t = CaseLoadTable(lambda c: True)
    t.load([case])
    assert PLAIN_COLUMNS[PLAIN_COL["mass"]] == "질량 [g]"
    assert t.table.item(0, PLAIN_COL["mass"]).text() == f"{mass_t * G_PER_TON:g}"
    assert t.changed_cases() == []                                    # 그대로 두면 바뀐 것 없음
    t.set_cell("c1", "mass", "12.5")
    (new,) = t.changed_cases()
    assert dict(new.load)["mass"] == 12.5 / G_PER_TON == 1.25e-5
    t.set_cell("c1", "mass", "abc")
    (bad,) = t.changed_cases()
    assert dict(bad.load)["mass"] != dict(bad.load)["mass"]          # 숫자가 아니면 NaN → [하중 저장]이 거절


@pytest.mark.parametrize("kind", ["bend", "rig"])
def test_recomputed_end_time_replaces_untouched_cell(make_window, tmp_path, pump, kind):
    """확정 뒤 다시 계산된 종료 시간이 표에 보이고, 이어 [하중 저장]해도 옛 값이 직접 정한 값으로 굳지 않는다."""
    from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project

    app = make_combo_project(tmp_path, chit=kind == "rig", rig=False).app()
    ps, links = app.project_service, app.recipe_links
    cid = "bend_a_front" if kind == "bend" else "rear_a"
    if kind == "bend":
        curve = CurveSeries(np.linspace(0.0, 0.6, 30), np.linspace(0.0, 9.0, 30), AxisKind.DISPLACEMENT, AxisKind.FORCE,
                            "mm", "N", None, synthetic=True)
    else:
        ps.add_case(links.case_for_condition("rig", CHIT_METHOD_ID, cid, ps.specimen_for("pkg_a")), join_stages=False)
        curve = CurveSeries(np.linspace(0.0, 3e-4, 30), np.linspace(0.0, 9.0, 30), AxisKind.TIME, AxisKind.FORCE,
                            "s", "N", None, synthetic=True)
    win = make_window(app)
    page = win.pages["model"]
    panel = page.bend if kind == "bend" else page.chit
    loads = panel.loads
    r = _ids(loads).index(cid)
    old = loads.table.item(r, COL["end_time"]).text()
    ps.register_curves(cid, [curve])                                # 3. 시험 케이스·데이터에서 데이터를 붙임
    if kind == "bend":
        ps.apply_auto_end_time(cid)                                 # 소형충격은 확정할 때 다시 계산한다(팁 초기 간격)
    assert panel.confirm_cells([(CHIT_METHOD_ID if kind == "rig" else "bend_std", "pkg_a")])
    assert pump(lambda: not (panel.busy if kind == "rig" else panel.task_busy()), 120), panel.message.text()
    pump(lambda: False, 0.05)
    case = ps.load().case(cid)
    want = f"{dict(case.load)['end_time']:.4g}"
    assert want != old and not case.end_time_manual
    r = _ids(loads).index(cid)
    assert loads.table.item(r, COL["end_time"]).text() == want and loads.changed_cases() == []
    loads.set_cell(cid, DT2MS_KEY, "-1e-7")                         # 다른 칸을 고쳐 저장한다
    assert panel.save_loads()
    saved = ps.load().case(cid)
    assert dict(saved.load)["end_time"] == dict(case.load)["end_time"] and not saved.end_time_manual
    assert dict(saved.load)[DT2MS_KEY] == -1e-7


def test_sync_keeps_only_typed_cells(qapp):  # noqa: ANN001
    """`sync_cases`: 고친 칸의 글자만 남고, 안 고친 속도·질량·종료 시간·Time step은 새 저장값으로 바뀐다."""
    from dataclasses import replace

    from ap_pkg_matfit.domain.specimens import CaseSpec
    from ap_pkg_matfit.ui.pages.case_loads import CaseLoadTable

    case = CaseSpec(case_id="c1", specimen_id="s", test_id="impact.chit@1", jig_profile_id="j", orientation="rear",
                    dataset_id=None, role="fit",
                    load=(("end_time", 2.6e-4), ("mass", 5e-6), ("velocity", 1234.5678)))
    t = CaseLoadTable(lambda c: True)
    t.load([case])
    assert t.changed_cases() == []                                    # 표시 자릿수로 줄어든 속도는 고친 값이 아니다
    t.set_cell("c1", "velocity", "3000")
    after = replace(case, load=(("dt2ms", -1e-8), ("end_time", 5e-4), ("mass", 7e-6), ("velocity", 2500.0)))
    t.sync_cases([after])
    assert [t.table.item(0, PLAIN_COL[k]).text() for k in ("velocity", "mass", "end_time", "dt2ms")] == [
        "3000", "7", "0.0005", "-1e-08"]
    (new,) = t.changed_cases()
    assert dict(new.load) == {**dict(after.load), "velocity": 3000.0} and not new.end_time_manual


def _bend_loads(make_window, tmp_path):  # noqa: ANN001, ANN202
    """(이 창의 App, 같은 프로젝트를 연 다른 프로그램, 3점굽힘 패널). 케이스 bend_a_front·bend_a_rear."""
    from tests.fixtures.combo_project import make_combo_project

    fx = make_combo_project(tmp_path, rig=False)
    app = fx.app()
    win = make_window(app)
    win._external_timer.stop()
    return win, fx.app(), win.pages["model"].bend


@pytest.mark.parametrize("way", ["save", "reload"])
def test_saving_one_load_cell_keeps_loads_changed_elsewhere(make_window, tmp_path, way):
    """종료 시간만 고쳐 [하중 저장]·[다시 읽기]해도, 그사이 도구나 다른 창이 바꾼 속도·Time step이 표의 옛 값으로 돌아가지 않는다."""
    win, other, panel = _bend_loads(make_window, tmp_path)
    ps, cid = other.project_service, "bend_a_rear"
    ps.set_case_loads([cid], velocity=250.0, dt2ms=-1e-6)
    panel.loads.set_cell(cid, "end_time", "0.02")
    if way == "save":
        assert panel.save_loads()
    else:
        win.reload_external()
    case = ps.load().case(cid)
    assert dict(case.load) == {"dt2ms": -1e-6, "end_time": 0.02, "velocity": 250.0} and case.end_time_manual
    row = _ids(panel.loads).index(cid)
    assert [panel.loads.table.item(row, COL[k]).text() for k in ("velocity", "end_time", "dt2ms")] == [
        "250", "0.02", "-1e-06"]


def test_same_load_cell_changed_on_both_sides_is_told(make_window, tmp_path):
    _win, other, panel = _bend_loads(make_window, tmp_path)
    ps, cid = other.project_service, "bend_a_rear"
    ps.set_case_loads([cid], velocity=250.0, dt2ms=-1e-6)
    panel.loads.set_cell(cid, "velocity", "300")
    assert panel.save_loads()
    assert dict(ps.load().case(cid).load) == {**dict(ps.load().case(cid).load), "velocity": 300.0, "dt2ms": -1e-6}
    text = panel.load_message.text()
    assert "다른 곳에서도 바꾼" in text and "속도" in text and "Time step" not in text


@pytest.mark.parametrize("key", ["velocity", "end_time", "dt2ms"])
@pytest.mark.parametrize("text", ["inf", "-inf", "1e999", "nan"])
def test_loads_refuse_infinite_values(make_window, tmp_path, key, text):
    """무한대·숫자 아님은 저장하지 않는다(파일에 NaN이 남지 않는다). 일괄 편집도 같다."""
    _win, other, panel = _bend_loads(make_window, tmp_path)
    before = other.project_service.manifest_hash()
    panel.loads.set_cell("bend_a_front", key, text)
    assert not panel.save_loads() and "숫자여야 합니다" in panel.load_message.text()
    assert other.project_service.manifest_hash() == before
    _select(panel.loads, "bend_a_rear")
    assert panel.loads.bulk_apply(key, text) == 0

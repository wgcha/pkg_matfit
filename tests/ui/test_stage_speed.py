"""4. 해석 계획의 속도 고르기 칸(단계 28 §9.1): 고르면 단계 표가 바뀌고, 표를 고치면 칸이 따라가고, 뺀 단계는 되돌아온다. 자료는
템플릿 `tape_static_fast`의 예시 값이다."""
from __future__ import annotations

import random
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.speed_plan import NEED_SPEEDS, OWN_SPEED_NOTE
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TEST_KINDS
from ap_pkg_matfit.ui.pages import stage_page as SP
from tests.fixtures.make_project import FakeClock, Sleeper

PLAN = "recipes/tape_static_fast.yaml"
STATIC_KEYS, RATE_KEYS = ("tape.coh_t0", "tape.coh_g1c"), ("tape.coh_t1", "tape.coh_g1c_inf")
ONE_SPEED_NOTE = "이 속도의 곡선만으로 수직 강도와 파괴 에너지 값을 정합니다(속도 항 없음)"
RATES_NOTE = "앞 단계에서 찾은 값은 그대로 두고 속도에 따른 강도·파괴 에너지만 더 찾습니다"


def _open(root: Path):
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("stage_speed") / "p"
    app = _open(root)
    pt.create_project(app.project_service, "tape_static_fast", "demo", "Demo", "mock_test", links=app.recipe_links)
    return root


@pytest.fixture
def app(made, tmp_path):
    return _open(Path(shutil.copytree(made, tmp_path / "p")))


def _loaded(make_window, app):
    win = make_window(app)
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    page.picker.choose(PLAN)
    return win, page


def _pick(page, text):
    i = page.speed_combo.findText(text, Qt.MatchStartsWith)
    page.speed_combo.setCurrentIndex(i)
    page.speed_combo.activated.emit(i)
    assert page.speed_combo.currentText().startswith(text)


def _change_cases(app, change):
    ps = app.project_service
    m = ps.load()
    ps.save(replace(m, cases=tuple(change(c) for c in m.cases)))


def test_a_choice_rewrites_the_table_and_comes_back(app, make_window, pump):
    win, page = _loaded(make_window, app)
    before = page.model.to_recipe()
    assert page.speed_row.isVisible() and page.speed_combo.currentText() == "속도 항까지 · 2, 3 m/s"
    assert page.speed_note.text() == RATES_NOTE and page.verdict.text() == "검사 통과"
    win.resize(1280, 800)
    pump(lambda: False, 0.2)
    assert page.table.horizontalScrollBar().maximum() == page.table.verticalScrollBar().maximum() == 0       # 두 단계가 다 보인다
    _pick(page, "한 속도 카드 · 3 m/s")
    row, = page.model.rows
    assert (row.stage_id, row.cases, row.material_keys, row.lock_from) == ("fast_fit", ("frame_3",), STATIC_KEYS, "")
    assert page.table.rowCount() == 1 and page.table.item(0, SP.C_CASES).text() == "frame_3"
    assert page.message.text().startswith("계획에서 뺀 정적 단계: tape_fit. ") and page.verdict.text() == "저장 안 된 변경"
    assert page.speed_note.text() == ONE_SPEED_NOTE
    _pick(page, "한 속도 카드 · 2 m/s")
    _pick(page, "속도 항까지")
    assert page.model.to_recipe() == before and page.message.text().startswith("계획에 되돌린 정적 단계: tape_fit · 계획 대상")
    pump(lambda: False, 0.1)
    assert page.table.horizontalScrollBar().maximum() == 0



def test_a_removed_stage_is_a_warning_and_stays_in_the_tooltip(app, make_window):
    """QA: 한 속도 카드가 사용자가 둔 단계를 빼면 안내가 초록 한 줄로 묻히지 않는다 — 경고색, 속도 칸 말풍선 맨 앞에도."""
    _win, page = _loaded(make_window, app)
    assert page.speed_combo.toolTip() == SP.SPEED_TIP
    _pick(page, "한 속도 카드 · 3 m/s")
    assert page.message.property("tone") == "warning"
    tip = page.speed_combo.toolTip()
    assert tip.startswith("⚠ 계획에서 뺀 정적 단계: tape_fit. ") and tip.endswith(SP.SPEED_TIP)
    _pick(page, "한 속도 카드 · 2 m/s")                                 # 빼는 단계가 없는 고르기는 말풍선을 되돌린다
    assert page.speed_combo.toolTip() == SP.SPEED_TIP and page.message.property("tone") != "warning"
    _pick(page, "속도 항까지")
    assert page.speed_combo.toolTip() == SP.SPEED_TIP
    _pick(page, "한 속도 카드 · 3 m/s")
    page.picker.choose(PLAN)                                            # 계획을 다시 열면 지운다
    page.load_recipe()
    assert page.speed_combo.toolTip() == SP.SPEED_TIP

def test_the_combo_follows_the_table(app, make_window):
    _win, page = _loaded(make_window, app)
    page.set_lock_from(1, "")
    assert page.speed_combo.currentIndex() == -1 and page.speed_note.text() == OWN_SPEED_NOTE
    page.set_lock_from(1, "tape_fit.tape_properties")
    assert page.speed_combo.currentText().startswith("속도 항까지")
    page.table.selectRow(0)
    page.remove_stage()
    page.set_lock_from(0, "")
    assert page.speed_combo.currentIndex() == -1                                        # 두 속도를 한 단계에 섞었다
    page.apply_pick(0, ("frame_2",), STATIC_KEYS)
    assert page.speed_combo.currentText() == "한 속도 카드 · 2 m/s"


def test_the_static_stage_comes_back_after_a_save(app, make_window):
    _win, page = _loaded(make_window, app)
    before = page.model.to_recipe()
    _pick(page, "한 속도 카드 · 3 m/s")
    assert "저장 전까지" not in page.message.text()
    assert page.save_and_validate(), page.result_label.text()
    assert page.message.text() == ""                                                    # 저장하기 전의 안내는 지운다
    page.cases_changed()                                                                # 3번 탭의 저장: 같은 계획을 다시 읽는다
    _pick(page, "속도 항까지")
    assert page.model.to_recipe() == before and page.model.rows[0].max_evaluations == 120
    assert page.save_and_validate(), page.result_label.text()


def test_another_plan_does_not_get_the_stage_back(app, make_window):
    """다른 계획을 열거나 새 계획을 시작하면 빼 둔 단계를 버리고, 정적 데이터로 새 단계를 만든다."""
    _win, page = _loaded(make_window, app)
    _pick(page, "한 속도 카드 · 3 m/s")
    page.save_path.setText("recipes/other.yaml")
    assert page.save_and_validate(), page.result_label.text()
    page.picker.choose(PLAN)                                                            # 두 단계가 있는 원래 계획
    page.picker.choose("recipes/other.yaml")
    _pick(page, "속도 항까지")
    base, _fast = page.model.rows
    assert base.stage_id != "tape_fit" and (base.test, base.cases, base.max_evaluations) == ("tape.static@1", ("dcb_1", "enf_1"), 40)


def test_without_static_data_the_slowest_speed_is_the_base(app, make_window):
    _change_cases(app, lambda c: replace(c, dataset_id=None) if c.test_id == "tape.static@1" else replace(c, role="fit"))
    _win, page = _loaded(make_window, app)
    _pick(page, "한 속도 카드 · 3 m/s")
    page._speed_removed = ()                                                            # noqa: SLF001 - 정적 단계가 없던 계획처럼
    start = page.model.to_recipe()
    _pick(page, "속도 항까지 · 1, 2, 3 m/s")
    base, fast = page.model.rows
    assert (base.test, base.cases, base.material_keys) == ("tape.impact@1", ("frame_1",), STATIC_KEYS)
    assert (fast.cases, fast.material_keys, fast.lock_from) == (("frame_2", "frame_3"), RATE_KEYS, f"{base.stage_id}.{base.lock_output}")
    _pick(page, "한 속도 카드 · 3 m/s")
    assert page.model.to_recipe() == start


def _speeds(app, row):
    speed = {c.case_id: dict(c.load)["velocity"] for c in app.project_service.load().cases}
    return [speed[c] for c in row.cases]


@pytest.mark.parametrize("seed", range(6))
def test_ids_stay_unique_and_the_base_is_the_slowest(app, make_window, seed):
    """고르기·[+ 단계 추가]·삭제·이동·저장을 아무 순서로 해도. 짝수는 정적 데이터가 없는 프로젝트, 홀수는 있는 프로젝트다."""
    if seed % 2 == 0:
        _change_cases(app, lambda c: replace(c, dataset_id=None) if c.test_id == "tape.static@1" else replace(c, role="fit"))
    _win, page = _loaded(make_window, app)
    rng, done = random.Random(seed), []
    for _ in range(25):
        op = rng.choice(["one", "one", "rates", "rates", "add", "remove", "move", "save"])
        done.append(op)
        page.table.selectRow(rng.randrange(max(len(page.model.rows), 1)))
        combo = page.speed_combo
        if op == "add" or not page.speed_row.isVisible():
            op = "add"                                                                  # 고르기 대신 단계를 넣었다
            page.add_stage()
        elif op == "remove" and len(page.model.rows) > 1:
            page.remove_stage()
        elif op == "move":
            page.move_stage(rng.choice([-1, 1]))
        elif op == "save":
            page._save_recipe()                                                         # noqa: SLF001 - 검사(느리다) 없이 저장만
        elif op in ("one", "rates"):
            _pick(page, combo.itemText(combo.count() - 1 if op == "rates" else rng.randrange(combo.count() - 1)))
        rows = page.model.rows
        ids = [r.stage_id for r in (*rows, *page._speed_removed)]                       # noqa: SLF001
        assert len(ids) == len(set(ids)), done
        own = [r for r in rows if r.test == TAPE_IMPACT.test_id]
        if op in ("one", "rates") and page.speed_row.isVisible():
            assert not page.model.issues(), (done, page.model.issues())
            assert len([r for r in own if not r.lock_from]) == (op == "one" or rows[0].test == TAPE_IMPACT.test_id), done
        if page.speed_combo.currentText().startswith("속도 항까지"):
            for r in own:
                base = next((b for b in rows if r.lock_from == f"{b.stage_id}.{b.lock_output}"), None)
                if base is not None and base.test == r.test:
                    assert max(_speeds(app, base)) < min(_speeds(app, r)), done


def test_empty_start_values_point_to_the_estimate(app, make_window):
    app.project_service.update_baseline({}, clear=RATE_KEYS[:1])
    _win, page = _loaded(make_window, app)
    _pick(page, "한 속도 카드 · 3 m/s")
    assert SP.ESTIMATE_FIRST not in page.message.text()                                 # 한 속도 카드가 찾는 값은 들어 있다
    _pick(page, "속도 항까지")
    assert page.message.text().endswith(f" · {SP.ESTIMATE_FIRST}") and SP.ESTIMATE_FIRST.startswith("저장한 뒤 ")
    page.save_and_validate()
    assert page.message.text() == ""                                                    # 저장했으니 창이 이 방식으로 열린다


def test_another_test_gets_the_same_row(app, make_window):
    """다른 시험도 설명서의 칸만 채우면 같은 줄이 나온다. 글에서 달라지는 것은 찾는 값의 이름뿐이다. 가짜 시험 ID를 쓴다(진짜
    `compression.impact@1`은 단계 29 C3부터 내장 등록이라 덮어쓸 수 없다)."""
    kind = replace(TAPE_IMPACT, test_id="probe.impact@1", speed_values=("초기 강성과 항복 응력", "속도에 따른 항복 응력"))
    TEST_KINDS.register(kind)
    try:
        _change_cases(app, lambda c: replace(c, test_id=kind.test_id, condition_id=None) if c.test_id == TAPE_IMPACT.test_id else c)
        path = app.project_root / PLAN
        path.write_text(path.read_text(encoding="utf-8").replace(TAPE_IMPACT.test_id, kind.test_id), encoding="utf-8")
        _win, page = _loaded(make_window, app)
        assert page.speed_row.isVisible() and page.speed_combo.currentText() == "속도 항까지 · 2, 3 m/s"
        assert page.speed_note.text() == "앞 단계에서 찾은 값은 그대로 두고 속도에 따른 항복 응력만 더 찾습니다"
        _pick(page, "한 속도 카드 · 3 m/s")
        assert page.speed_note.text() == "이 속도의 곡선만으로 초기 강성과 항복 응력 값을 정합니다(속도 항 없음)"
        assert (page.model.rows[-1].cases, page.model.rows[-1].lock_from) == (("frame_3",), "")
        app.project_service.update_baseline({}, clear=RATE_KEYS[:1])
        _pick(page, "속도 항까지")
        assert page.model.rows[-1].material_keys == RATE_KEYS and SP.ESTIMATE_FIRST not in page.message.text()     # 추정 창이 없다
    finally:
        TEST_KINDS.unregister(kind.test_id)


def test_what_cannot_be_chosen_tells_why(app, make_window):
    _change_cases(app, lambda c: c if c.case_id == "frame_3" else replace(c, dataset_id=None))
    _win, page = _loaded(make_window, app)
    combo = page.speed_combo
    last = combo.count() - 1
    assert combo.itemText(0) == "한 속도 카드 · 2 m/s · 데이터 없음" and combo.model().item(0).isEnabled()
    assert not combo.model().item(last).isEnabled() and combo.itemData(last, Qt.ToolTipRole) == NEED_SPEEDS


def test_a_new_plan_starts_with_one_speed(app, make_window):
    """새 계획의 초안은 한 속도 카드다. 정적 곡선은 빼 두었다가 속도 항까지를 고르면 바탕으로 들어온다. 시험을 바꿔도 한 속도에서 시작한다."""
    win = make_window(app)
    page = win.pages["stage"]
    page.add_stage()
    row, = page.model.rows
    assert (row.test, row.cases, row.material_keys, row.lock_from) == ("tape.impact@1", ("frame_3",), STATIC_KEYS, "")
    assert page.speed_combo.currentText() == "한 속도 카드 · 3 m/s"
    assert "테이프 정적 곡선은 속도 칸에서 '속도 항까지'를 고르면 함께 씁니다." in page.message.text()
    _pick(page, "속도 항까지")
    static, fast = page.model.rows
    assert (static.test, static.cases) == ("tape.static@1", ("dcb_1", "enf_1"))
    assert (fast.cases, fast.material_keys, fast.lock_from) == (("frame_2", "frame_3"), RATE_KEYS, f"{static.stage_id}.{static.lock_output}")
    _pick(page, "한 속도 카드 · 3 m/s")
    combo = page.table.cellWidget(0, SP.C_TEST)
    combo.setCurrentIndex(combo.findData("tape.static@1"))
    assert page.speed_row.isHidden() and page.model.rows[0].cases == ("dcb_1", "enf_1")
    combo = page.table.cellWidget(0, SP.C_TEST)
    combo.setCurrentIndex(combo.findData("tape.impact@1"))
    assert page.model.rows[0].cases == ("frame_3",) and page.speed_combo.currentText() == "한 속도 카드 · 3 m/s"


def test_a_package_plan_has_no_speed_row(project, make_window):
    win = make_window(project.app())
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    assert page.model.rows and page.speed_row.isHidden()
    page.table.selectRow(0)                                     # 굽힘 단계를 빼 '맞출 목표' 줄도 없으면 카드 머리 설명이 보인다
    page.remove_stage()
    assert page.model.rows and page.speed_row.isHidden() and not page._table_hint.isHidden()      # noqa: SLF001

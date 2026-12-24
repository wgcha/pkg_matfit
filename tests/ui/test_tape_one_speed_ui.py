"""한 속도 카드(계약 stage28-tape-impact §9.1)의 화면: [초기값 추정] 창의 속도 고르기와 6번 탭의 알림. 템플릿 `tape_fast`의 예시 값,
솔버는 Mock이다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.ui.pages.coupon_editor import FRAME
from ap_pkg_matfit.ui.pages.tape_estimate import C_CASES
from tests.fixtures.make_project import FakeClock, Sleeper, submit_and_run
from tests.ui.test_tape_estimate import Screen

STATIC = {"tape.coh_t0", "tape.coh_g1c"}


@pytest.fixture
def app(tmp_path):
    app = build_app(tmp_path / "p", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, "tape_fast", "demo", "Demo", links=app.recipe_links)
    return app


def test_the_window_starts_with_one_speed_and_can_find_the_rates_at_once(app, make_window, pump):
    s = Screen(app, make_window(app), pump)
    assert s.editor.select_kind(FRAME)
    got = {}

    def look(dlg):
        combo = dlg.speed_combo
        assert [combo.itemText(i) for i in range(combo.count())] == [
            "한 속도 카드 · 1 m/s", "한 속도 카드 · 2 m/s", "한 속도 카드 · 3 m/s", "속도 항까지 · 1, 2, 3 m/s"]
        assert combo.isVisible() and combo.currentText() == "한 속도 카드 · 3 m/s"
        got["one"] = dlg.selected()
        assert dlg.table.isColumnHidden(C_CASES) and "frame_3" in dlg.notes.text()
        combo.setCurrentIndex(3)                                         # 다시 계산한다. 앞 결과는 바로 지운다
        assert dlg.busy.isVisible() and not dlg.selected() and "frame_1, frame_2, frame_3" in dlg.status.text()
        assert pump(lambda: not dlg.busy.isVisible(), 60)
        got["rates"] = dlg.selected()
        dlg.apply_btn.click()
    s.estimate(look)
    # 재료 표의 시작값(4.0, 0.2)이 있어도 새로 찾은 3 m/s에서의 값
    assert got["one"] == {"tape.coh_t0": pytest.approx(5.0, rel=0.02), "tape.coh_g1c": pytest.approx(0.25, rel=0.02)}
    assert set(got["rates"]) == STATIC | {"tape.coh_t1", "tape.coh_g1c_inf", "tape.coh_edot_t", "tape.coh_edot_g1"}
    assert got["rates"]["tape.coh_t1"] == pytest.approx(0.3, rel=0.05) and got["rates"]["tape.coh_edot_t"] == 350.0
    assert s.table.cell_text("tape", "coh_edot_t") == "350"


def test_the_window_starts_as_the_saved_plan_says(tmp_path, make_window, pump):
    """정적 데이터가 있어도 저장된 계획을 따른다. 계획이 없거나 읽지 못하면 가장 빠른 속도의 한 속도 카드다."""
    app = build_app(tmp_path / "p", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, "tape_static_fast", "demo", "Demo", links=app.recipe_links)
    s = Screen(app, make_window(app), pump)
    assert s.editor.select_kind(FRAME)
    seen = []

    def first():
        s.estimate(lambda dlg: seen.append(dlg.speed_combo.currentText()), wait=False)
        return seen[-1]
    plan = tmp_path / "p" / "recipes" / "tape_static_fast.yaml"
    linked = plan.read_text(encoding="utf-8")
    assert first() == "속도 항까지 · 2, 3 m/s"
    head, _, fast = linked.partition("  - id: tape_fit\n")
    fast = "  - id: fast_fit\n" + fast.partition("  - id: fast_fit\n")[2]
    plan.write_text(head + fast.replace("    lock_from: tape_fit.tape_properties\n", "").replace("[frame_2, frame_3]", "[frame_2]"),
                    encoding="utf-8")
    assert first() == "한 속도 카드 · 2 m/s"
    (plan.parent / "broken.yaml").write_bytes(b"stages: [\xff")
    (plan.parent / "torn.yaml").write_text("stages: [", encoding="utf-8")
    plan.write_text("- 1\n", encoding="utf-8")
    assert first() == "한 속도 카드 · 3 m/s"


def test_the_results_tab_says_the_card_is_for_one_speed(app, make_window):
    rid = submit_and_run(app, "recipes/tape_fast.yaml")
    page = make_window(app).pages["report"]
    page.set_run(rid)
    assert page.speed_note.isVisibleTo(page) and "시험 속도 3 m/s 곡선만으로" in page.speed_note.text()
    assert not page.tape_warning.isVisibleTo(page)                       # 참고일 뿐 경고가 아니다

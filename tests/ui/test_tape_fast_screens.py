"""등록된 테이프 고속 시험이 다른 화면에 어떻게 나오는가(단계 28 B5): [+ 시험], 데이터 등록 안내, 산포, 가상검증, 결과. 자료는
템플릿 `tape_static_fast`의 예시 값, 솔버는 Mock이다."""
from __future__ import annotations

import logging
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.publish_service import PublishService
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.curves import BandSpec
from ap_pkg_matfit.ui.pages.report_page import VALIDATION_ITEM
from ap_pkg_matfit.ui.pages.verify_plan import NO_PACKAGE, TAPE_CASES_ONLY
from ap_pkg_matfit.ui.run_data import Kpi
from ap_pkg_matfit.ui.widgets import KpiCard
from tests.fixtures.make_project import RECIPE_PATH, FakeClock, Sleeper, make_project, submit_and_run


def _open(root: Path):
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """실행까지 마친 템플릿 프로젝트와 실행 ID."""
    root = tmp_path_factory.mktemp("tape_fast_ui") / "p"
    app = _open(root)
    pt.create_project(app.project_service, "tape_static_fast", "demo", "Demo", "mock_test", links=app.recipe_links)
    return root, submit_and_run(app, "recipes/tape_static_fast.yaml")


@pytest.fixture
def app(made, tmp_path):
    return _open(Path(shutil.copytree(made[0], tmp_path / "p")))


def _shown(page):
    return [c.name.text() for c in (*page.kpi_cards, *page.tape_cards, *page.fast_cards) if c.isVisibleTo(page)]


def test_a_package_project_can_add_the_test(project, make_window, caplog):
    mp = make_window(project.app()).pages["model"]
    assert mp.test_panels["tape_impact"].minimumHeight() == 0                      # 숨은 탭이 다른 시험의 화면을 늘리지 않는다
    action = next(a for a in mp.test_tabs.menu.actions() if a.text() == "테이프 고속")
    with caplog.at_level(logging.WARNING):
        action.trigger()
    assert mp.sub_tabs.currentIndex() == mp.tab_index["tape_impact"] and mp.sub_tabs.isTabVisible(mp.tab_index["tape_impact"])
    assert "테이프 고속" not in [a.text() for a in mp.test_tabs.menu.actions()]
    assert not [r for r in caplog.records if "라이브러리" in r.getMessage()], caplog.text


def test_the_results_follow_the_chosen_stage(app, made, make_window):
    page = make_window(app).pages["report"]
    page.set_run(made[1])
    assert _shown(page) == ["강성", "최대 하중", "흡수 에너지"], page.message.text()
    labels = [t.get_text() for t in page.figure.axes[0].get_yticklabels()]
    assert "frame_2 · 최대 충격력" in labels and "dcb_1 · 최대 하중" in labels       # 그래프에는 두 단계가 모두 있다
    page.stage_combo.setCurrentIndex(1)
    page.stage_combo.activated.emit(1)
    assert _shown(page) == ["최대 충격력", "충격량", "접촉 시간"]
    assert all(c.value.text() != "-" and "frame_" in c.sub.text() for c in page.fast_cards)
    assert not page.tape_warning.isVisibleTo(page)


def _pick_stage(page, text):
    page.stage_combo.setCurrentText(text)
    page.stage_combo.activated.emit(page.stage_combo.currentIndex())


def _held_out(app, _run_id):
    """`PublishService.validation_cases`의 모양: 검증 케이스 frame_1의 하중이 시험보다 3 % 크다."""
    target = app.project_service.observation("frame_1").target
    metrics = [SimpleNamespace(name=n, unit=u, observed=o, simulated=o * k, rel_error_pct=100.0 * (k - 1.0), verdict="pass")
               for n, u, o, k in (("peak_force", "N", 900.0, 1.03), ("impulse", "N*s", 0.09, 1.02), ("contact_time", "s", 9e-4, 1.2))]
    return (SimpleNamespace(overlay=SimpleNamespace(case_id="frame_1", simulated=replace(target, y=target.y * 1.03)),
                            evaluation=SimpleNamespace(metrics=metrics), unscored=("contact_time",)),)


def test_the_validation_cases_are_shown_like_a_stage(app, made, make_window, monkeypatch):
    monkeypatch.setattr(PublishService, "validation_cases", lambda _self, rid: _held_out(app, rid), raising=False)
    page = make_window(app).pages["report"]
    page.set_run(made[1])
    fitted = _shown(page)
    _pick_stage(page, VALIDATION_ITEM)
    assert page.overlay.case() == "frame_1" and _shown(page) == ["최대 충격력", "충격량", "접촉 시간"]
    assert [c.value.text() for c in page.fast_cards] == ["927 N", "0.0918 N*s", "0.00108 s"]
    assert [c.badge.text() for c in page.fast_cards] == ["3.0%", "2.0%", "참고 20.0%"]
    labels = {t.get_text() for t in page.figure.axes[0].get_yticklabels()}
    assert labels == {"frame_1 · 최대 충격력", "frame_1 · 충격량", "frame_1 · 접촉 시간(참고)"}
    page.stage_combo.setCurrentIndex(0)
    page.stage_combo.activated.emit(0)
    assert _shown(page) == fitted


def test_a_metric_out_of_the_score_is_only_for_reference(app, made, make_window):
    page = make_window(app).pages["report"]
    page.set_run(made[1])
    page.stage_combo.setCurrentIndex(1)
    page.stage_combo.activated.emit(1)
    badges = {c.metric_key: (c.badge.text().startswith("참고"), c.badge.property("badge")) for c in page.fast_cards}
    assert badges.pop("contact_time") == (True, "neutral") and not any(ref for ref, _tone in badges.values())
    labels = [t.get_text() for t in page.figure.axes[0].get_yticklabels()]
    assert "frame_2 · 접촉 시간(참고)" in labels and "frame_2 · 최대 충격력" in labels


def test_no_compared_pair_is_not_a_matching_rank(app, made, make_window):
    page = make_window(app).pages["report"]
    page.set_run(made[1])
    assert "비교한 쌍 0" in page.rank_label.text()
    assert (page.rank_badge.text(), page.rank_badge.property("badge")) == ("비교 못 함", "neutral")


def test_a_long_case_name_does_not_widen_the_card(qapp):
    name = "tape_static_std_dcb_demo_l2"
    card = KpiCard("peak_force")
    card.set_kpi(Kpi("peak_force", "N", 100.0, 99.0, 1.0, "f_1"))
    short = card.minimumSizeHint().width()
    card.set_kpi(Kpi("peak_force", "N", 100.0, 99.0, 1.0, name))
    assert card.minimumSizeHint().width() <= short
    card.resize(180, 100)
    card.show()
    assert card.sub.toolTip() == name and card.sub.text().endswith("l2") and card.sub.text().startswith("시험 100 N · ")
    card.resize(600, 100)
    assert card.sub.text() == f"시험 100 N · {name}" and not card.sub.toolTip()


@pytest.mark.skipif(not hasattr(PublishService, "validation_cases"), reason="검증 케이스의 지표를 주는 서비스가 아직 없음")
@pytest.mark.parametrize("held", [("drop_a", "bend_a_rear"), ()])
def test_the_item_needs_finished_validation_cases(tmp_path, make_window, held):
    """굽힘·소형충격 실행: 카드는 고른 검증 케이스의 시험이 재는 지표다. 검증 케이스가 없는 실행에는 항목도 없다."""
    fx = make_project(tmp_path / "bend", budgets=(6, 4), validation=False)
    app = fx.app()
    m = app.project_service.load()
    cases = [replace(c, role="validation") if c.case_id in held else c for c in m.cases if c.case_id in held or c.role == "fit"]
    app.project_service.save(replace(m, cases=tuple(cases)))
    recipe = fx.root / RECIPE_PATH
    text = recipe.read_text(encoding="utf-8").replace("policy: stop", "policy: continue_with_warning")
    recipe.write_text(text.replace("bend_a_front, bend_a_rear", "bend_a_front"), encoding="utf-8")
    page = make_window(app).pages["report"]
    page.set_run(submit_and_run(app, RECIPE_PATH))
    assert (page.stage_combo.findText(VALIDATION_ITEM) >= 0) == bool(held)
    if held:
        _pick_stage(page, VALIDATION_ITEM)
        for cid, names in (("drop_a", ["최대 충격력", "충격량", "접촉 시간"]),
                           ("bend_a_rear", ["강성", "최대 하중", "파괴 변위"])):      # 굽힘 목적함수가 재는 세 지표
            page.overlay.case_combo.setCurrentText(cid)
            page.overlay.case_combo.activated.emit(page.overlay.case_combo.currentIndex())
            cards = [c for c in (*page.kpi_cards, *page.fast_cards) if c.isVisibleTo(page)]
            assert [c.name.text() for c in cards if c.value.text() != "-"] == names


def test_an_impact_record_is_registered_to_its_end(app, make_window, tmp_path):
    """끝점은 추천값(가장 큰 하중 근처)보다 뒤로 기록 끝까지 옮길 수 있고, 시간은 µs로 읽을 수 있고, 파손은 말하지 않는다."""
    target = app.project_service.observation("frame_2").target
    lead = np.arange(-200, 0) * 1.0e-6
    x, y = np.concatenate((lead, target.x)) + 2.0e-4, np.concatenate((np.zeros(lead.size), target.y))
    path = tmp_path / "us.csv"
    path.write_text("t,Load (N)\n" + "".join(f"{a * 1e6:.4f},{b:.6e}\n" for a, b in zip(x.tolist(), y.tolist())), encoding="utf-8")
    page = make_window(app).pages["data"]
    page.select_case("frame_2")
    assert page.set_source(str(path)), page.message.text()
    page.x_kind.setCurrentIndex(page.x_kind.findData("time"))
    page._kind_changed()                                                                      # noqa: SLF001
    assert page.x_unit.findText("µs") == page.x_unit.findData("us") >= 0
    page.x_unit.setCurrentIndex(page.x_unit.findData("us"))
    page._mapping_changed()                                                                   # noqa: SLF001
    page.set_end(10 ** 9)
    assert page.end_spin.value() == page.end_spin.maximum() == x.size - 1 and "파손" not in page.trim_label.text()
    page.import_btn.click()
    assert "완료: frame_2" in page.message.text() and "파손" not in page.message.text()
    curve = app.project_service.dataset_curves("frame_2")[0]
    assert curve.x_unit == "s" and curve.x[-1] == pytest.approx(target.x[-1], rel=0.01)        # 닿은 때를 0으로 옮긴 끝


def test_the_data_guide_does_not_cover_the_graph(app, make_window, pump):
    win = make_window(app)
    win.resize(1280, 720)
    page = win.pages["data"]
    win.tabs.setCurrentWidget(page)
    page.select_case("frame_2")
    pump(lambda: False, 0.3)
    note = page.note_label
    assert note.height() <= 2 * note.fontMetrics().lineSpacing() + 6
    for word in ("첫 충격이 끝난 곳까지만", "때리기 전 하중은 0", "점 간격"):
        assert word in note.text()
    assert page.canvas.mapTo(page, page.canvas.rect().bottomLeft()).y() <= page.message.mapTo(page, page.message.rect().topLeft()).y()


def test_every_file_tells_what_to_fix_in_its_record(app, make_window, tmp_path):
    target = app.project_service.observation("frame_2").target
    lead = np.arange(-300, 0) * 1.0e-6
    x, y = np.concatenate((lead, target.x)) + 3.0e-4, np.concatenate((np.zeros(lead.size), target.y))
    files = []
    for name, zero in (("good.csv", 0.0), ("offset.csv", 0.05 * y.max())):
        path = tmp_path / name
        path.write_text("Time (s),Load (N)\n" + "".join(f"{a:.7e},{b:.6e}\n" for a, b in zip(x.tolist(), (y + zero).tolist())),
                        encoding="utf-8")
        files.append(str(path))
    page = make_window(app).pages["data"]
    page.select_case("frame_2")
    assert page.set_sources(files), page.message.text()
    page.import_btn.click()
    first, *notes = page.message.text().splitlines()
    assert "완료: frame_2" in first and len(notes) == 1 and notes[0].startswith("⚠ offset.csv: 때리기 전 하중의 평균이")


def test_the_scatter_of_repeats_is_analysed(app, make_window):
    ps = app.project_service
    target = ps.observation("frame_2").target
    ps._register_dataset("frame_2", [replace(target, y=target.y * f, label=f"r{k}")              # noqa: SLF001 - 시험 보조
                                     for k, f in enumerate((0.95, 1.0, 1.05))], BandSpec())
    page = make_window(app).pages["data"]
    page.select_case("frame_2")
    page.right_tabs.setCurrentIndex(1)
    assert page.scatter.analyze(), page.scatter.message.text()
    assert page.scatter.make_cases() == ("frame_2_lo3s", "frame_2_p50", "frame_2_hi3s")
    assert ps.load().case("frame_2_hi3s").test_id == "tape.impact@1"


def test_a_tape_only_project_has_nothing_to_verify(app, make_window):
    vp = make_window(app).pages["verify_plan"]
    vp.reload()
    assert vp.case_table.rowCount() == 0 and vp.case_table.placeholder == TAPE_CASES_ONLY
    assert vp.materials_table.placeholder == NO_PACKAGE


def test_the_frame_estimate_speaks_of_time(app, make_window):
    mp = make_window(app).pages["model"]
    for kind, curve in (("dupont", "하중–시간"), ("dcb", "하중–변위")):
        mp.coupon_editor.select_kind(kind)
        assert mp.material_table.estimate_btn.toolTip().startswith(f"등록한 {curve} 데이터로")

"""등록된 테이프 고속 시험이 다른 화면에 어떻게 나오는가(단계 28 B5): [+ 시험], 데이터 등록 안내, 산포, 가상검증, 결과. 자료는
템플릿 `tape_static_fast`의 예시 값, 솔버는 Mock이다."""
from __future__ import annotations

import logging
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.curves import BandSpec
from ap_pkg_matfit.ui.pages.verify_plan import NO_PACKAGE, TAPE_CASES_ONLY
from tests.fixtures.make_project import FakeClock, Sleeper, submit_and_run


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
    assert page.scatter.make_cases() == ("frame_2_p05", "frame_2_p50", "frame_2_p95")
    assert ps.load().case("frame_2_p95").test_id == "tape.impact@1"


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

"""4. 해석 계획 탭을 처음 열 때(QA): 계획 파일이 하나뿐이면 그 계획을 불러오고(모든 템플릿), 불러온 계획(단계)이 없으면
[이 계획으로 실행]이 꺼지고 말풍선이 이유를 말한다. 단계 없는 파일 하나는 열지 않는다(`test_new_plan`이 새 파일로 만든다)."""
from __future__ import annotations

import shutil

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.ui import _files
from ap_pkg_matfit.ui.pages import stage_page as SP
from tests.fixtures.make_project import FakeClock, Sleeper, make_project


def _open(root):  # noqa: ANN001, ANN202
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


def _stage(make_window, app):  # noqa: ANN001, ANN202
    win = make_window(app)
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    return page


@pytest.mark.parametrize("template_id", pt.TEMPLATE_IDS)
def test_a_template_project_opens_its_plan(make_window, tmp_path, template_id):
    app = _open(tmp_path / template_id)
    pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test", links=app.recipe_links)
    rel = f"recipes/{template_id}.yaml"
    page = _stage(make_window, app)
    assert page.picker.path() == rel and page.save_path.text() == rel and page.model.rows
    assert page.message.text().startswith(f"{rel}: 단계 {len(page.model.rows)}개를 불러왔습니다")
    assert page.verdict.text() != "계획 파일 없음"
    assert page.run_btn.isEnabled() and page.run_btn.toolTip() == SP.RUN_TIP


def test_without_a_plan_the_run_button_says_why(make_window, tmp_path):
    fx = make_project(tmp_path / "bend", budgets=(4, 4), validation=False)
    shutil.rmtree(fx.root / "recipes")
    page = _stage(make_window, fx.app())
    assert not page.model.rows and not page.run_btn.isEnabled() and page.run_btn.toolTip() == SP.NO_PLAN_TIP
    page.add_btn.click()                                                    # 새 계획: 단계가 생기면 켜진다
    assert page.run_btn.isEnabled() and page.run_btn.toolTip() == SP.RUN_TIP
    page.table.selectRow(0)
    page.remove_stage()
    assert not page.run_btn.isEnabled()


def test_two_plan_files_wait_for_a_choice(make_window, tmp_path):
    fx = make_project(tmp_path / "bend", budgets=(4, 4), validation=False)
    (plan,) = _files.list_recipes(fx.root)
    shutil.copy(fx.root / plan, fx.root / "recipes" / "copy.yaml")
    page = _stage(make_window, fx.app())
    assert page.picker.path() == "" and not page.model.rows and not page.run_btn.isEnabled()
    page.picker.choose(plan)
    assert page.model.rows and page.run_btn.isEnabled()

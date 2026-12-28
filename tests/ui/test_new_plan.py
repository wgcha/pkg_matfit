"""4번 탭에서 계획 파일 없이 [+ 단계 추가]로 새 계획을 만든다: 머리말(버전·ID·솔버 실행 설정·대상 등)을 화면이 채우고, 이미 있는
계획 파일은 열어 저장해도 바이트가 그대로다. 테이프 시편만 있는 프로젝트의 전체 흐름은 `test_tape_e2e`."""
from __future__ import annotations

import shutil

import pytest
import yaml

from ap_pkg_matfit.application.plan_builder import default_publish
from ap_pkg_matfit.ui.pages.stage_page import C_TEST
from tests.fixtures.make_project import make_project
from tests.fixtures.tape_static import make_tape_project

KEY = "emc.static_e"


@pytest.fixture
def no_plan(tmp_path):  # noqa: ANN001, ANN201
    """굽힘 케이스와 데이터는 있고 계획 파일은 없는 프로젝트."""
    fx = make_project(tmp_path / "bend", budgets=(4, 4), validation=False)
    shutil.rmtree(fx.root / "recipes")
    return fx


def _stage(make_window, app):  # noqa: ANN001, ANN202
    win = make_window(app)
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    return win, st


def _read(root, rel="recipes/plan.yaml"):  # noqa: ANN001, ANN202
    return yaml.safe_load((root / rel).read_text(encoding="utf-8"))


def test_project_without_a_plan_makes_saves_and_runs_a_new_plan(make_window, no_plan):
    win, st = _stage(make_window, no_plan.app())
    assert st.profile_combo.count() == 0 and st.save_path.text() == ""
    st.add_btn.click()
    assert st.save_path.text() == "recipes/plan.yaml" and st.profile_combo.currentData() == "mock_test"
    row, impact = st.model.rows                                      # 케이스가 있는 시험을 잇는다: 정적 → 충격
    assert row.test == "bending.3point@1" and row.cases and row.material_keys
    assert impact.test == "impact.compact@1" and impact.cases and impact.lock_from == f"{row.stage_id}.{row.lock_output}"
    assert st.apply_pick(0, row.cases, (KEY,)) and not st.keys_warn.isVisible()
    st.save_btn.click()
    assert st.verdict.text() == "검사 통과", st.result_label.text()

    d = _read(no_plan.root)
    assert list(d) == ["schema_version", "id", "revision", "seed", "execution_profile", "project_inputs", "stages", "publish"]
    assert (d["schema_version"], d["id"], d["revision"], d["seed"], d["execution_profile"]) == (1, "plan", 1, 7, "mock_test")
    assert d["project_inputs"] == {"package": "pkg_a", "material_model": "plastic_erosion@1", "mesh": "aligned_hexa_v1"}
    assert d["publish"] == default_publish()
    assert st.picker.path() == "recipes/plan.yaml"                    # 이제 불러온 계획과 같다
    first = (no_plan.root / "recipes" / "plan.yaml").read_bytes()
    st.load_recipe()
    st.save_btn.click()
    assert (no_plan.root / "recipes" / "plan.yaml").read_bytes() == first
    st.run_btn.click()
    assert win.pages["auto"].panel.run_id, st.message.text()


def test_name_typed_by_the_user_becomes_the_id_and_no_file_is_overwritten(make_window, no_plan):
    app = no_plan.app()
    app.project_service.save_recipe("recipes/plan.yaml", "schema_version: 1\n")
    _win, st = _stage(make_window, app)
    st.add_btn.click()
    assert st.save_path.text() == "recipes/plan_2.yaml"
    st.save_path.setText("recipes/굽힘 My Plan.yaml")
    st.apply_pick(0, st.model.rows[0].cases, (KEY,))
    st.save_btn.click()
    assert st.verdict.text() == "검사 통과", st.result_label.text()
    assert _read(no_plan.root, "recipes/굽힘 My Plan.yaml")["id"] == "my_plan"
    assert (no_plan.root / "recipes" / "plan.yaml").read_text(encoding="utf-8") == "schema_version: 1\n"


def test_target_of_a_new_plan_follows_the_test(make_window, tmp_path):
    """PKG와 시편이 함께 있는 프로젝트: 시험을 바꾸면 계획 대상도 그 시험의 시편·PKG로 바뀐다."""
    _fx, app = make_tape_project(tmp_path)
    _win, st = _stage(make_window, app)
    st.add_btn.click()
    assert st.model.rows[0].test == "tape.static@1" and st.recipe_package() == "dcb"
    combo = st.table.cellWidget(0, C_TEST)
    combo.setCurrentIndex(combo.findData("bending.3point@1"))
    assert st.recipe_package() == "pkg_a"
    combo.setCurrentIndex(combo.findData("tape.static@1"))
    assert st.recipe_package() == "dcb"


def test_unfinished_new_plan_says_what_is_missing_in_plain_words(make_window, no_plan):
    _win, st = _stage(make_window, no_plan.app())
    st.add_btn.click()
    st.apply_pick(0, st.model.rows[0].cases, ())                      # 채워 준 피팅 변수를 모두 끔
    st.save_btn.click()
    texts = [st.issue_table.item(r, 1).text() for r in range(st.issue_table.rowCount())]
    assert texts == ["피팅 변수(material_keys) 값이 하나 이상 있어야 합니다"]


def test_plan_file_with_stages_only_gets_its_missing_head(make_window, no_plan):
    """예전 화면이 단계만 저장한 파일을 고르면 머리말을 채워 저장한다."""
    app = no_plan.app()
    _win, st = _stage(make_window, app)
    st.add_btn.click()
    st.apply_pick(0, st.model.rows[0].cases, (KEY,))
    stages = yaml.safe_dump({"stages": st.model.to_recipe()["stages"]}, allow_unicode=True, sort_keys=False)
    app.project_service.save_recipe("recipes/old.yaml", stages)
    st.picker.choose("recipes/old.yaml")
    assert st.verdict.text() == "검사 통과", st.result_label.text()
    assert "채웠습니다" in st.message.text()
    assert _read(no_plan.root, "recipes/old.yaml")["id"] == "old"


def test_opening_and_saving_an_existing_plan_keeps_its_bytes(make_window, project):
    st = make_window(project.app()).pages["stage"]
    st.adaptive_check.setChecked(False)
    st.picker.choose(project.recipe_path)
    before = (project.root / project.recipe_path).read_bytes()
    st.save_btn.click()
    assert (project.root / project.recipe_path).read_bytes() == before
    assert _read(project.root, project.recipe_path)["id"] != "plan"

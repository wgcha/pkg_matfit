"""4번 탭 [+ 단계 추가]의 계획 초안: 케이스가 있는 시험을 이어 단계로 놓는다(`application/plan_draft`)."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.ui.pages.stage_page import StagePage
from ap_pkg_matfit.ui.view_models import load_recipe_dict
from tests.fixtures.make_project import FakeClock, Sleeper


def _open(root):  # noqa: ANN001, ANN202
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


def _project(tmp_path, template: str, name: str = "a"):  # noqa: ANN001, ANN202
    """템플릿 프로젝트에서 계획 파일만 지운 것과, 지운 계획의 단계들(시험·케이스·연결이 같은 빈 시작 프로젝트의 대역)."""
    app = _open(tmp_path / name / template)
    pt.create_project(app.project_service, template, "p1", "p1", "mock_test", links=app.recipe_links)
    if template in ("standard_2stage", "chit_impact"):
        pt.add_chit_examples(app.project_service, app.recipe_links)
    app.project_service.update_baseline({}, clear=("emc.tens_strain",))         # 새 프로젝트에는 파손 기준값이 없다
    plan, = (tmp_path / name / template / "recipes").glob("*.yaml")
    stages = load_recipe_dict(plan.read_text(encoding="utf-8"))["stages"]
    plan.unlink()
    return app, stages


def _merge(app, other) -> None:  # noqa: ANN001
    """다른 프로젝트의 시편과 케이스를 더한다."""
    m = other.project_service.load()

    def add(x):  # noqa: ANN001, ANN202
        have = {c.case_id for c in x.cases}, {s.specimen_id for s in x.specimens}
        return replace(x, packages=(*x.packages, *(p for p in m.packages if x.package(p.package_id) is None)),
                       specimens=(*x.specimens, *(s for s in m.specimens if s.specimen_id not in have[1])),
                       cases=(*x.cases, *(c for c in m.cases if c.case_id not in have[0])))
    app.project_service.save(add(app.project_service.load()))


def _shape(rows):  # noqa: ANN001, ANN202
    """단계들의 (시험, 케이스, 피팅 변수, 확정값을 주는 단계의 순서). 단계 ID와 넘길 값 이름은 견주지 않는다."""
    at = {f"{r.stage_id}.{r.lock_output}": i for i, r in enumerate(rows) if r.lock_output}
    return [(r.test, set(r.cases), set(r.material_keys), at.get(r.lock_from)) for r in rows]


@pytest.fixture
def page_of(qapp):
    made = []

    def make(app) -> StagePage:  # noqa: ANN001
        made.append(StagePage(app))
        return made[-1]
    yield make
    for p in made:
        p.deleteLater()


@pytest.mark.parametrize("template", ["standard_2stage", "bending_3point", "chit_impact", "tape_static", "tape_fast",
                                      "tape_fast_shear", "compression_static"])
def test_the_draft_is_the_template_plan(tmp_path, page_of, template):
    """시험과 케이스만 있는 프로젝트에서 [+ 단계 추가] 한 번 = 템플릿이 넣어 주던 계획. 저장한 뒤의 검사 오류는 없는 데이터뿐이다."""
    app, stages = _project(tmp_path, template)
    page = page_of(app)
    page.add_btn.click()
    at = {f"{s['id']}.{s['outputs']['lock']}": i for i, s in enumerate(stages) if s.get("outputs")}
    assert _shape(page.model.rows) == [(s["test"], set(s["cases"]), set(s["material_keys"]), at.get(s.get("lock_from"))) for s in stages]
    assert not page.model.issues() and "계획을 만들었습니다." in page.message.text()
    page.save_and_validate()
    errors = [page.issue_table.item(i, 1).text() for i in range(page.issue_table.rowCount())]
    assert page.verdict.text() == "검사 통과" or all(e.endswith("관측 시험 데이터 없음") for e in errors), errors


def test_a_later_test_is_linked_to_the_plan(tmp_path, page_of):
    """굽힘 계획을 저장한 뒤 CHIT를 더하면 [+ 단계 추가]가 앞 단계의 확정값을 받는 CHIT 단계를 넣는다. 다음에는 전처럼 빈 단계."""
    app, _ = _project(tmp_path, "standard_2stage")
    m = app.project_service.load()
    app.project_service.save(replace(m, cases=tuple(c for c in m.cases if c.test_id == "bending.3point@1")))
    page = page_of(app)
    page.add_stage()
    assert [r.test for r in page.model.rows] == ["bending.3point@1"] and page._save_recipe() == "recipes/plan.yaml"      # noqa: SLF001
    app.project_service.save(m)
    page = page_of(app)
    page.picker.choose("recipes/plan.yaml")
    page.add_stage()
    first, second = page.model.rows
    assert second.test == "impact.chit@1" and second.material_keys == ("emc.dynamic_e",)
    assert second.lock_from == f"{first.stage_id}.{first.lock_output}" and page.table.currentRow() == 1
    assert page.message.text() == f"CHIT 충격 단계를 더했습니다. {first.stage_id}에서 찾은 값을 받습니다."
    page.add_stage()
    assert page.model.rows[:2] == [first, second] and page.model.rows[2].material_keys == ()


def test_tests_that_cannot_share_a_plan_get_their_own(tmp_path, page_of):
    """PKG 시험과 테이프 시험이 함께 있으면 첫 계획은 한쪽만 담고 나머지를 알린다. '새 계획'은 아직 계획에 없는 쪽을 만든다."""
    app, _ = _project(tmp_path, "standard_2stage")
    _merge(app, _project(tmp_path, "tape_static", "b")[0])
    page = page_of(app)
    page.add_stage()
    assert [r.test for r in page.model.rows] == ["bending.3point@1", "impact.chit@1"] and page.recipe_package() == "pkg_pop"
    assert page.message.text().endswith("테이프 정적 시험은 이 계획에 함께 넣을 수 없습니다. 저장한 뒤 계획 파일 목록의 '새 계획'으로 따로 만드세요.")
    page._save_recipe()                                                                  # noqa: SLF001
    combo = page.picker.combo
    assert [combo.itemText(i) for i in range(combo.count())] == ["계획 파일 목록", "recipes/plan.yaml", "새 계획"]
    combo.setCurrentIndex(2)
    combo.activated.emit(2)
    assert [r.test for r in page.model.rows] == ["tape.static@1"] and page.recipe_package() == "dcb_demo"
    assert page.message.text().startswith("테이프 정적 계획을 만들었습니다.")                          # 나머지 시험은 이미 계획에 있다
    assert page._save_recipe() == "recipes/plan_2.yaml"                                  # noqa: SLF001
    assert len(load_recipe_dict((app.project_root / "recipes/plan.yaml").read_text(encoding="utf-8"))["stages"]) == 2


def test_each_package_gets_its_own_plan(tmp_path, page_of):
    app, _ = _project(tmp_path, "standard_2stage")
    _merge(app, _project(tmp_path, "bending_3point", "b")[0])
    page = page_of(app)
    page.add_stage()
    assert _shape(page.model.rows)[0][1] == {"bend_pop_front", "bend_pop_rear"}           # pkg_a의 굽힘은 섞지 않는다
    assert "(pkg_pop) 계획을 만들었습니다." in page.message.text() and "3점 굽힘 (pkg_a) 시험은" in page.message.text()
    page._save_recipe()                                                                  # noqa: SLF001
    page.new_plan()
    assert _shape(page.model.rows)[0][1] == {"bend_a_front", "bend_a_rear"} and page.recipe_package() == "pkg_a"


def test_a_test_that_finds_nothing_new_is_left_out(tmp_path, page_of):
    app, _ = _project(tmp_path, "bending_3point")
    m = app.project_service.load()
    four = replace(m.cases[0], case_id="four", test_id="bending.4point@1", jig_profile_id="jig.4pt.std@1", condition_id=None)
    app.project_service.save(replace(m, cases=(*m.cases, four)))
    page = page_of(app)
    page.add_stage()
    assert [r.test for r in page.model.rows] == ["bending.3point@1"]
    assert "4점 굽힘 시험은 앞 단계와 찾는 값이 같아 넣지 않았습니다." in page.message.text()


def test_an_impact_test_without_data_waits(tmp_path, page_of):
    """정적 단계가 있으면 데이터가 없는 충격 압축은 넣지 않고 알린다. 데이터가 생기면 [+ 단계 추가]가 정적 단계의 값을 받게 잇는다."""
    app, _ = _project(tmp_path, "compression_static")
    page = page_of(app)
    page.add_stage()
    assert "충격 압축 시험은 데이터를 넣은 뒤 [+ 단계 추가]로 더하세요." in page.message.text()
    m = app.project_service.load()
    data = next(c.dataset_id for c in m.cases if c.dataset_id)
    app.project_service.save(replace(m, cases=tuple(replace(c, dataset_id=data, role="fit") for c in m.cases)))
    page.add_stage()
    base, fast = page.model.rows
    assert (base.test, fast.test) == ("compression.static@1", "compression.impact@1")
    assert fast.lock_from == f"{base.stage_id}.{base.lock_output}" and fast.material_keys == ("al.cs_c", "al.cs_p")


def test_without_cases_a_blank_stage_is_added(tmp_path, page_of):
    app = _open(tmp_path / "blank")
    app.project_service.init_project("blank", "Blank")
    page = page_of(app)
    page.add_stage()
    row, = page.model.rows
    assert (row.cases, row.material_keys) == ((), ())


def test_the_picker_starts_with_the_same_keys(tmp_path, page_of):
    """변수 고르기 창이 처음 체크하는 것 = 초안의 변수(실리콘 다이의 탄성계수는 속도에 따라 변하지 않는다고 보고 뺀다)."""
    app, _ = _project(tmp_path, "standard_2stage")
    page = page_of(app)
    page.add_stage()
    for i, row in enumerate(page.model.rows):
        dlg = page.picker_dialog(i)
        assert dlg.suggested == row.material_keys
        dlg.deleteLater()
    assert app.knowledge.steady_materials(app.project_service.load()) == {"die"}

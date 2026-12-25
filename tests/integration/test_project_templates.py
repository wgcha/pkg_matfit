from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.recipe_io import YamlJsonRecipeReader
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.make_project import FakeClock, Sleeper


def test_template_ids_and_listing():
    tpls = pt.list_templates()
    assert tuple(t.template_id for t in tpls) == pt.TEMPLATE_IDS
    assert all(t.recipe_yaml and t.package.layers for t in tpls)
    assert [t.template_id for t in tpls if t.packages or t.curves or t.profile] == [
        "tape_static", "tape_static_fast", "tape_fast", "tape_fast_shear", "compression_static"]
    # CHIT 템플릿만 예시 케이스가 없다(사용자가 만든 조건만 케이스)
    assert [t.template_id for t in tpls if not t.cases] == ["chit_impact"]


@pytest.mark.parametrize("template_id", pt.TEMPLATE_IDS)
def test_create_each_template(tmp_path, template_id):
    root = tmp_path / template_id
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    m = pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test", links=app.recipe_links)
    if template_id in ("chit_impact", "standard_2stage"):  # CHIT 케이스가 없어 단계가 비었다 → 사용자가 추가
        assert not any(c.test_id == "impact.chit@1" for c in m.cases)
        with pytest.raises(MatfitError, match="케이스가 없습니다"):
            YamlJsonRecipeReader(LocalProjectFiles(root)).read(f"recipes/{template_id}.yaml")
        m = pt.add_chit_examples(app.project_service, app.recipe_links)
    assert (root / "project.json").is_file() and (root / "recipes" / f"{template_id}.yaml").is_file()
    loaded = app.project_service.load()
    assert loaded == m and loaded.default_profile == "mock_test"
    # 테이프 템플릿은 모든 케이스, 압축 템플릿은 준정적 케이스에만 예시 데이터(충격 케이스는 방식 고르기를 보여 주는 빈 케이스)
    with_data = {c.case_id for c in loaded.cases if c.dataset_id is not None}
    want = ({c.case_id for c in loaded.cases} if template_id.startswith("tape_") else
            {"cyl_1"} if template_id == "compression_static" else set())
    assert with_data == want
    assert not any(c.test_id == "impact.compact@1" for c in loaded.cases)   # 12-14: 간이 소형 충격은 템플릿에서 뺐다
    assert json.loads((root / "project.json").read_bytes())["project_id"] == "demo"
    recipe = YamlJsonRecipeReader(LocalProjectFiles(root)).read(f"recipes/{template_id}.yaml")[0]
    assert recipe.id == template_id and recipe.execution_profile == "mock_test"
    FileProfileCatalog(root).execution(recipe.execution_profile)
    # 레시피 단계가 가리키는 케이스는 프로젝트에 모두 있다
    ids = {c.case_id for c in loaded.cases}
    assert all(set(s.cases) <= ids for s in recipe.stages)


def test_standard_2stage_locks_static_into_chit(tmp_path):
    """표준 2단계: 정적 굽힘 Lock → CHIT. 굽힘·CHIT가 같은 패키지(pkg_pop)를 쓰고 CHIT 레시피가 확정돼 있다."""
    root = tmp_path / "s"
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    m = pt.create_project(app.project_service, "standard_2stage", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    assert [p.package_id for p in m.packages] == ["pkg_pop"] and {s.package_id for s in m.specimens} == {"pkg_pop"}
    pt.add_chit_examples(app.project_service, app.recipe_links)
    recipe = YamlJsonRecipeReader(LocalProjectFiles(root)).read("recipes/standard_2stage.yaml")[0]
    static, chit = recipe.stages
    assert static.test == "bending.3point@1" and chit.test == "impact.chit@1"
    assert chit.lock_from == "static_fit.static_properties" and chit.cases == pt.CHIT_CASE_IDS
    assert "compact" not in " ".join(t.title + t.description for t in pt.list_templates())


def test_default_profile_and_unknown_template(tmp_path):
    root = tmp_path / "p"
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    m = pt.create_project(app.project_service, "bending_3point", "demo", "Demo", links=app.recipe_links)
    assert m.default_profile == "local_dyna"
    assert "execution_profile: local_dyna\n" in (root / "recipes" / "bending_3point.yaml").read_text("utf-8")
    with pytest.raises(MatfitError) as e:
        pt.create_project(build_app(tmp_path / "q", "mock_test",
                                    AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False)
                                    ).project_service, "nope", "demo", "Demo")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_mpp_profile_template_loads():
    from pathlib import Path

    cat = FileProfileCatalog(Path("."))      # 내장 프로필만 쓴다
    p = cat.execution("local_dyna_mpp")
    assert p.solver_mode == "mpp" and p.ncpu == 2 and p.solver_command == ()


def test_chit_template_user_case_joins_stage_and_links(tmp_path):
    """CHIT 템플릿: 케이스 없음 → 사용자가 추가한 CHIT 케이스만 피팅 단계에 들어가고, 다른 시험 케이스는 안 들어간다."""
    from dataclasses import replace

    root = tmp_path / "c"
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    svc = app.project_service
    pt.create_project(svc, "chit_impact", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    reader = YamlJsonRecipeReader(LocalProjectFiles(root))
    mine = replace(pt.CHIT_EXAMPLE_CASES[0], case_id="my_cond")
    svc.add_case(mine)
    assert "chit_fit" in svc.recipe_joins_note()
    assert reader.read("recipes/chit_impact.yaml")[0].stages[0].cases == ("my_cond",)
    # 검증 역할·다른 시험 케이스는 단계에 넣지 않는다
    svc.add_case(replace(mine, case_id="my_valid", role="validation"))
    svc.add_case(replace(mine, case_id="bend_x", test_id="bending.3point@1", jig_profile_id="jig.3pt.std@1",
                         condition_id=None))
    assert reader.read("recipes/chit_impact.yaml")[0].stages[0].cases == ("my_cond",)
    # 복제는 기본으로 단계에 넣지 않고(산포 대표 케이스 등), join_stages=True면 넣는다
    svc.copy_case("my_cond", "my_copy")
    svc.copy_case("my_cond", "my_cond2", join_stages=True)
    assert reader.read("recipes/chit_impact.yaml")[0].stages[0].cases == ("my_cond", "my_cond2")
    for cid in ("my_cond", "my_cond2"):          # 조건 chit_rear_comp + pkg_pop → 확정 조합에 자동 연결
        app.recipe_links.autolink_new_case(cid)
    m = svc.load()
    assert all(c.test_recipe_id == pt.CHIT_COMBO_ID for c in m.cases if c.case_id in ("my_cond", "my_cond2"))

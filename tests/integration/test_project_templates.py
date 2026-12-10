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
    assert all(t.cases and t.recipe_yaml and t.package.layers for t in tpls)


@pytest.mark.parametrize("template_id", pt.TEMPLATE_IDS)
def test_create_each_template(tmp_path, template_id):
    root = tmp_path / template_id
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    m = pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test")
    assert (root / "project.json").is_file() and (root / "recipes" / f"{template_id}.yaml").is_file()
    loaded = app.project_service.load()
    assert loaded == m and loaded.default_profile == "mock_test"
    assert all(c.dataset_id is None for c in loaded.cases)
    assert json.loads((root / "project.json").read_bytes())["project_id"] == "demo"
    recipe = YamlJsonRecipeReader(LocalProjectFiles(root)).read(f"recipes/{template_id}.yaml")[0]
    assert recipe.id == template_id and recipe.execution_profile == "mock_test"
    FileProfileCatalog(root).execution(recipe.execution_profile)
    # 레시피 단계가 가리키는 케이스는 프로젝트에 모두 있다
    ids = {c.case_id for c in loaded.cases}
    assert all(set(s.cases) <= ids for s in recipe.stages)


def test_default_profile_and_unknown_template(tmp_path):
    root = tmp_path / "p"
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    m = pt.create_project(app.project_service, "bending_3point", "demo", "Demo")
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

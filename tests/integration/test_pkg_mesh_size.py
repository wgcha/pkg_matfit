"""패키지 메쉬 크기(계약 pkg-mesh-size §2·§3)가 시험 레시피에서 미리보기·확정·실행까지 이어진다. 가상 솔버(Mock)와 worker만 쓴다.
치수·하중은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application import evaluations
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.pkg_mesh import DEFAULT_PKG_MESH, PkgMesh
from tests.fixtures.combo_project import RECIPE_PATH, make_combo_project
from tests.fixtures.make_project import TRUE_PARAMS, truth_curve
from tests.integration.test_agent_tools_method import _err, _file, _ok, _patch_args, world  # noqa: F401 - world는 fixture

COARSE = PkgMesh(target_size_x_mm=0.5, target_size_y_mm=1.0, min_elements_per_layer=1)
CASES = ("bend_a_front", "bend_a_rear")


@pytest.fixture
def combo(tmp_path):
    fx = make_combo_project(tmp_path, rig=False)
    return fx, fx.app()


def _method(app):
    return app.bend_recipes.method("bend_std")


def _states(app) -> dict[str, str]:
    return {s.package_id: s.state for s in app.recipe_links.combo_table("bend")}


def _confirm(app, *pkgs):
    res = app.recipe_links.confirm_combos("bend", "bend_std", list(pkgs))
    assert all(r.error is None for r in res), [r.error for r in res]
    return res


def _layer_elements(preview) -> int:
    layers = {p.part_id for p in preview.mesh.parts if p.role == "layer"}
    return sum(p in layers for p in preview.mesh.element_part_ids.tolist())


def test_element_choice_reaches_cases_and_setup(combo):
    """요소 계산 방식(계약 bend-deck-elements §2): 저장 → 케이스 → 시험 설정(덱), 기본값이면 파일에 남지 않고 재확정도 없다."""
    fx, app = combo
    first = _confirm(app, "pkg_a", "pkg_b")
    [path] = [p for p in fx.root.rglob("method.json") if "bend_std" in p.parts]
    assert "pkg_element" not in path.read_text("utf-8") and set(_states(app).values()) == {"확정"}
    app.recipe_links.save_method("bend", replace(_method(app), pkg_element="one_point"))
    case = app.project_service.load().case("bend_a_front")
    assert case.pkg_element == "one_point" and app.registry.get("test", case.test_id).setup(case).pkg_element == "one_point"
    assert set(_states(app).values()) == {"재확정 필요"}
    again = _confirm(app, "pkg_a", "pkg_b")
    assert {r.snapshot.recipe_hash for r in again}.isdisjoint({r.snapshot.recipe_hash for r in first})
    app.recipe_links.save_method("bend", replace(_method(app), pkg_element="full"))
    assert "pkg_element" not in path.read_text("utf-8")


def test_saved_size_reaches_cases_preview_and_confirmation(combo):
    fx, app = combo
    first = _confirm(app, "pkg_a", "pkg_b")
    before = _layer_elements(app.bend_recipes.preview_combo("bend_std", "pkg_a", keys=["front"])[0])
    [path] = [p for p in fx.root.rglob("method.json") if "bend_std" in p.parts]
    assert "pkg_mesh" not in path.read_text("utf-8")

    done = app.recipe_links.save_method("bend", replace(_method(app), pkg_mesh=COARSE))
    assert set(done) == set(CASES)
    project = app.project_service.load()
    assert all(project.case(c).pkg_mesh == COARSE for c in CASES)
    assert set(_states(app).values()) == {"재확정 필요"}
    assert set(app.recipe_links.stale_cases("bend")) == set(CASES)
    after = _layer_elements(app.bend_recipes.preview_combo("bend_std", "pkg_a", keys=["front"])[0])
    assert (before, after) == (56 * 4 * 5, 28 * 2 * 5)

    again = _confirm(app, "pkg_a", "pkg_b")
    assert {r.snapshot.pkg_mesh for r in again} == {COARSE}
    assert not {r.snapshot.recipe_hash for r in first} & {r.snapshot.recipe_hash for r in again}
    assert set(_states(app).values()) == {"확정"} and not app.recipe_links.stale_cases("bend")

    # 처음 크기로 되돌리면(칸에 메쉬 설정과 같은 값을 넣어도) 처음 확정과 같은 해시
    app.recipe_links.save_method("bend", replace(_method(app), pkg_mesh=PkgMesh(0.25, 0.5, 0.1, 2, 20.0)))
    assert _method(app).pkg_mesh == DEFAULT_PKG_MESH
    back = _confirm(app, "pkg_a", "pkg_b")
    assert [r.snapshot.recipe_hash for r in back] == [r.snapshot.recipe_hash for r in first]


def test_run_is_blocked_until_reconfirmed_and_then_uses_the_size(combo, monkeypatch):
    _fx, app = combo
    _confirm(app, "pkg_a")
    ps = app.project_service
    m = ps.load()
    params = m.baseline.merged(ParameterSet.of({k: v for k, v in TRUE_PARAMS.items() if k != "emc.dynamic_e"}))
    for cid in CASES:
        c = truth_curve(app, m.package("pkg_a"), m.case(cid), params)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None, synthetic=True,
                            label=f"r{i}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(cid, reps, BandSpec())  # noqa: SLF001 - 시험 보조(3단계 데이터 등록과 같은 저장)
    assert not [i for i in app.run_service.validate_recipe(RECIPE_PATH) if i.severity == "error"]

    app.recipe_links.save_method("bend", replace(_method(app), pkg_mesh=COARSE))
    errs = [i.message for i in app.run_service.validate_recipe(RECIPE_PATH) if i.severity == "error"]
    assert any("패키지 메쉬 크기" in e for e in errs), errs
    with pytest.raises(MatfitError):
        app.run_service.submit(RunRequest("recipe", RECIPE_PATH))

    _confirm(app, "pkg_a")
    used = []
    real = evaluations.mesh_hexa
    monkeypatch.setattr(evaluations, "mesh_hexa", lambda geo, spec: used.append(spec) or real(geo, spec))
    run_id = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    assert used and {(s.target_size_x_mm, s.target_size_y_mm, s.max_size_z_mm, s.min_elements_per_layer)
                     for s in used} == {(0.5, 1.0, 0.1, 1)}


def test_wrong_or_huge_sizes_are_refused(combo):
    _fx, app = combo
    with pytest.raises(MatfitError) as e:
        app.recipe_links.save_method("bend", replace(_method(app), pkg_mesh=PkgMesh(max_size_z_mm=0.0)))
    assert [i.path for i in e.value.issues] == ["pkg_mesh.max_size_z_mm"]
    assert _method(app).pkg_mesh == DEFAULT_PKG_MESH
    app.recipe_links.save_method("bend", replace(_method(app), pkg_mesh=PkgMesh(0.001, 0.05)))
    with pytest.raises(MatfitError) as e:
        app.bend_recipes.preview_combo("bend_std", "pkg_a")
    assert e.value.code == ErrorCode.INVALID_INPUT and "요소가 약" in e.value.message
    [res] = app.recipe_links.confirm_combos("bend", "bend_std", ["pkg_a"])
    assert res.error is not None and "요소가 약" in res.error.message


def test_agent_changes_the_size_but_not_the_check_limit(world):  # noqa: F811
    ctx, app, root = world
    _ok(ctx, "method_patch", _patch_args(ctx, app, "bend", ("pkg_mesh.target_size_x_mm", "0.5"),
                                         ("pkg_mesh.min_elements_per_layer", "1")))
    assert _method(app).pkg_mesh == PkgMesh(target_size_x_mm=0.5, min_elements_per_layer=1)
    before = _file(root, "bend").read_bytes()
    for path, value in (("pkg_mesh.max_aspect_ratio", "500"), ("pkg_mesh.max_size_z_mm", "99")):
        assert _err(ctx, "method_patch", _patch_args(ctx, app, "bend", (path, value)))["code"] == "INVALID_INPUT"
    assert _file(root, "bend").read_bytes() == before

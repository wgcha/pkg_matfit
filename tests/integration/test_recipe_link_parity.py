"""시험 레시피 연결 공통화(RecipeLink) 전후 동일성: 템플릿 3종(3점 굽힘, 표준 2단계, CHIT)의 컴파일 계획 해시,
레시피 해시, 재확정(stale) 결과·사유, 3·4번 레시피 상태 글, 컴파일 오류·경고, 연결 오류 글, 종료 시간이
공통화 전(부모 브랜치 refactor/test-kind, 지금은 main 병합분 포함 ac86df2)에서 잰 값
(`tests/fixtures/recipe_link_parity.json`)과 같다. 처음 값은 8578713에서 쟀고, main의 탐색 범위 자동(stage14: 계획
SearchSpace에 초기값·log·출처·kinds 기록, 템플릿 고정 범위 제거)이 들어와 recipe 모드 plan_hash·plan_digest만
바뀌어 ac86df2(공통화 전 코드)에서 다시 쟀다. 나머지 값(레시피 해시·연결·stale·상태 글·오류·종료 시간)은 그대로다.
이슈 88(충격 자동 종료 시간 = 1.5 × 시험 길이 + 간극/v, CHIT 템플릿 목적함수 impact_curve_damage_v2)로 CHIT 템플릿 2종의
종료 시간과 plan_hash·plan_digest만 바뀌어 다시 쟀다(그 밖의 값은 그대로).

관측은 공통화 전에도 있던 공개 경로(`ProjectService.link_*`, `BendRecipeService.stale`, `RigRecipeService.stale_cases`,
`RunService.validate_recipe`·`_compile`, `recipe_status`)만 쓴다. 기대값 파일은 `python -m tests.integration.
test_recipe_link_parity <출력.json>`으로 다시 만든다(공통화 전 커밋에서 잰 값을 바꾸지 말 것).

`plan_hash`는 CHIT 메쉬 지문·품질 실수처럼 플랫폼마다 마지막 자리가 다를 수 있는 값을 담는다(`test_mock_chit`의
Linux 전용 실패와 같은 이유). 그래서 정확한 `plan_hash`는 기대값을 잰 플랫폼에서만 비교하고, 어디서나 그 값을 뺀
계획 지문(`plan_digest`: 메쉬 지문·model.k sha·메쉬 검사 제외, 실수 유효숫자 9자리)을 비교한다.
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application import bend_recipes as br
from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from tests.fixtures.make_project import FakeClock, Sleeper
from tests.fixtures.v1_template import V1_CHIT_RECIPE_ID, add_v1_chit_examples, create_v1_template

EXPECTED_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "recipe_link_parity.json"
TEMPLATES = ("bending_3point", "standard_2stage", "chit_impact")
_UNSTABLE = {"mesh_fingerprint", "model_sha256", "mesh_checks"}


def _stable(v):  # noqa: ANN001, ANN202
    if isinstance(v, dict):
        return {k: _stable(x) for k, x in v.items() if k not in _UNSTABLE}
    if isinstance(v, list):
        return [_stable(x) for x in v]
    if isinstance(v, float):
        return float(f"{v:.9g}")
    return v


def _plan(app, rel: str, mode: str = "recipe") -> dict:  # noqa: ANN001
    plan = app.run_service._compile(RunRequest(mode, rel, lsdyna_verify=False))[3]  # noqa: SLF001
    return {"plan_hash": plan.plan_hash(), "plan_digest": content_hash(_stable(to_jsonable(plan))),
            "rig_recipes": [r.recipe_hash for r in plan.rig_recipes],
            "links": [[c.case_id, c.test_recipe_hash, c.bend_recipe_hash, c.orientation]
                      for st in plan.stages for c in st.cases]}


def _issues(app, rel: str) -> list[list[str]]:  # noqa: ANN001
    return sorted([i.severity, i.path, i.message] for i in app.run_service.validate_recipe(rel, None, False))


def _stale(app) -> dict:  # noqa: ANN001
    return {"bend": app.bend_recipes.stale(), "rig": list(app.rig_recipes.stale_cases())}


def _status(app) -> dict[str, str]:  # noqa: ANN001
    from ap_pkg_matfit.ui.pages.recipe_steps import recipe_status

    stale = set(app.bend_recipes.stale()) | set(app.rig_recipes.stale_cases())
    return {c.case_id: recipe_status(c, stale) for c in app.project_service.load().cases}


def _error(fn) -> str:  # noqa: ANN001
    try:
        fn()
    except MatfitError as e:
        return f"{e.code.value}: {e.message}"
    return "ok"


def _curves(x_kind: AxisKind) -> list[CurveSeries]:
    """정확히 같은 반복 2개(밴드 표준편차 0): 데이터셋 메타가 플랫폼과 무관하게 같은 바이트가 된다."""
    i = np.arange(21, dtype=np.float64)
    if x_kind == AxisKind.DISPLACEMENT:
        x, y, unit = i * 0.0625, i * 2.5, "mm"
    else:
        x, y, unit = i * 1.25e-5, np.minimum(i, 20 - i) * 4.0, "s"
    return [CurveSeries(x, y, x_kind, AxisKind.FORCE, unit, "N", source_sha256=None, synthetic=True,
                        label=f"r{k:02d}") for k in (1, 2)]


def _datasets(app) -> None:  # noqa: ANN001
    ps = app.project_service
    for c in ps.load().cases:
        kind = AxisKind.TIME if c.test_id.startswith("impact.") else AxisKind.DISPLACEMENT
        ps._register_dataset(c.case_id, _curves(kind), BandSpec())  # noqa: SLF001 - 시험 보조


def _thicker(app) -> None:  # noqa: ANN001
    ps = app.project_service
    pkg = ps.load().packages[0]
    la = pkg.layers[0]
    ps.update_package(replace(pkg, layers=(replace(la, thickness_mm=la.thickness_mm * 1.5),) + pkg.layers[1:]))


def _set_load(app, case_id: str, **kv) -> None:  # noqa: ANN001, ANN003
    ps = app.project_service
    c = ps.load().case(case_id)
    ps.update_case(replace(c, load=tuple(sorted({**dict(c.load), **kv}.items()))))


def _bend(app, rel: str, ids: tuple[str, ...]) -> dict:  # noqa: ANN001
    """굽힘 레시피 확정·연결, 하중 변경(재확정 불필요), 연결 해제, 예전(하중 포함) 해시 호환."""
    ps, out = app.project_service, {}
    r = app.bend_recipes.confirm("bend_std", rel, ids)
    ps.link_bend_recipe(ids, "bend_std", r.recipe_hash)
    out["bend_hash"] = r.recipe_hash
    _set_load(app, ids[0], velocity=50.0)
    out["after_load"] = {"stale": _stale(app), "status": _status(app)}
    out["unknown_case"] = _error(lambda: ps.link_bend_recipe(["no_such_case"], "bend_std"))
    ps.link_bend_recipe([ids[1]], None)
    out["unlinked"] = {"status": _status(app), "issues": _issues(app, rel)}
    ps.link_bend_recipe([ids[1]], "bend_std")
    with pytest.MonkeyPatch.context() as mp:   # 예전 해시: 확정 때 setup_hash가 하중을 넣던 방식(PR 60 호환 경로)
        mp.setattr(br, "setup_hash", br.legacy_setup_hash)
        old = app.bend_recipes.confirm("bend_legacy", rel, ids[:1])
    ps.link_bend_recipe(ids[:1], "bend_legacy", old.recipe_hash)
    _set_load(app, ids[0], velocity=40.0)
    out["legacy"] = {"hash": old.recipe_hash, "stale": _stale(app), "status": _status(app)}
    ps.link_bend_recipe(ids[:1], "bend_std", r.recipe_hash)
    return out


def _study_issues(app, case_id: str) -> list[list[str]]:  # noqa: ANN001
    """S9 설계안 비교 검사(시험 레시피 연결 확인)."""
    from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant

    m = app.project_service.load()
    c = m.case(case_id)
    spec = DesignStudySpec("s1", c.test_id, (case_id,), m.packages[0].package_id, "aligned_hexa_v1",
                           (DesignVariant("v1", ()),), ("peak_force",))
    try:
        app.virtual_test_service._validate(spec, app.profile_catalog.execution("mock_test"), m)  # noqa: SLF001
    except MatfitError as e:
        return sorted([i.path, i.message] for i in e.issues)
    return []


def _mutations(app, rel: str, bend_ids: tuple[str, ...], chit: bool) -> dict:  # noqa: ANN001
    ps, out = app.project_service, {}
    if bend_ids:
        ps.set_jig_overrides([bend_ids[0]], {"support_span_mm": 9.0})
        out["jig"] = {"stale": _stale(app), "status": _status(app), "issues": _issues(app, rel)}
        ps.set_jig_overrides([bend_ids[0]], {})
    if chit:
        c = next(c for c in ps.load().cases if c.test_id == "impact.chit@1")
        r = app.rig_recipes.confirmed(c.test_recipe_id, c.test_recipe_hash)
        rec = app.rigs.get(r.rig.rig_id)
        force = replace(rec.config.interface.force, contact="tip", entity_id=0, section_plane=())
        app.rigs.set_interface(rec.model.rig_id, replace(rec.config.interface, force=force))
        out["rig"] = {"stale": _stale(app), "status": _status(app), "issues": _issues(app, rel)}
        app.rigs.set_interface(rec.model.rig_id, rec.config.interface)
        out["rig_restored"] = _stale(app)
        out["missing_in_plan"] = _error(lambda: ModelBuilder(
            app.registry, ps.load().package(r.package.package_id),
            FileProfileCatalog(app.project_root).mesh("aligned_hexa_v1"), {}).build(c))
        out["wrong_kind_rig"] = _error(lambda: ps.link_rig_recipe([bend_ids[0]] if bend_ids else ["x"], r.recipe_id))
        if bend_ids:
            out["wrong_kind_bend"] = _error(lambda: ps.link_bend_recipe([c.case_id], "bend_std"))
        out["end_time"] = float(f"{ps.apply_auto_end_time(c.case_id):.12g}")
        out["no_rig_recipe"] = _error(lambda: ps.link_rig_recipe([c.case_id], "nope"))
        out["study_linked"] = _study_issues(app, c.case_id)
        ps.update_case(replace(ps.load().case(c.case_id), test_recipe_id=None, test_recipe_hash=None))
        out["study_unlinked"] = _study_issues(app, c.case_id)
        out["unlinked_status"] = _status(app)
        ps.link_rig_recipe([c.case_id], r.recipe_id, r.recipe_hash)
    _thicker(app)
    out["pkg"] = {"stale": _stale(app), "status": _status(app), "issues": _issues(app, rel)}
    return out


def observe(template_id: str, tmp: Path) -> dict:
    app = build_app(tmp / template_id, "mock_test",
                    AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    ps = app.project_service
    create_v1_template(app, template_id)
    chit = template_id in ("standard_2stage", "chit_impact")
    if chit:
        add_v1_chit_examples(ps)
    _datasets(app)
    rel = f"recipes/{template_id}.yaml"
    bend_ids = tuple(c.case_id for c in ps.load().cases if c.test_id.startswith("bending."))
    out: dict = {"initial": {"stale": _stale(app), "status": _status(app)}}
    if bend_ids:
        out["bend"] = _bend(app, rel, bend_ids)
    out["linked"] = {"stale": _stale(app), "status": _status(app), "issues": _issues(app, rel),
                     "recipe": _plan(app, rel), "model_only": _plan(app, rel, "model_only")}
    if chit:   # 앞 방향 레시피를 확정해 한 케이스에 연결: 방향·종료 시간이 레시피를 따른다
        r0 = app.rig_recipes.confirmed(V1_CHIT_RECIPE_ID)
        d = app.rig_recipes.new_draft("chit_front_comp", r0.rig.rig_id, r0.package.package_id, "compression", "front")
        app.rig_recipes.save_draft(d)
        r = app.rig_recipes.confirm("chit_front_comp")
        ps.link_rig_recipe([pt.CHIT_CASE_IDS[0]], r.recipe_id, r.recipe_hash)
        c = ps.load().case(pt.CHIT_CASE_IDS[0])
        out["front"] = {"hash": r.recipe_hash, "orientation": c.orientation,
                        "end_time": float(f"{dict(c.load)['end_time']:.12g}"), "status": _status(app),
                        "recipe": _plan(app, rel)}
        ps.link_rig_recipe([pt.CHIT_CASE_IDS[0]], V1_CHIT_RECIPE_ID)
    out["mutations"] = _mutations(app, rel, bend_ids, chit)
    return json.loads(json.dumps(out, ensure_ascii=False))


def _without_exact_hashes(v):  # noqa: ANN001, ANN202
    if isinstance(v, dict):
        return {k: _without_exact_hashes(x) for k, x in v.items() if k != "plan_hash"}
    if isinstance(v, list):
        return [_without_exact_hashes(x) for x in v]
    return v


def _plan_hashes(v, path: str = "") -> dict[str, str]:  # noqa: ANN001
    if isinstance(v, dict):
        out = {f"{path}/plan_hash": v["plan_hash"]} if "plan_hash" in v else {}
        for k, x in v.items():
            out.update(_plan_hashes(x, f"{path}/{k}"))
        return out
    return {}


@pytest.fixture(scope="module")
def expected() -> dict:
    return json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("template_id", TEMPLATES)
def test_template_same_as_before_recipe_link(template_id, tmp_path, expected):
    got = observe(template_id, tmp_path)
    want = expected["templates"][template_id]
    assert _without_exact_hashes(got) == _without_exact_hashes(want)
    if sys.platform == expected["platform"]:      # 정확한 plan_hash는 기대값을 잰 플랫폼에서만(모듈 설명)
        assert _plan_hashes(got) == _plan_hashes(want)


if __name__ == "__main__":     # 기대값 다시 재기(공통화 전 커밋에서만)
    import os
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        os.environ["APPDATA"] = str(Path(d) / "_appdata")          # conftest와 같이 사용자 설정·머신 프로필 격리
        os.environ["AP_PKG_MATFIT_SETTINGS"] = str(Path(d) / "user_settings.json")
        os.environ.pop("AP_PKG_MATFIT_MACHINE_PROFILE", None)
        data = {"platform": sys.platform, "templates": {t: observe(t, Path(d)) for t in TEMPLATES}}
    Path(sys.argv[1]).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                 encoding="utf-8")

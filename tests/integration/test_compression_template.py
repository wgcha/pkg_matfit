"""압축 템플릿 `compression_static`(계약 stage29-compression §10): 만들자마자 실행할 수 있는가, 한 단계가 예시 값을 되찾는가,
화면 서비스로 발행까지 가는가. 치수·재료 값은 교과서 예시값(알루미늄), 솔버는 Mock이다."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.approval_service import ApprovalDecision, make_decision_id
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC
from tests.fixtures.make_project import FakeClock, Sleeper

TID = "compression_static"
RECIPE = f"recipes/{TID}.yaml"
COMBO = f"{pt.COMPRESSION_METHOD_ID}--cyl_demo"
ANSWER = {f"al.{k}": v for k, v in pt.COMPRESSION_EXAMPLE_VALUES.items()}
TOLERANCE = {"al.sigma_y": 0.05, "al.etan": 0.3}     # 5% 변형률까지라 경화 기울기는 약하게 정해진다(계약 §10 되찾기 표)


def _open(root: Path) -> App:
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> Path:  # noqa: ANN001
    """실제 솔버 프로필을 고른 채 만든 템플릿 프로젝트(GUI의 기본 상태). 가상 데이터라 Mock 실행 설정이 기본이 된다."""
    base = tmp_path_factory.mktemp("compression_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        app = _open(base / "p")
        pt.create_project(app.project_service, TID, "demo", "Demo", "local_dyna", links=app.recipe_links)
    return base / "p"


@pytest.fixture()
def root(made, tmp_path) -> Path:  # noqa: ANN001
    return Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime")))


def _locked(root: Path, rid: str) -> dict[str, float]:
    lock = root / "runs" / rid / "results" / "stage1" / "locked_material.json"
    return dict(json.loads(lock.read_text(encoding="utf-8"))["values"]["values"])


# ---------------------------------------------------------------- 만든 상태

def test_everything_is_in_place(root):
    app = _open(root)
    m = app.project_service.load()
    [pkg] = m.packages
    assert (pkg.package_id, pkg.kind, pkg.compression.shape) == ("cyl_demo", "compression", "cylinder")
    assert m.default_profile == pt.COMPRESSION_PROFILE and m.bounds_auto and m.search_bounds == ()
    # 준정적 케이스 하나에 데이터, 충격 케이스는 하중만(계획에는 없다). 둘 다 같은 확정 레시피를 쓴다
    assert {c.case_id: (c.test_id, c.test_recipe_id, c.role) for c in m.cases} == {
        "cyl_1": (COMPRESSION_STATIC.test_id, COMBO, "fit"), "cyl_impact": (COMPRESSION_IMPACT.test_id, COMBO, "fit")}
    assert [s.state for s in app.recipe_links.combo_table("compression")] == ["확정"]
    [(case_id, end)] = pt._COMP_CURVES                                                               # noqa: SLF001
    obs = app.project_service.observation(case_id)
    assert obs.target.synthetic and obs.target.x[-1] == pytest.approx(end, rel=0.03)
    assert app.project_service.load().case("cyl_impact").dataset_id is None
    assert app.project_service.refresh_auto_end_times(["cyl_1"]) == ()                                # 하중이 이미 맞다


def test_the_recipe_passes_the_checks_and_has_one_stage(root):
    app = _open(root)
    issues = app.run_service.validate_recipe(RECIPE, None)
    assert [i for i in issues if i.severity == "error"] == [], issues
    plan, profile, _w = app.run_service.compile_plan(RECIPE)
    assert profile.profile_id == "mock_test" and [s.stage_id for s in plan.stages] == ["compression_fit"]
    [stage] = plan.stages
    assert (stage.search.keys, tuple(c.case_id for c in stage.cases), stage.max_evaluations) == (tuple(ANSWER), ("cyl_1",), 60)


# ---------------------------------------------------------------- 되찾기

def test_the_stage_finds_the_example_values_and_publishes(root):
    app = _open(root)
    rid = app.run_service.submit(RunRequest("recipe", RECIPE))
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    found = _locked(root, rid)
    for key, answer in ANSWER.items():
        assert found[key] == pytest.approx(answer, rel=TOLERANCE[key]), (key, found[key])
    now = "2026-12-31T00:00:00.000000Z"
    did = make_decision_id(now, {"run_id": rid, "verdict": "approved", "reviewer": "eng.kim"})
    app.approval_service.record(rid, ApprovalDecision(did, rid, "manual", "approved", "eng.kim", now, "검토 완료",
                                                      app.approval_service.frozen_result_hash(rid)))
    app.publish_service.publish(rid, archive=False)
    card = (root / "runs" / rid / "publish" / "material.k").read_text(encoding="utf-8")
    assert "*MAT_PIECEWISE_LINEAR_PLASTICITY" in card and (root / "runs" / rid / "publish" / "report.html").is_file()

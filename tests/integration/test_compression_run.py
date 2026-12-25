"""압축 시험의 실행 연결(계약 stage29-compression §5.3·§6·D11·D13·D15): 데이터 끝 변위에서 정하는 종료 시간, 위 평판 질량,
계획에 실리는 확정본, 실행 전 하중 검사, PKG와 섞인 계획의 거절, GPU 안내, 세 모양을 한 단계에서 피팅해 합격·결과 확정·발행까지.

치수·재료 값은 교과서 예시값(알루미늄)이고 측정 데이터는 Mock 해석식으로 만든 가상 데이터다. 솔버는 Mock."""
from __future__ import annotations

import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.domain.compression_case import GPU_NOTE
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import COMPRESSION_ONLY_MSG, MIXED_SPECIMEN_MSG
from ap_pkg_matfit.domain.specimens import CaseSpec
from tests.fixtures.approval_helpers import decision
from tests.fixtures.compression import (
    BOX, CASES, CYL, FRU, METHOD, RECIPE, SPECIMENS, TRUTH, CompressionProject, add_line_dataset, add_measured_dataset,
    compression_registered, make_compression_project, measured, write_compression_recipe,
)
from tests.fixtures.make_project import submit_and_run

FAKE = str(Path(__file__).resolve().parents[1] / "fixtures" / "fake_lsdyna.py")
FITTED = tuple(TRUTH)
STAGE = "results/stage1"


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


def _open(root: Path) -> SimpleNamespace:
    fx = CompressionProject(root)
    app = fx.app()
    return SimpleNamespace(root=root, fx=fx, app=app, ps=app.project_service, links=app.recipe_links,
                           svc=app.recipe_links.service("compression"), runs=app.run_service)


@pytest.fixture(scope="module")
def template(tmp_path_factory):  # noqa: ANN001, ANN201
    """세 시편을 확정하고 가상 측정 데이터를 붙인 프로젝트. 처음 값은 참값의 1.1배, 탐색 범위는 0.9 ~ 1.1배."""
    base = tmp_path_factory.mktemp("compression_run_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, app = make_compression_project(base, datasets=False)
        app.project_service.update_baseline({k: 1.1 * v for k, v in TRUTH.items()})
        app.project_service.set_search_bounds([(k, 0.9 * v, 1.1 * v) for k, v in TRUTH.items()])
        for cid, (package_id, end_mm) in CASES.items():
            add_measured_dataset(app, cid, end_mm, package_id)
        write_compression_recipe(fx.root, evaluations=6, batch=3)
    return fx.root


def _copy(template: Path, to: Path) -> Path:
    shutil.copytree(template, to, ignore=shutil.ignore_patterns(".runtime"))
    return to


@pytest.fixture()
def env(template, tmp_path):  # noqa: ANN001, ANN201
    return _open(_copy(template, tmp_path / "compression"))


def add_check_case(env) -> None:  # noqa: ANN001
    """검증 역할 케이스 하나(원기둥, 끝 변위만 다르다)."""
    env.ps.add_case(replace(env.svc.case_for_condition(METHOD, "cyl_2", f"spec_{CYL}"), role="validation"),
                    join_stages=False)
    assert env.links.confirm_combos("compression", METHOD, (CYL,))[0].error is None
    add_measured_dataset(env.app, "cyl_2", 0.4, CYL)


@pytest.fixture(scope="module")
def published(template, tmp_path_factory):  # noqa: ANN001, ANN201
    """위 평판 질량을 넣은 직육면체 + 검증 케이스: 합격 → 결과 확정 → 승인 → 발행까지 마친 실행 하나(여러 시험이 읽기만 한다)."""
    base = tmp_path_factory.mktemp("compression_run_done")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        e = _open(_copy(template, base / "compression"))
        e.ps.set_case_loads([f"{BOX}_1"], mass=1.0e-3)
        add_check_case(e)                                         # 뒤 단계가 있어야 결과 확정을 기다린다
        write_compression_recipe(e.root, evaluations=6, batch=3, lock_confirmation="manual")
        rid = submit_and_run(e.app, RECIPE)
        waiting = e.runs.status(rid).status
        e.runs.confirm_lock(rid, "compression_fit", "kim", "ok")
        assert e.app.worker.run_once() == rid
        done = e.runs.status(rid).status
        e.app.approval_service.record(rid, decision(e.app, rid, "approved", e.fx.clock))
        manifest = e.app.publish_service.publish(rid, archive=False)
        yield SimpleNamespace(**vars(e), rid=rid, run=e.root / "runs" / rid, waiting=waiting, done=done, manifest=manifest)


def rejected(fn, *args, **kw) -> MatfitError:  # noqa: ANN001, ANN002, ANN003
    with pytest.raises(MatfitError) as e:
        fn(*args, **kw)
    return e.value


def load_now(env, case_id: str):  # noqa: ANN001, ANN201
    return SimpleNamespace(**dict(env.ps.load().case(case_id).load))


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def decks(run: Path) -> dict[str, dict]:
    """작업 폴더의 덱 내용 {작업 ID: payload}."""
    return {p.parents[1].name: read(p) for p in sorted((run / "jobs").glob("*/attempt-*/deck.json"))}


def register(env, case_id: str, end_mm: float) -> None:  # noqa: ANN001
    """끝 변위만 뜻이 있는 직선 데이터를 다시 등록하고 종료 시간을 맞춘다."""
    x = np.linspace(0.0, end_mm, 21)
    env.ps._register_dataset(case_id, [CurveSeries(x, x * 1.0e4, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N",  # noqa: SLF001
                                                   source_sha256=None, synthetic=True)], BandSpec())
    env.ps.apply_auto_end_time(case_id)


# ---------------------------------------------------------------- 하중(D11·D15)

def test_end_time_is_the_end_of_the_data_over_the_velocity(env):
    for cid, (_package_id, end_mm) in CASES.items():
        got = load_now(env, cid)
        assert (got.velocity, got.end_time) == pytest.approx((100.0, end_mm / 100.0), rel=1e-12)
    # 속도는 사람이 정하고(데이터에서 정하지 않는다) 종료 시간이 따라온다
    env.ps.set_case_loads(["cyl_1"], velocity=50.0)
    assert (load_now(env, "cyl_1").velocity, load_now(env, "cyl_1").end_time) == pytest.approx((50.0, 0.01))
    # 사람이 정한 종료 시간은 속도를 바꾸지 않는다
    env.ps.set_end_time("cyl_1", 0.02)
    assert (load_now(env, "cyl_1").velocity, load_now(env, "cyl_1").end_time) == (50.0, 0.02)
    assert env.ps.auto_end_time("cyl_1") == pytest.approx(0.01)
    env.ps.set_end_time("cyl_1", None)
    assert load_now(env, "cyl_1").end_time == pytest.approx(0.01)


def test_top_platen_mass_is_kept_in_the_case(env):
    before = env.ps.load()
    env.ps.set_case_loads([f"{BOX}_1"], mass=1.0e-3)
    after = dict(env.ps.load().case(f"{BOX}_1").load)
    assert after.pop("mass") == 1.0e-3 and after == dict(before.case(f"{BOX}_1").load)
    assert rejected(env.ps.set_case_loads, [f"{BOX}_1"], mass=-1.0).code is ErrorCode.INVALID_INPUT
    assert dict(env.ps.load().case(f"{BOX}_1").load)["mass"] == 1.0e-3
    env.runs.compile_plan(RECIPE)                                                 # 질량이 있어도 계획은 그대로 선다


def test_hand_edited_project_with_a_wrong_mass_is_stopped(env):
    """저장 파일을 손으로 고쳐 질량이 0이 된 케이스: 플러그인 검사가 실행 전에 막는다."""
    m = env.ps.load()
    case = m.case("cyl_1")
    env.ps.save(replace(m, cases=tuple(replace(c, load=(*c.load, ("mass", 0.0))) if c is case else c for c in m.cases)))
    err = rejected(env.runs.compile_plan, RECIPE)
    assert any("위 평판 질량은 0보다 커야 합니다" in i.message for i in err.issues), err.issues


# ---------------------------------------------------------------- 계획 점검

def test_plan_carries_every_confirmed_specimen(env):
    plan, _profile, warnings = env.runs.compile_plan(RECIPE)
    m = env.ps.load()
    want = sorted((m.case(c).test_recipe_hash, m.case(c).test_recipe_id, p) for c, (p, _end) in CASES.items())
    assert [(r.recipe_hash, r.recipe_id, r.package.package_id) for r in plan.compression_recipes] == want  # 해시 순
    assert plan.package.package_id == CYL and plan.tape_recipes == () and warnings == ()
    # 계획의 시편을 다른 압축 시편으로 바꿔도 케이스 형상은 확정본의 것이다
    write_compression_recipe(env.root, evaluations=6, batch=3, package=FRU)
    other, _profile, _w = env.runs.compile_plan(RECIPE)
    assert other.package.package_id == FRU and other.compression_recipes == plan.compression_recipes


def test_fast_loading_is_warned_before_the_run(env):
    env.ps.set_case_loads(["cyl_1"], velocity=5000.0)
    _plan, _profile, warnings = env.runs.compile_plan(RECIPE)
    assert [(w.path, w.message) for w in warnings] == [(
        "cases.cyl_1.load.velocity",
        "케이스 cyl_1: 누르는 시간이 시편이 떨리는 주기의 50배보다 짧아 관성 하중이 섞입니다 — 속도를 낮추세요")]


def test_large_reduction_is_warned_and_too_large_is_stopped(env):
    register(env, "cyl_1", 6.0)                                   # 높이 10 mm의 60 %: 옆면이 평판에 닿기 시작한다
    _plan, _profile, warnings = env.runs.compile_plan(RECIPE)
    assert any(w.path == "cases.cyl_1.load.end_time" and "옆면이 평판에 접혀 닿기 시작합니다" in w.message
               for w in warnings), warnings
    register(env, "cyl_1", 8.0)                                   # 70 %를 넘는다
    err = rejected(env.runs.compile_plan, RECIPE)
    found = [i for i in err.issues if i.path == "cases.cyl_1.load.end_time"]
    assert len(found) == 1 and "끝 변위가 시편 높이의 70%를 넘습니다" in found[0].message


def test_plan_with_a_package_is_refused(env):
    """D13: 계획 하나는 PKG나 시편 하나만 해석한다. 계획의 PKG를 고르면 압축 케이스가 막히고, 압축 시편 케이스와 PKG 케이스를 함께
    넣으면 다른 검사 전에 어느 케이스가 어느 쪽인지 밝혀 막는다."""
    write_compression_recipe(env.root, evaluations=6, batch=3, package="pkg_a")
    err = rejected(env.runs.compile_plan, RECIPE)
    kinds = [i.message for i in err.issues if i.path == "package.kind"]
    assert kinds == [f"케이스 {c}(compression.static@1): {COMPRESSION_ONLY_MSG}" for c in CASES]

    env.ps.add_case(CaseSpec("bend_1", "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                             (("end_time", 1.0), ("velocity", 1.0))), join_stages=False)
    add_line_dataset(env.app, "bend_1", 1.0)
    path = env.root / write_compression_recipe(env.root, evaluations=6, batch=3)
    path.write_text(path.read_text(encoding="utf-8").replace("publish:", """  - id: bend_fit
    test: bending.3point@1
    cases: [bend_1]
    material_keys: [al.static_e]
    optimizer: {id: lhs_search@1, max_evaluations: 4, batch_size: 2}
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: compression_qualification_v1}
    outputs: {lock: bend}
publish:"""), encoding="utf-8", newline="\n")
    err = rejected(env.runs.compile_plan, RECIPE)
    assert [(i.path, i.message) for i in err.issues] == [
        ("stages", f"{MIXED_SPECIMEN_MSG} (압축 시편 케이스: {', '.join(CASES)} · PKG 케이스: bend_1)")]


def test_gpu_profile_is_told_not_refused(env, monkeypatch):
    """GPU로 푼 압축 결과는 아직 LS-DYNA와 맞춰 보지 않았다: 막지 않고 케이스마다 알린다."""
    data = {"solver_ref": "lsdyna@1", "executor": "local_process", "solver_command": [sys.executable, FAKE, "i={input}"],
            "synthetic_allowed": True, "solver_mode": "gpu"}
    machine = env.root.parent / "machine.json"
    machine.write_text(json.dumps({"execution": {"real": data}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    _plan, _profile, warnings = env.fx.app().run_service.compile_plan(RECIPE, profile_id="real", lsdyna_verify=False)
    assert [(w.path, w.message) for w in warnings] == [
        ("execution_profile.solver_mode", f"케이스 {c}: {GPU_NOTE}") for c in CASES]


def test_check_cases_are_compared_within_the_test(env):
    add_check_case(env)
    plan, _profile, _w = env.runs.compile_plan(RECIPE)
    assert [s.kind for s in plan.stages] == ["fit", "validate"]
    assert {(g.set_id, g.condition_id): {e.specimen_id for e in g.entries} for g in plan.comparison_sets} == {
        ("role.compression.static@1", "compression.static@1"): {"cyl_2"}}


# ---------------------------------------------------------------- 피팅 → 합격 → 결과 확정 → 발행

def test_three_shapes_fit_pass_lock_and_publish(published):
    assert published.waiting == RunStatus.AWAITING_LOCK and published.done == RunStatus.SUCCEEDED
    assert read(published.run / STAGE / "gate.json")["outcome"] == "passed"
    assert tuple(sorted(read(published.run / STAGE / "locked_material.json")["keys"])) == tuple(sorted(FITTED))
    assert published.manifest.status_label == "approved"
    card = (published.run / "publish" / "material.k").read_text(encoding="utf-8")
    assert "*MAT_PIECEWISE_LINEAR_PLASTICITY" in card


def test_result_keeps_the_three_metrics(published):
    best = read(published.run / STAGE / "stage_result.json")["best_evaluations"]
    assert [(ev["case_id"], ev["status"]) for ev in best] == [(c, "evaluated") for c in CASES]
    for ev in best:
        metrics = {m["name"]: m for m in ev["metrics"]}
        assert set(metrics) == {"stiffness", "max_load", "absorbed_energy"}
        assert all(m["simulated"] > 0 for m in metrics.values())


def test_curves_and_decks_of_the_three_shapes_differ(published):
    """D4 규칙이 새면 세 케이스가 계획의 시편 하나로 풀린다."""
    peaks = {ev["case_id"]: {m["name"]: m["simulated"] for m in ev["metrics"]}["max_load"]
             for ev in read(published.run / STAGE / "stage_result.json")["best_evaluations"]}
    want = {cid: measured(package_id, end)[1].max() for cid, (package_id, end) in CASES.items()}
    assert all(peaks[c] == pytest.approx(want[c], rel=0.05) for c in CASES)
    assert want["fru_1"] < want["cyl_1"]                                          # 윗면이 좁은 원뿔대가 덜 버틴다
    found = decks(published.run)
    assert {job.rpartition(".")[2] for job in found} >= {*CASES, "cyl_2"}
    for job, payload in found.items():
        package_id = job.rpartition(".")[2].partition("_")[0]                    # 케이스 ID가 <시편>_<번호>
        c = payload["compression"]
        assert c["assembly"]["specimen"]["shape"] == SPECIMENS[package_id].shape
        assert c["load"]["mass_t"] == (1.0e-3 if package_id == BOX else None)

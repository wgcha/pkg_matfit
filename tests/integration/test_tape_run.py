"""테이프 정적 시험의 실행 연결(계약 stage27c-tape-tab §4): 하중 다시 맞춤, 계획 점검, 두 시편을 한 단계에서 피팅해 합격·결과 확정·
발행까지, 두 시편이 섞이지 않는지(곡선·덱·다시 잇기·추가 탐색), 시편을 다시 확정했을 때의 옛 계획, 추정값에서 시작한 피팅.

치수·재료 값은 일반 예시값이고 측정 데이터는
계산기로 만든 가상 데이터다."""
from __future__ import annotations

import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.application._snapshot import load_plan
from ap_pkg_matfit.application.evaluations import EvaluationRunner
from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.nondefault import read_nondefault
from ap_pkg_matfit.application.run_reader import RunReader
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.energy_check import FLAG_NOTES
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import tape_package
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_case import GPU_MSG
from ap_pkg_matfit.domain.tape_identify import estimate
from ap_pkg_matfit.domain.tape_plan import ArmElastic, beam_case, plan_load
from ap_pkg_matfit.domain.tape_static import build_assembly
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import submissions, submit_and_run
from tests.fixtures.tape_static import (
    BASELINE, CASES, DCB, ENF, METHOD, RECIPE, TRUTH, TapeProject, add_measured_dataset, make_tape_project, measured,
    write_tape_recipe,
)

FAKE = str(Path(__file__).resolve().parents[1] / "fixtures" / "fake_lsdyna.py")
FITTED = ("tape.coh_g1c", "tape.coh_s0", "tape.coh_t0")         # 파괴에너지 II는 참값을 넣고 피팅하지 않는다
STAGE = "results/stage1"


def _open(root: Path) -> SimpleNamespace:
    fx = TapeProject(root)
    app = fx.app()
    return SimpleNamespace(root=root, fx=fx, app=app, ps=app.project_service, links=app.recipe_links,
                           svc=app.recipe_links.service("tape"), runs=app.run_service)


@pytest.fixture(scope="module")
def template(tmp_path_factory):  # noqa: ANN001, ANN201
    """두 시편을 확정하고 가상 측정 데이터를 붙인 프로젝트. 탐색 범위는 참값의 0.85 ~ 1.2배(적은 평가로 합격 기준을 넘게)."""
    base = tmp_path_factory.mktemp("tape_run_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, app = make_tape_project(base, datasets=False)
        app.project_service.update_baseline({**{k: 1.1 * TRUTH[k] for k in FITTED}, "tape.coh_g2c": TRUTH["tape.coh_g2c"]})
        app.project_service.set_search_bounds([(k, 0.85 * TRUTH[k], 1.2 * TRUTH[k]) for k in FITTED])
        for cid, (package_id, end_mm) in CASES.items():
            add_measured_dataset(app, cid, end_mm, package_id)
        write_tape_recipe(fx.root, keys=FITTED, evaluations=6, batch=3)
    return fx.root


def _copy(template: Path, to: Path) -> Path:
    shutil.copytree(template, to, ignore=shutil.ignore_patterns(".runtime"))
    return to


@pytest.fixture()
def env(template, tmp_path):  # noqa: ANN001, ANN201
    return _open(_copy(template, tmp_path / "tape"))


@pytest.fixture(scope="module")
def published(template, tmp_path_factory):  # noqa: ANN001, ANN201
    """합격 → 결과 확정 → 승인 → 발행까지 마친 실행 하나(여러 시험이 읽기만 한다)."""
    base = tmp_path_factory.mktemp("tape_run_done")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        e = _open(_copy(template, base / "tape"))
        add_check_cases(e)                                      # 뒤 단계가 있어야 결과 확정을 기다린다
        write_tape_recipe(e.root, keys=FITTED, evaluations=6, batch=3, lock_confirmation="manual")
        rid = submit_and_run(e.app, RECIPE)
        waiting = e.runs.status(rid).status
        e.runs.confirm_lock(rid, "tape_fit", "kim", "ok")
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


def expected_load(env, case_id: str, e_mpa: float = 7.0e4):  # noqa: ANN001, ANN201
    """시편과 데이터 끝 변위에서 바로 계산한 하중 계획."""
    package_id, end_mm = CASES[case_id]
    asm = build_assembly(env.ps.load().package(package_id).tape, env.svc.method(METHOD).jig)
    return plan_load(asm, ArmElastic(e_mpa, 0.33, 2.7e-9), end_mm)


def add_check_cases(env) -> None:  # noqa: ANN001
    """검증 역할 케이스: DCB 둘, ENF 하나(끝 변위만 다르다)."""
    for cid, (package_id, end_mm) in {"dcb_2": (DCB, 1.0), "dcb_3": (DCB, 8.0), "enf_2": (ENF, 2.0)}.items():
        env.ps.add_case(replace(env.svc.case_for_condition(METHOD, cid, f"spec_{package_id}"), role="validation"),
                        join_stages=False)
        env.links.confirm_combos("tape", METHOD, (package_id,))
        add_measured_dataset(env.app, cid, end_mm, package_id)


def edit_coupon(env, package_id: str, **changes) -> None:  # noqa: ANN001, ANN003
    m = env.ps.load()
    env.ps.update_package(tape_package(package_id, replace(m.package(package_id).tape, **changes)))


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def decks(run: Path) -> dict[str, dict]:
    """작업 폴더의 덱 내용 {작업 ID: payload}."""
    return {p.parents[1].name: read(p) for p in sorted((run / "jobs").glob("*/attempt-*/deck.json"))}


# ---------------------------------------------------------------- 하중

def test_loads_come_from_the_end_of_the_data(env):
    for cid in CASES:
        want, got = expected_load(env, cid), load_now(env, cid)
        assert (got.velocity, got.end_time) == pytest.approx((want.velocity_mm_s, want.time_s), rel=1e-12)
    # 자료를 더 길게 다시 넣으면 시간은 그대로(시편이 정한다)이고 속도만 커진다
    x = np.linspace(0.0, 20.0, 21)
    before = load_now(env, "dcb_1")
    env.ps._register_dataset("dcb_1", [CurveSeries(x, x * 5, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N",
                                                   source_sha256=None, synthetic=True)], BandSpec())  # noqa: SLF001
    env.ps.apply_auto_end_time("dcb_1")
    after = load_now(env, "dcb_1")
    assert after.end_time == before.end_time and after.velocity == pytest.approx(2 * before.velocity)


def test_end_time_set_by_a_person_only_moves_the_velocity(env):
    auto = load_now(env, "dcb_1")
    env.ps.set_end_time("dcb_1", 2 * auto.end_time)
    slow = load_now(env, "dcb_1")
    assert slow.end_time == 2 * auto.end_time and slow.velocity == pytest.approx(auto.velocity / 2)
    assert env.ps.load().case("dcb_1").end_time_manual
    assert env.ps.auto_end_time("dcb_1") == auto.end_time                     # 자동 값은 따로 물어볼 수 있다
    # 시험 레시피를 다시 연결하거나 데이터를 다시 등록해도 사람이 정한 시간은 남는다
    env.ps.apply_auto_end_time("dcb_1")
    assert load_now(env, "dcb_1") == slow
    # 직접 정한 시간은 결과 요약에 남는다
    plan, _profile, _w = env.runs.compile_plan(RECIPE)
    assert "NONDEFAULT_END_TIME:dcb_1" in env.runs.plan_flags(plan).as_dict()["flags"]
    env.ps.set_end_time("dcb_1", None)
    assert load_now(env, "dcb_1") == auto and not env.ps.load().case("dcb_1").end_time_manual


def test_velocity_cannot_be_set_directly(env):
    before = env.ps.load()
    err = rejected(env.ps.set_case_loads, ["dcb_1"], velocity=100.0)
    assert err.code == ErrorCode.INVALID_INPUT and "종료 시간을 바꾸세요" in err.message
    assert env.ps.load() == before
    env.ps.set_case_loads(["dcb_1"], dt2ms=-1e-8)                              # 다른 칸은 그대로 고칠 수 있다
    after = dict(env.ps.load().case("dcb_1").load)
    assert after.pop("dt2ms") == -1e-8 and after == dict(before.case("dcb_1").load)


def test_loads_follow_the_plate_before_a_run(env):
    """판의 탄성계수를 고치면 실행 전에 부르는 `refresh_auto_end_times`가 맞춘다. 사람이 정한 시간은 속도도 그대로 맞는다."""
    env.ps.set_end_time("enf_1", 0.05)
    old, manual = load_now(env, "dcb_1"), load_now(env, "enf_1")
    env.ps.update_baseline({"arm.static_e": 2.1e5})
    assert load_now(env, "dcb_1") == old                                       # 재료만 고친 순간에는 그대로다
    assert env.ps.refresh_auto_end_times(tuple(CASES)) == ("dcb_1",)
    want = expected_load(env, "dcb_1", 2.1e5)
    assert load_now(env, "dcb_1").end_time == pytest.approx(want.time_s) and want.time_s < old.end_time
    assert load_now(env, "enf_1") == manual
    assert env.ps.refresh_auto_end_times(tuple(CASES)) == ()


# ---------------------------------------------------------------- 계획 점검

def test_plan_carries_both_confirmed_coupons(env):
    plan, _profile, _w = env.runs.compile_plan(RECIPE)
    assert [(r.package.package_id, r.recipe_hash) for r in plan.tape_recipes] == [
        (p, env.ps.load().case(c).test_recipe_hash) for c, (p, _end) in CASES.items()]
    # 계획의 PKG를 다른 시편으로 바꿔도 케이스 형상은 확정본의 것이다
    write_tape_recipe(env.root, keys=FITTED, package=ENF)
    other, _profile, _w = env.runs.compile_plan(RECIPE)
    assert other.package.package_id == ENF and other.tape_recipes == plan.tape_recipes


@pytest.mark.parametrize("same", ["coupon", "method"])
def test_two_recipes_with_the_same_contents_run_side_by_side(env, same):
    """내용이 같고 이름만 다른 확정본 둘(치수가 같은 시편 둘, ENF 값만 바꾼 복사 방법)이 한 계획에 있으면 해시가 같다.
    둘 다 계획에 실리고, 케이스마다 자기 확정본으로 풀고, 발행과 추가 탐색까지 된다."""
    m = env.ps.load()
    if same == "coupon":
        env.ps.update_package(tape_package("dcb_b", m.package(DCB).tape))
        m = env.ps.load()
        env.ps.save(replace(m, specimens=(*m.specimens, Specimen("spec_dcb_b", "dcb_b"))))
        env.svc.set_applies_to(METHOD, (DCB, ENF, "dcb_b"))
        method, package = METHOD, "dcb_b"
    else:
        copy = env.svc.copy_method(METHOD)
        env.svc.save_method(replace(copy, jig=replace(copy.jig, enf=replace(copy.jig.enf, span_mm=90.0))))
        method, package = copy.method_id, DCB
    env.ps.add_case(env.svc.case_for_condition(method, "dcb_same", f"spec_{package}"), join_stages=False)
    assert env.links.confirm_combos("tape", method, (package,))[0].error is None
    add_measured_dataset(env.app, "dcb_same", 10.0, DCB)
    write_tape_recipe(env.root, ("dcb_1", "dcb_same"), keys=("tape.coh_g1c", "tape.coh_t0"), evaluations=3, batch=3)

    plan, _profile, _w = env.runs.compile_plan(RECIPE)
    one, other = plan.tape_recipes
    assert one.recipe_hash == other.recipe_hash
    assert [one.recipe_id, other.recipe_id] == sorted([f"{METHOD}--{DCB}", f"{method}--{package}"])
    rid = submit_and_run(env.app, RECIPE)
    assert env.runs.status(rid).status not in (RunStatus.FAILED, RunStatus.QUEUED), env.runs.status(rid)
    best = read(env.root / "runs" / rid / STAGE / "stage_result.json")["best_evaluations"]
    assert [(ev["case_id"], ev["status"]) for ev in best] == [("dcb_1", "evaluated"), ("dcb_same", "evaluated")]
    assert best[0]["metrics"] == best[1]["metrics"]                              # 같은 시편, 같은 데이터
    assert env.app.publish_service.publish(rid).files
    env.fx.clock.advance(60)
    more = env.runs.continue_run(rid, "tape_fit", 2)
    assert env.app.worker.run_once() == more and env.runs.status(more).status != RunStatus.FAILED
    reused = {e.job_id.rsplit(".", 1)[-1] for e in env.runs.events(more, 0) if e.message_code == MessageCode.JOB_REUSED}
    assert reused == {"dcb_1", "dcb_same"}


@pytest.mark.parametrize("end", [-0.1, 0.0])
def test_data_that_never_opens_the_coupon_is_stopped_before_the_run(env, end):
    """끝 변위가 0 이하면 하중을 정하지 못해 처음 값이 남는다: 실행하지 않고 컴파일이 이유와 고칠 곳을 알린다."""
    kept = load_now(env, "dcb_1")
    x = np.linspace(-6.0, end, 21)
    env.ps._register_dataset("dcb_1", [CurveSeries(x, -x * 50, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N",  # noqa: SLF001
                                                   source_sha256=None, synthetic=True)], BandSpec())
    assert "0보다 커야" in rejected(env.ps.apply_auto_end_time, "dcb_1").message
    assert load_now(env, "dcb_1") == kept
    (issue,) = rejected(env.runs.compile_plan, RECIPE).issues
    assert issue.path == "stages[0].cases[0]"
    assert issue.message.startswith(f"케이스 dcb_1: 데이터의 끝 변위가 {end:g} mm라 하중을 정할 수 없습니다")
    assert "'3. 시험 케이스·데이터'에서 'x 부호 반전'" in issue.message
    write_tape_recipe(env.root, ("enf_1",), keys=("tape.coh_s0",))                # 그 케이스를 쓰지 않는 계획은 막지 않는다
    env.runs.compile_plan(RECIPE)


def test_negative_force_is_stopped_before_the_run(env):
    """압축을 음수로 적는 장비의 데이터: 실행한 뒤 합격 기준 미달로 끝나지 않고, 컴파일이 이유와 고칠 곳을 알린다."""
    x = np.linspace(0.0, 6.0, 21)
    env.ps._register_dataset("dcb_1", [CurveSeries(x, 0.4 - x * 50, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N",  # noqa: SLF001
                                                   source_sha256=None, synthetic=True)], BandSpec())
    (issue,) = rejected(env.runs.compile_plan, RECIPE).issues
    assert issue.path == "stages[0].cases[0]" and "케이스 dcb_1: 데이터의 하중이 음수라(최대 크기 -299.6 N)" in issue.message
    assert "'3. 시험 케이스·데이터'에서 '하중 부호 반전'" in issue.message


def test_empty_fracture_energy_is_explained(env):
    env.ps.update_baseline({}, clear=("tape.coh_g2c",))
    err = rejected(env.runs.compile_plan, RECIPE)
    text = "\n".join(i.message for i in err.issues)
    assert "파괴에너지 II가 비어 있습니다 — 시편 설계 탭에서 넣으세요" in text and "파괴에너지 I과 같은 값" in text
    assert "필수 파라미터 누락" not in text


def test_law_that_cannot_hold_is_stopped_before_the_run(env):
    env.ps.update_baseline({"tape.coh_g1c": 0.001})                             # 강도에 비해 너무 작은 파괴 에너지
    env.ps.set_search_bounds([])
    write_tape_recipe(env.root, keys=("tape.coh_s0",))
    err = rejected(env.runs.compile_plan, RECIPE)
    assert any(i.path.startswith("cases.dcb_1.") and "파괴 에너지" in i.message for i in err.issues), err.issues


@pytest.mark.parametrize("gpu", [True, False])
def test_real_solver_profiles_refuse_gpu_and_mark_made_up_data(env, monkeypatch, gpu):
    """GPU 프로필은 요소 때문에 막힌다. 실제 솔버 프로필은 가상 측정 데이터를 막지 않고 예제 표시를 알리는 경고 하나를 낸다."""
    data = {"solver_ref": "lsdyna@1", "executor": "local_process", "solver_command": [sys.executable, FAKE, "i={input}"],
            "synthetic_allowed": False, **({"solver_mode": "gpu"} if gpu else {})}
    machine = env.root.parent / "machine.json"
    machine.write_text(json.dumps({"execution": {"real": data}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    runs = env.fx.app().run_service
    if gpu:
        err = rejected(runs.compile_plan, RECIPE, profile_id="real")
        assert any(GPU_MSG in i.message for i in err.issues), err.issues
        return
    plan, profile, warnings = runs.compile_plan(RECIPE, profile_id="real")
    assert profile.profile_id == "real" and plan.stages
    (mark,) = [w for w in warnings if w.path == "execution_profile"]
    assert mark.severity == "warning" and "예제 표시가 붙습니다" in mark.message


def test_check_cases_are_compared_only_within_one_kind(env):
    """검증 역할 케이스는 DCB끼리, ENF끼리만 최대 하중 순서를 견준다."""
    add_check_cases(env)
    plan, _profile, _w = env.runs.compile_plan(RECIPE)
    assert [s.kind for s in plan.stages] == ["fit", "validate"]
    assert {(g.set_id, g.condition_id): {e.specimen_id for e in g.entries} for g in plan.comparison_sets} == {
        ("role.tape.static@1/dcb", "tape.static@1"): {"dcb_2", "dcb_3"},
        ("role.tape.static@1/enf", "tape.static@1"): {"enf_2"}}


# ---------------------------------------------------------------- 피팅 → 합격 → 결과 확정 → 발행

def test_two_coupons_fit_pass_lock_and_publish(published):
    assert published.waiting == RunStatus.AWAITING_LOCK and published.done == RunStatus.SUCCEEDED
    assert read(published.run / STAGE / "gate.json")["outcome"] == "passed"
    lock = read(published.run / STAGE / "locked_material.json")
    assert tuple(sorted(lock["keys"])) == FITTED
    assert published.manifest.status_label == "approved"
    card = (published.run / "publish" / "material.k").read_text(encoding="utf-8")
    assert "*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE" in card


def test_result_keeps_the_absorbed_energy_and_no_warning(published):
    best = read(published.run / STAGE / "stage_result.json")["best_evaluations"]
    assert [ev["case_id"] for ev in best] == list(CASES)
    for ev in best:
        metrics = {m["name"]: m for m in ev["metrics"]}
        assert set(metrics) == {"stiffness", "max_load", "absorbed_energy"} and metrics["absorbed_energy"]["simulated"] > 0
        assert not set(ev.get("notes", ())) & set(FLAG_NOTES)
    report = (published.run / "publish" / "report.html").read_text(encoding="utf-8")
    assert "흡수 에너지" in report and "absorbed_energy" not in report
    assert "파괴 변위" not in report                                            # 이 시험에 없는 지표는 빈칸으로 늘어놓지 않는다
    rank = report.partition("검증 케이스 순위 비교")[2]
    assert "role.tape.static@1/dcb" in rank and "dcb_3" in rank and ">일치<" in rank


def test_report_tells_given_values_from_fitted_ones(published):
    report = (published.run / "publish" / "report.html").read_text(encoding="utf-8")
    _head, _sep, given = report.partition("피팅하지 않은 테이프 값")
    given = given.partition("</section>")[0]
    assert "입력값(이 시험으로 정하지 않음)" in given
    assert "tape.coh_g2c" in given and not any(k in given for k in FITTED)


def test_curves_and_decks_of_the_two_coupons_differ(published):
    """D4 규칙이 새면 두 케이스가 계획의 시편 하나로 풀린다."""
    peaks = {}
    for ev in read(published.run / STAGE / "stage_result.json")["best_evaluations"]:
        peaks[ev["case_id"]] = {m["name"]: m["simulated"] for m in ev["metrics"]}["max_load"]
    want = {cid: measured(package_id, end)[1].max() for cid, (package_id, end) in CASES.items()}
    assert all(peaks[c] == pytest.approx(want[c], rel=0.1) for c in CASES) and want["enf_1"] > 5 * want["dcb_1"]
    m = published.ps.load()
    found = decks(published.run)
    assert {job.rpartition(".")[2] for job in found} >= set(CASES)
    for job, payload in found.items():
        coupon = m.package(job.rpartition(".")[2].partition("_")[0]).tape      # 케이스 ID가 <시편>_<번호>
        assert payload["tape"]["coupon"]["kind"] == coupon.kind
        assert payload["tape"]["coupon"]["length_mm"] == coupon.length_mm


# ---------------------------------------------------------------- 두 시편이 섞이지 않는다

@pytest.mark.parametrize("package", [DCB, ENF])
def test_written_decks_hold_each_coupon(env, monkeypatch, package):
    """실제 덱 작성기: 계획의 PKG가 어느 시편이든 케이스마다 제 시편의 치수·하중으로 쓴다."""
    machine = env.root.parent / "machine.json"
    machine.write_text(json.dumps({"execution": {"real": {
        "solver_ref": "lsdyna@1", "executor": "local_process", "solver_command": [sys.executable, FAKE, "i={input}"],
        "synthetic_allowed": True}}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    edit_coupon(env, ENF, length_mm=env.ps.load().package(ENF).tape.length_mm + 10.0)
    assert env.links.confirm_combos("tape", METHOD, (ENF,))[0].error is None
    write_tape_recipe(env.root, keys=FITTED, package=package)
    app = env.fx.app()
    rid = app.run_service.submit(RunRequest("model_only", RECIPE, profile_id="real", case_ids=tuple(CASES)))
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    seen = {}
    m = env.ps.load()
    for folder in (env.root / "runs" / rid / "models").iterdir():
        summary, meta = read(folder / "model_summary.json"), read(folder / "deck_meta.json")
        xs = [float(line[8:24]) for line in _block((folder / "model.k").read_text(encoding="utf-8"), "*NODE")]
        seen[summary["case"]["case_id"]] = (max(xs) - min(xs), meta["tape_load"]["end_mm"], summary["package"]["package_id"])
    assert set(seen) == set(CASES)
    for cid, (package_id, end_mm) in CASES.items():
        length, end, _pkg = seen[cid]
        assert end == pytest.approx(end_mm, rel=1e-6)
        assert length == pytest.approx(m.package(package_id).tape.length_mm)
    assert seen["enf_1"][0] != pytest.approx(seen["dcb_1"][0])
    assert {c: s[2] for c, s in seen.items()} == {c: p for c, (p, _e) in CASES.items()}


def _block(text: str, keyword: str) -> list[str]:
    out, on = [], False
    for line in text.splitlines():
        if line.startswith("*"):
            on = line.strip() == keyword
        elif on and not line.startswith("$"):
            out.append(line)
    return out


def test_interrupted_run_continues_with_the_right_coupons(env):
    """작업 8개 뒤 멈춘 실행을 다시 이으면 끝난 작업은 다시 풀지 않고, 결과는 멈추지 않은 실행과 바이트까지 같다."""
    ref = submit_and_run(env.app, RECIPE)
    env.fx.clock.advance(60)
    app = env.fx.app(MockOptions(crash_after_jobs=8))
    rid = app.run_service.submit(RunRequest("recipe", RECIPE))
    with pytest.raises(InjectedCrash):
        app.worker.run_once()
    app = env.fx.app()
    app.run_service.resume(rid)
    assert app.worker.run_once() == rid
    subs = submissions(env.root, rid)
    assert len(subs) == len(set(subs))
    assert MessageCode.JOB_REUSED in [e.message_code for e in app.run_service.events(rid, 0)]
    for rel in ("stage_result.json", "evaluations.json", "gate.json"):
        assert (env.root / "runs" / rid / STAGE / rel).read_bytes() == (env.root / "runs" / ref / STAGE / rel).read_bytes(), rel


def test_reconfirmed_coupon_is_not_mixed_with_old_results(env):
    """한 시편을 고쳐 다시 확정한 뒤: 옛 실행의 동결 계획은 옛 확정본을 그대로 읽고, 추가 탐색은 고치지 않은 시편의 결과만 가져온다."""
    rid = submit_and_run(env.app, RECIPE)
    env.fx.clock.advance(60)
    queued = env.runs.submit(RunRequest("recipe", RECIPE))                     # 고치기 전에 제출하고 아직 돌지 않은 실행
    old = {r.package.package_id: r for r in load_plan(env.app.project_files, env.app.registry, None, rid,
                                                      env.runs.compile_plan(RECIPE)[0].plan_hash()).tape_recipes}
    thick = env.ps.load().package(DCB).tape.arm_thickness_mm * 1.25
    edit_coupon(env, DCB, arm_thickness_mm=thick)
    err = rejected(env.runs.compile_plan, RECIPE)                               # 다시 확정하기 전에는 새 계획이 막힌다
    assert any("dcb_1" in f"{i.path} {i.message}" for i in err.issues), err.issues
    assert env.links.confirm_combos("tape", METHOD, (DCB, ENF))[0].error is None
    new = {r.package.package_id: r for r in env.runs.compile_plan(RECIPE)[0].tape_recipes}
    assert new[DCB].recipe_hash != old[DCB].recipe_hash and new[DCB].package.tape.arm_thickness_mm == thick
    assert new[ENF] == old[ENF]
    # 옛 계획은 제출 당시의 시편으로 돈다
    assert env.app.worker.run_once() == queued
    for rel in ("stage_result.json", "evaluations.json"):
        assert (env.root / "runs" / queued / STAGE / rel).read_bytes() == (env.root / "runs" / rid / STAGE / rel).read_bytes()
    # 추가 탐색: 이전 최선 후보를 새 시편으로 다시 푼다. 가져온 작업은 ENF뿐이다
    env.fx.clock.advance(60)
    more = env.runs.continue_run(rid, "tape_fit", 3)
    assert env.app.worker.run_once() == more
    reused = [e.job_id for e in env.runs.events(more, 0) if e.message_code == MessageCode.JOB_REUSED]
    assert reused and all(j.endswith(".enf_1") for j in reused), reused
    for job, payload in decks(env.root / "runs" / more).items():
        if job.endswith(".dcb_1"):
            assert payload["tape"]["coupon"]["arm_thickness_mm"] == thick


# ---------------------------------------------------------------- 후보 실패와 품질 표시

def test_failed_candidate_tells_why(env):
    """성립하지 않는 후보는 벌점으로 처리하고, 이유를 진행 기록에 남긴다."""
    env.ps.set_search_bounds([("tape.coh_g1c", 0.05, 0.6)])                     # 강도 20 MPa면 0.2 아래는 성립하지 않는다
    env.ps.update_baseline({"tape.coh_t0": 20.0, "tape.coh_g1c": 0.4})
    write_tape_recipe(env.root, ("dcb_1",), keys=("tape.coh_g1c",), evaluations=8)
    rid = submit_and_run(env.app, RECIPE)
    failed = [e.detail for e in env.runs.events(rid, 0) if e.message_code == MessageCode.JOB_FAILED]
    assert failed and all("NUMERICAL_FAILURE" in d and "파괴 에너지" in d for d in failed), failed
    states = {c["status"] for c in read(env.root / "runs" / rid / STAGE / "stage_result.json")["candidates"]}
    assert "evaluated" in states and "not_evaluated" not in states


def test_candidate_that_peaks_too_early_tells_why(env):
    """해석은 끝났는데 초기 강성을 구할 점이 없는 후보: 이유가 후보의 메모와 진행 기록에 남는다."""
    env.ps.update_baseline({"tape.coh_t0": 4.0, "tape.coh_g1c": 0.0099})          # 간신히 성립하지만 하중이 바로 꺾인다
    env.ps.set_search_bounds([("tape.coh_g1c", 0.0095, 0.0105)])
    write_tape_recipe(env.root, ("dcb_1",), keys=("tape.coh_g1c",), evaluations=2, batch=2)
    rid = submit_and_run(env.app, RECIPE)
    found = read(env.root / "runs" / rid / STAGE / "stage_result.json")["candidates"]
    events = [(e.stage_id, e.job_id, e.detail) for e in env.runs.events(rid, 0) if e.message_code == MessageCode.METRIC_MISSING]
    assert [c["status"] for c in found] == ["not_evaluated"] * 2 and len(events) == 2, (found, events)
    for c, (stage_id, job_id, detail) in zip(found, events):
        (ev,) = c["evaluations"]
        assert detail == ev["notes"][-1] and "초기 강성을 계산할 점이 모자랍니다" in detail
        assert (stage_id, job_id) == ("tape_fit", f"{rid}.tape_fit.{c['candidate_id']}.dcb_1")


def test_quality_notes_reach_the_result_summary_and_report(env, monkeypatch):
    """덱 판독기가 낸 품질 표시 가운데 테이프 것만 결과에 남는다."""
    read_result = EvaluationRunner._read

    def flagged(self, req, slot, mapping):  # noqa: ANN001, ANN202
        out = read_result(self, req, slot, mapping)
        return replace(out, quality_flags=(*out.quality_flags, "kinetic_energy_high", "other_flag"))
    monkeypatch.setattr(EvaluationRunner, "_read", flagged)
    write_tape_recipe(env.root, ("dcb_1",), keys=FITTED[:1], evaluations=2, batch=2)
    rid = submit_and_run(env.app, RECIPE)
    (ev,) = read(env.root / "runs" / rid / STAGE / "stage_result.json")["best_evaluations"]
    assert "kinetic_energy_high" in ev["notes"] and "other_flag" not in ev["notes"]
    digest = RunReader(env.app.project_files, env.app.worker.store).stage_digest(rid, "tape_fit")
    assert "KINETIC_ENERGY_HIGH:dcb_1" in digest["flags"], digest["flags"]
    env.app.publish_service.publish(rid)
    report = (env.root / "runs" / rid / "publish" / "report.html").read_text(encoding="utf-8")
    assert FLAG_NOTES["kinetic_energy_high"] in report and "other_flag" not in report


# ---------------------------------------------------------------- 되찾기

def test_fit_from_estimated_start_keeps_the_true_values(env):
    """계약 §6.1: 추정값에서 시작하면 파괴 에너지 5 %, 최대 응력 10 % 안. 하중에 비례하는 잡음 0.5 %를 넣는다."""
    rng = np.random.default_rng(5)
    arm, found = ArmElastic(7.0e4, 0.33, 2.7e-9), {}
    for cid, (package_id, end_mm) in CASES.items():
        x, y = measured(package_id, end_mm)
        noisy = [y * (1 + 0.005 * rng.standard_normal(y.size)) for _ in range(2)]
        env.ps._register_dataset(cid, [CurveSeries(x, n, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N",  # noqa: SLF001
                                                   source_sha256=None, synthetic=True, label=f"r{i}")
                                       for i, n in enumerate(noisy)], BandSpec())
        asm = build_assembly(env.ps.load().package(package_id).tape, env.svc.method(METHOD).jig)
        # 평탄 구간 비율은 재료 값(비어 있으면 0)을 넘긴다: 다른 값이면 최대 응력이 14 % 틀린다
        got = estimate(beam_case(asm, arm), x, np.mean(noisy, axis=0), fg=0.0)
        one = package_id == DCB
        found.update({"tape.coh_e" if one else "tape.coh_g": got.modulus, "tape.coh_t0" if one else "tape.coh_s0": got.strength,
                      "tape.coh_g1c" if one else "tape.coh_g2c": got.energy})
    env.ps.update_baseline(found)
    env.ps.set_search_bounds([])
    write_tape_recipe(env.root, evaluations=8)
    env.ps.refresh_auto_end_times(tuple(CASES))
    rid = submit_and_run(env.app, RECIPE)
    best = dict(read(env.root / "runs" / rid / STAGE / "stage_result.json")["best_parameters"]["values"])
    for key, want in TRUTH.items():
        assert best[key] == pytest.approx(want, rel=0.05 if "_g" in key else 0.10), key
    assert read(env.root / "runs" / rid / STAGE / "gate.json")["outcome"] == "passed"
    assert read_nondefault(env.app.project_files, rid) is not None
    assert BASELINE["tape.coh_t0"] != TRUTH["tape.coh_t0"]                     # 처음 값은 참값이 아니었다

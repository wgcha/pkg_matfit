"""충격 압축의 실행 연결(계약 stage29-compression §16.7·§16.8·§16.12): 한 확정본(시편 × 방법)을 쓰는 준정적·충격 케이스, 케이스
방식 바꾸기(`set_case_test`: 데이터 없으면 바뀜·단계 옮김·질량 유지, 데이터 있으면·굽힘이면 거절), 하중–시간 데이터로 정하는 종료
시간(1.5 × 길이, 간극 0), 흐름 B(충격 단계만, σy·Etan)로 가짜 측정값 되찾기, 흐름 A(준정적 → 결과 확정 → 충격 dynamic_e) 합격·
확정·발행, 그리고 준정적 계획 해시가 C1과 같음.

치수·재료 값은 교과서 예시값(알루미늄)이고 측정 데이터는 Mock 식(준정적 해석식·충격 1자유도)으로 만든 가상 데이터다. 솔버는 Mock."""
from __future__ import annotations

import json
import shutil
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC
from tests.fixtures.approval_helpers import decision
from tests.fixtures.compression import (
    BOX, CASES, CYL, METHOD, RECIPE, TRIGGER_S, TRUTH, CompressionProject, add_impact_dataset, add_line_dataset,
    add_measured_dataset, compression_registered, make_compression_project, measured_impact, write_compression_recipe,
)
from tests.fixtures.make_project import submit_and_run

STATIC, IMPACT = COMPRESSION_STATIC.test_id, COMPRESSION_IMPACT.test_id
HIT = "cyl_hit"                                   # 충격 케이스(원기둥, 5 kg·5 m/s)
STATIC_PLAN_HASH = "a7ddcb088678675587382d9008698dcf0c01c615068993e84ace02503520c68b"    # C1 커밋(c04cc5b)에서 뜬 값

STATIC_STAGE = """  - id: compression_fit
    test: compression.static@1
    cases: [cyl_1, box_1, fru_1]
    material_keys: [al.sigma_y, al.etan]
    optimizer: {id: lhs_search@1, max_evaluations: 6, batch_size: 3}
    objective: compression_curve_v1
    gate: {policy: stop, profile: compression_qualification_v1}
    outputs: {lock: compression}
"""


def impact_stage(keys: str, evaluations: int, lock_from: str | None = None) -> str:
    after = "" if lock_from is None else f"    lock_from: {lock_from}\n"
    return f"""  - id: impact_fit
    test: compression.impact@1
    cases: [{HIT}]
{after}    material_keys: [{keys}]
    optimizer: {{id: lhs_search@1, max_evaluations: {evaluations}, batch_size: 4}}
    objective: compression_impact_v1
    gate: {{policy: stop, profile: compression_impact_qualification_v1}}
    outputs: {{lock: impact}}
"""


FLOW_A = STATIC_STAGE + impact_stage("al.dynamic_e", 6, "compression_fit.compression")
FLOW_B = impact_stage("al.sigma_y, al.etan", 12)


def write_recipe(root: Path, stages: str) -> str:
    (root / RECIPE).write_text(f"""schema_version: 1
id: compression
revision: 1
seed: 3
execution_profile: mock_test
project_inputs:
  package: {CYL}
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
{stages}publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
""", encoding="utf-8", newline="\n")
    return RECIPE


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


def _open(root: Path) -> SimpleNamespace:
    fx = CompressionProject(root)
    app = fx.app()
    return SimpleNamespace(root=root, fx=fx, app=app, ps=app.project_service, links=app.recipe_links,
                           svc=app.recipe_links.service("compression"), runs=app.run_service)


def _isolated(mp: pytest.MonkeyPatch, base: Path) -> None:
    mp.setenv("APPDATA", str(base / "_appdata"))
    mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))


def add_method_case(env, case_id: str, *, join: bool = False) -> None:  # noqa: ANN001
    """방법의 새 원기둥 케이스(준정적으로 생긴다)를 더하고 확정본에 잇는다."""
    env.ps.add_case(env.svc.case_for_condition(METHOD, case_id, f"spec_{CYL}"), join_stages=join)
    assert env.links.confirm_combos("compression", METHOD, (CYL,))[0].error is None


@pytest.fixture(scope="module")
def template(tmp_path_factory):  # noqa: ANN001, ANN201
    """세 시편을 확정하고 준정적 가상 측정 데이터를 붙인 프로젝트 + 충격 케이스 `cyl_hit`(준정적 케이스를 만들어 방식을 바꾼 뒤
    충격 데이터를 붙임). 처음 값은 참값의 1.1배, 탐색 범위는 0.9 ~ 1.1배(dynamic_e는 63 ~ 77 GPa)."""
    base = tmp_path_factory.mktemp("compression_impact_tpl")
    with pytest.MonkeyPatch.context() as mp:
        _isolated(mp, base)
        fx, app = make_compression_project(base, datasets=False)
        e = _open(fx.root)
        e.ps.update_baseline({**{k: 1.1 * v for k, v in TRUTH.items()}, "al.dynamic_e": 7.7e4})
        e.ps.set_search_bounds([*((k, 0.9 * v, 1.1 * v) for k, v in TRUTH.items()), ("al.dynamic_e", 6.3e4, 7.7e4)])
        for cid, (package_id, end_mm) in CASES.items():
            add_measured_dataset(app, cid, end_mm, package_id)
        add_method_case(e, HIT)
        e.ps.set_case_test(HIT, IMPACT)
        add_impact_dataset(app, HIT)
        write_recipe(fx.root, FLOW_A)
    return fx.root


def _copy(template: Path, to: Path) -> Path:
    shutil.copytree(template, to, ignore=shutil.ignore_patterns(".runtime"))
    return to


@pytest.fixture()
def env(template, tmp_path):  # noqa: ANN001, ANN201
    return _open(_copy(template, tmp_path / "compression"))


def _run(template: Path, base: Path, stages: str, *, publish: bool = False) -> SimpleNamespace:
    with pytest.MonkeyPatch.context() as mp:
        _isolated(mp, base)
        e = _open(_copy(template, base / "compression"))
        rid = submit_and_run(e.app, write_recipe(e.root, stages))
        status = e.runs.status(rid).status
        manifest = None
        if publish:
            e.app.approval_service.record(rid, decision(e.app, rid, "approved", e.fx.clock))
            manifest = e.app.publish_service.publish(rid, archive=False)
        return SimpleNamespace(**vars(e), rid=rid, run=e.root / "runs" / rid, status=status, manifest=manifest)


@pytest.fixture(scope="module")
def flow_a(template, tmp_path_factory):  # noqa: ANN001, ANN201
    return _run(template, tmp_path_factory.mktemp("compression_impact_a"), FLOW_A, publish=True)


@pytest.fixture(scope="module")
def flow_b(template, tmp_path_factory):  # noqa: ANN001, ANN201
    return _run(template, tmp_path_factory.mktemp("compression_impact_b"), FLOW_B)


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def rejected(fn, *args, **kw) -> MatfitError:  # noqa: ANN001, ANN002, ANN003
    with pytest.raises(MatfitError) as e:
        fn(*args, **kw)
    return e.value


def stages_of(root: Path) -> dict[str, list[str]]:
    """계획 파일의 단계 → 케이스."""
    import yaml

    return {st["id"]: list(st["cases"]) for st in yaml.safe_load((root / RECIPE).read_text(encoding="utf-8"))["stages"]}


def best(run: Path, stage: str) -> dict[str, dict]:
    return {ev["case_id"]: ev for ev in read(run / "results" / stage / "stage_result.json")["best_evaluations"]}


def locked(run: Path, stage: str) -> dict[str, float]:
    return dict(read(run / "results" / stage / "locked_material.json")["values"]["values"])


# ---------------------------------------------------------------- 한 확정본·종료 시간

def test_one_confirmed_recipe_serves_both_methods(env):
    """방식은 케이스가 고르고 확정본(시편 × 방법)은 시험을 보지 않는다: 바꿔도 다시 확정하지 않고, 계획에도 원기둥 확정본은 하나다."""
    m = env.ps.load()
    hit, push = m.case(HIT), m.case("cyl_1")
    assert (hit.test_id, push.test_id) == (IMPACT, STATIC)
    assert (hit.test_recipe_id, hit.test_recipe_hash, hit.condition_id) == (
        push.test_recipe_id, push.test_recipe_hash, push.condition_id)
    plan, _profile, warnings = env.runs.compile_plan(RECIPE)
    assert [s.test_id for s in plan.stages] == [STATIC, IMPACT] and warnings == ()
    assert sorted(r.package.package_id for r in plan.compression_recipes) == sorted(p for p, _end in CASES.values())
    assert env.links.stale("compression") == {}                                  # 방식을 바꿔도 다시 확정할 것이 없다


def test_end_time_is_one_and_a_half_times_the_record(env):
    """충격 데이터(가로축 시간)의 종료 시간 = 1.5 × 기록 길이(위 평판이 닿은 채 시작해 간극 0). 속도는 데이터에서 정하지 않는다."""
    t, _f = measured_impact()
    load = dict(env.ps.load().case(HIT).load)
    assert load == {"end_time": pytest.approx(1.5 * (t[-1] - t[0]), rel=1e-12), "mass": 5.0e-3, "velocity": 5000.0}
    env.ps.set_case_loads([HIT], velocity=4000.0)
    assert dict(env.ps.load().case(HIT).load)["end_time"] == pytest.approx(1.5 * t[-1], rel=1e-12)
    env.ps.set_end_time(HIT, 3.0e-3)
    assert env.ps.auto_end_time(HIT) == pytest.approx(1.5 * t[-1], rel=1e-12)
    env.ps.set_end_time(HIT, None)
    assert dict(env.ps.load().case(HIT).load)["end_time"] == pytest.approx(1.5 * t[-1], rel=1e-12)


def test_short_end_time_and_missing_mass_are_caught_before_the_run(env):
    env.ps.set_end_time(HIT, 4.0e-4)                                     # 접촉 0.85 ms보다 짧다
    _plan, _profile, warnings = env.runs.compile_plan(RECIPE)
    assert [w.path for w in warnings] == [f"cases.{HIT}.load.end_time"], warnings
    m = env.ps.load()
    case = m.case(HIT)
    env.ps.save(replace(m, cases=tuple(replace(c, load=tuple(kv for kv in c.load if kv[0] != "mass")) if c is case else c
                                       for c in m.cases)))
    err = rejected(env.runs.compile_plan, RECIPE)
    assert any("충격 압축에는 위 평판 질량이 필요합니다" in i.message for i in err.issues), err.issues


# ---------------------------------------------------------------- 케이스 방식 바꾸기

def test_switching_a_case_moves_its_stage_and_keeps_the_mass(env):
    add_method_case(env, "cyl_new", join=True)
    assert stages_of(env.root)["compression_fit"][-1] == "cyl_new"
    env.ps.set_case_loads(["cyl_new"], mass=2.0e-3, dt2ms=-1.0e-7)
    before = env.ps.load().case("cyl_new")
    env.ps.set_case_test("cyl_new", IMPACT)
    after = env.ps.load().case("cyl_new")
    assert (after.test_id, after.jig_profile_id, after.end_time_manual) == (IMPACT, COMPRESSION_IMPACT.default_jig, False)
    assert dict(after.load) == {"end_time": 1.5e-3, "mass": 2.0e-3, "velocity": 5000.0, "dt2ms": -1.0e-7}
    assert replace(after, test_id=before.test_id, jig_profile_id=before.jig_profile_id, load=before.load) == before
    assert env.ps.last_recipe_refs == ((RECIPE, ("compression_fit",), ()),)
    assert env.ps.last_recipe_joins == ((RECIPE, ("impact_fit",)),)
    assert stages_of(env.root) == {"compression_fit": ["cyl_1", "box_1", "fru_1"], "impact_fit": [HIT, "cyl_new"]}
    err = rejected(env.runs.compile_plan, RECIPE)                                # 다시 확정하라는 말 없이 데이터만 모자란다
    assert [(i.path, i.message) for i in err.issues] == [("stages[1].cases[1]", "케이스 cyl_new의 관측 시험 데이터 없음")]

    env.ps.set_case_test("cyl_new", STATIC)                                      # 되돌리면 준정적 처음 값 + 질량
    back = env.ps.load().case("cyl_new")
    assert dict(back.load) == {**dict(COMPRESSION_STATIC.load_defaults), "mass": 2.0e-3, "dt2ms": -1.0e-7}
    assert stages_of(env.root)["compression_fit"][-1] == "cyl_new" and "cyl_new" not in stages_of(env.root)["impact_fit"]
    saved = env.ps.load()
    env.ps.set_case_test("cyl_new", STATIC)                                      # 같은 시험이면 아무것도 쓰지 않는다
    assert env.ps.load() == saved and (env.ps.last_recipe_refs, env.ps.last_recipe_joins) == ((), ())


def test_switching_is_refused_with_data_or_outside_compression(env):
    saved, recipe = env.ps.load(), (env.root / RECIPE).read_bytes()
    err = rejected(env.ps.set_case_test, "cyl_1", IMPACT)
    assert err.code is ErrorCode.INVALID_INPUT and [i.path for i in err.issues] == ["dataset_id"]
    assert err.message == ("케이스 cyl_1에 시험 데이터가 붙어 있어 방식을 바꿀 수 없습니다(준정적 압축은 하중–변위, 충격 압축은 "
                           "하중–시간 데이터) — [하중 추가]로 새 케이스를 만드세요")
    assert rejected(env.ps.set_case_test, HIT, STATIC).code is ErrorCode.INVALID_INPUT          # 충격 데이터도 같다
    env.ps.add_case(CaseSpec("bend_1", "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                             (("end_time", 1.0), ("velocity", 1.0))), join_stages=False)
    saved = env.ps.load()
    err = rejected(env.ps.set_case_test, "bend_1", IMPACT)
    assert err.code is ErrorCode.INVALID_INPUT and "시험 방식을 바꿀 수 없습니다" in err.message
    add_method_case(env, "cyl_new")
    assert rejected(env.ps.set_case_test, "cyl_new", "bending.3point@1").code is ErrorCode.INVALID_INPUT   # 다른 탭의 시험
    assert rejected(env.ps.set_case_test, "nope", IMPACT).code is ErrorCode.NOT_FOUND
    assert env.ps.load().case("bend_1") == saved.case("bend_1") and (env.root / RECIPE).read_bytes() == recipe


def test_switching_checks_the_data_inside_the_lock(env, monkeypatch):
    """방식 바꾸기의 데이터 검사는 잠금 안에서 다시 읽은 케이스로 한다: 잠금을 잡기 바로 앞에 다른 쓰기가 데이터를 붙이면
    (잠금 밖에서 읽었다면 데이터 없는 케이스로 보여 바꾸고 그 연결을 덮었을 상황) 같은 글로 거절하고 데이터 연결을 지킨다."""
    add_method_case(env, "cyl_new", join=True)
    recipe, real_lock, raced = (env.root / RECIPE).read_bytes(), env.ps.hold_lock, []

    @contextmanager
    def lock_after_a_racing_write():  # noqa: ANN202
        if not raced:                                                            # 첫 잠금 앞에 한 번만 끼어든다
            raced.append(True)
            add_line_dataset(env.app, "cyl_new", 0.5)                            # 다른 쓰기: 하중–변위 데이터 붙이기
        with real_lock():
            yield

    monkeypatch.setattr(env.ps, "hold_lock", lock_after_a_racing_write)
    err = rejected(env.ps.set_case_test, "cyl_new", IMPACT)
    assert raced and err.code is ErrorCode.INVALID_INPUT and [i.path for i in err.issues] == ["dataset_id"]
    assert err.message == ("케이스 cyl_new에 시험 데이터가 붙어 있어 방식을 바꿀 수 없습니다(준정적 압축은 하중–변위, 충격 압축은 "
                           "하중–시간 데이터) — [하중 추가]로 새 케이스를 만드세요")
    case = env.ps.load().case("cyl_new")
    assert case.test_id == STATIC and case.dataset_id is not None                # 끼어든 쓰기가 남는다
    assert (env.root / RECIPE).read_bytes() == recipe


def test_switched_case_takes_time_data_only(env):
    """바꾼 충격 케이스에 하중–변위 데이터를 붙이면 종료 시간을 정할 때 막힌다(가로축이 시간이어야 함)."""
    add_method_case(env, "cyl_new")
    env.ps.set_case_test("cyl_new", IMPACT)
    add_line_dataset(env.app, "cyl_new", 0.5)
    err = rejected(env.ps.apply_auto_end_time, "cyl_new")
    assert err.code is ErrorCode.INVALID_INPUT and "가로축이 시간" in err.message


# ---------------------------------------------------------------- 피팅

def test_impact_only_fit_recovers_the_yield_stress(flow_b):
    """흐름 B: 충격 곡선만으로 σy·Etan(충격 속도에서의 등가 항복)을 찾는다. 가상 측정값의 σy를 5 % 안에서 되찾는다."""
    assert flow_b.status == RunStatus.SUCCEEDED
    assert read(flow_b.run / "results" / "stage1" / "gate.json")["outcome"] == "passed"
    got = locked(flow_b.run, "stage1")
    assert set(got) == {"al.sigma_y", "al.etan"}
    assert got["al.sigma_y"] == pytest.approx(TRUTH["al.sigma_y"], rel=0.05)
    ev = best(flow_b.run, "stage1")[HIT]
    assert {m["name"] for m in ev["metrics"]} == {"peak_force", "contact_time", "loading_slope", "impulse", "rise_time"}
    assert ev["status"] == "evaluated" and "sim_pulse_incomplete" not in ev.get("notes", [])
    assert ev["time_shift_s"] == pytest.approx(-TRIGGER_S, abs=2e-6)            # 트리거 앞 기록만큼 해석 곡선을 옮겼다
    payload = read(next((flow_b.run / "jobs").glob(f"*{HIT}/attempt-*/deck.json")))
    assert payload["compression"]["load"]["kind"] == "initial_velocity" and payload["compression"]["samples"] == 1001
    assert payload["compression"]["load"]["mass_t"] == 5.0e-3


def test_static_then_impact_pass_lock_and_publish(flow_a):
    """흐름 A: 준정적 단계의 확정값(σy·Etan)을 받은 충격 단계가 dynamic_e만 찾고 합격 → 결과 확정 → 발행."""
    assert flow_a.status == RunStatus.SUCCEEDED and flow_a.manifest.status_label == "approved"
    for stage in ("stage1", "stage2"):
        assert read(flow_a.run / "results" / stage / "gate.json")["outcome"] == "passed", stage
    assert set(locked(flow_a.run, "stage1")) == {"al.sigma_y", "al.etan"} and set(locked(flow_a.run, "stage2")) == {"al.dynamic_e"}
    assert set(best(flow_a.run, "stage1")) == set(CASES) and set(best(flow_a.run, "stage2")) == {HIT}
    payload = read(next((flow_a.run / "jobs").glob(f"impact_fit.*{HIT}/attempt-*/deck.json")))
    assert sorted(payload["locked_keys"]) == ["al.etan", "al.sigma_y"]
    assert "*MAT_PIECEWISE_LINEAR_PLASTICITY" in (flow_a.run / "publish" / "material.k").read_text(encoding="utf-8")


# ---------------------------------------------------------------- C1 불변

# 계획 해시에는 확정본의 메쉬 지문(원기둥·사다리꼴 O-그리드 절점 좌표를 cos·sin으로 만든 실수 바이트의 sha256)과 메쉬 검사
# 실수(야코비안·종횡비), 합성 측정 곡선(log·pow)의 내용 해시인 dataset_id가 그대로 들어간다. 이 끝자리는 OS·numpy 판마다 달라
# Windows CI에서 계획 해시가 갈렸다(12-24: fb1befdb… ≠ a7ddcb08…). 메쉬 값은 프로그램이 형상에서 만드는 것이라 시험 입력(곡선)을
# 반올림해도 막을 수 없다 — 같은 _disk 메쉬의 바이트 지문을 레거시 골든도 같은 환경에서만 비교한다(`unit/test_legacy_goldens.py`).
# 코드 변경을 잡는 시험이므로 Linux CI에서 돌고, 준정적 곡선·Mock payload·메쉬(1e-9 mm 반올림 지문)가 C1과 같은지는 Windows에서도
# `unit/test_compression_impact_case.py`·`integration/test_compression_impact_solver.py`가 본다.
@pytest.mark.skipif(sys.platform == "win32",
                    reason="메쉬 좌표(cos·sin)·합성 곡선의 부동소수 끝자리가 Windows numpy에서 달라 계획 해시가 다름")
def test_quasi_static_plan_hash_is_unchanged(tmp_path, monkeypatch):
    """C1 프로젝트(세 모양 준정적, 직육면체 위 평판 질량)의 계획 해시: 충격 압축을 더한 뒤에도 같다."""
    _isolated(monkeypatch, tmp_path)
    monkeypatch.setattr("ap_pkg_matfit.application.recipe_compiler.APP_BUILD", "0.2.0")   # 해시를 잰 때의 버전
    fx, app = make_compression_project(tmp_path, datasets=False)
    for cid, (package_id, end_mm) in CASES.items():
        add_measured_dataset(app, cid, end_mm, package_id)
    app.project_service.set_case_loads([f"{BOX}_1"], mass=1.0e-3)
    plan, _profile, _w = app.run_service.compile_plan(write_compression_recipe(fx.root, evaluations=6, batch=3))
    assert plan.plan_hash() == STATIC_PLAN_HASH

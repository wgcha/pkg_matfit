"""끝난 실행의 층별 강도(계약 docs/contracts/stage38-bend-goals.md §7): 반복 시험의 하중과 찾은 탄성계수로 구한 값, 파손한 층 저장, 리포트·CSV,
읽지 못하는 경우. 시험 곡선은 지어낸 것이고 해석은 가상 솔버다."""
from __future__ import annotations

import csv
import io
import json
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.application.bend_strength import AVERAGED, NO_BEST, NO_DATA, NO_LOCK, SCATTER_CURVE, UNREADABLE, BendStrengthService
from ap_pkg_matfit.domain.bend_strength import GATE_MISSED, NO_DROP
from ap_pkg_matfit.domain.curves import BandSpec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.first_failure import first_failure
from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.broken_bend import broken_project
from tests.fixtures.make_project import ProjectFixture, make_project, submit_and_run
from tests.fixtures.strength_project import BREAKS, ramp, strength_project

STAGE, FRONT, REAR = "static_fit", "bend_a_front", "bend_a_rear"
SPAN, WIDTH = 10.0, 2.0                              # 기본 3점굽힘 지그의 스팬과 시험용 PKG의 폭
DIE, EMC = 0.2, 0.3                                  # 층 두께


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    fx = strength_project(tmp_path_factory.mktemp("strength"))
    return fx, submit_and_run(fx.app(), fx.recipe_path)


@pytest.fixture
def copy(finished, tmp_path):
    """끝난 실행의 사본: 시험마다 파일을 고친다."""
    fx, run = finished
    shutil.copytree(fx.root, tmp_path / "proj")
    return replace(fx, root=tmp_path / "proj"), run


def _cases(app, run: str) -> dict:  # noqa: ANN001
    (stage,) = app.bend_strength.read(run)
    assert stage.stage_id == STAGE
    return {c.case_id: c for c in stage.cases}


def _publish(app, fx: ProjectFixture, run: str) -> tuple[str, list[dict[str, str]]]:  # noqa: ANN001
    """다시 내보낸 리포트와 강도 표의 줄(파일이 없으면 빈 목록)."""
    app.publish_service.publish(run)
    pub = fx.root / "runs" / run / "publish"
    table = pub / "bend_strength.csv"
    rows = list(csv.DictReader(io.StringIO(table.read_text(encoding="utf-8")))) if table.exists() else []
    return (pub / "report.html").read_text(encoding="utf-8"), rows


def _result(fx: ProjectFixture, run: str, name: str, stage: str = STAGE) -> Path:
    return next(p for p in (fx.root / "runs" / run / "results").rglob(name) if stage in json.dumps(json.loads(p.read_text("utf-8"))))


def _dataset(fx: ProjectFixture, run: str, case: str) -> Path:
    """실행의 계획에 적힌 이 케이스의 시험 데이터 폴더."""
    plan = json.loads((fx.root / "runs" / run / "snapshot" / "plan.json").read_text(encoding="utf-8"))["plan"]
    st = next(s for s in plan["stages"] if s["stage_id"] == STAGE)
    ref = next(o for c, o in zip(st["cases"], st["observations"]) if c["case_id"] == case)
    return (fx.root / ref["path"]).parent


def _by_hand(force: float, e_die: float, e_emc: float) -> tuple[float, float]:
    """앞면 배치(다이가 아래)의 다이 아랫면, 뒷면 배치(몰드가 아래)의 몰드 아랫면 응력: 2층 환산 단면."""
    def bottom(e1: float, t1: float, e2: float, t2: float) -> float:
        a1, a2 = e1 * t1, e2 * t2
        zn = (a1 * t1 / 2 + a2 * (t1 + t2 / 2)) / (a1 + a2)
        d = WIDTH * (a1 * (t1**2 / 12 + (t1 / 2 - zn) ** 2) + a2 * (t2**2 / 12 + (t1 + t2 / 2 - zn) ** 2))
        return force * SPAN / 4 * e1 * zn / d
    return bottom(e_die, DIE, e_emc, EMC), bottom(e_emc, EMC, e_die, DIE)


def test_stress_comes_from_each_replicate_and_the_found_modulus(finished):
    fx, run = finished
    app = fx.app()
    got = _cases(app, run)
    best = dict(json.loads(_result(fx, run, "stage_result.json").read_text("utf-8"))["best_parameters"]["values"])
    slope = float(np.diff(app.project_service.dataset_curves(FRONT)[0].y)[0]) / 0.01
    forces = [slope * b for b in BREAKS]
    for case in (FRONT, REAR):
        assert [ld.replicate for ld in got[case].loads] == ["r01", "r02", "r03"]
        assert [ld.force_n for ld in got[case].loads] == pytest.approx(forces) and all(ld.dropped for ld in got[case].loads)
    die, emc = (np.array(v) for v in zip(*(_by_hand(f, best["die.static_e"], best["emc.static_e"]) for f in forces)))
    bottom = got[FRONT].layers[0]
    assert (bottom.title, bottom.meaning) == ("1 die", "at_peak") and bottom.stresses == pytest.approx(die)
    assert (bottom.mean, bottom.std) == pytest.approx((die.mean(), die.std(ddof=1)))
    assert [(la.material, la.meaning) for la in got[FRONT].layers] == [("die", "at_peak"), ("emc", "compression")]
    assert got[REAR].layers[0].title == "2 emc" and got[REAR].layers[0].stresses == pytest.approx(emc)
    assert got[REAR].layers[0].reference == (100.0, 147.0) and got[FRONT].layers[0].reference is None      # 분류한 재료만
    # 평균 곡선의 최대 하중은 반복의 평균보다 낮다(그래서 쓰지 않는다)
    assert first_failure(app.project_service.observation(FRONT).target).load < np.mean(forces) * 0.95


def test_report_table_and_choice(copy):
    fx, run = copy
    app = fx.app()
    svc = app.bend_strength
    page, rows = _publish(app, fx, run)
    assert "강도(시험 최대 하중에서 계산)" in page and "최대 하중 때의 응력" in page and "<td>강도</td>" not in page
    assert len(rows) == 3 * (1 + 2) and {r["meaning"] for r in rows} == {"at_peak"} and {r["stage_id"] for r in rows} == {STAGE}
    assert "publish/bend_strength.csv" in (fx.root / "runs" / run / "publish" / "manifest.json").read_text(encoding="utf-8")

    choice = fx.root / "runs" / run / "strength_choice.json"
    before = app.approval_service.frozen_result_hash(run)
    svc.choose(run, STAGE, REAR, 1)
    svc.choose(run, STAGE, FRONT, 0)
    assert json.loads(choice.read_text(encoding="utf-8")) == {STAGE: {REAR: 1, FRONT: 0}}
    got = _cases(fx.app(), run)                                          # 앱을 다시 열어도 남는다
    assert [(la.layer, la.meaning) for la in got[REAR].layers] == [(1, "strength"), (0, "at_least")]
    assert got[FRONT].chosen == 0 and app.approval_service.frozen_result_hash(run) == before
    page, rows = _publish(app, fx, run)
    assert "<td>강도</td>" in page and "<td>이 응력까지 견딤</td>" in page
    assert {(r["case_id"], r["layer"]): r["meaning"] for r in rows} == {
        (FRONT, "1"): "strength", (REAR, "2"): "strength", (REAR, "1"): "at_least"}

    for args, code in (((STAGE, FRONT, 1), ErrorCode.INVALID_INPUT),            # 압축인 층
                       ((STAGE, "impact_a_30", 0), ErrorCode.NOT_FOUND), (("impact_fit", FRONT, 0), ErrorCode.NOT_FOUND)):
        with pytest.raises(MatfitError) as err:
            svc.choose(run, *args)
        assert err.value.code == code
    svc.choose(run, STAGE, REAR, None)
    svc.choose(run, STAGE, FRONT, None)
    assert json.loads(choice.read_text(encoding="utf-8")) == {} and _cases(app, run)[REAR].chosen is None
    choice.write_text("{ 상한 파일", encoding="utf-8")                      # 못 읽으면 고르지 않은 것으로 보고, 다시 고르면 새로 쓴다
    assert _cases(app, run)[REAR].chosen is None
    svc.choose(run, STAGE, REAR, 0)
    assert _cases(app, run)[REAR].chosen == 0


def test_the_run_keeps_the_data_it_used(copy):
    """실행한 뒤 시험 데이터를 바꿔도 실행이 쓴 반복 곡선으로 구한다. 그 곡선이 없으면 평균 곡선의 값을 참고로만 보인다."""
    fx, run = copy
    app = fx.app()
    was = _cases(app, run)[FRONT]
    folder = _dataset(fx, run, FRONT)
    app.project_service._register_dataset(FRONT, [ramp(10.0, 0.2)], BandSpec())
    assert _cases(app, run)[FRONT] == was

    (folder / "curves.csv").unlink()
    got = _cases(app, run)[FRONT]
    assert got.averaged and got.layers[0].meaning == "reference" and got.notes[0] == AVERAGED and got.choices() == ()
    assert got.layers[0].std is None and got.layers[0].mean < was.layers[0].mean
    with pytest.raises(MatfitError):
        app.bend_strength.choose(run, STAGE, FRONT, 0)
    page, rows = _publish(app, fx, run)
    assert "참고(평균 곡선)" in page and AVERAGED in page and {r["case_id"] for r in rows} == {REAR}

    (folder / "meta.json").write_text("{}", encoding="utf-8")           # 식별값이 다른 파일은 쓰지 않는다
    got = _cases(app, run)
    assert (got[FRONT].reason, got[FRONT].layers) == (NO_DATA, ()) and got[REAR].layers


def test_notes_and_refusals_from_the_run(copy):
    fx, run = copy
    app = fx.app()
    gate = _result(fx, run, "gate.json")
    for outcome in ("stop", "passed"):
        gate.write_text(json.dumps({**json.loads(gate.read_text("utf-8")), "outcome": outcome}), encoding="utf-8")
        assert (GATE_MISSED in _cases(app, run)[FRONT].notes) == (outcome == "stop")
    result = _result(fx, run, "stage_result.json")
    data = json.loads(result.read_text("utf-8"))
    result.write_text(json.dumps({**data, "best_parameters": None}), encoding="utf-8")
    assert {c.reason for c in _cases(app, run).values()} == {NO_BEST}
    result.unlink()                                                       # 아직 끝나지 않은 단계는 빠진다
    assert app.bend_strength.read(run) == ()


@pytest.mark.parametrize("name,text", [("gate.json", "{"), ("gate.json", "[]"), ("stage_result.json", "{")])
def test_a_damaged_result_file_only_empties_its_stage(copy, name, text):
    fx, run = copy
    app = fx.app()
    _result(fx, run, name).write_text(text, encoding="utf-8")
    assert {k: (c.reason, c.layers) for k, c in _cases(app, run).items()} == {k: (UNREADABLE, ()) for k in (FRONT, REAR)}


def test_reading_never_blocks_publishing(copy):
    fx, run = copy
    app = fx.app()
    assert _publish(app, fx, run)[1]

    def broken(run_id: str):  # noqa: ANN202
        raise OSError("읽을 수 없음")

    app.publish_service.attach_strength(broken)
    page, rows = _publish(app, fx, run)
    assert "강도(시험" not in page and rows == [] and (fx.root / "runs" / run / "publish" / "parameters.csv").exists()


def test_only_the_strength_goal_has_values(tmp_path):
    fx = strength_project(tmp_path, objective="bending_slope_v1", budgets=(4, 2))
    app = fx.app()
    run = submit_and_run(app, fx.recipe_path)
    page, rows = _publish(app, fx, run)
    assert app.bend_strength.read(run) == () and rows == [] and "강도(시험" not in page
    assert not (fx.root / "runs" / run / "publish" / "bend_strength.csv").exists()
    assert "물성 카드의 파손값(emc.tens_strain)" in page and page.count("견주지 않음") == 4       # 기울기만 맞춘 단계

    full = make_project(tmp_path / "full", budgets=(4, 2), validation=False)
    app = full.app()
    run = submit_and_run(app, full.recipe_path)
    page, rows = _publish(app, full, run)
    assert app.bend_strength.read(run) == () and rows == []
    assert not any(t in page for t in ("강도(시험", "여기까지 맞춤", "견주지 않음", "확인하지 않았습니다"))


def test_curves_without_a_drop_and_scatter_curves_are_told(tmp_path):
    fx = strength_project(tmp_path, budgets=(4, 2), drop=False)
    app = fx.app()
    app.project_service._register_dataset(REAR, [ramp(40.0, 0.15)], BandSpec(), import_meta={"scatter": {"source_case": FRONT}})
    run = submit_and_run(app, fx.recipe_path)
    app.bend_strength.choose(run, STAGE, FRONT, 0)
    got = _cases(app, run)
    assert NO_DROP.format(names="모든 반복") in got[FRONT].notes and got[FRONT].layers[0].meaning == "at_least"      # 고른 층도 하한
    assert SCATTER_CURVE in got[REAR].notes and got[REAR].layers[0].std is None


def test_report_marks_where_the_comparison_stopped(finished):
    """최적 후보의 `compare_until`(시험 대표 곡선의 첫 파손)을 겹쳐 보기에 그린다."""
    fx, run = finished
    app = fx.app()
    evs = json.loads(_result(fx, run, "evaluations.json").read_text("utf-8"))
    until = [e["compare_until"] for c in (evs if isinstance(evs, list) else evs["candidates"]) for e in c["evaluations"]]
    assert until and until == pytest.approx([first_failure(app.project_service.observation(FRONT).target).x] * len(until))
    page = (fx.root / "runs" / run / "publish" / "report.html").read_text(encoding="utf-8")
    assert page.count("여기까지 맞춤</text>") == 2


def test_a_repicked_run_has_strength_too(tmp_path):
    """'파손까지'로 끝난 실행에서 다시 고르면(새 해석 없음) 새 실행에 강도와 겹쳐 보기가 나온다. 이전 실행에는 없다."""
    fx = broken_project(tmp_path)
    app = fx.app()
    parent = submit_and_run(app, fx.recipe_path)
    assert app.bend_strength.read(parent) == ()
    child = app.run_service.repick_run(parent, STAGE)
    assert app.worker.run_once() == child
    (case,) = _cases(app, child).values()
    best = dict(json.loads(_result(fx, child, "stage_result.json").read_text("utf-8"))["best_parameters"]["values"])
    assert case.layers[0].stresses == pytest.approx([_by_hand(ld.force_n, 1.3e5, best["emc.static_e"])[0] for ld in case.loads])
    page, rows = _publish(app, fx, child)
    assert len(rows) == 3 and page.count("여기까지 맞춤</text>") == 1 and "해석(최적 후보)" in page


# ---------------------------------------------------------------- 앞 단계의 확정값

TWO_BENDS = """schema_version: 1
id: standard_2stage
revision: 1
seed: 7
execution_profile: mock_test
project_inputs: {package: pkg_a, material_model: plastic_erosion@1, mesh: aligned_hexa_v1}
stages:
  - id: modulus_fit
    test: bending.3point@1
    cases: [bend_a_front]
    material_keys: [die.static_e, emc.static_e]
    optimizer: {id: lhs_search@1, max_evaluations: 4}
    objective: bending_slope_v1
    gate: {policy: continue_with_warning, profile: bending_slope_qualification_v1}
    outputs: {lock: moduli}
  - id: strength_fit
    test: bending.3point@1
    cases: [bend_a_rear]
    lock_from: modulus_fit.moduli
    material_keys: [emc.tens_strain]
    optimizer: {id: lhs_search@1, max_evaluations: 4}
    objective: bending_slope_strength_v1
    gate: {policy: continue_with_warning, profile: bending_slope_qualification_v1}
publish: {approval_mode: manual, outputs: [html, csv, lsdyna_mat], retention_profile: keep_best_and_failed}
"""


def test_modulus_uses_the_value_the_stage_received(tmp_path):
    fx = strength_project(tmp_path)
    (fx.root / fx.recipe_path).write_text(TWO_BENDS, encoding="utf-8")
    app = fx.app()
    run = submit_and_run(app, fx.recipe_path)
    (stage,) = app.bend_strength.read(run)
    (case,) = stage.cases
    path = next(p for p in (fx.root / "runs" / run / "results").rglob("stage_result.json")
                if json.loads(p.read_text("utf-8"))["stage_id"] == "modulus_fit")
    found = dict(json.loads(path.read_text("utf-8"))["best_parameters"]["values"])
    assert stage.stage_id == "strength_fit" and found["die.static_e"] != 1.3e5            # 기준값이 아니라 앞 단계가 찾은 값
    hand = [_by_hand(ld.force_n, found["die.static_e"], found["emc.static_e"])[1] for ld in case.loads]
    assert case.layers[0].stresses == pytest.approx(hand)


def _moduli(lock: ParameterSet | None = None, why: str = "", raw: tuple[str, ...] = (), modes: tuple[tuple[str, str], ...] = (),
            **more: float) -> tuple[dict[str, float], str]:
    svc = BendStrengthService(None, None, None, None,  # type: ignore[arg-type]
                              SimpleNamespace(received_values=lambda run, stage: (lock, why)))  # type: ignore[arg-type]
    plan = SimpleNamespace(raw_cards=tuple(SimpleNamespace(material=m) for m in raw), material_modes=modes,
                           baseline=ParameterSet.of({"die.static_e": 1.3e5, "emc.static_e": 2.0e4, "emc.nu": 0.3, **more}))
    best = {"values": [["emc.static_e", 2.2e4]]}
    return svc._moduli("run", plan, SimpleNamespace(stage_id=STAGE), {"best_parameters": best})  # type: ignore[arg-type]


def test_modulus_order_and_raw_cards():
    assert _moduli() == ({"die": 1.3e5, "emc": 2.2e4}, "")
    assert _moduli(ParameterSet.of({"die.static_e": 1.2e5, "emc.static_e": 9.0e3})) == ({"die": 1.2e5, "emc": 2.2e4}, "")
    assert _moduli(why="읽지 못함") == ({}, NO_LOCK)
    assert _moduli(raw=("die",)) == ({"emc": 2.2e4}, "")            # 원본 재료카드의 기준값은 해석에 쓰이지 않는다
    balls = _moduli(modes=(("die", "ball_layer"), ("emc", "auto")), **{"die.ball_fill": 0.25})       # 볼층은 옆 방향 등가 E
    assert balls == ({"die": pytest.approx(0.04 * 0.25 * 1.3e5), "emc": 2.2e4}, "")

"""테이프 단계가 찾은 값과 곡선에서 어림한 값의 견주기(계약 stage28-tape-impact §9): 합격한 틀린 정적 강도를 6번 탭·HTML 리포트·승인
기록·에이전트 요약이 같은 글로 알리는가, 판정과 실행은 그대로인가, 예전 실행과 다른 시험은 조용한가. 같은 실행의 리포트에서 하중–시간
단계와 검증 케이스의 지표 표도 본다. 재료·치수는 일반 예시값이고 측정 데이터는 계산기로 만든 가상 데이터다."""
from __future__ import annotations

import html
import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import estimate_check
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.ui import run_data
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import make_project, submit_and_run, write_config_profile
from tests.fixtures.tape_impact import (
    CASES, STATIC_KEYS, add_measured_dataset, make_impact_project, measured, stage_text, tape_impact_registered, write_impact_recipe,
)
from tests.fixtures.tape_two_step import GROWS, make_two_step_project, write_two_step

SLOW = "imp_1"                                          # 검증 역할: 떨어지지 않는 느린 속도
STRENGTH = "tape.coh_t0"


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered():
        yield


def _loosen(root: Path) -> None:
    """적은 평가로도 합격하게 한다(합격한 틀린 값이 이 시험의 대상이다)."""
    for name in ("tape_static_qualification_v1", "tape_impact_qualification_v1"):
        write_config_profile(root, "gates", name, {"required_metrics": [], "max_rel_error_pct": 1000.0, "min_r2": None,
                                                   "require_failure_match": False, "preapproved_warnings": []})


@pytest.fixture(scope="module")
def wrong(registered, tmp_path_factory):  # noqa: ANN001, ANN201
    """수직 강도의 범위를 참값의 1.4배 안팎으로 묶어 틀린 값으로 합격한 두 단계 실행(승인·발행까지)."""
    base = tmp_path_factory.mktemp("estimate_check")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, app = make_two_step_project(base, GROWS, speeds={"imp_2": 2000.0, "imp_3": 3000.0, SLOW: 1000.0})
        ps, t0 = app.project_service, GROWS[STRENGTH]
        ps.save(replace(m := ps.load(), cases=tuple(replace(c, role="validation") if c.case_id == SLOW else c for c in m.cases)))
        ps.update_baseline({STRENGTH: 1.4 * t0})
        ps.set_search_bounds([(STRENGTH, 1.38 * t0, 1.42 * t0), ("tape.coh_g1c", 0.14, 0.16)])
        _loosen(fx.root)
        write_two_step(fx.root, impact=("imp_2", "imp_3"), evaluations=4, optimizer="lhs_search@1")
        rid = submit_and_run(app, "recipes/two_step.yaml")
        status = app.run_service.status(rid).status
        app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
        app.publish_service.publish(rid, archive=False)
        yield SimpleNamespace(root=fx.root, app=app, rid=rid, run=fx.root / "runs" / rid, status=status)


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _screen(w, rid: str) -> str:  # noqa: ANN001
    return run_data.tape_warnings(w.root, rid, run_data.load_plan(w.root, rid), ())


def test_a_wrong_strength_passes_and_is_said_in_the_same_words_everywhere(wrong):
    assert wrong.status == RunStatus.SUCCEEDED
    assert _json(wrong.run / "results/stage1/gate.json")["outcome"] == "passed"                     # 판정은 바꾸지 않는다
    rec = _json(wrong.run / "results/stage1" / estimate_check.FILE)
    assert rec["differs"] == [STRENGTH]
    (note,) = rec["notes"]
    assert re.match(r"단계 static: 곡선에서 어림한 수직 강도 [\d.]+ MPa와 확정값 [\d.]+ MPa가 1\.[345]배 다릅니다", note), note
    assert "[초기값 추정]" in note and "시도 횟수" in note and "검증 역할" in note
    report = html.unescape((wrong.run / "publish/report.html").read_text(encoding="utf-8"))
    assert f"<li>{note}</li>" in report[report.index("<h2>경고</h2>"):]
    assert note in _json(wrong.run / "publish/approved_material.json")["warnings"]
    assert f"⚠ {note}" in _screen(wrong, wrong.rid).splitlines()
    digest = wrong.app.run_reader.stage_digest(wrong.rid, "static")
    assert digest["notes"] == [note] and f"ESTIMATE_DIFFERS:{STRENGTH}" in digest["flags"]
    stages = {s["stage_id"]: s["flags"] for s in wrong.app.run_reader.run_digest(wrong.rid)["stages"]}
    assert f"ESTIMATE_DIFFERS:{STRENGTH}" in stages["static"]


def test_the_report_shows_the_errors_of_force_time_stages_and_of_validation_cases(wrong):
    report = html.unescape((wrong.run / "publish/report.html").read_text(encoding="utf-8"))
    high = report[report.index("<h2>단계 high</h2>"):report.index("<h2>검증 케이스 순위 비교</h2>")]
    check = report[report.index("<h2>검증 케이스 순위 비교</h2>"):report.index("<h2>입력</h2>")]
    loads = "<h3>소재에 가해진 하중</h3>"                    # 지표·겹쳐 보기 다음에 오는 다른 표와 그림(단계 33)
    assert loads in high and loads in check
    high, check = high.partition(loads)[0], check.partition(loads)[0]
    for part, case in ((high, "imp_2"), (high, "imp_3"), (check, SLOW)):
        rows = re.findall(rf'<tr><td class="l">{case}</td><td class="l">([^<]+)</td>.*?<td>([^<]+)</td></tr>', part)
        assert [n for n, _v in rows] == ["최대 힘", "충격량", "상승 시간", "접촉 시간", "하중 기울기"]
        assert dict(rows)["접촉 시간"] == "참고(점수에 안 들어감)" != dict(rows)["최대 힘"]
    assert "비교 못 함" in check and check.count("<svg") == 1 and 'class="obs"' in check and 'class="sim"' in check


def test_old_runs_and_failed_estimates_stay_silent(wrong, monkeypatch):
    """어림이 실패해도 실행은 그대로 끝난다(까닭은 `test_estimate_missed.py`). 파일이 없는 실행(예전 실행)은 아무 말도 하지 않는다."""
    def broken(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("계산 실패")
    monkeypatch.setattr(estimate_check, "check_stage", broken)
    rid = submit_and_run(wrong.app, "recipes/two_step.yaml")
    assert wrong.app.run_service.status(rid).status == RunStatus.SUCCEEDED
    for path in (wrong.root / "runs" / rid).rglob(estimate_check.FILE):
        path.unlink()
    wrong.app.publish_service.publish(rid, archive=False)
    assert _screen(wrong, rid) == ""
    digest = wrong.app.run_reader.stage_digest(rid, "static")
    assert "notes" not in digest and not [f for f in digest["flags"] if f.startswith("ESTIMATE")]
    assert "어림한" not in (wrong.root / "runs" / rid / "publish/report.html").read_text(encoding="utf-8")


def test_more_search_on_a_later_stage_keeps_the_warning_of_the_earlier_one(wrong):
    more = wrong.app.run_service.continue_run(wrong.rid, "high", 2)
    assert wrong.app.worker.run_once() == more
    first, second = (_json(wrong.root / "runs" / r / "results/stage1" / estimate_check.FILE) for r in (wrong.rid, more))
    assert first == second and first["notes"][0] in _screen(wrong, more)


def test_a_low_speed_stage_without_locked_values_is_checked_too(tmp_path):
    """확정값 없이 저속 듀폰 케이스로 정적 값을 찾는 단계: 정적 값을 비운 어림과 견준다."""
    fx, app = make_impact_project(tmp_path)
    add_measured_dataset(app, "imp_a", measured(*CASES["imp_a"], rated=False))
    write_impact_recipe(fx.root, [stage_text("low", ["imp_a"], STATIC_KEYS, evaluations=4, lock="static")])
    rid = submit_and_run(app, "recipes/tape_impact.yaml")
    rec = _json(fx.root / "runs" / rid / "results/stage1" / estimate_check.FILE)
    assert {v["key"] for v in rec["values"]} <= set(STATIC_KEYS) and rec["values"]


def test_other_tests_write_no_file(tmp_path):
    fx = make_project(tmp_path, budgets=(4, 4))
    rid = submit_and_run(fx.app(), fx.recipe_path)
    assert (fx.root / "runs" / rid / "results").is_dir()
    assert not list((fx.root / "runs" / rid).rglob(estimate_check.FILE))

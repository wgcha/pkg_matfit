"""테이프 단계의 견주기가 못 되었거나 어긋났을 때의 알림(계약 stage30-tape-shear §6.3): 전단 강도가 15 % 넘게 큰 합격 실행을 알리는가, 값을
어림하지 못하면 그 까닭이 6번 탭·HTML 리포트·에이전트 요약에 한 줄 남는가. 템플릿의 가상 데이터와 Mock 솔버를 쓴다."""
from __future__ import annotations

import html
import json
import shutil
from pathlib import Path

import pytest

from ap_pkg_matfit.application import dupont_fit, estimate_check
from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.test_kinds import TAPE_SHEAR
from ap_pkg_matfit.infrastructure.storage.sqlite_runs import SqliteRunStore
from ap_pkg_matfit.ui import run_data
from tests.fixtures.make_project import submit_and_run
from tests.integration.test_tape_shear_template import _open

RECIPE, S0 = "recipes/tape_fast_shear.yaml", "tape.coh_s0"


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> Path:  # noqa: ANN001
    base = tmp_path_factory.mktemp("estimate_missed")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        app = _open(base / "p")
        pt.create_project(app.project_service, "tape_fast_shear", "demo", "Demo", "local_dyna", links=app.recipe_links)
    return base / "p"


@pytest.fixture()
def app(made, tmp_path) -> App:  # noqa: ANN001
    return _open(Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime"))))


def _run(app: App) -> tuple[str, Path, dict]:
    """합격한 실행의 (ID, 폴더, 견주기 기록). 리포트까지 만든다."""
    rid = submit_and_run(app, RECIPE)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    run = app.project_root / "runs" / rid
    assert json.loads((run / "results/stage1/gate.json").read_text(encoding="utf-8"))["outcome"] == "passed"
    app.publish_service.publish(rid, archive=False)
    return rid, run, json.loads((run / "results/stage1" / estimate_check.FILE).read_text(encoding="utf-8"))


def _said_everywhere(app: App, rid: str, run: Path, note: str) -> None:
    report = html.unescape((run / "publish/report.html").read_text(encoding="utf-8"))
    assert f"<li>{note}</li>" in report[report.index("<h2>경고</h2>"):]
    assert f"⚠ {note}" in run_data.tape_warnings(app.project_root, rid, run_data.load_plan(app.project_root, rid), ()).splitlines()
    (stage,) = {s["stage_id"] for s in app.run_reader.run_digest(rid)["stages"]} - {"validation"}
    assert note in app.run_reader.stage_digest(rid, stage)["notes"]


def test_a_shear_strength_that_is_too_high_passes_and_is_told(app):
    """추정하지 않고 실행해 강도가 1.2배에 멈춘 실행: 게이트는 합격하지만 어림값과 다르다고 알린다."""
    fit, ps = dupont_fit.dupont_fit_for(app, TAPE_SHEAR.test_id), app.project_service
    guess = next(v.value for v in fit.estimate_speed(fit.fit_cases(["shear_2"])).values if v.key == S0)
    ps.update_baseline({S0: 1.18 * guess})
    ps.set_search_bounds([(S0, 1.17 * guess, 1.22 * guess)])
    rid, run, rec = _run(app)
    assert rec["differs"] == [S0] and len(rec["notes"]) == 1
    assert "전단 강도" in rec["notes"][0] and "[초기값 추정]" in rec["notes"][0]
    _said_everywhere(app, rid, run, rec["notes"][0])
    (flags,) = [s["flags"] for s in app.run_reader.run_digest(rid)["stages"] if s["stage_id"] != "validation"]
    assert f"ESTIMATE_DIFFERS:{S0}" in flags


def test_a_strength_the_curve_cannot_check_is_told(app):
    """3 m/s 한 속도 카드: 강도가 1.4배 틀려도 합격하고 어림값도 부정확해 견주지 못한다. 그렇다고 알린다."""
    path = app.project_root / RECIPE
    path.write_text(path.read_text(encoding="utf-8").replace("cases: [shear_2]", "cases: [shear_3]"), encoding="utf-8")
    fit, ps = dupont_fit.dupont_fit_for(app, TAPE_SHEAR.test_id), app.project_service
    guess = next(v.value for v in fit.estimate_speed(fit.fit_cases(["shear_3"])).values if v.key == S0)
    ps.update_baseline({S0: 1.4 * guess})
    ps.set_search_bounds([(S0, 1.38 * guess, 1.45 * guess)])
    rid, run, rec = _run(app)
    (note,) = rec["notes"]
    assert "이 속도의 곡선으로는 전단 강도를 확인하지 못했습니다" in note and "더 느린 속도의 곡선" in note and rec["differs"] == []
    _said_everywhere(app, rid, run, note)
    approvals = app.approval_service
    assert note in approvals._warnings(rid, approvals._plan(rid))                                 # noqa: SLF001 - 승인 화면의 경고
    old = {**rec, "notes": []}                                                                    # 이 알림이 없던 때의 실행
    (run / "results/stage1" / estimate_check.FILE).write_text(json.dumps(old), encoding="utf-8")
    assert "확인하지 못했습니다" not in run_data.tape_warnings(app.project_root, rid, run_data.load_plan(app.project_root, rid), ())
    assert not [n for n in app.run_reader.stage_digest(rid, "shear_fit").get("notes", ()) if "확인하지 못했습니다" in n]


def test_a_card_from_a_clear_speed_is_quiet(app):
    assert _run(app)[2]["notes"] == []


def test_a_check_that_breaks_leaves_the_reason(app, monkeypatch):
    def broken(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("계산 실패")
    monkeypatch.setattr(estimate_check, "check_stage", broken)
    rid, run, rec = _run(app)
    (note,) = rec["notes"]
    assert "견주지 못했습니다" in note and "계산 실패" in note and rec["differs"] == rec["values"] == []
    _said_everywhere(app, rid, run, note)


def test_a_case_that_cannot_be_estimated_is_named(app, monkeypatch):
    def broken(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, "곡선을 계산하지 못했습니다")
    monkeypatch.setattr(dupont_fit, "_estimated", broken)
    rid, run, rec = _run(app)
    (note,) = rec["notes"]
    assert "shear_2: 곡선을 계산하지 못했습니다" in note
    _said_everywhere(app, rid, run, note)


def test_a_worker_that_lost_its_run_writes_nothing(app, monkeypatch):
    """어림하는 동안 작업자의 자리를 잃었으면(heartbeat 실패) 실행 폴더에 쓰지 않는다."""
    real = estimate_check.check_stage

    def lost(*a, **k):  # noqa: ANN002, ANN003, ANN202
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(SqliteRunStore, "heartbeat", _refuse)
            return real(*a, **k)
    monkeypatch.setattr(estimate_check, "check_stage", lost)
    rid = submit_and_run(app, RECIPE)
    assert (run := app.project_root / "runs" / rid / "results/stage1").is_dir() and not (run / estimate_check.FILE).exists()


def _refuse(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
    raise MatfitError(ErrorCode.STALE_WORKER, "자리를 잃었다")

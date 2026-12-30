"""끝난 실행에서 소재에 가해진 하중 읽기(계약 stage33-specimen-load): 리포트·CSV·사본 저장, 이전 실행·GPU·읽지 못한 실행.

LS-DYNA 결과는 가짜 솔버가 쓴 것이고, 접촉마다 다른 힘이 나오게 결과 파일을 바꿔 어느 접촉을 읽는지 본다. 값은 물리와 관계없다.
"""
from __future__ import annotations

import csv
import io
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application._snapshot import load_plan
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.specimen_loads import DIRECT_NOTE, GPU_NOTE, UNREADABLE_NOTE
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.specimen_load import BACKING, SENSOR, SPECIMEN, peak_of
from tests.fixtures.fake_lsdyna_any import register_fake
from tests.fixtures.make_project import make_project, submit_and_run
from tests.integration.test_example_loads import _open, _ready, _run
from tests.integration.test_gpu_solver import _mock_gpu
from tests.integration.test_search_continue import IMPACT_OFF, _project
from tests.integration.test_search_continue import _run as _run_to_end

PEAKS = {SPECIMEN: 90.0, BACKING: 60.0}


def _solved(tmp_path, monkeypatch, tab: str, test_id: str, keys: tuple[str, ...]):  # noqa: ANN001, ANN202
    """시험 탭의 예제를 등록한 LS-DYNA(가짜)로 푼 실행 → (프로젝트, 실행 ID)."""
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(register_fake(tmp_path)))
    e = _open(tmp_path / "work" / "p")
    e.ps.init_project("p", "P")
    e.ex.add(*_ready(e, tab))
    return e, _run(e, test_id, keys, "local_dyna", max_evaluations=len(keys) + 1)


def _best_folders(root: Path, run: str) -> dict[str, Path]:
    """최적 후보의 케이스 → 해석 작업 폴더."""
    best = json.loads(next((root / "runs" / run / "results").rglob("stage_result.json")).read_text(encoding="utf-8"))["best_candidate_id"]
    return {p.name.rsplit(".", 1)[-1]: p / "attempt-0001" for p in (root / "runs" / run / "jobs").iterdir() if f".{best}." in p.name}


def _rewrite(folder: Path, forces: dict[int, float], axis: str = "x", steps: int = 200) -> None:
    """접촉마다 최대가 다른 반정현 하중을 결과 파일에 적는다(시편 쪽은 충격 방향 -x)."""
    end = float(json.loads((folder / "deck_meta.json").read_text(encoding="utf-8"))["end_time_s"])
    rows = []
    for t in np.linspace(0.0, end, steps + 1):
        for cid, f in forces.items():
            v = {a: -f * np.sin(np.pi * t / end) if a == axis else 0.0 for a in "xyz"}
            rows.append(f"  master{cid:5d} time {t:12.5E} x {v['x']:12.5E} y {v['y']:12.5E} z {v['z']:12.5E}")
    (folder / "rcforc").write_text("\n".join(rows) + "\n", encoding="utf-8")


def _recipe(e, run: str):  # noqa: ANN001, ANN202
    """실행의 동결 계획에 실린 시험 레시피 확정본."""
    svc = e.app.publish_service
    (recipe,) = load_plan(svc._files, svc._registry, svc._catalog, run, svc._store.load(run).plan_hash).link_snapshots().values()
    return recipe


def _peaks(load) -> dict[str, float]:  # noqa: ANN001
    return {x.key: round(peak_of(x.curve).force_n, 2) for x in load.lines}


def test_chit_report_draws_the_tip_force_next_to_the_sensor(tmp_path, monkeypatch):
    e, run = _solved(tmp_path, monkeypatch, "impact", "impact.chit@1", ("emc.static_e",))
    tip = _recipe(e, run).ids.contact + 3
    for folder in _best_folders(e.root, run).values():
        _rewrite(folder, {tip: PEAKS[SPECIMEN], tip + 1: PEAKS[BACKING], tip - 1: 5.0})
    svc = e.app.publish_service
    loads = svc.specimen_loads(run)
    assert [ld.case_id for ld in loads] == ["ex_chit25", "ex_chit32"]
    for ld in loads:
        peaks = _peaks(ld)
        assert {k: peaks[k] for k in PEAKS} == PEAKS and 0 < peaks[SENSOR] != PEAKS[SPECIMEN]
        assert "보드 뒷면" in ld.note and "받침판" in ld.note
    manifest = svc.publish(run)                                           # 이 기능이 없던 때 끝난 실행도 다시 내보내면 들어간다
    pub = e.root / "runs" / run / "publish"
    page = (pub / "report.html").read_text(encoding="utf-8")
    assert page.count("소재에 가해진 하중</text>") == 2 and "받침판이 패키지를 받친 힘" in page
    table = (pub / "specimen_load.csv").read_bytes()
    assert any(f.path.endswith("publish/specimen_load.csv") for f in manifest.files)
    rows = [r for r in csv.DictReader(io.StringIO(table.decode("utf-8"))) if r["case_id"] == "ex_chit25"]
    assert len(rows) == 201 and max(float(r["specimen_force_n"]) for r in rows) == pytest.approx(90.0, abs=0.01)
    assert all(r["backing_force_n"] and r["sensor_force_n"] and not r["displacement_mm"] for r in rows)
    # 고른 곳에 저장한 사본은 리포트 옆의 표와 같다
    out = tmp_path / "저장" / "하중.csv"
    out.parent.mkdir()
    assert svc.save_specimen_loads(run, str(out)) == 2 and out.read_bytes() == table
    with pytest.raises(MatfitError) as err:
        svc.save_specimen_loads(run, str(tmp_path / "없는 폴더" / "x.csv"))
    assert "저장하지 못했습니다" in err.value.message
    # 해석 결과를 지우면 까닭을 적고, 낡은 표는 남기지 않는다
    for folder in _best_folders(e.root, run).values():
        (folder / "rcforc").unlink()
        for f in folder.glob("binout*"):
            f.unlink()
    svc.publish(run)
    page = (pub / "report.html").read_text(encoding="utf-8")
    assert UNREADABLE_NOTE in page and "소재에 가해진 하중</text>" not in page and not (pub / "specimen_load.csv").exists()
    with pytest.raises(MatfitError) as err:
        svc.save_specimen_loads(run, str(out))
    assert err.value.code == ErrorCode.INVALID_STATE and UNREADABLE_NOTE in err.value.message


@pytest.mark.parametrize(("tab", "test_id", "keys", "label"), [
    ("tape_impact", "tape.impact@1", ("tape.coh_t0", "tape.coh_g1c"), "팁이 창판에 준 힘"),
    ("tape_shear", "tape.shear@1", ("tape.coh_s0", "tape.coh_g2c"), "팁이 창판에 준 힘"),
    ("compression", "compression.impact@1", ("metal.sigma_y", "metal.etan"), "위 평판이 누른 힘")])
def test_other_impact_tests_show_both_forces(tmp_path, monkeypatch, tab, test_id, keys, label):
    e, run = _solved(tmp_path, monkeypatch, tab, test_id, keys)
    loads = e.app.publish_service.specimen_loads(run)
    assert loads and all([x.key for x in ld.lines] == [SPECIMEN, SENSOR] for ld in loads)
    assert all(label in ld.lines[0].label and _peaks(ld)[SPECIMEN] > 0 for ld in loads)
    assert "소재에 가해진 하중</text>" in (e.root / "runs" / run / "publish" / "report.html").read_text(encoding="utf-8")


def test_bending_and_the_virtual_solver(tmp_path):
    """지그가 시편을 직접 누르는 시험은 시험이 재는 하중 그대로, 검증 케이스는 검증 절에."""
    fx = make_project(tmp_path)
    app = fx.app()
    run = submit_and_run(app, fx.recipe_path)
    loads = {ld.case_id: ld for ld in app.publish_service.specimen_loads(run)}
    assert set(loads) == {"bend_a_front", "bend_a_rear", "impact_a_30", "impact_a_44", "drop_a", "drop_b"}
    assert all(ld.note == DIRECT_NOTE and [x.key for x in ld.lines] == [SPECIMEN] for ld in loads.values())
    assert loads["bend_a_front"].lines[0].curve.x_unit == "mm" and loads["drop_a"].lines[0].curve.x_unit == "s"
    page = (fx.root / "runs" / run / "publish" / "report.html").read_text(encoding="utf-8")
    check = page.split("<h2>검증 케이스")[1]
    assert "drop_a · 소재에 가해진 하중</text>" in check and "bend_a_front · 소재에 가해진 하중</text>" not in check
    before = (fx.root / "runs" / run / "publish" / "specimen_load.csv").read_bytes()
    app.publish_service.publish(run)
    assert (fx.root / "runs" / run / "publish" / "specimen_load.csv").read_bytes() == before


def test_virtual_solver_says_the_sensor_is_the_specimen_load(tmp_path):
    e = _open(tmp_path / "p")
    e.ps.init_project("p", "P")
    e.ex.add(*_ready(e, "impact"))
    run = _run(e, "impact.chit@1", ("emc.static_e",), max_evaluations=2)
    loads = e.app.publish_service.specimen_loads(run)
    assert loads and all([x.key for x in ld.lines] == [SPECIMEN] and "가상 솔버" in ld.note for ld in loads)


def test_continued_run_finds_the_loads_of_the_earlier_run(tmp_path):
    """추가 탐색: 가져온 단계의 해석은 이전 실행에 있다."""
    fx = _project(tmp_path, IMPACT_OFF)
    app = fx.app()
    parent = submit_and_run(app, fx.recipe_path)
    child = app.run_service.continue_run(parent, "impact_fit")
    _run_to_end(app, child)
    old, new = (app.publish_service.specimen_loads(r) for r in (parent, child))
    first = [ld for ld in old if ld.stage_id == "static_fit"]
    assert first and [(ld.case_id, ld.candidate_id) for ld in new if ld.stage_id == "static_fit"] == [(ld.case_id, ld.candidate_id) for ld in first]
    assert {"static_fit", "impact_fit"} <= {ld.stage_id for ld in new} and all(ld.lines for ld in new)


def test_reused_job_reads_the_raw_files_of_the_earlier_run(tmp_path, monkeypatch):
    """이전 실행의 결과를 다시 쓴 잡에는 판독 결과만 있다: 같은 입력으로 푼 이전 잡의 폴더에서 읽는다."""
    e, run = _solved(tmp_path, monkeypatch, "impact", "impact.chit@1", ("emc.static_e",))
    child = e.app.run_service.continue_run(run, "stage1")
    assert e.app.worker.run_once() == child
    assert not any((f / "rcforc").exists() for f in _best_folders(e.root, child).values())        # 최적 후보는 이전 실행의 것
    loads = e.app.publish_service.specimen_loads(child)
    assert loads and all(ld.lines for ld in loads)


def test_gpu_run_uses_the_lsdyna_check_or_says_why(tmp_path):
    e = _open(tmp_path / "p")
    e.ps.init_project("p", "P")
    e.ex.add(*_ready(e, "impact"))
    _mock_gpu(e)
    run = _run(e, "impact.chit@1", ("emc.static_e",), "mock_gpu", max_evaluations=2)
    loads = e.app.publish_service.specimen_loads(run)
    assert loads and all(ld.lines and not ld.candidate_id.endswith("_lsdyna") for ld in loads)
    jobs = e.root / "runs" / run / "jobs"
    for p in [p for p in jobs.iterdir() if "_lsdyna." in p.name]:
        shutil.rmtree(p)
    assert all(not ld.lines and ld.note == UNREADABLE_NOTE for ld in e.app.publish_service.specimen_loads(run))
    (path,) = (e.root / "recipes").glob("*.yaml")
    no_check = e.app.run_service.submit(RunRequest("recipe", f"recipes/{path.name}", profile_id="mock_gpu", lsdyna_verify=False))
    assert e.app.worker.run_once() == no_check
    loads = e.app.publish_service.specimen_loads(no_check)
    assert loads and all(not ld.lines and ld.note.startswith(GPU_NOTE) and "LS-DYNA 검증 설정" in ld.note for ld in loads)
    page = (e.root / "runs" / no_check / "publish" / "report.html").read_text(encoding="utf-8")
    assert GPU_NOTE in page and "specimen_load.csv" not in page

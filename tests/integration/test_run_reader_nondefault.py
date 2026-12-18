"""`RunReader`의 동결 `NONDEFAULT_*` 합치기와 내보내기 곡선(단계 20 A2 §9.7.2·§9.3.3, P4).

- `stage_digest` 플래그 = 기존 판독 플래그 ∪ `nondefault.json`의 그 Stage 플래그, `run_digest` 실행 `flags` = 파일의
  `flags`(Stage 행 플래그도 같은 규칙).
- 파일 없는 예전 실행: 실행 `flags` = [], Stage 플래그에 `NONDEFAULT_*` 없음, 나머지 요약은 그대로.
- `case_curves`: 계획 Stage × 케이스의 관측 대표 곡선·최선 후보 해석 곡선(재표본 없음), 모르는 케이스 → NOT_FOUND
  (`case_ids.<i>`)."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.application.nondefault import NONDEFAULT_SNAPSHOT, read_nondefault
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from tests.fixtures.make_project import make_project, submit_and_run


@pytest.fixture
def run(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=(4, 4), validation=False)
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    return fx, app, rid


def _nd(flags):
    return [f for f in flags if f.startswith("NONDEFAULT_")]


def test_digests_merge_frozen_flags_and_old_runs_still_read(run):
    fx, app, rid = run
    frozen = read_nondefault(app.project_files, rid)
    assert frozen is not None and frozen["flags"]
    rd = app.run_reader.run_digest(rid)
    assert rd["flags"] == frozen["flags"]
    for row in rd["stages"]:
        assert _nd(row["flags"]) == sorted(frozen["stages"][row["stage_id"]]), row["stage_id"]
        sd = app.run_reader.stage_digest(rid, row["stage_id"])
        assert sd["flags"] == row["flags"] and sd["flags"] == sorted(set(sd["flags"]))

    (fx.root / "runs" / rid / NONDEFAULT_SNAPSHOT).unlink()          # 예전 실행(파일 없음)
    old = app.run_reader.run_digest(rid)
    assert old["flags"] == [] and all(_nd(r["flags"]) == [] for r in old["stages"])
    strip = [{**r, "flags": [f for f in r["flags"] if not f.startswith("NONDEFAULT_")]} for r in rd["stages"]]
    assert old["stages"] == strip and {k: v for k, v in old.items() if k not in ("stages", "flags")} == {
        k: v for k, v in rd.items() if k not in ("stages", "flags")}


def test_case_curves_for_export(run):
    fx, app, rid = run
    rows = app.run_reader.case_curves(rid)
    stages = [st["stage_id"] for st in app.run_reader.plan(rid)["stages"]]
    pairs = [(r.stage_id, r.case_id) for r in rows]
    assert pairs[:2] == [("static_fit", "bend_a_front"), ("impact_fit", "impact_a_30")]
    assert [r.stage_id for r in rows] == sorted((r.stage_id for r in rows), key=stages.index)   # 계획 Stage 순
    assert all(r.candidate_id == "c0001" for r in rows if r.stage_id == "validation")
    for r in rows:
        assert r.obs is not None and r.sim is not None and r.candidate_id
        assert len(r.obs[0]) == len(r.obs[1]) > 2 and len(r.sim[0]) == len(r.sim[1]) > 2
        assert np.all(np.isfinite(r.obs[1])) and r.x_unit and r.y_unit == "N"
    assert rows[0].x_kind == "displacement" and rows[0].x_unit == "mm"
    one = app.run_reader.case_curves(rid, ("impact_a_30",))
    assert [r.case_id for r in one] == ["impact_a_30"]
    np.testing.assert_array_equal(one[0].sim[1], rows[1].sim[1])
    with pytest.raises(MatfitError) as e:
        app.run_reader.case_curves(rid, ("impact_a_30", "nope"))
    assert e.value.code == ErrorCode.NOT_FOUND and e.value.issues[0].path == "case_ids.1"

"""점 간격 1 µs의 긴 하중–시간 기록을 테이프 고속 케이스에 등록한다: 미리보기의 추천과 경고 → 등록(첫 충격만, 점은 줄이지 않음) → 종료 시간.
다른 시험의 등록은 그대로다. 데이터는 빠른 계산기로 만든 가상 곡선이다."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.curves import impact_features
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import CHIT_IMPACT
from tests.fixtures.tape_impact import CASES, FRAME_A, make_impact_project, measured, tape_impact_registered

HIT = measured(FRAME_A, CASES["imp_a"][1], end_time=6.0e-4)
PEAK = float(HIT.force.max())
CASE = "imp_a"


@pytest.fixture(scope="module")
def project(tmp_path_factory):  # noqa: ANN001, ANN201
    base = tmp_path_factory.mktemp("impact_data")
    with pytest.MonkeyPatch.context() as mp, tape_impact_registered():
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        yield make_impact_project(base)[1].project_service


def write(folder: Path, name: str, n: int, before: float, *, zero: float = 0.0, seed: int = 0) -> Path:
    t = np.arange(n) * 1.0e-6
    y = np.interp(t - before, HIT.time, HIT.force, left=0.0, right=0.0)
    y += PEAK * (zero + np.random.default_rng(seed).normal(0.0, 0.01, n))
    path = folder / name
    path.write_text("Time (s),Load (N)\n" + "".join(f"{a:.7e},{b:.6e}\n" for a, b in zip(t.tolist(), y.tolist())), encoding="utf-8")
    return path


def test_a_record_of_100_000_points_keeps_its_peak_and_a_short_end_time(project, tmp_path):
    src = write(tmp_path, "long.csv", 100_000, 0.05)
    seen = project.preview_table(src, None, CASE)
    assert seen.issues == () and seen.trim.recommended_end_index == pytest.approx(50_440, abs=60)
    target = project.import_table([src], seen.mapping, CASE).target
    f, want = impact_features(target), impact_features(replace(target, x=HIT.time, y=HIT.force))
    assert f.peak_force == pytest.approx(want.peak_force, rel=0.03) and f.impulse == pytest.approx(want.impulse, rel=0.03)
    assert np.diff(target.x).max() < 1.1e-6
    case = project.load().case(CASE)
    assert dict(case.load)["end_time"] < 1.0e-3 and project.last_data_notes == ()
    meta = project._files.read_json(f"inputs/normalized/{case.dataset_id}/meta.json")         # noqa: SLF001 - 저장한 기록 확인
    assert meta["first_load_s"] == [pytest.approx(0.050017, abs=2.0e-6)]


def test_repeats_that_were_triggered_at_different_times_are_averaged_from_the_hit(project, tmp_path):
    files = [write(tmp_path, f"r{k}.csv", 2_000, 1.0e-3 + late, seed=k) for k, late in enumerate((0.0, 4.0e-5, -3.0e-5))]
    obs = project.import_table(files, project.preview_table(files[0], None, CASE).mapping, CASE)
    assert obs.target.y.max() == pytest.approx(PEAK, rel=0.02) and len(obs.replicates) == 3
    more = project.import_table([write(tmp_path, "r9.csv", 2_000, 2.0e-4, seed=9)],
                                project.preview_table(files[0], None, CASE).mapping, CASE, append=True)
    assert more.target.y.max() == pytest.approx(PEAK, rel=0.02) and len(project.dataset_curves(CASE)) == 4


def test_a_zero_offset_is_told_before_and_after_the_import(project, tmp_path):
    src = write(tmp_path, "zero.csv", 3_000, 1.0e-3, zero=0.02)
    seen = project.preview_table(src, None, CASE)
    (issue,) = seen.issues
    assert issue.severity == "warning" and "빼고 넣으세요" in issue.message
    project.import_table([src], seen.mapping, CASE)
    assert project.last_data_notes == (issue.message,)


def test_the_command_line_keeps_the_same_part_and_tells_the_same(tmp_path, capsys):
    """CLI `data import`도 화면·도구와 같다: 첫 충격까지만 남기고, 고칠 것을 알리고, 종료 시간을 데이터에 맞춘다."""
    fx, app = make_impact_project(tmp_path)
    ps = app.project_service
    src = write(tmp_path, "zero.csv", 20_000, 1.0e-3, zero=0.02)
    want = ps.import_table([src], ps.preview_table(src, None, CASE).mapping, CASE)
    notes, load = ps.last_data_notes, dict(ps.load().case(CASE).load)
    mapping = tmp_path / "m.json"
    mapping.write_text(json.dumps({"x_column": "Time (s)", "y_column": "Load (N)", "x_kind": "time", "x_unit": "s", "y_unit": "N"}),
                       encoding="utf-8")
    capsys.readouterr()
    assert main(["--project", str(fx.root), "data", "import", "--case", CASE, "--mapping", str(mapping), str(src)]) == 0
    assert notes and f"경고: {notes[0]}" in capsys.readouterr().out
    got = fx.app().project_service
    assert np.array_equal(got.observation(CASE).target.y, want.target.y) and dict(got.load().case(CASE).load) == load


def test_other_tests_are_registered_as_before(project, tmp_path):
    src = write(tmp_path, "chit.csv", 5_000, 1.0e-3)
    project.add_case(CaseSpec("chit_1", f"spec_{FRAME_A}", CHIT_IMPACT.test_id, CHIT_IMPACT.default_jig, "front", None, "fit",
                              CHIT_IMPACT.load_defaults), join_stages=False)
    seen = project.preview_table(src, None, "chit_1")
    target = project.import_table([src], seen.mapping, "chit_1", update_end_time=False).target
    assert seen.issues == () and seen.trim.recommended_end_index == 4_999 and project.last_data_notes == ()
    assert target.x.size == 201 and target.x[-1] == pytest.approx(4.999e-3)

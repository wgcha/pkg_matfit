"""반복 시험 산포 분석: 표 가져오기 → 분석 저장 → 분위 대표 케이스 → CLI (계약 stage10-scatter.md)."""
from __future__ import annotations

import contextlib
import io
import json

import numpy as np
import pytest

from ap_pkg_matfit.application import curve_table as ct
from ap_pkg_matfit.application.scatter_service import representative_tag
from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.scatter import ScatterSpec


def _files(tmp_path, n=30, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        F = 1000.0 * rng.weibull(15)
        xp = 0.3 * rng.lognormal(0, 0.05)
        x = np.linspace(0.0, 1.25 * xp, 60)
        y = np.where(x <= xp, F * np.sin(np.pi / 2 * x / xp), F * (1 - 0.6 * (x - xp) / (0.25 * xp)))
        p = tmp_path / f"t{i + 1:03d}.csv"
        p.write_text("변위(mm),Load(N)\n" + "".join(f"{a},{b}\n" for a, b in zip(x, y)), encoding="utf-8")
        out.append(p)
    return out


def _import(project, tmp_path, n=30):
    ps = project.app().project_service
    mapping = ct.TableMapping("변위(mm)", "Load(N)", "displacement", "mm", "N")
    src = _files(tmp_path, n)
    ps.import_table(src, mapping, "bend_a_front", end_indices=tuple(59 for _ in src), update_end_time=False)
    return ps


def test_dataset_curves_roundtrip(project, tmp_path):
    ps = _import(project, tmp_path, n=5)
    curves = ps.dataset_curves("bend_a_front")
    assert [c.label for c in curves] == [f"r{i:02d}" for i in range(1, 6)]
    assert all(c.x.size == 60 for c in curves)


def test_analyze_saves_files_and_is_deterministic(project, tmp_path):
    ps = _import(project, tmp_path)
    svc = project.app().scatter
    rep = svc.analyze("bend_a_front")
    base = project.root / rep.rel_dir
    for name in ("stats.json", "features.csv", "shape.csv", "representatives.csv"):
        assert (base / name).is_file()
    stats = json.loads((base / "stats.json").read_bytes())
    assert stats["n"] == 30 and stats["method"] == "feature_quantile_shape_median"
    assert set(stats["features"]) >= {"peak_load", "peak_x", "end_x", "stiffness", "energy"}
    assert [r["tag"] for r in stats["representatives"]] == ["lo3s", "p50", "hi3s"]
    assert [r["sigma"] for r in stats["representatives"]] == [-3.0, 0.0, 3.0] and stats["spec"]["sigma"] == 3.0
    assert set(stats["features"]["peak_load"]["quantiles"]) == {"lo3s", "p50", "hi3s"} and stats["notes"]
    assert svc.analyze("bend_a_front").analysis_id == rep.analysis_id
    assert svc.analyze("bend_a_front", ScatterSpec(sigma=2.0)).analysis_id != rep.analysis_id
    by_q = svc.analyze("bend_a_front", ScatterSpec(quantiles=(0.05, 0.5, 0.95)))
    q_stats = json.loads((project.root / by_q.rel_dir / "stats.json").read_bytes())
    assert by_q.analysis_id != rep.analysis_id
    # 분위로 정한 분석의 ID 입력은 시그마가 생기기 전과 같다
    assert q_stats["spec"] == {"quantiles": [0.05, 0.5, 0.95], "families": ["normal", "lognormal", "weibull"],
                               "family": None, "n_points": 201, "exclude": []}
    assert ps.load().case("bend_a_front").dataset_id == rep.dataset_id     # 원본 케이스 불변


def test_representative_cases_created_and_refreshed(project, tmp_path):
    ps = _import(project, tmp_path)
    svc = project.app().scatter
    src = ps.load().case("bend_a_front")
    report, made = svc.make_representative_cases("bend_a_front")
    assert made == ("bend_a_front_lo3s", "bend_a_front_p50", "bend_a_front_hi3s")
    ids = [c.case_id for c in ps.load().cases]
    assert [representative_tag(c, ids, svc.source_of) for c in made] == ["lo3s", "p50", "hi3s"]
    peaks = []
    for cid, r in zip(made, report.result.representatives):
        case = ps.load().case(cid)
        assert case.test_id == src.test_id and case.role == src.role and case.dataset_id != src.dataset_id
        obs = ps.observation(cid)
        assert obs.target.y.max() == pytest.approx(dict(r.features)["peak_load"], rel=2e-3)   # 밴드 재표본(201점) 오차
        assert svc.source_of(cid) == "bend_a_front"
        peaks.append(obs.target.y.max())
    assert peaks[0] < peaks[1] < peaks[2]
    assert svc.source_of("bend_a_front") is None
    # 다시 실행(제외 반영) → 같은 케이스의 데이터셋만 교체
    _, again = svc.make_representative_cases("bend_a_front", ScatterSpec(exclude=("r01",)))
    assert again == made and len(ps.load().cases) == len(set(c.case_id for c in ps.load().cases))


def test_refuses_to_overwrite_user_case(project, tmp_path):
    ps = _import(project, tmp_path, n=5)
    ps.copy_case("bend_a_front", "bend_a_front_p50")
    with pytest.raises(MatfitError) as e:
        project.app().scatter.make_representative_cases("bend_a_front")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert ps.load().case("bend_a_front_lo3s") is None          # 검사 실패 시 아무것도 만들지 않음


def test_cli_scatter(project, tmp_path):
    _import(project, tmp_path, n=10)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(["--project", str(project.root), "--json", "data", "scatter", "--case", "bend_a_front",
                     "--quantiles", "0.1,0.5,0.9", "--make-cases"])
    assert code == 0
    out = json.loads(buf.getvalue())
    assert out["n"] == 10 and out["cases"] == ["bend_a_front_p10", "bend_a_front_p50", "bend_a_front_p90"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert main(["--project", str(project.root), "--json", "data", "scatter", "--case", "bend_a_front"]) == 0
    assert [r["tag"] for r in json.loads(buf.getvalue())["representatives"]] == ["lo3s", "p50", "hi3s"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert main(["--project", str(project.root), "data", "scatter", "--case", "bend_a_front", "--sigma", "2.5"]) == 0
    assert "  +2.5σ: peak_load=" in buf.getvalue() and "참고: " in buf.getvalue()
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(["--project", str(project.root), "data", "scatter", "--case", "nope"]) != 0
        assert main(["--project", str(project.root), "data", "scatter", "--case", "bend_a_front", "--sigma", "9"]) != 0

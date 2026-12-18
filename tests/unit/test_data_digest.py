"""반복 시험 곡선 요약(단계 20 A2 §9.12 `test_data_digest`): CoV·HIGH_SCATTER 경계(n = 2, 3), 특징량 실패 반복,
시간 축(강성 없음), NONDEFAULT_END_TIME 허용차·자동 케이스, 플래그 정렬."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain import data_digest as D
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, cov_percent
from ap_pkg_matfit.domain.scatter import FEATURES, MIN_REPLICATES


def _curve(scale: float = 1.0, *, label: str = "", time: bool = False, peak_x: float = 1.0) -> CurveSeries:
    """삼각형 곡선: 0 → 피크(peak_x, 100·scale) → 끝(2·peak_x, 20·scale)."""
    x = np.linspace(0.0, 2.0 * peak_x, 41)
    y = np.where(x <= peak_x, 100.0 * scale * x / peak_x, 100.0 * scale - 80.0 * scale * (x - peak_x) / peak_x)
    kind = AxisKind.TIME if time else AxisKind.DISPLACEMENT
    return CurveSeries(x, y, kind, AxisKind.FORCE, "s" if time else "mm", "N", source_sha256=None, label=label)


def test_constants_match_contract():
    assert MIN_REPLICATES == 3
    assert D.HIGH_SCATTER_COV_PCT == 10.0 and D.HIGH_SCATTER_FEATURES == ("peak_load", "stiffness")
    assert D.END_TIME_REL_TOL == 1e-3


def test_two_replicates_give_no_cov_and_no_high_scatter():
    rows = D.replicate_summaries([_curve(1.0, label="a"), _curve(2.0, label="b")])     # 산포가 커도 n = 2
    assert [r.name for r in rows] == ["a", "b"] and D.usable_n(rows) == 2
    cov = D.cov_table(rows)
    assert list(cov) == list(FEATURES) and all(v is None for v in cov.values())
    assert not D.high_scatter(cov)


@pytest.mark.parametrize("spread, high", [(0.05, False), (0.2, True)])
def test_three_replicates_cov_and_high_scatter(spread, high):
    scales = (1.0 - spread, 1.0, 1.0 + spread)
    rows = D.replicate_summaries([_curve(s) for s in scales])
    cov = D.cov_table(rows)
    want = cov_percent([100.0 * s for s in scales]).value_pct
    assert cov["peak_load"] == pytest.approx(want)
    assert cov["peak_x"] == pytest.approx(0.0, abs=1e-9)          # 피크 위치는 같다
    assert cov["stiffness"] is not None and D.high_scatter(cov) is high


def test_high_scatter_boundary_is_strictly_greater():
    assert not D.high_scatter({"peak_load": 10.0, "stiffness": None})
    assert D.high_scatter({"peak_load": 10.0000001, "stiffness": None})
    assert D.high_scatter({"peak_load": None, "stiffness": 12.0})
    assert not D.high_scatter({"peak_load": None, "stiffness": None, "energy": 50.0})    # 에너지는 보지 않는다


def test_failed_feature_replicate_is_left_out_of_cov():
    bad = CurveSeries(np.array([0.0, 1.0, 2.0]), np.array([0.0, -1.0, -2.0]), AxisKind.DISPLACEMENT, AxisKind.FORCE,
                      "mm", "N", source_sha256=None, label="neg")
    rows = D.replicate_summaries([_curve(0.9), _curve(1.0), bad])
    assert rows[2].features is None and rows[2].points_n == 3 and rows[2].x_last == 2.0
    assert D.usable_n(rows) == 2 and D.cov_table(rows)["peak_load"] is None     # 쓸 수 있는 반복 2개
    rows4 = D.replicate_summaries([_curve(0.9), _curve(1.0), _curve(1.1), bad])
    assert D.usable_n(rows4) == 3 and D.cov_table(rows4)["peak_load"] is not None


def test_time_axis_has_no_stiffness_cov():
    rows = D.replicate_summaries([_curve(s, time=True, peak_x=0.001) for s in (0.7, 1.0, 1.3)])
    cov = D.cov_table(rows)
    assert cov["stiffness"] is None and cov["peak_load"] > 10.0 and D.high_scatter(cov)


def test_end_time_nondefault_tolerance():
    assert not D.end_time_nondefault(False, 0.5, 0.1)                 # 자동 케이스는 언제나 거짓
    assert D.end_time_nondefault(True, 0.02, None)                    # 직접 정함 + 자동값 없음
    assert not D.end_time_nondefault(True, 0.0150, 0.015)
    assert not D.end_time_nondefault(True, 0.015 * (1 + 9e-4), 0.015)   # 화면 4 유효숫자 다시 적기(< 1e-3)
    assert D.end_time_nondefault(True, 0.015 * (1 + 1.2e-3), 0.015)
    assert D.close(1.0, 1.0005, 0.0, 1e-3) and not D.close(1.0, 1.002, 0.0, 1e-3)
    assert D.close(0.0, 1e-4, 1.0, 1e-3)                               # 0 근처는 scale


def test_flags_sorted():
    assert D.data_flags("c1", has_data=False) == ("NO_DATA:c1",)
    assert D.data_flags("c1", has_data=True, scatter_high=True, end_time_flag=True) == (
        "HIGH_SCATTER:c1", "NONDEFAULT_END_TIME:c1")
    assert D.data_flags("c1", has_data=True) == ()

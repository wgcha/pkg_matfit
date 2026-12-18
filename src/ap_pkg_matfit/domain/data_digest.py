"""반복 시험 곡선 요약(단계 20 A2 §9.3.2 `data_summary`, §9.7.2 `HIGH_SCATTER`·`NONDEFAULT_END_TIME`): 시편별 특징량,
특징량 CoV, 고산포 판정, 직접 정한 종료 시간이 자동값과 다른지. 순수 계산(NumPy), IO 없음.

- 특징량은 산포 분석과 같은 `domain/scatter.extract_features`(최대하중·피크 x·끝 x·초기 강성·에너지), CoV는
  `domain/curves.cov_percent`(표본 표준편차 / |평균| × 100).
- CoV는 특징량을 뽑은 반복이 `MIN_REPLICATES`(3)개 이상일 때만 낸다(그보다 적으면 None — 2개로는 산포를 말할 수 없다).
  특징량마다 따로 센다(시간 축 시험은 강성이 없어 None).
- `HIGH_SCATTER`: 반복 ≥ 3이고 `peak_load` 또는 `stiffness` CoV > 10 %.
- `NONDEFAULT_END_TIME`: 종료 시간을 직접 정했고(`end_time_manual`) 자동 계산값이 없거나 상대 1e-3 밖에서 다르다
  (하중 표가 `.4g` = 4 유효숫자로 보이므로 화면 값을 다시 적은 것은 기본으로 본다). 자동 종료 시간 케이스는 언제나 거짓.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

from .curves import CurveSeries, cov_percent
from .errors import MatfitError
from .scatter import FEATURES, MIN_REPLICATES, CurveFeatures, extract_features

HIGH_SCATTER_COV_PCT = 10.0                          # 이 값을 넘으면 고산포(초과, 같으면 아님)
HIGH_SCATTER_FEATURES = ("peak_load", "stiffness")   # 고산포를 보는 특징량
END_TIME_REL_TOL = 1e-3                              # 종료 시간 기본값 비교 허용차(상대)

FLAG_HIGH_SCATTER = "HIGH_SCATTER"
FLAG_NONDEFAULT_END_TIME = "NONDEFAULT_END_TIME"
FLAG_NO_DATA = "NO_DATA"


@dataclass(frozen=True, slots=True)
class ReplicateSummary:
    """반복 곡선 하나. `features`는 특징량을 뽑지 못하면(최대하중 0 이하 등) None — CoV 셈에서 빠진다."""
    name: str
    points_n: int
    x_last: float | None
    features: CurveFeatures | None


def replicate_summaries(curves: Sequence[CurveSeries]) -> tuple[ReplicateSummary, ...]:
    """반복 곡선마다 점 수·끝 x·특징량(곡선 순서 그대로)."""
    out = []
    for i, c in enumerate(curves):
        name = c.label or f"r{i + 1:02d}"
        n = int(c.x.size)
        try:
            feats: CurveFeatures | None = extract_features(c) if n else None
        except MatfitError:
            feats = None
        out.append(ReplicateSummary(name, n, float(c.x[-1]) if n else None, feats))
    return tuple(out)


def usable_n(rows: Sequence[ReplicateSummary]) -> int:
    """특징량을 뽑은 반복 수."""
    return sum(1 for r in rows if r.features is not None)


def _finite(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def cov_table(rows: Sequence[ReplicateSummary]) -> dict[str, float | None]:
    """특징량별 CoV[%](`FEATURES` 순서). 그 특징량 값이 `MIN_REPLICATES`개 미만이거나 평균 ≈ 0이면 None."""
    out: dict[str, float | None] = {}
    for name in FEATURES:
        vals = [float(v) for r in rows if r.features is not None
                for v in (r.features.get(name),) if _finite(v)]
        if len(vals) < MIN_REPLICATES:
            out[name] = None
            continue
        out[name] = cov_percent(vals).value_pct
    return out


def high_scatter(cov: Mapping[str, float | None], limit_pct: float = HIGH_SCATTER_COV_PCT) -> bool:
    """`peak_load` 또는 `stiffness` CoV가 `limit_pct`를 넘는가(값이 없으면 그 특징량은 보지 않는다)."""
    return any(_finite(cov.get(k)) and float(cov[k]) > limit_pct for k in HIGH_SCATTER_FEATURES)  # type: ignore[arg-type]


def close(a: float, b: float, scale: float, rel: float) -> bool:
    """`|a − b| ≤ rel × max(|a|, |b|, scale)` (계약 §9.7.2 허용차)."""
    return abs(a - b) <= rel * max(abs(a), abs(b), abs(scale))


def end_time_nondefault(manual: bool, end_time: float | None, auto: float | None,
                        rel_tol: float = END_TIME_REL_TOL) -> bool:
    """직접 정한 종료 시간이 기본(자동 계산값)과 다른가. 자동 종료 시간 케이스(`manual` 거짓)는 언제나 거짓, 직접 정했는데
    자동값을 구할 수 없으면 참."""
    if not manual:
        return False
    if auto is None or end_time is None or not _finite(end_time) or not _finite(auto):
        return True
    return not close(float(end_time), float(auto), 0.0, rel_tol)


def data_flags(case_id: str, *, has_data: bool, scatter_high: bool = False,
               end_time_flag: bool = False) -> tuple[str, ...]:
    """케이스 데이터 플래그(정렬): `NO_DATA:<case>`, `HIGH_SCATTER:<case>`, `NONDEFAULT_END_TIME:<case>`."""
    out = []
    if not has_data:
        out.append(f"{FLAG_NO_DATA}:{case_id}")
    if scatter_high:
        out.append(f"{FLAG_HIGH_SCATTER}:{case_id}")
    if end_time_flag:
        out.append(f"{FLAG_NONDEFAULT_END_TIME}:{case_id}")
    return tuple(sorted(out))


__all__ = ["END_TIME_REL_TOL", "FLAG_HIGH_SCATTER", "FLAG_NONDEFAULT_END_TIME", "FLAG_NO_DATA",
           "HIGH_SCATTER_COV_PCT", "HIGH_SCATTER_FEATURES", "ReplicateSummary", "close", "cov_table", "data_flags",
           "end_time_nondefault", "high_scatter", "replicate_summaries", "usable_n"]

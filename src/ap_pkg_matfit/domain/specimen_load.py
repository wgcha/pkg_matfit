"""소재(시편)에 가해진 하중(단계 33, 계약 docs/contracts/stage33-specimen-load.md).

시험이 재는 하중은 하중계가 있는 자리의 값이다. 누르개가 시편을 직접 누르는 시험(굽힘·준정적 압축·테이프 정적)은 그 값이 곧 소재에
가해진 하중이지만(`TestKind.load_at_specimen`), 시험기를 지나 센서에 닿는 시험(소형충격·테이프 고속·충격 압축)은 시험기의 관성 때문에
다르다. 그 시험은 시편에 닿은 면의 접촉력을 따로 읽어 센서 하중과 나란히 둔다. 부호는 누르는 쪽이 +다.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import numpy as np

from .curves import AxisKind, CurveSeries

SPECIMEN = "specimen"        # 충격체·누르개가 시편에 준 힘
BACKING = "backing"          # 반대편에서 시편을 받친 힘(후면 압축의 받침판 홈)
SENSOR = "sensor"            # 하중계가 잰 힘(시험 곡선과 견준 값)
LINE_KEYS = (SPECIMEN, BACKING, SENSOR)
SENSOR_LABEL = "센서 하중(시험과 견준 값)"


@dataclass(frozen=True, slots=True)
class LoadLine:
    """하중 이력 하나. 충격은 하중–시간, 정적은 하중–변위."""
    key: str
    label: str
    curve: CurveSeries


@dataclass(frozen=True, slots=True)
class SpecimenLoad:
    """케이스 하나의 하중 이력. 읽지 못했으면 `lines`가 비고 `note`에 까닭이 있다."""
    stage_id: str
    candidate_id: str
    case_id: str
    lines: tuple[LoadLine, ...] = ()
    note: str = ""

    def line(self, key: str) -> LoadLine | None:
        return next((x for x in self.lines if x.key == key), None)


@dataclass(frozen=True, slots=True)
class LoadPeak:
    force_n: float               # 최대 하중
    at: float                    # 그때의 시각 s(또는 변위 mm)
    impulse_ns: float | None     # 충격량 N·s. 하중–변위면 None


def pressing(curve: CurveSeries) -> CurveSeries:
    """접촉력을 누르는 쪽이 +가 되게 맞춘다. 닿은 면은 밀기만 하므로 음수 쪽이 더 크면 출력의 방향 규칙이 반대인 것이다."""
    y = curve.y
    return dataclasses.replace(curve, y=-y) if -float(y.min()) > float(y.max()) else curve


def peak_of(curve: CurveSeries) -> LoadPeak:
    i = int(np.argmax(curve.y))
    impulse = None
    if curve.x_kind == AxisKind.TIME:
        impulse = float(np.sum(0.5 * (curve.y[1:] + curve.y[:-1]) * np.diff(curve.x)))
    return LoadPeak(float(curve.y[i]), float(curve.x[i]), impulse)


def thinned(x: np.ndarray, y: np.ndarray, limit: int = 2000) -> tuple[np.ndarray, np.ndarray]:
    """그림용으로 점을 줄인다: 같은 수의 점씩 묶어 묶음마다 최소와 최대를 남기므로 뾰족한 최대 하중이 그대로 보인다."""
    n = x.size
    if n <= limit:
        return x, y
    edges = np.linspace(0, n, limit // 2 + 1).astype(int)
    keep = {0, n - 1}
    for a, b in zip(edges[:-1], edges[1:]):
        keep |= {a + int(np.argmin(y[a:b])), a + int(np.argmax(y[a:b]))}
    idx = np.array(sorted(keep))
    return x[idx], y[idx]


__all__ = ["BACKING", "LINE_KEYS", "SENSOR", "SENSOR_LABEL", "SPECIMEN", "LoadLine", "LoadPeak", "SpecimenLoad", "peak_of",
           "pressing", "thinned"]

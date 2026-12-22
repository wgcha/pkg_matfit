"""추가 탐색(미수렴 뒤 이어서 실행, 계약 stage17-continue): 이전 실행의 평가점으로 새 탐색 범위를 정한다(순수 함수).

규칙(키마다, 변환 좌표 = 공간의 log 눈금이면 log10, 아니면 선형)
- 탐색한 범위 = 이전 계획 범위 ∪ 실제 평가점 범위. 최선점의 정규화 위치 d = (최선 − 중심)/(폭/2) ∈ [−1, 1].
- 가장자리(|d| ≥ 0.8)이고 그 방향 한계(유효 한계 = 모델 ∩ 사용자 절대 한계)에 붙지 않음 → `edge`:
  폭 = 기준 폭(새 계획 범위 폭, 예: ×0.5~×2), 최선점을 새 범위의 뒤쪽 1/4 지점에 둔다(앞쪽 3/4 = 아직 안 본 쪽).
  예: ×4 폭이면 최선 ÷1.41 ~ 최선 ×2.83.
- 가장자리인데 그 방향 한계에 붙음 → `limit`: 더 옮길 수 없다. 안쪽처럼 좁히고 "한계에 막힘"으로 알린다.
- 안쪽 → `inside`: 최선점 중심, 폭 = clip(1.5 × 상위 k점 퍼짐, 0.5 × 기준 폭, 기준 폭), k = max(2, ⌈0.2n⌉).
  상위 점이 2개 미만이면 0.5 × 기준 폭.
- 새 범위는 유효 한계 안으로 밀어 넣고(폭 유지, 한계보다 넓으면 한계 전체) 최선점을 반드시 포함한다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Sequence

import numpy as np

from .optimization import SearchSpace

EDGE_D = 0.8              # |d| ≥ 0.8 = 가장자리(adaptive_lhs@3 SRSM과 같은 기준)
EDGE_BACK = 0.25          # 가장자리 키: 최선점을 새 범위 뒤쪽 1/4 지점에(이동 방향으로 3/4)
LIMIT_TOUCH = 0.01        # 최선점이 한계에서 (탐색한 폭 × 1%) 안이면 "붙음"
TOP_FRACTION = 0.2
SPAN_PAD = 1.5
MIN_WIDTH = 0.5           # 안쪽 키 최소 폭(기준 폭 대비): 평가점이 적어 상위 점 퍼짐이 우연히 좁아도 너무 좁히지 않는다
NO_TOP_WIDTH = 0.5

# 판정 글(`ContinueBox.notes`)은 실행 계획(`RunPlan.continuation`)에 저장되어 계획 해시에 들어가므로 저장 글은 그대로 두고
# 화면·진행 기록·에이전트에 보일 때만 바꾼다.
_PLAIN_NOTE = (("최선점이 한계에 붙어 있습니다", "현재 최적값이 한계에 닿아 있습니다"), ("최선점", "현재 최적값"))


def plain_note(text: str) -> str:
    """추가 탐색 판정 글의 표시 글(저장 값은 그대로)."""
    for old, new in _PLAIN_NOTE:
        text = text.replace(old, new)
    return text

Status = Literal["edge", "inside", "limit"]
STATUS_KO = {"edge": "가장자리 → 이동", "inside": "안쪽 → 좁힘", "limit": "한계에 막힘"}


@dataclass(frozen=True, slots=True)
class KeyContinue:
    key: str
    unit: str
    explored_lower: float       # 이전 실행이 탐색한 범위(계획 ∪ 평가점)
    explored_upper: float
    best: float                 # 이전 최선값(새 실행 첫 후보·초기값)
    lower: float                # 새 범위
    upper: float
    status: Status
    direction: int              # +1 상한 쪽, −1 하한 쪽, 0 안쪽


@dataclass(frozen=True, slots=True)
class ContinueBox:
    keys: tuple[KeyContinue, ...]
    notes: tuple[str, ...]

    @property
    def lower(self) -> tuple[float, ...]:
        return tuple(k.lower for k in self.keys)

    @property
    def upper(self) -> tuple[float, ...]:
        return tuple(k.upper for k in self.keys)

    @property
    def best(self) -> tuple[float, ...]:
        return tuple(k.best for k in self.keys)


def _fmt(v: float) -> str:
    return f"{v:.4g}"


def plan_continue(space: SearchSpace, explored_lower: Sequence[float], explored_upper: Sequence[float],
                  points: Sequence[tuple[Sequence[float], float]], best: Sequence[float]) -> ContinueBox:
    """새 탐색 범위. `space` = 이번 실행의 계획 공간(기준 폭·log 눈금·유효 한계 hard_*),
    `explored_*` = 이전 계획 범위, `points` = 이전 평가점 (값, 손실), `best` = 이전 최선점(값)."""
    d = len(space.keys)
    if not (len(explored_lower) == len(explored_upper) == len(best) == d):
        raise ValueError("차원 불일치")
    log = np.asarray(space.log_mask(), dtype=bool)

    def t(x: Sequence[float] | np.ndarray) -> np.ndarray:
        a = np.asarray(x, dtype=np.float64)
        with np.errstate(divide="ignore", invalid="ignore"):
            lg = np.where(a > 0, np.log10(np.where(a > 0, a, 1.0)), -np.inf)
        return np.where(log, lg, a)

    def inv(tv: np.ndarray) -> np.ndarray:
        out = np.asarray(tv, dtype=np.float64).copy()
        out[log] = np.power(10.0, out[log])
        return out

    hard_lo = np.asarray(space.hard_lower or space.lower, dtype=np.float64)
    hard_hi = np.asarray(space.hard_upper or space.upper, dtype=np.float64)
    b = np.clip(np.asarray(best, dtype=np.float64), hard_lo, hard_hi)     # 한계가 좁아졌으면 한계 안으로
    pts = [(np.asarray(v, dtype=np.float64), float(loss)) for v, loss in points
           if len(v) == d and math.isfinite(loss) and np.isfinite(np.asarray(v, dtype=np.float64)).all()]
    elo = np.asarray(explored_lower, dtype=np.float64)
    ehi = np.asarray(explored_upper, dtype=np.float64)
    for v, _l in pts:
        elo, ehi = np.minimum(elo, v), np.maximum(ehi, v)
    tlo, thi, tb = t(elo), t(ehi), t(b)
    hlo, hhi = t(hard_lo), t(hard_hi)
    w = thi - tlo
    safe = np.where(w > 0, w, 1.0)
    dv = np.where(w > 0, np.clip((tb - 0.5 * (tlo + thi)) / (0.5 * safe), -1.0, 1.0), 0.0)
    tol = LIMIT_TOUCH * np.where(w > 0, w, 0.0)
    with np.errstate(invalid="ignore"):
        at_hi = np.isfinite(hhi) & (hhi - tb <= tol)
        at_lo = np.isfinite(hlo) & (tb - hlo <= tol)
    up, down = dv >= EDGE_D, dv <= -EDGE_D
    edge = (up & ~at_hi) | (down & ~at_lo)
    limit = (up & at_hi) | (down & at_lo)
    # 기준 폭 = 이번 계획 범위 폭(초기값 기준 자동이면 ×0.5~×2)
    ref = t(np.asarray(space.upper, dtype=np.float64)) - t(np.asarray(space.lower, dtype=np.float64))
    ref = np.where(np.isfinite(ref) & (ref > 0), ref, np.where(w > 0, w, 1.0))
    top = sorted(pts, key=lambda p: p[1])[:max(2, math.ceil(TOP_FRACTION * len(pts)))]
    if len(top) >= 2:
        tp = np.array([t(v) for v, _l in top])
        spread = tp.max(axis=0) - tp.min(axis=0)
        narrow = np.clip(SPAN_PAD * spread, MIN_WIDTH * ref, ref)
    else:
        narrow = NO_TOP_WIDTH * ref
    width = np.where(edge, ref, narrow)
    # 새 범위 시작점: 안쪽·한계 = 최선점 중심, 가장자리 = 최선점을 뒤쪽 1/4에(이동 방향으로 3/4)
    back = np.where(edge & up, EDGE_BACK, np.where(edge & down, 1.0 - EDGE_BACK, 0.5))
    span = hhi - hlo
    new_lo = np.where(width >= span, hlo, np.minimum(np.maximum(tb - back * width, hlo), hhi - width))
    new_hi = np.where(width >= span, hhi, new_lo + width)
    lo_x = np.clip(inv(new_lo), hard_lo, hard_hi)
    hi_x = np.clip(inv(new_hi), hard_lo, hard_hi)
    lo_x, hi_x = np.minimum(lo_x, b), np.maximum(hi_x, b)                 # 반올림 보정: 최선점은 범위 안
    rows: list[KeyContinue] = []
    notes: list[str] = []
    for j, key in enumerate(space.keys):
        status: Status = "edge" if edge[j] else "limit" if limit[j] else "inside"
        direction = (1 if up[j] else -1 if down[j] else 0) if status != "inside" else 0
        rows.append(KeyContinue(key, space.units[j], float(elo[j]), float(ehi[j]), float(b[j]),
                                float(lo_x[j]), float(hi_x[j]), status, direction))
    moved = [r for r in rows if r.status == "edge"]
    stuck = [r for r in rows if r.status == "limit"]
    if moved:
        notes.append("추가 탐색: " + ", ".join(f"{r.key} {'↑' if r.direction > 0 else '↓'}" for r in moved)
                     + " — 최선점이 이전 탐색 범위 가장자리라 그 방향으로 옮깁니다")
    if stuck:
        notes.append("추가 탐색: " + ", ".join(f"{r.key} {'상한' if r.direction > 0 else '하한'}" for r in stuck)
                     + " 한계에 막힘 — 최선점이 한계에 붙어 있습니다. 절대 한계·모델 범위가 맞는지 확인하세요")
    if not moved and not stuck:
        notes.append("추가 탐색: 모든 계수의 최선점이 이전 탐색 범위 안쪽입니다 — 최선점 주변으로 좁혀 더 찾습니다. "
                     "이미 충분히 찾았다면 범위보다 재료 모델·케이스·판정 기준 문제일 수 있습니다")
    notes.append("새 범위: " + ", ".join(f"{r.key} {_fmt(r.lower)}~{_fmt(r.upper)}" for r in rows))
    return ContinueBox(tuple(rows), tuple(notes))

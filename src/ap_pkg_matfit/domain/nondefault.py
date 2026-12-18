"""기본값과 다른 설정 판정(단계 20 A2 §9.7.2, 순수): `NONDEFAULT_GATE`·`NONDEFAULT_OBJECTIVE`·`NONDEFAULT_END_TIME:<case>`·
`NONDEFAULT_BOUNDS:<key>`.

합격 기준(게이트·목적함수)은 사람만 바꾸고, 종료시간·탐색 범위는 에이전트도 바꿀 수 있지만 기본값과 다르면 결과 요약에
플래그로 드러낸다. 플래그는 경고이지 거절이 아니다. 기본값을 구하는 일(내장 리소스 게이트·목적함수, 자동 종료시간,
사용자 범위·한계를 뺀 자동 범위)은 `application/nondefault.py`가 하고, 이 모듈은 비교와 결과 모양만 정한다.

허용차 `close(a, b, scale, rel) = |a − b| ≤ rel × max(|a|, |b|, scale)`: 화면 값을 그대로 다시 적은 것은 기본으로 본다.
범위 `BOUNDS_REL_TOL = 1e-5`(재료 표 `:g` = 6 유효숫자, 다시 적으면 상대 오차 ≤ 5e-6), 종료시간 `END_TIME_REL_TOL =
1e-3`(하중 표 `.4g` = 4 유효숫자, 오차 ≤ 5e-4). `scale`은 0 근처 값용(범위는 기본 범위 폭)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from .hashing import to_jsonable

NONDEFAULT_VERSION = 1
BOUNDS_REL_TOL = 1e-5
END_TIME_REL_TOL = 1e-3

GATE_FLAG = "NONDEFAULT_GATE"
OBJECTIVE_FLAG = "NONDEFAULT_OBJECTIVE"
END_TIME_PREFIX = "NONDEFAULT_END_TIME:"
BOUNDS_PREFIX = "NONDEFAULT_BOUNDS:"
FLAG_PREFIX = "NONDEFAULT_"


def close(a: float, b: float, scale: float, rel: float) -> bool:
    """`|a − b| ≤ rel × max(|a|, |b|, scale)`. NaN이 있으면 거짓, 둘 다 같은 무한대면 참."""
    a, b = float(a), float(b)
    if math.isnan(a) or math.isnan(b):
        return False
    if a == b:
        return True
    if math.isinf(a) or math.isinf(b):
        return False
    return abs(a - b) <= float(rel) * max(abs(a), abs(b), abs(float(scale)))


def end_time_flag(case_id: str) -> str:
    return f"{END_TIME_PREFIX}{case_id}"


def bounds_flag(key: str) -> str:
    return f"{BOUNDS_PREFIX}{key}"


def is_nondefault_flag(flag: str) -> bool:
    return isinstance(flag, str) and flag.startswith(FLAG_PREFIX)


def gate_differs(plan_gate: Any, default_gate: Any | None) -> bool:
    """계획 게이트 ≠ 내장 기본(dataclass 전체 비교: 프로필 ID·정책·필수 지표·`max_rel_error_pct`·`min_r2`·파손 일치·
    사전 승인 경고). 기본을 못 구하면(None) 참."""
    return default_gate is None or plan_gate != default_gate


def objective_differs(plan_objective: Any, default_objective: Any | None) -> bool:
    """계획 목적함수 ≠ 내장 기본(dataclass 전체). 기본을 못 구하면 참(예전 기본 목적함수도 다르므로 참)."""
    return default_objective is None or plan_objective != default_objective


def end_time_differs(manual: bool, end_time: float | None, auto: float | None) -> bool:
    """사용자가 직접 정한 종료시간(`end_time_manual`)이고 (자동값 None 또는 자동값과 `END_TIME_REL_TOL` 밖). 자동 종료시간
    케이스는 언제나 거짓."""
    if not manual:
        return False
    if auto is None or end_time is None:
        return True
    return not close(end_time, auto, 0.0, END_TIME_REL_TOL)


def bounds_differ(lower: float, upper: float, limited: str, default_lower: float, default_upper: float) -> bool:
    """탐색 범위가 자동 범위(초기값 기준, 사용자 범위·한계 없음)와 `BOUNDS_REL_TOL` 밖이거나, 사용자 절대 한계가 모델
    한계를 실제로 좁혔다(`limited` ≠ "", `search_bounds.limit_side`). scale = 기본 범위 폭."""
    w = float(default_upper) - float(default_lower)
    return (not close(lower, default_lower, w, BOUNDS_REL_TOL) or not close(upper, default_upper, w, BOUNDS_REL_TOL)
            or bool(limited))


@dataclass(frozen=True, slots=True)
class FlagDetail:
    """플래그 하나의 근거: 어느 Stage에서, 계획 값과 기본값(JSON으로 바꿀 수 있는 값)."""
    flag: str
    stage_id: str | None
    plan: Any
    default: Any

    def as_dict(self) -> dict[str, Any]:
        return {"flag": self.flag, "stage_id": self.stage_id, "plan": to_jsonable(self.plan),
                "default": to_jsonable(self.default)}


@dataclass(frozen=True, slots=True)
class NondefaultReport:
    """계획 하나의 플래그(`snapshot/nondefault.json` 형식 v1): `flags`(정렬, 중복 없음), Stage별 플래그, 근거, 계산 실패 사유."""
    flags: tuple[str, ...] = ()
    stages: tuple[tuple[str, tuple[str, ...]], ...] = ()
    details: tuple[FlagDetail, ...] = ()
    error: str | None = None

    def stage_flags(self, stage_id: str) -> tuple[str, ...]:
        return dict(self.stages).get(stage_id, ())

    def as_dict(self) -> dict[str, Any]:
        return {"v": NONDEFAULT_VERSION, "flags": list(self.flags),
                "stages": {sid: list(fl) for sid, fl in self.stages},
                "details": [d.as_dict() for d in self.details], "error": self.error}

    @classmethod
    def failed(cls, reason: str) -> "NondefaultReport":
        """계산 실패(제출은 막지 않는다): 플래그 없음 + 사유."""
        return cls((), (), (), str(reason)[:300] or "unknown")


def build_report(details: Iterable[FlagDetail], stage_ids: Iterable[str] = ()) -> NondefaultReport:
    """근거 목록 → 보고서. 같은 (Stage, 플래그)는 하나만(첫 근거), `flags`·Stage별 목록은 정렬. `stage_ids`(계획 순서)의
    Stage는 플래그가 없어도 빈 목록으로 둔다."""
    seen: set[tuple[str | None, str]] = set()
    kept: list[FlagDetail] = []
    for d in details:
        key = (d.stage_id, d.flag)
        if key in seen:
            continue
        seen.add(key)
        kept.append(d)
    by_stage: dict[str, set[str]] = {str(s): set() for s in stage_ids}
    for d in kept:
        if d.stage_id is not None:
            by_stage.setdefault(d.stage_id, set()).add(d.flag)
    flags = tuple(sorted({d.flag for d in kept}))
    stages = tuple((sid, tuple(sorted(fl))) for sid, fl in sorted(by_stage.items()))
    ordered = tuple(sorted(kept, key=lambda d: (d.flag, d.stage_id or "")))
    return NondefaultReport(flags, stages, ordered, None)


__all__ = ["NONDEFAULT_VERSION", "BOUNDS_REL_TOL", "END_TIME_REL_TOL", "GATE_FLAG", "OBJECTIVE_FLAG",
           "END_TIME_PREFIX", "BOUNDS_PREFIX", "FLAG_PREFIX", "close", "end_time_flag", "bounds_flag",
           "is_nondefault_flag", "gate_differs", "objective_differs", "end_time_differs", "bounds_differ",
           "FlagDetail", "NondefaultReport", "build_report"]

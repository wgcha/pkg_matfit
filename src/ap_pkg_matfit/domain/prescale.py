"""물리 스케일 재중심(stage15): 초기점 1회 해석의 지표비로 DOE 전에 탐색 상자를 옮긴다. 순수 함수.

응답 지표 R이 대표 변수 p에 대해 R ∝ p^s이면 한 번의 로그 선형 스텝이 된다.
    log p_new = log p0 + (1/s)·log(R_test / R_sim(p0))
- 지표 → 변수 종류(`ParameterSpec.scale_kind`)와 기본 지수 s는 `METRIC_SCALING`에 고정한다.
  같은 종류의 변수가 여럿이면(예: 여러 층의 E) 같은 로그 비율만큼 함께 옮긴다(상대비 유지).
- 트리거: 예측 최적점이 현재 상자의 안쪽 절반(변환 좌표) 밖. 하중비 고정값이 아니라 변수 공간에서 판단한다.
- 이동: 상자 폭 유지, 중심만 이동, 단계당 ≤ 4배, hard 경계로 자름(닿으면 기록).
- 오판 방지: 형상 검사(해석 실패·파손 유무 불일치·겹침 부족), 같은 종류를 가리키는 지표의 부호 불일치,
  하중비 5배 초과 멈춤(입력 오류 의심). 사용자 지정 범위는 옮기지 않고 제안만 한다.
- 확인 평가: 실제 개선 ÷ 예측 개선(로그 지표비 기준) ρ로 채택(≥ 0.5)·부분 채택(≥ 0.25)·되돌림(< 0.25)을 정하고,
  두 점 할선으로 지수 s를 실측해 다음 단계에 쓴다(Wujek & Renaud 1998, Alexandrov 외 1998의 신뢰영역 비율 판정).
좌표는 최적화기 공간(log 차원은 log10, 아니면 원 단위). log가 아닌 차원은 옮기지 않는다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal, Mapping, Sequence

import numpy as np

from .objectives import Evaluation

# 지표 → (변수 종류, 기본 지수 s). 굽힘 강성 k = 48EI/L³ → E¹, 소성 붕괴하중 → σy¹, 파손 변위 → 파손 변형률¹,
# 충격 최대하중: Hertz F ∝ E*^(2/5) ~ 스프링-질량 F = v√(km) → E^0.5 사이 0.45, 접촉 시간 ∝ E^-0.45,
# 상승 기울기 ≈ 최대하중 / 상승 시간 → E^0.9(Hertz 0.8 ~ 스프링-질량 dF/dt = kv → 1 사이).
METRIC_SCALING: Mapping[str, tuple[str, float]] = {
    "stiffness": ("modulus", 1.0),
    "max_load": ("strength", 1.0),
    "failure_displacement": ("failure_strain", 1.0),
    "peak_force": ("modulus", 0.45),
    "contact_time": ("modulus", -0.45),
    "loading_slope": ("modulus", 0.9),
}
KIND_KO: Mapping[str, str] = {"modulus": "탄성계수", "strength": "항복·경화", "failure_strain": "파손 변형률"}
METRIC_KO: Mapping[str, str] = {"stiffness": "강성", "max_load": "최대하중", "failure_displacement": "파손 변위",
                                "peak_force": "최대 충격력", "contact_time": "접촉 시간",
                                "loading_slope": "상승 기울기"}

STEP_MAX_RATIO = 4.0        # 단계당 이동 한도(배)
MAX_STEPS = 2               # 재중심 단계 수 한도
STOP_RATIO = 5.0            # 초기점 지표비가 이 배수를 넘으면 멈춤(입력 확인)
STOP_NOTE = "범위 이동 멈춤"  # 멈춤 판정 진행 기록(SEARCH_SHIFTED detail)의 머리말 — 에이전트 요약 SEARCH_STOPPED 표지
CONFLICT_RATIO = 1.2        # 반대 부호 판정에서 무시하는 작은 이동(배)
ACCEPT_RHO = 0.5
REVERT_RHO = 0.25
SLOPE_CLAMP = (0.25, 2.0)   # 실측 지수 / 기본 지수 한도
MIN_PROBE_BUDGET = 8        # 재중심을 쓰는 최소 예산(초기점 + 확인 2회 뒤에도 DOE 5회 이상)


def _ratio_text(e: float) -> str:
    """로그 지표비 → '0.38' 같은 비(시험/해석)."""
    return f"{10.0 ** e:.3g}"


def _factor_text(d: float) -> str:
    return f"×{10.0 ** d:.2g}"


def metric_errors(evaluations: Sequence[Evaluation]) -> dict[str, float]:
    """케이스별 지표의 log10(시험/해석)을 지표마다 평균한다(기하평균). 스케일 표에 있는 지표만, 양수·유한값만."""
    acc: dict[str, list[float]] = {}
    for ev in evaluations:
        for m in ev.metrics:
            if m.name not in METRIC_SCALING or m.observed is None or m.simulated is None:
                continue
            o, s = float(m.observed), float(m.simulated)
            if not (math.isfinite(o) and math.isfinite(s)) or o <= 0 or s <= 0:
                continue
            acc.setdefault(m.name, []).append(math.log10(o / s))
    return {k: sum(v) / len(v) for k, v in sorted(acc.items())}


def shape_problem(status: str, evaluations: Sequence[Evaluation]) -> str:
    """스케일로 고칠 수 없는 불일치면 사유(한국어), 아니면 빈 문자열."""
    if status != "evaluated" or not evaluations or any(e.status != "evaluated" for e in evaluations):
        return "해석 실패 또는 계산 못 함"
    if any(e.failure_match is False for e in evaluations):
        return "파손 유무가 시험과 다름"
    if any("insufficient_overlap" in e.notes for e in evaluations):
        return "시험·해석 곡선 겹침 구간 부족"
    return ""


@dataclass(frozen=True, slots=True)
class ShiftPlan:
    action: Literal["move", "none", "stop", "conflict"]
    box_lo: tuple[float, ...]                 # 새 상자(변환 좌표). 이동 없으면 입력 상자
    box_hi: tuple[float, ...]
    point: tuple[float, ...]                  # 확인 평가 점(변환 좌표). 이동 없으면 입력 점
    applied: tuple[float, ...]                # 차원별 실제 이동량(변환 좌표, 0 = 안 옮김)
    kind_shift: Mapping[str, float] = field(default_factory=dict)   # 종류별 실제 이동량(평균)
    notes: tuple[str, ...] = ()


def kind_deltas(errors: Mapping[str, float], slopes: Mapping[str, float] | None = None,
                kinds: Sequence[str] = ()) -> tuple[dict[str, float], dict[str, str]]:
    """종류별 예측 이동량 Δ = mean((1/s)·log r)과 부호 불일치 종류(사유 문자열)."""
    slopes = slopes or {}
    by_kind: dict[str, list[tuple[str, float]]] = {}
    for m, e in errors.items():
        kind, s0 = METRIC_SCALING[m]
        if kinds and kind not in kinds:
            continue
        s = float(slopes.get(m, s0))
        by_kind.setdefault(kind, []).append((m, e / s))
    out: dict[str, float] = {}
    conflicts: dict[str, str] = {}
    tol = math.log10(CONFLICT_RATIO)
    for kind, items in sorted(by_kind.items()):
        ds = [d for _m, d in items]
        if max(ds) > tol and min(ds) < -tol:
            conflicts[kind] = ", ".join(f"{METRIC_KO.get(m, m)} {_factor_text(d)}" for m, d in items)
            continue
        out[kind] = sum(ds) / len(ds)
    return out, conflicts


def stop_reason(errors: Mapping[str, float], kinds: Sequence[str]) -> str:
    """옮길 종류를 가리키는 지표 중 시험/해석 비가 5배를 넘는 것이 있으면 멈춤 사유."""
    lim = math.log10(STOP_RATIO)
    bad = [(m, e) for m, e in errors.items() if METRIC_SCALING[m][0] in kinds and abs(e) > lim]
    if not bad:
        return ""
    m, e = max(bad, key=lambda t: abs(t[1]))
    return (f"초기점 {METRIC_KO.get(m, m)} 비(시험/해석) {_ratio_text(e)}가 {STOP_RATIO:g}배를 넘음 — "
            "재료값보다 입력 오류일 가능성이 큽니다. 단위·케이스·시험 데이터를 확인하세요")


def plan_shift(keys: Sequence[str], kinds: Sequence[str], logs: Sequence[bool], movable: Sequence[bool],
               point: Sequence[float], box_lo: Sequence[float], box_hi: Sequence[float],
               hard_lo: Sequence[float], hard_hi: Sequence[float], errors: Mapping[str, float], *,
               slopes: Mapping[str, float] | None = None, step: int = 1, check_stop: bool = True,
               limited: tuple[Sequence[bool], Sequence[bool]] | None = None) -> ShiftPlan:
    """현재 점·상자(변환 좌표)와 지표비로 새 상자를 정한다.

    `limited`: (하한이 사용자 절대 한계인 차원, 상한이 …)(stage17). 그 쪽에 닿으면 "절대 한계 도달"로 따로 적는다.

    `movable[j]`: 자동 범위(옮김). 아니면(사용자 지정·모델 범위) 예측이 상자 안쪽 절반 밖일 때 제안 문구만 낸다.
    `slopes`: 지표별 실측 지수(2단계). 없으면 기본 지수.
    """
    p = np.asarray(point, dtype=np.float64)
    lo = np.asarray(box_lo, dtype=np.float64)
    hi = np.asarray(box_hi, dtype=np.float64)
    hlo = np.asarray(hard_lo, dtype=np.float64)
    hhi = np.asarray(hard_hi, dtype=np.float64)
    d = len(keys)
    keep = ShiftPlan("none", tuple(lo), tuple(hi), tuple(p), (0.0,) * d)
    eligible = [j for j in range(d) if kinds[j] and logs[j]]
    present = sorted({kinds[j] for j in eligible})
    deltas, conflicts = kind_deltas(errors, slopes, present)
    notes: list[str] = []
    for kind, why in conflicts.items():
        notes.append(f"범위 유지(경고): {KIND_KO.get(kind, kind)}를 가리키는 지표 방향이 서로 반대({why}) — "
                     "케이스·시험 데이터를 확인하세요")
    movable_kinds = sorted({kinds[j] for j in eligible if movable[j]})
    if check_stop:
        why = stop_reason(errors, movable_kinds)
        if why:
            return ShiftPlan("stop", tuple(lo), tuple(hi), tuple(p), (0.0,) * d, {}, (f"{STOP_NOTE}: {why}",))
    c = 0.5 * (lo + hi)
    w = hi - lo
    move_kinds: set[str] = set()
    for j in eligible:
        delta = deltas.get(kinds[j])
        if delta is None:
            continue
        pred = p[j] + delta
        if abs(pred - c[j]) <= 0.25 * w[j]:          # 안쪽 절반
            continue
        if movable[j]:
            move_kinds.add(kinds[j])
        else:
            val = 10.0 ** pred
            notes.append(f"제안: {keys[j]} 예측 최적 ≈ {val:.3g} (고정 범위 {10.0 ** lo[j]:.3g}~{10.0 ** hi[j]:.3g}의 "
                         "안쪽 절반 밖, 자동 범위가 아니라 옮기지 않음) — 범위를 넓히거나 초기값을 바꿔 보세요")
    if not move_kinds:
        if deltas and not notes:
            why = ", ".join(f"{METRIC_KO.get(m, m)} 비 {_ratio_text(e)}" for m, e in errors.items()
                            if METRIC_SCALING[m][0] in deltas)
            notes.append(f"범위 유지: 초기점 예측 최적이 상자 안쪽 절반 안({why})")
        action: Literal["none", "conflict"] = "conflict" if conflicts and not deltas else "none"
        return ShiftPlan(action, keep.box_lo, keep.box_hi, keep.point, keep.applied, {}, tuple(notes))
    step_max = math.log10(STEP_MAX_RATIO)
    new_lo, new_hi, new_p = lo.copy(), hi.copy(), p.copy()
    applied = np.zeros(d)
    hit: list[str] = []
    hit_user: list[str] = []
    lim_lo, lim_hi = limited if limited is not None and len(limited[0]) == d else ((False,) * d, (False,) * d)
    for j in eligible:
        if not movable[j] or kinds[j] not in move_kinds:
            continue
        dj = float(np.clip(deltas[kinds[j]], -step_max, step_max))
        target = p[j] + dj
        q = float(np.clip(target, hlo[j], hhi[j]))
        if q != target:
            (hit_user if (lim_hi[j] if target > q else lim_lo[j]) else hit).append(keys[j])
        if w[j] >= hhi[j] - hlo[j]:
            a, b = hlo[j], hhi[j]
        else:
            a = q - 0.5 * w[j]
            a = min(max(a, hlo[j]), hhi[j] - w[j])
            b = a + w[j]
            a, b = min(a, q), max(b, q)                     # 반올림 보정: 점은 상자 안
        new_lo[j], new_hi[j], new_p[j] = a, b, q
        applied[j] = q - p[j]
    kind_shift = {k: float(np.mean([applied[j] for j in eligible if kinds[j] == k and movable[j]]))
                  for k in sorted(move_kinds)}
    moved = ", ".join(f"{keys[j]} {_factor_text(applied[j])}" for j in eligible if applied[j] != 0.0)
    why = ", ".join(f"{METRIC_KO.get(m, m)} 비 {_ratio_text(e)}" for m, e in errors.items()
                    if METRIC_SCALING[m][0] in move_kinds)
    notes.insert(0, f"범위 이동 {step}단계: {moved or '한계에 막혀 이동 없음'} ({why}) — 새 중심 확인 시도")
    if hit:
        notes.append(f"물리 한계 도달: {', '.join(hit)} — 모델 범위 끝까지만 옮겼습니다")
    if hit_user:
        notes.append(f"절대 한계 도달: {', '.join(hit_user)} — 사용자가 정한 절대 한계 끝까지만 옮겼습니다")
    if not moved:
        return ShiftPlan("none", keep.box_lo, keep.box_hi, keep.point, keep.applied, {}, tuple(notes[1:]))
    return ShiftPlan("move", tuple(new_lo), tuple(new_hi), tuple(new_p), tuple(applied), kind_shift, tuple(notes))


@dataclass(frozen=True, slots=True)
class ShiftJudgement:
    verdict: Literal["accept", "partial", "revert"]
    rho: float | None
    slopes: Mapping[str, float]               # 지표별 실측 지수(다음 단계용)
    note: str


def judge_shift(e0: Mapping[str, float], e1: Mapping[str, float], kind_shift: Mapping[str, float],
                slopes: Mapping[str, float] | None = None) -> ShiftJudgement:
    """확인 평가: ρ = (Σ|e0| − Σ|e1|) / (Σ|e0| − Σ|e0 − s·Δ|). 실측 지수 s' = (e0 − e1)/Δ(부호 같고 한도 안)."""
    slopes = slopes or {}
    ms = [m for m in e0 if m in e1 and kind_shift.get(METRIC_SCALING[m][0], 0.0) != 0.0]
    if not ms:
        return ShiftJudgement("revert", None, {}, "범위 이동 되돌림: 새 중심의 지표를 비교할 수 없음 — 케이스 확인")
    a0 = sum(abs(e0[m]) for m in ms)
    a1 = sum(abs(e1[m]) for m in ms)
    measured: dict[str, float] = {}
    pred_res = 0.0
    for m in ms:
        kind, s_def = METRIC_SCALING[m]
        s = float(slopes.get(m, s_def))
        dk = kind_shift[kind]
        pred_res += abs(e0[m] - s * dk)
        sm = (e0[m] - e1[m]) / dk
        lo_s, hi_s = SLOPE_CLAMP[0] * abs(s_def), SLOPE_CLAMP[1] * abs(s_def)
        if sm * s_def > 0:
            measured[m] = math.copysign(min(max(abs(sm), lo_s), hi_s), s_def)
    pred = a0 - pred_res
    act = a0 - a1
    rho = act / pred if pred > 1e-12 else (1.0 if act >= 0 else -1.0)
    s_txt = ", ".join(f"{METRIC_KO.get(m, m)} {v:.2g}" for m, v in measured.items())
    if rho >= ACCEPT_RHO:
        return ShiftJudgement("accept", rho, measured,
                              f"범위 이동 채택(ρ {rho:.2f})" + (f": 실측 지수 {s_txt}" if s_txt else ""))
    if rho >= REVERT_RHO:
        return ShiftJudgement("partial", rho, measured, f"범위 이동 부분 채택(ρ {rho:.2f}) — 더 옮기지 않고 DOE 진행")
    return ShiftJudgement("revert", rho, measured,
                          f"범위 이동 되돌림(ρ {rho:.2f}): 원래 상자에서 이동 방향으로만 넓힘 — "
                          "변수 무감도 또는 케이스 불일치 의심")


def widen_toward(box_lo: Sequence[float], box_hi: Sequence[float], applied: Sequence[float],
                 hard_lo: Sequence[float], hard_hi: Sequence[float]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """되돌림: 이전 상자를 이동 방향으로만 이동량만큼 넓힌다(hard로 자름)."""
    lo = np.asarray(box_lo, dtype=np.float64).copy()
    hi = np.asarray(box_hi, dtype=np.float64).copy()
    a = np.asarray(applied, dtype=np.float64)
    hi = np.where(a > 0, np.minimum(hi + a, np.asarray(hard_hi, dtype=np.float64)), hi)
    lo = np.where(a < 0, np.maximum(lo + a, np.asarray(hard_lo, dtype=np.float64)), lo)
    return tuple(float(v) for v in lo), tuple(float(v) for v in hi)

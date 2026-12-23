"""DCB·ENF 곡선으로 정할 수 있는 계수 판정과 초기값 추정(계약 stage27-tape-static §6).

계수 이름은 `ModeLaw`의 `modulus`·`strength`·`energy`·`fg`다(시험 방향에 따라 재료 파라미터로 옮기는 것은 부르는 쪽).
빠른 계산기(`tape_beam`)만 쓰는 순수 계산이고 난수가 없다. 추정은 몇 초 걸릴 수 있어 화면에서는 UI 스레드 밖에서 부른다.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np

from .cohesive import ModeLaw
from .errors import ErrorCode, MatfitError
from .tape_beam import BeamCase, beam_curve, initial_stiffness, support_length

NAMES: tuple[str, ...] = ("modulus", "strength", "energy", "fg")
_LABELS = {"modulus": "강성 계수", "strength": "최대 응력", "energy": "파괴 에너지", "fg": "평탄 구간 몫 fg"}

IDENTIFY_STEPS = 40                # 분할은 계산기 기본값(60분할은 뻣뻣한 접착제에서 분할 오차가 민감도로 보인다)
CHANGE = 1.1                       # 민감도를 볼 때 값에 곱하고 나누는 비

FIT_ELEMENTS, FIT_STEPS = 60, 30   # 추정에서 되풀이하는 계산의 분할·변위 스텝
STIFFNESS_RANGE = (0.1, 1e5)       # 강성 계수/두께 N/mm³를 찾는 범위
SLOPE_PART = 0.2                   # 초기 강성을 재는 구간(최대 하중의 비율)
MIN_POINTS = 10
GOOD_FIT, POOR_START, REFERENCE_ONLY = 0.003, 0.015, 0.05        # 하중 차이 rms / 최대 하중
STRENGTH_STARTS = (0.2, 1.0)       # 강도 출발값 √(K·G)의 배수. 1.0은 법칙이 성립하는 한도에 가까워 엉뚱한 골에 잘 빠진다
MAX_ROUNDS = 8
LOG_STEP, LOG_LIMIT = 0.05, 1.1    # 로그 공간의 차분 간격, 한 걸음 한도


@dataclass(frozen=True, slots=True)
class ParamSense:
    """계수 하나의 판정. `rms` = 값의 로그 변화 1에 대한 하중 변화의 rms ÷ 최대 하중."""
    name: str
    rms: float
    status: Literal["fit", "weak", "correlated"]
    partner: str = ""              # correlated: 짝이 되는 계수
    correlation: float = 0.0       # correlated: 짝과의 상관(크기)


@dataclass(frozen=True, slots=True)
class BeamEstimate:
    modulus: float
    strength: float
    energy: float
    fg: float
    fit_error: float               # 하중 차이 rms ÷ 최대 하중
    senses: tuple[ParamSense, ...]
    notes: tuple[str, ...]


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


# ---------------------------------------------------------------- 정할 수 있는 계수

def identify(case: BeamCase, law: ModeLaw, end_mm: float, *, rms_min: float = 0.01,
             corr_max: float = 0.9) -> tuple[ParamSense, ...]:
    """이 시편·재료 수준에서 하중 곡선으로 계수마다 정할 수 있는지. 결과 순서는 `NAMES`."""
    base = beam_curve(case, law, end_mm, steps=IDENTIFY_STEPS).force
    slopes = np.zeros((len(NAMES), base.size))
    for i, name in enumerate(NAMES):
        ends = []
        for change in (math.log(CHANGE), -math.log(CHANGE)):
            moved = replace(law, **{name: getattr(law, name) * math.exp(change)})
            if moved.issue(case.tape_mm):                    # 법칙이 성립하지 않는 쪽은 가운데 값으로 한쪽 차분
                ends.append((0.0, base))
            else:
                ends.append((change, beam_curve(case, moved, end_mm, steps=IDENTIFY_STEPS).force))
        (up, high), (down, low) = ends
        slopes[i] = (high - low) / (up - down) / base.max()
    rms = np.sqrt((slopes ** 2).mean(axis=1))
    unit = slopes / np.maximum(np.linalg.norm(slopes, axis=1), 1e-300)[:, None]
    corr = np.abs(unit @ unit.T)
    found: dict[int, ParamSense] = {}
    accepted: list[int] = []
    for i in np.argsort(-rms, kind="stable").tolist():
        partner = max(accepted, key=lambda j: corr[i, j], default=None)
        if rms[i] < rms_min:
            found[i] = ParamSense(NAMES[i], float(rms[i]), "weak")
        elif partner is not None and corr[i, partner] >= corr_max:
            found[i] = ParamSense(NAMES[i], float(rms[i]), "correlated", NAMES[partner], float(corr[i, partner]))
        else:
            found[i] = ParamSense(NAMES[i], float(rms[i]), "fit")
            accepted.append(i)
    return tuple(found[i] for i in range(len(NAMES)))


# ---------------------------------------------------------------- 초기값 추정

def _measured(displacement: np.ndarray, force: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    d, p = np.asarray(displacement, dtype=float), np.asarray(force, dtype=float)
    if d.ndim != 1 or d.shape != p.shape:
        raise _invalid("변위와 하중은 같은 개수의 값이어야 합니다")
    if d.size < MIN_POINTS:
        raise _invalid(f"측정 점이 {d.size}개뿐입니다. {MIN_POINTS}개 이상이 필요합니다")
    if not (np.isfinite(d).all() and np.isfinite(p).all()):
        raise _invalid("측정 곡선에 숫자가 아닌 값이 있습니다")
    if not (np.diff(d) > 0).all() or d[-1] <= 0:
        raise _invalid("변위는 점마다 늘어나야 합니다(되돌린 구간이나 같은 값이 있으면 빼고 넣으세요)")
    if p.max() <= 0:
        raise _invalid("하중의 최댓값이 0보다 커야 합니다(부호가 반대인지 확인하세요)")
    return d, p


def _first_slope(d: np.ndarray, p: np.ndarray) -> float:
    """원점을 지나는 초기 기울기: 최대 하중 전, 그 20 %까지의 점(3개가 안 되면 앞 3점)."""
    use = (p <= SLOPE_PART * p.max()) & (np.arange(p.size) <= int(p.argmax()))
    if use.sum() < 3:
        use[:3] = True
    return float(d[use] @ p[use] / (d[use] @ d[use]))


def _modulus_from_slope(case: BeamCase, slope: float) -> tuple[float, tuple[float, float]]:
    """초기 강성이 slope가 되는 강성 계수(범위를 넘으면 끝값)와, 범위 양 끝의 초기 강성."""
    def stiffness(per_mm: float) -> float:
        return initial_stiffness(case, ModeLaw(per_mm * case.tape_mm, 1e-3, 1.0))

    low, high = STIFFNESS_RANGE
    ends = stiffness(low), stiffness(high)
    if slope <= ends[0]:
        return low * case.tape_mm, ends
    if slope >= ends[1]:
        return high * case.tape_mm, ends
    for _ in range(24):
        middle = math.sqrt(low * high)
        low, high = (middle, high) if stiffness(middle) < slope else (low, middle)
    return math.sqrt(low * high) * case.tape_mm, ends


def _first_energy(case: BeamCase, d: np.ndarray, p: np.ndarray, slope: float, modulus: float) -> float:
    """단순 보 이론의 파괴 에너지: DCB는 최대 하중점, ENF는 초기 직선에서 5 % 벗어난 점(앞 3점 제외)."""
    b, e, h, a = case.width_mm, case.e_mpa, case.arm_mm, case.crack_mm
    if case.kind == "dcb":
        reach = a + support_length(case, ModeLaw(modulus, 1.0, 1.0))      # 균열 끝 회전 보정
        return float(p.max()) ** 2 * reach ** 2 / (b * e * b * h ** 3 / 12)
    off = np.nonzero(p[3:] < 0.95 * slope * d[3:])[0]
    load = p[off[0] + 3] if off.size else p[-1]
    return 9 * float(load) ** 2 * a ** 2 / (16 * b ** 2 * e * h ** 3)


def _law(case: BeamCase, x: np.ndarray, fg: float) -> ModeLaw:
    """로그 값 (강성 계수, 최대 응력, 파괴 에너지) → 법칙. 성립 조건을 어기면 파괴 에너지를 하한의 1.05배로 올린다."""
    modulus, strength, energy = (float(v) for v in np.exp(x))
    lowest = strength ** 2 * case.tape_mm / (2 * modulus * (1 - fg))
    return ModeLaw(modulus, strength, max(energy, 1.05 * lowest), fg)


def _least_squares(residual: Callable[[np.ndarray], np.ndarray], x: np.ndarray,
                   limits: tuple[float, float]) -> tuple[np.ndarray, float]:
    """로그 공간의 감쇠 최소제곱(LM). 첫 값(강성 계수)은 limits 안에 둔다. 결과 (x, 오차 rms)."""
    r = residual(x)
    error, damping = float(np.sqrt((r ** 2).mean())), 1e-2
    for _ in range(MAX_ROUNDS):
        slope = np.stack([(residual(x + LOG_STEP * axis) - r) / LOG_STEP for axis in np.eye(x.size)], axis=1)
        normal, pull = slope.T @ slope, slope.T @ r
        before = error
        for _ in range(4):
            move = np.linalg.solve(normal + damping * np.diag(np.diag(normal) + 1e-9), -pull)
            trial = x + np.clip(move, -LOG_LIMIT, LOG_LIMIT)
            trial[0] = np.clip(trial[0], *limits)
            left = residual(trial)
            now = float(np.sqrt((left ** 2).mean()))
            if now < error:
                x, r, error, damping = trial, left, now, max(damping / 5, 1e-6)
                break
            damping *= 8
        if error <= GOOD_FIT or before - error < 0.02 * before:
            break
    return x, error


def _notes(senses: tuple[ParamSense, ...], fit_error: float, fg: float, slope: float,
           reachable: tuple[float, float]) -> tuple[str, ...]:
    out = []
    if fit_error > REFERENCE_ONLY:
        out.append(f"계산 곡선과 측정 곡선의 차이가 최대 하중의 {100 * fit_error:.1f} %로 큽니다. "
                   f"추정값은 참고용으로만 보세요")
    if not 0.95 * reachable[0] <= slope <= 1.05 * reachable[1]:
        out.append(f"측정한 초기 강성 {slope:.4g} N/mm는 이 시편에서 나올 수 있는 범위 {reachable[0]:.4g} ~ "
                   f"{reachable[1]:.4g} N/mm를 벗어납니다. 팔의 탄성계수와 치수, 지그가 늘어난 양을 확인하세요")
    for s in senses:
        if s.name == "fg" or s.status == "fit":
            continue
        if s.status == "weak":
            why = "값을 10 % 바꿔도 하중이 최대 하중의 0.1 %도 변하지 않습니다"
        else:
            why = f"{_LABELS[s.partner]} 값을 바꿀 때와 하중이 거의 같은 모양으로 변합니다(상관 {s.correlation:.2f})"
        out.append(f"{_LABELS[s.name]}: 이 시험 곡선으로는 정할 수 없음 — {why}. 다른 자료의 값을 쓰세요")
    out.append(f"{_LABELS['fg']}는 맞추지 않고 {fg:g}에 고정했습니다")
    return tuple(out)


def estimate(case: BeamCase, displacement: np.ndarray, force: np.ndarray, *, fg: float = 0.3) -> BeamEstimate:
    """측정한 하중–변위 곡선에서 강성 계수·최대 응력·파괴 에너지의 초기값을 찾는다(`fg`는 고정)."""
    if not 0 <= fg < 1:
        raise _invalid(f"평탄 구간 몫 fg는 0 이상 1 미만이어야 합니다: {fg:g}")
    d, p = _measured(displacement, force)
    peak, end = float(p.max()), float(d[-1])
    slope = _first_slope(d, p)
    modulus, reachable = _modulus_from_slope(case, slope)
    energy = max(_first_energy(case, d, p, slope, modulus), 1e-6)
    strength = math.sqrt(modulus / case.tape_mm * energy)

    def residual(x: np.ndarray) -> np.ndarray:
        curve = beam_curve(case, _law(case, x, fg), end, steps=FIT_STEPS, elements=FIT_ELEMENTS)
        return (np.interp(d, curve.displacement, curve.force) - p) / peak

    low, high = (math.log(k * case.tape_mm) for k in STIFFNESS_RANGE)
    best, fit_error = np.zeros(3), math.inf
    for share in STRENGTH_STARTS:                            # 첫 출발값에서 잘 맞지 않으면 다른 골에 빠진 것일 수 있다
        x, error = _least_squares(residual, np.log([modulus, share * strength, energy]), (low, high))
        if error < fit_error:
            best, fit_error = x, error
        if fit_error <= POOR_START:
            break
    law = _law(case, best, fg)
    senses = identify(case, law, end)
    return BeamEstimate(law.modulus, law.strength, law.energy, fg, fit_error, senses,
                        _notes(senses, fit_error, fg, slope, reachable))


__all__ = ["BeamEstimate", "NAMES", "ParamSense", "estimate", "identify"]

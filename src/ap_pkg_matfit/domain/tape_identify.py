"""DCB·ENF 곡선으로 정할 수 있는 계수 판정과 초기값 추정(계약 stage27-tape-static §6).

계수 이름은 `ModeLaw`의 `modulus`·`strength`·`energy`·`fg`다(시험 방향에 따라 재료 파라미터로 옮기는 것은 부르는 쪽).
빠른 계산기(`tape_beam`)만 쓰는 순수 계산이고 난수가 없다. 추정은 몇 초 걸릴 수 있어 화면에서는 UI 스레드 밖에서 부른다.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import product
from typing import Literal

import numpy as np

from .cohesive import ModeLaw
from .errors import ErrorCode, MatfitError
from .tape_beam import BeamCase, BeamCurve, beam_curve, initial_stiffness

NAMES: tuple[str, ...] = ("modulus", "strength", "energy", "fg")
_LABELS = {"modulus": "강성 계수", "strength": "최대 응력", "energy": "파괴 에너지", "fg": "평탄 구간 비율 fg"}

IDENTIFY_STEPS = 40                # 분할은 계산기 기본값(60분할은 뻣뻣한 접착제에서 분할 오차가 민감도로 보인다)
CHANGE = 1.1                       # 민감도를 볼 때 값에 곱하고 나누는 비
RMS_MIN, CORR_MAX = 0.01, 0.9      # 이보다 작으면 weak, 이미 받아들인 계수와 이 이상 닮으면 correlated

SCAN, FINE = (120, 30), (120, 60)  # 추정에서 되풀이하는 계산의 (분할, 변위 스텝): 출발값 고르기와 첫 맞춤, 마무리
STIFFNESS_RANGE = (0.1, 1e5)       # 강성 계수/두께 N/mm³를 찾는 범위
SLOPE_PART = 0.2                   # 초기 강성을 재는 구간(최대 하중의 비율)
MIN_POINTS = 10
OFF_LINE = 0.95                    # 초기 직선의 이 몫 아래로 내려가면 직선에서 벗어난 것으로 본다
GROWING = (0.3, 0.95)              # DCB에서 최대 하중 뒤 하중이 이 몫 안인 점은 균열이 자라는 중이다
MODULUS_STARTS = (1.0, 4.0)        # 출발값 묶음: 초기 강성으로 구한 강성 계수의 배수(곡선이 일찍 휘면 작게 나온다)
STRENGTH_STARTS = (0.06, 0.16, 0.4, 1.0)      # √(K·G)의 배수
ENERGY_STARTS = (1.0, 3.0)         # 파괴 에너지 출발값이 하한뿐일 때(ENF, 균열이 자라지 않은 DCB)의 배수
TRY_BEST = 2                       # 끝까지 맞춰 보는 출발값 수
HOP_STRENGTH = (0.7, 1.4)
WELL_FIT = 0.003                   # 오차가 이것과 잡음을 합친 값의 1.2배 아래면 다른 출발값을 끝까지 맞춰 보지 않는다
ROUGH_STOP, FINE_STOP = 0.05, 0.01 # 한 번에 오차가 이 비율보다 적게 줄면 멈춘다
MAX_ROUNDS = 10
LOG_STEP, LOG_LIMIT = 0.05, 1.1    # 로그 공간의 차분 간격, 한 걸음 한도
REFERENCE_ONLY = 0.05              # 하중 차이 rms / 최대 하중: 넘으면 추정값은 참고용

TOO_STIFF = 1.1                    # 측정 초기 강성 / 테이프가 아주 뻣뻣할 때의 강성: 넘으면 자료나 팔 값이 틀린 것
TOO_SOFT = 0.9                     # 가장 연한 점착제에서 나올 강성의 이 몫보다 낮아도 틀린 것
# 연한 점착제의 강성 계수 MPa(E 0.06 ~ 1.8, ν 0.49). 아래쪽은 옆으로 자유로울 때의 E·G, 위쪽은 판 사이에 갇혀 17배 뻣뻣해진 값
SOFT_TAPE = {"dcb": (0.06, 31.0), "enf": (0.02, 10.0)}

DRIFT_BEND, DRIFT_ZERO = 0.05, 0.05  # 흔들림을 볼 때 변위에 넣는 오차: 장비가 휜 양(처음 기울기에서 변위의 몫), 영점 mm
DRIFT_MAX = 0.07                   # 값의 로그 변화가 이보다 크면 변위 오차에 약하다(근거: 계약 §6의 표)
DRIFT_RIDGE = 1e-6                 # 하중 변화의 제곱 평균이 이보다 작은 계수는 움직이지 않는 것으로 푼다
DRIFT_TRIM = 0.05                  # 하중이 가장 크게 바뀌는 점 가운데 빼고도 풀어 보는 몫


@dataclass(frozen=True, slots=True)
class ParamSense:
    """계수 하나의 판정. `rms` = 값의 로그 변화 1에 대한 하중 변화의 rms ÷ 최대 하중."""
    name: str
    rms: float
    status: Literal["fit", "weak", "correlated"]
    partner: str = ""              # correlated: 짝이 되는 계수
    correlation: float = 0.0       # correlated: 짝과의 상관(크기)


@dataclass(frozen=True, slots=True)
class ParamDrift:
    """변위에 작은 오차가 섞였을 때 추정값이 달라지는 정도(로그 변화의 크기). `bend` = 장비가 휜 양이 처음 기울기에서 변위의
    `DRIFT_BEND`만큼, `zero` = 영점이 `DRIFT_ZERO` mm."""
    name: str
    bend: float
    zero: float

    @property
    def worst(self) -> float:
        return max(self.bend, self.zero)

    @property
    def steady(self) -> bool:
        return self.worst <= DRIFT_MAX


@dataclass(frozen=True, slots=True)
class BeamEstimate:
    modulus: float
    strength: float
    energy: float
    fg: float
    fit_error: float               # 하중 차이 rms ÷ 최대 하중
    senses: tuple[ParamSense, ...]
    notes: tuple[str, ...]
    stiffness_ratio: float         # 측정한 초기 강성 ÷ 테이프가 아주 뻣뻣할 때의 계산 초기 강성(1을 넘을 수 없는 값)
    drifts: tuple[ParamDrift, ...]  # 강성 계수·최대 응력·파괴 에너지
    doubt: Literal["", "misfit", "stiffness"]  # 자료 전체를 믿기 어려운 까닭: 곡선이 맞지 않음, 있을 수 없는 초기 강성


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


# ---------------------------------------------------------------- 정할 수 있는 계수

def _slopes(case: BeamCase, law: ModeLaw, end_mm: float) -> tuple[BeamCurve, np.ndarray]:
    """(이 법칙의 곡선, 계수(`NAMES` 순서)마다 값의 로그 변화 1에 대한 하중 변화 ÷ 최대 하중)."""
    curve = beam_curve(case, law, end_mm, steps=IDENTIFY_STEPS)
    base = curve.force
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
    return curve, slopes


def _senses(slopes: np.ndarray, rms_min: float, corr_max: float) -> tuple[ParamSense, ...]:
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


def identify(case: BeamCase, law: ModeLaw, end_mm: float, *, rms_min: float = RMS_MIN,
             corr_max: float = CORR_MAX) -> tuple[ParamSense, ...]:
    """이 시편·재료 수준에서 하중 곡선으로 계수마다 정할 수 있는지. 결과 순서는 `NAMES`."""
    return _senses(_slopes(case, law, end_mm)[1], rms_min, corr_max)


def _drifts(d: np.ndarray, curve: BeamCurve, slopes: np.ndarray) -> tuple[ParamDrift, ...]:
    """변위에 작은 오차를 섞었을 때 다시 맞춘 값이 얼마나 달라지는가. 보를 다시 풀지 않는다.

    찾은 곡선을 옆으로 민 하중 변화 dF에서 Δ(로그 값) = (JᵀJ)⁻¹Jᵀ·dF를 구한다(J = 측정 점마다의 `slopes`). 오차는 더하고 빼는
    양쪽을 보고 큰 쪽을 쓴다. 하중이 갑자기 떨어지는 끝의 한두 점만으로 값이 정해진 것처럼 보일 수 있어, 가장 크게 바뀌는 점들을
    뺀 풀이도 함께 본다. 요소 크기 때문에 스텝마다 오르내리는 기울기는 이웃과 고르게 한다."""
    x, load = curve.displacement, curve.force / curve.force.max()
    even = slopes[:3].copy()
    even[:, 1:-1] = (slopes[:3, :-2] + 2 * slopes[:3, 1:-1] + slopes[:3, 2:]) / 4
    grads = np.stack([np.interp(d, x, row) for row in even], axis=1)
    bend, still = DRIFT_BEND * load * x[1] / load[1], np.interp(d, x, load)
    change = np.stack([np.interp(d, np.maximum.accumulate(x + sign * by), load) - still
                       for by in (bend, np.full(x.size, DRIFT_ZERO)) for sign in (1, -1)], axis=1)
    calm = np.argsort(np.linalg.norm(grads, axis=1), kind="stable")[:d.size - math.ceil(DRIFT_TRIM * d.size)]
    moved = np.stack([np.linalg.solve(g.T @ g + DRIFT_RIDGE * len(g) * np.eye(3), g.T @ c)
                      for g, c in ((grads, change), (grads[calm], change[calm]))])
    size = np.abs(moved).max(axis=0)                         # (계수, 휨 ±·영점 ±)
    return tuple(ParamDrift(name, float(max(row[:2])), float(max(row[2:]))) for name, row in zip(NAMES, size))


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


def _stiffness(case: BeamCase, modulus: float) -> float:
    return initial_stiffness(case, ModeLaw(modulus, 1e-6 * modulus, 1.0))


def _modulus_from_slope(case: BeamCase, slope: float) -> float:
    """초기 강성이 slope가 되는 강성 계수. 찾는 범위를 넘으면 끝값."""
    low, high = (k * case.tape_mm for k in STIFFNESS_RANGE)
    if slope <= _stiffness(case, low):
        return low
    if slope >= _stiffness(case, high):
        return high
    for _ in range(24):
        middle = math.sqrt(low * high)
        low, high = (middle, high) if _stiffness(case, middle) < slope else (low, middle)
    return math.sqrt(low * high)


def _first_energy(case: BeamCase, d: np.ndarray, p: np.ndarray, slope: float) -> tuple[float, bool]:
    """단순 보 이론의 파괴 에너지와, 그것이 참값에 가까운지(아니면 하한일 뿐이다).

    DCB는 점마다 하중/변위로 유효 균열 길이 L = (1.5·E·I·δ/P)^⅓를 구하면 P²L²/(b·E·I)가 그때의 에너지 해방률이다. 균열이
    자라는 동안 일정하므로 그 점들의 중앙값을 쓴다(최대 하중에서의 값은 0.55 ~ 0.95배). ENF는 초기 직선에서 벗어나 다시
    돌아오지 않는 첫 점의 하중을 쓴다(처음 벗어난 점은 잡음에 걸린다)."""
    b, e, h, a = case.width_mm, case.e_mpa, case.arm_mm, case.crack_mm
    if case.kind == "enf":
        on_line = np.nonzero(p >= OFF_LINE * slope * d)[0]
        load = float(p[min(on_line[-1] + 1, p.size - 1) if on_line.size else 0])
        return 9 * load ** 2 * a ** 2 / (16 * b ** 2 * e * h ** 3), False
    bending, top = e * b * h ** 3 / 12, int(p.argmax())
    share = p / p[top]
    use = (np.arange(p.size) > top) & (share > GROWING[0]) & (share < GROWING[1])
    grown = int(use.sum()) >= 3
    if not grown:
        use = np.arange(p.size) == top
    release = p[use] ** 2 * (1.5 * bending * np.maximum(d[use], 0.0) / p[use]) ** (2 / 3) / (b * bending)
    return float(np.median(release)), grown


def _law(case: BeamCase, x: np.ndarray, fg: float) -> ModeLaw:
    """로그 값 (강성 계수, 최대 응력, 파괴 에너지) → 법칙. 성립 조건을 어기면 파괴 에너지를 하한의 1.05배로 올린다."""
    modulus, strength, energy = (float(v) for v in np.exp(x))
    lowest = strength ** 2 * case.tape_mm / (2 * modulus * (1 - fg))
    return ModeLaw(modulus, strength, max(energy, 1.05 * lowest), fg)


def _rms(r: np.ndarray) -> float:
    return float(np.sqrt((r ** 2).mean()))


def _noise(p: np.ndarray) -> float:
    """이웃한 세 점의 꺾임으로 어림한 측정 잡음의 표준편차."""
    return float(np.median(np.abs(np.diff(p, 2)))) / (0.6745 * math.sqrt(6.0))


def _least_squares(residual: Callable[[np.ndarray], np.ndarray], x: np.ndarray, limits: tuple[float, float], stop: float,
                   slopes: np.ndarray | None = None) -> tuple[np.ndarray, float, np.ndarray]:
    """로그 공간의 감쇠 최소제곱(LM). 첫 값(강성 계수)은 limits 안에 둔다. 결과 (x, 오차 rms, 기울기 행렬).

    기울기는 차분으로 구한 뒤 걸음마다 실제 변화로 고쳐 쓰고(Broyden), 오차가 `stop` 비율보다 적게 줄면 차분으로 다시 구해
    본다. 새로 구한 기울기로도 줄지 않을 때만 멈춘다."""
    r = residual(x)
    error, damping, fresh, renew = _rms(r), 1e-2, False, slopes is None
    for _ in range(MAX_ROUNDS):
        if renew:
            slopes = np.stack([(residual(x + LOG_STEP * axis) - r) / LOG_STEP for axis in np.eye(x.size)], axis=1)
            fresh, renew = True, False
        normal, pull = slopes.T @ slopes, slopes.T @ r
        before = error
        for _ in range(3 if fresh else 1):
            move = np.linalg.solve(normal + damping * np.diag(np.diag(normal) + 1e-9), -pull)
            trial = x + np.clip(move, -LOG_LIMIT, LOG_LIMIT)
            trial[0] = np.clip(trial[0], *limits)
            left = residual(trial)
            now = _rms(left)
            if now < error:
                moved = trial - x
                slopes = slopes + np.outer(left - r - slopes @ moved, moved) / (moved @ moved)
                x, r, error, damping = trial, left, now, max(damping / 5, 1e-6)
                break
            damping *= 8
        if before - error >= stop * before:
            fresh = False
        elif fresh:
            break
        else:
            renew = True
    return x, error, slopes


def _stiffness_note(case: BeamCase, ratio: float, rigid: float) -> str:
    """측정한 초기 강성이 이상하면 볼 것. 곡선만으로는 틀린 자료와 연한 테이프를 가를 수 없어 조건을 붙여 알린다."""
    said = f"측정한 초기 강성이 테이프가 아주 뻣뻣할 때({rigid:.4g} N/mm)의 {ratio:.2f}배입니다"
    if ratio > TOO_STIFF:
        return f"{said}. 1배를 넘을 수 없으니 판 치수와 재료, 하중 단위, 하중이 시편 전체 폭의 값인지 확인하세요"
    check = "하중이 반폭 값이거나 변위에 장비가 휜 양이 섞였는지 확인하세요"
    softest, soft = (_stiffness(case, modulus) / rigid for modulus in SOFT_TAPE[case.kind])
    if ratio < TOO_SOFT * softest:
        return f"{said}. 가장 연한 점착제({softest:.2f}배)보다도 낮으니 {check}"
    if ratio < soft:
        return f"{said}. 연한 점착제라면 정상이지만 구조용 접착제라면 {check}"
    return ""


def _doubt(case: BeamCase, fit_error: float, ratio: float, rigid: float) -> Literal["", "misfit", "stiffness"]:
    if fit_error > REFERENCE_ONLY:
        return "misfit"
    softest = _stiffness(case, SOFT_TAPE[case.kind][0]) / rigid
    return "stiffness" if ratio > TOO_STIFF or ratio < TOO_SOFT * softest else ""


def _notes(senses: tuple[ParamSense, ...], fit_error: float, fg: float, stiffness: str, grown: bool) -> tuple[str, ...]:
    out = []
    if fit_error > REFERENCE_ONLY:
        out.append(f"계산 곡선과 측정 곡선의 차이가 최대 하중의 {100 * fit_error:.1f} %로 큽니다. "
                   f"추정값은 참고용으로만 보세요")
    if stiffness:
        out.append(stiffness)
    for s in senses:
        if s.name == "fg" or s.status == "fit":
            continue
        if s.status == "weak":
            why = "값을 10 % 바꿔도 하중이 최대 하중의 0.1 %도 변하지 않습니다"
        else:
            why = f"{_LABELS[s.partner]} 값을 바꿀 때와 하중이 거의 같은 모양으로 변합니다(상관 {s.correlation:.2f})"
        out.append(f"{_LABELS[s.name]}: 이 시험 곡선으로는 정할 수 없음 — {why}. 다른 자료의 값을 쓰세요")
    if not grown and any(s.name == "energy" and s.status == "fit" for s in senses):
        out.append(f"{_LABELS['energy']}: 균열이 자라기 전에 측정이 끝나 fg를 어떻게 두느냐에 따라 값이 달라집니다. "
                   f"더 큰 변위까지 재세요")
    out.append(f"{_LABELS['fg']}는 맞추지 않고 {fg:g}에 고정했습니다")
    return tuple(out)


def _starts(case: BeamCase, d: np.ndarray, p: np.ndarray, slope: float) -> list[np.ndarray]:
    """로그 값 (강성 계수, 최대 응력, 파괴 에너지)의 출발값 묶음."""
    first, highest = _modulus_from_slope(case, slope), STIFFNESS_RANGE[1] * case.tape_mm
    energy, sure = _first_energy(case, d, p, slope)
    out = []
    for m, s, g in product(MODULUS_STARTS, STRENGTH_STARTS, (1.0,) if sure else ENERGY_STARTS):
        modulus, start = min(m * first, highest), g * max(energy, 1e-6)
        out.append(np.log([modulus, s * math.sqrt(modulus / case.tape_mm * start), start]))
    return out


def estimate(case: BeamCase, displacement: np.ndarray, force: np.ndarray, *, fg: float = 0.3) -> BeamEstimate:
    """측정한 하중–변위 곡선에서 강성 계수·최대 응력·파괴 에너지의 초기값을 찾는다(`fg`는 고정)."""
    if not 0 <= fg < 1:
        raise _invalid(f"평탄 구간 비율 fg는 0 이상 1 미만이어야 합니다: {fg:g}")
    d, p = _measured(displacement, force)
    peak, end = float(p.max()), float(d[-1])
    slope = _first_slope(d, p)

    def residual(size: tuple[int, int]) -> Callable[[np.ndarray], np.ndarray]:
        def of(x: np.ndarray) -> np.ndarray:
            curve = beam_curve(case, _law(case, x, fg), end, steps=size[1], elements=size[0])
            return (np.interp(d, curve.displacement, curve.force) - p) / peak
        return of

    low, high = (math.log(k * case.tape_mm) for k in STIFFNESS_RANGE)
    rough = residual(SCAN)
    starts = sorted(_starts(case, d, p, slope), key=lambda x: _rms(rough(x)))
    enough = 1.2 * math.hypot(WELL_FIT, _noise(p) / peak)
    found = []
    for x in starts[:TRY_BEST]:                              # 다른 골에 빠지는 출발값이 있어 둘을 맞춰 보고 나은 쪽을 쓴다
        found.append(_least_squares(rough, x, (low, high), ROUGH_STOP))
        if found[-1][1] <= enough:
            break
    x, error, slopes = min(found, key=lambda f: f[1])
    fine = residual(FINE)
    x, fit_error, slopes = _least_squares(fine, x, (low, high), FINE_STOP, slopes)
    for ratio in HOP_STRENGTH:                               # 최대 응력만 옮기고 나머지 둘을 맞춰 더 나으면 다른 골이다
        away = x + math.log(ratio) * np.eye(3)[1]
        left = fine(away)
        others = np.linalg.lstsq(slopes[:, [0, 2]], -left, rcond=None)[0].clip(-LOG_LIMIT, LOG_LIMIT)
        away[[0, 2]] += others
        if _rms(left + slopes[:, [0, 2]] @ others) < fit_error:
            again = _least_squares(fine, away, (low, high), FINE_STOP)
            if again[1] < fit_error:
                x, fit_error, slopes = again
    law = _law(case, x, fg)
    curve, slopes = _slopes(case, law, end)
    senses = _senses(slopes, RMS_MIN, CORR_MAX)
    rigid = _stiffness(case, STIFFNESS_RANGE[1] * case.tape_mm)
    ratio = slope / rigid
    return BeamEstimate(law.modulus, law.strength, law.energy, fg, fit_error, senses,
                        _notes(senses, fit_error, fg, _stiffness_note(case, ratio, rigid),
                               bool(curve.tip_separation[-1] >= law.points(case.tape_mm)[3])), ratio,
                        _drifts(d, curve, slopes), _doubt(case, fit_error, ratio, rigid))


__all__ = ["BeamEstimate", "DRIFT_BEND", "DRIFT_ZERO", "NAMES", "ParamDrift", "ParamSense", "estimate", "identify"]

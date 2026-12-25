"""듀폰 지그 고속 시험으로 정할 수 있는 계수 판정과 초기값 추정(계약 stage28-tape-impact §8.5).

계수 이름은 `ModeLaw`의 것이다(재료 파라미터로 옮기는 것은 부르는 쪽): 속도 항을 켜면 `RATED`(고속 강도 기울기·고속 파괴
에너지), 끄면 `STATIC`(정적 단계의 강도·파괴 에너지)만 본다. 빠른 계산기만 쓰는 순수 계산이고 난수가 없다. 판정은 수십 ms, 추정은
1초 안팎(떨어지지 않은 전단 곡선은 2 ~ 3초) 걸린다. 처음 값은 두께 방향 시험이고, 전단 방향은 `Reading`(계산기, 거르는 주파수, 글)만 바꿔 쓴다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from itertools import product
from typing import Literal

import numpy as np

from .cohesive import ModeLaw
from .dupont_calc import ENERGY_MARGIN, ImpactCase, ImpactCurve, simulate
from .errors import ErrorCode, MatfitError
from .lowpass import lowpass
from .tape_identify import CORR_MAX, REFERENCE_ONLY, RMS_MIN, ParamSense

RATED: tuple[str, ...] = ("strength_rate", "energy_inf")
STATIC: tuple[str, ...] = ("strength", "energy")
_ENERGIES = ("energy", "energy_inf")
_LABELS = {"strength_rate": "고속 강도 기울기", "energy_inf": "고속 파괴 에너지", "strength": "최대 응력",
           "energy": "파괴 에너지"}
Level = Literal["yes", "caution", "no"]

CHANGE = 0.05                      # 민감도를 볼 때 값에 주는 로그 변화
SAMPLES = 1201                     # 민감도를 견주는 시각 수
BARELY_OPEN = 0.1                  # 떨어지지 않았고 벌어짐이 파단 벌어짐의 이 몫 아래면 파괴 에너지를 정하기 어렵다
ONSET = 0.05                       # 시작점 = 측정한 최대 하중의 이 몫을 넘는 때(측정 곡선에서는 첫 봉우리 앞에서 마지막으로 넘는 때)
FIRST_LOAD = 0.15                  # 첫 봉우리는 하중의 크기가 가장 큰 값의 이 몫을 처음 넘는 때로 찾고, 부호도 거기서 본다
MIN_POINTS = 10
SCAN = 8                           # 출발값을 고를 때 계수 하나에 넣어 보는 값의 수
TRY_BEST = 3                       # 끝까지 맞춰 보는 출발값 수(둘이면 드물게 다른 골에 빠진다)
FINE_SCAN, FINE_BEST = 16, 5       # 다시 찾을 때(`Reading.many_valleys`) 계수 하나에 넣어 보는 값의 수와 끝까지 맞춰 보는 골의 수
LEAST_STRENGTH = 0.45              # 어림한 계산기로 찾을 때, (센서 최대 힘 ÷ 테이프 넓이)의 이 몫보다 약한 강도는 풀지 않는다(예시 조건 240개에서 0.54 ~ 1.33)
SAME_VALLEY = 0.02                 # 어림한 계산기로 찾을 때, 앞서 찾은 답과 로그 거리가 이 안이면 같은 골이라 그만 맞춘다
LOG_STEP, LOG_LIMIT = 0.03, 0.7    # 로그 공간의 차분 간격, 한 걸음 한도
MAX_ROUNDS, MAX_DAMPING_TRIES = 12, 5
QUICK_ROUNDS = 4                   # 어림한 계산기로 찾은 답을 `simulate`로 고치는 걸음 수
STOP = 1e-4                        # 오차 제곱이 한 걸음에 이 비율보다 적게 줄면 멈춘다
SPEED_LEVEL = 2.0                  # 테이프 속도가 이 배수 이상 다르면 다른 속도 수준이다


@dataclass(frozen=True, slots=True)
class Reading:
    """시험 방향마다 다른 것. 계산기는 (케이스, 법칙, rated=)를 받아 `ImpactCurve`를 내고, 케이스는 어느 자료형이든 `area_mm2`·`energy_mj`·
    `end_time_s`를 갖는다. `lowpass_hz`가 0이 아니면 계산과 데이터를 모두 거른 뒤 견준다."""
    simulate: Callable[..., ImpactCurve]
    lowpass_hz: float = 0.0
    mixed_advice: str = "지그 판을 두껍게 하거나 받침 간격을 줄이세요"     # 두 값이 하중을 같은 모양으로 바꿀 때
    strength_caution: float = 0.0  # 강도 쪽 민감도가 이보다 작으면 "caution"
    moved: tuple[str, str] = ("벌어짐", "벌어져")
    many_valleys: bool = False     # 떨어지지 않은 곡선에서는 틀린 값에서도 오차가 작은 골이 여럿이라 출발값을 촘촘히 놓고 다시 찾는다
    # 답을 찾아가는 동안 쓰는 어림한 계산기를 (케이스, 법칙)으로 고른다. 없거나 None을 내면 `simulate`로 찾고, 마지막은 늘 `simulate`로 맞춘다
    rough: Callable[..., Callable[..., ImpactCurve] | None] | None = None

    def seen(self, time: np.ndarray, force: np.ndarray) -> np.ndarray:
        """견줄 때 쓰는 하중."""
        return lowpass(time, force, self.lowpass_hz) if self.lowpass_hz else force


NORMAL_READING = Reading(simulate)


@dataclass(frozen=True, slots=True)
class ImpactJudgement:
    """지금 값에서 계수마다의 판정. `levels`·`notes`는 (계수 이름, 값)이고 `senses`와 같은 순서다. 까닭이 없는 "yes"는 `notes`에
    없다."""
    curve: ImpactCurve
    senses: tuple[ParamSense, ...]
    levels: tuple[tuple[str, Level], ...]
    notes: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ImpactEstimate:
    """맞춘 값(계수 이름, 값)과 하중 차이 rms ÷ 최대 하중. `judgement`는 맞춘 값에서의 판정이다."""
    values: tuple[tuple[str, float], ...]
    error: float
    judgement: ImpactJudgement

    @property
    def reference_only(self) -> bool:
        """계산 곡선이 측정 곡선과 잘 맞지 않아 참고로만 볼 값인가."""
        return self.error > REFERENCE_ONLY


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


# ---------------------------------------------------------------- 정할 수 있는 계수

def _given(law: ModeLaw, rated: bool) -> tuple[str, ...]:
    """이 단계의 후보 가운데 값이 있는 것."""
    if not rated:
        return STATIC
    has = {"strength_rate": law.strength_rate > 0 and law.edot_strength > 0,
           "energy_inf": law.energy_inf is not None and law.edot_energy > 0}
    names = tuple(n for n in RATED if has[n])
    if not names:
        raise _invalid("테이프 재료에 고속 강도 기울기와 고속 파괴 에너지가 없습니다 — 시편 설계 탭에서 기준 속도와 함께 넣으세요")
    return names


def _slope(case: ImpactCase, law: ModeLaw, name: str, rated: bool, at: np.ndarray, base: np.ndarray, how: Reading
           ) -> np.ndarray:
    """값의 로그 변화 1에 대한 센서 힘의 변화. 법칙이 성립하지 않는 쪽은 반대쪽으로 본다."""
    for change in (CHANGE, -CHANGE):
        try:
            moved = how.simulate(case, replace(law, **{name: getattr(law, name) * math.exp(change)}), rated=rated)
        except MatfitError:
            continue
        return (np.interp(at, moved.time, how.seen(moved.time, moved.force)) - base) / change
    return np.zeros_like(base)


def _senses(names: tuple[str, ...], slopes: np.ndarray) -> tuple[ParamSense, ...]:
    """둘 다 곡선을 바꾸는데 같은 모양으로 바꾸면 덜 바꾸는 쪽이 correlated다."""
    rms = np.sqrt((slopes ** 2).mean(axis=1))
    out = [ParamSense(n, float(r), "fit" if r >= RMS_MIN else "weak") for n, r in zip(names, rms)]
    if len(out) == 2 and all(s.status == "fit" for s in out):
        a, b = slopes
        corr = float(abs(a @ b) / math.sqrt((a @ a) * (b @ b)))
        if corr >= CORR_MAX:
            less = int(np.argmin(rms))
            out[less] = ParamSense(names[less], float(rms[less]), "correlated", names[1 - less], corr)
    return tuple(out)


def _level(case: ImpactCase, law: ModeLaw, curve: ImpactCurve, sense: ParamSense, rated: bool, how: Reading
           ) -> tuple[Level, str]:
    """(판정, 까닭과 고칠 것)."""
    name = _LABELS[sense.name]
    toughness, (moved, moving) = sense.name in _ENERGIES, how.moved
    if curve.rate is None:
        return "no", f"{name}: 테이프가 최대 응력에 닿지 않아 정할 수 없습니다. 팁의 속도나 질량을 올리세요"
    if toughness and curve.break_time is None and curve.opening_ratio < BARELY_OPEN:
        return "no", (f"{name}: 테이프가 떨어지지 않았고 파단 {moved}의 {100 * curve.opening_ratio:.0f} %까지만 {moving} 정하기 "
                      "어렵습니다. 팁의 속도나 질량을 올리세요")
    if sense.status == "weak":
        return "no", f"{name}: 값을 바꿔도 하중이 거의 변하지 않아 정하기 어렵습니다. 팁의 속도나 질량을 바꾸세요"
    if sense.status == "correlated":
        return "no", (f"{name}: {_LABELS[sense.partner]} 값을 바꿀 때와 하중이 거의 같은 모양으로 변해(상관 {sense.correlation:.2f}) "
                      f"따로 정하기 어렵습니다. {how.mixed_advice}")
    if not toughness and sense.rms < how.strength_caution:
        return "caution", (f"{name}: 값을 바꿔도 거른 하중이 조금만 변해(민감도 {sense.rms:.2f}) 값이 부정확할 수 있습니다. 더 느린 속도의 "
                           "곡선으로 추정하세요")
    need = law.energy_at(curve.rate if rated else None) * case.area_mm2
    if toughness and case.energy_mj < ENERGY_MARGIN * need:
        return "caution", (f"{name}: 충격 에너지({case.energy_mj:.4g} mJ)가 테이프를 다 떼는 데 드는 에너지({need:.4g} mJ)의 "
                           f"{ENERGY_MARGIN:g}배보다 작아 값이 부정확할 수 있습니다. 팁의 속도나 질량을 올리세요")
    if rated:
        return "yes", f"{name}: 해석과 속도를 정하는 시점이 다를 수 있어 어림값입니다. 피팅의 시작값으로만 쓰세요"
    return "yes", ""


def judge(case: ImpactCase, law: ModeLaw, *, rated: bool, how: Reading = NORMAL_READING) -> ImpactJudgement:
    """이 조건과 재료 값에서 센서 힘–시간 곡선으로 계수마다 정할 수 있는지."""
    names = _given(law, rated)
    curve = how.simulate(case, law, rated=rated)
    at = np.linspace(0.0, case.end_time_s, SAMPLES)
    base = np.interp(at, curve.time, how.seen(curve.time, curve.force))
    slopes = np.stack([_slope(case, law, n, rated, at, base, how) for n in names]) / max(float(base.max()), 1e-300)
    senses = _senses(names, slopes)
    found = [(s.name, *_level(case, law, curve, s, rated, how)) for s in senses]
    return ImpactJudgement(curve, senses, tuple((n, level) for n, level, _ in found),
                           tuple((n, why) for n, _, why in found if why))


# ---------------------------------------------------------------- 초기값 추정

def _measured(time: np.ndarray, force: np.ndarray, span: float) -> tuple[np.ndarray, np.ndarray]:
    """시작점부터 `span`초까지의 (시작점에서 잰 시각, 하중). 앞뒤의 쉬는 구간이 오차를 작아 보이게 하지 않도록 뺀다."""
    t, f = np.asarray(time, dtype=float), np.asarray(force, dtype=float)
    if t.ndim != 1 or t.shape != f.shape or not t.size:
        raise _invalid("시간과 하중은 같은 개수의 값이어야 합니다")
    if not (np.isfinite(t).all() and np.isfinite(f).all()):
        raise _invalid("측정 곡선에 숫자가 아닌 값이 있습니다")
    if not (np.diff(t) > 0).all():
        raise _invalid("시간은 점마다 늘어나야 합니다(같은 값이 있으면 빼고 넣으세요)")
    loaded = int(np.argmax(np.abs(f) >= FIRST_LOAD * np.abs(f).max()))           # 되튈 때의 음수 하중은 첫 봉우리보다 클 수 있다
    first, level = float(f[loaded]), ONSET * float(f.max())
    if first <= 0:
        raise _invalid(f"처음 걸리는 하중이 음수입니다({first:.4g} N, 전체 {f.min():.4g} ~ {f.max():.4g} N). 부호가 반대인지 "
                       "확인하세요")
    below = np.flatnonzero(f[:loaded] < level)
    since = int(below[-1]) if below.size else 0                                  # 때리기 전의 잡음을 시작점으로 보지 않게
    t = t - _onset(t[since:], f[since:], level)
    use = (t >= 0) & (t <= span)
    if use.sum() < MIN_POINTS:
        raise _invalid(f"하중이 걸린 뒤 종료 시간({span:g} s) 안의 측정 점이 {use.sum()}개뿐입니다. {MIN_POINTS}개 이상이 되게 더 촘촘한 "
                       "자료를 넣거나 시간 단위를 확인하세요")
    return t[use], f[use]


def _onset(time: np.ndarray, force: np.ndarray, level: float) -> float | None:
    """하중이 처음 `level` 이상이 되는 시각(선형 보간). 끝까지 못 넘으면 None."""
    i = int(np.argmax(force >= level))
    if force[i] < level:
        return None
    if i == 0:
        return float(time[0])
    return float(time[i - 1] + (level - force[i - 1]) / (force[i] - force[i - 1]) * (time[i] - time[i - 1]))


def _starts(case: ImpactCase, law: ModeLaw, peak: float, keys: Sequence[str], fine: bool = False) -> list[np.ndarray]:
    """계수마다 넣어 볼 출발값(로그). 지금 넣어 둔 값이 아니라 정적 값과 측정값에서 정해 다시 눌러도 같은 답이 나온다. 속도가 오르면
    파괴 에너지는 커지기도 줄기도 하고(정적의 0.05배까지 본다), 강도는 정적의 몇 배까지 커진다. `fine` = 떨어지지 않은 곡선에서 다시
    찾을 때: 테이프를 다 떼는 에너지는 충격 에너지보다 훨씬 클 수 있다."""
    pull, supply = peak / case.area_mm2, case.energy_mj / case.area_mm2      # 테이프 넓이로 나눈 센서 힘과 충격 에너지
    ends = {"strength": (0.25 * pull, 1.5 * pull), "energy": (0.3 * supply, 10.0 * supply) if fine else (0.02 * supply, supply),
            "strength_rate": (0.02 * law.strength, 1.5 * law.strength),
            "energy_inf": (0.05 * law.energy, 8.0 * law.energy)}
    return [np.log(np.geomspace(*ends[k], FINE_SCAN if fine else SCAN)) for k in keys]


def _valleys(residual: Callable[[np.ndarray], np.ndarray | None], starts: Sequence[np.ndarray]) -> list[np.ndarray]:
    """촘촘한 출발값 가운데 옆의 출발값들보다 오차가 작은 것(오차가 작은 순서로 `FINE_BEST`개까지)."""
    errors = np.array([math.inf if (r := residual(np.array(x))) is None else float((r ** 2).mean()) for x in product(*starts)])
    grid = np.pad(errors.reshape([len(s) for s in starts]), 1, constant_values=math.inf)
    low = sorted((float(grid[at]), at) for at in product(*(range(1, len(s) + 1) for s in starts))
                 if math.isfinite(grid[at]) and grid[at] <= grid[tuple(slice(i - 1, i + 2) for i in at)].min())
    return [np.array([s[i - 1] for s, i in zip(starts, at)]) for _error, at in low[:FINE_BEST]]


def _least_squares(residual: Callable[[np.ndarray], np.ndarray | None], x: np.ndarray,
                   known: np.ndarray | None = None, rounds: int = MAX_ROUNDS) -> tuple[np.ndarray, float]:
    """로그 공간의 감쇠 최소제곱(LM). 계산할 수 없는 값(None)은 나쁜 걸음으로 본다. 결과 (x, 오차 제곱 평균). `known` = 다른 출발값에서
    찾은 답: 그 답으로 모이면 일찍 그만둔다."""
    r = residual(x)
    error, damping = float((r ** 2).mean()), 1e-2
    for _ in range(rounds):
        if known is not None and np.abs(x - known).max() < SAME_VALLEY:
            break
        columns = []
        for axis in np.eye(x.size) * LOG_STEP:
            moved = residual(x + axis)
            columns.append(np.zeros_like(r) if moved is None else (moved - r) / LOG_STEP)
        slopes = np.stack(columns, axis=1)
        normal, before = slopes.T @ slopes, error
        for _ in range(MAX_DAMPING_TRIES):
            move = np.linalg.solve(normal + damping * np.diag(np.diag(normal) + 1e-9), -slopes.T @ r)
            trial = x + np.clip(move, -LOG_LIMIT, LOG_LIMIT)
            left = residual(trial)
            if left is not None and (now := float((left ** 2).mean())) < error:
                x, r, error, damping = trial, left, now, damping / 5
                break
            damping *= 5
        if before - error < STOP * before:
            break
    return x, error


def estimate(case: ImpactCase, law: ModeLaw, time: np.ndarray, force: np.ndarray, keys: Sequence[str],
             how: Reading = NORMAL_READING) -> ImpactEstimate:
    """측정한 센서 힘–시간 곡선에 맞는 `keys`의 값. 나머지 계수는 `law`의 값에 고정한다. `keys`는 `RATED`(속도 항을 켠다)나
    `STATIC`(끈다) 가운데 한쪽에서 고른다. 시작점은 거르기 전 곡선에서 맞추고, 데이터의 구간으로 자른 뒤 거른다."""
    rated = set(keys) <= set(RATED)
    if not keys or len(set(keys)) != len(keys) or not (rated or set(keys) <= set(STATIC)):
        raise _invalid(f"맞출 계수는 {'·'.join(RATED)} 또는 {'·'.join(STATIC)} 가운데서 골라야 합니다: {', '.join(keys)}")
    for name, speed in (("strength_rate", law.edot_strength), ("energy_inf", law.edot_energy)):
        if name in keys and speed <= 0:
            raise _invalid(f"{_LABELS[name]}의 기준 속도가 비어 있습니다 — 시편 설계 탭에서 넣으세요")
    t, f = _measured(time, force, case.end_time_s)
    peak = float(f.max())
    seen = how.seen(t, f)
    size = float(seen.max())

    def fitted(x: np.ndarray) -> ModeLaw:
        return replace(law, **dict(zip(keys, np.exp(x).tolist())))

    def compared(solve: Callable[..., ImpactCurve], x: np.ndarray) -> np.ndarray | None:      # 하중 차이 ÷ 최대 하중(시작점을 맞춘 뒤)
        try:
            curve = solve(case, fitted(x), rated=rated)
        except MatfitError:
            return None
        begin = _onset(curve.time, curve.force, ONSET * peak)
        return None if begin is None else (how.seen(t, np.interp(t + begin, curve.time, curve.force)) - seen) / size
    starts = _starts(case, law, peak, keys)
    probe = fitted(np.array([s[-1 if k in _ENERGIES else len(s) // 2] for k, s in zip(keys, starts)]))
    exact, quick = partial(compared, how.simulate), how.rough and how.rough(case, probe)
    least = LEAST_STRENGTH * peak / case.area_mm2

    def residual(x: np.ndarray) -> np.ndarray | None:
        if not quick:
            return exact(x)
        return None if "strength" in keys and x[keys.index("strength")] < math.log(least) else compared(quick, x)
    tried: list[tuple[np.ndarray, float]] = []

    def deepest(starts: Iterable[np.ndarray]) -> tuple[np.ndarray, float]:
        """출발값마다 끝까지 맞춰, 지금까지의 답 가운데 오차가 가장 작은 것."""
        for start in starts:
            tried.append(_least_squares(residual, start, min(tried, key=lambda f: f[1])[0] if quick and tried else None))
        return min(tried, key=lambda f: f[1])

    # 테이프가 항복하지 않는 출발값은 모두 곡선이 같아 더 고칠 방향이 없다: 오차가 같은 것은 하나만 둔다
    scanned: dict[float, np.ndarray] = {}
    for x in map(np.array, product(*starts)):
        if (r := residual(x)) is not None:
            scanned.setdefault(round(float((r ** 2).mean()), 12), x)
    if not scanned:
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, "빠른 계산기가 이 조건에서 측정 곡선과 견줄 곡선을 만들지 못했습니다 — "
                                                       "팁의 속도와 질량, 테이프의 강성 계수가 맞는지 확인하세요")
    first = [scanned[e] for e in sorted(scanned)[:TRY_BEST]]
    x, error = deepest(first[:1] if quick else first)
    if how.many_valleys and (math.sqrt(error) > REFERENCE_ONLY or how.simulate(case, fitted(x), rated=rated).break_time is None):
        x, error = deepest(_valleys(residual, _starts(case, law, peak, keys, fine=True)))
    elif quick:
        x, error = deepest(first[1:])
    if quick:                                                # 어림한 오차는 골의 순서가 바뀔 만큼 틀릴 수 있어 앞의 몇 개를 다시 견준다
        near = [(float((r ** 2).mean()), y) for y, _e in sorted(tried, key=lambda f: f[1])[:TRY_BEST] if (r := exact(y)) is not None]
        if near:
            x, error = _least_squares(exact, min(near, key=lambda f: f[0])[1], rounds=QUICK_ROUNDS)
    best = fitted(x)
    return ImpactEstimate(tuple((k, getattr(best, k)) for k in keys), math.sqrt(error),
                          judge(case, best, rated=rated, how=how))


# ---------------------------------------------------------------- 속도 수준

def speed_levels(rates: Iterable[float | None]) -> int:
    """케이스들의 테이프 속도(`ImpactCurve.rate`)가 몇 수준인가. `SPEED_LEVEL`배 이상 다르면 다른 수준, 항복하지 않은 것(None)은 뺀다."""
    count, base = 0, 0.0
    for rate in sorted(r for r in rates if r is not None):
        if not count or rate >= SPEED_LEVEL * base:
            count, base = count + 1, rate
    return count


__all__ = ["BARELY_OPEN", "NORMAL_READING", "RATED", "STATIC", "ImpactEstimate", "ImpactJudgement", "Reading", "estimate",
           "judge", "speed_levels"]

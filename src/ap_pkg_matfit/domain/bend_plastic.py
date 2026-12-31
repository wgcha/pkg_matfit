"""3점 굽힘 하중-처짐 → 탄소성(소성 표): 절차 `bending.3point.plastic@1`.

**matfit과 MatNexus가 이 파일을 글자 그대로 같이 쓴다.** 원본은 pkg_matfit의
`src/ap_pkg_matfit/domain/bend_plastic.py`이고, 고칠 때는 원본을 고쳐 기준 데이터를 통과시킨 뒤
복사한다. numpy와 표준 라이브러리만 쓰고 두 프로그램의 다른 코드는 부르지 않는다. 값은 전부 SI다.

굽힘 응력 σ = 3FL/(2bh²)는 **탄성일 때만** 바깥 면의 응력이다. 항복한 뒤에는 단면 안의 응력이
직선이 아니라 그 값이 실제보다 크다(완전 소성이면 1.5배). 그래서 굽힘 응력-변형률을 소성 표로
옮기지 않고, 경화식을 넣어 **하중-처짐을 계산해 잰 곡선과 맞춘다**.

    σ̄(εp) = α·K(ε₀ + εp)ⁿ + (1 - α)·[σ₀ + Q(1 - exp(-b·εp^m))]
    M(κ)  = 2b·∫₀^{h/2} σ(κy)·y dy                      단면 적분
    받침에서 반력 N이 보에 수직이다(마찰 없음). 받침 접선에서 잰 거리 ξ에서 M = N·ξ이므로
    sin φ(ξ) = (1/N)·∫₀^M κ dM                          큰 처짐까지 닫힌 식
    가운데 기울기 0과 「받침 사이 거리는 그대로」에서 N · 처짐이 나온다. F = 2N·cos θ

처짐이 작으면 δ = (4/F²)·∫κ·M dM이고, 탄성이면 FL³/(48EI)다. 전단 처짐은 탄성 몫만 더한다.

굽힘은 바깥 면의 변형률까지만 말한다. 그 안에서는 두 식이 거의 같고 밖에서 갈리므로 α는 대개
안 정해진다. 표는 바깥 면이 이른 소성변형률까지가 측정이고 그 뒤는 식이 답한 것이다.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

PROCEDURE = "bending.3point.plastic@1"
#: 두 프로그램이 결과와 카드에 적는 상태. LS-DYNA·실제 시험 비교를 통과하면 바꾼다.
VERIFICATION = "검증 전"

#: 곡선에 있어야 하는 최소 점 수.
MIN_POINTS = 6
#: 재료에 푸아송비가 없을 때. 전단 처짐(1 % 안쪽)과 넓은 판의 구속에만 쓴다.
POISSON = 0.3
#: 폭/두께가 이보다 크면 폭 방향이 구속된다 — 좁은 보로 풀면 응력이 최대 15 % 크게 나온다.
WIDE_RATIO = 8.0
#: 맞추는 점 수 — 곡선 전체 · 처음 오르는 구간. 탄성 구간은 처짐으로는 짧아서 따로 준다.
WHOLE_POINTS = 80
RISING_POINTS = 40
#: 최대 하중의 이 비율 아래는 맞추지 않는다 — 닿는 순간의 흔들림이다.
LOW_LOAD = 0.05
#: 모멘트-곡률의 탄성 구간을 나누는 수.
ELASTIC_POINTS = 24
#: 이 안이면 두 적합이 「똑같이 맞는다」 고 본다(상대 오차의 차이).
SAME_FIT = 0.002
#: 조합의 계수를 각 식을 따로 맞춘 값 쪽으로 약하게 당기는 세기. 없으면 α 와 계수가 서로
#: 메워서 같은 데이터에 다른 답이 나온다.
PULL = 1e-3


#: 계수의 경계 — 응력은 곡선에서 어림한 항복응력의 배수다. (하한, 상한)
_SWIFT_BOUNDS = ((0.2, 20.0), (1e-6, 0.3), (1e-3, 0.9))
_HOCKETT_BOUNDS = ((0.05, 3.0), (1e-3, 10.0), (0.05, 2e3), (0.3, 1.5))


class BendPlasticError(ValueError):
    """계산하지 않는 까닭. 글자를 그대로 사용자에게 보인다."""


@dataclass(frozen=True)
class Specimen:
    """맞출 시편 하나."""

    label: str
    span: float
    width: float
    thickness: float
    deflection: np.ndarray
    force: np.ndarray

    @property
    def inertia(self) -> float:
        return self.width * self.thickness**3 / 12.0


def swift_stress(parameters: np.ndarray, strain: np.ndarray) -> np.ndarray:
    """K·(ε₀ + ε)ⁿ"""
    k, e0, n = parameters
    return np.asarray(k * np.power(np.maximum(e0 + strain, 1e-12), n), dtype=np.float64)


def hockett_sherby_stress(parameters: np.ndarray, strain: np.ndarray) -> np.ndarray:
    """σ₀ + Q·(1 - exp(-b·ε^m))"""
    s0, q, b, m = parameters
    safe = np.maximum(strain, 0.0)
    return np.asarray(s0 + q * (1.0 - np.exp(-b * np.power(safe, m))), dtype=np.float64)


@dataclass(frozen=True)
class Law:
    """σ̄(εp) — α 1 이면 Swift 만, 0 이면 Hockett-Sherby 만."""

    swift: np.ndarray
    hockett: np.ndarray
    alpha: float

    def stress(self, plastic: np.ndarray) -> np.ndarray:
        out = np.zeros_like(np.asarray(plastic, dtype=np.float64))
        if self.alpha > 0:
            out = out + self.alpha * swift_stress(self.swift, plastic)
        if self.alpha < 1:
            out = out + (1.0 - self.alpha) * hockett_sherby_stress(self.hockett, plastic)
        return out


@dataclass(frozen=True)
class Section:
    """단면의 모멘트-곡률. 첫 점은 (0, 0) 이다."""

    curvature: np.ndarray
    moment: np.ndarray
    plastic: np.ndarray
    """그 곡률에서 바깥 면의 상당 소성변형률."""


def section(
    law: Law,
    modulus: float,
    poisson: float,
    width: float,
    thickness: float,
    *,
    wide: bool,
    top: float,
    points: int = 160,
) -> Section:
    """경화식 → 모멘트-곡률. `top` 은 바깥 면의 소성변형률을 어디까지 볼지."""
    plastic = top * np.linspace(0.0, 1.0, points) ** 2.5
    stress = law.stress(plastic)
    strain = stress / modulus + plastic
    if wide:
        # 폭 방향 변형이 0 인 판(변형이론). 푸아송비는 탄성값에서 1/2 로 옮겨 간다 — 다
        # 소성이면 축 응력이 상당응력의 2/√3 배다.
        secant = stress / strain
        ratio = 0.5 - (0.5 - poisson) * secant / modulus
        stress = stress / np.sqrt(1.0 - ratio + ratio**2)
        strain = stress * (1.0 - ratio**2) / secant
    # ∫₀^ε σ·ε dε — 탄성 구간은 σε²/3, 그 뒤는 구간마다 직선 x 직선이라 심프슨이 정확하다.
    middle = (stress[1:] + stress[:-1]) * (strain[1:] + strain[:-1]) / 4.0
    pieces = (
        np.diff(strain)
        / 6.0
        * (stress[1:] * strain[1:] + 4.0 * middle + stress[:-1] * strain[:-1])
    )
    integral = stress[0] * strain[0] ** 2 / 3.0 + np.concatenate(([0.0], np.cumsum(pieces)))
    moment = width * thickness**2 / 2.0 * integral / strain**2
    # **탄성 구간도 잘게 나눈다.** 항복점 하나로 두면 뒤의 적분(κ 를 두 번)이 그 한 칸을
    # 직선으로 봐서 처음 기울기가 16 % 크게 나온다 — 유한요소와 견줘 찾았다.
    share = np.linspace(0.0, 1.0, ELASTIC_POINTS, endpoint=False)
    curvature = 2.0 * strain / thickness
    return Section(
        curvature=np.concatenate((share * curvature[0], curvature)),
        moment=np.concatenate((share * moment[0], moment)),
        plastic=np.concatenate((np.zeros(ELASTIC_POINTS), plastic)),
    )


def _cumulative(y: np.ndarray, x: np.ndarray) -> np.ndarray:
    return np.concatenate(([0.0], np.cumsum(np.diff(x) * (y[1:] + y[:-1]) / 2.0)))


def load_deflection(
    beam: Section,
    span: float,
    *,
    thickness: float,
    support_radius: float = 0.0,
    shear_stiffness: float = math.inf,
) -> tuple[np.ndarray, np.ndarray]:
    """모멘트-곡률 → (가운데 처짐, 하중). 단면의 점마다 「가운데가 그 점일 때」 를 낸다.

    `shear_stiffness` 는 (5/6)·G·A. 못 푸는 자리(보가 받침 사이로 빠진다)부터는 자른다.
    """
    moment, curvature = beam.moment, beam.curvature
    # ∫₀^M κ dM = Mκ - ∫M dκ. 소성이 커지면 M 이 거의 안 늘고 κ 만 늘어, M 으로 바로 적분하면
    # 거칠다.
    slope = moment * curvature - _cumulative(moment, curvature)
    # tan φ 를 sin φ 의 거듭제곱으로 편 것(φ 40° 에서 0.3 % 안쪽) — 항마다 미리 적분한다.
    series = (1.0, 0.5, 0.375, 0.3125, 35.0 / 128.0)
    powers = [_cumulative(slope ** (2 * i + 1), moment) for i in range(len(series))]
    m = moment[1:]
    half = span / 2.0
    contact = support_radius + thickness / 2.0
    normal = m / half
    bad = np.zeros(len(m), dtype=bool)
    sine = np.zeros_like(m)
    eta = np.zeros_like(m)
    for _ in range(60):
        sine = slope[1:] / normal
        bad |= ~(sine < 0.8)
        sine = np.where(bad, 0.0, sine)
        eta = sum(
            factor * powers[i][1:] / normal ** (2 * i + 2) for i, factor in enumerate(series)
        )
        cosine = np.sqrt(1.0 - sine**2)
        reach = (half - (contact + eta) * sine) / cosine
        bad |= ~(reach > 0.2 * half)
        following = m / np.where(bad, half, reach)
        done = np.all(np.abs(following - normal)[~bad] <= 1e-9 * normal[~bad])
        normal = following
        if done:
            break
    cosine = np.sqrt(1.0 - sine**2)
    drop = m / normal * sine - eta * cosine + contact * (1.0 - cosine)
    force = 2.0 * normal * cosine
    drop = drop + force * span / (4.0 * shear_stiffness)
    # 처짐이 되돌아가는 자리부터는 답이 아니다.
    steps = np.concatenate(([True], np.diff(drop) > 0))
    good = np.cumprod(~bad & steps).astype(bool)
    return np.concatenate(([0.0], drop[good])), np.concatenate(([0.0], force[good]))


# ── 데이터 ────────────────────────────────────────────────────────────────


def specimen(
    label: str,
    deflection: Any,
    force: Any,
    *,
    span: float,
    width: float,
    thickness: float,
) -> Specimen:
    """접촉점을 0으로 맞춘 하중-처짐 곡선 → 맞출 점. 최대 하중까지만 쓴다."""
    for value, name in ((span, "지지 스팬"), (width, "시편 폭"), (thickness, "시편 두께")):
        if not (math.isfinite(value) and value > 0):
            raise BendPlasticError(f"{label}의 {name}이 없거나 0 이하입니다.")
    deflection = np.asarray(deflection, dtype=np.float64)
    force = np.asarray(force, dtype=np.float64)
    if deflection.ndim != 1 or deflection.shape != force.shape:
        raise BendPlasticError(f"{label}의 처짐과 하중의 점 수가 다릅니다.")
    keep = np.isfinite(deflection) & np.isfinite(force)
    deflection, force = deflection[keep], force[keep]
    if len(force) < MIN_POINTS or not float(np.max(force)) > 0:
        raise BendPlasticError(f"{label}의 하중-처짐 점이 모자랍니다({len(force)}점).")
    peak = int(np.argmax(force))
    deflection, force = deflection[: peak + 1], force[: peak + 1]
    order = np.argsort(deflection, kind="stable")
    deflection, force = deflection[order], force[order]
    keep = deflection > 0
    deflection, force = deflection[keep], force[keep]
    if len(force) < MIN_POINTS:
        raise BendPlasticError(
            f"{label}은 최대 하중 앞에 점이 {len(force)}개뿐입니다 — 정렬 · 접촉점을 "
            "다시 보세요."
        )
    top = float(np.max(force))
    risen = float(deflection[int(np.argmax(force >= 0.6 * top))])
    grid = np.unique(
        np.concatenate(
            (
                np.linspace(float(deflection[0]), risen, RISING_POINTS),
                np.linspace(float(deflection[0]), float(deflection[-1]), WHOLE_POINTS),
            )
        )
    )
    sampled = np.interp(grid, deflection, force)
    use = sampled >= LOW_LOAD * top
    return Specimen(
        label=label,
        span=span,
        width=width,
        thickness=thickness,
        deflection=grid[use],
        force=sampled[use],
    )


# ── 최소제곱 ──────────────────────────────────────────────────────────────


def least_squares(
    residual: Callable[[np.ndarray], np.ndarray],
    start: np.ndarray,
    low: np.ndarray,
    high: np.ndarray,
    *,
    rounds: int = 80,
) -> np.ndarray:
    """경계 안에서 |residual|²을 줄인다(Levenberg-Marquardt, 전진 차분).

    경계에 닿아 밖으로 나가려는 칸은 그 바퀴 동안 멈춰 둔다. 라이브러리 판에 따라 답이 달라지지
    않게 직접 푼다.
    """
    x = np.clip(np.asarray(start, dtype=np.float64), low, high)
    value = residual(x)
    cost = float(value @ value)
    damping = 1e-3
    scale = np.zeros_like(x)
    for _ in range(rounds):
        jacobian = np.empty((len(value), len(x)))
        for i in range(len(x)):
            step = 1.5e-8 * max(1.0, abs(float(x[i])))
            if x[i] + step > high[i]:
                step = -step
            moved = x.copy()
            moved[i] += step
            jacobian[:, i] = (residual(moved) - value) / (moved[i] - x[i])
        gradient = jacobian.T @ value
        free = ~(((x <= low) & (gradient > 0)) | ((x >= high) & (gradient < 0)))
        if not free.any():
            break
        scale = np.maximum(scale, np.linalg.norm(jacobian, axis=0))
        unit = np.where(scale > 0, scale, 1.0)
        part = jacobian[:, free] / unit[free]
        better = False
        while damping < 1e12:
            # 정규방정식 대신 늘린 행렬을 푼다 — 거의 겹치는 계수에서 자릿수를 덜 잃는다.
            matrix = np.vstack((part, math.sqrt(damping) * np.eye(part.shape[1])))
            right = np.concatenate((-value, np.zeros(part.shape[1])))
            move = np.zeros_like(x)
            move[free] = np.linalg.lstsq(matrix, right, rcond=None)[0] / unit[free]
            trial = np.clip(x + move, low, high)
            found = residual(trial)
            size = float(found @ found)
            if size < cost:
                better = True
                break
            damping *= 4.0
        if not better:
            break
        gain, shift = cost - size, float(np.max(np.abs(trial - x)))
        x, value, cost = trial, found, size
        damping = max(damping / 9.0, 1e-12)
        if gain <= 1e-8 * cost or shift <= 1e-8 or cost < 1e-20:
            break
    return x


# ── 맞추기 ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Fitted:
    law: Law
    modulus: float
    compliance: tuple[float, ...]
    rmse: float
    """최대 하중에 대한 상대 오차 — 시편을 다 합친 것."""
    each: tuple[float, ...]
    reached: tuple[float, ...]
    """시편마다 바깥 면이 이른 소성변형률."""


@dataclass(frozen=True)
class _Problem:
    specimens: tuple[Specimen, ...]
    wide: bool
    poisson: float
    support_radius: float
    given_modulus: float | None
    slope_modulus: float
    """처음 기울기로 어림한 E — 시작값."""
    yield_guess: float

    def curve(
        self, one: Specimen, law: Law, modulus: float, compliance: float
    ) -> tuple[np.ndarray, np.ndarray, Section]:
        wanted = float(one.deflection[-1])
        # 소성은 가운데로 몰린다 — 탄성 식의 바깥 면 변형률보다 넉넉히 보고, 모자라면 늘린다.
        top = 3.0 * 6.0 * one.thickness * wanted / one.span**2 + 0.005
        shear = 5.0 / 6.0 * modulus / (2.0 * (1.0 + self.poisson)) * one.width * one.thickness
        while True:
            beam = section(
                law, modulus, self.poisson, one.width, one.thickness, wide=self.wide, top=top
            )
            drop, force = load_deflection(
                beam,
                one.span,
                thickness=one.thickness,
                support_radius=self.support_radius,
                shear_stiffness=shear,
            )
            drop = drop + compliance * force
            if drop[-1] >= wanted or top >= 3.0 or len(drop) < len(beam.moment):
                return drop, force, beam
            top *= 2.0

    def split(self, x: np.ndarray, alpha: float | None) -> tuple[Law, float, np.ndarray]:
        """풀이 변수 → (경화식, E, 시편마다의 장비 처짐). 양수인 것은 로그로 푼다."""
        coefficients = np.exp(x[:7])
        scale = self.yield_guess
        law = Law(
            swift=coefficients[:3] * np.array([scale, 1.0, 1.0]),
            hockett=coefficients[3:7] * np.array([scale, scale, 1.0, 1.0]),
            alpha=float(x[7]) if alpha is None else alpha,
        )
        if self.given_modulus is not None:
            return law, self.given_modulus, x[8:]
        return law, float(np.exp(x[8])) * self.slope_modulus, np.zeros(len(self.specimens))

    def misfit(self, x: np.ndarray, alpha: float | None) -> list[np.ndarray]:
        law, modulus, extra = self.split(x, alpha)
        out = []
        for one, more in zip(self.specimens, extra, strict=True):
            unit = one.span**3 / (48.0 * modulus * one.inertia)
            drop, force, _ = self.curve(one, law, modulus, float(more) * unit)
            predicted = np.interp(one.deflection, drop, force)
            out.append((predicted - one.force) / float(np.max(one.force)))
        return out

    def solve(
        self, start: np.ndarray, free: Sequence[int], alpha: float | None, pull: float = 0.0
    ) -> tuple[np.ndarray, float]:
        """`free` 칸만 움직여 맞춘다."""
        low, high = self.bounds()
        index = np.asarray(free, dtype=np.int64)

        def full(part: np.ndarray) -> np.ndarray:
            x = start.copy()
            x[index] = part
            return x

        def residual(part: np.ndarray) -> np.ndarray:
            pieces = [one / math.sqrt(len(one)) for one in self.misfit(full(part), alpha)]
            if pull:
                pieces.append(pull * (part - start[index]))
            return np.concatenate(pieces)

        inside = np.clip(start[index], low[index] + 1e-9, high[index] - 1e-9)
        x = full(least_squares(residual, inside, low[index], high[index]))
        return x, self.rmse(self.misfit(x, alpha))

    @staticmethod
    def rmse(misfit: Sequence[np.ndarray]) -> float:
        return math.sqrt(float(np.mean([np.mean(one**2) for one in misfit])))

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        pairs = np.log(np.asarray(_SWIFT_BOUNDS + _HOCKETT_BOUNDS))
        tail = (
            [(0.0, 5.0)] * len(self.specimens)
            if self.given_modulus is not None
            else [(math.log(0.5), math.log(3.0))]
        )
        both = np.concatenate((pairs, [(0.0, 1.0)], np.asarray(tail)))
        return both[:, 0], both[:, 1]

    def result(self, x: np.ndarray, alpha: float | None) -> Fitted:
        law, modulus, extra = self.split(x, alpha)
        misfit = self.misfit(x, alpha)
        reached = []
        compliance = []
        for one, more in zip(self.specimens, extra, strict=True):
            unit = one.span**3 / (48.0 * modulus * one.inertia)
            compliance.append(float(more) * unit)
            drop, _, beam = self.curve(one, law, modulus, compliance[-1])
            reached.append(
                float(np.interp(one.deflection[-1], drop, beam.plastic[: len(drop)]))
            )
        return Fitted(
            law=law,
            modulus=modulus,
            compliance=tuple(compliance),
            rmse=self.rmse(misfit),
            each=tuple(math.sqrt(float(np.mean(one**2))) for one in misfit),
            reached=tuple(reached),
        )


def _slope_modulus(one: Specimen) -> float:
    """처음 오르는 구간(최대 하중의 40 % 까지)의 기울기 → 보 식의 E."""
    first = one.force <= 0.4 * float(np.max(one.force))
    if int(first.sum()) < 3:
        first = np.arange(len(one.force)) < 3
    slope = float(np.polyfit(one.deflection[first], one.force[first], 1)[0])
    if not slope > 0:
        raise BendPlasticError(f"{one.label}의 처음 구간에서 하중이 오르지 않습니다.")
    return slope * one.span**3 / (48.0 * one.inertia)


def _problem(
    specimens: Sequence[Specimen],
    *,
    wide: bool,
    poisson: float,
    support_radius: float,
    modulus: float | None,
) -> _Problem:
    slope = float(np.mean([_slope_modulus(one) for one in specimens]))
    if wide:
        slope *= 1.0 - poisson**2
    # 완전 소성 단면의 모멘트 bh²σ/4 = FL/4 에서 어림한 응력.
    guess = float(
        np.mean(
            [
                np.max(one.force) * one.span / (one.width * one.thickness**2)
                for one in specimens
            ]
        )
    )
    return _Problem(
        specimens=tuple(specimens),
        wide=wide,
        poisson=poisson,
        support_radius=support_radius,
        given_modulus=modulus,
        slope_modulus=slope,
        yield_guess=guess / (2.0 / math.sqrt(3.0) if wide else 1.0),
    )


def fit(problem: _Problem, alpha: float | None) -> tuple[Fitted, Fitted, Fitted]:
    """(조합, Swift 만, Hockett-Sherby 만). `alpha` 가 있으면 그 비중으로 고정한다.

    두 식을 따로 맞춘 값에서 조합을 시작한다 — 아홉 개를 처음부터 함께 풀면 시작값마다 다른
    답에 선다.
    """
    count = len(problem.specimens)
    tail = [0.05] * count if problem.given_modulus is not None else [0.0]
    ends = list(range(8, 8 + len(tail)))
    starts = [
        np.concatenate((np.log([1.2, e0, n, 0.75, 0.5, b, 0.8]), [0.5], tail))
        for e0, n, b in ((0.01, 0.15, 10.0), (0.002, 0.05, 60.0), (0.03, 0.4, 3.0))
    ]
    swift, _ = min(
        (problem.solve(x, [0, 1, 2, *ends], 1.0) for x in starts), key=lambda one: one[1]
    )
    hockett, _ = min(
        (problem.solve(x, [3, 4, 5, 6, *ends], 0.0) for x in starts), key=lambda one: one[1]
    )
    joined = np.concatenate((swift[:3], hockett[3:7], [0.5], (swift[8:] + hockett[8:]) / 2.0))
    free = [*range(7), *ends] if alpha is not None else [*range(8), *ends]
    if alpha == 0.0:
        both, fixed = hockett, 0.0
    elif alpha == 1.0:
        both, fixed = swift, 1.0
    else:
        both, _ = problem.solve(joined, free, alpha, PULL)
        fixed = alpha if alpha is not None else float(both[7])
    return (
        problem.result(both, fixed),
        problem.result(swift, 1.0),
        problem.result(hockett, 0.0),
    )


# ── 결과 ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Outcome:
    values: dict[str, float]
    plastic_strain: np.ndarray
    true_stress: np.ndarray
    detail: dict[str, Any]
    warnings: tuple[str, ...]


def input_digest(specimens: Sequence[Specimen], options: dict[str, Any]) -> str:
    """입력 해시. 단위를 바꾸며 생기는 끝자리 차이는 무시한다(유효숫자 9자리)."""

    def plain(value: Any) -> Any:
        if isinstance(value, bool | str) or value is None:
            return value
        return f"{float(value):.9g}"

    body = {
        "procedure": PROCEDURE,
        "options": {key: plain(options[key]) for key in sorted(options)},
        "specimens": [
            {
                "size": [plain(v) for v in (one.span, one.width, one.thickness)],
                "deflection": [plain(v) for v in one.deflection],
                "force": [plain(v) for v in one.force],
            }
            for one in specimens
        ],
    }
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _checked(value: float | None, name: str) -> float | None:
    if value is not None and not (math.isfinite(value) and value >= 0):
        raise BendPlasticError(f"{name}: 0 이상이어야 합니다({value})")
    return value


def solve(
    specimens: Sequence[Specimen],
    *,
    section_state: str = "auto",
    swift_weight: float | None = None,
    extrapolate_to: float | None = None,
    youngs_modulus: float | None = None,
    support_radius: float | None = None,
    poisson: float | None = None,
    deflection_source: str = "unknown",
) -> Outcome:
    """시편들의 하중-처짐에 경화식 한 벌을 함께 맞춘다.

    `section_state`는 auto · beam(좁은 보) · wide(넓은 판), `deflection_source`는 gauge(처짐계) ·
    crosshead · unknown이다. `youngs_modulus`를 주면 고정하고 장비 처짐을 대신 찾는다.
    """
    if not specimens:
        raise BendPlasticError("시편이 없습니다.")
    warnings: list[str] = []
    alpha = _checked(swift_weight, "Swift 비중 α")
    if alpha is not None and alpha > 1:
        raise BendPlasticError(f"Swift 비중 α는 0~1이어야 합니다: {alpha:g}")
    modulus = _checked(youngs_modulus, "탄성계수 E")
    radius = _checked(support_radius, "받침 반지름")
    to = _checked(extrapolate_to, "표를 늘릴 소성변형률")
    if poisson is not None and not 0 < poisson < 0.5:
        raise BendPlasticError(f"푸아송비는 0과 0.5 사이여야 합니다: {poisson:g}")
    if deflection_source not in ("gauge", "crosshead", "unknown"):
        raise BendPlasticError(
            f"처짐 측정은 gauge · crosshead · unknown 중 하나입니다: {deflection_source}"
        )
    digest = input_digest(
        specimens,
        {
            "section_state": section_state,
            "swift_weight": alpha,
            "extrapolate_to": to,
            "youngs_modulus": modulus,
            "support_radius": radius,
            "poisson": poisson,
            "deflection_source": deflection_source,
        },
    )
    poisson_given = poisson is not None
    poisson = POISSON if poisson is None else poisson
    widest = max(one.width / one.thickness for one in specimens)
    narrowest = min(one.width / one.thickness for one in specimens)
    state = section_state or "auto"
    if state not in ("auto", "beam", "wide"):
        raise BendPlasticError(f"단면 가정은 auto · beam · wide 중 하나입니다: {state}")
    wide = state == "wide" or (state == "auto" and widest >= WIDE_RATIO)
    if state == "auto" and widest >= WIDE_RATIO > narrowest:
        warnings.append(
            f"시편마다 폭/두께가 {narrowest:.3g} ~ {widest:.3g} 로 갈려 모두 넓은 판으로 "
            "풀었습니다 — 좁은 시편과 넓은 시편은 따로 묶으세요."
        )

    problem = _problem(
        specimens,
        wide=wide,
        poisson=poisson,
        support_radius=radius or 0.0,
        modulus=modulus or None,
    )
    best, swift, hockett = fit(problem, alpha)
    measured = max(best.reached)
    if measured < 0.002:
        raise BendPlasticError(
            f"바깥 면의 소성변형률이 {measured:.2g} 에 그칩니다 — 거의 탄성인 시험이라 "
            "경화식을 맞출 수 없습니다. 더 깊이 누른 시험을 쓰세요."
        )
    if to is not None and to <= measured:
        raise BendPlasticError(
            f"표를 늘릴 소성변형률({to:g})이 시험이 이른 값({measured:.4g}) 이하입니다."
        )

    grid = measured * np.linspace(0.0, 1.0, 40) ** 2
    if to is not None:
        grid = np.concatenate((grid, np.linspace(measured, to, 21)[1:]))
    stress = best.law.stress(grid)
    end = np.array([measured, to if to is not None else measured])
    at_swift, at_hockett = swift.law.stress(end), hockett.law.stress(end)

    if best.rmse > 0.03:
        warnings.append(
            f"계산한 하중-처짐이 잰 것과 {best.rmse:.1%} 어긋납니다(최대 하중 대비) — 치수 · "
            "단면 가정 · 접촉점 · 토우 보정을 보세요."
        )
    likewise = max(swift.rmse, hockett.rmse) <= best.rmse + SAME_FIT
    if alpha is None and likewise:
        warnings.append(
            f"α {best.law.alpha:.2g} 는 이 시험이 정한 값이 아닙니다 — Swift 만으로도(오차 "
            f"{swift.rmse:.2%}), Hockett-Sherby 만으로도({hockett.rmse:.2%}) 비슷하게 맞습니다"
            f"(둘을 섞으면 {best.rmse:.2%})."
        )
    if to is not None:
        warnings.append(
            f"소성변형률 {measured:.4g} 까지가 시험이 답한 범위입니다. {to:g} 에서 Swift 만은 "
            f"{at_swift[1] / 1e6:.4g}, Hockett-Sherby 만은 {at_hockett[1] / 1e6:.4g}, 둘을 섞은 식은 "
            f"{stress[-1] / 1e6:.4g} MPa 입니다 — 참값이 이 사이에 있다는 뜻은 아닙니다."
        )
    if not modulus and deflection_source != "gauge":
        warnings.append(
            f"탄성계수 {best.modulus / 1e9:.4g} GPa 는 하중-처짐에서 낸 값입니다 — "
            "크로스헤드로 쟀으면 장비 처짐이 섞여 E 가 작고 소성 표도 틀어집니다. 아는 E 를 "
            "넣으면 장비 처짐을 함께 풉니다."
        )
    deepest = max(float(one.deflection[-1]) / one.span for one in specimens)
    if deepest > 0.1 and radius is None:
        warnings.append(
            f"처짐이 스팬의 {deepest:.0%} 입니다 — 받침 반지름을 넣어야 받침에서 미끄러진 "
            "만큼 스팬이 줄어드는 것이 맞게 들어갑니다."
        )
    shortest = min(one.span / one.thickness for one in specimens)
    if shortest < 8:
        warnings.append(
            f"스팬/두께가 {shortest:.3g} 로 짧습니다 — 누르는 자리의 눌림과 전단을 보 식이 다 "
            "못 담아 응력이 어긋날 수 있습니다."
        )

    curves = []
    for one, more, error, reached in zip(
        specimens, best.compliance, best.each, best.reached, strict=True
    ):
        drop, force, _ = problem.curve(one, best.law, best.modulus, more)
        curves.append(
            {
                "label": one.label,
                "rmse": error,
                "plastic_strain_max": reached,
                "machine_compliance": more,
                "deflection": [float(v) for v in one.deflection],
                "force": [float(v) for v in one.force],
                "force_fitted": [float(v) for v in np.interp(one.deflection, drop, force)],
            }
        )

    k, e0, n = (float(v) for v in best.law.swift)
    s0, q, b, m = (float(v) for v in best.law.hockett)
    values = {
        "youngs_modulus_fit": best.modulus,
        "yield_stress_fit": float(best.law.stress(np.array([0.002]))[0]),
        "swift_weight": best.law.alpha,
        "swift_k": k,
        "swift_e0": e0,
        "swift_n": n,
        "hs_sigma_0": s0,
        "hs_q": q,
        "hs_b": b,
        "hs_n": m,
        "force_rmse": best.rmse,
        "plastic_strain_max": measured,
        "stress_at_max": float(best.law.stress(end[:1])[0]),
        "form_spread": float(abs(at_swift[0] - at_hockett[0]) / stress[-1]),
        "sample_count": float(len(specimens)),
    }
    return Outcome(
        values=values,
        plastic_strain=grid,
        true_stress=stress,
        detail={
            "section": "wide" if wide else "beam",
            "procedure": PROCEDURE,
            "verification": VERIFICATION,
            "input_sha256": digest,
            "poisson_ratio": poisson,
            "poisson_given": poisson_given,
            "deflection_source": deflection_source,
            "modulus_given": bool(modulus),
            "alpha_given": alpha is not None,
            "extrapolated_to": to,
            "single": {"swift_rmse": swift.rmse, "hockett_sherby_rmse": hockett.rmse},
            "members": curves,
        },
        warnings=tuple(warnings),
    )

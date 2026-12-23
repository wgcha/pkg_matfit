"""DCB·ENF 시편의 빠른 계산기: 1차원 보 + cohesive 층(계약 stage27-tape-static §5).

Hermite 보 요소의 전체 에너지 Π = ½qᵀKq + Σ∫φ(δ)를 처방 변위마다 줄여 하중–변위를 얻는다. φ는 `cohesive.ModeLaw`의 일이다.

- DCB: 한 팔의 (w, θ). 벌어짐 δ = 2w. 눌린 곳(δ < 0)은 처음 강성 그대로다.
- ENF: 두 팔이 같은 처짐이라 (w, θ, u). 미끄럼 δ = 2u − (팔 + 테이프 두께)·w′, 방향에 상관없이 같은 법칙.

x = 0은 하중점(DCB)·왼쪽 받침(ENF)이다. 되돌림 이력은 없다(단조 하중). 전단 변형과 판의 폭 방향 효과는 넣지 않는다.
메쉬·시편 형상·솔버를 모르는 순수 계산이다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .cohesive import ModeLaw, work_at
from .errors import ErrorCode, MatfitError

BONDED_ELEMENTS = 120              # 붙은 구간 기본 분할(480분할과의 차이: 점착제 0.04 %, 뻣뻣하고 강한 접착제 0.5 % 이하)
MAX_ITERATIONS = 200               # 변위 스텝마다
_HALVES = tuple(0.5 ** i for i in range(6))      # 접선 스텝: 그대로, 그리고 5번 반으로
STRETCH = 64.0                     # 할선 스텝을 늘리는 한도
CONVERGED = 1e-10                  # 예측 감소량 / Π
ROUNDING = 1e-7                    # 이 아래면 Π를 비교하지 않고 접선 스텝 하나로 끝낸다(Π 차이가 반올림 오차에 묻힌다)
SLIDE_SPRING = 1e-9                # 완전히 갈라진 ENF의 미끄럼을 잡는 스프링(전체, EA/길이의 배수)

_GP, _GW = np.polynomial.legendre.leggauss(3)
_XI, _WI = (_GP + 1) / 2, _GW / 2


@dataclass(frozen=True, slots=True)
class BeamCase:
    """시편과 하중 위치. `crack_mm` = 하중점(ENF는 왼쪽 받침)에서 균열 끝까지, `bonded_mm` = 균열 끝에서 시편 끝까지."""
    kind: Literal["dcb", "enf"]
    e_mpa: float                   # 팔의 탄성계수
    width_mm: float
    arm_mm: float
    tape_mm: float
    crack_mm: float
    bonded_mm: float
    half_span_mm: float = 0.0      # ENF만: 받침 사이 거리의 반


@dataclass(frozen=True, eq=False, slots=True)
class BeamCurve:
    """처방 변위마다의 값(첫 점은 0). DCB 변위 = 하중점 벌어짐, ENF 변위 = 누름 변위."""
    displacement: np.ndarray
    force: np.ndarray
    arm_stress: np.ndarray         # 팔 겉면의 최대 응력 MPa
    tip_separation: np.ndarray     # 처음 균열 끝의 벌어짐(DCB)·미끄럼 크기(ENF) mm
    converged: bool                # 모든 스텝이 풀렸는가
    reached_end: bool              # 균열 끝부터 이어진 상한 구간이 시편 끝에 닿았는가(DCB는 끝에서 1/λ 안이면 닿은 것으로 본다)


@dataclass(frozen=True, eq=False, slots=True)
class _Model:
    """보 = 요소마다 변형률(곡률·축)의 제곱합, 테이프 = 적분점마다 φ(δ). 둘 다 `행 @ q[자유도]`와 무게로 적는다."""
    size: int                      # 자유도 수
    dofs: np.ndarray               # 요소의 자유도 번호 (요소, k). 첫 요소가 균열부라 테이프는 dofs[1:]
    strain_rows: np.ndarray        # (요소, 변형률, k)
    strain_weight: np.ndarray      # 변형률 제곱에 곱하는 강성 (요소, 변형률)
    stiffness: np.ndarray          # 위 둘로 만든 보의 강성 행렬
    gap_rows: np.ndarray           # 적분점의 δ (테이프 요소, 3, k)
    gap_weight: np.ndarray         # 적분점의 넓이 (테이프 요소, 3)
    gap_x: np.ndarray              # 적분점의 위치 (테이프 요소, 3)
    surface_rows: np.ndarray       # 팔 겉면 응력: (굽힘, 축) × 요소 × 양 끝 × k
    tip_dofs: np.ndarray
    tip_row: np.ndarray            # 균열 끝의 δ = tip_row @ q[tip_dofs]
    fixed: tuple[int, ...]         # 변위를 정한 자유도, 마지막이 하중점
    load_share: float              # 하중점 자유도 / 입력 변위


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


def _positive(value: float) -> bool:
    return math.isfinite(value) and value > 0


def _check(case: BeamCase, law: ModeLaw) -> None:
    if case.kind not in ("dcb", "enf"):
        raise _invalid(f"시험 종류는 dcb 또는 enf여야 합니다: {case.kind!r}")
    named = [("팔 탄성계수", case.e_mpa), ("시편 폭", case.width_mm), ("팔 두께", case.arm_mm),
             ("테이프 두께", case.tape_mm), ("균열 길이", case.crack_mm), ("붙은 길이", case.bonded_mm)]
    if case.kind == "enf":
        named.append(("받침 사이 거리의 반", case.half_span_mm))
    for what, value in named:
        if not _positive(value):
            raise _invalid(f"{what} 값은 0보다 커야 합니다: {value}")
    if case.kind == "enf":
        if case.crack_mm >= case.half_span_mm:
            raise _invalid(f"누름 롤러가 균열 끝보다 왼쪽에 있습니다: 받침에서 균열 끝까지 {case.crack_mm:g} mm는 "
                           f"받침 사이 거리의 반 {case.half_span_mm:g} mm보다 짧아야 합니다")
        if case.crack_mm + case.bonded_mm < 2 * case.half_span_mm * (1 - 1e-9):
            raise _invalid(f"오른쪽 받침이 시편 밖에 있습니다: 왼쪽 받침에서 시편 끝까지 "
                           f"{case.crack_mm + case.bonded_mm:g} mm가 받침 사이 거리 {2 * case.half_span_mm:g} mm보다 짧습니다")
    law.points(case.tape_mm)       # 성립하지 않는 법칙이면 INVALID_INPUT


def support_length(case: BeamCase, law: ModeLaw) -> float:
    """1/λ mm: DCB에서 테이프가 팔을 잡아 주는 길이(탄성 바닥 위의 보). λ = (2·K·b/(4·E·I))^¼, K = 강성 계수/두께."""
    bending = case.e_mpa * case.width_mm * case.arm_mm ** 3 / 12
    return (4 * bending * case.tape_mm / (2 * law.modulus * case.width_mm)) ** 0.25


def _grid(case: BeamCase, elements: int) -> tuple[np.ndarray, tuple[int, ...]]:
    """절점 x와 (누름 롤러, 오른쪽 받침)의 절점 번호(DCB는 빈 튜플). 균열부는 요소 하나."""
    end = case.crack_mm + case.bonded_mm
    if case.kind == "dcb":
        return np.concatenate(([0.0], np.linspace(case.crack_mm, end, elements + 1))), ()
    mid, right = case.half_span_mm, 2 * case.half_span_mm
    left = max(2, round((mid - case.crack_mm) / case.bonded_mm * elements))
    over = max(1, round((end - right) / case.bonded_mm * elements)) if end - right > 1e-9 * right else 0
    main = max(2, elements - left - over)
    parts = [np.array([0.0]), np.linspace(case.crack_mm, mid, left + 1), np.linspace(mid, right, main + 1)[1:]]
    if over:
        parts.append(np.linspace(right, end, over + 1)[1:])
    return np.concatenate(parts), (left + 1, left + main + 1)


def _hermite(xi: np.ndarray, size: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """요소 안 위치 ξ(0~1)에서 처짐·기울기·곡률의 행. 결과 (요소, ξ, 4), 자유도 순서 (w, θ, w, θ)."""
    s, t = np.meshgrid(size, xi, indexing="ij")
    w = np.stack([1 - 3 * t ** 2 + 2 * t ** 3, s * (t - 2 * t ** 2 + t ** 3), 3 * t ** 2 - 2 * t ** 3,
                  s * (t ** 3 - t ** 2)], -1)
    slope = np.stack([(6 * t ** 2 - 6 * t) / s, 1 - 4 * t + 3 * t ** 2, (6 * t - 6 * t ** 2) / s,
                      3 * t ** 2 - 2 * t], -1)
    curvature = np.stack([(12 * t - 6) / s ** 2, (6 * t - 4) / s, (6 - 12 * t) / s ** 2, (6 * t - 2) / s], -1)
    return w, slope, curvature


def _matrix(rows: np.ndarray, weight: np.ndarray, dofs: np.ndarray, n: int) -> np.ndarray:
    """Σ 무게·행ᵀ행 을 전체 행렬 (n, n)로 모은다."""
    blocks = (rows * weight[:, :, None]).transpose(0, 2, 1) @ rows
    spots = (dofs[:, :, None] * n + dofs[:, None, :]).ravel()
    return np.bincount(spots, blocks.ravel(), n * n).reshape(n, n)


def _build(case: BeamCase, elements: int) -> _Model:
    x, marks = _grid(case, elements)
    size, count = np.diff(x), x.size - 1
    b, h, e = case.width_mm, case.arm_mm, case.e_mpa
    dcb = case.kind == "dcb"
    arms, per, k = (1, 2, 4) if dcb else (2, 3, 6)
    n = per * x.size
    order = (0, 1, 2, 3) if dcb else (0, 1, 3, 4, 2, 5)        # ENF: 굽힘 네 개 뒤에 u 두 개
    dofs = per * np.arange(count)[:, None] + np.array(order)
    strain = np.zeros((count, 3 if dcb else 5, k))
    strain_weight = np.zeros(strain.shape[:2])
    strain[:, :3, :4] = _hermite(_XI, size)[2]
    strain_weight[:, :3] = arms * e * b * h ** 3 / 12 * size[:, None] * _WI
    surface = np.zeros((2, count, 2, k))
    surface[0, :, :, :4] = e * h / 2 * _hermite(np.array([0.0, 1.0]), size)[2]
    w, slope, _ = _hermite(_XI, size[1:])
    gap = np.zeros((count - 1, 3, k))
    if dcb:
        gap[:, :, :4] = 2 * w
        tip_dofs, tip_row, share, fixed = np.array([per]), np.array([2.0]), 0.5, (0,)
    else:
        axial, lever = arms * e * b * h, h + case.tape_mm
        strain[:, 3, 4:] = np.array([-1.0, 1.0]) / size[:, None]
        strain_weight[:, 3] = axial * size
        strain[:, 4, 4:] = 0.5                                 # 다 갈라지면 u가 떠다니므로 아주 약하게 잡는다
        strain_weight[:, 4] = SLIDE_SPRING * axial / x[-1] * size / x[-1]
        surface[1, :, :, 4:] = e * strain[:, 3:4, 4:]
        gap[:, :, :4] = -lever * slope
        gap[:, :, 4:] = 2 * np.stack([1 - _XI, _XI], -1)
        tip_dofs, tip_row, share = np.array([per + 1, per + 2]), np.array([-lever, 2.0]), 1.0
        fixed = (0, per * marks[1], per * marks[0])
    return _Model(n, dofs, strain, strain_weight, _matrix(strain, strain_weight, dofs, n), gap,
                  share * b * size[1:, None] * _WI, x[1:-1, None] + size[1:, None] * _XI, surface, tip_dofs,
                  tip_row, fixed, share)


def _solve(model: _Model, law: ModeLaw, points: tuple[float, float, float, float], tape: float, q: np.ndarray,
           both_ways: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """처방 자유도는 이미 넣은 q에서 출발해 Π를 줄인다. 결과 (q, 절점 힘, 적분점의 δ 크기, 풀렸는가)."""
    stress, d1, d2, df = points
    elastic, soften = stress / d1, -stress / (df - d2)
    n, dofs, rows, weight, fixed = model.size, model.dofs, model.gap_rows, model.gap_weight, np.array(model.fixed)

    def state(q: np.ndarray):
        local = q[dofs][:, :, None]
        strain = (model.strain_rows @ local)[:, :, 0]         # 처짐이 아니라 변형률로 더해야 반올림 오차가 작다
        gap = (rows @ local[1:])[:, :, 0]
        size = np.abs(gap) if both_ways else np.maximum(gap, 0.0)
        pressed = np.zeros_like(gap) if both_ways else np.minimum(gap, 0.0)
        pull = law.traction(size, tape)
        tangent = np.where(size < d1, elastic, np.where(size < d2, 0.0, np.where(size < df, soften, 0.0)))
        secant = np.where(size <= d1, elastic, pull / np.maximum(size, d1))
        moment = model.strain_weight * strain
        force = (moment[:, None, :] @ model.strain_rows)[:, 0]
        force[1:] += ((weight * (pull * np.sign(gap) + elastic * pressed))[:, None, :] @ rows)[:, 0]
        energy = float((moment * strain).sum() / 2
                       + (weight * (work_at(size, *points) + elastic * pressed ** 2 / 2)).sum())
        return np.bincount(dofs.ravel(), force.ravel(), n), energy, tangent, secant, size

    def step(load: np.ndarray, slope: np.ndarray) -> tuple[np.ndarray, float]:
        """(걸음, 예측 감소량). 풀 수 없으면 감소량이 nan."""
        a = model.stiffness + _matrix(rows, weight * slope, dofs[1:], n)
        a[fixed, :] = 0.0
        a[:, fixed] = 0.0
        a[fixed, fixed] = 1.0
        rhs = -load
        rhs[fixed] = 0.0
        try:
            dq = np.linalg.solve(a, rhs)
        except np.linalg.LinAlgError:
            return rhs, math.nan
        return dq, float(rhs @ dq) if np.isfinite(dq).all() else math.nan

    load, energy, tangent, secant, size = state(q)
    newton = True
    for _ in range(MAX_ITERATIONS):
        dq, drop = step(load, tangent if newton else secant)
        if newton and not drop >= 0:                          # 하강 방향이 아님(연화) → 할선 스텝
            newton = False
            continue
        if not math.isfinite(drop):
            return q, load, size, False
        if drop <= CONVERGED * energy:
            return q, load, size, True
        if newton and drop <= ROUNDING * energy:
            q = q + dq
            load, _, _, _, size = state(q)
            return q, load, size, True
        if newton:
            for scale in _HALVES:
                found = state(q + scale * dq)
                if found[1] <= energy - 1e-4 * scale * drop:
                    q, (load, energy, tangent, secant, size) = q + scale * dq, found
                    break
            else:
                newton = False
            continue
        scale, found = 1.0, state(q + dq)                     # 할선 스텝은 Π를 반드시 줄인다. 더 줄면 두 배로 늘린다
        while scale < STRETCH:
            longer = state(q + 2 * scale * dq)
            if not longer[1] < found[1]:
                break
            scale, found = 2 * scale, longer
        q, (load, energy, tangent, secant, size) = q + scale * dq, found
        newton = True
    return q, load, size, False


def beam_curve(case: BeamCase, law: ModeLaw, end_mm: float, *, steps: int = 60,
               elements: int | None = None) -> BeamCurve:
    """0부터 `end_mm`까지 고른 간격 `steps`개로 벌리거나 누른 곡선. 풀리지 않은 스텝이 있으면 `converged=False`(예외 아님)."""
    _check(case, law)
    if not _positive(end_mm):
        raise _invalid(f"끝 변위는 0보다 커야 합니다: {end_mm}")
    if steps < 1:
        raise _invalid(f"변위 스텝 수는 1 이상이어야 합니다: {steps}")
    count = BONDED_ELEMENTS if elements is None else elements
    if count < 4:
        raise _invalid(f"붙은 구간 분할 수는 4 이상이어야 합니다: {count}")
    model = _build(case, count)
    points = law.points(case.tape_mm)
    disp = np.linspace(0.0, end_mm, steps + 1)
    force, stress, tip = np.zeros(steps + 1), np.zeros(steps + 1), np.zeros(steps + 1)
    # 하중 곡선이 긴 시편과 2 % 넘게 달라지기 시작하는 곳(DCB 자체 계산: 상한 구간이 끝에서 1/λ 안에 들어올 때)
    margin = support_length(case, law) if case.kind == "dcb" else 0.0
    before_end = model.gap_x <= max(case.crack_mm + case.bonded_mm - margin, model.gap_x[0, 0])
    q = np.zeros(model.size)
    at = model.fixed[-1]
    converged, reached = True, False
    for i in range(1, steps + 1):
        if i > 1:
            q = q * (disp[i] / disp[i - 1])                   # 첫 추정 = 앞 해를 변위 비로 늘린 값
        q[at] = model.load_share * disp[i]
        q, load, gap, ok = _solve(model, law, points, case.tape_mm, q, case.kind == "enf")
        converged &= ok
        reached |= bool((gap[before_end] > points[1]).all())
        force[i] = load[at]
        bend, axial = np.abs((model.surface_rows @ q[model.dofs][None, :, :, None])[..., 0])
        stress[i] = (bend + axial).max()
        tip[i] = abs(model.tip_row @ q[model.tip_dofs])
    for values in (disp, force, stress, tip):
        values.flags.writeable = False
    return BeamCurve(disp, force, stress, tip, converged, reached)


def initial_stiffness(case: BeamCase, law: ModeLaw) -> float:
    """테이프가 상하기 전 하중/변위 N/mm."""
    _check(case, law)
    model = _build(case, BONDED_ELEMENTS)
    a = model.stiffness + _matrix(model.gap_rows, model.gap_weight * law.modulus / case.tape_mm, model.dofs[1:],
                                  model.size)
    at, free = model.fixed[-1], np.setdiff1d(np.arange(model.size), model.fixed)
    q = np.zeros(model.size)
    q[at] = model.load_share
    q[free] = np.linalg.solve(a[np.ix_(free, free)], -a[free, at] * q[at])
    return float(a[at] @ q)


__all__ = ["BONDED_ELEMENTS", "BeamCase", "BeamCurve", "beam_curve", "initial_stiffness", "support_length"]

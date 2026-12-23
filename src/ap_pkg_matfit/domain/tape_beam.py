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
GROUP = 5                          # 한 번에 줄이는 이웃 요소 수(`_solve_chain`)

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
    dofs: np.ndarray               # 요소의 자유도 번호 (요소, k = 왼쪽 절점, 오른쪽 절점). 첫 요소가 균열부라 테이프는 dofs[1:]
    strain_rows: np.ndarray        # (요소, 변형률, k)
    strain_weight: np.ndarray      # 변형률 제곱에 곱하는 강성 (요소, 변형률)
    stiffness: np.ndarray          # 위 둘로 만든 보의 강성 (요소, k, k). 정한 자유도는 행·열이 0이고 대각만 1
    gap_rows: np.ndarray           # 적분점의 δ (테이프 요소, 3, k)
    gap_weight: np.ndarray         # 적분점의 넓이 (테이프 요소, 3)
    gap_x: np.ndarray              # 적분점의 위치 (테이프 요소, 3)
    surface_rows: np.ndarray       # 팔 겉면 응력: (굽힘, 축) × 요소 × 양 끝 × k
    tip_dofs: np.ndarray
    tip_row: np.ndarray            # 균열 끝의 δ = tip_row @ q[tip_dofs]
    free: np.ndarray               # 변위를 정하지 않은 자유도면 1, 정했으면 0 (절점, 절점의 자유도)
    load_at: int                   # 하중점의 자유도
    load_share: float              # 하중점 자유도 / 입력 변위


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


def _positive(value: float) -> bool:
    return math.isfinite(value) and value > 0


def _check(case: BeamCase, law: ModeLaw) -> None:
    if case.kind not in ("dcb", "enf"):
        raise _invalid(f"시험 종류는 dcb 또는 enf여야 합니다: {case.kind!r}")
    named = [("판 탄성계수", case.e_mpa), ("시편 폭", case.width_mm), ("판 두께", case.arm_mm),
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


def _blocks(rows: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """요소마다 Σ 무게·행ᵀ행 (요소, k, k)."""
    return (rows * weight[:, :, None]).transpose(0, 2, 1) @ rows


def _build(case: BeamCase, elements: int) -> _Model:
    x, marks = _grid(case, elements)
    size, count = np.diff(x), x.size - 1
    b, h, e = case.width_mm, case.arm_mm, case.e_mpa
    dcb = case.kind == "dcb"
    arms, per, k = (1, 2, 4) if dcb else (2, 3, 6)
    dofs = per * np.arange(count)[:, None] + np.arange(k)
    bend, slide = ([0, 1, 2, 3], []) if dcb else ([0, 1, 3, 4], [2, 5])      # 요소 자유도 가운데 (w, θ, w, θ)와 (u, u)
    strain = np.zeros((count, 3 if dcb else 5, k))
    strain_weight = np.zeros(strain.shape[:2])
    strain[:, :3][..., bend] = _hermite(_XI, size)[2]
    strain_weight[:, :3] = arms * e * b * h ** 3 / 12 * size[:, None] * _WI
    surface = np.zeros((2, count, 2, k))
    surface[0][..., bend] = e * h / 2 * _hermite(np.array([0.0, 1.0]), size)[2]
    w, slope, _ = _hermite(_XI, size[1:])
    gap = np.zeros((count - 1, 3, k))
    if dcb:
        gap[..., bend] = 2 * w
        tip_dofs, tip_row, share, fixed = np.array([per]), np.array([2.0]), 0.5, (0,)
    else:
        axial, lever = arms * e * b * h, h + case.tape_mm
        strain[:, 3][:, slide] = np.array([-1.0, 1.0]) / size[:, None]
        strain_weight[:, 3] = axial * size
        strain[:, 4][:, slide] = 0.5                           # 다 갈라지면 u가 떠다니므로 아주 약하게 잡는다
        strain_weight[:, 4] = SLIDE_SPRING * axial / x[-1] * size / x[-1]
        surface[1] = e * strain[:, 3:4]
        gap[..., bend] = -lever * slope
        gap[..., slide] = 2 * np.stack([1 - _XI, _XI], -1)
        tip_dofs, tip_row, share = np.array([per + 1, per + 2]), np.array([-lever, 2.0]), 1.0
        fixed = (0, per * marks[1], per * marks[0])
    free = np.ones(per * x.size)
    free[list(fixed)] = 0.0
    held = free[dofs]
    stiffness = _blocks(strain * held[:, None], strain_weight) + (1 - held)[:, :, None] * np.eye(k)
    return _Model(dofs, strain, strain_weight, stiffness, gap, share * b * size[1:, None] * _WI,
                  x[1:-1, None] + size[1:, None] * _XI, surface, tip_dofs, tip_row, free.reshape(-1, per), fixed[-1],
                  share)


def _solve_chain(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """이웃 절점끼리만 이어진 연립방정식. a = 요소 행렬 (요소, 2p, 2p), b = 절점의 오른쪽 값 (절점, p). 특이하면 LinAlgError.

    요소 `GROUP`개를 묶어 안쪽 절점을 없애면(정적 축약) 묶음 하나가 다시 요소 하나인 짧은 사슬이 된다. 이것을 되풀이한다.
    전체 행렬을 한 번에 풀면 BLAS가 스레드를 쓰고(OpenBLAS는 100 × 100부터) 여러 프로세스가 함께 돌 때 수백 배 느려진다.
    """
    nodes, p = b.shape
    many = -(-len(a) // GROUP)
    spare = many * GROUP - len(a)
    if spare:                                                # 모자란 자리는 아무 데도 이어지지 않은 절점(대각 1)으로 채운다
        blank = np.zeros((2 * p, 2 * p))
        blank[p:, p:] = np.eye(p)
        a, b = np.concatenate((a, np.tile(blank, (spare, 1, 1)))), np.concatenate((b, np.zeros((spare, p))))
    wide = (GROUP + 1) * p
    whole = np.zeros((many, wide, wide))
    for i in range(GROUP):
        spot = slice(i * p, (i + 2) * p)
        whole[:, spot, spot] += a[i::GROUP]
    if many == 1:
        return np.linalg.solve(whole[0], b.ravel()).reshape(-1, p)[:nodes]
    inner, ends = slice(p, -p), np.r_[:p, wide - p:wide]
    of_inner, of_ends = whole[:, inner], whole[:, ends]
    alone = b[:-1].reshape(many, GROUP, p)[:, 1:].reshape(many, -1, 1)
    solved = np.linalg.solve(of_inner[:, :, inner], np.concatenate((of_inner[:, :, ends], alone), axis=2))
    passed = of_ends[:, :, inner] @ solved                   # 안쪽을 없애면서 양 끝으로 넘어가는 몫
    joints = b[::GROUP].copy()
    joints[:-1] -= passed[:, :p, -1]
    joints[1:] -= passed[:, p:, -1]
    joints = _solve_chain(of_ends[:, :, ends] - passed[:, :, :-1], joints)
    x = np.empty_like(b)
    x[::GROUP] = joints
    pair = np.concatenate((joints[:-1], joints[1:]), axis=1)[:, :, None]
    x[:-1].reshape(many, GROUP, p)[:, 1:] = (solved[:, :, -1:] - solved[:, :, :-1] @ pair).reshape(many, GROUP - 1, p)
    return x[:nodes]


def _step(model: _Model, slope: np.ndarray, load: np.ndarray) -> np.ndarray:
    """(보 + 강성이 slope인 테이프)·dq = −load. 정한 자유도의 dq는 0."""
    a = model.stiffness.copy()
    a[1:] += _blocks(model.gap_rows * model.free.ravel()[model.dofs[1:]][:, None], model.gap_weight * slope)
    return _solve_chain(a, -load.reshape(model.free.shape) * model.free).ravel()


def _strains(model: _Model, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(보의 변형률, 적분점의 δ). 힘과 에너지는 처짐이 아니라 변형률로 더해야 반올림 오차가 작다."""
    local = q[model.dofs][:, :, None]
    return (model.strain_rows @ local)[:, :, 0], (model.gap_rows @ local[1:])[:, :, 0]


def _forces(model: _Model, moment: np.ndarray, pull: np.ndarray) -> np.ndarray:
    """절점 힘. moment = 강성·변형률 (요소, 변형률), pull = 넓이·응력 (테이프 요소, 3)."""
    force = (moment[:, None, :] @ model.strain_rows)[:, 0]
    force[1:] += (pull[:, None, :] @ model.gap_rows)[:, 0]
    return np.bincount(model.dofs.ravel(), force.ravel(), model.free.size)


def _solve(model: _Model, law: ModeLaw, points: tuple[float, float, float, float], tape: float, q: np.ndarray,
           both_ways: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """처방 자유도는 이미 넣은 q에서 출발해 Π를 줄인다. 결과 (q, 절점 힘, 적분점의 δ 크기, 풀렸는가)."""
    stress, d1, d2, df = points
    elastic, soften = stress / d1, -stress / (df - d2)
    weight = model.gap_weight

    def state(q: np.ndarray):
        strain, gap = _strains(model, q)
        size = np.abs(gap) if both_ways else np.maximum(gap, 0.0)
        pressed = np.zeros_like(gap) if both_ways else np.minimum(gap, 0.0)
        pull = law.traction(size, tape)
        tangent = np.where(size < d1, elastic, np.where(size < d2, 0.0, np.where(size < df, soften, 0.0)))
        secant = np.where(size <= d1, elastic, pull / np.maximum(size, d1))
        moment = model.strain_weight * strain
        load = _forces(model, moment, weight * (pull * np.sign(gap) + elastic * pressed))
        energy = float((moment * strain).sum() / 2
                       + (weight * (work_at(size, *points) + elastic * pressed ** 2 / 2)).sum())
        return load, energy, tangent, secant, size

    def step(load: np.ndarray, slope: np.ndarray) -> tuple[np.ndarray, float]:
        """(걸음, 예측 감소량). 풀 수 없으면 감소량이 nan."""
        try:
            dq = _step(model, slope, load)
        except np.linalg.LinAlgError:
            return load, math.nan
        return dq, float(-load @ dq) if np.isfinite(dq).all() else math.nan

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
    q = np.zeros(model.free.size)
    at = model.load_at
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
    spring = np.full_like(model.gap_weight, law.modulus / case.tape_mm)

    def forces(q: np.ndarray) -> np.ndarray:
        strain, gap = _strains(model, q)
        return _forces(model, model.strain_weight * strain, model.gap_weight * spring * gap)

    q = np.zeros(model.free.size)
    q[model.load_at] = model.load_share
    q = q + _step(model, spring, forces(q))
    return float(forces(q)[model.load_at])


__all__ = ["BONDED_ELEMENTS", "BeamCase", "BeamCurve", "beam_curve", "initial_stiffness", "support_length"]

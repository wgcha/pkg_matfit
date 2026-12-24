"""듀폰 지그 고속 시험의 빠른 계산기: 질점 넷과 스프링(계약 stage28-tape-impact §8.1·§8.4).

팁 → 접촉 → 창판 가운데 → 창판 휨 → 창판 가장자리 → 테이프(`cohesive.ModeLaw`) → 지그 판 → 땅. 아래(팁이 가는 쪽)가 +다.

- 접촉은 누를 때만, 테이프는 당길 때 법칙을 따르고 눌리면 처음 강성 그대로다. 테이프 넷이 고르게 벌어진다고 본다.
- 속도 항은 당기기 시작한 때부터 항복까지의 평균 변형률 속도로 한 번 정하고 굳힌다. 항복하는 순간의 값은 판의 울림에 따라 뛴다.
- 센서 힘 = 지그 판–땅 힘. 스테이지·시험기의 휨과 중력은 넣지 않는다.

시편·지그 형상과 솔버를 모르는 순수 계산이다(형상 → 입력은 `dupont_case`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .cohesive import ModeLaw
from .errors import ErrorCode, MatfitError

DAMPING = 0.05                     # 휨 스프링 둘의 감쇠비
STEP_PART = 0.1                    # 시간 간격 / 안정 한계(2/ω_max)
STEPS_TO_BREAK = 30                # 팁 속도로 파단 벌어짐까지 가는 동안의 최소 스텝 수
STEPS_TO_YIELD = 20                # 충돌부터 테이프가 최대 응력에 닿을 때까지의 최소 스텝 수
MAX_STEPS = 200_000
ENERGY_MARGIN = 1.5                # 충격 에너지 / 테이프를 다 떼는 에너지: 이보다 작으면 다 떨어지지 않을 수 있다


@dataclass(frozen=True, slots=True)
class ImpactCase:
    """질량 t, 강성 N/mm. 창판은 가운데와 가장자리 두 질점이다."""
    tip_t: float
    center_t: float
    edge_t: float
    plate_t: float                 # 지그 판의 유효 질량
    contact_stiffness: float       # 팁–창판
    panel_stiffness: float         # 창판의 휨
    plate_stiffness: float         # 지그 판과 받침
    area_mm2: float                # 테이프 넓이
    tape_mm: float                 # 테이프 두께
    velocity_mm_s: float
    end_time_s: float
    damping: float = DAMPING

    @property
    def energy_mj(self) -> float:
        """충격 에너지 ½mv²."""
        return 0.5 * self.tip_t * self.velocity_mm_s ** 2


@dataclass(frozen=True, eq=False, slots=True)
class ImpactCurve:
    """시각마다의 값(첫 점은 충돌 시작)과 테이프의 결과."""
    time: np.ndarray
    force: np.ndarray              # 센서 힘 N(누르는 쪽 +)
    tape_force: np.ndarray         # 테이프가 당기는 힘 N(눌리면 음수)
    tip_x: np.ndarray              # 팁의 이동 mm
    panel_x: np.ndarray            # 창판 가장자리의 이동 mm
    opening: np.ndarray            # 테이프의 벌어짐 mm
    rate: float | None             # 항복까지의 평균 변형률 속도 1/s(항복하지 않으면 None). 속도 항을 꺼도 알려 준다
    break_time: float | None       # 테이프가 다 떨어진 시각 s
    opening_ratio: float           # 가장 큰 벌어짐 / 파단 벌어짐(떨어지면 1)
    bend_force_max: float          # 창판을 휘게 하는 힘(휨 스프링, 크기)의 최댓값 N. 팁 접촉력은 창판의 관성만큼 이보다 크다
    steps: int


class _Tape:
    """테이프의 이력: 항복할 때 속도를 굳히고, 그 뒤로는 가장 크게 벌어진 점까지의 할선으로 되돌아간다."""
    __slots__ = ("law", "thickness", "rated", "spring", "since", "last", "rate", "points", "widest", "break_time")

    def __init__(self, law: ModeLaw, thickness: float, rated: bool) -> None:
        self.law, self.thickness, self.rated = law, thickness, rated
        self.spring = law.modulus / thickness
        self.since: float | None = 0.0                        # 이번에 당기기 시작한 시각(눌려 있으면 None)
        self.last = 0.0                                       # 앞 스텝의 벌어짐
        self.rate: float | None = None
        self.points: tuple[float, float, float, float] | None = None
        self.widest = 0.0
        self.break_time: float | None = None

    def stress(self, gap: float, time: float, dt: float) -> float:
        before, self.last = self.last, gap
        if gap <= 0:
            if gap < 0:
                self.since = None
            return self.spring * gap
        self.widest = max(self.widest, gap)
        if self.points is None:
            # 당기기 시작한 시각과 항복한 시각은 스텝 사이를 직선으로 이어 구한다: 스텝 수가 적어도 속도가 맞게
            if self.since is None:
                self.since = time - dt * gap / (gap - before)
            top = self.law.strength_at(gap / (time - self.since) / self.thickness if self.rated else None)
            if self.spring * gap < top:
                return self.spring * gap
            opened = top / self.spring
            passed = dt * min((gap - opened) / (gap - before), 1.0) if gap > before else 0.0
            rate = opened / (time - passed - self.since) / self.thickness
            used = rate if self.rated else None
            why = self.law.issue(self.thickness, used)
            if why:
                raise MatfitError(ErrorCode.NUMERICAL_FAILURE,
                                  f"변형률 속도 {rate:.3g} /s에서 테이프 법칙이 성립하지 않습니다: {why}")
            self.points = self.law.points(self.thickness, used)
            self.rate, self.widest = rate, gap
        if self.break_time is not None:
            return 0.0
        top, _, flat, broken = self.points
        if self.widest >= broken:
            self.break_time = time
            return 0.0
        left = top if self.widest <= flat else top * (broken - self.widest) / (broken - flat)
        return min(self.spring, left / self.widest) * gap

    def ratio(self) -> float:
        end = (self.points or self.law.points(self.thickness))[3]
        return min(self.widest / end, 1.0)


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


def _check(case: ImpactCase) -> None:
    for what, value in (("팁 질량", case.tip_t), ("창판 질량", min(case.center_t, case.edge_t)),
                        ("지그 판 질량", case.plate_t), ("접촉 강성", case.contact_stiffness),
                        ("창판 강성", case.panel_stiffness), ("지그 판 강성", case.plate_stiffness),
                        ("테이프 넓이", case.area_mm2), ("테이프 두께", case.tape_mm), ("속도", case.velocity_mm_s),
                        ("종료 시간", case.end_time_s)):
        if not (math.isfinite(value) and value > 0):
            raise _invalid(f"{what} 값은 0보다 커야 합니다(넣은 값 {value:g})")
    if not 0 <= case.damping < 1:
        raise _invalid(f"감쇠비는 0 이상 1 미만이어야 합니다(넣은 값 {case.damping:g})")


def _time_step(case: ImpactCase, law: ModeLaw) -> float:
    """안정 한계(스프링이 모두 붙은 처음 강성의 고유값)의 `STEP_PART`, 파단까지 `STEPS_TO_BREAK`스텝, 항복까지 `STEPS_TO_YIELD`스텝
    가운데 가장 짧은 것. 항복까지의 시간은 창판 휨 스프링이 팁 속도로 눌리며 가장자리를 미는 식 x = k·v·t³/(6·m)으로 어림한다."""
    springs = np.array([case.contact_stiffness, case.panel_stiffness, law.modulus / case.tape_mm * case.area_mm2,
                        case.plate_stiffness])
    k = np.diag(springs + np.concatenate(([0.0], springs[:3]))) - np.diag(springs[:3], 1) - np.diag(springs[:3], -1)
    s = 1.0 / np.sqrt([case.tip_t, case.center_t, case.edge_t, case.plate_t])
    fastest = math.sqrt(np.linalg.eigvalsh(k * s[:, None] * s)[-1])
    _, first, _, broken = law.points(case.tape_mm)
    to_yield = (6.0 * case.edge_t * first / (case.panel_stiffness * case.velocity_mm_s)) ** (1.0 / 3.0)
    return min(STEP_PART * 2.0 / fastest, broken / (STEPS_TO_BREAK * case.velocity_mm_s), to_yield / STEPS_TO_YIELD)


def _march(case: ImpactCase, law: ModeLaw, rated: bool, step: float
           ) -> tuple[np.ndarray, np.ndarray, np.ndarray, _Tape]:
    """속도 Verlet. 결과 (변위 (4, 점), 속도 (4, 점), 힘 (접촉·창판 휨·테이프·땅, 점), 테이프). 간격은 `step` 이하로 고르게
    나눈다."""
    count = math.ceil(case.end_time_s / step * (1.0 - 1e-12))
    if count > MAX_STEPS:
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, f"빠른 계산기의 계산 횟수가 {count:,}번으로 {MAX_STEPS:,}번을 넘습니다 — "
                                                       "종료 시간을 줄이거나 테이프의 강성 계수가 너무 크지 않은지 확인하세요")
    dt = case.end_time_s / count
    half = dt / 2.0
    m1, m2, m3, m4 = case.tip_t, case.center_t, case.edge_t, case.plate_t
    touch, bend, support, area = case.contact_stiffness, case.panel_stiffness, case.plate_stiffness, case.area_mm2
    bend_loss = 2.0 * case.damping * math.sqrt(bend * m2)
    support_loss = 2.0 * case.damping * math.sqrt(support * m4)
    tape = _Tape(law, case.tape_mm, rated)
    x1 = x2 = x3 = x4 = u2 = u3 = u4 = a1 = a2 = a3 = a4 = 0.0
    u1 = case.velocity_mm_s
    rows = [(x1, x2, x3, x4, u1, u2, u3, u4, 0.0, 0.0, 0.0, 0.0)]
    for i in range(1, count + 1):
        u1 += half * a1
        u2 += half * a2
        u3 += half * a3
        u4 += half * a4
        x1 += dt * u1
        x2 += dt * u2
        x3 += dt * u3
        x4 += dt * u4
        push = touch * (x1 - x2) if x1 > x2 else 0.0
        flex = bend * (x2 - x3) + bend_loss * (u2 - u3)
        pull = tape.stress(x3 - x4, i * dt, dt) * area
        ground = support * x4 + support_loss * u4
        a1, a2, a3, a4 = -push / m1, (push - flex) / m2, (flex - pull) / m3, (pull - ground) / m4
        u1 += half * a1
        u2 += half * a2
        u3 += half * a3
        u4 += half * a4
        rows.append((x1, x2, x3, x4, u1, u2, u3, u4, push, flex, pull, ground))
    out = np.array(rows).T
    return out[:4], out[4:8], out[8:], tape


def simulate(case: ImpactCase, law: ModeLaw, *, rated: bool) -> ImpactCurve:
    """팁이 창판에 닿은 때부터 `end_time_s`까지. `rated` = 속도 항을 켤 것인가."""
    _check(case)
    x, _, force, tape = _march(case, law, rated, _time_step(case, law))
    count = x.shape[1] - 1
    curves = (np.linspace(0.0, case.end_time_s, count + 1), force[3], force[2], x[0], x[2], x[2] - x[3])
    for values in curves:
        values.flags.writeable = False
    return ImpactCurve(*curves, tape.rate, tape.break_time, tape.ratio(), float(np.abs(force[1]).max()), count)


__all__ = ["DAMPING", "ImpactCase", "ImpactCurve", "simulate"]

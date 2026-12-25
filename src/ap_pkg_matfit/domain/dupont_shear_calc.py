"""듀폰 지그 고속 전단 시험의 빠른 계산기(계약 stage30-tape-shear §6.1).

팁 → 접촉 → 창판(강체: 아래로 이동 u, 앞으로 이동 w, 윗변이 앞으로 가는 회전 q) → 테이프 띠 → 지그(이동 g) → 땅. 아래(팁이 가는
쪽)가 +다. 모양과 이름은 두께 방향 계산기(`dupont_calc`)를 따른다.

- 테이프는 높이마다의 띠로 나눈다. 띠의 미끄러짐은 u − g − (치우침)·q로 모두 같고, 벌어짐은 w + (높이)·q다.
- 띠마다 두 방향의 응력을 함께 본다(`*MAT_240`): 제곱 응력으로 항복하고 1차 에너지 식으로 끊어진다. 섞인 비율과 속도는 항복할 때의
  값으로 굳히고, 되돌아올 때는 가장 멀리 간 점까지의 할선이다(가정). 눌리는 띠는 처음 강성 그대로다.
- 속도 = 부딪힌 때부터 항복까지의 평균 이동 속도 ÷ 두께(가정, 계약 stage28-tape-impact §8.3).
- 창판이 팁의 축 한가운데에 있다고 본다. 센서 힘 = 지그–땅 힘이고 중력, 스테이지와 시험기의 휨은 넣지 않는다.

시편·지그 형상과 솔버를 모르는 순수 계산이다(형상 → 입력은 `dupont_shear_case`).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np

from .cohesive import ModeLaw
from .dupont_calc import DAMPING, MAX_STEPS, STEP_PART, STEPS_TO_BREAK, STEPS_TO_YIELD, ImpactCurve
from .errors import ErrorCode, MatfitError

ROUGH_STEPS, ROUGH_TIMES = 2100, 5.0    # `rough_solver`: 스텝이 이 수보다 많으면 시간 간격을 이 배까지 늘린다(안정 한계의 절반까지)


@dataclass(frozen=True, slots=True)
class ShearCase:
    """질량 t, 강성 N/mm, 길이 mm. 두께 방향의 법칙은 재료 표의 값으로 고정한다(찾는 것은 `simulate`의 `law`)."""
    tip_t: float
    panel_t: float
    panel_inertia: float           # 창판 무게중심에서 a축 둘레 t·mm²
    jig_t: float                   # 지그의 유효 질량
    contact_stiffness: float       # 평평한 팁–창판 윗변
    dome_stiffness: float | None   # 끝이 둥근 팁의 한 점 접촉: 힘 = 이 값 × (파고든 깊이)^1.5, N/mm^1.5. None = 평평한 끝
    jig_stiffness: float
    strips: tuple[tuple[float, float], ...]  # 테이프 띠의 (창판 무게중심에서 잰 높이, 넓이)
    lever_mm: float                # 테이프 중간면에서 창판 두께의 가운데까지
    tape_mm: float                 # 테이프 두께
    mode1: ModeLaw                 # 두께 방향
    velocity_mm_s: float
    end_time_s: float
    damping: float = DAMPING       # 지그의 감쇠비

    @property
    def area_mm2(self) -> float:
        return sum(area for _, area in self.strips)

    @property
    def energy_mj(self) -> float:
        """충격 에너지 ½mv²."""
        return 0.5 * self.tip_t * self.velocity_mm_s ** 2


@dataclass(frozen=True, eq=False, slots=True)
class ShearCurve(ImpactCurve):
    """`ImpactCurve`와 같은 칸에서 `tape_force`·`opening`은 테이프의 전단 힘과 미끄러짐, `opening_ratio`는 가장 많이 미끄러진 띠의
    (이동 / 파단 이동), `bend_force_max`는 0(창판이 강체)이다."""
    peel_share: float              # 테이프를 벌리는 데 든 일 ÷ 미끄러뜨리는 데 든 일


class _Strips:
    """테이프 띠들의 이력. 띠마다 항복할 때 굳힌 (항복, 평탄 끝, 파단) 이동과 그 뒤로 가장 멀리 간 이동을 갖는다."""
    __slots__ = ("case", "law", "rated", "normal", "shear", "still", "last", "points", "rates", "widest", "opened", "peel",
                 "break_time")

    def __init__(self, case: ShearCase, law: ModeLaw, rated: bool) -> None:
        self.case, self.law, self.rated = case, law, rated
        self.normal, self.shear = case.mode1.modulus / case.tape_mm, law.modulus / case.tape_mm      # 처음 강성 N/mm³
        self.still = None if rated else (case.mode1.strength, law.strength)
        n = len(case.strips)
        self.last = [0.0] * n                                 # 앞 스텝의 이동(항복 전에만)
        self.points: list[tuple[float, float, float] | None] = [None] * n
        self.rates = [0.0] * n
        self.widest = [0.0] * n
        self.opened = [(0.0, 0.0)] * n                        # 앞 스텝의 (벌어짐, 벌리는 힘). 눌려 있으면 0
        self.peel = 0.0                                       # 벌리는 데 든 일
        self.break_time: float | None = None

    def pull(self, w: float, q: float, slip: float, time: float, dt: float) -> tuple[float, float, float]:
        """(전단 힘, 벌리는 힘, 벌리는 힘의 모멘트)."""
        shear_sum = normal_sum = moment = 0.0
        if self.break_time is not None:                       # 다 떨어진 뒤: 창판이 테이프 두께만큼 다가와 판에 닿을 때만 눌린다
            for y, area in self.case.strips:
                gap = w + q * y + self.case.tape_mm
                if gap < 0.0:
                    force = self.normal * gap * area
                    normal_sum += force
                    moment += force * y
            return 0.0, normal_sum, moment
        kn, slide, slid, broken = self.normal, self.shear * slip, abs(slip), 0
        all_points, widest, opened = self.points, self.widest, self.opened
        for i, (y, area) in enumerate(self.case.strips):
            gap = w + q * y
            moved = math.hypot(gap, slip) if gap > 0.0 else slid
            points = all_points[i] or self._yielded(i, gap, slip, moved, time, dt)
            left = 1.0
            if points:
                first, flat, end = points
                far = widest[i]
                if moved > far:
                    far = widest[i] = moved
                if far >= end:
                    broken += 1
                    force = min(gap + self.case.tape_mm, 0.0) * kn * area
                    normal_sum += force
                    moment += force * y
                    continue
                if far > flat:
                    left = first * (end - far) / (far * (end - flat))
                elif far > first:
                    left = first / far
            force = kn * gap * area
            before, held = opened[i]
            if gap > 0.0:
                force *= left
                self.peel += 0.5 * (force + held) * (gap - before)
                opened[i] = gap, force
            elif before:
                self.peel -= 0.5 * held * before
                opened[i] = 0.0, 0.0
            shear_sum += left * area
            normal_sum += force
            moment += force * y
        shear_sum *= slide
        if broken == len(self.points):
            self.break_time = time
        return shear_sum, normal_sum, moment

    def _yielded(self, i: int, gap: float, slip: float, moved: float, time: float, dt: float
                 ) -> tuple[float, float, float] | None:
        """이 띠가 이번 스텝에 항복했으면 굳힌 세 이동. 항복한 시각은 스텝 사이를 직선으로 이어 구한다."""
        before, self.last[i] = self.last[i], moved
        if moved <= 0.0:
            return None
        thickness, mode1 = self.case.tape_mm, self.case.mode1
        c, s = max(gap, 0.0) / moved, abs(slip) / moved
        if self.still is None:
            rate = moved / time / thickness
            top1, top2 = mode1.strength_at(rate), self.law.strength_at(rate)
        else:
            top1, top2 = self.still
        first = 1.0 / math.hypot(c * self.normal / top1, s * self.shear / top2)
        if moved < first:
            return None
        passed = dt * min((moved - first) / (moved - before), 1.0) if moved > before else 0.0
        rate = first / (time - passed) / thickness
        used = rate if self.rated else None
        for what, law in (("두께 방향", mode1), ("전단 방향", self.law)):
            why = law.issue(thickness, used)
            if why:
                raise MatfitError(ErrorCode.NUMERICAL_FAILURE,
                                  f"변형률 속도 {rate:.3g} /s에서 테이프의 {what} 법칙이 성립하지 않습니다: {why}")
        self.rates[i], self.widest[i] = rate, moved
        self.points[i] = _mixed(mode1, self.law, c, s, thickness, used)
        return self.points[i]

    def rate(self) -> float | None:
        """항복한 띠들의 속도를 넓이로 고르게 한 값(로그 평균)."""
        known = [(math.log(r), area) for r, (_, area) in zip(self.rates, self.case.strips) if r > 0.0]
        return math.exp(sum(r * a for r, a in known) / sum(a for _, a in known)) if known else None

    def ratio(self) -> float:
        end = self.law.points(self.case.tape_mm)[3]
        return min(max(far / (p[2] if p else end) for far, p in zip(self.widest, self.points)), 1.0)


def _mixed(mode1: ModeLaw, mode2: ModeLaw, c: float, s: float, thickness: float, rate: float | None
           ) -> tuple[float, float, float]:
    """벌어짐 몫 c, 미끄러짐 몫 s(c² + s² = 1)로 움직일 때의 (항복, 평탄 끝, 파단) 이동. 한 방향만이면 `ModeLaw.points`와 같다."""
    (_, first1, flat1, _), (_, first2, flat2, _) = mode1.points(thickness, rate), mode2.points(thickness, rate)
    first, flat = 1.0 / math.hypot(c / first1, s / first2), 1.0 / math.hypot(c / flat1, s / flat2)
    spent = (mode1.modulus * c * c / mode1.energy_at(rate) + mode2.modulus * s * s / mode2.energy_at(rate)) / thickness
    return first, flat, max(2.0 / (first * spent) - (flat - first), flat * (1.0 + 1e-9))


def contact_force(depth: float, stiffness: float, dome: float | None) -> float:
    """팁이 창판 쪽으로 `depth`만큼 더 갔을 때 누르는 힘. 끝이 둥글면 평평한 팁의 강성에 한 점 접촉(힘 ∝ 깊이^1.5)이 직렬로 붙는다."""
    if depth <= 0.0:
        return 0.0
    if dome is None:
        return stiffness * depth
    soft = dome / stiffness                                   # √(한 점의 깊이) = y: y² + soft·y³ = depth
    y = move = min(math.sqrt(depth), (depth / soft) ** (1.0 / 3.0))     # 답보다 작지 않은 값에서 시작해 뉴턴법으로 줄인다
    while move > 1e-10 * y:
        move = (y * y * (1.0 + soft * y) - depth) / (y * (2.0 + 3.0 * soft * y))
        y -= move
    return dome * y ** 3


def _check(case: ShearCase) -> None:
    for what, value in (("팁 질량", case.tip_t), ("창판 질량", case.panel_t), ("창판 관성", case.panel_inertia),
                        ("지그 질량", case.jig_t), ("접촉 강성", case.contact_stiffness),
                        ("둥근 끝의 강성", 1.0 if case.dome_stiffness is None else case.dome_stiffness),
                        ("지그 강성", case.jig_stiffness),
                        ("테이프 넓이", min((area for _, area in case.strips), default=0.0)),
                        ("테이프 두께", case.tape_mm), ("속도", case.velocity_mm_s), ("종료 시간", case.end_time_s)):
        if not (math.isfinite(value) and value > 0):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{what} 값은 0보다 커야 합니다(넣은 값 {value:g})")
    if not 0 <= case.damping < 1:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"감쇠비는 0 이상 1 미만이어야 합니다(넣은 값 {case.damping:g})")


def _time_step(case: ShearCase, law: ModeLaw) -> float:
    """`dupont_calc._time_step`과 같은 세 한도. 항복까지의 시간은 접촉이 팁 속도로 눌리며 창판을 미는 식으로 어림한다."""
    kn, ks = case.mode1.modulus / case.tape_mm, law.modulus / case.tape_mm
    # 질점 순서: 팁, u, w, q, g. 스프링마다 (늘어나는 양의 계수, 강성)
    rows = [((1.0, -1.0, 0.0, 0.0, 0.0), case.contact_stiffness), ((0.0, 0.0, 0.0, 0.0, 1.0), case.jig_stiffness),
            ((0.0, 1.0, 0.0, -case.lever_mm, -1.0), ks * case.area_mm2),
            *(((0.0, 0.0, 1.0, y, 0.0), kn * area) for y, area in case.strips)]
    arms = np.array([arm for arm, _ in rows]) / np.sqrt(_masses(case))
    fastest = math.sqrt(np.linalg.eigvalsh((arms.T * [k for _, k in rows]) @ arms)[-1])
    _, first, _, broken = law.points(case.tape_mm)
    to_yield = (6.0 * case.panel_t * first / (case.contact_stiffness * case.velocity_mm_s)) ** (1.0 / 3.0)
    return min(STEP_PART * 2.0 / fastest, broken / (STEPS_TO_BREAK * case.velocity_mm_s), to_yield / STEPS_TO_YIELD)


def _masses(case: ShearCase) -> list[float]:
    return [case.tip_t, case.panel_t, case.panel_t, case.panel_inertia, case.jig_t]


def _march(case: ShearCase, law: ModeLaw, rated: bool, step: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, _Strips]:
    """속도 Verlet. 결과 (변위 (팁·u·w·q·g, 점), 속도 (같은 순서, 점), 힘 (접촉·전단·땅, 점), 테이프)."""
    count = math.ceil(case.end_time_s / step * (1.0 - 1e-12))
    if count > MAX_STEPS:
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, f"빠른 계산기의 계산 횟수가 {count:,}번으로 {MAX_STEPS:,}번을 넘습니다 — "
                                                       "종료 시간을 줄이거나 테이프의 강성 계수가 너무 크지 않은지 확인하세요")
    dt = case.end_time_s / count
    half = dt / 2.0
    m_tip, m_panel, _, inertia, m_jig = _masses(case)
    touch, dome, support, lever = case.contact_stiffness, case.dome_stiffness, case.jig_stiffness, case.lever_mm
    loss = 2.0 * case.damping * math.sqrt(support * m_jig)
    tape = _Strips(case, law, rated)
    x = u = w = q = g = vu = vw = vq = vg = ax = au = aw = aq = ag = 0.0
    vx = case.velocity_mm_s
    rows = [(x, u, w, q, g, vx, vu, vw, vq, vg, 0.0, 0.0, 0.0)]
    for i in range(1, count + 1):
        vx += half * ax
        vu += half * au
        vw += half * aw
        vq += half * aq
        vg += half * ag
        x += dt * vx
        u += dt * vu
        w += dt * vw
        q += dt * vq
        g += dt * vg
        push = contact_force(x - u, touch, dome)
        drag, open_, moment = tape.pull(w, q, u - g - lever * q, i * dt, dt)
        ground = support * g + loss * vg
        ax, au, aw = -push / m_tip, (push - drag) / m_panel, -open_ / m_panel
        aq, ag = (drag * lever - moment) / inertia, (drag - ground) / m_jig
        vx += half * ax
        vu += half * au
        vw += half * aw
        vq += half * aq
        vg += half * ag
        rows.append((x, u, w, q, g, vx, vu, vw, vq, vg, push, drag, ground))
    out = np.array(rows).T
    return out[:5], out[5:10], out[10:], tape


def simulate(case: ShearCase, law: ModeLaw, *, rated: bool) -> ShearCurve:
    """팁이 창판 윗변에 닿은 때부터 `end_time_s`까지. `law` = 전단 방향의 법칙, `rated` = 속도 항을 켤 것인가(두 방향 모두)."""
    _check(case)
    return _solve(case, law, rated, _time_step(case, law))


def _solve(case: ShearCase, law: ModeLaw, rated: bool, step: float) -> ShearCurve:
    x, _, force, tape = _march(case, law, rated, step)
    count, slip = x.shape[1] - 1, x[1] - x[4] - case.lever_mm * x[3]
    curves = (np.linspace(0.0, case.end_time_s, count + 1), force[2], force[1], x[0], x[1], slip)
    for values in curves:
        values.flags.writeable = False
    slid = float(((force[1, 1:] + force[1, :-1]) / 2.0 * np.diff(slip)).sum())
    return ShearCurve(*curves, tape.rate(), tape.break_time, tape.ratio(), 0.0, count,
                      tape.peel / slid if slid > 0.0 else 0.0)


def rough_solver(case: ShearCase, law: ModeLaw) -> Callable[..., ShearCurve] | None:
    """스텝이 많은 케이스(연한 테이프의 긴 기록)를 어림해 빨리 푸는 `simulate`. 추정이 답을 찾아가는 동안만 쓴다. 이 법칙에서 스텝이
    `ROUGH_STEPS`까지이거나 셀 수 없으면 None. 시간 간격을 늘리고 옆 띠를 하나로 묶는다: 거른 곡선의 차이는 보통 최대 하중의 1 % 안이지만
    팁이 여러 번 튀는 케이스는 몇 %까지 커, 마지막 답은 `simulate`로 맞춰야 한다."""
    _check(case)
    try:
        step = _time_step(case, law)
    except MatfitError:
        return None
    times = min(case.end_time_s / step / ROUGH_STEPS, ROUGH_TIMES)
    if times <= 1.0:
        return None
    first, *sides, last = case.strips
    area = sum(a for _, a in sides)
    merged = replace(case, strips=(first, (sum(y * a for y, a in sides) / area, area), last))
    return lambda _case, moved, *, rated: _solve(merged, moved, rated, step * times)


__all__ = ["ShearCase", "ShearCurve", "contact_force", "rough_solver", "simulate"]

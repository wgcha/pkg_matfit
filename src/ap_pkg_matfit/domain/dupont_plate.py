"""듀폰 지그 판과 받침의 강성·유효 질량: 닫힌 식(계약 stage28-tape-impact §8.2).

받침 안쪽 모서리 사이를 넓은 보로 보고 a 방향 `CELLS`칸에서 더한다. 하중(합 1)은 테이프 자리에 걸리고, 판의 휨·전단에 뿌리
(판이 받침 모서리에서 도는 것)와 받침 기둥의 휨·압축을 더한 유연도를 가장 작게 하는 끝 모멘트와 반력을 찾는다.

3차원 유한요소와 견준 강성은 0.71 ~ 1.23배다(폭 5 mm처럼 좁은 받침에서는 더 벗어난다). 스테이지와 시험기의 휨은 넣지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .dupont_spec import DupontSpec
from .errors import ErrorCode, MatfitError
from .opening import Opening
from .tape_frame import TapeFrame

CELLS = 400
ROOT = 5.3                         # 뿌리 회전 계수: 폭 1 mm에 모멘트 M이면 ROOT·(1 − ν²)·M/(E·t²)만큼 돈다
SHEAR = 5.0 / 6.0                  # 직사각 단면의 전단 계수


@dataclass(frozen=True, slots=True)
class PlateSpring:
    stiffness: float               # 테이프 자리에 고르게 건 하중 ÷ 그 자리의 평균 처짐 N/mm
    mass_t: float                  # 그 처짐과 함께 움직이는 판의 질량


@dataclass(frozen=True, eq=False, slots=True)
class _Bent:
    """하중의 합이 1일 때."""
    compliance: float              # 하중 자리의 평균 처짐
    load: np.ndarray               # 칸마다의 하중 몫
    deflection: np.ndarray         # 칸마다의 처짐(아래 +)
    mass: np.ndarray               # 칸마다의 판 질량


def _chord(o: Opening, away: np.ndarray) -> np.ndarray:
    """구멍 중심에서 a 방향으로 `away`만큼 떨어진 자리의 구멍 폭(b 방향)."""
    if o.shape == "circle":
        return 2.0 * np.sqrt(np.maximum((o.diameter_mm / 2.0) ** 2 - away ** 2, 0.0))
    return np.where(np.abs(away) < o.size_a_mm / 2.0, o.size_b_mm, 0.0)


def _bend(frame: TapeFrame, spec: DupontSpec) -> _Bent:
    plate, sup = spec.jig_plate, spec.supports
    e, nu, t = plate.material.e_mpa, plate.material.nu, plate.thickness_mm
    span = sup.span_mm - sup.width_mm                          # 받침 안쪽 모서리 사이. s = 왼쪽 모서리에서의 거리
    dx = span / CELLS
    s = (np.arange(CELLS) + 0.5) * dx
    middle = span / 2.0 + plate.offset_a_mm                    # 지그 판 중심의 s
    centre = middle + spec.specimen_offset_a_mm                # 시편 중심의 s
    half, wide = frame.tape_a_mm / 2.0, frame.tape_width_mm
    if centre - half < -1e-9 or centre + half > span + 1e-9:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"테이프(바깥 {frame.tape_a_mm:g} mm)가 받침 사이({span:g} mm)를 벗어납니다. "
                                                   "받침 간격을 늘리거나 시편의 위치를 가운데로 옮기세요")

    # 폭: 테이프 b 범위를 세로 띠에서 받침 모서리까지의 거리만큼 넓힌 것(45° 퍼짐), 판의 b 범위 안
    reach = np.where(s < centre, centre - half + wide / 2.0, span - (centre + half - wide / 2.0))
    side = frame.tape_b_mm / 2.0 + reach
    limit, off = plate.size_b_mm / 2.0, spec.specimen_offset_b_mm
    effective = np.minimum(off + side, limit) - np.maximum(off - side, -limit)
    width = effective - _chord(plate.opening, s - middle - plate.opening.offset_a_mm)
    if width.min() <= 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, "지그 판의 구멍이 판의 폭보다 넓어 하중을 전할 곳이 없습니다. 구멍을 줄이거나 판을 키우세요")
    bending = e / (1.0 - nu ** 2) * width * t ** 3 / 12.0
    shearing = SHEAR * e / (2.0 * (1.0 + nu)) * width * t

    # 하중: 세로 띠 둘(길이 tape_b)과 그 사이의 가로 띠 둘(합쳐 길이 2·폭)
    def covered(lo: float, hi: float) -> np.ndarray:
        return np.clip((np.minimum(s + dx / 2.0, hi) - np.maximum(s - dx / 2.0, lo)) / dx, 0.0, 1.0)

    left, right = centre - half, centre + half
    load = (frame.tape_b_mm * (covered(left, left + wide) + covered(right - wide, right))
            + 2.0 * wide * covered(left + wide, right - wide))
    load /= load.sum()
    carried = np.cumsum(load) - load / 2.0                     # 왼쪽 모서리에서 칸 가운데까지의 하중
    moment = (np.cumsum(carried) - carried / 2.0) * dx         # 그 하중의 모멘트
    whole = carried.sum() * dx

    # 양 끝의 유연도(뿌리 회전, 받침 회전, 받침 압축)
    h, w, sup_e, sup_nu = sup.thickness_mm, sup.width_mm, sup.material.e_mpa, sup.material.nu
    phi = 2.0 * (1.0 + sup_nu) / SHEAR * (w / h) ** 2
    ends = []
    for b in (effective[0], effective[-1]):
        depth = min(sup.length_mm, b)
        ends.append((ROOT * (1.0 - nu ** 2) / (e * t ** 2 * b),
                     h * (1.0 + phi) / ((4.0 + phi) * sup_e * depth * w ** 3 / 12.0), h / (sup_e * depth * w)))
    (root0, tilt0, press0), (root1, tilt1, press1) = ends

    # 힘마다 (왼쪽 뿌리 모멘트 M0의 계수, 왼쪽 반력 R0의 계수, 상수, 유연도). 오른쪽은 평형에서 M0 − R0·L + ∫∫q, 1 − R0
    g, one, none = w / 2.0, np.ones(CELLS), np.zeros(CELLS)
    of_m = np.concatenate((-one, none, [1.0, 1.0, 0.0, 1.0, 1.0, 0.0]))
    of_r = np.concatenate((s, one, [0.0, g, 1.0, -span, -span - g, -1.0]))
    fixed = np.concatenate((-moment, -carried, [0.0, 0.0, 0.0, whole, whole + g, 1.0]))
    soft = np.concatenate((dx / bending, dx / shearing, [root0, tilt0, press0, root1, tilt1, press1]))
    if spec.contacts.board == "tied":
        rows = np.stack((of_m, of_r))
        m0, r0 = np.linalg.solve((rows * soft) @ rows.T, -(rows * soft) @ fixed)
    else:                                                      # 얹기: 받침 모서리에서 자유롭게 돈다
        m0, r0 = 0.0, whole / span
    compliance = float((soft * (of_m * m0 + of_r * r0 + fixed) ** 2).sum())

    # 처짐: 두 끝(받침이 돌고 눌린 만큼) 사이에서 기울기를 더한다
    turned = (-m0 + r0 * s - moment) / bending * dx
    slope = (r0 - carried) / shearing - (np.cumsum(turned) - turned / 2.0)
    start = tilt0 * (m0 + g * r0) * g + press0 * r0
    end = tilt1 * (m0 - r0 * span + whole + g * (1.0 - r0)) * g + press1 * (1.0 - r0)
    slope += (end - start) / span - slope.mean()
    deflection = start + (np.cumsum(slope) - slope / 2.0) * dx
    return _Bent(compliance, load, deflection, plate.material.rho * t * width * dx)


def plate_spring(frame: TapeFrame, spec: DupontSpec) -> PlateSpring:
    """테이프 자리에서 본 지그 판 + 받침의 스프링. 형상 검사(`dupont_geometry.check`)를 통과한 값을 받는다."""
    bent = _bend(frame, spec)
    return PlateSpring(1.0 / bent.compliance, float((bent.mass * bent.deflection ** 2).sum() / bent.compliance ** 2))


__all__ = ["PlateSpring", "plate_spring"]

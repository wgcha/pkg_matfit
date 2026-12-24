"""테이프 고속 시험의 시간 간격 어림과 실행 직전 하중 경고(계약 stage28-tape-impact §5·§6). 순수 계산.

시간 간격의 식은 테이프 정적(`tape_plan`)과 같다. 창판의 이동과 휘는 힘, 테이프 속도는 계산기가 낸 값을 인자로 받는다(계산기를
부르지 않는다).
"""
from __future__ import annotations

import math

import numpy as np

from .cohesive import CohesiveLaw
from .dupont_calc import ENERGY_MARGIN
from .dupont_geometry import fall_room
from .dupont_spec import STEEL, DupontAssembly
from .errors import ErrorCode, Issue
from .mesh import _EDGES, MeshResult, _index_elements
from .tape_plan import (
    MASS_LIMIT,
    TSSFAC,
    ArmElastic,
    StepEstimate,
    _check_arm,
    _element_volumes,
    _mass_added,
    _round,
    _wave_speed,
)
from .tests import IMPACTOR_PRESETS

BEND_MARGIN = 1.7                  # 때리는 순간의 창판 응력 / 휘는 힘을 천천히 건 식의 응력(판 전체를 푼 60조건의 90 %가 이 안)


def _warn(path: str, msg: str) -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg, "warning")


# ---------------------------------------------------------------- 시간 간격

def _metals(asm: DupontAssembly, panel: ArmElastic) -> dict[str, tuple[float, float, float]]:
    """금속 파트의 (밀도, 탄성계수, 푸아송비). 강체 팁은 시간 간격을 정하지 않아 뺀다. 탄성 팁의 밀도는 케이스의 질량으로
    정해지므로 강철 값으로 어림한다."""
    support, plate, tip = asm.spec.supports.material, asm.spec.jig_plate.material, asm.spec.tip.material
    out = {"panel": (panel.rho, panel.e_mpa, panel.nu), "jig_plate": (plate.rho, plate.e_mpa, plate.nu)}
    out["support_left"] = out["support_right"] = support.rho, support.e_mpa, support.nu
    if tip.material != "rigid":
        e, nu = IMPACTOR_PRESETS.get(tip.material, (tip.e_mpa, tip.nu))
        nu = nu if tip.nu is None else tip.nu
        out["tip"] = (STEEL.rho, float(tip.e_mpa or e), float(nu))  # type: ignore[arg-type]
    return out


def estimate_steps(asm: DupontAssembly, mesh: MeshResult, panel: ArmElastic, law: CohesiveLaw, end_time_s: float,
                   dt2ms_s: float | None = None) -> StepEstimate:
    """시간 간격 = 0.9·min(금속 최소 변/압축파 속도, 테이프 두께·√(ρ/max(E, G))). DT2MS가 음수면 0.9·|DT2MS|보다 작아지지 않고
    양수면 0.9·DT2MS다. `mass_added`는 DT2MS로 질량이 가장 많이 늘어나는 파트의 비율이다(얇은 테이프가 묻히지 않게)."""
    _check_arm(panel)
    xyz = mesh.nodes[_index_elements(mesh.nodes, mesh.elements, mesh.node_ids)]
    edge = np.linalg.norm(xyz[:, _EDGES[:, 0]] - xyz[:, _EDGES[:, 1]], axis=2).min(axis=1)
    volume, metals = _element_volumes(mesh), _metals(asm, panel)
    steps: dict[str, tuple[np.ndarray, np.ndarray]] = {}            # 파트 → 요소마다 (한계 시간 간격 s, 질량 t)
    for p in mesh.parts:
        at = mesh.element_part_ids == p.part_id
        if p.name == "tape":
            dt = float(asm.frame.tape_thickness_mm) * math.sqrt(law.rho / max(law.mode1.modulus, law.mode2.modulus))
            steps[p.name] = np.full(int(at.sum()), dt), law.rho * volume[at]
        elif p.name in metals:
            rho, e, nu = metals[p.name]
            steps[p.name] = edge[at] / _wave_speed(rho, e, nu), rho * volume[at]
    limits = {name: float(dt.min()) for name, (dt, _mass) in steps.items()}
    part = min(limits, key=limits.__getitem__)
    limit = limits[part]
    if dt2ms_s:
        limit = dt2ms_s if dt2ms_s > 0 else max(limit, -dt2ms_s)
    step = TSSFAC * limit
    added = max(_mass_added(dt, mass, dt2ms_s) for dt, mass in steps.values()) if dt2ms_s else 0.0
    return StepEstimate(step, math.ceil(end_time_s / step), part, None, added)


def step_issues(est: StepEstimate, dt2ms_s: float | None) -> tuple[Issue, ...]:
    """DT2MS로 어느 파트의 질량이 `MASS_LIMIT` 넘게 늘면 경고."""
    if not dt2ms_s or est.mass_added <= MASS_LIMIT:
        return ()
    return (_warn("load.dt2ms", f"DT2MS {dt2ms_s:g} s면 질량이 {est.mass_added:.1%} 늘어나는 부품이 있어 관성이 커집니다"
                                f"({MASS_LIMIT:.0%} 초과) — DT2MS의 크기를 줄이세요"),)


# ---------------------------------------------------------------- 하중

def _panel_stress(asm: DupontAssembly, panel: ArmElastic, force_n: float) -> float:
    """창판 가운데의 어림 굽힘 응력 MPa: 네 변을 받친 정사각 판(변 = 마주 보는 테이프 띠의 중심 간격, 직사각이면 짧은 변)의
    가운데에 팁 반지름만큼의 원으로 휘는 힘 `force_n`이 걸린다고 본 교과서 식 × `BEND_MARGIN`."""
    f, t, r = asm.frame, float(asm.frame.panel_thickness_mm), float(asm.tip.diameter) / 2.0
    side = min(float(f.tape_a_mm), float(f.tape_b_mm)) - float(f.tape_width_mm)
    slow = 3.0 * force_n / (2.0 * math.pi * t * t) * ((1.0 + panel.nu) * math.log(2.0 * side / (math.pi * r)) + 0.435)
    return BEND_MARGIN * slow


def _tape_elements(asm: DupontAssembly, panel: ArmElastic, strength: float, energy: float) -> int:
    """테이프 폭 방향에 필요한 요소 수: 요소 하나가 파괴 진행대 어림 (E·G/T²)^¼·h^¾(두 판 가운데 짧은 쪽)의 1/4 이하."""
    plate = asm.spec.jig_plate
    sides = ((panel.e_mpa, float(asm.frame.panel_thickness_mm)), (plate.material.e_mpa, float(plate.thickness_mm)))
    zone = min((e * energy / strength ** 2) ** 0.25 * h ** 0.75 for e, h in sides)
    return math.ceil(4.0 * asm.frame.tape_width_mm / zone - 1e-9)


def load_issues(asm: DupontAssembly, panel: ArmElastic, law: CohesiveLaw, *, velocity: float, mass_t: float,
                end_time_s: float, rated: bool, tape_rate: float | None, panel_travel_mm: float, panel_force_n: float
                ) -> tuple[Issue, ...]:
    """하중과 재료가 정해져야 볼 수 있는 경고. `velocity` mm/s, `rated` = 속도 항을 켜는 단계(테이프의 강도와 파괴 에너지 = 그
    속도의 값). 계산기가 끝 시간까지 낸 `tape_rate` = 테이프의 변형률 속도(항복하지 않았으면 None), `panel_travel_mm` = 창판의
    이동, `panel_force_n` = 창판을 휘게 하는 힘의 최대."""
    out = []
    room = fall_room(asm.frame, asm.spec)
    if panel_travel_mm >= room:
        # 창판은 떨어진 뒤 일정한 속도로 움직이므로 비례로 줄인 시간은 닿는 시각보다 늘 이르다
        until = _round(end_time_s * room / panel_travel_mm, math.floor)
        out.append(_warn("load.end_time", f"끝 시간 {end_time_s:g} s 전에 창판이 스테이지까지 떨어집니다(어림 {panel_travel_mm:.3g} mm, "
                                          f"여유 {room:.3g} mm) — 끝 시간을 {until:g} s 이하로 줄이세요"))
    mode = law.mode1
    fast = rated and mode.energy_inf is not None
    speed = tape_rate if rated else None
    toughness = mode.energy_at(speed)
    if fast and speed is None:                                  # 속도를 모르면 고속 값과 정적 값 가운데 큰 쪽
        toughness = max(mode.energy, mode.energy_inf)  # type: ignore[type-var]
    need = toughness * asm.frame.area_mm2
    energy = 0.5 * mass_t * velocity ** 2                       # t·mm²/s² = mJ
    if energy < ENERGY_MARGIN * need:
        mass = _round(2.0 * ENERGY_MARGIN * need / velocity ** 2, math.ceil)
        out.append(_warn("load.mass", f"충격 에너지({energy:.4g} mJ)가 테이프를 다 떼는 데 드는 에너지({need:.4g} mJ)의 "
                                      f"{ENERGY_MARGIN:g}배보다 작아 떨어지지 않을 수 있습니다 — 다 떼려면 이 속도에서 질량을 {mass:g} t"
                                      f"({mass * 1e6:g} g) 이상으로 하세요. 떨어지지 않은 시험도 쓸 수 있지만 "
                                      f"{'고속 ' if fast else ''}파괴에너지는 정하기 어렵습니다"))
    count = asm.spec.mesh.tape_width_elements
    wanted = _tape_elements(asm, panel, mode.strength_at(speed), toughness)
    if count < wanted:
        out.append(_warn("spec.mesh.tape_width_elements", f"테이프 폭 방향 요소 {count}개는 이 테이프가 떨어지는 구간을 나누기에 "
                                                          f"모자랍니다 — {wanted}개 이상으로 늘리세요"))
    if panel.yield_mpa is not None:
        stress = _panel_stress(asm, panel, panel_force_n)
        if stress >= panel.yield_mpa:
            out.append(_warn("frame.panel_thickness_mm",
                             f"창판의 어림 응력 {stress:.0f} MPa가 항복 응력 {panel.yield_mpa:g} MPa 이상이라 창판이 항복할 수 "
                             "있습니다(창판은 탄성으로 계산합니다) — 창판을 두껍게 하거나 속도를 낮추세요"))
    return tuple(out)


__all__ = ["estimate_steps", "load_issues", "step_issues"]

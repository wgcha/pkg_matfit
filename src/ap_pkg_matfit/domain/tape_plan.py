"""DCB·ENF 해석의 하중 시간, 시간 간격 추정, 덱 점검(계약 stage27-tape-static §4). 순수 계산.

하중은 팔의 1차 굽힘 주기 T1의 30배(DCB)·15배(ENF) 동안 준다. 앞 10 %는 cos 램프로 속도를 올리고 그 뒤는 일정하다.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .cohesive import CohesiveLaw, ModeLaw
from .errors import ErrorCode, Issue, MatfitError
from .labels import MESH_CHECK_KO, label
from .mesh import MeshResult, _index_elements
from .tape_beam import BeamCase, beam_curve, support_length
from .tape_static import ARM_ELEMENTS_RANGE, TapeAssembly
from .tests import IMPACTOR_PRESETS

LOAD_PERIODS = {"dcb": 30.0, "enf": 15.0}      # 하중 시간 / 팔의 1차 주기
RAMP = 0.1                                     # 속도를 올리는 구간 / 하중 시간
RAMP_POINTS = 11
TSSFAC = 0.9                                   # 덱의 시간 간격 배율(*CONTROL_TIMESTEP)
MAX_STEPS = 2_000_000                          # 넘으면 줄이는 방법을 알린다
MASS_LIMIT = 0.05                              # 늘어나는 질량 / 변형되는 파트의 질량
OPENING_LIMIT = 0.4                            # DCB 끝 벌어짐 / a: 넘으면 보 이론이 부정확
PLASTIC_ARM_ELEMENTS = 4                       # 팔이 항복하면 권하는 두께 방향 요소 수
JIG_DENSITY = {"steel": 7.85e-9, "aluminum": 2.7e-9}      # t/mm³(deck.JIG_DENSITY와 같음을 시험으로 고정)
FILM = (2.2e-9, 500.0, 0.4)                    # ENF 균열부 삽입 필름의 ρ t/mm³, E MPa, ν(PTFE 필름 대표값)

_CANTILEVER = 1.8751040687 ** 2                # 외팔보 1차 진동수 계수 (βL)²


@dataclass(frozen=True, slots=True)
class ArmElastic:
    e_mpa: float
    nu: float
    rho: float                                 # t/mm³
    yield_mpa: float | None = None             # 모르면 None


@dataclass(frozen=True, slots=True)
class TapeLoad:
    """끝 변위 = DCB는 벌어짐 전체, ENF는 누름 변위. 속도는 `ramp`·시간 동안 0에서 올라가 `velocity_mm_s`로 일정하다."""
    end_mm: float
    time_s: float
    velocity_mm_s: float
    period_s: float                            # 팔의 1차 굽힘 주기 T1
    ramp: float = RAMP

    def time_at(self, fraction: float) -> float:
        """끝 변위의 `fraction`(0 ~ 1)에 닿는 시각."""
        rise = self.ramp * self.time_s
        target = fraction * self.end_mm / self.velocity_mm_s                # 일정 속도로 환산한 시간
        if target >= rise / 2.0:
            return target + rise / 2.0
        lo, hi = 0.0, rise
        for _ in range(60):
            mid = (lo + hi) / 2.0
            done = (mid - rise / math.pi * math.sin(math.pi * mid / rise)) / 2.0
            lo, hi = (mid, hi) if done < target else (lo, mid)
        return hi


@dataclass(frozen=True, slots=True)
class StepEstimate:
    dt_s: float                                # 실제 시간 간격(TSSFAC, DT2MS 반영)
    steps: int
    part: str                                  # 시간 간격을 정하는 파트
    dt2ms_hint: float | None                   # 스텝이 너무 많을 때 권하는 DT2MS(음수). 질량이 `MASS_LIMIT` 넘게 늘면 권하지 않는다
    mass_added: float                          # 넣은 DT2MS로 늘어나는 질량 비율. 넣지 않았으면 권장값의 비율(없으면 0)


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


def _check_arm(arm: ArmElastic) -> None:
    for what, v in (("탄성계수", arm.e_mpa), ("밀도", arm.rho)):
        if not (math.isfinite(v) and v > 0):
            raise _invalid(f"판 재료의 {what} 값은 0보다 커야 합니다(넣은 값 {v:g})")
    if not 0 <= arm.nu < 0.5:
        raise _invalid(f"판 재료의 푸아송비는 0 이상 0.5 미만이어야 합니다(넣은 값 {arm.nu:g})")


# ---------------------------------------------------------------- 하중 시간

def arm_period(asm: TapeAssembly, arm: ArmElastic) -> float:
    """팔 하나의 1차 굽힘 주기 s: DCB는 길이 a의 외팔보, ENF는 스팬의 단순 지지 보."""
    _check_arm(arm)
    if asm.coupon.kind == "dcb":
        factor, length = _CANTILEVER, asm.free_arm_mm
    else:
        factor, length = math.pi ** 2, float(asm.jig.enf.span_mm)
    return 2.0 * math.pi * length ** 2 / (factor * asm.coupon.arm_thickness_mm * math.sqrt(arm.e_mpa / (12.0 * arm.rho)))


def plan_load(asm: TapeAssembly, arm: ArmElastic, end_mm: float, time_s: float | None = None) -> TapeLoad:
    """끝 변위까지의 하중 계획. `time_s`를 주지 않으면 T1의 30배(DCB)·15배(ENF). 끝 변위·시간의 잘못은 `deck_issues`가 알린다."""
    period = arm_period(asm, arm)
    time = LOAD_PERIODS[asm.coupon.kind] * period if time_s is None else float(time_s)
    velocity = float(end_mm) / ((1.0 - RAMP / 2.0) * time) if time else math.inf
    return TapeLoad(float(end_mm), time, velocity, period)


def velocity_curve(load: TapeLoad) -> tuple[tuple[float, float], ...]:
    """(시각, 속도 비율) 꺾은선: cos 램프 11점 뒤 끝까지 1. 적분 × `velocity_mm_s` = 끝 변위."""
    rise = load.ramp * load.time_s
    ramp = [(rise * i / (RAMP_POINTS - 1), (1.0 - math.cos(math.pi * i / (RAMP_POINTS - 1))) / 2.0)
            for i in range(RAMP_POINTS)]
    return (*ramp, (load.time_s, 1.0))


def jig_material(asm: TapeAssembly) -> str:
    return asm.jig.dcb.material if asm.coupon.kind == "dcb" else asm.jig.enf.material


def _element_volumes(mesh: MeshResult) -> np.ndarray:
    """요소 부피 mm³ = 요소 가운데의 세 변 벡터(마주 보는 면의 가운데를 잇는 벡터)로 만든 상자."""
    xyz = mesh.nodes[_index_elements(mesh.nodes, mesh.elements, mesh.node_ids)]
    a = (xyz[:, [1, 2, 5, 6]] - xyz[:, [0, 3, 4, 7]]).mean(axis=1)
    b = (xyz[:, [2, 3, 6, 7]] - xyz[:, [1, 0, 5, 4]]).mean(axis=1)
    c = (xyz[:, 4:] - xyz[:, :4]).mean(axis=1)
    return np.abs(np.einsum("ij,ij->i", np.cross(a, b), c))


def carried_mass(asm: TapeAssembly, mesh: MeshResult) -> float:
    """처방 속도 `velocity_mm_s`로 환산한, 끌려가는 지그의 질량 t(반폭 모델 그대로). DCB는 위아래 블록이 속도의 절반으로
    벌어지므로 질량의 1/4씩, ENF는 누름 롤러의 질량이다."""
    names, share = (("block_lower", "block_upper"), 0.5) if asm.coupon.kind == "dcb" else (("punch",), 1.0)
    pids = [p.part_id for p in mesh.parts if p.name in names]
    volume = _element_volumes(mesh)[np.isin(mesh.element_part_ids, pids)].sum()
    # 강체 롤러는 덱에서 강철 밀도를 쓴다
    return float(JIG_DENSITY.get(jig_material(asm), JIG_DENSITY["steel"]) * volume * share ** 2)


def carried_energy(load: TapeLoad, mass_t: float, time: np.ndarray) -> np.ndarray:
    """시각마다, `carried_mass`가 처방 속도로 움직이는 병진 운동 에너지 mJ. 정적인지와 무관해 운동 에너지 점검에서 뺀다."""
    at, ratio = np.array(velocity_curve(load)).T
    return 0.5 * mass_t * (load.velocity_mm_s * np.interp(time, at, ratio)) ** 2


# ---------------------------------------------------------------- 시간 간격

_EDGES = np.array([(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)])


def _wave_speed(rho: float, e: float, nu: float) -> float:
    """압축파 속도 mm/s."""
    return math.sqrt(e * (1.0 - nu) / ((1.0 + nu) * (1.0 - 2.0 * nu) * rho))


def _element_steps(asm: TapeAssembly, mesh: MeshResult, arm: ArmElastic, law: CohesiveLaw
                   ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """변형되는 요소의 (한계 시간 간격 s, 질량 t, 파트 ID). 강체 롤러는 시간 간격을 정하지 않아 뺀다."""
    xyz = mesh.nodes[_index_elements(mesh.nodes, mesh.elements, mesh.node_ids)]
    edge = np.linalg.norm(xyz[:, _EDGES[:, 0]] - xyz[:, _EDGES[:, 1]], axis=2).min(axis=1)
    volume = _element_volumes(mesh)
    dt, mass = np.full(len(edge), np.nan), np.zeros(len(edge))
    jig = jig_material(asm)
    for p in mesh.parts:
        sel = mesh.element_part_ids == p.part_id
        if p.name == "tape":
            rho = law.rho
            dt[sel] = asm.coupon.tape_thickness_mm * math.sqrt(rho / max(law.mode1.modulus, law.mode2.modulus))
        elif p.role == "jig" and jig == "rigid":
            continue
        else:
            rho, e, nu = ((arm.rho, arm.e_mpa, arm.nu) if p.role == "layer" else FILM if p.role == "fixture"
                          else (JIG_DENSITY[jig], *IMPACTOR_PRESETS[jig]))
            dt[sel] = edge[sel] / _wave_speed(rho, e, nu)
        mass[sel] = rho * volume[sel]
    keep = mass > 0
    return dt[keep], mass[keep], mesh.element_part_ids[keep]


def _mass_added(dt: np.ndarray, mass: np.ndarray, dt2ms: float) -> float:
    """DT2MS로 늘어나는 질량 비율. 음수면 |DT2MS|보다 간격이 작은 요소에만, 양수면 모든 요소의 간격을 DT2MS로 맞춘다."""
    ratio = (abs(dt2ms) / dt) ** 2 - 1.0
    return float((mass * (ratio if dt2ms > 0 else np.maximum(ratio, 0.0))).sum() / mass.sum())


def estimate_steps(asm: TapeAssembly, mesh: MeshResult, arm: ArmElastic, law: CohesiveLaw, load: TapeLoad,
                   dt2ms: float | None = None) -> StepEstimate:
    """시간 간격 = 0.9·min(솔리드 최소 변/압축파 속도, 테이프 두께·√(ρ/max(E, G))). DT2MS가 음수면 0.9·|DT2MS|보다 작아지지
    않고, 양수면 0.9·DT2MS다."""
    _check_arm(arm)
    dt, mass, pid = _element_steps(asm, mesh, arm, law)
    at = int(np.argmax(dt <= dt.min() * (1.0 + 1e-9)))         # 반올림 차이만 있는 요소 중에서는 앞의 것
    part = next(p.name for p in mesh.parts if p.part_id == pid[at])
    limit = float(dt[at])
    if dt2ms:
        limit = dt2ms if dt2ms > 0 else max(limit, -dt2ms)
    step = TSSFAC * limit
    steps = math.ceil(load.time_s / step)
    hint = -_round(load.time_s / (TSSFAC * MAX_STEPS), math.ceil) if steps > MAX_STEPS else None
    if hint and _mass_added(dt, mass, hint) > MASS_LIMIT:
        hint = None
    used = dt2ms or hint
    return StepEstimate(step, steps, part, hint, _mass_added(dt, mass, used) if used else 0.0)


def _round(v: float, way: Callable[[float], int], digits: int = 2) -> float:
    """유효숫자 `digits`자리로 올림(`math.ceil`) 또는 내림(`math.floor`)."""
    exponent = math.floor(math.log10(v)) - digits + 1
    return float(f"{way(round(v / 10.0 ** exponent, 6))}e{exponent}")


# ---------------------------------------------------------------- 덱 점검

def beam_case(asm: TapeAssembly, arm: ArmElastic) -> BeamCase:
    """조립 형상 → 1차원 계산기의 입력(전체 폭)."""
    c = asm.coupon
    return BeamCase(c.kind, arm.e_mpa, float(c.width_mm), float(c.arm_thickness_mm), float(c.tape_thickness_mm),
                    asm.free_arm_mm, float(c.length_mm) - asm.crack_tip_x,
                    0.0 if c.kind == "dcb" else float(asm.jig.enf.span_mm) / 2.0)


def element_length_limit(case: BeamCase, law: ModeLaw) -> float:
    """길이 방향 요소 크기의 권장 상한 mm: min(균열 끝 손상 구간/4, 1/(1.5·λ))."""
    damage = (case.e_mpa * law.energy / law.strength ** 2) ** 0.25 * case.arm_mm ** 0.75
    return min(damage / 4.0, support_length(case, law) / 1.5)


def _rated(m: ModeLaw) -> bool:
    return m.strength_rate > 0 or m.energy_inf is not None


def _directions(law: CohesiveLaw) -> tuple[tuple[str, ModeLaw], ...]:
    return ("두께 방향(모드 I)", law.mode1), ("전단 방향(모드 II)", law.mode2)


def law_issues(asm: TapeAssembly, law: CohesiveLaw) -> tuple[Issue, ...]:
    """이 시편의 테이프 두께에서 법칙이 성립하지 않는 방향마다 오류 하나."""
    tape, thickness = asm.coupon.tape_material, float(asm.coupon.tape_thickness_mm)
    return tuple(Issue(ErrorCode.INVALID_INPUT, tape, f"테이프 재료 {tape!r}의 {what} 법칙이 두께 {thickness:g} mm에서 "
                                                      f"성립하지 않습니다: {why}")
                 for what, mode in _directions(law) if (why := mode.issue(thickness)))


def _warn(path: str, msg: str) -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg, "warning")


def deck_issues(asm: TapeAssembly, mesh: MeshResult, arm: ArmElastic, law: CohesiveLaw | None, load: TapeLoad,
                dt2ms: float | None = None) -> tuple[Issue, ...]:
    """덱을 쓰기 전 점검. 오류가 있으면 오류만, 없으면 경고를 낸다(1차원 계산을 한 번 해서 1초 안팎)."""
    tape = asm.coupon.tape_material
    errors: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        errors.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    failed = [label(MESH_CHECK_KO, c.name) for c in mesh.checks if not c.passed]
    if failed:
        bad("mesh", f"메쉬 검사를 통과하지 못했습니다({', '.join(failed)}) — 요소 크기나 치수를 고치세요")
    if not (math.isfinite(load.end_mm) and load.end_mm > 0):
        bad("load.end_mm", f"끝 변위는 0보다 커야 합니다(넣은 값 {load.end_mm:g} mm)")
    if not (math.isfinite(load.time_s) and load.time_s > 0):
        bad("load.time_s", f"하중 시간은 0보다 커야 합니다(넣은 값 {load.time_s:g} s)")
    if dt2ms is not None and not math.isfinite(dt2ms):
        bad("load.dt2ms", f"DT2MS는 유한한 수여야 합니다(넣은 값 {dt2ms:g} s)")
    if law is None:
        bad(f"{tape}.mode", f"테이프 재료 {tape!r}가 점착 요소 재료가 아닙니다 — 재료 모드를 cohesive로 바꾸세요")
    else:
        errors += law_issues(asm, law)
        for what, mode in _directions(law):
            if _rated(mode):
                bad(tape, f"테이프 재료 {tape!r}의 {what} 속도 항이 켜져 있습니다 — 정적 시험은 속도 항을 끄고 풀어야 합니다")
    if errors or law is None:
        return tuple(errors)
    return (*_step_warnings(asm, mesh, estimate_steps(asm, mesh, arm, law, load, dt2ms), load, dt2ms),
            *_beam_warnings(asm, arm, law.mode1 if asm.coupon.kind == "dcb" else law.mode2, load))


def _part_label(part: str) -> str:
    known = {"arm_lower": "판", "arm_upper": "판", "tape": "테이프", "insert": "삽입 필름", "block_lower": "블록",
             "block_upper": "블록"}
    return known.get(part, "롤러")


def _fewer_steps(asm: TapeAssembly, mesh: MeshResult, est: StepEstimate, load: TapeLoad,
                 dt2ms: float | None) -> list[str]:
    """스텝이 실제로 주는 방법. 끝 변위는 넣지 않는다: 하중 시간이 팔의 진동 주기로 정해져 스텝 수가 그대로다."""
    out, need = [], LOAD_PERIODS[asm.coupon.kind] * load.period_s
    if load.time_s > need * (1.0 + 1e-6):
        out.append(f"하중 시간을 {_round(need, math.ceil, 3):g} s로 줄이기")
    if not dt2ms and est.part in ("arm_lower", "arm_upper"):    # 가장 짧은 변의 방향만 시간 간격을 바꾼다
        spec = asm.jig.mesh
        pid = next(p.part_id for p in mesh.parts if p.name == est.part)
        xyz = mesh.nodes[_index_elements(mesh.nodes, mesh.elements[mesh.element_part_ids == pid], mesh.node_ids)]
        x, y, z = np.ptp(xyz, axis=1).min(axis=0).tolist()
        if z <= min(x, y):
            if spec.arm_elements > ARM_ELEMENTS_RANGE[0]:
                out.append(f"판 두께 방향 요소를 {spec.arm_elements}개에서 {ARM_ELEMENTS_RANGE[0]}개로 줄이기")
        else:
            name, size = ("길이", spec.size_x_mm) if x <= y else ("폭", spec.size_y_mm)
            out.append(f"{name} 방향 요소 크기를 {size:g} mm보다 키우기")
    if need > MAX_STEPS * est.dt_s:
        shorter = "균열 길이를" if asm.coupon.kind == "dcb" else "받침 스팬과 균열 길이를"
        out.append(f"판을 두껍게 하거나 {shorter} 줄이기(하중 시간이 판의 진동 주기에 비례)")
    return out


def _step_warnings(asm: TapeAssembly, mesh: MeshResult, est: StepEstimate, load: TapeLoad,
                   dt2ms: float | None) -> list[Issue]:
    out = []
    n = LOAD_PERIODS[asm.coupon.kind]
    need = n * load.period_s
    if load.time_s < need * (1.0 - 1e-9):
        out.append(_warn("load.time_s", f"하중 시간 {load.time_s:.3g} s가 판 진동 주기의 {load.time_s / load.period_s:.3g}배라 "
                                        f"관성 때문에 하중이 흔들릴 수 있습니다 — {_round(need, math.ceil, 3):g} s({n:g}배) 이상으로 하세요"))
    if dt2ms and dt2ms > 0:
        out.append(_warn("load.dt2ms", f"DT2MS {dt2ms:g} s가 양수라 모든 요소의 질량이 바뀝니다(합계 {est.mass_added:+.1%}) — "
                                       "필요한 요소에만 더하려면 음수로 넣으세요"))
    elif dt2ms and est.mass_added > MASS_LIMIT:
        out.append(_warn("load.dt2ms", f"DT2MS {dt2ms:g} s면 질량이 {est.mass_added:.1%} 늘어 관성이 커집니다({MASS_LIMIT:.0%} 초과) "
                                       "— DT2MS의 크기를 줄이세요"))
    if est.steps > MAX_STEPS:
        ways = _fewer_steps(asm, mesh, est, load, dt2ms)
        if est.dt2ms_hint is not None:
            change = "" if dt2ms else f"(질량 {est.mass_added:.1%} 증가)"
            ways.append(f"DT2MS를 {est.dt2ms_hint:g} s로 하기{change}")
            heavy = ""
        else:
            heavy = f". DT2MS로 줄이면 질량이 {MASS_LIMIT:.0%} 넘게 늘어 관성이 커지므로 권하지 않습니다"
        out.append(_warn("load.dt2ms", f"계산이 약 {est.steps:,}스텝으로 많습니다({_part_label(est.part)} 요소가 정하는 시간 간격 "
                                       f"{est.dt_s:.3g} s) — 줄이는 방법: {', '.join(ways)}{heavy}"))
    return out


def _beam_warnings(asm: TapeAssembly, arm: ArmElastic, law: ModeLaw, load: TapeLoad) -> list[Issue]:
    """요소 길이 규칙과 1차원 계산기로 미리 본 곡선."""
    out = []
    case, size = beam_case(asm, arm), float(asm.jig.mesh.size_x_mm)
    limit = element_length_limit(case, law)
    if size > limit:
        out.append(_warn("jig.mesh.size_x_mm", f"길이 방향 요소 크기 {size:g} mm가 균열 끝의 응력 구간에 비해 큽니다(권장 상한 "
                                               f"{limit:.3g} mm) — {_round(limit, math.floor):g} mm 이하로 줄이세요"))
    dcb = case.kind == "dcb"
    if dcb and load.end_mm / case.crack_mm > OPENING_LIMIT:
        out.append(_warn("load.end_mm", f"끝 벌어짐 {load.end_mm:g} mm가 하중점에서 균열 끝까지의 "
                                        f"{load.end_mm / case.crack_mm:.2g}배라 초기값 추정이 부정확합니다 — 벌어짐을 "
                                        f"{OPENING_LIMIT * case.crack_mm:.3g} mm 이하로 하거나 균열을 늘리세요"))
    curve = beam_curve(case, law, load.end_mm)
    stress = float(curve.arm_stress.max())
    if arm.yield_mpa is None:
        out.append(_warn("arm.yield", f"판의 최대 응력이 약 {stress:.0f} MPa로 계산됩니다 — 판 재료의 항복 응력보다 낮은지 확인하세요"))
    elif stress >= arm.yield_mpa:
        more = (f". 판 두께 방향 요소 수도 {asm.jig.mesh.arm_elements}개에서 {PLASTIC_ARM_ELEMENTS}개로 늘리세요"
                if asm.jig.mesh.arm_elements < PLASTIC_ARM_ELEMENTS else "")
        out.append(_warn("arm.yield", f"판의 최대 응력이 약 {stress:.0f} MPa로 항복 응력 {arm.yield_mpa:g} MPa 이상이라 판이 "
                                      f"영구 변형됩니다 — 판을 두껍게 하거나 끝 변위를 줄이세요{more}"))
    grown = float(curve.tip_separation.max()) >= law.points(case.tape_mm)[3]
    if curve.reached_end:
        out.append(_warn("load.end_mm", f"끝 변위 {load.end_mm:g} mm 전에 균열이 붙은 끝까지 갑니다(붙은 길이 "
                                        f"{case.bonded_mm:g} mm) — 끝 변위를 줄이거나 시편을 늘리세요"))
    elif not grown:
        out.append(_warn("load.end_mm", f"끝 변위 {load.end_mm:g} mm까지 균열이 자라지 않아 파괴 에너지를 정할 수 없습니다 — "
                                        "끝 변위를 늘리세요"))
    if not curve.converged:
        out.append(_warn("load.end_mm", "미리 보는 빠른 계산이 일부 변위에서 풀리지 않아 판 응력과 균열 예측은 참고용입니다"))
    return out


__all__ = ["FILM", "JIG_DENSITY", "LOAD_PERIODS", "MASS_LIMIT", "MAX_STEPS", "TSSFAC", "ArmElastic", "StepEstimate",
           "TapeLoad", "arm_period", "beam_case", "carried_energy", "carried_mass", "deck_issues", "element_length_limit",
           "estimate_steps", "jig_material", "law_issues", "plan_load", "velocity_curve"]

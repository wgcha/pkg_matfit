"""테이프 정적 시험(DCB·ENF)의 작은 SimulationCase와 합성 해석 결과. 치수·재료는 모두 일반 예시값이다."""
from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from ap_pkg_matfit.application.ports import CardContext, DeckRef, SimulationCase
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import FlexureGeometry
from ap_pkg_matfit.domain.geometry import Geometry, tape_package
from ap_pkg_matfit.domain.materials import MaterialState, ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_mesh import mesh_assembly
from ap_pkg_matfit.domain.tape_plan import ArmElastic, TapeLoad, carried_energy, carried_mass, plan_load
from ap_pkg_matfit.domain.tape_static import TapeStaticJig, build_assembly, default_coupon
from ap_pkg_matfit.domain.tests import ChannelRequest, JigProfile, LoadSpec, OutputRequest, TestSetup
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.lsda_writer import lsda_bytes

ARM = ArmElastic(70000.0, 0.33, 2.7e-9)
END_MM = {"dcb": 10.0, "enf": 2.5}
# 구조용 접착제 수준의 예시(계약 stage27c §8)
TAPE = {"rho": 1.2e-9, "nu": 0.4, "static_e": 200.0, "coh_e": 200.0, "coh_g": 80.0, "coh_t0": 5.0, "coh_s0": 10.0,
        "coh_g1c": 0.4, "coh_g2c": 1.0, "coh_fg1": 0.2, "coh_fg2": 0.2}
JIG = JigProfile("jig.tape.std@1", "tape_static", 5.0, 100.0, 5.0)
REQUEST = OutputRequest((ChannelRequest("punch_force", 1e-4), ChannelRequest("punch_displacement", 1e-4)))
MESHES: dict = {}                      # 조립 형상 → 메쉬(만드는 데 0.1초쯤 걸려 나눠 쓴다)


def tape_state(tape: Mapping[str, float] = TAPE, rate: str = "static", **changes: float) -> MaterialState:
    values = {f"tape.{k}": v for k, v in {**tape, **changes}.items()}
    values |= {"arm.rho": ARM.rho, "arm.nu": ARM.nu, "arm.static_e": ARM.e_mpa}
    return PlasticErosion().resolve(ParameterSet.of(values), (("arm", "elastic"), ("tape", "cohesive")), rate)


def tape_case(kind: str = "dcb", state: MaterialState | None = None, *, end_mm: float | None = None,
              time_s: float | None = None, dt2ms: float | None = None, jig: TapeStaticJig | None = None,
              job_id: str = "r1.s1.c0001.tape_1") -> SimulationCase:
    """확정된 시험 레시피가 만들 케이스: 하중은 끝 변위에서 계산한 속도·종료 시간으로 저장된다."""
    coupon, jig = default_coupon(kind), jig or TapeStaticJig()       # type: ignore[arg-type]
    asm = build_assembly(coupon, jig)
    if asm not in MESHES:
        MESHES[asm] = mesh_assembly(asm)
    plan = plan_load(asm, ARM, END_MM[kind] if end_mm is None else end_mm, time_s)
    load = (("end_time", plan.time_s), ("velocity", plan.velocity_mm_s))
    case = CaseSpec("tape_1", "s1", "tape.static@1", JIG.profile_id, "front", None, "fit", load)
    setup = TestSetup(case.test_id, case.case_id, JIG, LoadSpec("prescribed_velocity", plan.velocity_mm_s, plan.time_s,
                                                                dt2ms_s=dt2ms), REQUEST, "front", None)
    pkg = tape_package(f"{kind}_1", coupon)
    z = np.cumsum([0.0, *(la.thickness_mm for la in pkg.layers)]).tolist()
    geo = Geometry(pkg.package_id, case.test_id, "front", pkg.layers, tuple(z), pkg.length_mm, pkg.width_mm, asm.rollers, 0.0,
                   FlexureGeometry(100.0, pkg.width_mm, z[-1]), JIG, tape=asm)
    return SimulationCase(job_id, case, setup, geo, MESHES[asm], state or tape_state(),
                          CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, (("arm", 1), ("tape", 2))))


def write_results(files: LocalProjectFiles, folder: str, case: SimulationCase, deck: DeckRef, load: TapeLoad,
                  displacement: np.ndarray, force: np.ndarray, *, kinetic: float = 0.02, glstat: bool = True,
                  records: int | None = None, names: tuple[str, ...] = ("kinetic_energy", "internal_energy", "hourglass_energy"),
                  bad: float | None = None) -> None:
    """전체 폭 하중–변위를 반폭 LS-DYNA 결과(`binout0000`)로 쓴다: 하중 절반, DCB는 위 핀이 벌어짐의 절반만 움직인다.

    `kinetic` = 운동/내부 에너지(끌려가는 지그의 양은 따로 더한다), `records` = 앞의 몇 기록만 쓰고 멈춤,
    `bad` = 가운데 운동 에너지에 넣을 값."""
    asm = case.geometry.tape
    assert asm is not None
    dcb = asm.coupon.kind == "dcb"
    node = next(c.entity_id for c in deck.output_mapping.channels if c.channel == "punch_displacement")
    t = np.array([load.time_at(d / load.end_mm) for d in displacement])
    internal = 100.0 * t / t[-1]
    ke = kinetic * internal + carried_energy(load, carried_mass(asm, case.mesh), t)
    if bad is not None:
        ke[len(ke) // 2] = bad
    tree: dict = {"/nodout/metadata/ids": [node]}
    tree |= {"/secforc/metadata/ids": [1]} if dcb else {
        "/rcforc/metadata/ids": [1, 2, 3, 4] * 2, "/rcforc/metadata/side": [0] * 4 + [1] * 4}
    top = "secforc" if dcb else "rcforc"
    for i in range(len(t) if records is None else records):
        at, half = f"d{i + 1:06d}", float(force[i]) / 2.0
        z = [half] if dcb else [0.0, 0.0, half, 0.0, 0.0, 0.0, -half, 0.0]      # ENF: 시편 쪽(master) 접촉력은 −z
        moved = float(displacement[i]) / 2.0 if dcb else -float(displacement[i])
        for name in ("nodout", top, *(("glstat",) if glstat else ())):
            tree[f"/{name}/{at}/time"] = [float(t[i])]
        zero = [0.0] * len(z)
        tree |= {f"/{top}/{at}/x_force": zero, f"/{top}/{at}/y_force": zero, f"/{top}/{at}/z_force": z,
                 f"/nodout/{at}/x_displacement": [0.0], f"/nodout/{at}/y_displacement": [0.0],
                 f"/nodout/{at}/z_displacement": [moved]}
        if glstat:
            values = (float(ke[i]), 0.8 * float(internal[i]), 0.2 * float(internal[i]))
            tree |= {f"/glstat/{at}/{n}": [v] for n, v in zip(names, values)}
    files.write_bytes_atomic(f"{folder}/binout0000", lsda_bytes(tree), "test_result")

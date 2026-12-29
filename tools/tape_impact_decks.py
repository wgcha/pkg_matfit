"""테이프 고속 시험(듀폰 지그) 확인 덱: 화면에 연결하기 전에 LS-DYNA로 한 번 돌려 덱 설정을 확인한다(계약 stage28 §7·§14, stage30 §5).

사용(저장소 루트에서):
    python tools/tape_impact_decks.py deck --out <새 폴더>      # <새 폴더>/fast·slow·fast_static·fast_rect에 덱, 위에 check.json
    python tools/tape_impact_decks.py deck --test shear --out <새 폴더>     # 고속 전단(세운 지그): fast·slow·fast_static·fast_round
    (폴더 넷에서 각각 LS-DYNA로 main.k를 돌린다 — 결과 파일은 그 폴더에 생긴다)
    python tools/tape_impact_decks.py compare <폴더>            # 운동량·에너지·파단 여부를 빠른 계산기와 비교

덱은 프로그램의 덱 작성기가 만들고 `compare`는 프로그램의 판독기로 읽는다. 시험기는 프로그램에 들어 있는 대역 모델이고 시편·지그·
재료 값은 모두 일반 예시값이다. 확인을 위해 덱에 더한 것 셋: 시험기 사본의 아워글래스 에너지 계산(HGEN 2), d3plot, 받침 밑면의
이력 절점. 종료 코드: 0 = 넷 모두 통과, 1 = 확인할 것이 있거나 결과가 없는 덱이 있음, 2 = 입력 오류.

비교에서 알아 둘 것
- "지그 판 힘"은 지그 판이 받침을 누르는 접촉력이다. 계산기의 센서 힘에 해당한다. 대역 시험기의 센서는 나란한 심이 하중을 나눠 받고
  무거운 스테이지의 울림이 섞여 이 값과 다르므로, 센서에서는 부호만 판정하고 크기는 보이기만 한다.
- 속도와 충격량은 뒤쪽 절반(`LATE`)의 평균으로 견준다. 판이 울려도 흔들리지 않고, 출력의 자릿수가 적어도 정확하다.
- 에너지도 그 구간의 평균으로 본다. 부딪치는 동안에는 접촉에 잠깐 저장된 몫이 합에서 빠지고, 아워글래스 식 IHQ 6은 휨의
  일부(두께 3요소면 1/9)를 아워글래스 에너지로 세기 때문이다. 지워진 테이프 요소의 몫이 glstat에서 빠지는지는 아직 모른다.
- 전단은 지그가 24 ~ 30 kHz로 울려 거르지 않은 최대가 테이프 하중의 약 2배다. 크기는 5 kHz로 거른 줄에서 본다. 끝이 둥근 팁의 접촉
  강성은 계산기가 어림한 것이라 fast_round의 거른 최대로 확인한다.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import ap_pkg_matfit  # noqa: E402
from ap_pkg_matfit.application._codec import decode  # noqa: E402
from ap_pkg_matfit.application.ports import (  # noqa: E402
    CardContext, ChannelMap, OutputMapping, RawResultRef, SimulationCase,
)
from ap_pkg_matfit.application.rig_service import default_interface, with_base_fix  # noqa: E402
from ap_pkg_matfit.domain import (  # noqa: E402
    dupont_calc, dupont_case, dupont_geometry, dupont_shear_calc, dupont_shear_case, dupont_shear_geometry,
)
from ap_pkg_matfit.domain import units as U  # noqa: E402
from ap_pkg_matfit.domain.chit_spec import IdPlan, package_geometry_hash  # noqa: E402
from ap_pkg_matfit.domain.cohesive import COHESIVE, ModeLaw  # noqa: E402
from ap_pkg_matfit.domain.dupont_calc import ImpactCurve  # noqa: E402
from ap_pkg_matfit.domain.dupont_mesh import mesh_dupont  # noqa: E402
from ap_pkg_matfit.domain.dupont_shear_mesh import mesh_dupont_shear  # noqa: E402
from ap_pkg_matfit.domain.dupont_shear_spec import TapeShearRecipe, default_shear_spec, tape_shear_hash  # noqa: E402
from ap_pkg_matfit.domain.dupont_spec import (  # noqa: E402
    DupontAssembly, DupontSpec, TapeImpactRecipe, default_spec, tape_impact_hash,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError  # noqa: E402
from ap_pkg_matfit.domain.geometry import FRAME_TEST, SHEAR_TEST, Geometry, frame_package  # noqa: E402
from ap_pkg_matfit.domain.hashing import sha256_bytes, to_jsonable  # noqa: E402
from ap_pkg_matfit.domain.lowpass import lowpass  # noqa: E402
from ap_pkg_matfit.domain.materials import MaterialState, ParameterSet  # noqa: E402
from ap_pkg_matfit.domain.mesh import MeshResult  # noqa: E402
from ap_pkg_matfit.domain.opening import Opening  # noqa: E402
from ap_pkg_matfit.domain.refs import WorkspaceRef  # noqa: E402
from ap_pkg_matfit.domain.rig import RigConfig, suggest_roles, used_ids  # noqa: E402
from ap_pkg_matfit.domain.rig import frame as rig_axes  # noqa: E402
from ap_pkg_matfit.domain.rig_blocks import part_volume  # noqa: E402
from ap_pkg_matfit.domain.specimens import CaseSpec  # noqa: E402
from ap_pkg_matfit.domain.tape_frame import TapeFrame, new_frame  # noqa: E402
from ap_pkg_matfit.domain.tests import ChannelRequest, JigProfile, LoadSpec, OutputRequest, TestSetup  # noqa: E402
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna import dupont_deck  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.energies import binout_energies, parse_glstat_energies  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import read_lsda  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder, format_field  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader  # noqa: E402
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion  # noqa: E402

CHECK_FILE = "check.json"
CHECK_KIND = "matfit_tape_impact_check"
CHECK_SCHEMA = 1
STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"
SAMPLES = 1000                         # 종료 시간 동안의 출력 횟수
D3PLOT_STATES = 40
LATE = 0.5                             # 속도·충격량·에너지를 평균하는 구간의 시작(종료 시간의 몫)
END_REACHED = 0.99                     # 기록이 종료 시간의 이 몫까지 있어야 끝까지 돈 것으로 본다
IMPULSE_TOLERANCE = 0.05               # 팁의 처음 운동량에 대한 몫
ENERGY_TOLERANCE = HOURGLASS_LIMIT = 0.05      # 처음 운동 에너지에 대한 몫
LOAD_NOTE = 0.30                       # 최대 하중이 계산기와 이보다 다르면 알린다(합격 기준은 아니다)
FILTERED_NOTE = 0.15                   # 전단: 거른 최대 하중에서 같은 뜻
NO_RESULT, FAILED, LOOK, PASSED, SHOWN = "결과 없음", "실패", "확인 필요", "통과", "참고"
TRACES = ("messag", "mes0", "d3hsp", "d3plot", "d3dump", "status.out")      # LS-DYNA를 돌린 흔적(이름의 앞부분)

PANEL = (("rho", 2.7e-9), ("nu", 0.33), ("static_e", 7.0e4))                # 알루미늄 창판
TAPE = (("rho", 1.2e-9), ("nu", 0.4), ("static_e", 200.0), ("coh_t0", 3.0), ("coh_s0", 6.0), ("coh_g1c", 0.15), ("coh_g2c", 0.5),
        ("coh_t1", 0.3), ("coh_edot_t", 2.0), ("coh_g1c_inf", 0.25), ("coh_edot_g1", 2.0))
SHEAR_RATES = (("coh_s1", 0.6), ("coh_edot_s", 2.0), ("coh_g2c_inf", 0.75), ("coh_edot_g2", 2.0))      # 전단에서 더하는 값


@dataclass(frozen=True)
class Example:
    name: str
    what: str
    velocity_mm_s: float
    end_time_s: float
    rated: bool = True
    opening: Opening | None = None             # None = 처음 값
    cap_radius_mm: float | None = None         # 팁 끝의 R


@dataclass(frozen=True)
class Kind:
    """시험 방향마다 다른 것. 함수의 인자는 두 방향이 같다."""
    test_id: str
    jig_kind: str
    geometry: str                              # 조립 형상을 싣는 `Geometry` 칸
    side: Any                                  # 덱 작성기의 표(확정본 폴더와 자료형)
    build_assembly: Any
    mesh: Any
    recipe_hash: Any
    frame: TapeFrame
    spec: DupontSpec
    mass_t: float                              # 팁
    tape: tuple[tuple[str, float], ...]
    examples: tuple[Example, ...]


NORMAL = Kind(
    FRAME_TEST, "tape_impact", "dupont", dupont_deck.NORMAL, dupont_geometry.build_assembly, mesh_dupont, tape_impact_hash,
    new_frame(), default_spec(), 5.0e-5, TAPE, (
        Example("fast", "떨어지는 조건", 3000.0, 6.0e-4),
        Example("slow", "떨어지지 않는 조건", 1000.0, 1.0e-3),
        Example("fast_static", "fast에서 속도 항을 끔", 3000.0, 6.0e-4, rated=False),
        Example("fast_rect", "fast에서 사각 구멍", 3000.0, 6.0e-4, opening=Opening("rect", size_a_mm=25.0, size_b_mm=25.0))))
SHEAR = Kind(
    SHEAR_TEST, "tape_shear", "dupont_shear", dupont_deck.SHEAR, dupont_shear_geometry.build_assembly, mesh_dupont_shear,
    tape_shear_hash, replace(new_frame(), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0), default_shear_spec(), 2.0e-4,
    (*TAPE, *SHEAR_RATES), (
        Example("fast", "떨어지는 조건", 2000.0, 1.0e-3),
        Example("slow", "떨어지지 않는 조건", 1000.0, 1.0e-3),
        Example("fast_static", "fast에서 속도 항을 끔", 2000.0, 1.0e-3, rated=False),
        Example("fast_round", "fast에서 팁 끝 R 50", 2000.0, 1.0e-3, cap_radius_mm=50.0)))
KINDS = {"normal": NORMAL, "shear": SHEAR}


def _kind(recipe: TapeImpactRecipe) -> Kind:
    return SHEAR if isinstance(recipe, TapeShearRecipe) else NORMAL


# ---------------------------------------------------------------- 확정본과 케이스(덱 시험도 쓴다)

def material_state(frame: TapeFrame, rated: bool = True, **tape: float) -> MaterialState:
    """기본 예 테이프와 창판. `tape` = 바꿀 테이프 값."""
    values = {f"{frame.panel_material}.{k}": v for k, v in PANEL}
    values |= {f"{frame.tape_material}.{k}": v for k, v in {**dict(TAPE), **tape}.items()}
    return PlasticErosion().resolve(ParameterSet.of(values), ((frame.panel_material, "elastic"), (frame.tape_material, COHESIVE)),
                                    "dynamic" if rated else "static")


def mid_map(frame: TapeFrame, recipe: TapeImpactRecipe) -> tuple[tuple[str, int], ...]:
    return tuple((name, recipe.ids.mid + k) for k, name in enumerate(sorted((frame.panel_material, frame.tape_material))))


def confirm(files: LocalProjectFiles, rig: bytes, frame: TapeFrame, spec: DupontSpec, kind: Kind = NORMAL
            ) -> tuple[TapeImpactRecipe, DupontAssembly, MeshResult]:
    """대역 시험기 `rig`로 시험 레시피를 확정한 것과 같은 폴더를 쓴다."""
    writer = LsDynaRigIO()
    source = writer.read(rig, "rig.k").model
    roles = suggest_roles(source.parts)
    config = with_base_fix(RigConfig("chit_standin", source.sha256, roles, default_interface(source, roles)), source, (rig,))
    fixed, _report = writer.write_fixed(rig, {}, config)
    parts = tuple(p for p in source.parts if dict(roles)[p.pid] == "fixed")
    asm = kind.build_assembly(config, parts, frame, spec)
    mesh, ids = kind.mesh(asm, IdPlan(), used_ids(source, config), parts)
    package = frame_package("frame_demo", frame)
    rig_sha, package_sha = sha256_bytes(fixed), package_geometry_hash(package)
    recipe = kind.side.recipe_type(
        "check--frame_demo", kind.recipe_hash(config, rig_sha, package_sha, spec, ids), config, rig_sha, True, source.standin,
        parts, used_ids(source, config), package, package_sha, spec, ids, mesh.fingerprint(), mesh.checks, "", "check")
    model = writer.write_dupont(recipe, mesh, mid_map(frame, recipe))
    recipe = replace(recipe, model_sha256=sha256_bytes(model))
    folder = dupont_deck.recipe_dir(recipe.recipe_id, recipe.recipe_hash, kind.side)
    files.write_bytes_atomic(f"{folder}/rig_fixed.k", fixed, "lsdyna_rig")
    files.write_json_atomic(f"{folder}/recipe.json", recipe, "tape_impact_recipe")
    return recipe, asm, mesh


def simulation_case(recipe: TapeImpactRecipe, asm: DupontAssembly, mesh: MeshResult, material: MaterialState,
                    velocity: float, end_time_s: float, dt2ms_s: float | None = None) -> SimulationCase:
    kind = _kind(recipe)
    jig = JigProfile("check", kind.jig_kind, 1.0, 1.0, 1.0)            # 자리만 채운다. 치수는 확정본에 있다
    case = CaseSpec("check", "frame_demo", kind.test_id, jig.profile_id, "front", None, "fit", (),
                    test_recipe_id=recipe.recipe_id, test_recipe_hash=recipe.recipe_hash)
    request = OutputRequest(tuple(ChannelRequest(n, end_time_s / SAMPLES) for n in ("contact_force", "impactor_displacement")))
    setup = TestSetup(case.test_id, case.case_id, jig,
                      LoadSpec("initial_velocity", velocity, end_time_s, kind.mass_t, dt2ms_s), request, "front", None)
    package, frame = recipe.package, asm.frame
    heights = tuple(np.cumsum([0.0, *(la.thickness_mm for la in package.layers)]).tolist())
    geometry = Geometry(package.package_id, case.test_id, "front", package.layers, heights, package.length_mm,
                        package.width_mm, (), 0.0, None, jig, **{kind.geometry: asm})
    context = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, mid_map(frame, recipe), (recipe.ids.mid, recipe.ids.mid + 99))
    return SimulationCase("check.s1.c0001.check", case, setup, geometry, mesh, material, context)


# ---------------------------------------------------------------- 덱 쓰기

def check_rig() -> bytes:
    """아워글래스 에너지를 계산하게(HGEN 1 → 2) 바꾼 대역 시험기."""
    lines = STANDIN.read_bytes().splitlines(keepends=True)
    at = next(i for i, ln in enumerate(lines) if ln.startswith(b"*CONTROL_ENERGY")) + 1
    while lines[at].startswith(b"$"):
        at += 1
    lines[at] = format_field(2, 10).encode("ascii") + lines[at][10:]
    return b"".join(lines)


def _support_nodes(mesh: MeshResult) -> list[int]:
    """받침마다 밑면 가운데에 가장 가까운 절점."""
    out = []
    bottom = np.unique(next(s for s in mesh.segment_sets if s.name == "support_bottom").segments)
    for name in ("support_left", "support_right"):
        pid = next(p.part_id for p in mesh.parts if p.name == name)
        ids = np.intersect1d(bottom, mesh.elements[mesh.element_part_ids == pid])
        xyz = mesh.nodes[np.searchsorted(mesh.node_ids, ids)]
        out.append(int(ids[np.argmin(((xyz - xyz.mean(axis=0)) ** 2).sum(axis=1))]))
    return out


def _extra_cards(support: list[int], end_time_s: float) -> str:
    rows = (("*DATABASE_HISTORY_NODE", support), ("*DATABASE_BINARY_D3PLOT", (end_time_s / D3PLOT_STATES, 0, 0, 0, 0)))
    return "".join(f"{keyword}\n{''.join(format_field(v, 10) for v in row)}\n" for keyword, row in rows)


def _mapping(recipe: TapeImpactRecipe, mesh: MeshResult, deck: OutputMapping, support: list[int]) -> OutputMapping:
    """프로그램의 채널에 지그 판 힘과 이력 절점의 이동을 더한 것(모두 시간 곡선, 충격 방향이 +). 전단은 위쪽 띠의 두 절점이 앞(지그 판 →
    창판)으로 움직인 양도 더한다."""
    axis = recipe.rig.interface.impact_axis
    sign = -1.0 if axis.startswith("-") else 1.0
    pairs = next(s for s in mesh.node_sets if s.name == "tape_pairs").node_ids.tolist()
    nodes = {f"panel_{k}": n for k, n in enumerate(pairs[0::2])} | {f"plate_{k}": n for k, n in enumerate(pairs[1::2])}
    nodes |= {f"support_{k}": n for k, n in enumerate(support)}
    channels = (*deck.channels, ChannelMap("seat_force", "rcforc", recipe.ids.contact + dupont_deck.K_SEAT, axis[1], sign),
                *(ChannelMap(name, "nodout", node, axis[1], sign) for name, node in nodes.items()))
    if _kind(recipe) is SHEAR:
        ahead = rig_axes(axis)[2]
        k = next(i for i, v in enumerate(ahead) if v)
        channels += tuple(ChannelMap(name, "nodout", node, "xyz"[k], ahead[k])
                          for name, node in zip(("ahead_panel", "ahead_plate"), pairs[-2:]))
    return OutputMapping(channels, tuple((c.channel, "time", c.channel) for c in channels))


def _calculated(kind: Kind, frame: TapeFrame, spec: DupontSpec, material: MaterialState, ex: Example
                ) -> tuple[ImpactCurve, ModeLaw, dict[str, float]]:
    """빠른 계산기의 (곡선, 그 방향의 테이프 법칙, 비교표에만 쓰는 값)."""
    panel, law = dupont_case.laws_of(frame, {m.material: dict(m.fields) for m in material.materials})
    load = ex.velocity_mm_s, kind.mass_t, ex.end_time_s
    if kind is NORMAL:
        calc = dupont_case.case_of(frame, spec, panel, *load)
        return dupont_calc.simulate(calc, law.mode1, rated=ex.rated), law.mode1, {"plate_stiffness_n_mm": calc.plate_stiffness}
    shear = dupont_shear_case.case_of(frame, spec, panel, law.mode1, *load)
    curve = dupont_shear_calc.simulate(shear, law.mode2, rated=ex.rated)
    return curve, law.mode2, {"plate_stiffness_n_mm": shear.jig_stiffness, "filtered_max_n": _filtered(curve.time, curve.force),
                              "peel_share": curve.peel_share}


def _filtered(t: np.ndarray, force: np.ndarray) -> float:
    return float(lowpass(t, force, dupont_shear_case.LOWPASS_HZ).max())


def _deck(files: LocalProjectFiles, rig: bytes, kind: Kind, ex: Example) -> tuple[dict[str, Any], dict[str, bytes]]:
    """덱 하나의 check.json 항목과 파일."""
    frame, spec = kind.frame, kind.spec
    if ex.opening is not None:
        spec = replace(spec, jig_plate=replace(spec.jig_plate, opening=ex.opening))
    if ex.cap_radius_mm is not None:
        spec = replace(spec, tip=replace(spec.tip, cap_radius_mm=ex.cap_radius_mm))
    recipe, asm, mesh = confirm(files, rig, frame, spec, kind)
    material = material_state(frame, ex.rated, **dict(kind.tape))
    case = simulation_case(recipe, asm, mesh, material, ex.velocity_mm_s, ex.end_time_s)
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request, WorkspaceRef(ex.name))
    texts = {p.name: p.read_bytes() for p in sorted((files.root / ex.name).iterdir())}
    support = _support_nodes(mesh)
    texts["main.k"] = texts["main.k"].replace(b"*END\n", _extra_cards(support, ex.end_time_s).encode("ascii") + b"*END\n")

    curve, law, shown = _calculated(kind, frame, spec, material, ex)
    rate = curve.rate if ex.rated else None
    volume = {p.name: part_volume(mesh, p.part_id) for p in mesh.parts}
    body = {"name": ex.name, "what": ex.what, "velocity_mm_s": ex.velocity_mm_s, "end_time_s": ex.end_time_s, "rated": ex.rated,
            "frame": frame, "spec": spec, "panel": dict(PANEL), "tape": dict(kind.tape),
            "mass_t": {"tip": kind.mass_t, "panel": dict(PANEL)["rho"] * volume["panel"],
                       "plate": spec.jig_plate.material.rho * volume["jig_plate"]},
            "mapping": _mapping(recipe, mesh, deck.output_mapping, support),
            "expected": {"breaks": curve.break_time is not None, "rate_1_s": curve.rate,
                         "break_opening_mm": law.points(frame.tape_thickness_mm, rate)[3],
                         "tape_energy_mj": law.energy_at(rate) * frame.area_mm2, "max_force_n": float(curve.force.max()), **shown}}
    if kind is SHEAR:
        body["test"] = "shear"
    return to_jsonable(body), texts                                              # type: ignore[return-value]


def write_decks(folder: Path, kind: Kind = NORMAL) -> list[str]:
    """새(또는 빈) 폴더에 덱을 쓴다. 모두 만든 뒤에 `check.json`부터 쓰고, 쓰다가 실패하면 쓴 것을 지워 폴더를 처음대로 둔다.
    이 도구가 쓴 폴더(`check.json`이 있음)에는 다시 쓸 수 있다."""
    files = LocalProjectFiles(folder)
    existed = folder.exists()
    fresh = not existed or (folder.is_dir() and not any(folder.iterdir()))
    if not fresh:
        if not (folder.is_dir() and files.exists(CHECK_FILE)):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이미 파일이 있는 자리에는 쓰지 않습니다: {folder} — 새 폴더 이름을 주세요")
        _check_body(files)
    rig = check_rig()
    with tempfile.TemporaryDirectory() as scratch:
        decks = [_deck(LocalProjectFiles(Path(scratch)), rig, kind, ex) for ex in kind.examples]
    check = {"kind": CHECK_KIND, "schema": CHECK_SCHEMA, "unit_system": U.REQUIRED_UNIT_SYSTEM,
             "cases": [body for body, _texts in decks]}
    texts = {CHECK_FILE: (json.dumps(check, ensure_ascii=False, indent=2) + "\n").encode("utf-8")}
    texts |= {f"{body['name']}/{name}": data for body, parts in decks for name, data in parts.items()}
    try:
        for name, data in texts.items():
            files.write_bytes_atomic(name, data, "tape_impact_check_deck")
    except BaseException:
        if fresh:
            _undo(folder, tuple(texts), existed)
        raise
    lines = [f"확인 덱: {folder}"]
    old = [ex.name for ex in kind.examples if _ran(files, ex.name)]
    if old:
        lines.append(f"주의: 예전 결과 파일이 남아 있습니다({', '.join(old)}) — 다시 돌린 뒤 비교하세요")
    for ex, (body, _texts) in zip(kind.examples, decks):
        want = body["expected"]
        lines.append(f"{ex.name}\t{ex.what}\t{ex.velocity_mm_s:g} mm/s\t{ex.end_time_s:g} s\t계산기: 최대 하중 "
                     f"{want['max_force_n']:.0f} N, {'떨어짐' if want['breaks'] else '떨어지지 않음'}")
    lines.append("네 폴더에서 각각 LS-DYNA로 main.k를 돌린 뒤 compare로 비교하세요")
    return lines


def _undo(folder: Path, names: tuple[str, ...], existed: bool) -> None:
    """이번에 쓴 파일과, 그래서 비게 된 폴더를 지운다. 지울 수 없는 것은 남긴다."""
    files = [folder / n for n in names]
    for path in files:
        with contextlib.suppress(OSError):
            path.unlink()
    for path in (*{p.parent for p in files if p.parent != folder}, *(() if existed else (folder,))):
        with contextlib.suppress(OSError):
            path.rmdir()


# ---------------------------------------------------------------- 결과 읽기

def _check_body(files: LocalProjectFiles) -> dict[str, Any]:
    d = files.read_json(CHECK_FILE)
    if not isinstance(d, dict) or d.get("kind") != CHECK_KIND or d.get("schema") != CHECK_SCHEMA:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{CHECK_FILE}이 이 도구가 쓴 형식이 아닙니다 — deck으로 다시 만드세요")
    return d


def _cases(files: LocalProjectFiles) -> list[dict[str, Any]]:
    if not files.exists(CHECK_FILE):
        raise MatfitError(ErrorCode.NOT_FOUND, f"{CHECK_FILE}이 없습니다: {files.root} — deck으로 만든 폴더를 주세요")
    cases = _check_body(files).get("cases")
    need = {"name", "velocity_mm_s", "end_time_s", "mass_t", "mapping", "expected"}
    if not isinstance(cases, list) or not all(isinstance(c, dict) and need <= set(c) for c in cases):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{CHECK_FILE}에 빠진 값이 있습니다 — deck으로 다시 만드세요")
    return cases


def _binout(files: LocalProjectFiles, name: str) -> list[str]:
    return [n for n in files.list_names(name, "binout") if not n.endswith((".tmp", ".lock"))]


def _ran(files: LocalProjectFiles, name: str) -> bool:
    return bool(_binout(files, name)) or any(files.exists(f"{name}/{f}") for f in ("glstat", "nodout", "rcforc"))


def _energies(files: LocalProjectFiles, name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """glstat의 (시각, 운동 + 내부 + 아워글래스 에너지, 아워글래스 에너지)."""
    names = _binout(files, name)
    hist = binout_energies(read_lsda(files.read_bytes(n) for n in names)) if names else None
    if hist is None:
        if not files.exists(f"{name}/glstat"):
            raise MatfitError(ErrorCode.OUTPUT_MISSING, "glstat 기록이 없어 에너지를 점검할 수 없습니다")
        hist = parse_glstat_energies(files.read_bytes(f"{name}/glstat").decode("latin-1"))
    return hist.time, hist.kinetic + hist.internal + hist.hourglass, hist.hourglass


class _Late:
    """뒤쪽 절반의 평균."""

    def __init__(self, end: float) -> None:
        self.span = (LATE * end, end)

    def mean(self, t: np.ndarray, y: np.ndarray) -> float:
        at = np.linspace(*self.span, 2001)
        return float(np.interp(at, t, y).mean())

    def impulse(self, t: np.ndarray, force: np.ndarray) -> float:
        return self.mean(t, np.concatenate(([0.0], np.cumsum(np.diff(t) * (force[1:] + force[:-1]) / 2.0))))

    def speed(self, t: np.ndarray, x: np.ndarray) -> float:
        a, b = np.interp(self.span, t, x)
        return float(b - a) / (self.span[1] - self.span[0])


Row = tuple[str, str, str, str, str]               # 항목, 결과, 기준이나 계산기의 값, 판정, 까닭


def _judged(item: str, value: str, rule: str, ok: bool, why: str) -> Row:
    return item, value, rule, PASSED if ok else LOOK, "" if ok else why


def _rows(files: LocalProjectFiles, case: dict[str, Any]) -> tuple[list[Row], float]:
    """돌린 덱 하나의 비교표와 지그 판 힘의 최대. 읽을 수 없거나 끝까지 돌지 않았으면 MatfitError."""
    name, end, want, mass = case["name"], case["end_time_s"], case["expected"], case["mass_t"]
    result = LsDynaResultReader(files).read(RawResultRef(name, WorkspaceRef(name), ()), decode(OutputMapping, case["mapping"]))
    curve = {key: (c.x, c.y) for key, c in result.curves}
    e_time, total, hourglass = _energies(files, name)
    last = min(float(t[-1]) for t in (e_time, *(t for t, _y in curve.values())))
    if last < END_REACHED * end:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"계산이 끝까지 가지 않았습니다(기록 {last:.4g} s까지, 종료 시간 {end:g} s) — "
                                                    "messag에서 멈춘 까닭을 확인하세요")
    if not all(np.isfinite(y).all() for y in (total, hourglass, *(y for _t, y in curve.values()))):
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, "결과에 숫자가 아닌 값(NaN·무한대)이 있습니다 — 계산이 발산했습니다")
    late, shear = _Late(end), case.get("test") == "shear"
    moved = "미끄러짐" if shear else "벌어짐"

    def nodes(what: str) -> tuple[np.ndarray, np.ndarray]:           # (시각, 절점마다의 이동)
        found = [curve[k] for k in sorted(curve) if k.startswith(f"{what}_")]
        return found[0][0], np.stack([np.interp(found[0][0], t, x) for t, x in found])

    (t_panel, panel), (t_plate, plate), (t_support, support) = nodes("panel"), nodes("plate"), nodes("support")
    f_time, force = curve["seat_force"]
    top, peak = int(force.argmax()), float(force.max())
    out: list[Row] = []

    sensor = curve["contact_force"][1]
    first = sensor[int(np.argmax(np.abs(sensor) >= 0.5 * np.abs(sensor).max()))]
    out.append(_judged("센서 힘의 부호", f"첫 봉우리 {'+' if first > 0 else '−'}(최대 {sensor.max():.0f} N)", "+", first > 0,
                       "덱 작성기의 센서 부호를 바꿔야 합니다"))

    speed = {"tip": late.speed(*curve["impactor_displacement"]), "panel": late.speed(t_panel, panel.mean(axis=0)),
             "plate": late.speed(t_plate, plate.mean(axis=0))}
    start = mass["tip"] * case["velocity_mm_s"]
    lost = start - sum(mass[k] * v for k, v in speed.items())
    impulse, felt = late.impulse(f_time, force), late.impulse(*curve["contact_force"])
    out.append(_judged("지그 판 힘의 충격량", f"{impulse:.4g} N·s", f"운동량 변화 {lost:.4g} ± {IMPULSE_TOLERANCE * start:.2g} N·s",
                       abs(impulse - lost) <= IMPULSE_TOLERANCE * start,
                       "지그 판 힘의 기록이 0입니다 — 붙임 접촉의 힘이 rcforc에 나오지 않는지 확인하세요" if not force.any() else
                       "접촉 하나가 빠졌거나 힘·질량·속도의 단위나 부호가 다릅니다"))

    opened = panel[:, -1] - np.array([np.interp(t_panel[-1], t_plate, x) for x in plate])
    broken = int((opened > want["break_opening_mm"]).sum())
    out.append(_judged("파단 여부", f"테이프 네 변 가운데 {broken}곳이 떨어짐({moved} {opened.min():.3g} ~ {opened.max():.3g} mm)",
                       f"{'모두 떨어짐' if want['breaks'] else '떨어지지 않음'}(파단 {moved} {want['break_opening_mm']:.3g} mm)",
                       broken == (len(opened) if want["breaks"] else 0), "계산기의 판정과 다릅니다 — d3plot에서 테이프를 보세요"))
    if broken == len(opened):
        given = 0.5 * mass["tip"] * (case["velocity_mm_s"] ** 2 - speed["tip"] ** 2)
        out.append(_judged("파괴 에너지", f"팁이 잃은 에너지 {given:.4g} mJ", f">= {want['tape_energy_mj']:.4g} mJ",
                           given >= want["tape_energy_mj"], "테이프를 다 떼는 데 드는 에너지보다 작습니다 — *MAT_240의 칸을 확인하세요"))

    energy = 0.5 * mass["tip"] * case["velocity_mm_s"] ** 2
    change, hg = late.mean(e_time, total) / energy - 1.0, late.mean(e_time, hourglass) / energy
    out.append(_judged("전체 에너지 변화", f"{change:+.1%}", f"±{ENERGY_TOLERANCE:.0%}", abs(change) <= ENERGY_TOLERANCE,
                       f"처음 운동 에너지 {energy:.4g} mJ와 다릅니다"
                       + (f"(지워진 테이프 요소의 몫은 약 {want['tape_energy_mj'] / energy:.1%} — glstat에서 빠졌을 수 있습니다)"
                          if broken and change < 0 else "")))
    out.append(_judged("아워글래스 에너지", f"{hg:.1%}(가장 클 때 {hourglass.max() / energy:.1%})", f"<= {HOURGLASS_LIMIT:.0%}",
                       hg <= HOURGLASS_LIMIT, "지그 판·창판의 두께 방향 요소 수를 늘려 비교하세요"))

    off = peak / want["max_force_n"] - 1.0
    out.append(("지그 판 힘의 최대", f"{peak:.0f} N({off:+.0%})", f"계산기 {want['max_force_n']:.0f} N", SHOWN,
                f"계산기와 {LOAD_NOTE:.0%} 넘게 다릅니다" if abs(off) > LOAD_NOTE else ""))
    if shear:
        kept = _filtered(f_time, force)
        off = kept / want["filtered_max_n"] - 1.0
        out.append(("5 kHz로 거른 지그 판 힘의 최대", f"{kept:.0f} N({off:+.0%})", f"계산기 {want['filtered_max_n']:.0f} N", SHOWN,
                    f"계산기와 {FILTERED_NOTE:.0%} 넘게 다릅니다" if abs(off) > FILTERED_NOTE else ""))
        slip = panel[-1] - np.interp(t_panel, t_plate, plate[-1])                       # 위쪽 띠
        gap = np.interp(t_panel, *curve["ahead_panel"]) - np.interp(t_panel, *curve["ahead_plate"])
        past = slip >= want["break_opening_mm"]
        at = int(past.argmax() if past.any() else slip.argmax())
        out.append(("위쪽 띠의 벌어짐 ÷ 미끄러짐", f"{gap[at] / slip[at]:+.1%}({'파단' if past.any() else '가장 많이 미끄러진'} 때)"
                    if slip[at] > 0 else "-", f"계산기의 벌리는 일은 미끄러뜨리는 일의 {want['peel_share']:.1%}", SHOWN, ""))
    out.append(("센서 충격량", f"{felt:.4g} N·s", f"지그 판 힘의 충격량 {impulse:.4g} N·s", SHOWN, ""))
    down = [float(np.interp(f_time[top], t, x.mean(axis=0))) for t, x in ((t_plate, plate), (t_support, support))]
    sag = down[0] - down[1]
    out.append(("지그 판 강성", f"{peak / sag / 1e3:.0f} kN/mm" if sag > 0 else "-",
                f"계산기 {want['plate_stiffness_n_mm'] / 1e3:.0f} kN/mm", SHOWN, ""))
    return out, peak


# ---------------------------------------------------------------- 비교

def _why_no_result(files: LocalProjectFiles, name: str) -> str:
    if not files.exists(f"{name}/main.k"):
        return f"{name} 폴더에 덱(main.k)이 없습니다"
    left = sorted({n.rsplit("/", 1)[1] for prefix in TRACES for n in files.list_names(name, prefix)})
    if left:
        return (f"LS-DYNA를 돌린 흔적({', '.join(left[:4])})은 있지만 결과 파일(binout*, glstat)이 없습니다 — messag에서 멈춘 까닭을 "
                "확인하세요")
    return f"{name} 폴더에서 아직 LS-DYNA를 돌리지 않았습니다"


def compare(folder: Path) -> tuple[bool, list[str]]:
    files = LocalProjectFiles(folder)
    table: list[tuple[str, Row]] = []
    peaks: dict[str, float] = {}
    for case in _cases(files):
        name = case["name"]
        if not _ran(files, name):
            table.append((name, ("-", "", "", NO_RESULT, _why_no_result(files, name))))
            continue
        try:
            rows, peaks[name] = _rows(files, case)
        except MatfitError as e:
            rows = [("-", "", "", FAILED, e.message)]
        table += [(name, row) for row in rows]
    if {"fast", "fast_static"} <= set(peaks):
        on, off = peaks["fast"], peaks["fast_static"]
        table.append(("fast·fast_static", _judged("속도 항", f"지그 판 힘의 최대 {on:.0f} / {off:.0f} N", "켠 덱 > 끈 덱", on > off,
                                                  "속도 항이 걸리지 않습니다 — *MAT_240의 T1·EDOT 칸을 확인하세요")))
    lines = ["덱\t항목\t결과\t기준·계산기\t판정\t까닭", *("\t".join((name, *row)).rstrip("\t") for name, row in table)]
    return {row[3] for _name, row in table} <= {PASSED, SHOWN}, lines


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("deck", help="확인 덱 넷 쓰기")
    sp.add_argument("--out", required=True, type=Path, help="새 폴더(이미 있으면 비어 있어야 함)")
    sp.add_argument("--test", choices=tuple(KINDS), default="normal", help="시험 방향(처음 값 normal, 고속 전단은 shear)")
    sp = sub.add_parser("compare", help="돌린 결과를 빠른 계산기와 비교")
    sp.add_argument("folder", type=Path, help="deck으로 만든 폴더")
    args = ap.parse_args(argv)
    try:
        ok, lines = (True, write_decks(args.out.resolve(), KINDS[args.test])) if args.command == "deck" else compare(args.folder.resolve())
    except MatfitError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"파일을 쓰거나 읽을 수 없습니다: {e}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

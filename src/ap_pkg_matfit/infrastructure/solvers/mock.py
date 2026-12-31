"""결정적 Mock 솔버 `mock@1` (in-process). 난수 없는 순수 응답 모델로 덱·잡·결과 경로를 검증한다.

테이프 정적 시험(`geometry.tape`)은 1차원 계산기로 답한다. 실제 덱처럼 반폭 모델의 하중(절반)을 결과 파일에 적고, 전체 폭
하중은 출력 정의(`OutputMapping`)의 배율 2로 되돌린다. 테이프 고속 시험(`geometry.dupont`)과
고속 전단 시험(`geometry.dupont_shear`)은 듀폰 지그의 빠른 계산기로 답한다.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

import numpy as np

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.ports import (
    CardBundle, CardContext, ChannelMap, Clock, DeckRef, ExecutionProfile, JobHandle, JobSpec, JobState,
    JobStatus, OutputMapping, RawResultRef, SimulationCase, SolverCapabilities, SolverComponents,
    _cached_mesh_fingerprint,
)
from ap_pkg_matfit.domain import dupont_calc, dupont_case, dupont_shear_calc, dupont_shear_case
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.ball_array import plan_of
from ap_pkg_matfit.domain.chit_geometry import contact_block
from ap_pkg_matfit.domain.chit_spec import ChitBlock, RigRecipe
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.dupont_spec import DupontSpec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, content_hash, sha256_bytes, to_jsonable
from ap_pkg_matfit.domain.materials import PARAM_UNITS, MaterialState, static_field_hash
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimen_load import SPECIMEN, LoadLine
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_case import curve_of, laws_of, load_of, require_valid
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.domain.tape_plan import TapeLoad
from ap_pkg_matfit.domain.tape_static import TapeCoupon, TapeStaticJig, build_assembly
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import IMPACTOR_PRESETS

from ..files.project_files import LocalProjectFiles

SOLVER_REF = "mock@1"
MODEL_REF = "plastic_erosion@1"
_CHANNELS = ("punch_force", "punch_displacement", "contact_force", "impactor_displacement")
_DUPONT_POINTS = 1001                # 테이프 고속 응답의 점 수


@dataclass(frozen=True, slots=True)
class MockOptions:
    fail_jobs: tuple[tuple[str, ErrorCode], ...] = ()   # job_id 부분문자열 → 주입 오류
    license_busy_polls: int = 0                         # 처음 n회 submit을 LICENSE_UNAVAILABLE
    crash_after_jobs: int | None = None                 # n번째 결과 기록 뒤(다음 submit에서) InjectedCrash
    on_submit: Callable[[str], None] | None = None      # 테스트 훅(취소 등)


class InjectedCrash(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SimulationResultPayload:
    case_id: str
    curves: tuple[tuple[str, str, tuple[float, ...], tuple[float, ...]], ...]   # (이름, x_kind, x, y)


# ---------------------------------------------------------------- 응답 모델 (순수)

def _deck_payload(case: SimulationCase, recipe: RigRecipe | dict | None = None) -> dict:
    """덱 payload. `geometry`의 `chit`·`tape`·`dupont`·`dupont_shear`가 있을 때만 같은 이름의 키를 더한다(기존 payload 바이트 불변).
    chit의 `spec`(ChitSpec dict)·`rig_has_mesh`는 시험 레시피에서 온다(없으면 None)."""
    payload = _base_payload(case)
    g = case.geometry
    if g.chit is not None:
        rec = to_jsonable(recipe) if recipe is not None else {}
        assert isinstance(rec, dict)
        if rec and rec.get("recipe_hash") != case.case.test_recipe_hash:
            raise MatfitError(ErrorCode.HASH_MISMATCH,
                              f"시험 레시피가 확정 당시와 다릅니다: {rec.get('recipe_hash')!r} != {case.case.test_recipe_hash!r}")
        payload["chit"] = to_jsonable({
            "asm": g.chit, "recipe_hash": case.case.test_recipe_hash,
            "rig_has_mesh": rec.get("rig_has_mesh"), "spec": rec.get("chit"),
        })
        imp = (rec.get("package") or {}).get("imported") if rec.get("package") else None
        if imp:     # 단계 9: 가져온 패키지(적층 payload 바이트는 그대로)
            links = {lk["pid"]: lk for lk in imp["links"]}
            payload["chit"]["imported"] = to_jsonable({
                "height_mm": imp["height_mm"],
                "parts": [{"pid": p["pid"], "volume_mm3": p["volume_mm3"], "mode": links[p["pid"]]["mode"],
                           "material": links[p["pid"]]["material"], "keep_e": p["keep_e"],
                           "keep_pr": p["keep_pr"]} for p in imp["parts"]],
            })
    if g.tape is not None:
        arm, law = laws_of(g.tape, _fields_by_material(payload))
        require_valid(g.tape, law)          # 실제 덱 작성기와 같이 덱을 쓰기 전에 NUMERICAL_FAILURE
        load = load_of(g.tape, arm, case.setup.load.velocity_mm_s, case.setup.load.end_time_s)
        payload["tape"] = to_jsonable({"coupon": g.tape.coupon, "jig": g.tape.jig, "load": load})
    for name, asm in (("dupont", g.dupont), ("dupont_shear", g.dupont_shear)):
        if asm is not None:
            dupont_case.laws_of(asm.frame, _fields_by_material(payload))       # 위와 같은 까닭으로 먼저 본다
            payload[name] = to_jsonable({"frame": asm.frame, "spec": asm.spec})
    if g.compression is not None:
        return _compression_payload(case, payload)
    return payload


def _fields_by_material(d: dict) -> dict[str, dict[str, float]]:
    return {m["material"]: dict(m["fields"]) for m in d["material"]["materials"]}


def _base_payload(case: SimulationCase) -> dict:
    static_hash = None
    if case.locked_keys:
        params = case.material.parameters
        units = {k: PARAM_UNITS[k.partition(".")[2]] for k in case.locked_keys
                 if k.partition(".")[2] in PARAM_UNITS}
        static_hash = static_field_hash(params, case.locked_keys, case.material.model_id,
                                        case.material.schema_version, units)
    g = case.geometry
    geo_d: dict = {"layers": g.layers, "layer_z": g.layer_z, "length_mm": g.length_mm,
                   "width_mm": g.width_mm, "flexure": g.flexure}
    if g.blocks:   # 다단 블록(단계 16): 블록 없는 payload 바이트는 그대로
        punches = [j.center_x for j in g.jigs if j.role == "punch"]
        geo_d["blocks"] = g.blocks
        geo_d["section_x"] = sum(punches) / len(punches) if punches else float(g.span_offset_mm)
    return to_jsonable({
        "solver_ref": SOLVER_REF, "case": case.case, "setup": case.setup,
        "geometry": geo_d,
        "mesh_fingerprint": _cached_mesh_fingerprint(case.mesh), "material": _material_payload(case.material),
        "card_context": case.card_context, "locked_keys": case.locked_keys,
        "lock_static_hash": case.lock_static_hash, "static_hash": static_hash,
    })  # type: ignore[return-value]


def _raw_fields(card) -> dict[str, float]:  # noqa: ANN001 - RawMaterialCard
    """원본 재료카드(단계 18)의 Mock 물성: hint의 e(필수)·pr·ro."""
    hint = dict(card.hint)
    if not hint.get("e"):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"원본 카드 {card.name or card.card_id}: 시험용 가상 솔버용 E 없음")
    return {k: float(hint[k]) for k in ("e", "pr", "ro") if k in hint}


def _material_payload(state: MaterialState) -> object:
    """덱 payload의 재료: 원본 카드가 있으면 그 재료를 hint 물성으로 materials에 더한다(없으면 예전 바이트 그대로)."""
    d = to_jsonable(state)
    if not state.raw_cards:
        return d
    assert isinstance(d, dict)
    extra = [{"material": c.material, "fields": sorted(_raw_fields(c).items())} for c in state.raw_cards]
    d["materials"] = sorted(list(d["materials"]) + extra, key=lambda m: m["material"])
    return d


_SECTION_EPS = 1e-6   # 블록 단면 EI: 가압선 x ± ε 두 단면의 평균(형제 블록 경계에서 폭을 두 번 세지 않음)


def _block_section_ei(d: dict) -> float:
    """다단 블록 EI: 가압선(x = section_x, 4점은 중앙) 단면을 지나는 블록들의 층 사각형(폭 = 블록 y폭, z 범위, E)으로
    변환단면 중립축을 잡아 계산한다(계약 stage16 §6). 블록 소속은 x 범위의 열린 구간으로 보고,
    EI = (EI(x − ε) + EI(x + ε)) / 2, ε = 1e-6 mm(보완 12-14)."""
    x = float(d["geometry"]["section_x"])
    return 0.5 * (_block_ei_at(d, x - _SECTION_EPS) + _block_ei_at(d, x + _SECTION_EPS))


def _block_ei_at(d: dict, x: float) -> float:
    """오버몰드(단계 34): 몰딩 층에서 그 단면을 지나는 안쪽 블록 자리를 뺀다(폭이 음수인 조각). 그래서 단면이 n자가 된다."""
    fields = {m["material"]: dict(m["fields"]) for m in d["material"]["materials"]}
    parts = []
    cut = [b for b in d["geometry"]["blocks"] if float(b["x0"]) < x < float(b["x1"])]
    for b in cut:
        w = float(b["y1"]) - float(b["y0"])
        z = b["layer_z"]
        holes = [(float(c["y1"]) - float(c["y0"]), float(c["layer_z"][0]), float(c["layer_z"][-1]))
                 for c in cut if "mold" in c and c["mold"] == b["index"]]
        for i, la in enumerate(b["layers"]):
            f = fields.get(la["material"])
            if f is None or "e" not in f:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"층 재료 {la['material']}의 e가 없다")
            t = float(z[i + 1]) - float(z[i])
            if b.get("balls"):                 # 볼 배열: 볼끼리 떨어져 있어 옆 방향 강성이 거의 없다
                area = w * (float(b["x1"]) - float(b["x0"]))
                parts.append((plan_of(b["balls"]).as_layer(float(f["e"]), area).e_plane, w, t, 0.5 * (float(z[i]) + float(z[i + 1]))))
                continue
            parts.append((float(f["e"]), w, t, 0.5 * (float(z[i]) + float(z[i + 1]))))
            for wh, h0, h1 in holes:
                z0, z1 = max(h0, float(z[i])), min(h1, float(z[i + 1]))
                if z1 > z0:
                    parts.append((float(f["e"]), -wh, z1 - z0, 0.5 * (z0 + z1)))
    if not parts:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"가압선 x={x:g}을 지나는 블록이 없다")
    ea = sum(e * w * t for e, w, t, _ in parts)
    zn = sum(e * w * t * zc for e, w, t, zc in parts) / ea
    return sum(e * (w * t**3 / 12.0 + w * t * (zc - zn) ** 2) for e, w, t, zc in parts)


def _bending_ei(d: dict) -> float:
    if "blocks" in d["geometry"]:
        return _block_section_ei(d)
    fields = {m["material"]: dict(m["fields"]) for m in d["material"]["materials"]}
    b = float(d["geometry"]["width_mm"])
    z = d["geometry"]["layer_z"]
    ea = es = 0.0
    parts = []
    for i, la in enumerate(d["geometry"]["layers"]):
        f = fields.get(la["material"])
        if f is None or "e" not in f:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"층 재료 {la['material']}의 e가 없다")
        t = float(la["thickness_mm"])
        zc = 0.5 * (z[i] + z[i + 1])
        parts.append((f["e"], t, zc))
        ea += f["e"] * b * t
        es += f["e"] * b * t * zc
    zn = es / ea
    return sum(e * (b * t**3 / 12.0 + b * t * (zc - zn) ** 2) for e, t, zc in parts)


def _impactor_stiffness(setup: dict) -> float | None:
    """변형체 임팩터의 직렬 스프링 k_i = E_imp · R (N/mm, 시험용 대리식). 강체·None이면 None."""
    imp = setup.get("impactor")
    if not imp or imp.get("material", "rigid") == "rigid":
        return None
    e = imp.get("e_mpa")
    if e is None:
        e = IMPACTOR_PRESETS[imp["material"]][0]
    return float(e) * float(setup["jig"]["punch_radius_mm"])


def _failure_strains(fields: Iterable[dict]) -> list[float]:
    """재료마다 깨지는 변형률: 파단변형률(MXEPS)과, 소성이 없는 재료의 인장 파단응력(SIGP1)을 탄성계수로 나눈 값."""
    out = []
    for f in fields:
        if f.get("mxeps", 0) > 0:
            out.append(f["mxeps"])
        if f.get("sigp1", 0) > 0 and "sigy" not in f:
            out.append(f["sigp1"] / f["e"])
    return out


def _respond(d: dict) -> SimulationResultPayload:
    if "compression" in d:
        return _respond_compression(d)
    if "tape" in d:
        return _respond_tape(d)
    if "dupont" in d or "dupont_shear" in d:
        return _respond_dupont(d)
    setup = d["setup"]
    kind = setup["jig"]["kind"]
    if kind == "chit_impact":
        return _respond_chit(d)
    flex = d["geometry"]["flexure"]
    span = float(flex["span_mm"])
    h = float(d["geometry"]["layer_z"][-1])
    if "blocks" in d["geometry"]:       # 블록 PKG: layer_z는 블록 1 경계라 총 높이는 flexure 두께
        h = float(flex["thickness_mm"])
    b = float(d["geometry"]["width_mm"])
    ei = _bending_ei(d)
    if kind == "four_point":
        a = (span - float(flex["load_span_mm"])) / 2.0
        k = 48.0 * ei / (span**3 * (3.0 * a / span - 4.0 * a**3 / span**3))
        lever = span - float(flex["load_span_mm"])
    else:
        k = 48.0 * ei / span**3
        lever = span
    fields = [dict(m["fields"]) for m in d["material"]["materials"]]
    strains = _failure_strains(fields)
    d_fail = min(strains) * span**2 / (6.0 * h) if strains else math.inf
    load = setup["load"]
    v = float(load["velocity_mm_s"])
    if kind != "compact_impact":
        d_end = v * float(load["end_time_s"])
        x = np.linspace(0.0, d_end, 101)
        y = k * x * (1.0 - 0.05 * (x / d_end) ** 2)
        yielding = [f for f in fields if "sigy" in f]
        if yielding:
            f0 = min(yielding, key=lambda f: f["sigy"])
            fy = f0["sigy"] * 2.0 * b * h**2 / (3.0 * lever)
            dy = fy / k
            if dy < d_end:
                fdy = k * dy * (1.0 - 0.05 * (dy / d_end) ** 2)
                slope = k * f0.get("etan", 0.0) / f0["e"]
                y = np.where(x > dy, fdy + slope * (x - dy), y)
        y = np.where(x > d_fail, 0.0, y)
        return SimulationResultPayload(d["case"]["case_id"], (
            ("force_displacement", "displacement", tuple(x.tolist()), tuple(y.tolist())),))
    m = float(load["impactor_mass_t"])
    k_i = _impactor_stiffness(setup)
    if k_i is not None:
        k = 1.0 / (1.0 / k + 1.0 / k_i)
    return _half_sine(d["case"]["case_id"], k, m, v, d_fail)


def _respond_tape(d: dict) -> SimulationResultPayload:
    """DCB·ENF: 1차원 계산기의 하중–변위. 반폭 모델처럼 하중은 절반이다(`_TAPE_MAPPING`이 2를 곱한다)."""
    tape = d["tape"]
    asm = build_assembly(decode(TapeCoupon, tape["coupon"]), decode(TapeStaticJig, tape["jig"]))
    arm, law = laws_of(asm, _fields_by_material(d))
    curve = curve_of(asm, arm, law, decode(TapeLoad, tape["load"]))
    if not curve.converged:
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, "빠른 계산기가 이 재료 값의 하중–변위를 풀지 못했습니다 — 최대 응력이나 강성 계수가 "
                                                       "너무 크지 않은지 확인하세요")
    return SimulationResultPayload(d["case"]["case_id"], (
        ("force_displacement", "displacement", tuple(curve.displacement.tolist()), tuple((curve.force / 2.0).tolist())),))


def _respond_dupont(d: dict) -> SimulationResultPayload:
    """그 방향의 듀폰 지그 빠른 계산기. 속도 항은 재료 필드에 있을 때만 걸린다(정적 단계의 필드에는 없다)."""
    asm, load = d.get("dupont") or d["dupont_shear"], d["setup"]["load"]
    frame, spec = decode(TapeFrame, asm["frame"]), decode(DupontSpec, asm["spec"])
    panel, law = dupont_case.laws_of(frame, _fields_by_material(d))
    end = float(load["end_time_s"])
    hit = float(load["velocity_mm_s"]), float(load["impactor_mass_t"]), end
    if "dupont" in d:
        curve = dupont_calc.simulate(dupont_case.case_of(frame, spec, panel, *hit), law.mode1, rated=True)
    else:
        curve = dupont_shear_calc.simulate(dupont_shear_case.case_of(frame, spec, panel, law.mode1, *hit), law.mode2, rated=True)
    t = np.linspace(0.0, end, _DUPONT_POINTS)
    force, moved = np.interp(t, curve.time, curve.force).tolist(), np.interp(t, curve.time, curve.tip_x)
    going = int(moved.argmax()) + 1                  # 팁이 되돌아오기 전까지(실제 결과 판독과 같다)
    return SimulationResultPayload(d["case"]["case_id"], (
        ("force_displacement", AxisKind.DISPLACEMENT.value, tuple(moved[:going].tolist()), tuple(force[:going])),
        ("force_time", AxisKind.TIME.value, tuple(t.tolist()), tuple(force))))


def _half_sine(case_id: str, k: float, m: float, v: float, d_fail: float) -> SimulationResultPayload:
    """질량 m·초속 v가 선형 스프링 k에 부딪는 반정현 F–t·F–δ. 변위 d_fail에서 힘 0(파손)."""
    w = math.sqrt(k / m)
    t = np.linspace(0.0, math.pi / w, 201)
    force = m * v * w * np.sin(w * t)
    disp = (v / w) * np.sin(w * t)
    if v / w > d_fail:
        t_fail = math.asin(d_fail * w / v) / w
        force = np.where(t > t_fail, 0.0, force)
    return SimulationResultPayload(case_id, (
        ("force_time", "time", tuple(t.tolist()), tuple(force.tolist())),
        ("force_displacement", "displacement", tuple(disp[:101].tolist()), tuple(force[:101].tolist())),
    ))


def _tip_elastic(mat: dict | None) -> tuple[float, float] | None:
    """팁 재질(ImpactorSpec dict) → (E, ν). 강체·None이면 None(순응도 0)."""
    if not mat or mat.get("material", "rigid") == "rigid":
        return None
    e0, nu0 = IMPACTOR_PRESETS.get(mat["material"], (None, None))
    e = mat.get("e_mpa") if mat.get("e_mpa") is not None else e0
    nu = mat.get("nu") if mat.get("nu") is not None else nu0
    if e is None or nu is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"팁 재질 E·ν를 정할 수 없다: {mat!r}")
    return float(e), float(nu)


def _span(box: dict, i: int) -> float:
    return float(box["hi"][i]) - float(box["lo"][i])


def _chit_blocks(asm: dict) -> list[ChitBlock]:
    return [ChitBlock(b["name"], int(b["index"]), int(b["on_block"]), float(b["a0"]), float(b["a1"]), float(b["b0"]),
                      float(b["b1"]), int(b["first_layer"]), tuple(float(v) for v in b["layer_n"]), int(b.get("mold", -1)),
                      plan_of(b["balls"]) if b.get("balls") else None)
            for b in asm.get("blocks") or ()]


def _mold_compliance(blocks: list[ChitBlock], m: int, layers: list[dict], layer_e) -> float:  # noqa: ANN001
    """오버몰드 묶음의 두께 방향 유연도 Σ t/(ΣE·A)(단계 34): 층 경계마다 자른 판에서 몰딩과 안쪽 블록을 병렬로 본다."""
    group = [blocks[m], *(b for b in blocks if b.mold == m)]

    def spans(b: ChitBlock) -> list[tuple[float, float, float]]:
        n = b.layer_n
        return [(min(n[j], n[j + 1]), max(n[j], n[j + 1]), layer_e(layers[b.first_layer + j])) for j in range(len(n) - 1)]

    area = {b.index: (b.a1 - b.a0) * (b.b1 - b.b0) for b in group}
    cuts = sorted({v for b in group for v in b.layer_n})
    out = 0.0
    for lo, hi in zip(cuts[:-1], cuts[1:]):
        if hi - lo <= 1e-9:
            continue
        mid = 0.5 * (lo + hi)
        inner = [(area[b.index], e) for b in group[1:] for n0, n1, e in spans(b) if n0 < mid < n1]
        rest = area[m] - sum(a for a, _ in inner)
        ea = sum(a * e for a, e in inner) + sum(rest * e for n0, n1, e in spans(group[0]) if n0 < mid < n1)
        out += (hi - lo) / ea
    return out


def _chit_block_ei(d: dict, blocks: list[ChitBlock], layers: list[dict], center_a: float) -> float:
    """블록 PKG CHIT 굽힘 PKG EI(계약 stage16b §6): 팁 축 a 단면, PR A `_block_ei_at`(열린 구간)으로
    EI = (EI(a − ε) + EI(a + ε)) / 2. 정준 (a, b, n)을 PR A 굽힘 좌표 (x, y, z)로 넘긴다.
    단면 a는 먼저 블록 0 a 범위 [a0 + 2ε, a1 − 2ε]로 자른다: 전면 타점이 블록 0 경계이거나 후면 타점이 PKG 밖이어도
    두 단면이 늘 PKG를 지나 한쪽 EI가 0이 되지 않는다(블록 1개 PKG는 호출부가 블록 없는 식을 그대로 쓴다)."""
    b0 = blocks[0]
    lo, hi = b0.a0 + 2.0 * _SECTION_EPS, b0.a1 - 2.0 * _SECTION_EPS
    a = min(max(float(center_a), lo), hi) if lo <= hi else 0.5 * (b0.a0 + b0.a1)
    geo = []
    for b in blocks:
        n = list(b.layer_n)
        mats = [{"material": layers[b.first_layer + j]["material"]} for j in range(len(n) - 1)]
        if n[-1] < n[0]:            # 후면: n이 바깥쪽으로 줄어든다 → 아래→위 순으로 뒤집는다
            n, mats = n[::-1], mats[::-1]
        geo.append({"x0": b.a0, "x1": b.a1, "y0": b.b0, "y1": b.b1, "layer_z": n, "layers": mats, "index": b.index,
                    "mold": b.mold, "balls": to_jsonable(b.balls)})
    dd = {"material": d["material"], "geometry": {"blocks": geo}}
    return 0.5 * (_block_ei_at(dd, a - _SECTION_EPS) + _block_ei_at(dd, a + _SECTION_EPS))


def _block_fail_height(blocks: list[ChitBlock], h0: float, path: list[int], bending: bool) -> float:
    """블록 PKG 파손 변위 높이 h(계약 stage16b §6). h0 = 블록 0 높이(덱 geometry.layer_z[-1] — 블록이 1개면 블록 없는
    식과 같은 값). 블록 k의 스택 높이 = h0 + 경로(k → on_block → … → 1) 블록 두께 합.
    굽힘형 = 최대 스택 높이(= package_height). 압축형 = 전면은 접촉 블록 경로 높이, 후면(경로 없음)은 홈 바닥에 닿는
    가장 높은 블록이 하중 경로라 최대 스택 높이."""
    def stack(k: int) -> float:
        h = h0
        while k > 0:
            b = blocks[k]
            h += abs(b.layer_n[-1] - b.layer_n[0])
            k = b.on_block
        return h

    if bending or not path:
        return max(stack(k) for k in range(len(blocks)))
    return stack(path[0])


def _respond_chit(d: dict) -> SimulationResultPayload:
    """CHIT 닫힌 식 대리 모델(계약 Q3). 접촉(Hertz형 k_c = 2·E*·a)과 보드(압축 직렬 / 굽힘 48EI/S³)의 직렬 스프링에
    질량·초속을 주어 반정현 F–t를 만든다. 정준 좌표 (n, a, b) = 상자 lo/hi 인덱스 (0, 1, 2)."""
    chit = d.get("chit") or {}
    asm, spec = chit.get("asm"), chit.get("spec")
    if asm is None or spec is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "chit 조립 형상 또는 시험 레시피 사양(spec)이 덱에 없다")
    fields = {m["material"]: dict(m["fields"]) for m in d["material"]["materials"]}
    boxes = asm["boxes"]
    layers = [b for b in boxes if b["role"] == "layer"]
    boards = [b for b in boxes if b["role"] == "board"]
    fixtures = sorted((b for b in boxes if b["role"] == "fixture"),
                      key=lambda b: float(b["lo"][1]) + float(b["hi"][1]))
    rig_board = asm.get("rig_board")
    if rig_board is not None and not boards and not fixtures:
        boards = [rig_board]            # 시험기 PCB·지그 사용이나 직접 부착: 받침은 강체로 본다
    elif not layers or len(boards) != 1 or not fixtures:
        raise MatfitError(ErrorCode.INVALID_INPUT, "chit 조립에 층·PCB·고정구 상자가 모두 있어야 한다")
    if not layers:
        raise MatfitError(ErrorCode.INVALID_INPUT, "chit 조립에 층 상자가 없다")

    imported = chit.get("imported")
    eff: tuple[float, float] | None = None
    if imported:
        # 단계 9 대리 모델: 부피 가중 등가 E·ν(link = 후보 재료 e, keep = 원본 E, 없으면 1e4 MPa)
        num_e = num_nu = vol = 0.0
        for p in imported["parts"]:
            v = abs(float(p["volume_mm3"]))
            if p["mode"] == "link":
                f = fields.get(p["material"])
                if f is None or "e" not in f:
                    raise MatfitError(ErrorCode.INVALID_INPUT, f"연결 재료 {p['material']}의 e가 없다")
                e_i, nu_i = float(f["e"]), float(f.get("pr", 0.3))
            else:
                e_i = float(p["keep_e"]) if p.get("keep_e") else 1.0e4
                nu_i = float(p["keep_pr"]) if p.get("keep_pr") is not None else 0.3
            num_e += v * e_i
            num_nu += v * nu_i
            vol += v
        if vol <= 0:
            raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 패키지 부피가 0이다")
        eff = (num_e / vol, num_nu / vol)

    def layer_mat(b: dict) -> tuple[float, float]:
        """층의 두께 방향 (E, ν). 볼층 등가는 옆 방향 E(`e`)와 다르다(`ec`)."""
        if eff is not None:
            return eff
        f = fields.get(b["material"])
        if f is None or "e" not in f:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"층 재료 {b['material']}의 e가 없다")
        return float(f.get("ec", f["e"])), float(f.get("pr", 0.3))

    load_type, side = spec["load_type"], spec["side"]
    direct = load_type == "direct"      # 직접 부착: PCB가 없고 앞뒤 어느 쪽이든 팁이 패키지를 친다(붙임·접촉만은 구별하지 않는다)
    on_pkg = side == "front" or direct
    pcb_box = boards[0]
    e_pcb, nu_pcb = float(spec["pcb"]["material"]["e_mpa"]), float(spec["pcb"]["material"]["nu"])
    t_pcb = _span(pcb_box, 0)
    tip = asm["tip"]
    blocks = _chit_blocks(asm)          # 다단 블록(단계 16 PR B). 없으면 아래 식 그대로
    path: list[int] = []                # 전면 하중 경로: 접촉 블록 c → on_block → … → 0(몰딩 안 블록이면 몰딩부터)
    molds = {b.mold for b in blocks if b.mold >= 0}
    if blocks and direct and side == "rear":     # 뒤집어 놓음: 블록 0 밑면 → … → 충격면에 닿는 가장 높은 블록
        k = min(range(len(blocks)), key=lambda i: min(blocks[i].layer_n))
        if blocks[k].mold >= 0:
            k = blocks[k].mold
        while k >= 0:
            path.append(k)
            k = blocks[k].on_block
    elif blocks and side == "front":
        best = contact_block(blocks, float(tip["center_a"]), float(tip["center_b"]), float(tip["diameter"]),
                             None if tip["cap_radius"] is None else float(tip["cap_radius"]),
                             (float(tip.get("pin_diameter", 0.0)), float(tip.get("pin_length", 0.0))))
        touch = k = best[0] if best is not None else 0
        if blocks[k].mold >= 0:
            k = blocks[k].mold
        while k >= 0:
            path.append(k)
            k = blocks[k].on_block
    # 접촉 강성: 대상면 재료와 팁의 유효 탄성률
    if direct and side == "rear":
        e_s, nu_s = layer_mat(max(layers, key=lambda b: float(b["hi"][0])))   # 뒤집힌 밑면 층(팁 쪽)
    elif side == "front" and blocks:
        c = blocks[touch]
        e_s, nu_s = layer_mat(layers[c.first_layer + len(c.layer_n) - 2])       # 접촉 블록의 끝 층(팁 쪽)
    elif side == "front":
        e_s, nu_s = layer_mat(max(layers, key=lambda b: float(b["hi"][0])))   # 최상층(팁 쪽, n 최대)
    else:
        e_s, nu_s = e_pcb, nu_pcb
    inv_e = (1.0 - nu_s**2) / e_s
    tip_el = _tip_elastic(spec["tip"]["material"])
    if tip_el is not None:
        inv_e += (1.0 - tip_el[1] ** 2) / tip_el[0]
    r_tip = float(tip.get("pin_diameter") or tip["diameter"]) / 2.0     # 돌출 핀형은 핀 끝이 닿는다
    a_c = r_tip if tip["cap_radius"] is None else min(r_tip, math.sqrt(float(tip["cap_radius"]) * 0.01))
    k_c = 2.0 * a_c / inv_e
    # 보드 강성
    h = float(d["geometry"]["layer_z"][-1])     # 파손 변위 높이(블록 PKG는 블록 0 높이 → 아래 분기에서 §6 규칙)
    strains = _failure_strains(fields.values())
    if load_type == "compression" or not fixtures:
        comp = 0.0 if direct else t_pcb / e_pcb
        if fixtures:
            comp += _span(fixtures[0], 0) / float(spec["plate"]["material"]["e_mpa"])
        if on_pkg and blocks:           # PCB·고정구 항(블록 0 면적) + 경로 블록 층들의 직렬 t/(E·A_b)
            a0 = (blocks[0].a1 - blocks[0].a0) * (blocks[0].b1 - blocks[0].b0)
            flex = comp / a0
            for k in path:
                b = blocks[k]
                if k in molds:
                    flex += _mold_compliance(blocks, k, layers, lambda box: layer_mat(box)[0])
                    continue
                ab = (b.a1 - b.a0) * (b.b1 - b.b0)
                if b.balls is not None:
                    box = layers[b.first_layer]
                    flex += _span(box, 0) / (b.balls.as_layer(layer_mat(box)[0], ab).e_thick * ab)
                    continue
                flex += sum(_span(layers[i], 0) / (layer_mat(layers[i])[0] * ab)
                            for i in range(b.first_layer, b.first_layer + len(b.layer_n) - 1))
            k_b = 1.0 / flex
        else:
            if on_pkg:
                area = _span(layers[0], 1) * _span(layers[0], 2)
                comp += sum(_span(b, 0) / layer_mat(b)[0] for b in layers)
            else:
                area = math.pi * a_c**2
            k_b = area / comp
        if blocks:                      # 압축형: 접촉 블록 → 블록 0 경로 높이(후면은 가장 높은 블록)
            h = _block_fail_height(blocks, h, path, False)
        d_fail = min(strains) * h if strains else math.inf
    else:
        if len(fixtures) < 2:
            raise MatfitError(ErrorCode.INVALID_INPUT, "bending chit에는 지지 상자 2개가 필요하다")
        s_in = float(fixtures[-1]["lo"][1]) - float(fixtures[0]["hi"][1])
        if not s_in > 0:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"지지 안쪽 간격이 양수가 아니다: {s_in!r}")
        if eff is not None:
            ei_pkg = eff[0] * float(d["geometry"]["width_mm"]) * h**3 / 12.0
        elif len(blocks) > 1:           # 팁 축 a 단면(블록 0 a 범위로 자름, 열린 구간 a ± ε 평균)
            ei_pkg = _chit_block_ei(d, blocks, layers, float(tip["center_a"]))
        else:                           # 블록 없음·블록 1개(layers = 블록 0 = 전체 층): 지금 식 그대로
            ei_pkg = _bending_ei(d)
        if blocks:                      # 굽힘형: package_height
            h = _block_fail_height(blocks, h, path, True)
        ei = e_pcb * _span(pcb_box, 2) * t_pcb**3 / 12.0 + ei_pkg
        k_b = 48.0 * ei / s_in**3
        d_fail = min(strains) * s_in**2 / (6.0 * h) if strains else math.inf
    k = 1.0 / (1.0 / k_c + 1.0 / k_b)
    load = d["setup"]["load"]
    return _half_sine(d["case"]["case_id"], k, float(load["impactor_mass_t"]), float(load["velocity_mm_s"]),
                      d_fail)


def mock_response(case: SimulationCase, recipe: RigRecipe | dict | None = None) -> SimulationResultPayload:
    """이 케이스의 결과로 읽히는 곡선(출력 정의의 배율까지 곱한 값). `impact.chit@1`은 `recipe`(RigRecipe 또는 그 JSON dict)가
    있어야 응답을 만든다."""
    out, mapping = _respond(_deck_payload(case, recipe)), _case_mapping(case)
    return SimulationResultPayload(out.case_id, tuple(
        (name, xk, x, tuple(_scaled(mapping, name, np.array(y)).tolist())) for name, xk, x, y in out.curves))


def payload_curves(payload: SimulationResultPayload, synthetic: bool = False) -> dict[str, CurveSeries]:
    out = {}
    for name, xk, x, y in payload.curves:
        kind = AxisKind(xk)
        out[name] = CurveSeries(np.array(x), np.array(y), kind, AxisKind.FORCE,
                                U.TIME if kind == AxisKind.TIME else U.LENGTH, U.FORCE, source_sha256=None,
                                synthetic=synthetic, label=name)
    return out


# ---------------------------------------------------------------- 구성 요소

class MockMaterialEncoder:  # MaterialEncoder
    model_ref = MODEL_REF
    encoder_version = "mock-json/1"

    def encode(self, state: MaterialState, ctx: CardContext) -> CardBundle:
        U.require_unit_system(ctx.unit_system)
        U.require_unit_system(state.unit_system)
        mids = dict(ctx.mid_map)
        lo, hi = ctx.mid_range
        if len(set(mids.values())) != len(mids) or any(not (lo <= v <= hi) for v in mids.values()):
            raise MatfitError(ErrorCode.CARD_INVALID, "MID 중복 또는 범위 밖")
        mats = [m for m in state.materials if m.material in mids]   # 패키지에 없는 재료는 쓰지 않는다
        raws = [c for c in state.raw_cards if c.material in mids]   # 원본 재료카드(단계 18): hint.e로 계산
        missing = sorted(set(mids) - {m.material for m in mats} - {c.material for c in raws})
        if missing:
            raise MatfitError(ErrorCode.CARD_INVALID, f"층 재료의 물성 없음: {missing}")
        entries = [{"mid": mids[m.material], "title": ctx.title_prefix + m.material,
                    "fields": dict(m.fields)} for m in mats]
        if raws:
            entries = sorted(entries + [{"mid": mids[c.material], "title": ctx.title_prefix + c.material,
                                         "fields": _raw_fields(c), "raw_card": c.card_id} for c in raws],
                             key=lambda e: str(e["title"]))
        text = canonical_json({
            "model": state.model_id, "schema_version": state.schema_version, "unit_system": state.unit_system,
            "materials": entries,
        }).decode("utf-8")
        used = tuple(sorted([(m.material, mids[m.material]) for m in mats]
                            + [(c.material, mids[c.material]) for c in raws]))
        return CardBundle(self.model_ref, self.encoder_version, text, used, sha256_bytes(text.encode("utf-8")))


def _mapping(kind: str) -> OutputMapping:
    """지그 종류의 설명서 x 축이 시간이면(소형충격·CHIT·충격 압축) 충격 채널과 F–t·F–δ, 아니면 굽힘 채널과 F–δ."""
    described = TEST_KINDS.by_jig_kind(kind)
    if described is not None and described.x_axis == "time":
        return OutputMapping(
            (ChannelMap("contact_force", "mock", 0, "z"), ChannelMap("impactor_displacement", "mock", 0, "z")),
            (("force_time", "time", "contact_force"),
             ("force_displacement", "impactor_displacement", "contact_force")))
    return OutputMapping(
        (ChannelMap("punch_force", "mock", 0, "z"), ChannelMap("punch_displacement", "mock", 0, "z")),
        (("force_displacement", "punch_displacement", "punch_force"),))


# 테이프 정적 시험: 결과 파일의 하중은 반폭 모델 값이라 2를 곱한다(실제 덱의 `tape_deck.output_mapping`과 같은 뜻)
_TAPE_MAPPING = OutputMapping(
    (ChannelMap("punch_force", "mock", 0, "z", scale=2.0), ChannelMap("punch_displacement", "mock", 0, "z")),
    (("force_displacement", "punch_displacement", "punch_force"),))


def _case_mapping(case: SimulationCase) -> OutputMapping:
    if case.geometry.tape is not None:
        return _TAPE_MAPPING
    fast = case.geometry.dupont or case.geometry.dupont_shear                  # 고속 시험의 채널은 소형충격과 같다
    return _mapping("chit_impact" if fast is not None else case.setup.jig.kind)


def _scaled(mapping: OutputMapping, curve: str, force: np.ndarray) -> np.ndarray:
    """결과 파일의 하중에 그 곡선 하중 채널의 배율을 곱한다."""
    channel = next(y for name, _x, y in mapping.curves if name == curve)
    return force * next(c.scale for c in mapping.channels if c.channel == channel)


class MockDeckBuilder:  # DeckBuilder
    def __init__(self, files: LocalProjectFiles, encoder: MockMaterialEncoder) -> None:
        self._files = files
        self._encoder = encoder

    def build(self, case: SimulationCase, request, target: WorkspaceRef) -> DeckRef:
        U.require_unit_system(case.card_context.unit_system)
        if not case.mesh.ok:
            raise MatfitError(ErrorCode.MESH_INVALID, "메쉬 검사 실패 모델로 덱을 만들 수 없다")
        payload = _deck_payload(case, self._recipe(case))
        if case.lock_static_hash is not None and payload["static_hash"] != case.lock_static_hash:
            raise MatfitError(ErrorCode.LOCK_MISMATCH, "덱의 정적 값이 확정값과 다릅니다")
        payload["output_request"] = to_jsonable(request)
        bundle = self._encoder.encode(case.material, case.card_context)
        mat = self._files.write_json_atomic(f"{target.path}/material.json", bundle, kind="mock_material")
        main = self._files.write_json_atomic(f"{target.path}/deck.json", payload, kind="mock_deck")
        return DeckRef(main, (mat,), _case_mapping(case), content_hash(payload))

    def _recipe(self, case: SimulationCase) -> dict | None:
        """chit 케이스의 확정 시험 레시피 스냅샷 `test_recipes/<id>/<hash12>/recipe.json`(dict). 그 외 None."""
        if case.geometry.chit is None:
            return None
        rid, rhash = case.case.test_recipe_id, case.case.test_recipe_hash
        if not rid or not rhash:
            raise MatfitError(ErrorCode.INVALID_INPUT, "impact.chit@1 케이스에 시험 레시피 고정이 없다")
        rel = f"test_recipes/{rid}/{rhash[:12]}/recipe.json"
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"확정 시험 레시피 없음: {rel}")
        return json.loads(self._files.read_bytes(rel))


@dataclass
class _MockState:
    submitted: int = 0
    finished_polls: int = 0
    busy_left: int = 0
    crashed: bool = False
    statuses: dict[str, JobStatus] = field(default_factory=dict)


class MockExecutor:  # JobExecutor
    def __init__(self, files: LocalProjectFiles, options: MockOptions, state: _MockState, clock: Clock | None) -> None:
        self._files = files
        self._opt = options
        self._st = state
        self._clock = clock

    @staticmethod
    def _log_path(workdir: str) -> str:
        parts = workdir.split("/")
        if len(parts) >= 2 and parts[0] == "runs":
            return f"runs/{parts[1]}/mock_submissions.jsonl"
        return "/".join(parts[:-1] + ["mock_submissions.jsonl"]) if len(parts) > 1 else "mock_submissions.jsonl"

    def submit(self, spec: JobSpec) -> JobHandle:
        if self._opt.on_submit is not None:
            self._opt.on_submit(spec.job_id)
        st = self._st
        if (self._opt.crash_after_jobs is not None and not st.crashed
                and st.finished_polls >= self._opt.crash_after_jobs):
            st.crashed = True
            raise InjectedCrash(f"주입된 중단: {st.finished_polls}건 완료 후")
        st.submitted += 1
        sid = f"mock-{st.submitted}"
        wd = spec.workdir.path
        self._files.append_line(self._log_path(wd), json.dumps(
            {"job_id": spec.job_id, "attempt_dir": wd.rsplit("/", 1)[-1]}, sort_keys=True))
        handle = JobHandle(spec.job_id, None, self._clock.now_utc() if self._clock else "", sid)
        if st.busy_left > 0:
            st.busy_left -= 1
            st.statuses[sid] = JobStatus(JobState.FAILED, None, ErrorCode.LICENSE_UNAVAILABLE, "license busy")
            return handle
        injected = next((code for sub, code in self._opt.fail_jobs if sub in spec.job_id), None)
        if injected in (ErrorCode.NUMERICAL_FAILURE, ErrorCode.SOLVER_TIMEOUT, ErrorCode.LICENSE_UNAVAILABLE):
            st.statuses[sid] = JobStatus(JobState.FAILED, 1, ErrorCode(injected), "injected")
            return handle
        deck = json.loads(self._files.read_bytes(spec.deck.main.path, spec.deck.main.sha256))
        payload = _respond(deck)
        curves = {} if injected == ErrorCode.OUTPUT_MISSING else {
            name: {"x_kind": xk, "x": list(x), "y": list(y)} for name, xk, x, y in payload.curves}
        self._files.write_json_atomic(f"{wd}/result.json", {"case_id": payload.case_id, "curves": curves},
                                      kind="mock_result")
        self._files.write_json_atomic(f"{wd}/done.json", {"exit_code": 0, "job_id": spec.job_id}, kind="done")
        st.statuses[sid] = JobStatus(JobState.FINISHED, 0)
        return handle

    def poll(self, handle: JobHandle) -> JobStatus:
        status = self._st.statuses.get(handle.scheduler_id or "", JobStatus(JobState.UNKNOWN))
        if status.state == JobState.FINISHED:
            self._st.finished_polls += 1
        return status

    def cancel(self, handle: JobHandle) -> None:
        sid = handle.scheduler_id or ""
        cur = self._st.statuses.get(sid)
        if cur is None or cur.state not in (JobState.FINISHED, JobState.FAILED):
            self._st.statuses[sid] = JobStatus(JobState.CANCELLED, None, ErrorCode.CANCELLED)


class MockResultReader:  # ResultReader
    def __init__(self, files: LocalProjectFiles) -> None:
        self._files = files

    def read(self, raw: RawResultRef, mapping: OutputMapping) -> SimulationResult:
        rel = f"{raw.workdir.path}/result.json"
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"결과 파일 없음: {rel}")
        data = json.loads(self._files.read_bytes(rel))
        curves = []
        for name, _, _ in mapping.curves:
            c = data["curves"].get(name)
            if c is None:
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"곡선 누락: {name}")
            kind = AxisKind(c["x_kind"])
            curves.append((name, CurveSeries(
                np.array(c["x"], dtype=float), _scaled(mapping, name, np.array(c["y"], dtype=float)), kind, AxisKind.FORCE,
                U.TIME if kind == AxisKind.TIME else U.LENGTH, U.FORCE, source_sha256=None, label=name)))
        return SimulationResult(data["case_id"], tuple(sorted(curves, key=lambda t: t[0])), None, None, "normal")


class MockSolverProvider:  # SolverProvider
    solver_ref = SOLVER_REF

    def __init__(self, files: LocalProjectFiles, options: MockOptions | None = None,
                 clock: Clock | None = None) -> None:
        self._files = files
        self._opt = options or MockOptions()
        self._state = _MockState(busy_left=self._opt.license_busy_polls)
        self._clock = clock

    def capabilities(self) -> SolverCapabilities:
        # 지원 시험 = 등록된 시험 종류 전체(domain/test_kinds.py, 예전 시험 포함)
        return SolverCapabilities(SOLVER_REF, TEST_KINDS.ids(), (MODEL_REF,), _CHANNELS)

    def components(self, profile: ExecutionProfile) -> SolverComponents:
        if profile.solver_ref != SOLVER_REF:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"시험용 가상 솔버(mock@1) 설정이 아니다: {profile.solver_ref}")
        enc = MockMaterialEncoder()
        return SolverComponents(MockDeckBuilder(self._files, enc),
                                MockExecutor(self._files, self._opt, self._state, self._clock),
                                MockResultReader(self._files), ((MODEL_REF, enc),))

    def specimen_load(self, case: CaseSpec, snapshot: Any | None, workdir: WorkspaceRef,
                      result: SimulationResult) -> tuple[tuple[LoadLine, ...], str]:
        """`SpecimenLoadReader`: 응답 모델에 시험기의 관성이 없어 센서 하중이 곧 소재 하중이다."""
        c = result.curve("force_time")
        return (() if c is None else (LoadLine(SPECIMEN, "소재 하중(센서 하중과 같음)", c),)), (
            "시험용 가상 솔버는 시험기의 관성을 계산하지 않아 소재 하중이 센서 하중과 같습니다. 둘의 차이는 LS-DYNA로 풀면 보입니다.")


# ---------------------------------------------------------------- 압축(단계 29, 계약 stage29-compression §7)

def _compression_payload(case: SimulationCase, payload: dict) -> dict:
    """payload에 "compression" 키(조립 형상·하중·표본 수)를 더한다. 재료 값은 payload의 재료에서 읽는다.
    실제 덱 작성기와 같이 덱을 쓰기 전에 재료 값이 성립하는지 본다(NUMERICAL_FAILURE). 하중 방식은 `LoadSpec.kind`를 그대로
    옮긴다(준정적이면 기본값이라 payload에서 빠진다). 표본 수: 준정적 F–δ 101점, 충격 F–t 1,001점."""
    from ap_pkg_matfit.domain.compression_case import (
        IMPACT_SAMPLES, INITIAL, SAMPLES, check_laws as c_check, laws_of as c_law, load_of as c_load,
    )
    asm, load = case.geometry.compression, case.setup.load
    assert asm is not None
    fields = _fields_by_material(payload)
    c_law(asm, fields)                  # 빠진 재료 값(가져온 모델은 등가 재료를 만들 값)은 INVALID_INPUT
    c_check(asm, fields)                # 덱 작성기와 같은 재료 법칙 검사(NUMERICAL_FAILURE)
    plan = c_load(load.velocity_mm_s, load.end_time_s, load.impactor_mass_t, load.dt2ms_s, load.kind)
    samples = IMPACT_SAMPLES if plan.kind == INITIAL else SAMPLES
    payload["compression"] = to_jsonable({"assembly": asm, "load": plan, "samples": samples})
    return payload


def _respond_compression(d: dict) -> SimulationResultPayload:
    """원기둥·직육면체·원뿔대(가져온 모델은 같은 부피·높이의 원기둥과 등가 재료, 계약 §7 끝): 탄성 컴플라이언스 + 부피 일정 +
    마찰 보정의 누름 저항. 준정적은 하중–변위(`curve_of`), 충격은
    1자유도 적분(`impact_history`)을 종료 시간까지 등간격 시각으로 옮긴 하중–시간과 누름 구간(δ가 가장 클 때까지)의 하중–변위.
    끝 = 케이스 종료 시간 그대로라 펄스가 잘리면 마지막 하중이 남는다(평가가 `sim_pulse_incomplete`를 단다)."""
    from ap_pkg_matfit.domain.compression_case import (
        INITIAL, CompressionLoad, curve_of as c_curve, impact_history as c_impact, laws_of as c_law,
    )
    from ap_pkg_matfit.domain.compression_spec import CompressionAssembly
    c = d["compression"]
    asm, load = decode(CompressionAssembly, c["assembly"]), decode(CompressionLoad, c["load"])
    law = c_law(asm, _fields_by_material(d))
    if load.kind != INITIAL:
        delta, force = c_curve(asm, law, load, int(c["samples"]))
        return SimulationResultPayload(d["case"]["case_id"], (
            ("force_displacement", "displacement", tuple(delta.tolist()), tuple(force.tolist())),))
    hist = c_impact(asm, law, load, load.end_time_s)
    t = np.linspace(0.0, load.end_time_s, int(c["samples"]))
    force, moved = np.interp(t, hist.time, hist.force), np.interp(t, hist.time, hist.delta)
    going = int(moved.argmax()) + 1                  # 위 평판이 되튀기 전까지(실제 결과 판독과 같다)
    return SimulationResultPayload(d["case"]["case_id"], (
        ("force_displacement", "displacement", tuple(moved[:going].tolist()), tuple(force[:going].tolist())),
        ("force_time", "time", tuple(t.tolist()), tuple(force.tolist()))))

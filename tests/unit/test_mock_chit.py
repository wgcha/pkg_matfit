"""단계 8 Q3: Mock CHIT 닫힌 식 대리 모델(`_respond` dict 입력)."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.domain.chit_spec import (
    BoxPart, ChitAssembly, ChitSpec, ElasticSpec, PcbSpec, PlacementSpec, PlateSpec, SupportSpec, TipPart, TipSpec,
)
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.infrastructure.solvers import mock
from ap_pkg_matfit.infrastructure.solvers.mock import _respond

AL = ElasticSpec(7.0e4, 0.33, 2.7e-9)
FR4 = ElasticSpec(2.5e4, 0.3, 1.9e-9)
LAYERS = (("die", 0.2), ("emc", 0.3))
MATS = {"die": {"e": 1.3e5, "pr": 0.28, "mxeps": 0.02}, "emc": {"e": 2.0e4, "pr": 0.3, "mxeps": 0.05}}


def _asm(load_type: str, side: str, t_pcb: float, cap: float | None, t_fix: float = 5.0) -> ChitAssembly:
    """정준 (n, a, b) 상자. 패키지 14×14 mm, PCB 50×60, 지지 폭 10·span 40 또는 받침판 50×50."""
    boxes = []
    if load_type == "bending":
        for name, ac in (("support_l", -20.0), ("support_r", 20.0)):
            boxes.append(BoxPart(name, "fixture", f"fixture:{name}", (0.0, ac - 5.0, -30.0), (t_fix, ac + 5.0, 30.0)))
    else:
        boxes.append(BoxPart("plate", "fixture", "fixture:plate", (0.0, -25.0, -25.0), (t_fix, 25.0, 25.0)))
    n_pcb = t_fix
    boxes.append(BoxPart("pcb", "board", "fixture:pcb", (n_pcb, -25.0, -30.0), (n_pcb + t_pcb, 25.0, 30.0)))
    h = sum(t for _, t in LAYERS)
    if side == "front":
        n, sign = n_pcb + t_pcb, 1.0
    else:
        n, sign = n_pcb, -1.0
    layer_n = [n]
    for name, t in LAYERS:
        lo, hi = (n, n + t) if sign > 0 else (n - t, n)
        boxes.append(BoxPart(name, "layer", name, (lo, -7.0, -7.0), (hi, 7.0, 7.0)))
        n += sign * t
        layer_n.append(n)
    target_n = n_pcb + t_pcb + h if side == "front" else n_pcb + t_pcb
    tip = TipPart(target_n + 0.01, 0.0, 0.0, 20.0, 60.0, cap)
    return ChitAssembly("-x", (0.0, 0.0, 0.0), tuple(boxes), tip, tuple(layer_n),
                        "package" if side == "front" else "pcb", 10011)


def _spec(load_type: str, side: str, t_pcb: float, cap: float | None, tip_mat: ImpactorSpec) -> ChitSpec:
    sup = SupportSpec(5.0, 10.0, 60.0, 40.0, AL) if load_type == "bending" else None
    plate = PlateSpec(5.0, 50.0, 50.0, AL) if load_type == "compression" else None
    return ChitSpec(load_type, side, sup, plate, PcbSpec(t_pcb, 50.0, 60.0, FR4), PlacementSpec(),
                    TipSpec(20.0, 60.0, cap, tip_mat))


def _d(load_type="bending", side="front", t_pcb=0.8, cap: float | None = 100.0, v=2500.0, m=5.6e-6,
       tip_mat=ImpactorSpec("aluminum")) -> dict:
    z = [0.0]
    for _, t in LAYERS:
        z.append(z[-1] + t)
    return {
        "case": {"case_id": "c1"},
        "setup": {"jig": {"kind": "chit_impact"},
                  "load": {"velocity_mm_s": v, "end_time_s": 2.6e-4, "impactor_mass_t": m}},
        "geometry": {"layers": [{"name": n, "thickness_mm": t, "material": n} for n, t in LAYERS],
                     "layer_z": z, "length_mm": 14.0, "width_mm": 14.0,
                     "flexure": {"span_mm": 30.0, "width_mm": 14.0, "thickness_mm": z[-1], "load_span_mm": None}},
        "material": {"materials": [{"material": k, "fields": f} for k, f in MATS.items()]},
        "chit": to_jsonable({"asm": _asm(load_type, side, t_pcb, cap), "recipe_hash": "0" * 64,
                             "rig_has_mesh": True, "spec": _spec(load_type, side, t_pcb, cap, tip_mat)}),
    }


def _ft(d: dict) -> tuple[list[float], list[float]]:
    c = {name: (x, y) for name, _, x, y in _respond(d).curves}
    return list(c["force_time"][0]), list(c["force_time"][1])


def _peak(d: dict) -> float:
    return max(_ft(d)[1])


def _duration(d: dict) -> float:
    return _ft(d)[0][-1]


def _nofail(d: dict) -> dict:
    for mat in d["material"]["materials"]:
        mat["fields"] = {k: v for k, v in mat["fields"].items() if k != "mxeps"}
    return d


def test_deterministic_and_curves():
    a, b = _respond(_d()), _respond(copy.deepcopy(_d()))
    assert a == b
    names = [c[0] for c in a.curves]
    assert names == ["force_time", "force_displacement"]
    assert len(a.curves[0][2]) == 201 and len(a.curves[1][2]) == 101


@pytest.mark.parametrize("lt", ["bending", "compression"])
@pytest.mark.parametrize("side", ["front", "rear"])
def test_peak_proportional_to_v0(lt, side):
    p1 = _peak(_nofail(_d(lt, side, v=2500.0)))
    p2 = _peak(_nofail(_d(lt, side, v=3200.0)))
    assert p2 / p1 == pytest.approx(3200.0 / 2500.0, rel=1e-9)


@pytest.mark.parametrize("side", ["front", "rear"])
def test_thicker_pcb_bending_peak_up_duration_down(side):
    thin, thick = _nofail(_d("bending", side, t_pcb=0.6)), _nofail(_d("bending", side, t_pcb=1.2))
    assert _peak(thick) > _peak(thin)
    assert _duration(thick) < _duration(thin)


@pytest.mark.parametrize("lt", ["bending", "compression"])
def test_rigid_tip_peak_above_aluminum(lt):
    rigid = _nofail(_d(lt, tip_mat=ImpactorSpec("rigid")))
    alu = _nofail(_d(lt, tip_mat=ImpactorSpec("aluminum")))
    assert _peak(rigid) > _peak(alu)


@pytest.mark.parametrize("side", ["front", "rear"])
def test_compression_peak_above_bending(side):
    assert _peak(_nofail(_d("compression", side))) > _peak(_nofail(_d("bending", side)))


def test_mass_up_peak_up_and_layer_stiffness():
    assert _peak(_nofail(_d(m=1e-5))) > _peak(_nofail(_d(m=5.6e-6)))
    soft = _nofail(_d("compression", "front"))
    for mat in soft["material"]["materials"]:
        mat["fields"]["e"] *= 0.5
    assert _peak(soft) < _peak(_nofail(_d("compression", "front")))


def test_flat_tip_stiffer_than_round():
    assert _peak(_nofail(_d(cap=None))) > _peak(_nofail(_d(cap=100.0)))


def test_failure_truncates_force():
    d = _d("bending", "front")
    d["material"]["materials"][0]["fields"]["mxeps"] = 1e-3   # d_fail = 1e-3·30²/(6·0.5) = 0.3 mm < 최대 변위 약 0.53 mm
    _, f = _ft(d)
    assert f[-1] == 0.0 and max(f) > 0.0


def test_missing_spec_is_error():
    d = _d()
    d["chit"]["spec"] = None
    with pytest.raises(MatfitError):
        _respond(d)


# ---------------------------------------------------------------- 비-chit 결과 바이트 불변

def _legacy(kind: str, impactor: dict | None = None) -> dict:
    flex = {"span_mm": 10.0, "width_mm": 2.0, "thickness_mm": 0.5,
            "load_span_mm": 4.0 if kind == "four_point" else None}
    load = {"velocity_mm_s": 100.0, "end_time_s": 0.015, "impactor_mass_t": None}
    jig = {"kind": kind, "punch_radius_mm": 1.0}
    if kind == "compact_impact":
        load = {"velocity_mm_s": 1000.0, "end_time_s": 0.001, "impactor_mass_t": 1e-5}
    fields = {"die": {"e": 1.3e5, "pr": 0.28, "sigy": 500.0, "etan": 1e3, "mxeps": 0.02},
              "emc": {"e": 2.0e4, "pr": 0.3, "mxeps": 0.05}}
    return {
        "case": {"case_id": "c0"}, "setup": {"jig": jig, "load": load, "impactor": impactor},
        "geometry": {"layers": [{"name": "die", "thickness_mm": 0.2, "material": "die"},
                                {"name": "emc", "thickness_mm": 0.3, "material": "emc"}],
                     "layer_z": [0.0, 0.2, 0.5], "length_mm": 14.0, "width_mm": 2.0, "flexure": flex},
        "material": {"materials": [{"material": k, "fields": f} for k, f in fields.items()]},
    }


# 단계 8 이전 mock.py(HEAD deb8a0c)로 계산한 곡선 지문(굽힘: 사칙연산뿐이라 어느 PC에서나 바이트가 같다)
_LEGACY_DIGESTS = {
    "three_point": "7f0f5966d5bae699462a72842272c8805f1c66f0e0febeff559c8ffa7a762b02",
    "four_point": "ebae331af16e48639a964218bcc43d9edd0c8ac6bba0d6a836943d654b1e2d5d",
}
# 소형충격 곡선은 sin·exp 같은 초월함수를 써서 numpy 버전·CPU(SIMD)에 따라 끝자리(1e-16 수준)가 달라진다.
# 그래서 바이트 지문 대신 같은 deb8a0c 코드로 계산한 곡선 값을 두고 상대 1e-9 안에서 비교한다.
_LEGACY_IMPACT = Path(__file__).resolve().parents[1] / "fixtures" / "mock_legacy_impact_curves.json"


def _legacy_input(key: str) -> dict:
    return _legacy("compact_impact", {"material": "urethane"}) if key == "compact_urethane" else _legacy(key)


@pytest.mark.parametrize("key", sorted(_LEGACY_DIGESTS))
def test_non_chit_bending_curves_byte_unchanged(key):
    assert content_hash(_respond(_legacy_input(key)).curves) == _LEGACY_DIGESTS[key]


@pytest.mark.parametrize("key", ["compact_impact", "compact_urethane"])
def test_non_chit_impact_curves_unchanged(key):
    ref = json.loads(_LEGACY_IMPACT.read_text(encoding="utf-8"))[key]
    got = to_jsonable(_respond(_legacy_input(key)).curves)
    assert len(got) == len(ref)
    for g, r in zip(got, ref):
        assert len(g) == len(r)
        for gv, rv in zip(g, r):
            if isinstance(rv, list):
                assert len(gv) == len(rv)
                rv_arr = np.asarray(rv, dtype=float)
                np.testing.assert_allclose(gv, rv_arr, rtol=1e-9, atol=1e-12 * float(np.max(np.abs(rv_arr))))
            else:
                assert gv == rv


def test_tests_tuple_has_chit():
    assert "impact.chit@1" in mock.MockSolverProvider(None).capabilities().tests  # type: ignore[arg-type]
    assert math.isfinite(_peak(_d()))


def test_rig_board_mode_uses_rigid_backing():
    """시험기 PCB 사용: 지그·PCB 상자 없이 rig_board 하나. 받침 강체라 같은 PCB의 생성 받침판보다 강성이 크다."""
    d = _d("compression", "front")
    d["material"]["materials"] = [{"material": "die", "fields": {"e": 1.3e5, "pr": 0.28, "mxeps": 0.02}},
                                  {"material": "emc", "fields": {"e": 2.0e4, "pr": 0.3, "mxeps": 0.05}}]
    gen_peak = max(_ft(d)[1])
    rig = copy.deepcopy(d)
    asm = rig["chit"]["asm"]
    board = next(b for b in asm["boxes"] if b["role"] == "board")
    asm["boxes"] = [b for b in asm["boxes"] if b["role"] == "layer"]
    asm["rig_board"] = board
    rig["chit"]["spec"]["rig_board_pid"] = 22
    t, f = _ft(rig)
    assert max(f) > 0 and max(f) >= gen_peak
    bad = copy.deepcopy(rig)
    bad["chit"]["asm"]["rig_board"] = None
    with pytest.raises(MatfitError):
        _respond(bad)

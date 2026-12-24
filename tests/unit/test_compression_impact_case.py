"""충격 압축의 하중 계획·1자유도 식·검사(계약 stage29-compression §16.4): 탄성만이면 반정현, 충격량 = m(v₀ + v_되튐), 에너지
균형, 마찰·질량·속도의 영향, 펄스 잘림, 많이 눌림(NUMERICAL_FAILURE), 결정성, 컴파일 검사 다섯 글, 하중 방식 칸, 그리고
`resistance`로 나눈 준정적 곡선이 C1과 같음(C1 기준값, 실수 상대 1e-9).

값은 교과서 알루미늄(70 GPa, 0.33, 2.7 g/cm³)과 예시 항복 응력·접선계수, 위 평판 5 kg·5 m/s(낙하 높이 약 1.3 m)."""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain.compression_case import (
    FOLD_MSG, INITIAL, MASS_REQUIRED_MSG, PRESCRIBED, TOO_DEEP_MSG, CompressionLaw, curve_of, element_time,
    estimate_steps, impact_estimate, impact_history, impact_issues, law_of, load_issues, load_of, resistance,
)
from ap_pkg_matfit.domain.compression_spec import (
    CompressionJig, CompressionMeshSpec, CompressionSpecimen, build_assembly, elastic_length,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hardening import law_fields, law_from_params
from ap_pkg_matfit.domain.hashing import to_jsonable
from tests.fixtures.compression_c1 import assert_same, c1_reference

FIELDS = {"e": 7.0e4, "pr": 0.33, "ro": 2.7e-9, "sigy": 250.0, "etan": 700.0}
LAW = law_of(FIELDS)
CYL = CompressionSpecimen("cylinder", 10.0, 10.0, material="al")
MASS, V0, END = 5.0e-3, 5000.0, 1.5e-3                 # 5 kg, 5 m/s, 1.5 ms


def asm(spec=CYL, friction=0.1, size=0.5):  # noqa: ANN001, ANN201
    return build_assembly(spec, CompressionJig(friction_static=friction, mesh=CompressionMeshSpec(size)))


def impact(velocity=V0, end_time=END, mass=MASS, dt2ms=None):  # noqa: ANN001, ANN201
    return load_of(velocity, end_time, mass, dt2ms, kind=INITIAL)


def rebound(hist) -> float:  # noqa: ANN001
    """떨어진 뒤 위 평판이 올라가는 속도 mm/s(δ가 줄어드는 기울기)."""
    return -float(hist.delta[-1] - hist.delta[-2]) / float(hist.time[-1] - hist.time[-2])


# ---------------------------------------------------------------- 하중 계획

def test_load_kind_is_omitted_when_quasi_static():
    """방식 칸은 기본값(처방 속도)이면 저장·해시에서 빠져 준정적 payload·덱 메타가 C1 그대로다."""
    static = load_of(100.0, 0.02, 1e-3)
    assert static.kind == PRESCRIBED and "kind" not in to_jsonable(static)
    hit = impact()
    assert hit.kind == INITIAL and to_jsonable(hit)["kind"] == "initial_velocity" and hit.mass_t == MASS
    with pytest.raises(MatfitError) as e:
        load_of(V0, END, None, kind=INITIAL)
    assert e.value.code is ErrorCode.INVALID_INPUT and e.value.message == MASS_REQUIRED_MSG
    with pytest.raises(MatfitError) as e:
        load_of(V0, END, MASS, kind="drop")                                    # type: ignore[arg-type]
    assert e.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        load_of(V0, END, -1.0, kind=INITIAL)
    assert "위 평판 질량은 0보다 커야 합니다" in e.value.message


def test_each_formula_takes_only_its_load_kind():
    with pytest.raises(MatfitError) as e:
        curve_of(asm(), LAW, impact())
    assert e.value.code is ErrorCode.INVALID_INPUT and "impact_history" in e.value.message
    with pytest.raises(MatfitError) as e:
        impact_history(asm(), LAW, load_of(100.0, 0.02), 0.02)
    assert e.value.code is ErrorCode.INVALID_INPUT and "curve_of" in e.value.message


# ---------------------------------------------------------------- 1자유도 식

def test_elastic_only_is_a_half_sine():
    """항복하지 않으면(σy를 아주 크게) 반정현: 최대 v₀√(km), 접촉 π√(m/k) — 1 % 안. 되돌기 강성은 작은 압하에서 누름 강성과 같다."""
    a, law = asm(), CompressionLaw(7.0e4, 0.33, 2.7e-9, 1.0e7, 0.0)
    k = 7.0e4 / elastic_length(CYL)
    v0 = 500.0
    hist = impact_history(a, law, impact(velocity=v0, end_time=6e-4), 6e-4)
    assert not hist.pulse_incomplete
    assert float(hist.force.max()) == pytest.approx(v0 * math.sqrt(k * MASS), rel=0.01)
    assert hist.separated_s == pytest.approx(math.pi * math.sqrt(MASS / k), rel=0.01)
    assert rebound(hist) == pytest.approx(v0, rel=0.01)                       # 탄성이면 거의 그대로 되튄다


def test_impulse_is_the_momentum_change():
    hist = impact_history(asm(), LAW, impact(), END)
    impulse = float(np.trapezoid(hist.force, hist.time))
    assert impulse == pytest.approx(MASS * (V0 + rebound(hist)), rel=1e-3)
    assert 0.0 < rebound(hist) < 0.3 * V0                                       # 소성이라 조금만 되튄다
    assert hist.force[0] == 0.0 and hist.force[-1] == 0.0 and hist.delta[0] == 0.0


def test_largest_reduction_takes_the_impact_energy():
    """½mv₀² = ∫₀^δmax F dδ(1 % 안). 교과서 예시(D10·H10)는 높이의 약 21 % 눌리고 최대 하중 약 43 kN, 접촉 약 0.86 ms다."""
    hist = impact_history(asm(), LAW, impact(), END)
    delta, force = hist.loading()
    assert delta[-1] == hist.delta_max and np.all(np.diff(delta) > 0)
    assert float(np.trapezoid(force, delta)) == pytest.approx(0.5 * MASS * V0 ** 2, rel=0.01)
    assert hist.delta_max == pytest.approx(2.1, rel=0.05)
    assert float(hist.force.max()) == pytest.approx(4.3e4, rel=0.05)
    assert hist.separated_s == pytest.approx(0.86e-3, rel=0.05)
    assert impact_estimate(asm(), LAW, impact()) == pytest.approx((hist.delta_max, hist.separated_s), rel=1e-3)


def test_friction_mass_and_velocity_move_the_pulse():
    """마찰이 크면 최대 하중이 오르고 접촉 시간이 준다. 질량·속도가 크면 최대 하중이 오른다(질량이 크면 접촉도 길다)."""
    def pulse(friction=0.1, mass=MASS, velocity=V0):  # noqa: ANN001, ANN202
        h = impact_history(asm(friction=friction), LAW, impact(velocity=velocity, end_time=3e-3, mass=mass), 3e-3)
        return float(h.force.max()), float(h.separated_s)

    base, rough = pulse(), pulse(friction=0.4)
    assert rough[0] > base[0] and rough[1] < base[1]
    heavy, fast = pulse(mass=2 * MASS), pulse(velocity=1.4 * V0)
    assert heavy[0] > base[0] and heavy[1] > base[1]
    assert fast[0] > base[0]
    assert 1e-4 < base[1] < 3e-3                                               # 접촉 시간이 밀리초 수준


def test_short_end_time_cuts_the_pulse():
    cut = impact_history(asm(), LAW, impact(end_time=5e-4), 5e-4)
    assert cut.pulse_incomplete and cut.separated_s is None and cut.force[-1] > 0.05 * cut.force.max()
    assert cut.time[-1] == pytest.approx(5e-4)
    whole = impact_history(asm(), LAW, impact(), END)
    assert not whole.pulse_incomplete and whole.time[-1] == pytest.approx(END)


def test_too_soft_a_candidate_is_a_numerical_failure():
    soft = law_of({**FIELDS, "sigy": 20.0, "etan": 10.0})
    with pytest.raises(MatfitError) as e:
        impact_history(asm(), soft, impact(end_time=3e-3), 3e-3)
    assert e.value.code is ErrorCode.NUMERICAL_FAILURE and e.value.message == TOO_DEEP_MSG
    early = impact_history(asm(), soft, impact(), END)                         # 1.5 ms 안에는 아직 덜 눌렸다: 펄스가 잘린 곡선
    assert early.pulse_incomplete and early.delta_max < 7.0
    with pytest.raises(MatfitError) as e:
        impact_history(asm(), replace(LAW, etan=7.0e4), impact(), END)           # 재료 법칙이 서지 않는 값
    assert e.value.code is ErrorCode.NUMERICAL_FAILURE


def test_same_input_gives_the_same_bytes():
    one, two = (impact_history(asm(CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material="al")), LAW, impact(), END)
                for _ in range(2))
    for name in ("time", "force", "delta"):
        assert getattr(one, name).tobytes() == getattr(two, name).tobytes()
    assert one.separated_s == two.separated_s


def test_hardening_law_is_used_while_loading():
    hard, errs = law_from_params({"swift_k": 400.0, "swift_e0": 0.01, "swift_n": 0.2})
    assert not errs and hard is not None
    law = law_of({"e": 7.0e4, "pr": 0.33, "ro": 2.7e-9, **law_fields(hard)})
    hist = impact_history(asm(), law, impact(), END)
    delta, force = hist.loading()
    assert force[-1] == pytest.approx(float(resistance(asm(), law, delta[-1:])[0]), rel=1e-3)


# ---------------------------------------------------------------- 컴파일 검사(§16.4 표)

def test_the_example_needs_no_warning():
    assert load_issues(asm(), LAW, impact()) == impact_issues(asm(), LAW, impact()) == ()


def test_too_much_energy_is_an_error_and_a_lot_is_a_warning():
    soft = law_of({**FIELDS, "sigy": 20.0, "etan": 10.0})
    found = load_issues(asm(), soft, impact())
    assert [(i.path, i.severity) for i in found] == [("load.mass", "error")]
    assert found[0].message.startswith("충격 에너지가 커서 시편이 높이의 70%보다 많이 눌립니다(어림 ")
    assert found[0].message.endswith("높이 10 mm) — 질량이나 속도를 줄이세요")
    folded = load_issues(asm(), LAW, impact(mass=0.04, end_time=3e-3))         # 높이의 약 63 %
    assert [(i.path, i.severity, i.message) for i in folded] == [("load.mass", "warning", FOLD_MSG)]


def test_end_time_shorter_than_the_pulse_is_warned():
    _d, t_sep = impact_estimate(asm(), LAW, impact())
    found = load_issues(asm(), LAW, impact(end_time=5e-4))
    assert [(i.path, i.severity) for i in found] == [("load.end_time", "warning")]
    assert found[0].message == (f"종료 시간이 하중이 끝나는 어림 시간({t_sep:.3g} s)보다 짧아 펄스가 잘립니다 — 종료 시간을 "
                                "늘리세요")


def test_too_many_steps_and_added_mass_are_warned():
    a = asm()
    slow = impact(end_time=0.5)
    assert estimate_steps(a, LAW, slow) > 5e6
    assert [i.path for i in load_issues(a, LAW, slow)] == ["load.dt2ms"]
    assert load_issues(a, LAW, slow)[0].message.startswith("계산 단계가 너무 많습니다(어림 ")
    scaled = impact(dt2ms=-1e-7)                                               # 요소 시간 간격(약 43 ns)보다 길다
    assert abs(-1e-7) > element_time(a, LAW)
    assert [(i.path, i.message) for i in load_issues(a, LAW, scaled)] == [(
        "load.dt2ms", "충격 시험에서 시편에 질량을 더하면(mass scaling) 하중이 바뀝니다 — Time step을 비우거나 줄이세요")]
    assert load_issues(a, LAW, impact(dt2ms=-1e-8)) == ()                       # 더할 요소가 없다
    assert load_issues(a, LAW, impact(dt2ms=1e-8)) == ()


def test_quasi_static_check_is_not_applied_to_impact():
    """준정적 검사(누르는 시간 ≥ 떨림 주기 × 50)와 끝 변위 검사(v₀·t_end = 7.5 mm)는 충격에 걸지 않는다."""
    hit = impact()
    assert hit.end_mm > 0.7 * 10.0
    assert all("떨리는 주기" not in i.message and "끝 변위" not in i.message for i in load_issues(asm(), LAW, hit))


# ---------------------------------------------------------------- 준정적 곡선은 C1 그대로

def test_quasi_static_curves_match_c1():
    """`curve_of`를 `resistance`로 나눈 뒤에도 C1 곡선과 같다. 같은 기계에서 `curve_of`와 `resistance`는 바이트까지 같고,
    C1 코드로 만든 기준값(`tests/fixtures/compression_c1_reference.json`)과는 실수 상대 1e-9 안이다(log·pow 끝자리가
    OS·numpy 판마다 달라 바이트 지문은 Windows에서 갈린다 — `tests/fixtures/compression_c1.py`)."""
    hard, _ = law_from_params({"swift_k": 400.0, "swift_e0": 0.01, "swift_n": 0.2})
    laws = {"linear": law_of(FIELDS), "swift": law_of({"e": 7.0e4, "pr": 0.33, "ro": 2.7e-9, **law_fields(hard)})}
    want = c1_reference()["curves"]
    got = []
    for spec in (CompressionSpecimen("cylinder", 10, 10), CompressionSpecimen("box", 15, length_mm=10, width_mm=8),
                 CompressionSpecimen("frustum", 10, 10, 8), CompressionSpecimen("frustum", 10, 6, 10)):
        for mu in (0.0, 0.1, 0.3):
            a = asm(spec, mu, 1.0)
            for name, law in laws.items():
                for v, end in ((100.0, 0.005), (50.0, 0.1), (1000.0, 0.006)):
                    d, f = curve_of(a, law, load_of(v, end))
                    assert f.tobytes() == resistance(a, law, d).tobytes()
                    got.append({"specimen": to_jsonable(spec), "friction": mu, "law": name, "velocity": v,
                                "end_time": end, "displacement": d.tolist(), "force": f.tolist()})
    assert len(got) == len(want) == 72
    assert_same(got, want, "curves")

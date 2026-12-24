"""압축 케이스의 순수 변환(계약 stage29-compression §6.1·§6.3·§7): 재료 필드 → 법칙, 케이스 하중 → 계획, 컴파일 검사 네 글,
Mock 하중–변위 식(탄성 기울기, 소성, 마찰이 크면 하중도 큼, 모양 차이), 위 평판 밀도(D15)."""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain.compression_case import (
    MAX_STEPS, CompressionLaw, curve_of, estimate_steps, law_of, laws_of, load_issues, load_of, platen_density,
    require_valid, wave_time,
)
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionMeshSpec, CompressionSpecimen, build_assembly
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hardening import law_fields, law_from_params

# 교과서 알루미늄(70 GPa, 0.33, 2.7 g/cm³)과 예시 항복 응력·접선계수
FIELDS = {"e": 7.0e4, "pr": 0.33, "ro": 2.7e-9, "sigy": 250.0, "etan": 700.0}
CYL = CompressionSpecimen("cylinder", 10.0, 10.0, material="al")
BOX = CompressionSpecimen("box", 10.0, length_mm=10.0, width_mm=10.0, material="al")
FRU = CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material="al")
LAW = law_of(FIELDS)


def asm(spec=CYL, friction=0.1, size=0.5):  # noqa: ANN001, ANN201
    return build_assembly(spec, CompressionJig(friction_static=friction, mesh=CompressionMeshSpec(size)))


def messages(issues) -> list[str]:  # noqa: ANN001
    return [i.message for i in issues]


# ---------------------------------------------------------------- 재료

def test_law_from_fields():
    assert LAW == CompressionLaw(7.0e4, 0.33, 2.7e-9, 250.0, 700.0, None)
    assert laws_of(asm(), {"al": FIELDS}) == LAW
    with pytest.raises(MatfitError) as e:
        law_of({"e": 7.0e4, "pr": 0.33})
    assert e.value.code is ErrorCode.INVALID_INPUT and "밀도·항복 응력 값이 없습니다" in e.value.message
    assert "시편 설계 탭" in e.value.message


def test_hardening_law_sets_the_yield_stress():
    hard, errs = law_from_params({"swift_k": 400.0, "swift_e0": 0.01, "swift_n": 0.2})
    assert not errs and hard is not None
    law = law_of({"e": 7.0e4, "pr": 0.33, "ro": 2.7e-9, **law_fields(hard)})     # 경화식이면 sigy가 없어도 된다
    assert law.hardening is not None and law.sigma_y == pytest.approx(hard.initial_yield())
    assert law.flow_stress(np.array([0.0, 0.1])) == pytest.approx(hard.stress(np.array([0.0, 0.1])))
    with pytest.raises(MatfitError) as e:
        law_of({**FIELDS, "hr_kind": 99.0})
    assert "경화식 값을 읽을 수 없습니다" in e.value.message


def test_tangent_modulus_must_stay_below_young():
    require_valid(LAW)
    with pytest.raises(MatfitError) as e:
        require_valid(replace(LAW, etan=7.0e4))
    assert e.value.code is ErrorCode.NUMERICAL_FAILURE and "접선계수" in e.value.message


# ---------------------------------------------------------------- 하중

def test_load_plan():
    load = load_of(100, 0.02, 1e-3, -1e-7)
    assert (load.velocity_mm_s, load.end_time_s, load.mass_t, load.dt2ms_s) == (100.0, 0.02, 1e-3, -1e-7)
    assert load.end_mm == pytest.approx(2.0) and load_of(100.0, 0.02).mass_t is None
    for bad in ((0.0, 0.02), (100.0, -1.0), (100.0, 0.02, 0.0), (math.inf, 0.02)):
        with pytest.raises(MatfitError) as e:
            load_of(*bad)
        assert e.value.code is ErrorCode.INVALID_INPUT and "0보다 커야 합니다" in e.value.message


def test_platen_density_comes_from_the_mass():
    a = asm()
    assert a.platen_volume_mm3 == 400.0
    assert platen_density(a, 1e-3, 7.85e-9) == pytest.approx(2.5e-6)            # 1 kg / 400 mm³
    assert platen_density(a, None, 7.85e-9) == 7.85e-9                          # 비우면 강 밀도


def test_ordinary_load_has_no_issues():
    assert load_issues(asm(), LAW, load_of(100.0, 0.02)) == ()


@pytest.mark.parametrize(("end_mm", "severity", "text"), [
    (7.5, "error", "끝 변위가 시편 높이의 70%를 넘습니다"),
    (6.0, "warning", "옆면이 평판에 접혀 닿기 시작합니다 — 결과는 확인 전입니다"),
])
def test_end_displacement_checks(end_mm, severity, text):
    found = load_issues(asm(), LAW, load_of(100.0, end_mm / 100.0))
    assert [(i.path, i.severity) for i in found] == [("load.end_time", severity)] and text in found[0].message
    if severity == "error":
        assert "데이터 끝을 줄이거나 높은 시편을 쓰세요" in found[0].message


def test_too_fast_is_not_quasi_static():
    a = asm()
    t1 = wave_time(a, LAW)
    assert t1 == pytest.approx(4.0 * 10.0 * math.sqrt(2.7e-9 / 7.0e4))
    fast = load_of(2.0 / (40.0 * t1), 40.0 * t1)                               # 2 mm를 주기의 40배 시간에
    found = load_issues(a, LAW, fast)
    assert messages(found) == ["누르는 시간이 시편이 떨리는 주기의 50배보다 짧아 관성 하중이 섞입니다 — 속도를 낮추세요"]
    assert found[0].severity == "warning" and found[0].path == "load.velocity"


def test_too_many_steps():
    a = asm()
    slow = load_of(1.0, 2.0)                                                    # 2 mm를 2초에
    steps = estimate_steps(a, LAW, slow)
    core = 2.0 * 0.5 * 5.0 / math.sqrt(2.0) / 16                               # O-그리드 중심 칸 변(q = 16) ≈ 0.44 × 크기
    assert steps == pytest.approx(2.0 / (0.9 * core * math.sqrt(2.7e-9 / 7.0e4))) and steps > MAX_STEPS
    box = estimate_steps(asm(BOX), LAW, slow)                                   # 10 mm를 0.5로 나누어떨어져 요소 크기 그대로
    assert box == pytest.approx(2.0 / (0.9 * 0.5 * math.sqrt(2.7e-9 / 7.0e4))) and steps / box == pytest.approx(0.5 / core)
    found = load_issues(a, LAW, slow)
    assert [i.path for i in found] == ["load.dt2ms"] and found[0].severity == "warning"
    assert found[0].message.startswith("계산 단계가 너무 많습니다(어림 ") and "시간 간격 늘리기(DT2MS)" in found[0].message
    scaled = load_of(1.0, 2.0, dt2ms=-2e-6)                                     # 시간 간격을 늘리면 줄어든다
    assert estimate_steps(a, LAW, scaled) == pytest.approx(2.0 / (0.9 * 2e-6)) and load_issues(a, LAW, scaled) == ()


# ---------------------------------------------------------------- Mock 곡선

def test_curve_is_elastic_then_plastic():
    a, load = asm(), load_of(100.0, 0.02)
    delta, force = curve_of(a, LAW, load)
    assert delta[0] == 0.0 and delta[-1] == pytest.approx(2.0) and len(delta) == 101
    assert np.all(np.diff(delta) > 0) and np.all(np.diff(force) > 0)            # 누를수록 커진다(단면도 커진다)
    k = 7.0e4 * math.pi * 25.0 / 10.0                                           # EA/H
    elastic = force < 0.5 * 250.0 * math.pi * 25.0
    assert elastic.sum() >= 3 and np.allclose(force[elastic], k * delta[elastic])
    area = math.pi * 25.0 * 10.0 / (10.0 - 2.0)                                 # 부피 일정
    friction = 1.0 + 0.1 * math.sqrt(4.0 * area / math.pi) / (3.0 * 8.0)
    eps_p = math.log(10.0 / 8.0) - 250.0 / 7.0e4
    flow = 250.0 + 7.0e4 * 700.0 / (7.0e4 - 700.0) * eps_p
    assert force[-1] == pytest.approx(flow * area * friction, rel=1e-12)


def test_more_friction_means_more_load():
    load = load_of(100.0, 0.03)
    _d, low = curve_of(asm(friction=0.05), LAW, load)
    _d, high = curve_of(asm(friction=0.3), LAW, load)
    assert high[-1] > low[-1] * 1.02 and np.all(high >= low)
    _d, none = curve_of(asm(friction=0.0), LAW, load)
    assert np.all(none <= low)


def test_shapes_differ_through_area_and_volume():
    load = load_of(100.0, 0.02)
    k = {s.shape: curve_of(asm(s), LAW, load)[1][1] / curve_of(asm(s), LAW, load)[0][1] for s in (CYL, BOX, FRU)}
    assert k["cylinder"] == pytest.approx(7.0e4 * math.pi * 25.0 / 10.0)
    assert k["box"] == pytest.approx(7.0e4 * 100.0 / 10.0)
    assert k["frustum"] == pytest.approx(math.pi * 7.0e4 * 10.0 * 8.0 / (4.0 * 10.0))
    wide = CompressionSpecimen("frustum", 10.0, 8.0, 10.0, material="al")       # 위아래를 바꿔도 같은 곡선
    assert np.allclose(curve_of(asm(wide), LAW, load)[1], curve_of(asm(FRU), LAW, load)[1])


def test_curve_refuses_impossible_inputs():
    with pytest.raises(MatfitError) as e:
        curve_of(asm(), replace(LAW, etan=8.0e4), load_of(100.0, 0.02))
    assert e.value.code is ErrorCode.NUMERICAL_FAILURE
    with pytest.raises(MatfitError) as e:
        curve_of(asm(), LAW, load_of(100.0, 0.2))                               # 끝 변위 20 mm > 높이
    assert e.value.code is ErrorCode.INVALID_INPUT and "시편 높이" in e.value.message

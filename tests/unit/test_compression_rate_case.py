"""충격 압축 Mock의 속도 항(Cowper–Symonds, 계약 stage29-compression §17): 재료 필드 c·p를 읽는 곳, 속도 항이 없으면 C1b와 같은
연산, 있으면 최대 하중이 오르고 덜 눌림, 준정적 곡선은 그대로, 그리고 한 속도·두 속도로 무엇을 가를 수 있는가(해석식으로 확인).

가르는 힘은 최적화기 없이 정한다: 한 값을 틀리게 고정하고 다른 값 하나만 황금분할 탐색으로 맞춘 뒤 곡선 차이(최대 하중 대비
RMS)를 본다. 차이가 하중계 반복 곡선의 흩어짐(1 % 쯤)보다 작으면 데이터로 가를 수 없다는 뜻이다.

값은 교과서 수준(알루미늄 70 GPa·0.33·2.7 g/cm³, 속도 항 C 6500 /s·p 4 — Jones, *Structural Impact*), 위 평판 5 kg."""
from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.compression_case import (
    INITIAL, CompressionLaw, curve_of, flow_load, impact_estimate, impact_history, law_of, load_of, resistance,
)
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionMeshSpec, CompressionSpecimen, build_assembly, elastic_length
from ap_pkg_matfit.domain.hardening import rate_factor
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

ASM = build_assembly(CompressionSpecimen("cylinder", 10.0, 10.0, material="al"),
                     CompressionJig(friction_static=0.1, mesh=CompressionMeshSpec(0.5)))
C, P = 6500.0, 4.0
MASS, END = 5.0e-3, 1.5e-3
GRID = np.linspace(0.0, END, 301)                         # 곡선을 견주는 시각(닿은 뒤 1.5 ms)
SLOW, FAST = 2500.0, 5000.0                               # 닿는 속도 mm/s(2.5·5 m/s)


def law(sigma_y: float = 250.0, etan: float = 700.0, c: float = C, p: float = P) -> CompressionLaw:
    return CompressionLaw(7.0e4, 0.33, 2.7e-9, sigma_y, etan, None, c, p)


def hit(velocity: float = FAST):  # noqa: ANN201
    return load_of(velocity, END, MASS, kind=INITIAL)


def force(lw: CompressionLaw, velocity: float) -> np.ndarray:
    h = impact_history(ASM, lw, hit(velocity), END)
    return np.interp(GRID, h.time, h.force)


# ---------------------------------------------------------------- 재료 필드·바이트 불변

def test_law_takes_rate_terms_only_from_dynamic_fields():
    values = ParameterSet.of({"al.rho": 2.7e-9, "al.nu": 0.33, "al.static_e": 7.0e4, "al.sigma_y": 250.0,
                              "al.etan": 700.0, "al.cs_c": C, "al.cs_p": P})
    fields = {r: dict(PlasticErosion().resolve(values, (("al", "plastic"),), r).materials[0].fields)
              for r in ("dynamic", "static")}
    fast, slow = law_of(fields["dynamic"]), law_of(fields["static"])
    assert fast.rated and (fast.rate_c, fast.rate_p) == (C, P)
    assert not slow.rated and slow == law(c=0.0, p=0.0)


def test_without_rate_terms_the_impact_integration_is_unchanged():
    """속도 항이 없거나 반쪽이면(`rated` 거짓) 지금 길(C1b 표 보간) 그대로라 배열이 같다. 누름 저항은 탄성 선과 `flow_load`의 작은 쪽."""
    plain = impact_history(ASM, law(c=0.0, p=0.0), hit(), END)
    half = impact_history(ASM, law(c=C, p=0.0), hit(), END)
    for name in ("time", "force", "delta"):
        assert np.array_equal(getattr(plain, name), getattr(half, name))
    delta = np.linspace(0.0, 3.0, 61)
    k = 7.0e4 / elastic_length(ASM.specimen)
    assert np.array_equal(resistance(ASM, law(), delta), np.minimum(k * delta, flow_load(ASM, law(), delta)))


def test_rate_term_raises_the_peak_and_shortens_the_squash():
    """§16.2 예시(5 kg·5 m/s): 처음 ε̇ = v₀/H = 500 /s에서 β ≈ 1.53. 최대 하중 약 +13 %, 최대 압하 높이의 21 % → 16 %."""
    assert rate_factor(FAST / 10.0, C, P) == pytest.approx(1.527, abs=1e-3)
    plain = impact_history(ASM, law(c=0.0, p=0.0), hit(), END)
    rated = impact_history(ASM, law(), hit(), END)
    assert rated.force.max() / plain.force.max() == pytest.approx(1.13, abs=0.03)
    assert plain.delta_max / 10.0 == pytest.approx(0.21, abs=0.01) and rated.delta_max / 10.0 == pytest.approx(0.16, abs=0.01)
    assert rated.separated_s < plain.separated_s
    assert impact_estimate(ASM, law(), hit())[0] < impact_estimate(ASM, law(c=0.0, p=0.0), hit())[0]   # 컴파일 검사도 따라온다


def test_quasi_static_curve_ignores_the_rate_term():
    push = load_of(100.0, 0.02)
    for a, b in zip(curve_of(ASM, law(), push), curve_of(ASM, law(c=0.0, p=0.0), push)):
        assert np.array_equal(a, b)


# ---------------------------------------------------------------- 한 속도·두 속도로 가를 수 있는 것

TRUE = {"sigma_y": 220.0, "etan": 900.0}                  # 가상 측정값(tests.fixtures.compression.TRUTH와 같은 값)
DATA = {v: force(law(**TRUE), v) for v in (SLOW, FAST)}


def misfit(lw: CompressionLaw, speeds: tuple[float, ...]) -> float:
    """곡선 차이: 속도마다 최대 하중 대비 RMS의 제곱 평균 제곱근."""
    return math.sqrt(sum(float(np.mean((force(lw, v) - DATA[v]) ** 2)) / float(DATA[v].max()) ** 2
                         for v in speeds) / len(speeds))


def golden(f, lo: float, hi: float, n: int = 60) -> float:  # noqa: ANN001
    g = (math.sqrt(5.0) - 1.0) / 2.0
    for _ in range(n):
        a, b = hi - g * (hi - lo), lo + g * (hi - lo)
        lo, hi = (lo, b) if f(a) < f(b) else (a, hi)
    return (lo + hi) / 2.0


def best_c(sigma_y: float, speeds: tuple[float, ...], p: float = P) -> tuple[float, float]:
    """σy·p를 고정하고 C만 맞춘 (C, 곡선 차이)."""
    x = golden(lambda x: misfit(law(sigma_y, TRUE["etan"], math.exp(x), p), speeds), math.log(1e2), math.log(1e7))
    return math.exp(x), misfit(law(sigma_y, TRUE["etan"], math.exp(x), p), speeds)


@pytest.mark.parametrize("scale", [0.9, 1.1])
def test_one_speed_cannot_tell_yield_stress_from_the_rate_term(scale):
    """한 속도의 곡선은 항복 응력 ±10 %를 C로 메운다(C가 두 배 가까이 틀려도 곡선 차이 < 1 %). 두 속도면 같은 보정으로 메우지
    못한다 — 한 속도 카드의 σy는 그 속도의 값이고(속도 효과가 섞임), 속도 항은 정적 값을 따로 정해야 찾을 수 있다."""
    c1, one = best_c(scale * TRUE["sigma_y"], (FAST,))
    c2, two = best_c(scale * TRUE["sigma_y"], (SLOW, FAST))
    assert one < 0.01 and max(c1 / C, C / c1) > 1.8
    assert two > 0.01 and two > 1.5 * one


@pytest.mark.parametrize("p", [P / 2.0, 2.0 * P])
def test_with_static_values_given_one_impact_speed_fixes_c_and_p(p):
    """정적 값(σy·Etan)을 준정적 압축 단계에서 받으면 한 충격 속도로도 p를 두 배 틀린 값은 C로 메우지 못한다(곡선 차이 > 1.5 %):
    한 펄스 안에서 변형률 속도가 ε̇₀ → 0으로 훑이는 이상적인 Mock 곡선 덕이다(실제 곡선에서는 약하다, 계약 §17.13)."""
    _c, gap = best_c(TRUE["sigma_y"], (FAST,), p)
    assert gap > 0.015


def test_slowest_impact_speed_is_not_a_static_base():
    """Cowper–Symonds 배율은 어느 속도에서도 1보다 크다(기준 속도가 없다): 가장 느린 충격 곡선(2.5 m/s)을 속도 항 없이 맞춘 σy는
    정적 값보다 1.3배 넘게 크다 — 바탕 단계로 쓰면 속도 효과를 두 번 센다(계약 §17.4 ④ 제외)."""
    data = DATA[SLOW]
    sy = golden(lambda s: float(np.sqrt(np.mean((force(law(s, TRUE["etan"], 0.0, 0.0), SLOW) - data) ** 2))), 100.0, 800.0)
    assert sy / TRUE["sigma_y"] > 1.3

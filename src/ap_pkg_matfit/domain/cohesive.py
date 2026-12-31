"""점착 요소(cohesive) 한 방향의 삼선형 법칙과 속도식(계약 stage26-tape-cohesive §3).

LS-DYNA `*MAT_240`의 한 방향 식을 단조 하중으로 쓴 것이다(혼합 모드는 단계 T2). 두께 t, 강성 K = modulus / t:

- 응력 T(ε̇) = T0 + T1·max(0, ln(ε̇/EDOT_T)), 파괴 에너지 G(ε̇) = G0 + (G_INF − G0)·exp(−EDOT_G/ε̇)
- d1 = T/K(탄성 끝), d2 = d1 + fg·G/T(평탄 끝), df = 파단. 0 → T → T → 0을 잇는 사다리꼴 넓이 = G.

재료 모델·덱·계산기가 같이 쓰는 순수 계산이다(시험 종류·솔버를 모른다).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from .ball_layer import BALL_LAYER, BALL_ONLY, BALL_PARAMS
from .errors import ErrorCode, MatfitError

COHESIVE = "cohesive"              # 재료 모드 이름
COH_PARAMS: tuple[str, ...] = (
    "coh_e", "coh_g", "coh_t0", "coh_s0", "coh_g1c", "coh_g2c", "coh_fg1", "coh_fg2", "coh_t1", "coh_s1",
    "coh_edot_t", "coh_edot_s", "coh_g1c_inf", "coh_g2c_inf", "coh_edot_g1", "coh_edot_g2")
COH_BASE = ("rho", "nu", "static_e", "dynamic_e")
COH_REQUIRED = ("coh_t0", "coh_s0", "coh_g1c", "coh_g2c")


def uses_param(mode: str, name: str) -> bool:
    """이 재료 모드가 쓰는 파라미터인가: cohesive는 `COH_BASE`·`COH_PARAMS`만, 볼층 등가는 `BALL_PARAMS`만, 그 밖의 모드는 두 모드 전용
    값(`COH_PARAMS`·`BALL_ONLY`)을 뺀 나머지."""
    if mode == COHESIVE:
        return name in COH_BASE or name in COH_PARAMS
    if mode == BALL_LAYER:
        return name in BALL_PARAMS
    return name not in COH_PARAMS and name not in BALL_ONLY


@dataclass(frozen=True, slots=True)
class ModeLaw:
    """한 방향(모드 I = 두께, 모드 II = 면내)의 법칙. 속도 계수가 0·None이면 속도 항 없음."""
    modulus: float
    strength: float
    energy: float
    fg: float = 0.0                # 평탄 구간이 갖는 에너지 몫
    strength_rate: float = 0.0
    edot_strength: float = 0.0
    energy_inf: float | None = None
    edot_energy: float = 0.0

    def strength_at(self, rate: float | None) -> float:
        if rate is None or self.strength_rate <= 0 or self.edot_strength <= 0 or rate <= self.edot_strength:
            return self.strength
        return self.strength + self.strength_rate * math.log(rate / self.edot_strength)

    def energy_at(self, rate: float | None) -> float:
        if rate is None or rate <= 0 or self.energy_inf is None or self.edot_energy <= 0:
            return self.energy
        return self.energy + (self.energy_inf - self.energy) * math.exp(-self.edot_energy / rate)

    def issue(self, thickness: float, rate: float | None = None) -> str:
        """이 두께·속도에서 법칙이 성립하지 않는 이유(성립하면 "")."""
        t, g = self.strength_at(rate), self.energy_at(rate)
        for what, v in (("두께", thickness), ("강성 계수", self.modulus), ("최대 응력", t), ("파괴 에너지", g)):
            if not (math.isfinite(v) and v > 0):
                return f"{what} 값은 0보다 커야 합니다: {v:g}"
        if not 0 <= self.fg < 1:
            return f"평탄 구간 비율 fg는 0 이상 1 미만이어야 합니다: {self.fg:g}"
        elastic = t * t * thickness / (2 * self.modulus)
        if g * (1 - self.fg) > elastic:
            return ""
        given = (f"(최대 응력 {t:g} MPa, 두께 {thickness:g} mm, 강성 계수 {self.modulus:g} MPa, "
                 f"파괴 에너지 {g:g} N/mm)")
        if g <= elastic:
            return (f"최대 응력까지 늘어나는 데 드는 에너지 {elastic:.4g} N/mm가 파괴 에너지보다 작지 않아 떨어지는 구간이 "
                    f"없습니다{given} — 파괴 에너지나 강성 계수를 키우거나 최대 응력을 낮추세요")
        return (f"평탄 구간 비율 fg {self.fg:g}가 너무 커서 떨어지는 구간이 없습니다: 이 값에서는 "
                f"{1 - elastic / g:.4g}보다 작아야 합니다{given}")

    def points(self, thickness: float, rate: float | None = None) -> tuple[float, float, float, float]:
        """(최대 응력 T, 탄성 끝 d1, 평탄 끝 d2, 파단 df). 성립하지 않으면 INVALID_INPUT."""
        why = self.issue(thickness, rate)
        if why:
            raise MatfitError(ErrorCode.INVALID_INPUT, why)
        t, g = self.strength_at(rate), self.energy_at(rate)
        d1 = t * thickness / self.modulus
        d2 = d1 + self.fg * g / t
        return t, d1, d2, d2 + 2 * (g * (1 - self.fg) - t * d1 / 2) / t

    def traction(self, delta: np.ndarray, thickness: float, rate: float | None = None) -> np.ndarray:
        """벌어짐 δ ≥ 0(단조 증가) → 응력. 음수 δ(눌림)는 0으로 본다."""
        t, d1, d2, df = self.points(thickness, rate)
        d = np.asarray(delta, dtype=float)
        return np.clip(np.minimum(t * np.minimum(d / d1, 1.0), t * (df - d) / (df - d2)), 0.0, None)


def work_at(delta: np.ndarray, stress: float, d1: float, d2: float, df: float) -> np.ndarray:
    """`ModeLaw.points`의 네 값으로 만든 법칙을 0부터 δ까지 적분한 면적당 일 N/mm(δ ≥ df면 파괴 에너지)."""
    d = np.clip(np.asarray(delta, dtype=float), 0.0, df)
    fall = np.maximum(d - d2, 0.0)
    return stress * (np.minimum(d, d1) ** 2 / (2 * d1) + np.clip(d, d1, d2) - d1 + fall - fall ** 2 / (2 * (df - d2)))


@dataclass(frozen=True, slots=True)
class CohesiveLaw:
    rho: float
    mode1: ModeLaw
    mode2: ModeLaw


def law_from_fields(fields: Mapping[str, float]) -> CohesiveLaw | None:
    """재료 필드(`plastic_erosion@1` cohesive 모드 결과, LS-DYNA 부호) → 법칙. cohesive 재료가 아니면(`emod` 없음) None.
    음수 T0·S0·G1C_0·G2C_0 = 속도 항 있음(크기가 값)."""
    if "emod" not in fields:
        return None
    f = fields

    def mode(modulus: str, s0: str, s1: str, edot_s: str, g0: str, g_inf: str, edot_g: str, fg: str) -> ModeLaw:
        rated_s, rated_g = f[s0] < 0, f[g0] < 0
        return ModeLaw(f[modulus], abs(f[s0]), abs(f[g0]), f.get(fg, 0.0),
                       -f[s1] if rated_s else 0.0, f[edot_s] if rated_s else 0.0,
                       f[g_inf] if rated_g else None, f[edot_g] if rated_g else 0.0)

    return CohesiveLaw(f["ro"], mode("emod", "t0", "t1", "edot_t", "g1c_0", "g1c_inf", "edot_g1", "fg1"),
                       mode("gmod", "s0", "s1", "edot_s", "g2c_0", "g2c_inf", "edot_g2", "fg2"))


__all__ = ["COHESIVE", "COH_BASE", "COH_PARAMS", "COH_REQUIRED", "CohesiveLaw", "ModeLaw", "law_from_fields",
           "uses_param", "work_at"]

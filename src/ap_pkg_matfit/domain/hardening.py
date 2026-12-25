"""경화 곡선 계수식(Swift, Hockett-Sherby, 가중 조합) → 유효소성변형률-응력 표.

- Swift: σ = K·(ε0 + εp)^n
- Hockett-Sherby(HS): σ = σs − (σs − σy)·exp(−m·εp^p)
- Swift-HS: σ = α·Swift + (1 − α)·HS

재료 파라미터(`<재료>.<이름>`) 묶음이 어느 식인지 정한다: Swift 세 계수만 → swift, `sigma_y`+HS 세 계수만 →
hs, 둘 다 + `hs_weight` → swift_hs. 표는 εp ∈ [0, eps_max]에 점 `CURVE_POINTS`개, 0 근처를 촘촘히(제곱 간격).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Mapping, NamedTuple

import numpy as np

SWIFT_KEYS = ("swift_k", "swift_e0", "swift_n")
HS_KEYS = ("hs_sat", "hs_m", "hs_p")
WEIGHT_KEY = "hs_weight"
EPS_MAX_KEY = "curve_eps_max"
HARDENING_KEYS = SWIFT_KEYS + HS_KEYS + (WEIGHT_KEY,)
CURVE_POINTS = 50
DEFAULT_EPS_MAX = 1.0
ETAN_PROBE = 0.05   # 등가 이선형 접선계수를 잴 소성변형률(근사 솔버용)

LawKind = Literal["swift", "hs", "swift_hs"]


@dataclass(frozen=True, slots=True)
class HardeningLaw:
    kind: LawKind
    swift_k: float = 0.0
    swift_e0: float = 0.0
    swift_n: float = 0.0
    hs_y: float = 0.0
    hs_sat: float = 0.0
    hs_m: float = 0.0
    hs_p: float = 0.0
    weight: float = 1.0          # Swift 몫 α (swift=1, hs=0)
    eps_max: float = DEFAULT_EPS_MAX

    def stress(self, eps: np.ndarray | float) -> np.ndarray:
        e = np.maximum(np.asarray(eps, dtype=float), 0.0)
        out = np.zeros_like(e)
        if self.weight > 0.0:
            out = out + self.weight * self.swift_k * (self.swift_e0 + e) ** self.swift_n
        if self.weight < 1.0:
            hs = self.hs_sat - (self.hs_sat - self.hs_y) * np.exp(-self.hs_m * e ** self.hs_p)
            out = out + (1.0 - self.weight) * hs
        return out

    def initial_yield(self) -> float:
        return float(self.stress(0.0))

    def table(self, n: int = CURVE_POINTS) -> tuple[np.ndarray, np.ndarray]:
        eps = self.eps_max * (np.arange(n, dtype=float) / (n - 1)) ** 2
        return eps, self.stress(eps)

    def equivalent_etan(self, e: float) -> float:
        """0~ETAN_PROBE 할선 경화율 H → 이선형 접선계수 Et = E·H/(E+H) (근사 솔버용)."""
        h = (float(self.stress(ETAN_PROBE)) - self.initial_yield()) / ETAN_PROBE
        h = max(h, 0.0)
        return e * h / (e + h) if e + h > 0 else 0.0

    def coefficients(self) -> dict[str, float]:
        """파라미터 이름 → 값(이 식이 쓰는 것만). HS 초기항복은 `sigma_y`."""
        d: dict[str, float] = {}
        if self.kind in ("swift", "swift_hs"):
            d.update(swift_k=self.swift_k, swift_e0=self.swift_e0, swift_n=self.swift_n)
        if self.kind in ("hs", "swift_hs"):
            d.update(sigma_y=self.hs_y, hs_sat=self.hs_sat, hs_m=self.hs_m, hs_p=self.hs_p)
        if self.kind == "swift_hs":
            d[WEIGHT_KEY] = self.weight
        return d


def law_from_params(p: Mapping[str, float]) -> tuple[HardeningLaw | None, list[tuple[str, str]]]:
    """한 재료의 파라미터(`name → 값`) → 경화식. 계수가 없으면 (None, []). 오류는 (이름, 메시지) 목록."""
    errs: list[tuple[str, str]] = []
    has_sw = [k in p for k in SWIFT_KEYS]
    has_hs = [k in p for k in HS_KEYS]
    if not any(has_sw) and not any(has_hs) and WEIGHT_KEY not in p:
        if EPS_MAX_KEY in p:
            errs.append((EPS_MAX_KEY, "curve_eps_max는 경화식 계수와 함께만 쓴다"))
        return None, errs
    if any(has_sw) and not all(has_sw):
        errs.append(("swift_k", f"Swift 계수는 셋 다 필요하다: {', '.join(SWIFT_KEYS)}"))
    if any(has_hs) and not all(has_hs):
        errs.append(("hs_sat", f"Hockett-Sherby 계수는 셋 다 필요하다: {', '.join(HS_KEYS)}"))
    sw, hs = all(has_sw), all(has_hs)
    if "etan" in p:
        errs.append(("etan", "경화식 계수와 etan은 함께 줄 수 없다(이선형 또는 곡선 중 하나)"))
    if hs and "sigma_y" not in p:
        errs.append(("sigma_y", "Hockett-Sherby에는 초기 항복 sigma_y가 필요하다"))
    if sw and not hs and "sigma_y" in p:
        errs.append(("sigma_y", "Swift만 쓸 때 초기 항복은 K·ε0^n이다: sigma_y를 빼라"))
    if sw and hs and WEIGHT_KEY not in p:
        errs.append((WEIGHT_KEY, "Swift와 Hockett-Sherby를 함께 쓰면 가중치 hs_weight(Swift 비중)가 필요하다"))
    if WEIGHT_KEY in p and not (sw and hs):
        errs.append((WEIGHT_KEY, "hs_weight는 Swift와 Hockett-Sherby 계수를 모두 줄 때만 쓴다"))
    if hs and "sigma_y" in p and p["hs_sat"] < p["sigma_y"]:
        errs.append(("hs_sat", f"포화 응력 hs_sat({p['hs_sat']})이 sigma_y({p['sigma_y']})보다 작다"))
    if errs:
        return None, errs
    kind: LawKind = "swift_hs" if sw and hs else ("swift" if sw else "hs")
    law = HardeningLaw(
        kind=kind,
        swift_k=p.get("swift_k", 0.0), swift_e0=p.get("swift_e0", 0.0), swift_n=p.get("swift_n", 0.0),
        hs_y=p.get("sigma_y", 0.0) if hs else 0.0, hs_sat=p.get("hs_sat", 0.0),
        hs_m=p.get("hs_m", 0.0), hs_p=p.get("hs_p", 0.0),
        weight={"swift": 1.0, "hs": 0.0}.get(kind, p.get(WEIGHT_KEY, 1.0)),
        eps_max=p.get(EPS_MAX_KEY, DEFAULT_EPS_MAX),
    )
    _, sig = law.table()
    if not (np.all(np.isfinite(sig)) and sig[0] > 0 and np.all(np.diff(sig) >= -1e-9 * max(1.0, sig[-1]))):
        return None, [("swift_k" if sw else "hs_sat", "경화 곡선이 양수·단조 증가가 아니다")]
    return law, []


# 재료 필드(MaterialProps.fields)에 계수를 싣는 이름. 인코더·판독기가 같은 표를 쓴다.
FIELD_OF = {"swift_k": "hr_swift_k", "swift_e0": "hr_swift_e0", "swift_n": "hr_swift_n",
            "sigma_y": "hr_hs_y", "hs_sat": "hr_hs_sat", "hs_m": "hr_hs_m", "hs_p": "hr_hs_p",
            WEIGHT_KEY: "hr_weight", EPS_MAX_KEY: "hr_eps_max"}
PARAM_OF = {v: k for k, v in FIELD_OF.items()}
KIND_CODE = {"swift": 1.0, "hs": 2.0, "swift_hs": 3.0}
CODE_KIND: dict[float, LawKind] = {1.0: "swift", 2.0: "hs", 3.0: "swift_hs"}


def law_fields(law: HardeningLaw) -> dict[str, float]:
    d = {FIELD_OF[k]: v for k, v in law.coefficients().items()}
    d["hr_kind"] = KIND_CODE[law.kind]
    d["hr_eps_max"] = law.eps_max
    return d


def law_from_fields(f: Mapping[str, float]) -> HardeningLaw | None:
    code = f.get("hr_kind")
    if code is None:
        return None
    kind = CODE_KIND.get(float(code))
    if kind is None or not math.isfinite(float(code)):
        raise ValueError(f"알 수 없는 경화식 코드: {code!r}")
    p = {PARAM_OF[k]: v for k, v in f.items() if k in PARAM_OF}
    law, errs = law_from_params(p)
    if law is None or law.kind != kind:
        raise ValueError(f"경화식 필드 오류: {errs or kind}")
    return law


# ---------------------------------------------------------------- 변형률 속도 항(Cowper–Symonds, 계약 stage29 §17)
# σ = σs(εp)·β, β = 1 + (ε̇/C)^(1/p). `*MAT_024` 둘째 카드 C·P(LCSS가 곡선이면 곡선 전체에 β가 걸린다, VP = 0).
# 재료 필드 이름은 LS-DYNA 칸 이름 "c"·"p"다. 값이 없으면 필드도 없고 카드 칸은 지금처럼 0.0(속도 효과 없음)이다.
RATE_C_KEY = "cs_c"
RATE_P_KEY = "cs_p"
RATE_KEYS = (RATE_C_KEY, RATE_P_KEY)
RATE_FIELDS = ((RATE_C_KEY, "c"), (RATE_P_KEY, "p"))      # (파라미터, 재료 필드)
# 시작값을 넣는 곳(검사 글·[재료 추천] 안내): 재료 표의 속도 항 열(경화식·동적 계수 묶음, PKG·압축 시편 보기 모두)
RATE_WHERE = "시편 설계 탭 재료 표의 속도 항 C·p 칸([경화식·동적 계수 열 보기])"
RATE_PAIR_MSG = f"속도 항 C(cs_c)와 p(cs_p)는 함께 있어야 합니다 — {RATE_WHERE}에 둘 다 넣거나 함께 찾으세요"
# 시작값이 없을 때 안내에 드는 예(시험으로 잰 값 — 교과서 값 "알루미늄 C 6500 /s·p 4"(Jones, Structural Impact)보다 실제 합금에 가깝다)
RATE_EXAMPLE = "6061-T6 시험 평균 C 1.288e6 /s · p 4, Hsu & Jones 2004"


class RateStart(NamedTuple):
    """속도 항 키의 참고값(분류된 재료 계열의 추정 항목): 찾을 때 시작값·탐색 범위, 고정할 때 값."""
    typical: float
    lower: float
    upper: float
    label: str                  # 계열 이름(사용자 글)


def rate_factor(rate: float, c: float, p: float) -> float:
    """Cowper–Symonds 배율 β = 1 + (ε̇/C)^(1/p). C·p가 0 이하(속도 항 없음)이거나 ε̇ ≤ 0이면 1."""
    if not (c > 0.0 and p > 0.0 and rate > 0.0):
        return 1.0
    return 1.0 + (rate / c) ** (1.0 / p)

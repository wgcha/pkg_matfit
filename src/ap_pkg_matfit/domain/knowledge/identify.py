"""변수 선택 계산(단계 22 K3 §7): 어떤 재료 파라미터를 피팅하고 어떤 것을 고정할지, 몇 개까지 맞출지.

두 근거(모두 선형 근사 추정 — 화면·에이전트에 "추정"으로 표시):
- **doe**(첫 DOE 뒤): 정규화 키 u_j = (φ_j − c_j)/w_j ∈ [−1, 1](φ = ln θ(로그 키) 또는 θ)에 특징 z_k(케이스 지표,
  모두 양수면 ln)를 최소제곱 회귀 → S_kj = b_kj/σ_k(반폭만큼 움직일 때 잡음 몇 배).
- **prior**(실행 없음, 굽힘 시험만): 중심 단면 적층의 굽힘 강성 몫 s_i = E_i·I_i^(n)/D(Σ s_i = 1) → 특징 ln D에 대해
  S_kj = s_{k,j}·w_j/σ_k(w = 카탈로그 range의 ln 반폭, 없으면 자동 범위 ln 2).
- **섞임**(DOE + 실행에 없는 `static_e` 키, `combine_sensitivity`): 행을 같은 열(키 합집합)에 쌓는다 — 블록 대각이
  아니다. 사전 행은 자기가 의존하는 모든 `static_e` 키의 전 미분을 갖고, DOE가 이미 잰 PKG(강성 특징 + 그 적층의
  `static_e` 키를 움직임)에는 사전 행을 더하지 않는다(같은 양 이중 계산 금지). 대신 그 PKG 케이스의 DOE 행이 실행에
  없는 `static_e` 열을 몫 비율로 채운다(굽힘 특징은 `static_e`에 D로만 의존 — 사전 근거와 같은 가정).
- **rule**: 카탈로그 `fix: always`, `identifiable_by`(이 시험으로 정해지지 않음).

판정(§7.4): 중요도 δ_j = ‖S_:j‖₂(< 0.5 → 고정 `INSENSITIVE`), 공선성 지수 γ_K = 1/√λ_min(S̃_Kᵀ S̃_K)(열 정규화,
Brun 2001, 쌍마다 > 10 → 묶음), 정해지는 방향 수 r_eff = #{σ_i(S) ≥ 1}, 열 피벗 탐욕 선택(Golub 1965, 잔차 열 노름
≥ 1, 상한 cap = max(1, min(r_eff, ⌊budget/10⌋))), Cramér–Rao CR_j = √((SᵀS)⁻¹)_jj(> 0.5면 가지치기), 부트스트랩
선택 안정성(B = 200, 선택 비율 < 0.8 → `UNSTABLE`).

순수 계산(numpy만, 파일 IO 없음). 같은 입력이면 같은 출력(부트스트랩은 시드로 결정)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from ..digest import DigestThresholds, sig4
from ..search_bounds import AUTO_RATIO
from .stack import StackLayer

# ---------------------------------------------------------------- 기준값(시험으로 고정)

EVALS_PER_KEY = 10                 # 변수 하나에 평가 10회(= ui.stage_model.EVALS_PER_VARIABLE)
DEFAULT_NOISE = 0.05               # 반복 곡선 < 3개일 때 특징 CoV
MIN_NOISE = 0.01                   # 잡음 하한(CoV)
DELTA_MIN = 0.5                    # δ < 0.5 → 둔감해서 고정
GAMMA_MAX = 10.0                   # γ > 10 → 함께 움직임
SINGULAR_MIN = 1.0                 # r_eff: 특이값 ≥ 1(잡음 1배)
RESIDUAL_MIN = 1.0                 # 탐욕 선택: 잔차 열 노름 ≥ 1
CR_MAX = 0.5                       # Cramér–Rao 표준편차(반폭 단위) 상한
BOOTSTRAP_B = 200
STABLE_MIN = 0.8                   # 부트스트랩 선택 비율 하한
CI_PERCENTILES = (10.0, 90.0)      # δ 구간
NONLINEAR_R2 = 0.5                 # 특징 R² < 0.5 이고
NONLINEAR_RESID = 2.0              # 잔차 표준편차 ÷ σ ≥ 2 → 비선형
AUTO_HALF_WIDTH = math.log(AUTO_RATIO)     # 자동 범위 ×0.5~2의 ln 반폭 = ln 2
SEED_TAG = "fit_advise"            # 부트스트랩 시드 = derive_seed(StagePlan.seed, SEED_TAG)
_THR = DigestThresholds()
IDENT_MIN = _THR.ident_min         # DOE 표본 n ≥ max(8, 3p) — A1 식별성과 같은 기준
IDENT_PER_KEY = _THR.ident_per_key
PRIOR_PARAM = "static_e"           # 사전 근거(굽힘 강성 몫)가 덮는 파라미터
STIFFNESS_METRIC = "stiffness"     # DOE 특징 중 사전 근거와 같은 양(케이스 굽힘 강성)
SOFT_E_MAX = 100.0                 # 연질층 E 상한(MPa) = 재료 모델 static_e의 보통 하한
_LAMBDA_EPS = 1e-12                # λ_min ≤ 이 값이면 γ = ∞(정확히 비례하는 열)
_TIE = 1e-9                        # 탐욕 선택 동률(상대) — 앞 키가 이긴다

BASES = ("doe", "prior", "rule")
ACTIONS = ("fit", "fix", "either")
ACTION_KO = {"fit": "피팅", "fix": "고정", "either": "선택"}
FLAGS: tuple[str, ...] = ("INSUFFICIENT_SAMPLES", "BLOCK_PKG_APPROX", "NONLINEAR_FEATURE_EST",
                          "EVENT_FEATURES_EXCLUDED", "DEFAULT_NOISE", "BOOTSTRAP_UNSTABLE", "NO_STACK",
                          "SOFT_LAYER", "TAPE_CURVES")
FLAG_KO = {
    "INSUFFICIENT_SAMPLES": "DOE 점 부족(참고값표·적층 계산 기준으로 내려감)",
    "BLOCK_PKG_APPROX": "블록 PKG — 중심 단면 근사",
    "NONLINEAR_FEATURE_EST": "비선형 곡선 지표 — 영향이 작아서 고정 추천을 하지 않음",
    "EVENT_FEATURES_EXCLUDED": "파손 여부가 표본마다 달라 파손 지표 제외",
    "DEFAULT_NOISE": "반복 시험 3개 미만 — 시험 산포 5% 가정",
    "BOOTSTRAP_UNSTABLE": "부트스트랩에서 선택이 흔들림",
    "NO_STACK": "적층 계산 근거 없음(적층 PKG가 아님 또는 탄성계수 없음)",
    "SOFT_LAYER": "층 사이 테이프·점접착제가 미끄러져 적층 계산 근거를 쓰지 않음",
    "TAPE_CURVES": "시편의 하중 곡선을 계산해 판정",
}
REASONS: tuple[str, ...] = ("IDENTIFIED", "NO_ESTIMATE", "INSENSITIVE", "COLLINEAR", "WEAK", "BUDGET", "RANK",
                            "POORLY_DETERMINED", "UNSTABLE", "RULE_FIX_ALWAYS", "NOT_IDENTIFIABLE_BY_TEST",
                            "TAPE_WEAK", "TAPE_SAME_SHAPE", "TAPE_NO_COUPON", "TAPE_OTHER_VALUE")
REASON_KO = {
    "IDENTIFIED": "데이터로 정해짐",
    "NO_ESTIMATE": "수치 근거 없음 — 시험별 기본 피팅 변수 유지",
    "INSENSITIVE": "영향 작음 — 범위 전체를 바꿔도 변화가 시험 산포보다 작음",
    "COLLINEAR": "다른 변수와 효과가 겹침 — 고른 변수와 따로 정할 수 없음",
    "WEAK": "영향 약함 — 남은 방향의 변화가 시험 산포 수준",
    "BUDGET": "시도 횟수 한도 기준 변수 수 초과",
    "RANK": "데이터가 구별하는 방향 수 초과 — 데이터로 정할 수 있는 변수 수(r_eff)만큼만 피팅",
    "POORLY_DETERMINED": "추정 불확도가 큼(Cramér–Rao > 0.5)",
    "UNSTABLE": "표본을 바꾸면 판정이 흔들림(부트스트랩)",
    "RULE_FIX_ALWAYS": "참고값표 규칙: 늘 고정",
    "NOT_IDENTIFIABLE_BY_TEST": "참고값표 규칙: 이 시험으로 정해지지 않음",
    "TAPE_WEAK": "정하기 어려움 — 값을 바꿔도 시편의 하중 곡선이 거의 바뀌지 않음",
    "TAPE_SAME_SHAPE": "정하기 어려움 — 다른 테이프 값을 바꿀 때와 하중 곡선이 같은 모양으로 바뀜",
    "TAPE_NO_COUPON": "정하기 어려움 — 이 값을 정하는 시험(수직 방향은 DCB나 테이프 고속, 전단 방향은 ENF나 테이프 고속 전단)의 케이스가 없음",
    "TAPE_OTHER_VALUE": "이 시험으로 정하는 값이 아님(DCB·ENF는 강도와 파괴 에너지, 테이프 고속은 수직 방향과 테이프 고속 전단은 전단 방향의 강도와 파괴 에너지를 정하는 시험)",
}
FIXED_SOURCES = ("baseline", "history", "catalog")
FIXED_SOURCE_KO = {"baseline": "기준값", "history": "이력 중앙값", "catalog": "참고값표 대표값"}
_FAILURE_METRICS = ("failure_energy", "failure_stress", "failure_displacement")


def min_samples(n_keys: int) -> int:
    """DOE 표본이 충분하려면 n ≥ max(ident_min, ident_per_key × 키 수)."""
    return max(IDENT_MIN, IDENT_PER_KEY * int(n_keys))


def budget_cap(budget: int | None) -> int | None:
    """예산 기준 변수 상한 max(1, ⌊budget/10⌋). 자동(None)이면 None."""
    return None if budget is None else max(1, int(budget) // EVALS_PER_KEY)


# ---------------------------------------------------------------- 출력

@dataclass(frozen=True, slots=True)
class KeyAdvice:
    key: str
    action: str                                  # fit | fix | either
    reasons: tuple[str, ...]
    delta: float | None = None                   # δ_j = ‖S_:j‖
    delta_ci: tuple[float, float] | None = None  # 부트스트랩 10~90%
    cr: float | None = None                      # 고른 키의 Cramér–Rao(반폭 단위)
    share: float | None = None                   # 사전 근거: 굽힘 강성 몫
    fixed_value: float | None = None             # 고정·선택 키를 고정할 때 값
    fixed_source: str = ""                       # baseline | history | catalog

    def as_json(self) -> dict[str, Any]:
        return {"key": self.key, "action": self.action, "reasons": list(self.reasons), "delta": sig4(self.delta),
                "delta_ci": None if self.delta_ci is None else [sig4(self.delta_ci[0]), sig4(self.delta_ci[1])],
                "cr": sig4(self.cr), "share": sig4(self.share), "fixed_value": sig4(self.fixed_value),
                "fixed_source": self.fixed_source}


@dataclass(frozen=True, slots=True)
class CollinearGroup:
    keys: tuple[str, ...]
    gamma: float                                 # γ_K(∞ = 정확히 비례)

    def as_json(self) -> dict[str, Any]:
        return {"keys": list(self.keys), "gamma": sig4(self.gamma)}       # ∞ → null


@dataclass(frozen=True, slots=True)
class FitAdvice:
    """변수 추천(추정). `budget` None = 자동 평가 수(cap = r_eff). `cap` 0 = 수치 근거가 없고 예산도 자동(상한 없음)."""
    stage_id: str
    basis: str                                   # doe | prior | rule
    n_samples: int
    features: tuple[str, ...]
    r_eff: int
    cap: int
    budget: int | None
    keys: tuple[KeyAdvice, ...]
    groups: tuple[CollinearGroup, ...] = ()
    flags: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    estimate: bool = True

    def key(self, key: str) -> KeyAdvice | None:
        return next((k for k in self.keys if k.key == key), None)

    def keys_with(self, action: str) -> tuple[str, ...]:
        return tuple(k.key for k in self.keys if k.action == action)

    def as_json(self) -> dict[str, Any]:
        return {"stage_id": self.stage_id, "basis": self.basis, "estimate": True, "n_samples": self.n_samples,
                "features": list(self.features), "r_eff": self.r_eff, "cap": self.cap, "budget": self.budget,
                "keys": [k.as_json() for k in self.keys], "groups": [g.as_json() for g in self.groups],
                "flags": list(self.flags), "notes": list(self.notes)}


def ordered_flags(flags: Iterable[str]) -> tuple[str, ...]:
    """플래그를 어휘 순서로(중복 제거)."""
    got = set(flags)
    return tuple(f for f in FLAGS if f in got)


# ---------------------------------------------------------------- 사전 근거: 굽힘 강성 몫

def bending_shares(stack: Sequence[StackLayer], moduli: Mapping[str, float]) -> dict[str, float]:
    """중심 단면 층의 굽힘 강성 몫(재료별 합, Σ = 1). z_n = Σ E b h z / Σ E b h(중립축),
    D = Σ E_i b_i [h_i³/12 + h_i (z_i − z_n)²], s_i = E_i b_i [h_i³/12 + h_i (z_i − z_n)²] / D.
    층의 재료 탄성계수가 없거나 양수가 아니면 {}(그 PKG는 사전 근거 없음)."""
    layers = [s for s in stack if s.thickness > 0 and s.width > 0]
    if not layers:
        return {}
    e: list[float] = []
    for s in layers:
        v = moduli.get(s.material)
        if v is None or not math.isfinite(float(v)) or float(v) <= 0:
            return {}
        e.append(float(v))
    ea = sum(ei * s.width * s.thickness for ei, s in zip(e, layers))
    zn = sum(ei * s.width * s.thickness * s.z_center for ei, s in zip(e, layers)) / ea
    parts = [ei * s.width * (s.thickness ** 3 / 12.0 + s.thickness * (s.z_center - zn) ** 2)
             for ei, s in zip(e, layers)]
    d = sum(parts)
    if not d > 0:
        return {}
    out: dict[str, float] = {}
    for s, p in zip(layers, parts):
        out[s.material] = out.get(s.material, 0.0) + p / d
    return dict(sorted(out.items()))


def soft_interlayers(stack: Sequence[StackLayer], moduli: Mapping[str, float]) -> tuple[str, ...]:
    """다른 층 사이에 낀 연질층(E < SOFT_E_MAX: 테이프·점접착제)의 재료. 이런 층은 전단으로 미끄러져 위·아래 층이 따로
    굽으므로 완전 접합을 가정한 `bending_shares`를 쓰면 안 된다 — 몫은 0에 가깝지만 실제 굽힘 강성에는 크게 듣는다."""
    return tuple(dict.fromkeys(s.material for s in stack[1:-1]
                               if (e := moduli.get(s.material)) is not None and float(e) < SOFT_E_MAX))


def log_half_width(lo: float, hi: float) -> float | None:
    """[lo, hi](양수)의 ln 반폭. 쓸 수 없으면 None."""
    if not (math.isfinite(lo) and math.isfinite(hi) and 0 < lo < hi):
        return None
    return 0.5 * (math.log(hi) - math.log(lo))


def prior_sensitivity(shares: Sequence[Mapping[str, float]], keys: Sequence[str],
                      half_widths: Mapping[str, float], sigma: Sequence[float]) -> np.ndarray:
    """사전 S(행 = PKG마다 특징 ln D, 열 = `static_e` 키): S_kj = s_{k, 재료(j)}·w_j/σ_k."""
    out = np.zeros((len(shares), len(keys)), dtype=float)
    for k, sh in enumerate(shares):
        for j, key in enumerate(keys):
            out[k, j] = float(sh.get(key.partition(".")[0], 0.0)) * float(half_widths.get(key, AUTO_HALF_WIDTH)) \
                / float(sigma[k])
    return out


# ---------------------------------------------------------------- DOE 근거

@dataclass(frozen=True, slots=True)
class FeatureTable:
    """DOE 표본의 특징(케이스 지표). `values` = n × m(유한), `observed` = 특징마다 관측값(첫 표본의 지표 observed)."""
    ids: tuple[str, ...]
    values: np.ndarray = field(compare=False)
    observed: tuple[float | None, ...] = ()
    excluded_event: bool = False


def _num(v: object) -> float:
    if isinstance(v, bool) or v is None:
        return float("nan")
    try:
        return float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float("nan")


def doe_features(evaluations: Sequence[Sequence[Mapping[str, Any]]], cases: Sequence[str],
                 metrics: Sequence[str]) -> FeatureTable:
    """표본마다 케이스 평가(JSON dict: case_id·failure_match·metrics[name, simulated, observed]) → 특징 표.
    특징 ID `"<case>:<metric>"`(케이스 순서 × 지표 순서). 표본 중 하나라도 유한하지 않은 특징은 뺀다. 한 케이스의
    `failure_match`가 표본 사이에서 바뀌면 그 케이스의 `failure_*` 지표를 뺀다(`excluded_event`)."""
    n = len(evaluations)
    per_case: list[dict[str, Mapping[str, Any]]] = [
        {str(e.get("case_id")): e for e in evs if isinstance(e, Mapping)} for evs in evaluations]
    ids: list[str] = []
    cols: list[np.ndarray] = []
    obs: list[float | None] = []
    excluded = False
    for c in cases:
        states = {repr(pc.get(c, {}).get("failure_match")) for pc in per_case}
        event_changes = len(states) > 1
        for m in metrics:
            if event_changes and m in _FAILURE_METRICS:
                excluded = True
                continue
            vals = np.full(n, np.nan)
            first_obs: float | None = None
            for i, pc in enumerate(per_case):
                ev = pc.get(c)
                mr = next((x for x in (ev or {}).get("metrics") or () if isinstance(x, Mapping)
                           and x.get("name") == m), None)
                if mr is None:
                    continue
                vals[i] = _num(mr.get("simulated"))
                o = _num(mr.get("observed"))
                if first_obs is None and math.isfinite(o):
                    first_obs = o
            if n and bool(np.isfinite(vals).all()):
                ids.append(f"{c}:{m}")
                cols.append(vals)
                obs.append(first_obs)
    values = np.column_stack(cols) if cols else np.zeros((n, 0))
    return FeatureTable(tuple(ids), values, tuple(obs), excluded)


def log_features(values: np.ndarray) -> tuple[np.ndarray, tuple[bool, ...]]:
    """특징 열마다 모든 값 > 0이면 z = ln y, 아니면 z = y."""
    v = np.asarray(values, dtype=float)
    z = v.copy()
    logs = []
    for k in range(v.shape[1]):
        lg = bool((v[:, k] > 0).all())
        if lg:
            z[:, k] = np.log(v[:, k])
        logs.append(lg)
    return z, tuple(logs)


def feature_noise(cov: float | None, is_log: bool, scale: float | None) -> tuple[float, bool]:
    """특징 잡음 σ(z 좌표)와 기본 잡음(5%)을 썼는지. `cov` = 반복 곡선 CoV(비율, 없으면 기본), 하한 1%.
    ln 특징이면 σ = CoV, 아니면 σ = CoV·|관측 평균|(`scale`)."""
    used_default = cov is None or not math.isfinite(cov)
    c = DEFAULT_NOISE if used_default else float(cov)  # type: ignore[arg-type]
    c = max(c, MIN_NOISE)
    if is_log:
        return c, used_default
    s = abs(float(scale)) if scale is not None and math.isfinite(float(scale)) and float(scale) != 0 else 1.0
    return c * s, used_default


def normalize_points(points: Sequence[Mapping[str, float]], keys: Sequence[str],
                     box: Mapping[str, tuple[float, float]], log_keys: Iterable[str] = ()) -> np.ndarray:
    """u_j = (φ_j − c_j)/w_j: φ = ln θ(로그 키, 상자·값이 양수일 때) 또는 θ, 중심·반폭은 DOE 상자(φ 공간).
    상자가 없거나 폭이 0이면 표본 범위. 그래도 폭이 0이면 u = 0."""
    logs = set(log_keys)
    n = len(points)
    u = np.zeros((n, len(keys)), dtype=float)
    for j, k in enumerate(keys):
        a = np.array([float(p[k]) for p in points], dtype=float)
        lo, hi = box.get(k, (float("nan"), float("nan")))
        lo, hi = float(lo), float(hi)
        if not (math.isfinite(lo) and math.isfinite(hi) and hi > lo):
            lo, hi = (float(a.min()), float(a.max())) if n else (0.0, 0.0)
        if k in logs and lo > 0 and n and bool((a > 0).all()):
            a, lo, hi = np.log(a), math.log(lo), math.log(hi)
        w = 0.5 * (hi - lo)
        if w > 0:
            u[:, j] = (a - 0.5 * (hi + lo)) / w
    return u


@dataclass(frozen=True, slots=True, eq=False)
class SensitivityFit:
    """DOE 회귀 결과: S(m × p), 특징마다 R²·잔차 표준편차 ÷ σ·비선형 여부."""
    S: np.ndarray
    r2: np.ndarray
    resid_ratio: np.ndarray
    nonlinear: tuple[bool, ...]


def doe_sensitivity(z: np.ndarray, u: np.ndarray, sigma: Sequence[float]) -> SensitivityFit:
    """특징마다 z_k ≈ a_k + Σ_j b_kj u_j(numpy lstsq) → S_kj = b_kj/σ_k. R² < 0.5이고 잔차 표준편차 ÷ σ_k ≥ 2면
    비선형(그 Stage는 둔감 고정 추천을 하지 않는다). 변동이 없는 특징은 R² = 1."""
    z = np.asarray(z, dtype=float)
    u = np.asarray(u, dtype=float)
    sig = np.asarray(sigma, dtype=float)
    n, m = z.shape
    p = u.shape[1]
    if m == 0:
        return SensitivityFit(np.zeros((0, p)), np.zeros(0), np.zeros(0), ())
    x = np.column_stack([np.ones(n), u])
    coef, *_ = np.linalg.lstsq(x, z, rcond=None)
    resid = z - x @ coef
    ss_res = (resid ** 2).sum(axis=0)
    ss_tot = ((z - z.mean(axis=0)) ** 2).sum(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        r2 = np.where(ss_tot > 0, 1.0 - ss_res / np.where(ss_tot > 0, ss_tot, 1.0), 1.0)
    dof = max(n - p - 1, 1)
    ratio = np.sqrt(ss_res / dof) / sig
    nonlinear = tuple(bool(r2[k] < NONLINEAR_R2 and ratio[k] >= NONLINEAR_RESID) for k in range(m))
    return SensitivityFit(coef[1:].T / sig[:, None], r2, ratio, nonlinear)


def bootstrap_sensitivities(z: np.ndarray, u: np.ndarray, sigma: Sequence[float], *, seed: int,
                            n_boot: int = BOOTSTRAP_B) -> tuple[np.ndarray, ...]:
    """DOE 행 복원 추출 B번의 S(시드 고정 → 같은 입력이면 같은 결과)."""
    z = np.asarray(z, dtype=float)
    u = np.asarray(u, dtype=float)
    n = z.shape[0]
    if n == 0:
        return ()
    rng = np.random.default_rng(int(seed))
    idx = rng.integers(0, n, size=(int(n_boot), n))
    return tuple(doe_sensitivity(z[i], u[i], sigma).S for i in idx)


def doe_half_widths(points: Sequence[Mapping[str, float]], keys: Sequence[str],
                    box: Mapping[str, tuple[float, float]], log_keys: Iterable[str] = ()) -> dict[str, float]:
    """DOE 정규화(`normalize_points`)의 u 한 단위가 ln θ로 얼마인지(키마다): 로그 키 = ln 반폭, 선형 키 = 반폭 ÷ 중심
    (중심에서 ln θ로 근사). 사전 몫(∂ln D/∂ln E)을 DOE 열 단위로 바꿀 때 쓴다. 쓸 수 없으면 0."""
    logs = set(log_keys)
    out: dict[str, float] = {}
    for k in keys:
        a = np.array([float(p[k]) for p in points], dtype=float)
        lo, hi = (float(v) for v in box.get(k, (float("nan"), float("nan"))))
        if not (math.isfinite(lo) and math.isfinite(hi) and hi > lo):
            lo, hi = (float(a.min()), float(a.max())) if len(a) else (0.0, 0.0)
        if k in logs and lo > 0 and len(a) and bool((a > 0).all()):
            out[k] = 0.5 * (math.log(hi) - math.log(lo))
        else:
            mid = 0.5 * (hi + lo)
            out[k] = 0.5 * (hi - lo) / abs(mid) if mid != 0 and hi > lo else 0.0
    return out


@dataclass(frozen=True, slots=True)
class PkgPrior:
    """PKG 하나의 사전 근거(특징 ln D): 재료 → 굽힘 강성 몫, 잡음 σ(ln), 그 PKG를 쓰는 케이스, 특징 ID."""
    feature: str
    shares: Mapping[str, float]
    sigma: float
    cases: tuple[str, ...] = ()


def is_prior_key(key: str) -> bool:
    """사전 근거(굽힘 강성 몫)가 덮는 키(`<재료>.static_e`)."""
    return key.partition(".")[2] == PRIOR_PARAM


def _material(key: str) -> str:
    return key.partition(".")[0]


@dataclass(frozen=True, slots=True, eq=False)
class Combined:
    """DOE 행과 사전 행을 같은 열(`keys`)에 쌓은 S. `prior_features` = 더한 사전 행의 특징 ID, `prior_pkgs` = 그 PKG,
    `extended` = DOE 행을 몫으로 채운 열(실행에 없는 `static_e` 키)."""
    S: np.ndarray
    keys: tuple[str, ...]
    prior_features: tuple[str, ...]
    prior_pkgs: tuple[PkgPrior, ...]
    extended: tuple[str, ...]


def combine_sensitivity(keys: Sequence[str], pkgs: Sequence[PkgPrior], widths: Mapping[str, float], *,
                        doe_S: np.ndarray | None = None, doe_keys: Sequence[str] = (),
                        doe_features: Sequence[str] = (), doe_widths: Mapping[str, float] | None = None,
                        doe_ln_sigma: Sequence[float] = ()) -> Combined:
    """후보 `keys`(순서 유지)의 S를 행으로 쌓는다(블록 대각 아님 — 행이 의존하는 키에는 그 미분을 넣는다).

    - 열 = 후보 중 DOE 키 + 어느 PKG 적층에든 재료가 있는 `static_e` 키.
    - DOE 행(`doe_S`, 열 = `doe_keys` 전부 — 후보가 아닌 DOE 키도 몫 보정에 쓴다): DOE 열은 그대로. 행의 케이스가
      PKG p에 속하면 실행에 없는 `static_e` 열 j′를 굽힘 강성 사슬로 채운다: S_kj′ = h_k·s_j′·w_j′(굽힘 특징은
      `static_e`에 D로만 의존 — 사전 근거와 같은 가정). h_k = ∂z_k/∂ln D ÷ σ_k:
      DOE가 p 적층의 `static_e` 키를 움직였으면 DOE로 보정 — a_j = s_j·w_j^DOE(DOE `static_e` 열),
      h_k = Σ_j S_kj a_j / Σ_j a_j²; 움직이지 않았고 행이 강성 특징이면 그 행이 ln D 자체라 h_k = 1/σ_k(사전 도함수
      s_j′·w_j′/σ_k, σ_k = `doe_ln_sigma[k]` = 그 DOE 특징의 ln 잡음, 없으면 PKG σ). 그 밖의 칸은 0.
    - 사전 행(PKG마다 ln D): 그 PKG의 모든 `static_e` 후보 키에 대한 전 미분 S_j = s_j·w_j/σ(w = DOE 키면 DOE 반폭
      `doe_widths`, 아니면 `widths`). DOE가 그 PKG 케이스의 강성 특징을 가졌으면 더하지 않는다(같은 관측 — 위처럼
      그 DOE 강성 행에 들어감, 이중 계산·행 나눔 금지). 0인 행은 뺀다."""
    keys = tuple(keys)
    doe_keys = tuple(doe_keys)
    doe_widths = dict(doe_widths or {})
    doe_S = np.zeros((0, len(doe_keys))) if doe_S is None else np.asarray(doe_S, dtype=float)
    known = {m for p in pkgs for m, v in p.shares.items() if v > 0}
    cols = tuple(k for k in keys if k in doe_keys or (is_prior_key(k) and _material(k) in known))
    col_of = {k: i for i, k in enumerate(cols)}
    new_cols = [k for k in cols if k not in doe_keys]

    def calib(p: PkgPrior) -> np.ndarray:
        """DOE 열마다 a_j = s_j·w_j^DOE(`static_e` 키만, 아니면 0)."""
        return np.array([float(p.shares.get(_material(k), 0.0)) * float(doe_widths.get(k, 0.0))
                         if is_prior_key(k) else 0.0 for k in doe_keys], dtype=float)

    a_of = {id(p): calib(p) for p in pkgs}
    pkg_of_case: dict[str, PkgPrior] = {}
    for p in pkgs:
        for c in p.cases:
            pkg_of_case.setdefault(c, p)
    rows: list[np.ndarray] = []
    extended: set[str] = set()
    for k in range(doe_S.shape[0]):
        row = np.zeros(len(cols))
        for j, dk in enumerate(doe_keys):
            if dk in col_of:
                row[col_of[dk]] = doe_S[k, j]
        case, _, metric = (doe_features[k] if k < len(doe_features) else "").partition(":")
        p = pkg_of_case.get(case)
        if p is not None and new_cols:
            a = a_of[id(p)]
            aa = float(a @ a)
            h: float | None = None
            if aa > 0:                                      # DOE가 적층 static_e를 움직임 → DOE로 보정
                h = float(doe_S[k] @ a) / aa
            elif metric == STIFFNESS_METRIC:                # 강성 행 = ln D → 사전 도함수(그 행의 σ)
                sig = float(doe_ln_sigma[k]) if k < len(doe_ln_sigma) else float(p.sigma)
                h = 1.0 / sig if math.isfinite(sig) and sig > 0 else None
            if h is not None:
                for nk in new_cols:
                    s = float(p.shares.get(_material(nk), 0.0))
                    if s > 0 and is_prior_key(nk):
                        row[col_of[nk]] = h * s * float(widths.get(nk, AUTO_HALF_WIDTH))
                        extended.add(nk)
        rows.append(row)
    feats: list[str] = []
    used: list[PkgPrior] = []
    doe_cases_stiff = {f.partition(":")[0] for f in doe_features if f.partition(":")[2] == STIFFNESS_METRIC}
    for p in pkgs:
        if set(p.cases) & doe_cases_stiff:
            continue
        row = np.zeros(len(cols))
        for k in cols:
            s = float(p.shares.get(_material(k), 0.0))
            if s > 0 and is_prior_key(k):
                w = doe_widths.get(k, 0.0) if k in doe_keys else widths.get(k, AUTO_HALF_WIDTH)
                row[col_of[k]] = s * float(w) / float(p.sigma)
        if bool(np.any(row != 0)):
            rows.append(row)
            feats.append(p.feature)
            used.append(p)
    S = np.vstack(rows) if rows else np.zeros((0, len(cols)))
    return Combined(S, cols, tuple(feats), tuple(used), tuple(k for k in cols if k in extended))


# ---------------------------------------------------------------- 판정

def importance(S: np.ndarray) -> np.ndarray:
    """δ_j = ‖S_:j‖₂."""
    S = np.asarray(S, dtype=float)
    return np.sqrt((S ** 2).sum(axis=0)) if S.size else np.zeros(S.shape[1] if S.ndim == 2 else 0)


def effective_rank(S: np.ndarray) -> int:
    """r_eff = S의 특이값 중 ≥ 1인 개수(정해지는 방향 수)."""
    S = np.asarray(S, dtype=float)
    if S.size == 0:
        return 0
    return int((np.linalg.svd(S, compute_uv=False) >= SINGULAR_MIN).sum())


def collinearity_index(S: np.ndarray, cols: Sequence[int]) -> float:
    """γ_K = 1/√λ_min(S̃_Kᵀ S̃_K), S̃ = 열 노름으로 나눈 S. 노름 0인 열이 있거나 λ_min ≈ 0이면 ∞."""
    sub = np.asarray(S, dtype=float)[:, list(cols)]
    norms = np.sqrt((sub ** 2).sum(axis=0))
    if sub.size == 0 or not bool((norms > 0).all()):
        return math.inf
    sn = sub / norms
    lam = float(np.linalg.eigvalsh(sn.T @ sn)[0])
    return math.inf if lam <= _LAMBDA_EPS else 1.0 / math.sqrt(lam)


def cramer_rao(S: np.ndarray, cols: Sequence[int]) -> np.ndarray:
    """CR_j = √((SᵀS)⁻¹)_jj(고른 열 집합). 특이하면 모두 ∞."""
    sub = np.asarray(S, dtype=float)[:, list(cols)]
    if not len(cols):
        return np.zeros(0)
    try:
        inv = np.linalg.inv(sub.T @ sub)
    except np.linalg.LinAlgError:
        return np.full(len(cols), math.inf)
    d = np.diag(inv)
    return np.where(d > 0, np.sqrt(np.abs(d)), math.inf)


@dataclass(frozen=True, slots=True)
class _Pick:
    delta: np.ndarray
    insensitive: tuple[bool, ...]
    selected: tuple[int, ...]       # CR 가지치기 뒤 남은 키(고른 순서)
    dropped: tuple[int, ...]        # CR 가지치기로 뺀 키
    over_cap: tuple[int, ...]       # 잔차 ≥ 1이지만 cap을 넘은 키
    cr: dict[int, float]
    r_eff: int
    cap: int
    rank_bound: bool                # cap을 정한 것이 r_eff(예산이 자동이거나 ⌊budget/10⌋ ≥ r_eff) → `RANK`, 아니면 `BUDGET`


def _greedy(S: np.ndarray, cand: Sequence[int], cap: int) -> tuple[list[int], list[int]]:
    """열 피벗 탐욕 선택: 잔차 열 노름이 가장 큰 열(동률이면 앞 열)을 고르고 나머지를 그 방향에 직교화.
    잔차 노름 ≥ 1인 동안. cap을 넘는 열은 `over`로(예산 또는 정해지는 방향 수 초과)."""
    r = np.asarray(S, dtype=float)[:, list(cand)].copy()
    active = list(range(len(cand)))
    picked: list[int] = []
    over: list[int] = []
    while active:
        norms = [float(np.linalg.norm(r[:, a])) for a in active]
        top = max(norms)
        if top < RESIDUAL_MIN:
            break
        pos = next(i for i, v in enumerate(norms) if v >= top * (1.0 - _TIE))
        a = active.pop(pos)
        (picked if len(picked) < cap else over).append(cand[a])
        q = r[:, a] / norms[pos]
        for b in active:
            r[:, b] -= q * float(q @ r[:, b])
    return picked, over


def _pick(S: np.ndarray, rule_fixed: Sequence[bool], *, cap_budget: int | None, allow_insensitive: bool) -> _Pick:
    S = np.asarray(S, dtype=float)
    p = S.shape[1]
    delta = importance(S)
    r_eff = effective_rank(S)
    cap = max(1, r_eff if cap_budget is None else min(r_eff, cap_budget))
    rank_bound = cap_budget is None or r_eff <= cap_budget
    insens = tuple(bool(allow_insensitive and not rule_fixed[j] and delta[j] < DELTA_MIN) for j in range(p))
    cand = [j for j in range(p) if not rule_fixed[j] and not insens[j]]
    picked, over = _greedy(S, cand, cap)
    sel = list(picked)
    dropped: list[int] = []
    cr = cramer_rao(S, sel)
    while len(sel) > 1:
        worst = int(np.argmax(cr))
        if not cr[worst] > CR_MAX:
            break
        dropped.append(sel.pop(worst))
        cr = cramer_rao(S, sel)
    return _Pick(delta, insens, tuple(sel), tuple(dropped), tuple(over),
                 {j: float(c) for j, c in zip(sel, cr)}, r_eff, cap, rank_bound)


def collinear_groups(S: np.ndarray, cols: Sequence[int]) -> list[tuple[tuple[int, ...], float]]:
    """쌍마다 γ > 10이면 묶고(합집합) 묶음마다 γ_K. 노름 0인 열은 빼고, 묶음 순서 = 첫 열 순서."""
    S = np.asarray(S, dtype=float)
    norms = importance(S)
    live = [j for j in cols if norms[j] > 0]
    parent = {j: j for j in live}

    def root(j: int) -> int:
        while parent[j] != j:
            parent[j] = parent[parent[j]]
            j = parent[j]
        return j

    for a_i, a in enumerate(live):
        for b in live[a_i + 1:]:
            if collinearity_index(S, (a, b)) > GAMMA_MAX:
                ra, rb = root(a), root(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
    groups: dict[int, list[int]] = {}
    for j in live:
        groups.setdefault(root(j), []).append(j)
    out = [(tuple(g), collinearity_index(S, g)) for g in groups.values() if len(g) > 1]
    return sorted(out, key=lambda t: t[0][0])


def advise(S: np.ndarray, keys: Sequence[str], *, budget: int | None = None,
           rules: Mapping[str, str] | None = None, bootstrap: Sequence[np.ndarray] | None = None,
           others: Sequence[str] = (), fixed: Mapping[str, tuple[float, str]] | None = None,
           shares: Mapping[str, float] | None = None, allow_insensitive: bool = True, stage_id: str = "",
           basis: str = "doe", n_samples: int = 0, features: Sequence[str] = (), flags: Iterable[str] = (),
           notes: Sequence[str] = ()) -> FitAdvice:
    """변수 추천. `S`(m × len(keys)) 열 = `keys`(수치 근거가 있는 키). `others` = 수치 근거가 없는 키(규칙만).
    `rules` = 키 → 규칙 고정 이유(`RULE_FIX_ALWAYS`·`NOT_IDENTIFIABLE_BY_TEST`). `bootstrap` = DOE 행을 복원 추출해
    다시 구한 S들(doe만). `fixed` = 키 → (고정값, 출처). `allow_insensitive` False = 비선형 특징이 있어 둔감 고정을
    하지 않는다.

    - 규칙 고정 → fix. δ < 0.5 → fix(`INSENSITIVE`).
    - 나머지에서 탐욕 선택(cap = max(1, min(r_eff, ⌊budget/10⌋)), 자동이면 max(1, r_eff)) → CR 가지치기 → fit.
    - 부트스트랩: fit인데 선택 비율 < 0.8, 또는 INSENSITIVE인데 δ 90% 분위 ≥ 0.5 → either(`UNSTABLE`).
    - CR로 뺀 키 → either(`POORLY_DETERMINED`), cap을 넘은 키 → either(cap을 예산이 정했으면 `BUDGET`, r_eff가
      정했으면 — 예산 자동이거나 ⌊budget/10⌋ ≥ r_eff — `RANK`), 그 밖 → either(같은 묶음에 고른 키가 있으면
      `COLLINEAR`, 아니면 `WEAK`).
    - 수치 근거 없는 키: 규칙 고정이 아니면 예산 상한(⌊budget/10⌋)까지 fit(`NO_ESTIMATE`), 넘으면 either(`BUDGET`)."""
    S = np.asarray(S, dtype=float)
    keys = tuple(keys)
    if S.ndim != 2 or S.shape[1] != len(keys):
        raise ValueError(f"S 열 수({S.shape})와 키 수({len(keys)})가 다르다")
    rules = dict(rules or {})
    fixed = dict(fixed or {})
    shares = dict(shares or {})
    flags = set(flags)
    total_cap = budget_cap(budget)
    rule_fixed = [k in rules for k in keys]
    pick = _pick(S, rule_fixed, cap_budget=total_cap, allow_insensitive=allow_insensitive)
    cand = [j for j in range(len(keys)) if not rule_fixed[j] and not pick.insensitive[j]]
    groups = collinear_groups(S, cand)
    group_of = {j: g for g, _ in groups for j in g}
    chosen = set(pick.selected)
    # 부트스트랩: 같은 규칙으로 다시 고른 비율, δ 구간
    ci: dict[int, tuple[float, float]] = {}
    unstable: set[int] = set()
    if bootstrap:
        counts = np.zeros(len(keys))
        deltas = []
        for sb in bootstrap:
            pb = _pick(np.asarray(sb, dtype=float), rule_fixed, cap_budget=total_cap,
                       allow_insensitive=allow_insensitive)
            for j in pb.selected:
                counts[j] += 1
            deltas.append(pb.delta)
        dm = np.array(deltas)
        frac = counts / len(bootstrap)
        lo_q, hi_q = np.percentile(dm, CI_PERCENTILES, axis=0) if len(keys) else (np.zeros(0), np.zeros(0))
        for j in range(len(keys)):
            ci[j] = (float(lo_q[j]), float(hi_q[j]))
            if j in chosen and frac[j] < STABLE_MIN:
                unstable.add(j)
            if pick.insensitive[j] and hi_q[j] >= DELTA_MIN:
                unstable.add(j)
        if unstable:
            flags.add("BOOTSTRAP_UNSTABLE")
    dropped, over = set(pick.dropped), set(pick.over_cap)
    out: list[KeyAdvice] = []
    n_fit = 0
    for j, k in enumerate(keys):
        grouped_with_fit = any(i in chosen for i in group_of.get(j, ()) if i != j)
        if rule_fixed[j]:
            action, reasons = "fix", (rules[k],)
        elif j in unstable:
            action, reasons = "either", ("UNSTABLE",)
        elif pick.insensitive[j]:
            action, reasons = "fix", ("INSENSITIVE",)
        elif j in chosen:
            action, reasons = "fit", ("IDENTIFIED",)
        elif j in dropped:
            action, reasons = "either", ("POORLY_DETERMINED",) + (("COLLINEAR",) if grouped_with_fit else ())
        elif j in over:
            action, reasons = "either", ("RANK" if pick.rank_bound else "BUDGET",) + (
                ("COLLINEAR",) if grouped_with_fit else ())
        else:
            action, reasons = "either", ("COLLINEAR",) if grouped_with_fit else ("WEAK",)
        n_fit += action == "fit"
        fv, fs = fixed.get(k, (None, "")) if action != "fit" else (None, "")
        out.append(KeyAdvice(k, action, reasons, float(pick.delta[j]), ci.get(j),
                             pick.cr.get(j) if j in chosen else None, shares.get(k), fv, fs))
    for k in others:
        if k in rules:
            action, reasons = "fix", (rules[k],)
        elif total_cap is None or n_fit < total_cap:
            action, reasons = "fit", ("NO_ESTIMATE",)
        else:
            action, reasons = "either", ("BUDGET",)
        n_fit += action == "fit"
        fv, fs = fixed.get(k, (None, "")) if action != "fit" else (None, "")
        out.append(KeyAdvice(k, action, reasons, None, None, None, shares.get(k), fv, fs))
    if keys:
        r_eff, cap = pick.r_eff, pick.cap
    else:
        r_eff, cap = 0, total_cap or 0
    return FitAdvice(stage_id, basis, int(n_samples), tuple(features), r_eff, cap, budget, tuple(out),
                     tuple(CollinearGroup(tuple(keys[j] for j in g), gm) for g, gm in groups),
                     ordered_flags(flags), tuple(notes))


__all__ = [
    "ACTIONS", "ACTION_KO", "AUTO_HALF_WIDTH", "BASES", "BOOTSTRAP_B", "CI_PERCENTILES", "CR_MAX", "DEFAULT_NOISE",
    "DELTA_MIN", "EVALS_PER_KEY", "FIXED_SOURCES", "FIXED_SOURCE_KO", "FLAGS", "FLAG_KO", "GAMMA_MAX", "IDENT_MIN",
    "IDENT_PER_KEY", "MIN_NOISE", "NONLINEAR_R2", "NONLINEAR_RESID", "REASONS", "REASON_KO", "RESIDUAL_MIN",
    "PRIOR_PARAM", "SEED_TAG", "SINGULAR_MIN", "SOFT_E_MAX", "STABLE_MIN", "STIFFNESS_METRIC", "CollinearGroup", "Combined",
    "FeatureTable", "FitAdvice", "KeyAdvice", "PkgPrior", "SensitivityFit", "advise", "bending_shares",
    "bootstrap_sensitivities", "budget_cap", "collinear_groups", "collinearity_index", "combine_sensitivity",
    "cramer_rao", "doe_features", "doe_half_widths", "doe_sensitivity", "effective_rank", "feature_noise",
    "importance", "is_prior_key", "log_features", "log_half_width", "min_samples", "normalize_points",
    "ordered_flags", "prior_sensitivity", "soft_interlayers",
]

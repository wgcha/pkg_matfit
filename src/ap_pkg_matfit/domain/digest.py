"""결과 요약(digest) 계산 — 단계 20 §6.3. 순수 계산(NumPy), 디스크 IO 없음.

에이전트 읽기 도구(`result_*`)가 쓰는 판정: 경계 위치, 수렴(best-so-far 줄이기·마지막 20% 개선·정체), 식별성 추정
(첫 DOE 표본의 평평한 키·상관 키), 피크 앞·뒤 구간 오차, 고정 어휘 플래그, 유효숫자 반올림. 같은 입력이면 같은 출력(정렬·고정 순서)이다.
파일 판독·조립은 `application/run_reader.py`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.domain.energy_check import KINETIC_FLAG
from ap_pkg_matfit.domain.prescale import STOP_NOTE
from ap_pkg_matfit.domain.run_view import (
    AT_BOUND_FRACTION, BASIS_UNKNOWN, Candidate, DoeSample, best_so_far, bound_fraction, near_bound,
)

# 잡 실패 분류(이벤트 JOB_FAILED detail 첫 토큰). 이 밖은 OTHER.
JOB_FAILURE_CODES: tuple[str, ...] = ("LICENSE_UNAVAILABLE", "SOLVER_TIMEOUT", "NUMERICAL_FAILURE", "OUTPUT_MISSING")
OTHER_FAILURE = "OTHER"

# 플래그 어휘(접두어). 값이 붙는 것은 `<이름>:<대상>` 또는 `<이름>=<수>`.
FLAG_NAMES: tuple[str, ...] = (
    "PLATEAU", "NOT_CONVERGED", "AT_BOUND", "SEARCH_STOPPED", "CURVE_TRUNCATED", "POST_PEAK_MISMATCH",
    "FAILURE_MISMATCH", "METRIC_NOT_EVALUATED", "TIME_SHIFT_LARGE", "JOB_FAILURES", "FLAT_KEY_EST",
    "CORRELATED_KEYS_EST", "RANK_INVERSIONS", "LOCK_PENDING", "KINETIC_ENERGY_HIGH",
    "ESTIMATE_DIFFERS",       # 테이프 단계: 찾은 값이 곡선에서 어림한 값과 많이 다름(`<result_dir>/estimate_check.json`, 키마다)
    "SINGLE_SPEED",           # 테이프 고속 단계: 한 속도의 곡선만으로 맞춘 카드(속도 항 없음, `application/speed_scope.py`)
    # 단계 22 K5 §9.3: Stage 물리 타당성 판정(worker 계획 근거 `<result_dir>/plausibility.json`, 키마다 worst 하나)
    "PLAUSIBILITY_CAUTION", "AT_PHYSICAL_LIMIT", "PLAUSIBILITY_UNPHYSICAL", "PLAUSIBILITY_UNCLASSIFIED",
    "GOAL_LOWERED",           # 굽힘 단계: 에이전트가 제출한 계획이, '파손까지'로 푼 결과가 나온 케이스를 그보다 낮은 목표로 맞춤(단계마다)
)
GOAL_LOWERED = "GOAL_LOWERED:"          # + 단계 ID
PLAUSIBILITY_FLAG = {"caution": "PLAUSIBILITY_CAUTION", "at_limit": "AT_PHYSICAL_LIMIT",
                     "unphysical": "PLAUSIBILITY_UNPHYSICAL"}
_GRADE_RANK = {"ok": 0, "unclassified": 1, "caution": 2, "at_limit": 3, "unphysical": 4}


@dataclass(frozen=True, slots=True)
class DigestThresholds:
    """요약 판정 기준(시험에서 바꿀 수 있다). `stall_rel`은 adaptive_lhs `STALL_REL`과 같아야 한다(시험으로 고정)."""
    at_bound: float = AT_BOUND_FRACTION    # pos ≤ 0.01 또는 ≥ 0.99
    stall_rel: float = 0.02                # plateau: 마지막 20% 개선 < 2%
    plateau_min_n: int = 10                # plateau 판정 최소 평가 수
    tail_fraction: float = 0.8             # gain 비교 시점 ⌈0.8n⌉
    convergence_points: int = 8            # best_loss 줄인 점 수(첫 점·끝 점 포함)
    ident_min: int = 8                     # 식별성: 표본 n < max(8, 3 × 키 수)면 표본 부족
    ident_per_key: int = 3
    flat_rho: float = 0.1                  # |Spearman ρ(키, loss)| < 0.1
    flat_span: float = 0.6                 # 그리고 표본 상위 후보의 키 폭(DOE 상자로 정규화) > 0.6
    top_fraction: float = 0.2              # 상위 20%(최소 5개)
    top_min: int = 5
    corr_r: float = 0.9                    # 표본 상위 후보에서 |Pearson r| > 0.9
    max_pairs: int = 8                     # correlated 쌍 상한(|r| 큰 순)
    segment_min_points: int = 5            # 구간 점이 이보다 적으면 그 값 null
    post_peak_floor: float = 0.1           # POST_PEAK_MISMATCH: post > max(0.1, 2 × pre)
    post_peak_ratio: float = 2.0
    truncated_ratio: float = 0.95          # CURVE_TRUNCATED: 해석 x 최대 < 0.95 × 관측 x 최대
    time_shift_ratio: float = 0.1          # TIME_SHIFT_LARGE: |shift| > 0.1 × 관측 x 구간
    max_cases: int = 6                     # cases 목록 상한(loss 큰 순)
    max_params: int = 24                   # best.params 상한(키 이름 순)


# ---------------------------------------------------------------- 숫자

def sig(v: object, digits: int = 4) -> float | None:
    """유효숫자 `digits`자리로 반올림(10진 표기 왕복이라 결정적). 숫자가 아니거나 NaN·inf면 None, -0은 0."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    if f == 0.0:
        return 0.0
    return float(f"{f:.{int(digits)}g}") + 0.0


def sig4(v: object) -> float | None:
    return sig(v, 4)


def ratio3(v: object) -> float | None:
    """비율(경계 위치·개선율·NRMSE): 유효숫자 3자리."""
    return sig(v, 3)


def corr2(v: object) -> float | None:
    """상관계수: 유효숫자 2자리."""
    return sig(v, 2)


def _finite(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# ---------------------------------------------------------------- 경계 위치

@dataclass(frozen=True, slots=True)
class ParamPosition:
    key: str
    value: float
    lo: float | None
    hi: float | None
    pos: float | None
    at_bound: bool

    def as_json(self) -> dict[str, object]:
        return {"key": self.key, "value": sig4(self.value), "lo": sig4(self.lo), "hi": sig4(self.hi),
                "pos": ratio3(self.pos), "at_bound": self.at_bound}


def param_positions(values: Mapping[str, float], bounds: Mapping[str, tuple[float, float]],
                    thr: DigestThresholds = DigestThresholds()) -> tuple[ParamPosition, ...]:
    """최선 파라미터의 탐색 범위 안 위치 `pos = (value − lo)/(hi − lo)`, `at_bound = pos ≤ tol or ≥ 1 − tol`
    (화면 `ParamRow.at_bound`와 같은 규칙). 키 이름 순, 최대 `max_params`개."""
    out = []
    for k in sorted(values)[: thr.max_params]:
        v = float(values[k])
        lo, hi = bounds.get(k, (None, None))  # type: ignore[assignment]
        pos = bound_fraction(v, lo, hi)
        out.append(ParamPosition(k, v, lo, hi, pos, near_bound(pos, thr.at_bound)))
    return tuple(out)


# ---------------------------------------------------------------- 수렴

def thin_indices(n: int, k: int) -> tuple[int, ...]:
    """길이 n을 k점 이하로 줄이는 등간격 인덱스(첫 점·끝 점 포함). n ≤ k면 전부."""
    if n <= k:
        return tuple(range(n))
    if k < 2:
        return (n - 1,) if k == 1 else ()
    return tuple(sorted({int(math.floor(i * (n - 1) / (k - 1) + 0.5)) for i in range(k)}))


@dataclass(frozen=True, slots=True)
class Convergence:
    n: int
    best_loss: tuple[float, ...]          # 줄인 best-so-far(NaN = 아직 유효 평가 없음)
    gain_last_20pct: float | None
    plateau: bool

    def as_json(self) -> dict[str, object]:
        return {"best_loss": [sig4(v) for v in self.best_loss], "gain_last_20pct": ratio3(self.gain_last_20pct),
                "plateau": self.plateau}


def convergence(losses: Sequence[float], thr: DigestThresholds = DigestThresholds()) -> Convergence:
    """평가 순서(candidate_id 순) loss의 best-so-far b: 최대 `convergence_points`점으로 줄인 값,
    `gain = (b(⌈0.8n⌉) − b(n)) / b(⌈0.8n⌉)`(분모 0이면 0, 유효값이 없으면 None),
    `plateau = n ≥ plateau_min_n ∧ gain < stall_rel`."""
    b = best_so_far([float(v) if _finite(v) else float("nan") for v in losses])
    n = len(b)
    pts = tuple(b[i] for i in thin_indices(n, thr.convergence_points))
    gain: float | None = None
    if n:
        i0 = min(max(math.ceil(round(thr.tail_fraction * n, 9)) - 1, 0), n - 1)
        b0, bn = b[i0], b[-1]
        if math.isfinite(b0) and math.isfinite(bn):
            gain = 0.0 if b0 == 0 else (b0 - bn) / b0
    plateau = n >= thr.plateau_min_n and gain is not None and gain < thr.stall_rel
    return Convergence(n, pts, gain, plateau)


# ---------------------------------------------------------------- 식별성

def _ranks(a: np.ndarray) -> np.ndarray:
    """평균 순위(동률은 평균)."""
    order = np.argsort(a, kind="stable")
    ranks = np.empty(len(a), dtype=float)
    sa = a[order]
    i = 0
    while i < len(a):
        j = i
        while j + 1 < len(a) and sa[j + 1] == sa[i]:
            j += 1
        ranks[order[i:j + 1]] = 0.5 * (i + j)
        i = j + 1
    return ranks


def pearson(a: Sequence[float] | np.ndarray, b: Sequence[float] | np.ndarray) -> float | None:
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if len(x) < 2 or len(x) != len(y):
        return None
    dx, dy = x - x.mean(), y - y.mean()
    den = math.sqrt(float(np.dot(dx, dx)) * float(np.dot(dy, dy)))
    if not den > 0:
        return None
    r = float(np.dot(dx, dy)) / den
    return max(-1.0, min(1.0, r))


def spearman(a: Sequence[float] | np.ndarray, b: Sequence[float] | np.ndarray) -> float | None:
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if len(x) < 2 or len(x) != len(y):
        return None
    return pearson(_ranks(x), _ranks(y))


@dataclass(frozen=True, slots=True)
class Identifiability:
    """식별성 추정(§6.3): 공간을 고르게 채운 표본(`basis`: lhs_all·initial_doe·unknown)의 평평한 키·상관 키.
    적응형 탐색의 수축 라운드를 뺀 표본으로 본 추정값이라 출력에 `estimate: true`를 항상 둔다. `n` = 표본 수."""
    basis: str
    n: int
    insufficient: bool
    flat_keys: tuple[str, ...] = ()
    correlated: tuple[tuple[str, str, float], ...] = ()

    def as_json(self) -> dict[str, object]:
        return {"basis": self.basis, "estimate": True, "n": self.n, "insufficient": self.insufficient,
                "flat_keys": list(self.flat_keys), "correlated": [[a, b, corr2(r)] for a, b, r in self.correlated]}


def identifiability(keys: Sequence[str], points: Sequence[Mapping[str, float]], losses: Sequence[float],
                    box: Mapping[str, tuple[float, float]] | None = None, *, basis: str,
                    log_keys: Iterable[str] = (), thr: DigestThresholds = DigestThresholds()) -> Identifiability:
    """식별성 표본(유한 loss, 모든 키 값 있음; 표본 고르기는 `sample_identifiability`)으로 식별성을 추정한다.
    `basis`가 unknown이거나 `n < max(ident_min, ident_per_key × 키 수)`면 표본 부족(목록 비움). 키 값은 표본을 뽑은
    상자 `box`(DOE 상자)로 0~1 정규화한다 — `log_keys`는 log10 좌표에서(표본을 뽑은 좌표). 상자가 없는 키는 표본 범위.
    - 평평한 키: 표본 전체 |Spearman ρ(키, loss)| < flat_rho 그리고 표본 loss 상위 top_fraction(최소 top_min)의
      키 폭(max − min) > flat_span.
    - 상관 키: 표본 상위 후보에서 두 키의 |Pearson r| > corr_r. (키 a, 키 b, r) — 키 이름 정렬, 쌍 정렬, 최대
      max_pairs쌍(|r| 큰 순으로 고른 뒤 쌍 순서로)."""
    if basis == BASIS_UNKNOWN:
        return Identifiability(basis, 0, True)
    ks = sorted(dict.fromkeys(keys))
    logs = set(log_keys)
    rows = [(p, float(l)) for p, l in zip(points, losses)
            if _finite(l) and all(k in p and _finite(p[k]) for k in ks)]
    n = len(rows)
    if not ks or n < max(thr.ident_min, thr.ident_per_key * len(ks)):
        return Identifiability(basis, n, True)
    x = np.array([[float(p[k]) for k in ks] for p, _ in rows], dtype=float)
    loss = np.array([l for _, l in rows], dtype=float)
    z = np.zeros_like(x)
    for j, k in enumerate(ks):
        a = x[:, j]
        lo, hi = (box or {}).get(k, (float("nan"), float("nan")))
        if not (_finite(lo) and _finite(hi)):
            lo, hi = float(a.min()), float(a.max())
        if k in logs and lo > 0 and bool((a > 0).all()):
            a, lo, hi = np.log10(a), math.log10(lo), math.log10(hi)
        if hi > lo:
            z[:, j] = (a - lo) / (hi - lo)
    m = min(n, max(thr.top_min, math.ceil(round(thr.top_fraction * n, 9))))
    top = z[np.argsort(loss, kind="stable")[:m]]
    flat = []
    for j, k in enumerate(ks):
        rho = spearman(z[:, j], loss)
        span = float(top[:, j].max() - top[:, j].min())
        if rho is not None and abs(rho) < thr.flat_rho and span > thr.flat_span:
            flat.append(k)
    pairs = []
    for i in range(len(ks)):
        for j in range(i + 1, len(ks)):
            r = pearson(top[:, i], top[:, j])
            if r is not None and abs(r) > thr.corr_r:
                pairs.append((ks[i], ks[j], r))
    if len(pairs) > thr.max_pairs:
        keep = sorted(pairs, key=lambda t: (-abs(t[2]), t[0], t[1]))[: thr.max_pairs]
        pairs = sorted(keep, key=lambda t: (t[0], t[1]))
    return Identifiability(basis, n, False, tuple(flat), tuple(pairs))


def sample_identifiability(keys: Sequence[str], cands: Sequence[Candidate], sample: DoeSample,
                           thr: DigestThresholds = DigestThresholds()) -> Identifiability:
    """후보 중 식별성 표본(`run_view.doe_sample`: lhs_search 전부·adaptive_lhs 첫 DOE 라운드)만 골라 `identifiability`.
    적응형 탐색의 뒤 라운드(수축·재중심 상자) 후보는 결과에 영향을 주지 않는다."""
    picked = [c for c in cands if sample.has(c.candidate_id)]
    return identifiability(keys, [c.params for c in picked], [c.loss for c in picked], sample.box,
                           basis=sample.basis, log_keys=sample.log_keys, thr=thr)


# ---------------------------------------------------------------- 곡선 구간 오차

def _clean(x: Sequence[float] | np.ndarray, y: Sequence[float] | np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    xa, ya = np.asarray(x, dtype=float).ravel(), np.asarray(y, dtype=float).ravel()
    n = min(len(xa), len(ya))
    xa, ya = xa[:n], ya[:n]
    ok = np.isfinite(xa) & np.isfinite(ya)
    return xa[ok], ya[ok]


def _sorted(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(x, kind="stable")
    return x[order], y[order]


def common_range(obs_x: Sequence[float] | np.ndarray, sim_x: Sequence[float] | np.ndarray) -> tuple[float, float] | None:
    """두 곡선 x 구간의 겹침 [lo, hi]. 겹치지 않으면 None."""
    ox, sx = np.asarray(obs_x, dtype=float), np.asarray(sim_x, dtype=float)
    ox, sx = ox[np.isfinite(ox)], sx[np.isfinite(sx)]
    if len(ox) < 2 or len(sx) < 2:
        return None
    lo, hi = max(float(ox.min()), float(sx.min())), min(float(ox.max()), float(sx.max()))
    return (lo, hi) if hi > lo else None


@dataclass(frozen=True, slots=True)
class Segments:
    pre_peak_nrmse: float | None
    post_peak_nrmse: float | None

    def as_json(self) -> dict[str, object]:
        return {"pre_peak_nrmse": ratio3(self.pre_peak_nrmse), "post_peak_nrmse": ratio3(self.post_peak_nrmse)}


def segments(obs_x: Sequence[float] | np.ndarray, obs_y: Sequence[float] | np.ndarray,
             sim_x: Sequence[float] | np.ndarray, sim_y: Sequence[float] | np.ndarray,
             thr: DigestThresholds = DigestThresholds()) -> Segments | None:
    """공통 x 구간에서 관측 대표의 피크 x로 앞(≤ 피크)·뒤를 나누고, 해석을 관측 x에 선형 보간해 구간마다
    NRMSE = RMSE / (관측 max − min). 한 구간 점이 `segment_min_points`개 미만이면 그 값 None.
    곡선이 겹치지 않거나 관측 범위가 0이면 None."""
    ox, oy = _clean(obs_x, obs_y)
    sx, sy = _clean(sim_x, sim_y)
    rng = common_range(ox, sx)
    if rng is None:
        return None
    span = float(oy.max() - oy.min())
    if not span > 0:
        return None
    peak_x = float(ox[int(np.argmax(oy))])
    mask = (ox >= rng[0]) & (ox <= rng[1])
    xs, ys = ox[mask], oy[mask]
    ssx, ssy = _sorted(sx, sy)
    diff = np.interp(xs, ssx, ssy) - ys
    pre = xs <= peak_x

    def nrmse(sel: np.ndarray) -> float | None:
        if int(sel.sum()) < thr.segment_min_points:
            return None
        return math.sqrt(float(np.mean(diff[sel] ** 2))) / span

    return Segments(nrmse(pre), nrmse(~pre))


def resample(obs_x: Sequence[float] | np.ndarray, obs_y: Sequence[float] | np.ndarray,
             sim_x: Sequence[float] | np.ndarray, sim_y: Sequence[float] | np.ndarray,
             points: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """공통 x 구간 등간격 `points`점에서 (x, 관측, 해석) 선형 보간. 겹치지 않으면 None."""
    ox, oy = _clean(obs_x, obs_y)
    sx, sy = _clean(sim_x, sim_y)
    rng = common_range(ox, sx)
    if rng is None or points < 2:
        return None
    x = np.linspace(rng[0], rng[1], int(points))
    sox, soy = _sorted(ox, oy)
    ssx, ssy = _sorted(sx, sy)
    return x, np.interp(x, sox, soy), np.interp(x, ssx, ssy)


# ---------------------------------------------------------------- 이벤트 판독 도우미

def job_failure_code(detail: str) -> str:
    """JOB_FAILED 이벤트 detail(`<오류 코드> attempt=N[ retry][: 사유]`) 첫 토큰 → 분류 코드(모르면 OTHER)."""
    parts = str(detail or "").split()
    head = parts[0].rstrip(":") if parts else ""
    return head if head in JOB_FAILURE_CODES else OTHER_FAILURE


def is_search_stop(detail: str) -> bool:
    """SEARCH_SHIFTED detail이 adaptive_lhs@3의 범위 이동 멈춤 판정인가(`prescale.STOP_NOTE` 머리말)."""
    return str(detail or "").startswith(STOP_NOTE)


def clip_text(text: object, limit: int) -> str:
    """한 줄로 줄이고 `limit`자를 넘으면 끝을 `…`로 자른다."""
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: max(limit - 1, 0)] + "…"


# ---------------------------------------------------------------- 플래그

def case_flags(case_id: str, *, failure_match: object = None, verdicts: Iterable[str] = (),
               time_shift_s: object = None, time_axis: bool = False, notes: Iterable[object] = (),
               obs_x: Sequence[float] | np.ndarray | None = None, sim_x: Sequence[float] | np.ndarray | None = None,
               seg: Segments | None = None, thr: DigestThresholds = DigestThresholds()) -> tuple[str, ...]:
    """케이스 하나의 플래그(정렬): CURVE_TRUNCATED·POST_PEAK_MISMATCH·FAILURE_MISMATCH·METRIC_NOT_EVALUATED·
    TIME_SHIFT_LARGE(시간 축 시험만)·KINETIC_ENERGY_HIGH(평가 메모 `notes`에 그 표시가 있을 때, 테이프 정적 시험만)."""
    out = set()
    ox = None if obs_x is None else np.asarray(obs_x, dtype=float)
    sx = None if sim_x is None else np.asarray(sim_x, dtype=float)
    ox = None if ox is None or not np.isfinite(ox).any() else ox[np.isfinite(ox)]
    sx = None if sx is None or not np.isfinite(sx).any() else sx[np.isfinite(sx)]
    if ox is not None and sx is not None and float(sx.max()) < thr.truncated_ratio * float(ox.max()):
        out.add(f"CURVE_TRUNCATED:{case_id}")
    if seg is not None and seg.post_peak_nrmse is not None:
        pre = seg.pre_peak_nrmse if seg.pre_peak_nrmse is not None else 0.0
        if seg.post_peak_nrmse > max(thr.post_peak_floor, thr.post_peak_ratio * pre):
            out.add(f"POST_PEAK_MISMATCH:{case_id}")
    if failure_match is False:
        out.add(f"FAILURE_MISMATCH:{case_id}")
    if "not_evaluated" in set(verdicts):
        out.add(f"METRIC_NOT_EVALUATED:{case_id}")
    if KINETIC_FLAG in tuple(notes):
        out.add(f"KINETIC_ENERGY_HIGH:{case_id}")
    if time_axis and _finite(time_shift_s) and ox is not None:
        width = float(ox.max() - ox.min())
        if abs(float(time_shift_s)) > thr.time_shift_ratio * width:  # type: ignore[arg-type]
            out.add(f"TIME_SHIFT_LARGE:{case_id}")
    return tuple(sorted(out))


def stage_flags(*, conv: Convergence | None = None, completed: bool = False, budget_exhausted: bool = False,
                params: Sequence[ParamPosition] = (), search_stopped: bool = False,
                cases: Iterable[Iterable[str]] = (), job_failures: Mapping[str, int] | None = None,
                ident: Identifiability | None = None, rank_inversions: int = 0,
                lock_pending: bool = False) -> tuple[str, ...]:
    """Stage 플래그(정렬된 고정 어휘). PLATEAU = 정체, NOT_CONVERGED = 완료 ∧ 예산 다 씀 ∧ ¬정체, AT_BOUND:<키>,
    SEARCH_STOPPED, 케이스 플래그, JOB_FAILURES:<코드>=<n>, FLAT_KEY_EST:<키>, CORRELATED_KEYS_EST(식별성 추정),
    RANK_INVERSIONS=<n>, LOCK_PENDING."""
    out: set[str] = set()
    plateau = conv is not None and conv.plateau
    if plateau:
        out.add("PLATEAU")
    if completed and budget_exhausted and not plateau:
        out.add("NOT_CONVERGED")
    out.update(f"AT_BOUND:{p.key}" for p in params if p.at_bound)
    if search_stopped:
        out.add("SEARCH_STOPPED")
    for fl in cases:
        out.update(fl)
    for code, n in (job_failures or {}).items():
        if n > 0:
            out.add(f"JOB_FAILURES:{code}={int(n)}")
    if ident is not None and not ident.insufficient:
        out.update(f"FLAT_KEY_EST:{k}" for k in ident.flat_keys)
        if ident.correlated:
            out.add("CORRELATED_KEYS_EST")
    if rank_inversions > 0:
        out.add(f"RANK_INVERSIONS={int(rank_inversions)}")
    if lock_pending:
        out.add("LOCK_PENDING")
    return tuple(sorted(out))


def merge_flags(*groups: Iterable[str]) -> tuple[str, ...]:
    """플래그 묶음 합치기(정렬·중복 제거, 문자열만). 요약 플래그에 제출 때 동결한 `NONDEFAULT_*`(단계 20 A2 §9.7.2
    `snapshot/nondefault.json`)를 더할 때 쓴다 — 값 추가라 기존 어휘의 뜻은 그대로다."""
    return tuple(sorted({f for g in groups for f in g if isinstance(f, str) and f}))


def plausibility_flags(record: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Stage 판정 파일(`plausibility.json`) → 요약 플래그(단계 22 K5): 주의 이상 키마다 worst 하나
    (`PLAUSIBILITY_CAUTION:<key>`·`AT_PHYSICAL_LIMIT:<key>`·`PLAUSIBILITY_UNPHYSICAL:<key>`), 분류 없는 재료마다
    `PLAUSIBILITY_UNCLASSIFIED:<재료>`. 형식이 아닌 칸은 건너뛴다(표시용 — 사람 결정 지점은 지금 근거로 다시 판정)."""
    if not isinstance(record, Mapping):
        return ()
    worst: dict[str, str] = {}
    for f in record.get("findings") or ():
        if not isinstance(f, Mapping):
            continue
        key, grade = f.get("key"), f.get("grade")
        if not isinstance(key, str) or grade not in _GRADE_RANK:
            continue
        if _GRADE_RANK[str(grade)] > _GRADE_RANK.get(worst.get(key, "ok"), 0):
            worst[key] = str(grade)
    out = [f"{PLAUSIBILITY_FLAG[g]}:{k}" for k, g in worst.items() if g in PLAUSIBILITY_FLAG]
    out += [f"PLAUSIBILITY_UNCLASSIFIED:{m}" for m in record.get("unclassified") or () if isinstance(m, str) and m]
    return tuple(sorted(set(out)))


def flag_name(flag: str) -> str:
    """플래그 문자열의 이름 부분(`AT_BOUND:emc.e` → `AT_BOUND`, `RANK_INVERSIONS=2` → `RANK_INVERSIONS`)."""
    return flag.split(":", 1)[0].split("=", 1)[0]


# ---------------------------------------------------------------- 진단 제안(고정 규칙표)

# 잡 실패 분류·게이트 사유·플래그 이름 → 제안 키(도구 설명서에 뜻을 적는다)
SUGGESTION_RULES: Mapping[str, str] = {
    "LICENSE_UNAVAILABLE": "retry_resume",
    "SOLVER_TIMEOUT": "increase_job_timeout",
    "NUMERICAL_FAILURE": "check_model_numerics",
    "OUTPUT_MISSING": "check_output_channels",
    OTHER_FAILURE: "inspect_job_logs",
    "NO_VALID_CANDIDATE": "check_job_failures",
    "METRIC_FAIL": "review_bounds_or_budget",
    "METRIC_NOT_EVALUATED": "check_metric_definition",
    "R2_BELOW": "review_curve_fit",
    "R2_NOT_EVALUATED": "check_metric_definition",
    "FAILURE_MISMATCH": "check_failure_model",
    "AT_BOUND": "widen_bounds",
    "NOT_CONVERGED": "increase_budget",
    "SEARCH_STOPPED": "check_input_scale",
    "CURVE_TRUNCATED": "extend_end_time",
    "KINETIC_ENERGY_HIGH": "extend_end_time",
    "ESTIMATE_DIFFERS": "increase_budget",
    "LOCK_PENDING": "confirm_lock",
}
RESUMABLE_ERRORS: tuple[str, ...] = ("LICENSE_UNAVAILABLE", "SOLVER_TIMEOUT")
# 굽힘 단계의 실행 뒤 제안(`goal_advisor.RunAdvice.code`) → 제안 키. 둘 다 사람이 화면에서 한다(계약 stage38-bend-goals §9)
GOAL_SUGGESTIONS: Mapping[str, str] = {"REPICK": "repick_by_slope", "RERUN_SLOPE": "rerun_slope_goal"}
_GOAL_REPLACES = frozenset({"increase_budget", "review_bounds_or_budget"})


def goal_replaces(code: str) -> bool:
    """실행 뒤 제안이 있는 단계에서는 이 까닭(합격 사유 코드·플래그)의 제안을 내지 않는가. 탄성계수로는 파손 시점을 옮길 수 없어 시도
    횟수나 범위를 늘려도 같은 결과가 나온다."""
    return SUGGESTION_RULES.get(flag_name(code)) in _GOAL_REPLACES


def suggestions(*, status: str, error_code: str | None, failure_codes: Iterable[str] = (),
                gate_codes: Iterable[str] = (), flags: Iterable[str] = (), goal_codes: Iterable[str] = ()) -> tuple[str, ...]:
    """고정 규칙표로 다음 행동 제안 키(정렬). 중단(interrupted)·재시도 가능한 실패는 `retry_resume`. `goal_codes` = 굽힘 단계의
    실행 뒤 제안 코드(그 단계의 까닭에서 `goal_replaces`인 것은 부르는 쪽이 뺀다)."""
    out = {SUGGESTION_RULES[c] for c in (*failure_codes, *gate_codes, *(flag_name(f) for f in flags))
           if c in SUGGESTION_RULES} | {GOAL_SUGGESTIONS[c] for c in goal_codes if c in GOAL_SUGGESTIONS}
    if status == "interrupted" or (status == "failed" and (error_code or "") in RESUMABLE_ERRORS):
        out.add("retry_resume")
    return tuple(sorted(out))

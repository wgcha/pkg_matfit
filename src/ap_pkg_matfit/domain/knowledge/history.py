"""피팅 이력(단계 22 K4 §8): 사람이 확정한 결정(Lock 확정·수동 승인)의 재료 값 → family·파라미터별 사전값.

- 줄 만들기(`material_decisions`·`history_line`): 결정 1건 × 재료 1개 = 한 줄. 분류 없는 재료, 지금 판정에서
  비물리인 재료는 줄을 만들지 않는다. 검토자 이름·경로·프로젝트 이름은 줄에 없다(`project_key` = 프로젝트 ID 해시 앞 16자).
- 집계(`aggregate`): `family_by == "user"`, 등급 ∈ {ok, caution}(§13.2 기본 — 한계에 붙음·비물리 제외), `event_id` 중복
  제거, (project_key, package_hash, material, 파라미터)마다 최신 값 하나, (family, 파라미터)마다 n ≥ 3일 때만
  중앙값·p10·p90(양수 = 로그 공간, 분율 = 선형, `np.percentile` 선형 보간).
- 제안 범위(`proposal_range`): 중앙값 × exp(±max(1.17·(ln p90 − ln p10), ln 1.4)), 분율은 중앙값 ± max(1.17·(p90 − p10),
  0.05), 카탈로그 `limit`과 모델 하드 범위로 자른다. 가드의 `range`·`limit`은 바꾸지 않는다(제안·고정값에만 씀).

순수 계산(파일 IO·json 없음 — 줄 읽기·쓰기는 infrastructure, JSON 인코딩·해석은 application)."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Collection, Iterable, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.domain.ball_layer import BALL_LAYER
from ap_pkg_matfit.domain.hardening import HS_KEYS, SWIFT_KEYS
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.material_modes import BRITTLE

from .plausibility import Grade, Verdict, worst

HISTORY_VERSION = 1
HISTORY_KINDS = ("lock", "approval")
MAX_LINE_BYTES = 4 * 1024             # 한 줄(UTF-8, 줄바꿈 제외) 상한 — 넘으면 쓰지 않고 경고
HISTORY_MIN_N = 3                     # 사전값을 내는 최소 건수(제안·K3 고정값)
PRIOR_GRADES = frozenset({Grade.OK.value, Grade.CAUTION.value})    # 사전값에 쓰는 등급(§13.2 질문 3 기본)
UNCHECKED = "unchecked"               # 카탈로그 항목이 없어 판정하지 않은 파라미터의 등급 칸
SPREAD_FACTOR = 1.17                  # (p90 − p10) × 1.17 ≈ 정규분포 ±3σ
MIN_RATIO = 1.4                       # 로그 반폭 하한 ln 1.4(≈ ×0.71~1.4)
MIN_FRACTION_HALF = 0.05              # 분율 반폭 하한
NON_HUMAN_PREFIXES = ("agent:", "policy:")      # 이력을 쓰지 않는 검토자(에이전트·사전 승인 정책)
FAMILY_BY = ("user", "agent")

Pair = tuple[float, float]


# ---------------------------------------------------------------- 식별자

def is_human(reviewer: str | None) -> bool:
    """사람 검토자인가(빈 값·`agent:`·`policy:`는 아님)."""
    r = (reviewer or "").strip()
    return bool(r) and not r.lower().startswith(NON_HUMAN_PREFIXES)


def project_key(project_id: str) -> str:
    """sha256("matfit-project:" + project_id) 앞 16자(경로·이름 없음)."""
    return sha256_bytes(f"matfit-project:{project_id}".encode("utf-8"))[:16]


def event_id(kind: str, run_id: str, stage_id: str | None, material: str, time_utc: str) -> str:
    """sha256(kind, run_id, stage_id, material, time_utc) 앞 16자(칸 구분 0x1f)."""
    body = "\x1f".join((kind, run_id, stage_id or "", material, time_utc))
    return sha256_bytes(body.encode("utf-8"))[:16]


def hardening_of(mode: str, names: Collection[str]) -> str:
    """재료 파라미터 이름(기준값 ∪ 피팅 값)으로 정한 경화 형식(`HARDENING_PARAMS` 이름): 탄성·취성·볼층 등가 모드 → none."""
    if mode in ("elastic", BRITTLE, BALL_LAYER):
        return "none"
    have = set(names)
    sw = all(k in have for k in SWIFT_KEYS)
    hs = all(k in have for k in HS_KEYS)
    if sw and hs:
        return "swift_hs"
    if sw:
        return "swift"
    if hs:
        return "hs"
    if "sigma_y" in have or "etan" in have:
        return "bilinear"
    return "none"


# ---------------------------------------------------------------- 줄 만들기

@dataclass(frozen=True, slots=True)
class MaterialDecision:
    """결정 1건에서 재료 하나의 이력 내용."""
    material: str
    family_id: str
    family_by: str
    mode: str
    hardening: str
    test_ids: tuple[str, ...]
    params: tuple[tuple[str, float], ...]       # 파라미터 → 값(그 재료에서 피팅한 키만)
    grades: tuple[tuple[str, str], ...]         # 파라미터 → 등급(판정 없음 = "unchecked")
    worst: str                                  # 그 재료 판정의 worst(피팅 안 한 키·관계식 포함)


def material_decisions(verdict: Verdict | None, fitted: Mapping[str, float],
                       families: Mapping[str, tuple[str, str]], *, modes: Mapping[str, str] | None = None,
                       present: Mapping[str, Collection[str]] | None = None,
                       test_ids: Mapping[str, Sequence[str]] | None = None
                       ) -> tuple[tuple[MaterialDecision, ...], tuple[str, ...]]:
    """피팅 값(키 `재료.파라미터`)을 재료별 이력 내용으로. `families` = 재료 → (family ID, by), `verdict` = 지금 근거 판정.
    (내용, 건너뛴 이유). 건너뜀: 분류 없음(판정에서 미판정이거나 `families`에 없음), 재료 worst가 비물리, 유한한 값 없음."""
    modes = modes or {}
    present = present or {}
    test_ids = test_ids or {}
    by_mat: dict[str, dict[str, float]] = {}
    for key, x in fitted.items():
        m, _, p = str(key).partition(".")
        if not m or not p:
            continue
        by_mat.setdefault(m, {})[p] = x
    kg = verdict.key_grades() if verdict is not None else {}
    unclassified = set(verdict.unclassified) if verdict is not None else set()
    out: list[MaterialDecision] = []
    skipped: list[str] = []
    for m in sorted(by_mat):
        fam = families.get(m)
        if verdict is None or fam is None or not fam[0] or m in unclassified:
            skipped.append(f"{m}: 재료 종류 미지정")
            continue
        prefix = f"{m}."
        mine = {k: g for k, g in kg.items() if k.startswith(prefix)}
        w = worst(mine.values())
        if w == Grade.UNPHYSICAL:
            skipped.append(f"{m}: 물리적으로 불가능")
            continue
        vals = {p: float(x) for p, x in sorted(by_mat[m].items())
                if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))}
        if not vals:
            skipped.append(f"{m}: 값 없음")
            continue
        grades = tuple((p, str(mine[f"{m}.{p}"]) if f"{m}.{p}" in mine else UNCHECKED) for p in vals)
        mode = str(modes.get(m) or "auto")
        names = set(present.get(m, ())) | set(vals)
        out.append(MaterialDecision(m, fam[0], fam[1] if fam[1] in FAMILY_BY else "user", mode,
                                    hardening_of(mode, names), tuple(sorted(set(test_ids.get(m, ())))),
                                    tuple(vals.items()), grades, str(w)))
    return tuple(out), tuple(skipped)


def history_line(kind: str, decision: MaterialDecision, *, time_utc: str, run_id: str, stage_id: str | None,
                 project_key: str, package_hash: str, app_build: str) -> dict[str, Any]:
    """§8.1 한 줄(dict, 칸 순서 고정). `stage_id`는 lock 줄에만. JSON 인코딩은 호출자가 한다."""
    if kind not in HISTORY_KINDS:
        raise ValueError(f"알 수 없는 이력 종류: {kind}")
    d: dict[str, Any] = {"v": HISTORY_VERSION, "kind": kind, "time_utc": time_utc,
                         "event_id": event_id(kind, run_id, stage_id if kind == "lock" else None,
                                              decision.material, time_utc),
                         "run_id": run_id}
    if kind == "lock":
        d["stage_id"] = stage_id or ""
    d.update({"project_key": project_key, "package_hash": package_hash, "test_ids": list(decision.test_ids),
              "material": decision.material, "family_id": decision.family_id, "family_by": decision.family_by,
              "mode": decision.mode, "hardening": decision.hardening, "params": dict(decision.params),
              "grades": dict(decision.grades), "worst": decision.worst, "app_build": app_build})
    return d


# ---------------------------------------------------------------- 집계

@dataclass(frozen=True, slots=True)
class HistoryStat:
    """(family, 파라미터) 사전값: n ≥ 3, 중앙값·p10·p90(`log`면 로그 공간에서 구해 되돌린 값).
    `lower`·`upper` = 제안 범위(카탈로그 limit·모델 하드 범위로 자름, 서비스가 채움 — 자르면 비면 None)."""
    family_id: str
    param: str
    n: int
    median: float
    p10: float
    p90: float
    log: bool = True
    lower: float | None = None
    upper: float | None = None


def _num(x: object) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    f = float(x)
    return f if math.isfinite(f) else None


def _line_ok(d: object) -> bool:
    """읽을 수 있는 v1 줄인가(모르는 `v`·종류·형식은 건너뛴다)."""
    if not isinstance(d, Mapping) or d.get("v") != HISTORY_VERSION or d.get("kind") not in HISTORY_KINDS:
        return False
    for k in ("time_utc", "event_id", "project_key", "package_hash", "material", "family_id", "family_by"):
        if not isinstance(d.get(k), str) or not d.get(k):
            return False
    return isinstance(d.get("params"), Mapping) and isinstance(d.get("grades"), Mapping)


def prior_values(lines: Iterable[object], *, limits: Mapping[tuple[str, str], Pair] | None = None
                 ) -> dict[tuple[str, str], list[float]]:
    """§8.3 거르기 → (family, 파라미터) → 값 목록. `limits` = (family, 파라미터) → 지금 카탈로그 limit(그 밖 값은 뺀다 —
    이력을 쓴 뒤 한계가 좁아졌으면 비물리 값이 사전값에 들어가지 않게)."""
    seen: set[str] = set()
    latest: dict[tuple[str, str, str, str], tuple[str, int, str, str, str, float]] = {}
    for i, d in enumerate(lines):
        if not _line_ok(d):
            continue
        assert isinstance(d, Mapping)
        eid = str(d["event_id"])
        if eid in seen:
            continue
        seen.add(eid)
        grades = d["grades"]
        for p, raw in d["params"].items():
            x = _num(raw)
            if x is None or not isinstance(p, str):
                continue
            key = (str(d["project_key"]), str(d["package_hash"]), str(d["material"]), p)
            cand = (str(d["time_utc"]), i, str(d["family_id"]), str(d["family_by"]), str(grades.get(p, "")), x)
            cur = latest.get(key)
            if cur is None or cand[:2] >= cur[:2]:
                latest[key] = cand
    limits = limits or {}
    out: dict[tuple[str, str], list[float]] = {}
    for (_pk, _ph, _m, p), (_t, _i, fid, by, grade, x) in sorted(latest.items()):
        if by != "user" or grade not in PRIOR_GRADES:
            continue
        lim = limits.get((fid, p))
        if lim is not None and not (lim[0] <= x <= lim[1]):
            continue
        out.setdefault((fid, p), []).append(x)
    return out


def aggregate(lines: Iterable[object], *, fractions: Collection[str] = (),
              limits: Mapping[tuple[str, str], Pair] | None = None) -> tuple[HistoryStat, ...]:
    """이력 줄(해석한 dict, 깨진 줄·모르는 `v`는 건너뜀) → (family, 파라미터)마다 n ≥ 3인 사전값((family, param) 정렬).
    `fractions` = 분율 파라미터 이름(선형 공간), 그 밖은 값이 모두 양수면 로그 공간."""
    stats: list[HistoryStat] = []
    for (fid, p), xs in sorted(prior_values(lines, limits=limits).items()):
        if len(xs) < HISTORY_MIN_N:
            continue
        a = np.asarray(xs, dtype=float)
        log = p not in fractions and bool(np.all(a > 0))
        t = np.log(a) if log else a
        med, p10, p90 = (float(v) for v in np.percentile(t, [50.0, 10.0, 90.0]))
        if log:
            med, p10, p90 = math.exp(med), math.exp(p10), math.exp(p90)
        stats.append(HistoryStat(fid, p, len(xs), med, p10, p90, log))
    return tuple(stats)


def proposal_range(stat: HistoryStat, *, limit: Pair | None = None, hard: Pair | None = None) -> Pair | None:
    """§8.3 제안 범위(자른 뒤 하한 < 상한이 아니면 None)."""
    if stat.log and stat.median > 0 and stat.p10 > 0 and stat.p90 > 0:
        half = max(SPREAD_FACTOR * (math.log(stat.p90) - math.log(stat.p10)), math.log(MIN_RATIO))
        lo, hi = stat.median * math.exp(-half), stat.median * math.exp(half)
    else:
        half = max(SPREAD_FACTOR * (stat.p90 - stat.p10), MIN_FRACTION_HALF)
        lo, hi = stat.median - half, stat.median + half
    for cut in (limit, hard):
        if cut is not None:
            lo, hi = max(lo, float(cut[0])), min(hi, float(cut[1]))
    if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
        return None
    return (lo, hi)


def with_range(stat: HistoryStat, *, limit: Pair | None = None, hard: Pair | None = None) -> HistoryStat:
    r = proposal_range(stat, limit=limit, hard=hard)
    return replace(stat, lower=r[0] if r else None, upper=r[1] if r else None)


__all__ = ["HISTORY_KINDS", "HISTORY_MIN_N", "HISTORY_VERSION", "MAX_LINE_BYTES", "MIN_FRACTION_HALF", "MIN_RATIO",
           "PRIOR_GRADES", "SPREAD_FACTOR", "UNCHECKED", "HistoryStat", "MaterialDecision", "aggregate",
           "event_id", "hardening_of", "history_line", "is_human", "material_decisions", "project_key",
           "prior_values", "proposal_range", "with_range"]

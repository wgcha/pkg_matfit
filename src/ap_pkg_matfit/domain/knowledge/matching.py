"""재료 이름 매칭(단계 22 K2 §6.3~§6.5): 이름 점수 + 값·위치 근거 → family 후보·확신도.

입력 이름(재료 키, 층 이름, 가져온 `.k` 부품 이름, 재료카드 이름)은 모두 신뢰하지 않는 입력이다 — 매칭에만 쓰고
어디에도 저장하지 않는다. 같은 입력 → 같은 출력(순수 계산, `difflib`만).

- 이름 점수(§6.3): 기억한 이름(사용자·팀 별칭 파일, 이름 전체 토큰이 같음) 2.5, 정확(별칭 ≥ 3자) 2.0, 짧은 정확
  (≤ 2자) 1.5, 유사(별칭 ≥ 4자, `SequenceMatcher.ratio` ≥ 0.85) 1.6 × ratio, 접두(짧은 쪽 ≥ 4자) 1.6 × 0.9.
  3자 이하 별칭은 유사·접두 일치가 없다. 이름의 연속 토큰 묶음(1~3개)을 `_`로 이어 별칭과 비교한다.
- 가장 긴 정확 일치가 이긴다: 한 이름 안에서 정확 일치(짧은 정확·기억한 이름 = 이름 전체 포함)한 토큰 묶음 안쪽의
  더 짧은 정확 일치와, 그 묶음 안(같은 묶음 포함)의 유사·접두 일치는 점수가 되지 않는다(`die_attach` → die attach,
  그 안의 `die` → Si 다이 아님). 더 긴 별칭이 앞부분 관계(접두, 점수 종류가 유사여도)로 일치하면 그 구간 안쪽(더 짧은
  구간)의 더 짧은 별칭 일치(정확 포함, 기억한 이름 제외)도 점수가 되지 않는다(`die_attachment`·`die_attaching` → die attach 앞부분, 안쪽 `die` → Si 다이
  아님). family의 `not_aliases`가 덮는 구간(접미·붙여 쓴 변형 포함, `catalog.excluded_spans`) 안 일치도 그 family
  점수가 되지 않는다(`silicone`·`silicones`·`SiliconeGel` → Si 다이 아님). 일치 구간: 정확·유사 = 비교한 묶음,
  접두(앞부분 관계) = 별칭이 묶음 앞부분이면 별칭 글자가 걸친 토큰까지, 아니면 묶음.
- 근거(§6.4): 값 v_f(signature 파라미터마다 range 안 +1, limit 안 0, limit 밖 −1의 평균) + 위치 r_f(±0.5).
- 확신도(§6.5): high·medium·low, 후보 = 점수 > 0인 상위 3개."""
from __future__ import annotations

import math
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Mapping, Sequence

from .catalog import Catalog, Family, excluded_spans, normalize_name

REMEMBERED_SCORE = 2.5
EXACT_SCORE = 2.0
SHORT_SCORE = 1.5
SIMILAR_FACTOR = 1.6
SIMILAR_MIN = 0.85            # 유사 일치 ratio 하한(포함)
PREFIX_RATIO = 0.9
SHORT_ALIAS_MAX = 2           # 이 길이 이하 별칭의 정확 일치 = 짧은 정확(확신도 상한 medium)
FUZZY_ALIAS_MIN = 4           # 유사·접두 일치는 이 길이 이상 별칭만
MAX_GROUP = 3                 # 연속 토큰 묶음 최대 개수
ROLE_SCORE = 0.5
MARGIN_MIN = 0.5
EVIDENCE_STRONG = 1.0         # 이름 없이 medium이 되는 근거, high를 막는 다른 family 근거
MAX_CANDIDATES = 3
_EPS = 1e-9

NAME_KINDS = ("remembered", "exact", "short", "similar", "prefix", "")   # 같은 점수면 앞 종류를 기록
NAME_KIND_KO = {"remembered": "기억한 이름", "exact": "별칭", "short": "짧은 별칭", "similar": "비슷한 이름",
                "prefix": "앞부분 일치", "": ""}
CONFIDENCES = ("high", "medium", "low", "assigned")


@dataclass(frozen=True, slots=True)
class FamilyCandidate:
    """family 하나의 매칭 결과. `score` = 이름 점수 + 근거, `evidence` = 값 + 위치 근거(−1.5~1.5).
    `values_in`·`values_out` = 비교한 signature 값 중 range 안·밖 개수(`values_n` = 비교한 개수, 밖 중 limit 밖은
    `values_unphysical`). `role_match` = "match" | "mismatch" | ""(모름·family가 정하지 않음)."""
    family_id: str
    score: float
    name_kind: str = ""
    alias: str = ""
    evidence: float = 0.0
    values_in: int = 0
    values_out: int = 0
    role_match: str = ""
    name_score: float = 0.0
    values_n: int = 0
    values_unphysical: int = 0


@dataclass(frozen=True, slots=True)
class Classification:
    """재료 하나의 분류 제안. `family_id` = high·medium일 때 1위, low면 ""(사람이 직접 골라야 한다).
    `candidates` = 점수 > 0인 상위 3개, `ranked` = 모든 family(점수 내림차순, 같으면 ID 사전순)."""
    family_id: str
    confidence: str
    candidates: tuple[FamilyCandidate, ...]
    margin: float
    ranked: tuple[FamilyCandidate, ...] = ()

    def candidate(self, family_id: str) -> FamilyCandidate | None:
        return next((c for c in self.ranked if c.family_id == family_id), None)


# ---------------------------------------------------------------- 이름 점수(§6.3)

def name_spans(tokens: Sequence[str]) -> tuple[tuple[int, int, str], ...]:
    """연속 토큰 묶음(1~3개)의 ([시작, 끝) 구간, `_`로 이은 문자열). 긴 묶음 먼저, 같은 길이는 앞부터."""
    return tuple((i, i + size, "_".join(tokens[i:i + size]))
                 for size in range(min(MAX_GROUP, len(tokens)), 0, -1) for i in range(len(tokens) - size + 1))


def name_groups(tokens: Sequence[str]) -> tuple[str, ...]:
    """연속 토큰 묶음(1~3개)을 `_`로 이은 문자열(긴 묶음 먼저, 같은 길이는 앞부터, 중복 없음)."""
    return tuple(dict.fromkeys(r for _i, _j, r in name_spans(tokens)))


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def alias_score(r: str, alias: str) -> tuple[float, str]:
    """이름 묶음 r과 별칭(정규화 형식) 하나의 점수와 종류. 일치 없음 → (0, "")."""
    if not r or not alias:
        return 0.0, ""
    n = len(alias)
    if r == alias:
        return (EXACT_SCORE, "exact") if n > SHORT_ALIAS_MAX else (SHORT_SCORE, "short")
    if n < FUZZY_ALIAS_MIN:
        return 0.0, ""
    best: tuple[float, str] = (0.0, "")
    ratio = similarity(r, alias)
    if ratio + _EPS >= SIMILAR_MIN:
        best = (SIMILAR_FACTOR * ratio, "similar")
    short, long_ = (r, alias) if len(r) <= len(alias) else (alias, r)
    if len(short) >= FUZZY_ALIAS_MIN and long_.startswith(short):
        best = _better(best, (SIMILAR_FACTOR * PREFIX_RATIO, "prefix"))
    return best


def _better(a: tuple[float, str], b: tuple[float, str]) -> tuple[float, str]:
    """점수가 큰 쪽, 같으면 종류 순서(기억 > 정확 > 짧은 > 유사 > 접두)가 앞인 쪽."""
    if b[0] > a[0] + _EPS:
        return b
    if abs(b[0] - a[0]) <= _EPS and NAME_KINDS.index(b[1]) < NAME_KINDS.index(a[1]):
        return b
    return a


@dataclass(frozen=True, slots=True)
class NameHit:
    score: float = 0.0
    kind: str = ""
    alias: str = ""


EXACT_KINDS = ("remembered", "exact", "short")


def _inside(i: int, j: int, spans: Iterable[tuple[int, int]], *, strict: bool = False) -> bool:
    """[i, j)가 spans 중 하나 안에 있다(strict = 그보다 짧을 때만)."""
    return any(a <= i and j <= b and (not strict or b - a > j - i) for a, b in spans)


def prefix_related(r: str, alias: str) -> bool:
    """묶음 r과 별칭이 앞부분 관계다(같지 않고, 짧은 쪽 ≥ 4자이고 별칭 ≥ 4자, 긴 쪽이 짧은 쪽으로 시작) — 점수 종류가
    유사여도(`die_attaches` ~ `die_attach`) 접두 관계로 본다."""
    if r == alias or len(alias) < FUZZY_ALIAS_MIN:
        return False
    short, long_ = (r, alias) if len(r) <= len(alias) else (alias, r)
    return len(short) >= FUZZY_ALIAS_MIN and long_.startswith(short)


def _hit_end(tokens: Sequence[str], i: int, j: int, r: str, alias: str, kind: str) -> int:
    """일치 구간의 끝: 별칭이 묶음의 앞부분인 접두 일치는 별칭 글자가 걸친 토큰까지, 나머지는 묶음 끝."""
    if kind != "prefix" or len(alias) >= len(r):
        return j
    n = -1
    for k in range(i, j):
        n += len(tokens[k]) + 1
        if n >= len(alias):
            return k + 1
    return j


def name_scores(names: Iterable[str], catalog: Catalog, remembered: Mapping[str, str] | None = None
                ) -> dict[str, NameHit]:
    """family ID → 이름 점수(모든 이름·별칭 중 최댓값). 기억한 이름은 이름 전체 토큰이 그 이름과 같을 때만.
    한 이름 안에서 더 긴 정확 일치 묶음 안쪽의 일치, family `not_aliases` 묶음 안의 일치는 버린다."""
    known = {f.family_id for f in catalog.families}
    forms = [normalize_name(n) for n in names]
    out: dict[str, NameHit] = {}

    def offer(fid: str, score: float, kind: str, alias: str) -> None:
        cur = out.get(fid, NameHit())
        if _better((cur.score, cur.kind), (score, kind)) != (cur.score, cur.kind):
            out[fid] = NameHit(score, kind, alias)

    for toks in forms:
        full = "_".join(toks)
        fid = (remembered or {}).get(full) if full else None
        hits: list[tuple[str, float, str, str, int, int]] = []      # (family, 점수, 종류, 별칭, 시작, 끝)
        if fid in known:
            hits.append((str(fid), REMEMBERED_SCORE, "remembered", full, 0, len(toks)))
        spans = name_spans(toks)
        longer: list[tuple[int, int, int]] = []                     # 앞부분 관계 일치(시작, 끝, 별칭 길이)
        for fam in catalog.families:
            blocked = excluded_spans(toks, fam.not_aliases)
            for alias in fam.aliases:
                for i, j, r in spans:
                    s, kind = alias_score(r, alias)
                    if s <= 0:
                        continue
                    related = kind != "" and kind not in EXACT_KINDS and prefix_related(r, alias)
                    j = _hit_end(toks, i, j, r, alias, "prefix" if related else kind)
                    if _inside(i, j, blocked):
                        continue
                    hits.append((fam.family_id, s, kind, alias, i, j))
                    if related:
                        longer.append((i, j, len(alias)))
        # 더 긴 별칭의 앞부분 관계 일치(접두·토큰 경계) 구간 안쪽(더 짧은 구간)의 더 짧은 별칭 일치(정확 포함)는 버린다
        # (die_attachment → die_attach 앞부분, 안쪽 die → Si 다이 아님). 남은 정확 일치가 가장 긴 정확 일치 규칙을 이룬다.
        hits = [h for h in hits if h[2] == "remembered" or not any(
            a <= h[4] and h[5] <= b and b - a > h[5] - h[4] and n > len(h[3]) for a, b, n in longer)]
        exact = [(i, j) for _f, _s, kind, _a, i, j in hits if kind in EXACT_KINDS]
        for f, s, kind, alias, i, j in hits:
            if not _inside(i, j, exact, strict=kind in EXACT_KINDS):
                offer(f, s, kind, alias)
    return out


# ---------------------------------------------------------------- 값·위치 근거(§6.4)

def value_evidence(family: Family, values: Mapping[str, float]) -> tuple[float, int, int, int, int]:
    """(v_f, range 안 개수, range 밖 개수, 비교한 개수, limit 밖 개수). signature 파라미터 중 값이 있는 것만 본다.
    비 항목(`ratio_to`)은 대상 값으로 나눈 비로 본다(대상 값이 없거나 ≤ 0이면 비교하지 않음)."""
    total = 0.0
    n = n_in = n_out = n_bad = 0
    for p in family.signature_params:
        e = family.param(p)
        x = values.get(p)
        if e is None or x is None or not math.isfinite(float(x)):
            continue
        xr = float(x)
        if e.ratio_to:
            ref = values.get(e.ratio_to)
            if ref is None or not math.isfinite(float(ref)) or float(ref) <= 0:
                continue
            xr = xr / float(ref)
        n += 1
        if e.range[0] <= xr <= e.range[1]:
            total += 1.0
            n_in += 1
        else:
            n_out += 1
            if not (e.limit[0] <= xr <= e.limit[1]):
                total -= 1.0
                n_bad += 1
    return (total / n if n else 0.0), n_in, n_out, n, n_bad


def role_evidence(family: Family, roles: Iterable[str] | None) -> tuple[float, str]:
    """(r_f, "match"|"mismatch"|""). 위치를 모르거나(None·빈 집합) family가 위치를 정하지 않으면 0."""
    if roles is None or not family.stack_roles:
        return 0.0, ""
    have = set(roles)
    if not have:
        return 0.0, ""
    if have & set(family.stack_roles):
        return ROLE_SCORE, "match"
    return -ROLE_SCORE, "mismatch"


def score_family(family: Family, hit: NameHit, values: Mapping[str, float],
                 roles: Iterable[str] | None) -> FamilyCandidate:
    v, n_in, n_out, n, n_bad = value_evidence(family, values)
    r, match = role_evidence(family, roles)
    e = v + r
    return FamilyCandidate(family.family_id, hit.score + e, hit.kind, hit.alias, e, n_in, n_out, match, hit.score,
                           n, n_bad)


# ---------------------------------------------------------------- 확신도(§6.5)

def rank(candidates: Iterable[FamilyCandidate]) -> tuple[FamilyCandidate, ...]:
    """점수 내림차순, 같으면 family ID 사전순."""
    return tuple(sorted(candidates, key=lambda c: (-round(c.score, 9), c.family_id)))


def confidence_of(ranked: Sequence[FamilyCandidate]) -> tuple[str, float]:
    """(확신도 high|medium|low, margin). `ranked`는 `rank`의 결과(모든 family)."""
    if not ranked:
        return "low", 0.0
    f = ranked[0]
    margin = f.score - ranked[1].score if len(ranked) > 1 else f.score
    wide = margin + _EPS >= MARGIN_MIN
    strong = f.name_kind in ("remembered", "exact")
    rival = any(g.evidence + _EPS >= EVIDENCE_STRONG and g.evidence > f.evidence + _EPS for g in ranked[1:])
    if strong and f.evidence + _EPS >= 0 and wide and not rival:
        return "high", margin
    named = f.name_score > _EPS
    if wide and ((named and f.evidence + _EPS >= 0) or (not named and f.evidence + _EPS >= EVIDENCE_STRONG)):
        return "medium", margin
    return "low", margin


def classify(names: Iterable[str], values: Mapping[str, float], roles: Iterable[str] | None, catalog: Catalog,
             remembered: Mapping[str, str] | None = None) -> Classification:
    """재료 하나의 분류 제안(§6.3~§6.5). `values` = 그 재료의 파라미터 → 값(입력한 값만), `roles` = 적층 위치 집합
    (None = 모름). low면 `family_id`는 비어 있다(후보만)."""
    roles_t = None if roles is None else frozenset(roles)
    hits = name_scores(list(names), catalog, remembered)
    ranked = rank(score_family(f, hits.get(f.family_id, NameHit()), values, roles_t) for f in catalog.families)
    conf, margin = confidence_of(ranked)
    cands = tuple(c for c in ranked if c.score > _EPS)[:MAX_CANDIDATES]
    return Classification(ranked[0].family_id if conf in ("high", "medium") else "", conf, cands, margin, ranked)


def evidence_text(c: FamilyCandidate | None) -> str:
    """근거 한 줄(예 "별칭 emc · 값 2/2 · 위치 맞음"). 별칭·기억한 이름은 표시만 한다(신뢰하지 않는 입력)."""
    if c is None:
        return "근거 없음"
    parts = [f"{NAME_KIND_KO[c.name_kind]} {c.alias}" if c.name_kind else "이름 근거 없음"]
    if c.values_n:
        txt = f"값 {c.values_in}/{c.values_n}"
        if c.values_unphysical:
            txt += f"(한계 밖 {c.values_unphysical})"
        parts.append(txt)
    else:
        parts.append("값 없음")
    if c.role_match == "match":
        parts.append("위치 맞음")
    elif c.role_match == "mismatch":
        parts.append("위치 다름")
    return " · ".join(parts)


__all__ = ["Classification", "FamilyCandidate", "NameHit", "alias_score", "classify", "confidence_of",
           "evidence_text", "name_groups", "name_scores", "name_spans", "prefix_related", "rank", "role_evidence",
           "score_family", "similarity",
           "value_evidence", "CONFIDENCES", "NAME_KINDS", "NAME_KIND_KO", "SIMILAR_MIN"]

"""재료 이름 매칭(단계 22 K2 §6.3~§6.5): 이름 점수 + 값·위치 근거 → family 후보·확신도.

입력 이름(재료 키, 층 이름, 가져온 `.k` 부품 이름, 재료카드 이름)은 모두 신뢰하지 않는 입력이다 — 매칭에만 쓰고
어디에도 저장하지 않는다. 같은 입력 → 같은 출력(순수 계산, `difflib`만).

- 이름 점수(§6.3): 기억한 이름(사용자·팀 별칭 파일, 이름 전체 토큰이 같음) 2.5, 정확(별칭 ≥ 3자) 2.0, 짧은 정확
  (≤ 2자) 1.5, 유사(별칭 ≥ 4자, `SequenceMatcher.ratio` ≥ 0.85) 1.6 × ratio, 접두(짧은 쪽 ≥ 4자) 1.6 × 0.9.
  3자 이하 별칭은 유사·접두 일치가 없다. 이름의 연속 토큰 묶음(1~3개)을 `_`로 이어 별칭과 비교한다.
- 가장 긴 정확 일치가 이긴다: 한 이름 안에서 정확 일치(짧은 정확·기억한 이름 = 이름 전체 포함)한 토큰 묶음 안쪽의
  더 짧은 정확 일치와, 그 묶음 안(같은 묶음 포함)의 유사·접두 일치는 점수가 되지 않는다(`die_attach` → die attach,
  그 안의 `die` → Si 다이 아님). 일치 구간: 정확·유사 = 비교한 묶음, 접두(앞부분 관계) = 별칭이 묶음 앞부분이면 별칭
  글자가 걸친 토큰까지, 아니면 묶음.
- 앞부분 관계(K2 최종 검증): (i) 이름 묶음이 더 긴 별칭을 통째로 품으면(별칭이 묶음의 앞부분, `die_attachment` ⊇
  `die_attach`) 그 구간 안쪽의 더 짧은 별칭 일치(정확 포함, 기억한 이름 제외)는 점수가 되지 않는다. (ii) 이름 묶음이 다른
  family의 더 긴 별칭의 진부분 앞부분이고(`die_att`·`die_a` ⊂ `die_attach`) 그 안에 더 짧은 정확 일치(`die`)가 있으면
  짧은 일치를 지우지 않는다 — 짧은 일치 뒤로 묶음에 3글자 이상 이어지면(`die_att`) 둘 다 앞부분 일치 점수(1.6 × 0.9)의
  "이름 겹침" 후보(확신도 상한 medium), 1~2글자면(`die_a`·`solder_r`) 관계없는 조각이라 앞부분 일치를 버린다.
- family의 `not_aliases`가 덮는 구간(접미·붙여 쓴 변형 포함, `catalog.excluded_spans`) 안 일치는 그 family 점수가 되지
  않는다(`silicone`·`silicones`·`SiliconeGel` → Si 다이 아님). 그 family 일치가 구간 밖에 따로 있으면(`SiC_die`) "재료
  토큰 다름", 다른 family의 not_aliases 구간 안 일치(`muf` ⊂ 언더필 not_aliases)는 "경계 이름"(그 not_alias를 함께 남김) —
  둘 다 확신도 상한 medium.
- 수식 토큰(K2 최종 검증 잔여, `Family.modifiers`): 남은 일치의 별칭이 규칙 heads이고 바로 앞·뒤 토큰(숫자 토큰은 건너뜀,
  복수형 `s`·`es`·`ies`, 붙여 쓴 꼬리)이 규칙 tokens이면 그 일치는 그 family 점수가 되지 않는다(`silicon_gel`·`chip_cap`·
  `die_epoxy`·`silicon_encap` → Si 다이 아님). `reads_as`가 있으면 그 family의 "수식 읽기" 일치(2.0, 머리+수식 구간)를
  더한다(`die_epoxy` → 다이 접착). 수식 읽기는 머리+수식 구간, 읽기 없는 규칙은 수식 토큰 자리 안의 다른 family 유사·접두
  일치를 버린다(`silicon_encap`의 encap ⊂ encapsulant). 규칙이 걸린 이름의 남은 일치와, 버린 family가 다른 이름(층 이름
  등)에서 맞은 일치는 모두 "수식 토큰"(확신도 상한 medium).
- 옆 낱말(K2 마지막 검증, 규칙 `known`): 남은 일치의 별칭이 옆 낱말 규칙 heads(`silicon`·`si`)이고 바로 앞·뒤 글자 토큰(숫자
  건너뜀)이 known(위치·번호·순서·다이 형태 낱말, 복수형 포함)에 없으면 그 이름의 일치와, 그 family가 다른 이름에서 맞은
  일치는 모두 "모르는 옆 낱말"(확신도 상한 medium — silicon이 silicone 오타일 수 있다: `silicon_emcs`·`silicon_edge`).
- 근거(§6.4): 값 v_f(signature 파라미터마다 range 안 +1, limit 안 0, limit 밖 −1의 평균) + 위치 r_f(±0.5).
- 확신도(§6.5): high·medium·low, 후보 = 점수 > 0인 상위 3개."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Iterable, Mapping, Sequence

from .catalog import Catalog, Family, ModifierRule, excluded_spans, normalize_name

REMEMBERED_SCORE = 2.5
EXACT_SCORE = 2.0
SHORT_SCORE = 1.5
SIMILAR_FACTOR = 1.6
SIMILAR_MIN = 0.85            # 유사 일치 ratio 하한(포함)
PREFIX_RATIO = 0.9
PARTIAL_SCORE = SIMILAR_FACTOR * PREFIX_RATIO   # 앞부분 일치 점수 = 이름 겹침 후보 점수
OVERLAP_TAIL_MIN = 3          # 짧은 정확 일치 뒤로 이 글자 수 이상 이어져야 더 긴 별칭의 앞부분으로 본다(이름 겹침)
SHORT_ALIAS_MAX = 2           # 이 길이 이하 별칭의 정확 일치 = 짧은 정확(확신도 상한 medium)
FUZZY_ALIAS_MIN = 4           # 유사·접두 일치는 이 길이 이상 별칭만
MAX_GROUP = 3                 # 연속 토큰 묶음 최대 개수
ROLE_SCORE = 0.5
MARGIN_MIN = 0.5
EVIDENCE_STRONG = 1.0         # 이름 없이 medium이 되는 근거, high를 막는 다른 family 근거
MAX_CANDIDATES = 3
_EPS = 1e-9

NAME_KINDS = ("remembered", "exact", "modifier", "short", "similar", "prefix", "")   # 같은 점수면 앞 종류를 기록
NAME_KIND_KO = {"remembered": "기억한 이름", "exact": "다른 이름", "modifier": "수식 읽기", "short": "짧은 다른 이름",
                "similar": "비슷한 이름", "prefix": "앞부분 일치", "": ""}
CAUTION_KO = {"overlap": "이름 겹침", "foreign": "재료 토큰 다름", "boundary": "경계 이름", "modifier": "수식 토큰",
              "neighbor": "모르는 옆 낱말"}
CAUTIONS = ("overlap", "foreign", "boundary", "modifier", "neighbor")
CONFIDENCES = ("high", "medium", "low", "assigned")


@dataclass(frozen=True, slots=True)
class FamilyCandidate:
    """family 하나의 매칭 결과. `score` = 이름 점수 + 근거, `evidence` = 값 + 위치 근거(−1.5~1.5).
    `values_in`·`values_out` = 비교한 signature 값 중 range 안·밖 개수(`values_n` = 비교한 개수, 밖 중 limit 밖은
    `values_unphysical`). `role_match` = "match" | "mismatch" | ""(모름·family가 정하지 않음).
    확인 필요 표시(K2 최종 검증, 하나라도 있으면 확신도 상한 medium — 기억한 이름 제외): `overlap` = 이름이 이 별칭과
    다른 family 별칭(값)에 같이 걸림(짧은 정확 일치 ⊂ 더 긴 별칭의 앞부분), `foreign` = 이 family의 not_alias(값)가 재료
    이름에 같이 있음(`SiC_die`), `boundary` = 이 일치가 다른 family(값)의 not_aliases 구간 안(경계 용어 `muf`, 그 not_alias =
    `boundary_term`), `modifier` = 이 일치가 나온 이름에 수식 토큰 규칙이 걸림(값 "머리+수식", `die_epoxy` → "die+epoxy"),
    `neighbor` = 이 일치가 나온 이름에 옆 낱말 규칙이 걸림(값 = 그 머리 별칭, `silicon_encap` → "silicon")."""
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
    overlap: str = ""
    foreign: str = ""
    boundary: str = ""
    boundary_term: str = ""
    modifier: str = ""
    neighbor: str = ""

    @property
    def capped(self) -> bool:
        """확인 필요 표시가 있어 high가 될 수 없다(기억한 이름은 사람이 확정한 이름이라 제외)."""
        return bool(self.cautions())

    def cautions(self) -> tuple[str, ...]:
        """확인 필요 표시 종류("overlap"·"foreign"·"boundary"·"modifier"·"neighbor") — 기억한 이름이면 없음."""
        if self.name_kind == "remembered":
            return ()
        return tuple(k for k in CAUTIONS if getattr(self, k))


@dataclass(frozen=True, slots=True)
class ModifierHit:
    """수식 토큰 규칙으로 버린 별칭 일치(메모용 — 카탈로그 문자열만): `family_id` = 버린 family, `head` = 그 별칭,
    `token` = 수식 토큰(규칙의 글자), `reads_as` = 읽은 family(없으면 ""), `layer` = 규칙이 온 층."""
    family_id: str
    head: str
    token: str
    reads_as: str = ""
    layer: str = "builtin"


@dataclass(frozen=True, slots=True)
class NeighborHit:
    """옆 낱말 규칙이 걸린 일치(메모용 — 카탈로그 문자열만): `family_id` = 규칙의 family, `head` = 그 별칭, `layer` = 규칙이
    온 층. 옆 낱말 자체는 신뢰하지 않는 입력이라 남기지 않는다."""
    family_id: str
    head: str
    layer: str = "builtin"


@dataclass(frozen=True, slots=True)
class Classification:
    """재료 하나의 분류 제안. `family_id` = high·medium일 때 1위, low면 ""(사람이 직접 골라야 한다).
    `candidates` = 점수 > 0인 상위 3개, `ranked` = 모든 family(점수 내림차순, 같으면 ID 사전순),
    `modified` = 수식 토큰 규칙으로 버린 일치(메모용), `neighbors` = 옆 낱말 규칙이 걸린 일치(메모용)."""
    family_id: str
    confidence: str
    candidates: tuple[FamilyCandidate, ...]
    margin: float
    ranked: tuple[FamilyCandidate, ...] = ()
    modified: tuple[ModifierHit, ...] = ()
    neighbors: tuple[NeighborHit, ...] = ()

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
    """family 하나의 이름 점수. `overlap`·`foreign`·`boundary`(`boundary_term`)·`modifier`·`neighbor` = 확인 필요 표시
    (`FamilyCandidate`와 같은 뜻)."""
    score: float = 0.0
    kind: str = ""
    alias: str = ""
    overlap: str = ""
    foreign: str = ""
    boundary: str = ""
    boundary_term: str = ""
    modifier: str = ""
    neighbor: str = ""

    def flagged(self) -> bool:
        return bool(self.overlap or self.foreign or self.boundary or self.modifier or self.neighbor)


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


@dataclass(slots=True)
class _Hit:
    """이름 하나 안의 일치 하나(계산 중에만 쓴다). [i, j) = 일치 구간."""
    family_id: str
    score: float
    kind: str
    alias: str
    i: int
    j: int
    overlap: str = ""
    boundary: str = ""
    boundary_term: str = ""
    modifier: str = ""
    neighbor: str = ""


def _better_hit(cur: NameHit | None, new: NameHit) -> bool:
    """new가 cur보다 낫다: 점수가 크고, 같으면 종류 순서(기억 > 정확 > 짧은 > 유사 > 접두), 같으면 확인 필요 표시 없는 쪽."""
    if cur is None:
        return True
    if new.score > cur.score + _EPS:
        return True
    if abs(new.score - cur.score) > _EPS:
        return False
    a, b = NAME_KINDS.index(cur.kind), NAME_KINDS.index(new.kind)
    if b != a:
        return b < a
    return cur.flagged() and not new.flagged()


def _overlaps(toks: Sequence[str], hits: list[_Hit], partial: Sequence[_Hit]) -> set[int]:
    """규칙 (ii): 이름 묶음이 더 긴 별칭의 진부분 앞부분인 일치 P(`die_att` ⊂ `die_attach`) 안에 다른 family의 더 짧은
    정확 일치 h(`die`)가 있으면 h를 지우지 않는다. h 뒤로 P 구간에 `OVERLAP_TAIL_MIN`글자 이상 이어지면 P와 h 모두
    앞부분 일치 점수의 이름 겹침 후보, 아니면 P는 관계없는 조각(버림). 버릴 P의 id 집합을 돌려준다."""
    drop: set[int] = set()
    for p in partial:
        inner = [h for h in hits if h.kind in ("exact", "short") and h.family_id != p.family_id
                 and p.i <= h.i and h.j <= p.j and h.j - h.i < p.j - p.i]
        if not inner:
            continue                                         # 같은 family 안쪽 일치뿐이거나 없음 → 그대로
        tail = sum(len(t) for t in toks[max(h.j for h in inner):p.j])
        if tail < OVERLAP_TAIL_MIN:
            drop.add(id(p))                                  # die_a·solder_r: 짧은 정확 일치가 원래대로 이긴다
            continue
        short = max(inner, key=lambda h: (h.j - h.i, len(h.alias)))
        p.score, p.overlap = min(p.score, PARTIAL_SCORE), short.alias
        for h in inner:
            h.score, h.overlap = min(h.score, PARTIAL_SCORE), p.alias
    return drop


def _plural(t: str, tokens: Iterable[str]) -> str:
    """토큰 t가 수식 토큰(또는 그 복수형 `s`·`es`·`ies` — `gels`·`glasses`·`epoxies`)이면 그 수식 토큰(규칙 글자),
    아니면 ""."""
    toks = tuple(tokens)
    if t in toks:
        return t
    if len(t) > 2 and t.endswith("s") and t[:-1] in toks:
        return t[:-1]
    if len(t) > 3 and t.endswith("es") and t[:-2] in toks:
        return t[:-2]
    if len(t) > 4 and t.endswith("ies") and t[:-3] + "y" in toks:
        return t[:-3] + "y"
    return ""


def _beside(toks: Sequence[str], h: _Hit) -> list[tuple[str, int, int]]:
    """일치 h 바로 뒤·앞의 토큰(숫자 토큰은 건너뜀): [(토큰, 머리+그 토큰 구간 시작, 끝)]."""
    places: list[tuple[str, int, int]] = []
    k = h.j
    while k < len(toks) and toks[k].isdigit():
        k += 1
    if k < len(toks):
        places.append((toks[k], h.i, k + 1))
    k = h.i - 1
    while k >= 0 and toks[k].isdigit():
        k -= 1
    if k >= 0:
        places.append((toks[k], k, h.j))
    return places


def _modifier_matches(toks: Sequence[str], h: _Hit, rules: Sequence[ModifierRule]
                      ) -> list[tuple[str, ModifierRule, int, int]]:
    """일치 h(별칭이 규칙 heads)에 붙은 수식 토큰: [(수식 토큰, 규칙, 머리+수식 구간 시작, 끝)]. 볼 곳 = 뒤 토큰, 앞 토큰
    (숫자 토큰은 건너뜀), 붙여 쓴 꼬리(정확 일치가 아닌 머리 묶음이 별칭 + 수식이면 — `silicongel`·`chipcaps`). 옆 낱말
    규칙(`known`)은 여기서 보지 않는다(`_apply_neighbors`)."""
    mine = [r for r in rules if h.alias in r.heads and r.tokens]
    if not mine:
        return []
    places = _beside(toks, h)
    if h.kind not in EXACT_KINDS:
        joined, head = "".join(toks[h.i:h.j]), h.alias.replace("_", "")
        if joined.startswith(head) and len(joined) > len(head):
            places.append((joined[len(head):], h.i, h.j))
    out: list[tuple[str, ModifierRule, int, int]] = []
    for t, a, b in places:
        for r in mine:
            m = _plural(t, r.tokens)
            if m:
                out.append((m, r, a, b))
    return out


def _apply_modifiers(toks: Sequence[str], hits: list[_Hit], catalog: Catalog, known: set[str],
                     modified: list[ModifierHit]) -> list[_Hit]:
    """수식 토큰 규칙(§6.3): 남은 일치 중 규칙 heads 별칭에 수식 토큰이 붙은 일치를 버리고(기억한 이름 제외), `reads_as`가
    있으면 그 family의 수식 읽기 일치를 더한다. 수식 읽기는 머리+수식 구간, 읽기 없는 규칙은 수식 토큰 자리(K2 마지막 검증)
    안의 다른 family 유사·접두 일치를 버린다(수식 토큰은 재료 별칭이 아니다 — `die_epoxy`의 epoxy ⊂ epoxy_molding_compound,
    `silicon_encap`의 encap ⊂ encapsulant). 정확 일치는 남는다(`si_adhesive` → 다이 접착). 규칙이 걸리면 그 이름의 남은
    일치에 모두 "수식 토큰" 표시."""
    rules = {f.family_id: f.modifiers for f in catalog.families if any(r.tokens for r in f.modifiers)}
    if not rules:
        return hits
    found: list[tuple[_Hit, list[tuple[str, ModifierRule, int, int]]]] = []
    for h in hits:
        if h.kind != "remembered" and h.family_id in rules:
            got = _modifier_matches(toks, h, rules[h.family_id])
            if got:
                found.append((h, got))
    if not found:
        return hits
    gone = {id(h) for h, _g in found}
    kept = [h for h in hits if id(h) not in gone]
    added: list[_Hit] = []
    tag = ""
    for h, got in found:
        token, rule, a, b = got[0]
        reading = next(((t, r, x, y) for t, r, x, y in got if r.reads_as and r.reads_as in known), None)
        if reading is not None:
            token, rule, a, b = reading
        tag = tag or f"{h.alias}+{token}"
        modified.append(ModifierHit(h.family_id, h.alias, token, rule.reads_as, rule.layer))
        if reading is not None:
            spans, keep_fid = [(a, b)], rule.reads_as             # 수식 읽기: 머리+수식 구간
        else:
            # 읽기 없는 규칙: 수식 토큰 자리만(머리까지 덮는 더 긴 별칭 유사 일치는 남긴다 — die_1_pad ~ die_pad → 구리)
            spans = [(x, x + 1) if x < h.i else (y - 1, y) for _t, _r, x, y in got if x < h.i or y > h.j]
            keep_fid = ""
        kept = [x for x in kept if x.family_id == keep_fid or x.kind in EXACT_KINDS
                or not any(lo <= x.i and x.j <= hi for lo, hi in spans)]
        if reading is not None:
            added.append(_Hit(rule.reads_as, EXACT_SCORE, "modifier", f"{h.alias}+{token}", a, b))
    out = kept + added
    for x in out:
        if x.kind != "remembered":
            x.modifier = tag
    return out


def _neighbor_rules(catalog: Catalog) -> dict[str, dict[str, tuple[tuple[str, ...], str]]]:
    """옆 낱말 규칙(`ModifierRule.known`): family → 머리 별칭 → (그 머리의 모든 규칙 known 합집합, 첫 규칙의 층)."""
    out: dict[str, dict[str, tuple[tuple[str, ...], str]]] = {}
    for f in catalog.families:
        for r in f.modifiers:
            if not r.known:
                continue
            mine = out.setdefault(f.family_id, {})
            for h in r.heads:
                known, layer = mine.get(h, ((), r.layer))
                mine[h] = (tuple(dict.fromkeys(known + r.known)), layer)
    return out


def _apply_neighbors(toks: Sequence[str], hits: list[_Hit],
                     rules: Mapping[str, Mapping[str, tuple[tuple[str, ...], str]]],
                     found: list[NeighborHit]) -> None:
    """옆 낱말 규칙(§6.3, K2 마지막 검증): 남은 일치 중 별칭이 옆 낱말 규칙 머리(`silicon`·`si`)이고 바로 앞·뒤 토큰(숫자
    토큰은 건너뜀)이 그 머리의 `known`(위치·번호·순서 낱말, 복수형 포함)에 없는 글자 토큰이면 그 이름의 일치에 모두
    "모르는 옆 낱말" 표시(기억한 이름 제외 — 확신도 상한 medium). silicon이 silicone 오타일 수 있어서다(`silicon_encap`)."""
    tag = ""
    for h in hits:
        if h.kind == "remembered":
            continue
        rule = rules.get(h.family_id, {}).get(h.alias)
        if rule is None:
            continue
        if any(not _plural(t, rule[0]) for t, _a, _b in _beside(toks, h)):
            tag = tag or h.alias
            found.append(NeighborHit(h.family_id, h.alias, rule[1]))
    if tag:
        for x in hits:
            if x.kind != "remembered":
                x.neighbor = tag


def name_detail(names: Iterable[str], catalog: Catalog, remembered: Mapping[str, str] | None = None
                ) -> tuple[dict[str, NameHit], tuple[ModifierHit, ...], tuple[NeighborHit, ...]]:
    """`name_scores`와 같고, 수식 토큰 규칙으로 버린 일치(`ModifierHit`)·옆 낱말 규칙이 걸린 일치(`NeighborHit`)도
    돌려준다(메모용)."""
    known = {f.family_id for f in catalog.families}
    forms = [normalize_name(n) for n in names]
    out: dict[str, NameHit] = {}
    foreign: dict[str, str] = {}                                   # family → 재료 이름에 있는 그 family not_alias
    modified: list[ModifierHit] = []
    nb_rules = _neighbor_rules(catalog)
    neighbors: list[NeighborHit] = []

    for toks in forms:
        full = "_".join(toks)
        fid = (remembered or {}).get(full) if full else None
        hits: list[_Hit] = []
        if fid in known:
            hits.append(_Hit(str(fid), REMEMBERED_SCORE, "remembered", full, 0, len(toks)))
        spans = name_spans(toks)
        blocked_by: dict[str, tuple[tuple[int, int], ...]] = {}
        terms: list[tuple[str, int, int, str]] = []                 # (family, 시작, 끝, not_alias)
        for fam in catalog.families:
            for na in fam.not_aliases:
                got = excluded_spans(toks, (na,))
                if got:
                    blocked_by[fam.family_id] = blocked_by.get(fam.family_id, ()) + got
                    terms += [(fam.family_id, a, b, na) for a, b in got]
                    foreign.setdefault(fam.family_id, na)
        longer: list[tuple[int, int, int]] = []          # (i) 이름이 통째로 품은 더 긴 별칭(시작, 끝, 별칭 길이)
        partial: list[_Hit] = []                         # (ii) 이름 묶음이 더 긴 별칭의 진부분 앞부분
        for fam in catalog.families:
            blocked = blocked_by.get(fam.family_id, ())
            for alias in fam.aliases:
                for i, j, r in spans:
                    s, kind = alias_score(r, alias)
                    if s <= 0:
                        continue
                    related = kind not in EXACT_KINDS and prefix_related(r, alias)
                    j = _hit_end(toks, i, j, r, alias, "prefix" if related else kind)
                    if _inside(i, j, blocked):
                        continue
                    around = sorted(((b - a, -len(na), g, na) for g, a, b, na in terms
                                     if g != fam.family_id and a <= i and j <= b))
                    if kind not in EXACT_KINDS and any(len(na) > len(alias) for *_x, na in around):
                        continue        # 다른 family의 더 긴 not_alias(chip_capacitor) 안의 더 짧은 별칭 유사·접두(chip_attach)
                    # 경계 이름: 일치를 덮는 다른 family not_alias 중 가장 좁은 구간(같으면 긴 not_alias) — 원인 not_alias
                    bnd, term = (around[0][2], around[0][3]) if around else ("", "")
                    h = _Hit(fam.family_id, s, kind, alias, i, j, boundary=bnd, boundary_term=term)
                    hits.append(h)
                    if related and len(r) < len(alias):
                        partial.append(h)
                    elif related:
                        longer.append((i, j, len(alias)))
        # (i) 이름이 통째로 품은 더 긴 별칭 구간 안쪽(더 짧은 구간)의 더 짧은 별칭 일치(정확 포함)는 버린다
        # (die_attachment → die_attach, 안쪽 die → Si 다이 아님). (ii) 이름 겹침은 남은 일치로 본다. 남은 정확 일치가
        # 가장 긴 정확 일치 규칙을 이룬다. 그 뒤 수식 토큰 규칙(남은 일치만 — die_attach_film의 die는 이미 빠짐).
        hits = [h for h in hits if h.kind == "remembered" or not any(
            a <= h.i and h.j <= b and b - a > h.j - h.i and n > len(h.alias) for a, b, n in longer)]
        alive = {id(h) for h in hits}
        drop = _overlaps(toks, hits, [p for p in partial if id(p) in alive])
        hits = [h for h in hits if id(h) not in drop]
        exact = [(h.i, h.j) for h in hits if h.kind in EXACT_KINDS]
        hits = [h for h in hits if not _inside(h.i, h.j, exact, strict=h.kind in EXACT_KINDS)]
        hits = _apply_modifiers(toks, hits, catalog, known, modified)
        if nb_rules:
            _apply_neighbors(toks, hits, nb_rules, neighbors)
        for h in hits:
            hit = NameHit(h.score, h.kind, h.alias, h.overlap, "", h.boundary, h.boundary_term, h.modifier, h.neighbor)
            if _better_hit(out.get(h.family_id), hit):
                out[h.family_id] = hit
    dropped: dict[str, str] = {}
    for m in modified:
        dropped.setdefault(m.family_id, f"{m.head}+{m.token}")
    unknown_next: dict[str, str] = {}
    for nb in neighbors:
        unknown_next.setdefault(nb.family_id, nb.head)
    for f, hit in list(out.items()):
        if f in foreign and hit.kind != "remembered":
            out[f] = replace(hit, foreign=foreign[f])            # SiC_die: 다이로 두되 확인 필요
        if f in dropped and hit.kind != "remembered" and not out[f].modifier:
            # 수식 토큰으로 버린 family가 다른 이름(층 이름 chip 등)에서 맞았다: 그 family로 두되 확인 필요(재료 토큰
            # 다름과 같은 규칙 — 재료 키 die_epoxy + 층 이름 chip은 실리콘 다이 high가 아니다)
            out[f] = replace(out[f], modifier=dropped[f])
        if f in unknown_next and hit.kind != "remembered" and not out[f].neighbor:
            # 옆 낱말 규칙이 걸린 family가 다른 이름에서 깨끗하게 맞아도 확인 필요(같은 규칙 — 재료 키 silicon_encap +
            # 층 이름 die는 실리콘 다이 high가 아니다)
            out[f] = replace(out[f], neighbor=unknown_next[f])
    return out, tuple(dict.fromkeys(modified)), tuple(dict.fromkeys(neighbors))


def name_scores(names: Iterable[str], catalog: Catalog, remembered: Mapping[str, str] | None = None
                ) -> dict[str, NameHit]:
    """family ID → 이름 점수(모든 이름·별칭 중 최댓값). 기억한 이름은 이름 전체 토큰이 그 이름과 같을 때만.
    한 이름 안에서 더 긴 정확 일치 묶음 안쪽의 일치, 이름이 통째로 품은 더 긴 별칭 안쪽의 일치, family `not_aliases`
    묶음 안의 일치, 수식 토큰이 붙은 별칭 일치는 버린다. 이름 겹침·재료 토큰 다름·경계 이름·수식 토큰·모르는 옆 낱말은
    확인 필요 표시로 남긴다(§6.3)."""
    return name_detail(names, catalog, remembered)[0]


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
                           n, n_bad, hit.overlap, hit.foreign, hit.boundary, hit.boundary_term, hit.modifier,
                           hit.neighbor)


# ---------------------------------------------------------------- 확신도(§6.5)

def rank(candidates: Iterable[FamilyCandidate]) -> tuple[FamilyCandidate, ...]:
    """점수 내림차순, 같으면 family ID 사전순."""
    return tuple(sorted(candidates, key=lambda c: (-round(c.score, 9), c.family_id)))


def confidence_of(ranked: Sequence[FamilyCandidate]) -> tuple[str, float]:
    """(확신도 high|medium|low, margin). `ranked`는 `rank`의 결과(모든 family). 1위에 확인 필요 표시(이름 겹침·재료
    토큰 다름·경계 이름·수식 토큰·모르는 옆 낱말, `FamilyCandidate.capped`)가 있으면 high가 되지 않는다(상한 medium)."""
    if not ranked:
        return "low", 0.0
    f = ranked[0]
    margin = f.score - ranked[1].score if len(ranked) > 1 else f.score
    wide = margin + _EPS >= MARGIN_MIN
    strong = f.name_kind in ("remembered", "exact")
    rival = any(g.evidence + _EPS >= EVIDENCE_STRONG and g.evidence > f.evidence + _EPS for g in ranked[1:])
    if strong and f.evidence + _EPS >= 0 and wide and not rival and not f.capped:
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
    hits, modified, neighbors = name_detail(list(names), catalog, remembered)
    ranked = rank(score_family(f, hits.get(f.family_id, NameHit()), values, roles_t) for f in catalog.families)
    conf, margin = confidence_of(ranked)
    cands = tuple(c for c in ranked if c.score > _EPS)[:MAX_CANDIDATES]
    return Classification(ranked[0].family_id if conf in ("high", "medium") else "", conf, cands, margin, ranked,
                          modified, neighbors)


def evidence_text(c: FamilyCandidate | None) -> str:
    """근거 한 줄(예 "별칭 emc · 값 2/2 · 위치 맞음", 확인 필요면 "별칭 die · 재료 토큰 다름 · 값 없음"). 별칭·기억한
    이름은 표시만 한다(신뢰하지 않는 입력)."""
    if c is None:
        return "근거 없음"
    parts = [f"{NAME_KIND_KO[c.name_kind]} {c.alias}" if c.name_kind else "이름 근거 없음"]
    parts += [CAUTION_KO[k] for k in c.cautions()]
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


__all__ = ["CAUTION_KO", "CAUTIONS", "Classification", "FamilyCandidate", "ModifierHit", "NameHit", "NeighborHit",
           "alias_score",
           "classify", "confidence_of", "evidence_text", "name_detail", "name_groups", "name_scores", "name_spans",
           "prefix_related", "rank", "role_evidence",
           "score_family", "similarity",
           "value_evidence", "CONFIDENCES", "NAME_KINDS", "NAME_KIND_KO", "SIMILAR_MIN"]

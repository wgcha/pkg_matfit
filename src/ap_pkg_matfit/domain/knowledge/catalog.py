"""재료 계열 카탈로그(단계 22 K1 §3): 층(dict) 해석·검사·병합, 지문, 이름 정규화, 정확 별칭, 계획 근거.

입력은 infrastructure가 yaml에서 읽은 dict다(이 모듈은 파일·yaml을 모른다). 층 = builtin(저장소) < team(읽기 전용
폴더들) < user(사용자 설정 폴더). 형식·검사 오류가 있는 로컬 층은 그 층 전체를 버리고(`merge`가 이슈를 남김) 아래 층
값으로 돌아간다. 관계식은 정규식 파서로만 읽는다(`eval` 없음)."""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Collection, Iterable, Mapping, Sequence

from ..hardening import HS_KEYS, SWIFT_KEYS, WEIGHT_KEY
from ..hashing import OMIT_DEFAULT, content_hash
from ..materials import SOFT_NU_MIN, ParameterSpec

SCHEMA = 1
UNITS = "ton-mm-s"
TEMPERATURE = "room"
MODEL_ID = "plastic_erosion@1"
LAYERS = ("builtin", "team", "user")
LAYER_KO = {"builtin": "기본 참고값표", "team": "팀 참고값표", "user": "내 참고값표"}
GROUPS = ("polymer", "laminate", "semiconductor", "metal", "ceramic_glass")
STACK_ROLES = ("bottom", "top_cover", "interlayer_thin", "interlayer_thick")
MODEL_MODES = ("elastic", "brittle", "plastic", "plastic_erosion", "cohesive")
HARDENINGS = ("none", "bilinear", "swift", "hs", "swift_hs")
FIX_KINDS = ("never", "prefer", "always")
LIMIT_BASES = ("source", "rule")
RELATION_GRADES = ("caution", "unphysical")
BUILTIN_SOURCE_KINDS = ("paper", "handbook", "standard", "datasheet_range", "rule")
LOCAL_SOURCE_KINDS = BUILTIN_SOURCE_KINDS + ("internal_test",)
LOCAL_PREFIX = {"user": "local_", "team": "team_"}
SOURCE_BASIS = ("source", "source")
RULE_LIMIT_KO = "규칙 한계"
MAX_LABEL = 40
MAX_REASON = 500
MIN_ALIAS = 2
NUM_ABS_MAX = 1e15            # 숫자 칸(typical·range·limit·관계식 수) 절댓값 상한 — ton-mm-s 물성은 이보다 훨씬 작다
YEAR_RANGE = (1900, 2100)     # 출처 year(선택 칸)

# 경화 형식 → 그 형식이 쓰는 파라미터(`domain.hardening.law_from_params`가 받는 조합과 같다, 시험으로 고정)
HARDENING_PARAMS: Mapping[str, tuple[str, ...]] = {
    "none": (),
    "bilinear": ("sigma_y", "etan"),
    "swift": SWIFT_KEYS,
    "hs": ("sigma_y", *HS_KEYS),
    "swift_hs": (*SWIFT_KEYS, "sigma_y", *HS_KEYS, WEIGHT_KEY),
}

_FAMILY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
_SOURCE_RE = re.compile(r"^[a-z0-9_]+$")
_MATERIAL_RE = re.compile(r"^[a-z0-9_]+$")
_LAYER_PREFIX_RE = re.compile(r"^(l|ly|layer)\d+$")

Pair = tuple[float, float]


# ---------------------------------------------------------------- 데이터

@dataclass(frozen=True, slots=True)
class LayerIssue:
    layer: str
    label: str
    message: str


@dataclass(frozen=True, slots=True)
class Source:
    source_id: str
    kind: str
    title: str = ""
    year: int | None = None
    doi: str = ""
    url: str = ""
    quote: str = ""
    note: str = ""
    layer: str = "builtin"


@dataclass(frozen=True, slots=True)
class ParamEntry:
    name: str
    typical: float
    range: Pair
    limit: Pair
    limit_basis: tuple[str, str]          # (하한 근거, 상한 근거): source | rule
    src: tuple[str, ...]
    fix: str = "never"
    ratio_to: str = ""
    note: str = ""
    layer: str = "builtin"                # typical·range가 온 층
    limit_layer: str = "builtin"          # limit이 온 층
    limit_src: tuple[str, ...] = ()       # limit의 출처(기본 = src)
    limit_reason: str = ""                # 로컬 층이 limit을 바꾼 이유
    # 추정 항목(§3.10): 직접 잰 값이 없어 typical·range를 문헌에서 어림했다(신뢰도 낮음). limit은 재료 모델 입력 범위
    # 그대로라 물리 한계가 아니고, 물리 타당성 판정 근거(`basis_from`)·탐색 절대 한계 기본값에 쓰지 않는다
    estimate: bool = field(default=False, metadata={OMIT_DEFAULT: True})

    def basis_text(self) -> str:
        lo, hi = self.limit_basis
        return lo if lo == hi else f"하한 {lo} · 상한 {hi}"


@dataclass(frozen=True, slots=True)
class Term:
    coef: float = 1.0
    name: str = ""
    den: str = ""
    const: float | None = None

    def names(self) -> tuple[str, ...]:
        return tuple(n for n in (self.name, self.den) if n)

    def value(self, vals: Mapping[str, float]) -> float | None:
        if self.const is not None:
            return self.const
        x = vals.get(self.name)
        if x is None or not math.isfinite(x):
            return None
        if self.den:
            d = vals.get(self.den)
            if d is None or not math.isfinite(d) or d == 0:
                return None
            x = x / d
        return self.coef * x


@dataclass(frozen=True, slots=True)
class Relation:
    rule: str
    lhs: Term
    op: str
    rhs: Term
    grade: str = "caution"
    src: tuple[str, ...] = ()
    layer: str = "builtin"

    def names(self) -> tuple[str, ...]:
        return self.lhs.names() + self.rhs.names()

    def holds(self, vals: Mapping[str, float]) -> bool | None:
        """관계식이 성립하면 True, 어기면 False, 이름이 하나라도 없으면 None."""
        a, b = self.lhs.value(vals), self.rhs.value(vals)
        if a is None or b is None:
            return None
        return {"<=": a <= b, ">=": a >= b, "<": a < b, ">": a > b}[self.op]


@dataclass(frozen=True, slots=True)
class ModelHint:
    mode: str
    hardening: str
    tests: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True, slots=True)
class ModifierRule:
    """수식 토큰 규칙(단계 22 K2 §3.2·§6.3): 이름에서 이 family 별칭 `heads` 중 하나에 맞은 일치 바로 앞·뒤 토큰(숫자 토큰은
    건너뜀, 복수형 `s`·`es`·`ies`, 붙여 쓴 꼬리 포함)이 `tokens`(형태·접착·부품 수식)에 있으면 그 일치는 이 family 점수가
    되지 않는다(`silicon_gel`·`chip_cap`·`die_epoxy` → 실리콘 다이 아님). `reads_as` = 그 이름을 이 family로 읽는다(수식
    읽기, 확신도 상한 medium — `die_epoxy` → 다이 접착). `layer` = 규칙이 온 층(로컬 층은 `overrides.<family>.modifiers_add`로
    늘린다).

    옆 낱말 규칙(K2 마지막 검증, `tokens` 대신 `known`): `heads` 일치 바로 앞·뒤(숫자 토큰은 건너뜀)의 글자 토큰이 `known`
    (위치·번호·순서 낱말, 복수형 포함 — 같은 머리의 모든 옆 낱말 규칙을 합친다)에 없으면 그 이름의 일치는 모두 "모르는 옆
    낱말"(확신도 상한 medium) — `silicon_encap`(silicone 오타일 수 있음) → 실리콘 다이 high 아님."""
    heads: tuple[str, ...]
    tokens: tuple[str, ...]
    reads_as: str = field(default="", metadata={OMIT_DEFAULT: True})
    layer: str = "builtin"
    known: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class Family:
    family_id: str
    group: str
    label_ko: str
    aliases: tuple[str, ...] = ()
    signature_params: tuple[str, ...] = ()
    stack_roles: tuple[str, ...] = ()
    models: tuple[ModelHint, ...] = ()
    params: tuple[ParamEntry, ...] = ()
    relations: tuple[Relation, ...] = ()
    identifiable_by: tuple[tuple[str, tuple[str, ...]], ...] = ()
    layer: str = "builtin"
    # 이 family로 매칭하지 않을 이름(정규화 형식, 단계 22 K2 §3.2): 이름 안에 이 토큰 묶음이 있으면 그 묶음 안의
    # 별칭 일치(정확·유사·접두)는 이 family 점수가 되지 않는다(예 si_die: silicone·si_3_n_4). 빈 값은 지문에서 빠진다
    not_aliases: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 수식 토큰 규칙(단계 22 K2 §3.2·§6.3, `ModifierRule`): 별칭 옆에 붙으면 이 family로 보지 않는 수식 토큰. 빈 값은 지문에서
    # 빠진다
    modifiers: tuple[ModifierRule, ...] = field(default=(), metadata={OMIT_DEFAULT: True})

    def param(self, name: str) -> ParamEntry | None:
        return next((p for p in self.params if p.name == name), None)


@dataclass(frozen=True, slots=True)
class ParamOverride:
    name: str
    typical: float | None = None
    range: Pair | None = None
    limit: Pair | None = None
    limit_basis: tuple[str, str] | None = None
    src: tuple[str, ...] = ()
    reason: str = ""
    fix: str | None = None
    ratio_to: str | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class FamilyOverride:
    family_id: str
    params: tuple[ParamOverride, ...] = ()
    relations_add: tuple[Relation, ...] = ()
    modifiers_add: tuple[ModifierRule, ...] = ()


@dataclass(frozen=True, slots=True)
class ParsedLayer:
    layer: str
    label: str
    groups: tuple[tuple[str, str], ...] = ()
    sources: tuple[Source, ...] = ()
    families: tuple[Family, ...] = ()
    overrides: tuple[FamilyOverride, ...] = ()


@dataclass(frozen=True, slots=True)
class Catalog:
    units: str
    temperature: str
    model_id: str
    groups: tuple[tuple[str, str], ...]
    families: tuple[Family, ...]
    sources: tuple[Source, ...]
    fingerprint: str = ""

    def family(self, family_id: str) -> Family | None:
        return next((f for f in self.families if f.family_id == family_id), None)

    def source(self, source_id: str) -> Source | None:
        return next((s for s in self.sources if s.source_id == source_id), None)

    def group_label(self, group: str) -> str:
        return dict(self.groups).get(group, group)


@dataclass(frozen=True, slots=True)
class AliasEntry:
    """기억한 이름(별칭 파일 한 줄): 정규화 이름 → family."""
    name: str
    family: str
    added_utc: str = ""
    by: str = "user"


# ---- 프로젝트·계획에 실리는 형(OMIT_DEFAULT: 기본값이면 JSON에서 빠진다)

@dataclass(frozen=True, slots=True)
class MaterialFamily:
    """프로젝트 재료 키 → family(사람이 GUI에서 확정한 분류). `by` = user(기본, JSON에서 빠짐) | agent."""
    material: str
    family_id: str
    by: str = field(default="user", metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class BoundOrigin:
    """탐색 범위 출처 표시(카탈로그·이력 기반 제안을 적용한 키). `KeyBounds.source`는 그대로 manual."""
    key: str
    origin: str          # catalog | history


@dataclass(frozen=True, slots=True)
class BasisEntry:
    key: str
    family_id: str
    typical: float
    range: Pair
    limit: Pair
    ratio_to: str = ""
    limit_layer: str = "builtin"
    limit_src: tuple[str, ...] = ()
    limit_reason: str = ""
    limit_basis: tuple[str, str] = field(default=SOURCE_BASIS, metadata={OMIT_DEFAULT: True})   # (하한, 상한) 근거


@dataclass(frozen=True, slots=True)
class BasisRelation:
    material: str
    rule: str
    grade: str
    src: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class KnowledgeBasis:
    """판정 근거(계획에 얼리는 카탈로그 값): 분류된 재료의 파라미터 항목·관계식, 카탈로그 지문·온도, family 이름."""
    catalog_fingerprint: str
    temperature: str
    families: tuple[MaterialFamily, ...]
    entries: tuple[BasisEntry, ...]
    relations: tuple[BasisRelation, ...] = ()
    labels: tuple[tuple[str, str], ...] = ()       # family_id → label_ko(문구용)

    def family_of(self, material: str) -> str | None:
        return next((f.family_id for f in self.families if f.material == material), None)

    def entry(self, key: str) -> BasisEntry | None:
        return next((e for e in self.entries if e.key == key), None)

    def label(self, family_id: str) -> str:
        return dict(self.labels).get(family_id, family_id)

    def limit_for(self, key: str) -> Pair | None:
        """탐색 절대 한계 기본값(카탈로그 limit). 비 항목(`ratio_to`)·항목 없음 → None."""
        e = self.entry(key)
        return None if e is None or e.ratio_to else (float(e.limit[0]), float(e.limit[1]))


def rule_limit_text(basis: Sequence[str], side: str = "") -> str:
    """한계 근거 표시: 규칙(`limit_basis: rule`, 범위 ÷2·×2 등)으로 정한 한계면 "규칙 한계"(한쪽만이면 "하한 규칙 한계"·
    "상한 규칙 한계"), 출처 기반이면 "". `side`(lower|upper)를 주면 그 쪽만 본다."""
    lo, hi = (tuple(basis) + ("source", "source"))[:2]
    if side:
        return RULE_LIMIT_KO if (lo if side == "lower" else hi) == "rule" else ""
    if lo == "rule" and hi == "rule":
        return RULE_LIMIT_KO
    if lo == "rule" or hi == "rule":
        return f"{'하한' if lo == 'rule' else '상한'} {RULE_LIMIT_KO}"
    return ""


# ---------------------------------------------------------------- 이름 정규화(§6.2)

def normalize_name(text: str) -> tuple[str, ...]:
    """§6.2: NFKC → 소문자 → 영숫자(한글 포함)가 아닌 글자로 나눔 → 첫 조각이 층 접두(l1·ly2·layer3)면 버림 → 각
    조각을 글자 덩어리·숫자 덩어리로 나눔. 예: "L1_EMC_A1" → (emc, a, 1), "ＭＯＬＤ cap" → (mold, cap)."""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    pieces: list[str] = []
    cur: list[str] = []
    for ch in s:
        if ch.isalnum():
            cur.append(ch)
        elif cur:
            pieces.append("".join(cur))
            cur = []
    if cur:
        pieces.append("".join(cur))
    if pieces and _LAYER_PREFIX_RE.match(pieces[0]):
        pieces = pieces[1:]
    out: list[str] = []
    for p in pieces:
        run = p[0]
        for ch in p[1:]:
            if ch.isdigit() == run[-1].isdigit():
                run += ch
            else:
                out.append(run)
                run = ch
        out.append(run)
    return tuple(out)


def alias_form(text: str) -> str:
    """별칭 형식 = 정규화 토큰을 `_`로 이은 문자열(예: "SAC305" → "sac_305")."""
    return "_".join(normalize_name(text))


# ---------------------------------------------------------------- 관계식(§3.5-6, eval 없음)

_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_NAME = r"[a-z][a-z0-9_]*"
_TERM_RE = re.compile(rf"^(?:(?P<coef>{_NUM})\s*\*\s*)?(?P<name>{_NAME})(?:\s*/\s*(?P<den>{_NAME}))?$")
_CONST_RE = re.compile(rf"^{_NUM}$")
_REL_RE = re.compile(r"^\s*(?P<lhs>[^<>=]+?)\s*(?P<op><=|>=|<|>)\s*(?P<rhs>[^<>=]+?)\s*$")


def _term(text: str, names: Collection[str] | None) -> Term:
    t = text.strip()
    if _CONST_RE.match(t):
        v = float(t)
        if not _finite(v):
            raise ValueError(f"관계식 수가 유한하지 않다(절댓값 ≤ {NUM_ABS_MAX:g}): {_show(t)}")
        return Term(const=v)
    m = _TERM_RE.match(t)
    if m is None:
        raise ValueError(f"관계식 항 형식 오류(허용: [계수*]이름[/이름] 또는 수): {t!r}")
    coef = float(m.group("coef")) if m.group("coef") else 1.0
    if not _finite(coef):
        raise ValueError(f"관계식 계수가 유한하지 않다(절댓값 ≤ {NUM_ABS_MAX:g}): {_show(t)}")
    term = Term(coef=coef, name=m.group("name"), den=m.group("den") or "")
    if names is not None:
        unknown = [n for n in term.names() if n not in names]
        if unknown:
            raise ValueError(f"관계식에 모르는 파라미터 이름: {', '.join(unknown)}")
    return term


def parse_relation(text: str, names: Collection[str] | None = None, *, grade: str = "caution",
                   src: Sequence[str] = (), layer: str = "builtin") -> Relation:
    """`<항> <op> <항>`(op ∈ <=, >=, <, >), 항 = `[계수*]이름[/이름]` 또는 수. `**`·괄호·함수 호출은 거부."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("관계식이 비었다")
    if any(c in text for c in "()[]{}'\"\\,;:") or "**" in text or "__" in text:
        raise ValueError(f"관계식에 허용하지 않는 글자: {text!r}")
    if sum(text.count(c) for c in "<>") != 1 or text.count("=") > 1:
        raise ValueError(f"관계식 연산자는 하나(<=, >=, <, >)여야 한다: {text!r}")
    m = _REL_RE.match(text)
    if m is None:
        raise ValueError(f"관계식 형식 오류: {text!r}")
    lhs, rhs = _term(m.group("lhs"), names), _term(m.group("rhs"), names)
    if not lhs.names() and not rhs.names():
        raise ValueError(f"관계식에 파라미터 이름이 없다: {text!r}")
    return Relation(text.strip(), lhs, m.group("op"), rhs, grade, tuple(src), layer)


# ---------------------------------------------------------------- 층 해석(§3.2~§3.5)

class _Bad:
    def __init__(self, layer: str, label: str) -> None:
        self.layer, self.label = layer, label
        self.issues: list[LayerIssue] = []

    def __call__(self, msg: str) -> None:
        self.issues.append(LayerIssue(self.layer, self.label, msg))


def _num(v: Any) -> float | None:
    """수 칸 → float(수가 아니면 None). float로 못 바꾸는 큰 정수는 inf(유한 검사가 거른다)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        return float(v)
    except OverflowError:
        return math.inf


def _finite(x: float | None) -> bool:
    """§3.5-1 \"숫자는 모두 유한\": 유한하고 절댓값 ≤ NUM_ABS_MAX."""
    return x is not None and math.isfinite(x) and abs(x) <= NUM_ABS_MAX


def _show(v: Any, limit: int = 80) -> str:
    """이슈 문구용 값 표시(긴 값은 자름). 4300자리를 넘는 정수처럼 repr이 실패하는 값도 예외 없이 보인다."""
    try:
        text = repr(v)
    except ValueError:
        return f"<{type(v).__name__}: 너무 큰 값>"
    return text if len(text) <= limit else text[:limit] + "…"


def _pair(v: Any, what: str, bad: _Bad, *, strict: bool) -> Pair | None:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        bad(f"{what}: [하한, 상한] 두 수여야 한다")
        return None
    a, b = _num(v[0]), _num(v[1])
    if a is None or b is None:
        bad(f"{what}: 수가 아니다 {_show(list(v))}")
        return None
    if not (_finite(a) and _finite(b)):
        bad(f"{what}: 유한한 수(절댓값 ≤ {NUM_ABS_MAX:g})여야 한다 {_show(list(v))}")
        return None
    if (strict and not a < b) or (not strict and not a <= b):
        bad(f"{what}: 하한 {'<' if strict else '≤'} 상한이어야 한다 {_show(list(v))}")
        return None
    return a, b


def _basis(v: Any, what: str, bad: _Bad) -> tuple[str, str] | None:
    if isinstance(v, str):
        if v not in LIMIT_BASES:
            bad(f"{what}: limit_basis는 source|rule 또는 [하한 근거, 상한 근거]: {_show(v)}")
            return None
        return v, v
    if isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(x, str) and x in LIMIT_BASES for x in v):
        return str(v[0]), str(v[1])
    bad(f"{what}: limit_basis는 source|rule 또는 [하한 근거, 상한 근거]: {_show(v)}")
    return None


def _src(v: Any, what: str, bad: _Bad, *, required: bool) -> tuple[str, ...]:
    if v is None:
        if required:
            bad(f"{what}: src(출처 ID 목록, 1개 이상)가 필요하다")
        return ()
    if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) and _SOURCE_RE.match(x) for x in v):
        bad(f"{what}: src는 출처 ID(^[a-z0-9_]+$) 목록이어야 한다")
        return ()
    if required and not v:
        bad(f"{what}: src(출처 ID 목록, 1개 이상)가 필요하다")
    return tuple(str(x) for x in v)


def _text(v: Any, what: str, bad: _Bad, max_len: int = 4000) -> str:
    if v is None:
        return ""
    if not isinstance(v, str) or len(v) > max_len:
        bad(f"{what}: {max_len}자 이하 문자열이어야 한다")
        return ""
    return v


def _unknown_keys(d: Mapping, allowed: Collection[str], what: str, bad: _Bad) -> None:
    extra = sorted(str(k) for k in d if k not in allowed)
    if extra:
        bad(f"{what}: 모르는 칸 {', '.join(extra)}")


def _check_values(name: str, typical: float, rng: Pair, lim: Pair, ratio: bool, spec: ParameterSpec | None,
                  what: str, bad: _Bad) -> None:
    """§3.5-2·3: typical ∈ range ⊆ limit(양 끝 포함), 비가 아니면 range ⊆ 모델 범위, limit은 모델 범위와 겹침."""
    if not (rng[0] <= typical <= rng[1]):
        bad(f"{what}: typical {typical:g}이 range [{rng[0]:g}, {rng[1]:g}] 밖")
    if not (lim[0] <= rng[0] and rng[1] <= lim[1]):
        bad(f"{what}: range [{rng[0]:g}, {rng[1]:g}]가 limit [{lim[0]:g}, {lim[1]:g}] 안에 있지 않다")
    if ratio or spec is None:
        return
    if rng[0] < spec.floor or rng[1] > spec.upper:
        bad(f"{what}: range [{rng[0]:g}, {rng[1]:g}]가 모델 범위 [{spec.floor:g}, {spec.upper:g}] 밖")
    if not (lim[0] < spec.upper and lim[1] > spec.floor):
        bad(f"{what}: limit [{lim[0]:g}, {lim[1]:g}]가 모델 범위 [{spec.floor:g}, {spec.upper:g}]와 겹치지 않는다")


def _check_soft(params: Iterable[ParamEntry], specs: Mapping[str, ParameterSpec], what: str, bad: _Bad) -> None:
    """모델 범위 아래(연질 하한까지)를 쓰는 family는 재료 모델이 그 값을 받는 조건(ν ≥ SOFT_NU_MIN)을 카탈로그에도 둬야 한다."""
    params = tuple(params)
    nu = next((p for p in params if p.name == "nu"), None)
    if nu is not None and nu.limit[0] >= SOFT_NU_MIN:
        return
    for p in params:
        spec = specs.get(p.name)
        if spec is not None and not p.ratio_to and spec.floor <= p.range[0] < spec.lower:
            bad(f"{what}.{p.name}: range 하한 {p.range[0]:g}이 모델 범위 하한 {spec.lower:g} 아래 — 연질 재료(점접착제·테이프) "
                f"종류에서만 되고, 그 재료 종류는 nu limit 하한이 {SOFT_NU_MIN:g} 이상이어야 한다")


_PARAM_KEYS = ("typical", "range", "limit", "limit_basis", "src", "fix", "ratio_to", "note", "estimate")
# 덮어쓰기는 추정 표시를 직접 바꾸지 않는다: range나 limit을 주면 그 층 값이 되어 추정 표시가 풀린다(§3.10)
_OVERRIDE_KEYS = tuple(k for k in _PARAM_KEYS if k != "estimate") + ("reason",)
ESTIMATE_NOTE = "추정, 신뢰도 낮음"       # 추정 항목 메모의 머리(§3.10) — 에이전트 상세가 메모를 160자에서 자르므로 맨 앞


def _check_estimate(name: str, lim: Pair, basis: tuple[str, str], ratio: bool, spec: ParameterSpec | None,
                    note: str, what: str, bad: _Bad) -> None:
    """§3.10: 추정 항목은 추정을 물리 한계로 쓰지 않는다 — limit = 재료 모델 입력 범위, 근거 rule, 메모 머리 = 추정 표시."""
    if ratio or spec is None:
        bad(f"{what}: 추정 항목(estimate)은 비(ratio_to)가 아닌 모델 파라미터여야 한다")
        return
    if lim != (float(spec.floor), float(spec.upper)):
        bad(f"{what}: 추정 항목의 limit은 재료 모델 입력 범위 [{spec.floor:g}, {spec.upper:g}]여야 한다(추정값을 물리 한계로 "
            "쓰지 않음)")
    if basis != ("rule", "rule"):
        bad(f"{what}: 추정 항목의 limit_basis는 rule이어야 한다(한계 = 재료 모델 입력 범위 규칙)")
    if not note.startswith(ESTIMATE_NOTE):
        bad(f"{what}: 추정 항목의 메모는 '{ESTIMATE_NOTE}'로 시작해야 한다")


def _parse_param(name: str, d: Any, layer: str, specs: Mapping[str, ParameterSpec], what: str,
                 bad: _Bad) -> ParamEntry | None:
    if not isinstance(d, Mapping):
        bad(f"{what}: 객체여야 한다")
        return None
    _unknown_keys(d, _PARAM_KEYS, what, bad)
    before = len(bad.issues)
    if name not in specs:
        bad(f"{what}: 모델 {MODEL_ID}의 파라미터가 아니다")
    for k in ("typical", "range", "limit", "limit_basis"):
        if k not in d:
            bad(f"{what}: {k}가 필요하다")
    typical = _num(d.get("typical"))
    if "typical" in d and not _finite(typical):
        bad(f"{what}: typical은 유한한 수(절댓값 ≤ {NUM_ABS_MAX:g})여야 한다")
    rng = _pair(d["range"], f"{what}.range", bad, strict=False) if "range" in d else None
    lim = _pair(d["limit"], f"{what}.limit", bad, strict=True) if "limit" in d else None
    basis = _basis(d["limit_basis"], what, bad) if "limit_basis" in d else None
    src = _src(d.get("src"), what, bad, required=True)
    fix = d.get("fix", "never")
    if fix not in FIX_KINDS:
        bad(f"{what}: fix는 never|prefer|always: {_show(fix)}")
    ratio_to = d.get("ratio_to", "") or ""
    if ratio_to and (not isinstance(ratio_to, str) or ratio_to not in specs or ratio_to == name):
        bad(f"{what}: ratio_to는 같은 family의 다른 모델 파라미터여야 한다: {_show(ratio_to)}")
    note = _text(d.get("note"), f"{what}.note", bad)
    if basis is not None and "rule" in basis and not note.strip():
        bad(f"{what}: limit_basis rule에는 근거 규칙 설명(note)이 필요하다")
    estimate = d.get("estimate", False)
    if not isinstance(estimate, bool):
        bad(f"{what}: estimate는 true|false: {_show(estimate)}")
    if len(bad.issues) > before or typical is None or rng is None or lim is None or basis is None:
        return None
    _check_values(name, typical, rng, lim, bool(ratio_to), specs.get(name), what, bad)
    if estimate:
        _check_estimate(name, lim, basis, bool(ratio_to), specs.get(name), note, what, bad)
    if len(bad.issues) > before:
        return None
    return ParamEntry(name, typical, rng, lim, basis, src, str(fix), str(ratio_to), note, layer, layer, src, "",
                      bool(estimate))


def _parse_relation(d: Any, layer: str, specs: Mapping[str, ParameterSpec], what: str,
                    bad: _Bad) -> Relation | None:
    if not isinstance(d, Mapping):
        bad(f"{what}: 객체여야 한다")
        return None
    _unknown_keys(d, ("rule", "grade", "src"), what, bad)
    grade = d.get("grade")
    if grade not in RELATION_GRADES:
        bad(f"{what}: grade는 caution|unphysical: {_show(grade)}")
        return None
    src = _src(d.get("src"), what, bad, required=True)
    if not src:
        return None
    try:
        return parse_relation(str(d.get("rule", "")) if isinstance(d.get("rule"), str) else "", specs.keys(),
                              grade=str(grade), src=src, layer=layer)
    except ValueError as e:
        bad(f"{what}: {e}")
        return None


MAX_MODIFIER_RULES = 50
MAX_MODIFIER_TOKENS = 200


def _single_token(t: Any) -> bool:
    """수식·옆 낱말 토큰 형식: 비지 않은 정규화 토큰 하나(`_` 없음, 숫자만은 안 됨 — 숫자 토큰은 건너뛰고 옆을 본다)."""
    return isinstance(t, str) and bool(t) and alias_form(t) == t and "_" not in t and not t.isdigit()


def _parse_modifiers(v: Any, fid: str, aliases: Sequence[str] | None, layer: str, what: str,
                     bad: _Bad) -> tuple[ModifierRule, ...]:
    """수식 토큰 규칙 목록(§3.2 `modifiers`, 로컬 층 `overrides.<family>.modifiers_add`). `heads` = 그 family 별칭(정규화
    형식, `aliases`가 None이면 병합 때 본다), `tokens` = 비지 않은 정규화 토큰 하나(`_` 없음, 숫자만은 안 됨 — 숫자 토큰은
    건너뛰고 옆을 본다)이고 그 family 별칭·heads와 겹치지 않음, `reads_as` = 다른 family ID(있는지는 병합 때 본다).
    옆 낱말 규칙은 `tokens` 대신 `known`(같은 토큰 형식, 그 family 별칭이어도 됨 — `die`·`chip`)을 준다(`reads_as` 없음)."""
    if v is None:
        return ()
    if not isinstance(v, (list, tuple)) or len(v) > MAX_MODIFIER_RULES:
        bad(f"{what}: 규칙 목록({MAX_MODIFIER_RULES}개 이하)이어야 한다")
        return ()
    out: list[ModifierRule] = []
    for k, rd in enumerate(v):
        w = f"{what}[{k}]"
        if not isinstance(rd, Mapping):
            bad(f"{w}: 객체여야 한다")
            continue
        _unknown_keys(rd, ("heads", "tokens", "reads_as", "known"), w, bad)
        before = len(bad.issues)
        heads: list[str] = []
        raw_heads = rd.get("heads")
        if not isinstance(raw_heads, (list, tuple)) or not raw_heads:
            bad(f"{w}: heads(이 재료 종류 다른 이름 목록, 1개 이상)가 필요하다")
            raw_heads = ()
        for h in raw_heads:
            if not isinstance(h, str) or alias_form(h) != h or len(h) < MIN_ALIAS:
                bad(f"{w}: heads는 정규화 형식 다른 이름이어야 한다: {_show(h)}")
            elif aliases is not None and h not in aliases:
                bad(f"{w}: heads {_show(h)}가 {fid}의 다른 이름이 아니다")
            elif h not in heads:
                heads.append(h)
        tokens: list[str] = []
        known: list[str] = []
        raw_tokens = rd.get("tokens")
        raw_known = rd.get("known")
        if raw_known is not None:
            # 옆 낱말 규칙: tokens·reads_as 없이 known(위치·번호·순서 낱말)만
            if raw_tokens is not None or rd.get("reads_as"):
                bad(f"{w}: known(옆 낱말 규칙)은 tokens·reads_as와 함께 줄 수 없다")
            if not isinstance(raw_known, (list, tuple)) or not raw_known or len(raw_known) > MAX_MODIFIER_TOKENS:
                bad(f"{w}: known(옆 낱말 목록, 1~{MAX_MODIFIER_TOKENS}개)이 필요하다")
                raw_known = ()
            for t in raw_known:
                if not _single_token(t):
                    bad(f"{w}: known은 정규화 토큰 하나(비지 않은 글자 덩어리, _ 없음)여야 한다: {_show(t)}")
                elif t not in known:
                    known.append(t)
            raw_tokens = ()
        elif not isinstance(raw_tokens, (list, tuple)) or not raw_tokens or len(raw_tokens) > MAX_MODIFIER_TOKENS:
            bad(f"{w}: tokens(수식 토큰 목록, 1~{MAX_MODIFIER_TOKENS}개)가 필요하다")
            raw_tokens = ()
        for t in raw_tokens:
            if not _single_token(t):
                bad(f"{w}: tokens는 정규화 토큰 하나(비지 않은 글자 덩어리, _ 없음)여야 한다: {_show(t)}")
            elif t in heads or (aliases is not None and t in aliases):
                bad(f"{w}: tokens {_show(t)}가 {fid}의 다른 이름이다(수식 토큰은 다른 이름이 아닌 낱말)")
            elif t not in tokens:
                tokens.append(t)
        reads = rd.get("reads_as", "") or ""
        if reads and (not isinstance(reads, str) or not _FAMILY_RE.match(reads) or reads == fid):
            bad(f"{w}: reads_as는 다른 family ID여야 한다: {_show(reads)}")
        if len(bad.issues) > before:
            continue
        out.append(ModifierRule(tuple(heads), tuple(tokens), str(reads), layer, tuple(known)))
    return tuple(out)


def _parse_family(fid: str, d: Any, layer: str, specs: Mapping[str, ParameterSpec], test_ids: Collection[str],
                  bad: _Bad) -> Family | None:
    what = f"families.{fid}"
    before = len(bad.issues)
    if not isinstance(fid, str) or not _FAMILY_RE.match(fid):
        bad(f"{what}: family ID 형식 ^[a-z_]+\\.[a-z0-9_]+$ 위반")
        return None
    group, _, rest = fid.partition(".")
    if group not in GROUPS:
        bad(f"{what}: 모르는 group {group!r}(허용: {', '.join(GROUPS)})")
    if layer in LOCAL_PREFIX and not rest.startswith(LOCAL_PREFIX[layer]):
        bad(f"{what}: {LAYER_KO[layer]}의 새 family 이름은 {group}.{LOCAL_PREFIX[layer]}… 이어야 한다"
            " (아래 층 family 값을 바꾸려면 덮어쓰기는 overrides로)")
    if not isinstance(d, Mapping):
        bad(f"{what}: 객체여야 한다")
        return None
    _unknown_keys(d, ("label_ko", "aliases", "not_aliases", "modifiers", "signature", "models", "params", "relations",
                      "identifiable_by"), what, bad)
    label = d.get("label_ko")
    if not isinstance(label, str) or not label.strip() or len(label) > MAX_LABEL:
        bad(f"{what}: label_ko(1~{MAX_LABEL}자)가 필요하다")
        label = ""
    aliases: list[str] = []
    for a in d.get("aliases") or ():
        if not isinstance(a, str) or alias_form(a) != a or len(a) < MIN_ALIAS:
            bad(f"{what}: 다른 이름은 정규화 형식(토큰을 _로 이음, {MIN_ALIAS}자 이상)이어야 한다: {_show(a)}")
        elif a not in aliases:
            aliases.append(a)
    not_aliases: list[str] = []
    for a in d.get("not_aliases") or ():
        if not isinstance(a, str) or alias_form(a) != a or len(a) < MIN_ALIAS:
            bad(f"{what}: not_aliases는 정규화 형식(토큰을 _로 이음, {MIN_ALIAS}자 이상)이어야 한다: {_show(a)}")
        elif a in aliases:
            bad(f"{what}: {_show(a)}가 aliases와 not_aliases에 함께 있다")
        elif own := _blocked_alias(a, aliases):
            bad(f"{what}: not_aliases {_show(a)}가 이 family의 다른 이름 {_show(own)}를 통째로 막는다(not_aliases는 접미·"
                "붙여 쓴 변형도 막는다)")
        elif a not in not_aliases:
            not_aliases.append(a)
    modifiers = _parse_modifiers(d.get("modifiers"), fid, aliases, layer, f"{what}.modifiers", bad)
    params: list[ParamEntry] = []
    raw_params = d.get("params") or {}
    if not isinstance(raw_params, Mapping):
        bad(f"{what}.params: 객체여야 한다")
        raw_params = {}
    for name, pd in raw_params.items():
        pe = _parse_param(str(name), pd, layer, specs, f"{what}.params.{name}", bad)
        if pe is not None:
            params.append(pe)
    _check_soft(params, specs, f"{what}.params", bad)
    pnames = {p.name for p in params} | {str(n) for n in raw_params}
    for p in params:
        if p.ratio_to and p.ratio_to not in pnames:
            bad(f"{what}.params.{p.name}: ratio_to 대상 {p.ratio_to}가 이 family에 없다")
    sig = d.get("signature") or {}
    sig_params: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    if not isinstance(sig, Mapping):
        bad(f"{what}.signature: 객체여야 한다")
    else:
        _unknown_keys(sig, ("params", "stack_role"), f"{what}.signature", bad)
        sig_params = tuple(str(x) for x in sig.get("params") or ())
        roles = tuple(str(x) for x in sig.get("stack_role") or ())
        for p in sig_params:
            if p not in pnames:
                bad(f"{what}.signature.params: {p}는 이 family params에 없다")
        for r in roles:
            if r not in STACK_ROLES:
                bad(f"{what}.signature.stack_role: 모르는 위치 {r!r}(허용: {', '.join(STACK_ROLES)})")
    models: list[ModelHint] = []
    for i, md in enumerate(d.get("models") or ()):
        w = f"{what}.models[{i}]"
        if not isinstance(md, Mapping):
            bad(f"{w}: 객체여야 한다")
            continue
        _unknown_keys(md, ("mode", "hardening", "tests", "note"), w, bad)
        mode, hard = md.get("mode"), md.get("hardening", "none")
        tests = tuple(str(t) for t in md.get("tests") or ())
        if mode not in MODEL_MODES:
            bad(f"{w}: mode는 {', '.join(MODEL_MODES)} 중 하나: {_show(mode)}")
        if hard not in HARDENINGS:
            bad(f"{w}: hardening은 {', '.join(HARDENINGS)} 중 하나: {_show(hard)}")
        for t in tests:
            if t not in test_ids:
                bad(f"{w}: 모르는 시험 {t!r}")
        models.append(ModelHint(str(mode), str(hard), tests, _text(md.get("note"), f"{w}.note", bad)))
    relations: list[Relation] = []
    for i, rd in enumerate(d.get("relations") or ()):
        r = _parse_relation(rd, layer, specs, f"{what}.relations[{i}]", bad)
        if r is not None:
            relations.append(r)
    ident: list[tuple[str, tuple[str, ...]]] = []
    raw_ident = d.get("identifiable_by") or {}
    if not isinstance(raw_ident, Mapping):
        bad(f"{what}.identifiable_by: 객체여야 한다")
        raw_ident = {}
    for p, tests in raw_ident.items():
        if str(p) not in specs:
            bad(f"{what}.identifiable_by: 모델 파라미터가 아니다: {p}")
        tt = tuple(str(t) for t in tests or ())
        for t in tt:
            if t not in test_ids:
                bad(f"{what}.identifiable_by.{p}: 모르는 시험 {t!r}")
        ident.append((str(p), tt))
    if len(bad.issues) > before:
        return None
    return Family(fid, group, label, tuple(aliases), sig_params, roles, tuple(models),
                  tuple(sorted(params, key=lambda p: p.name)), tuple(relations), tuple(sorted(ident)), layer,
                  tuple(not_aliases), modifiers)


def _parse_source(sid: Any, d: Any, layer: str, bad: _Bad) -> Source | None:
    what = f"sources.{sid}"
    if not isinstance(sid, str) or not _SOURCE_RE.match(sid):
        bad(f"{what}: 출처 ID 형식 ^[a-z0-9_]+$ 위반")
        return None
    if not isinstance(d, Mapping):
        bad(f"{what}: 객체여야 한다")
        return None
    _unknown_keys(d, ("kind", "title", "year", "doi", "url", "quote", "note"), what, bad)
    kinds = BUILTIN_SOURCE_KINDS if layer == "builtin" else LOCAL_SOURCE_KINDS
    kind = d.get("kind")
    if kind not in kinds:
        bad(f"{what}: kind는 {', '.join(kinds)} 중 하나: {_show(kind)}")
        return None
    year = d.get("year")
    if year is not None and (isinstance(year, bool) or not isinstance(year, int)
                             or not YEAR_RANGE[0] <= year <= YEAR_RANGE[1]):
        # 범위 밖 정수(예: 4300자리 넘는 0x… 값)를 남기면 지문(정규 JSON)이 층 검사 밖에서 실패한다
        bad(f"{what}: year는 {YEAR_RANGE[0]}~{YEAR_RANGE[1]} 정수(선택 칸): {_show(year, 40)}")
        year = None
    title = _text(d.get("title"), f"{what}.title", bad, 500)
    note = _text(d.get("note"), f"{what}.note", bad)
    if not title.strip() and not note.strip():
        bad(f"{what}: title 또는 note(서지)가 필요하다")
    return Source(sid, str(kind), title, year, _text(d.get("doi"), f"{what}.doi", bad, 200),
                  _text(d.get("url"), f"{what}.url", bad, 1000), _text(d.get("quote"), f"{what}.quote", bad), note,
                  layer)


def _parse_override(fid: Any, d: Any, layer: str, specs: Mapping[str, ParameterSpec],
                    bad: _Bad) -> FamilyOverride | None:
    what = f"overrides.{fid}"
    before = len(bad.issues)
    if not isinstance(fid, str) or not _FAMILY_RE.match(fid) or not isinstance(d, Mapping):
        bad(f"{what}: family ID와 객체가 필요하다")
        return None
    _unknown_keys(d, ("params", "relations_add", "modifiers_add"), what, bad)
    out: list[ParamOverride] = []
    raw = d.get("params") or {}
    if not isinstance(raw, Mapping):
        bad(f"{what}.params: 객체여야 한다")
        raw = {}
    for name, pd in raw.items():
        w = f"{what}.params.{name}"
        if str(name) not in specs:
            bad(f"{w}: 모델 {MODEL_ID}의 파라미터가 아니다")
            continue
        if not isinstance(pd, Mapping) or not pd:
            bad(f"{w}: 바꿀 칸을 담은 객체여야 한다")
            continue
        _unknown_keys(pd, _OVERRIDE_KEYS, w, bad)
        typical = _num(pd.get("typical")) if "typical" in pd else None
        if "typical" in pd and not _finite(typical):
            bad(f"{w}: typical은 유한한 수(절댓값 ≤ {NUM_ABS_MAX:g})여야 한다")
        rng = _pair(pd["range"], f"{w}.range", bad, strict=False) if "range" in pd else None
        lim = _pair(pd["limit"], f"{w}.limit", bad, strict=True) if "limit" in pd else None
        basis = _basis(pd["limit_basis"], w, bad) if "limit_basis" in pd else None
        src = _src(pd.get("src"), w, bad, required=False)
        reason = pd.get("reason", "")
        # 판정을 바꿀 수 있는 칸(limit·range·ratio_to)은 이유와 출처가 함께 있어야 한다(결정 0a-2, §3.4).
        # limit_basis는 한계 근거 표시라 limit과 함께만 바꾼다. typical은 출처만.
        graded = [k for k in ("limit", "range", "ratio_to") if k in pd]
        if graded and not (isinstance(reason, str) and 1 <= len(reason.strip()) and len(reason) <= MAX_REASON):
            bad(f"{w}: {'·'.join(graded)}을(를) 바꾸려면 reason(1~{MAX_REASON}자)이 필요하다")
        changed = [k for k in ("typical", "limit", "range", "ratio_to") if k in pd]
        if changed and not src:
            bad(f"{w}: {'·'.join(changed)}을(를) 바꾸려면 src(출처)가 필요하다")
        if "limit_basis" in pd and "limit" not in pd:
            bad(f"{w}: limit_basis는 limit과 함께만 바꾼다")
        fix = pd.get("fix")
        if fix is not None and fix not in FIX_KINDS:
            bad(f"{w}: fix는 never|prefer|always: {_show(fix)}")
        note = _text(pd.get("note"), f"{w}.note", bad) if "note" in pd else None
        ratio = pd.get("ratio_to")
        if ratio is not None and (not isinstance(ratio, str) or (ratio and ratio not in specs)):
            bad(f"{w}: ratio_to는 모델 파라미터 이름: {_show(ratio)}")
        out.append(ParamOverride(str(name), typical, rng, lim, basis, src,
                                 reason if isinstance(reason, str) else "", fix, ratio, note))
    rels: list[Relation] = []
    for i, rd in enumerate(d.get("relations_add") or ()):
        r = _parse_relation(rd, layer, specs, f"{what}.relations_add[{i}]", bad)
        if r is not None:
            rels.append(r)
    mods = _parse_modifiers(d.get("modifiers_add"), fid, None, layer, f"{what}.modifiers_add", bad)
    if len(bad.issues) > before:
        return None
    return FamilyOverride(fid, tuple(out), tuple(rels), mods)


def parse_layer(data: Mapping, layer: str, specs: Mapping[str, ParameterSpec], test_ids: Collection[str],
                *, label: str = "") -> tuple[ParsedLayer | None, list[LayerIssue]]:
    """한 층(dict)을 해석·검사한다(§3.5 층 안 규칙). 오류가 하나라도 있으면 (None, 이슈) — 그 층 전체를 쓰지 않는다.
    builtin은 `sources`를 같은 dict에 담아 넘긴다(infrastructure가 sources.yaml을 합친다)."""
    bad = _Bad(layer, label or LAYER_KO.get(layer, layer))
    if layer not in LAYERS:
        bad(f"모르는 층 {layer!r}")
        return None, bad.issues
    if not isinstance(data, Mapping):
        bad("최상위가 객체가 아니다")
        return None, bad.issues
    allowed = ("schema", "units", "temperature", "model", "groups", "sources", "families") if layer == "builtin" \
        else ("schema", "units", "temperature", "model", "sources", "families", "overrides")
    _unknown_keys(data, allowed, "최상위", bad)
    if data.get("schema") != SCHEMA:
        bad(f"schema {_show(data.get('schema'))} — 지원: {SCHEMA}")
    if data.get("units") != UNITS:
        bad(f"units {_show(data.get('units'))} — 이 프로그램은 {UNITS}(응력 MPa, 밀도 t/mm³)만 받는다")
    if layer == "builtin" or "temperature" in data:
        if data.get("temperature") != TEMPERATURE:
            bad(f"temperature {_show(data.get('temperature'))} — 지금은 상온(room)만 받는다")
    if layer == "builtin" or "model" in data:
        if data.get("model") != MODEL_ID:
            bad(f"model {_show(data.get('model'))} — 지원: {MODEL_ID}")
    if bad.issues:
        return None, bad.issues
    groups: list[tuple[str, str]] = []
    if layer == "builtin":
        g = data.get("groups")
        if not isinstance(g, Mapping) or set(g) != set(GROUPS):
            bad(f"groups는 {', '.join(GROUPS)} 다섯 개여야 한다")
        else:
            for gid in GROUPS:
                gl = g[gid].get("label_ko") if isinstance(g[gid], Mapping) else None
                if not isinstance(gl, str) or not gl.strip():
                    bad(f"groups.{gid}: label_ko가 필요하다")
                groups.append((gid, str(gl or gid)))
    sources: list[Source] = []
    raw_sources = data.get("sources") or {}
    if not isinstance(raw_sources, Mapping):
        bad("sources: 객체여야 한다")
        raw_sources = {}
    for sid, sd in raw_sources.items():
        s = _parse_source(sid, sd, layer, bad)
        if s is not None:
            sources.append(s)
    families: list[Family] = []
    raw_fam = data.get("families") or {}
    if not isinstance(raw_fam, Mapping):
        bad("families: 객체여야 한다")
        raw_fam = {}
    for fid, fd in raw_fam.items():
        f = _parse_family(str(fid), fd, layer, specs, test_ids, bad)
        if f is not None:
            families.append(f)
    seen: dict[str, str] = {}
    for f in families:                      # §3.5-5: 한 층 안 별칭은 family 사이에서 겹치지 않는다
        for a in f.aliases:
            if a in seen and seen[a] != f.family_id:
                bad(f"다른 이름 {a!r}가 {seen[a]}와 {f.family_id}에 겹친다")
            seen.setdefault(a, f.family_id)
    overrides: list[FamilyOverride] = []
    raw_ov = data.get("overrides") or {}
    if not isinstance(raw_ov, Mapping):
        bad("overrides: 객체여야 한다")
        raw_ov = {}
    for fid, od in raw_ov.items():
        o = _parse_override(fid, od, layer, specs, bad)
        if o is not None:
            overrides.append(o)
    if bad.issues:
        return None, bad.issues
    return ParsedLayer(layer, bad.label, tuple(groups), tuple(sorted(sources, key=lambda s: s.source_id)),
                       tuple(sorted(families, key=lambda f: f.family_id)),
                       tuple(sorted(overrides, key=lambda o: o.family_id))), []


def validate_layer(data: Mapping, layer: str, specs: Mapping[str, ParameterSpec], test_ids: Collection[str],
                   *, label: str = "") -> list[LayerIssue]:
    """층 하나의 형식·검사 이슈(빈 목록 = 정상). 출처 참조·덮어쓰기 대상은 `merge`가 본다."""
    return parse_layer(data, layer, specs, test_ids, label=label)[1]


# ---------------------------------------------------------------- 병합·지문(§3.6)

def _apply_override(fam: Family, ov: FamilyOverride, layer: str, specs: Mapping[str, ParameterSpec],
                    bad: _Bad) -> Family:
    params = {p.name: p for p in fam.params}
    for po in ov.params:
        w = f"overrides.{ov.family_id}.params.{po.name}"
        cur = params.get(po.name)
        if cur is None:                     # 아래 층에 없는 파라미터: §3.2 전체 칸이 필요
            if po.typical is None or po.range is None or po.limit is None or po.limit_basis is None or not po.src:
                bad(f"{w}: 아래 층에 없는 파라미터를 더하려면 typical·range·limit·limit_basis·src가 모두 필요하다")
                continue
            note = po.note or ""
            if "rule" in po.limit_basis and not note.strip():
                bad(f"{w}: limit_basis rule에는 근거 규칙 설명(note)이 필요하다")
                continue
            ratio = po.ratio_to or ""
            if ratio and ratio not in params and ratio != po.name and not any(p.name == ratio for p in ov.params):
                bad(f"{w}: ratio_to 대상 {ratio}가 이 family에 없다")
                continue
            params[po.name] = ParamEntry(po.name, po.typical, po.range, po.limit, po.limit_basis, po.src,
                                         po.fix or "never", ratio, note, layer, layer, po.src, po.reason)
            continue
        if po.ratio_to is not None and po.ratio_to != cur.ratio_to and (
                po.typical is None or po.range is None or po.limit is None):
            # 비 대상이 바뀌면 값의 뜻(단위)이 바뀐다: 아래 층 typical·range·limit을 그대로 쓸 수 없다
            bad(f"{w}: ratio_to를 바꾸려면 typical·range·limit도 함께 줘야 한다(값의 뜻이 바뀜)")
            continue
        new = cur
        if po.typical is not None or po.range is not None:
            new = replace(new, typical=po.typical if po.typical is not None else new.typical,
                          range=po.range if po.range is not None else new.range, src=po.src, layer=layer)
        if po.range is not None or po.limit is not None:
            new = replace(new, estimate=False)      # 그 층이 범위·한계를 정했다: 아래 층의 추정 표시를 잇지 않는다(§3.10)
        if po.limit is not None:
            # 로컬 층 한계는 그 층의 출처·이유로 보고한다(근거를 따로 안 주면 출처 기반 — 아래 층의 "규칙"을 잇지 않음)
            new = replace(new, limit=po.limit, limit_layer=layer, limit_src=po.src, limit_reason=po.reason.strip(),
                          limit_basis=po.limit_basis or ("source", "source"))
        if po.fix is not None:
            new = replace(new, fix=po.fix)
        if po.note is not None:
            new = replace(new, note=po.note)
        if po.ratio_to is not None:
            new = replace(new, ratio_to=po.ratio_to)
        if "rule" in new.limit_basis and not new.note.strip():
            bad(f"{w}: limit_basis rule에는 근거 규칙 설명(note)이 필요하다")
        params[po.name] = new
    for k, mr in enumerate(ov.modifiers_add):          # 수식 토큰 규칙 늘리기(§3.4): heads는 그 family 별칭, 토큰은 별칭 아님
        w = f"overrides.{ov.family_id}.modifiers_add[{k}]"
        for h in mr.heads:
            if h not in fam.aliases:
                bad(f"{w}: heads {_show(h)}가 {ov.family_id}의 다른 이름이 아니다")
        for t in mr.tokens:
            if t in fam.aliases:
                bad(f"{w}: tokens {_show(t)}가 {ov.family_id}의 다른 이름이다(수식 토큰은 다른 이름이 아닌 낱말)")
    return replace(fam, params=tuple(sorted(params.values(), key=lambda p: p.name)),
                   relations=fam.relations + ov.relations_add, modifiers=fam.modifiers + ov.modifiers_add)


def validate_merged(catalog: Catalog, specs: Mapping[str, ParameterSpec]) -> list[LayerIssue]:
    """병합 카탈로그 전체 검사(§3.5 1~4): 값 관계·모델 범위·출처 해석·ratio_to 대상. 이슈의 layer = 값이 온 층."""
    out: list[LayerIssue] = []
    known = {s.source_id for s in catalog.sources}
    for f in catalog.families:
        names = {p.name for p in f.params}
        for p in f.params:
            bad = _Bad(p.layer, LAYER_KO.get(p.layer, p.layer))
            what = f"{f.family_id}.{p.name}"
            _check_values(p.name, p.typical, p.range, p.limit, bool(p.ratio_to), specs.get(p.name), what, bad)
            if p.ratio_to and p.ratio_to not in names:
                bad(f"{what}: ratio_to 대상 {p.ratio_to}가 이 family에 없다")
            for s in (*p.src, *p.limit_src):
                if s not in known:
                    bad(f"{what}: 출처 {s!r}를 찾지 못했다")
            if not p.src:
                bad(f"{what}: src가 없다")
            out.extend(bad.issues)
        bad = _Bad(f.layer, LAYER_KO.get(f.layer, f.layer))
        _check_soft(f.params, specs, f.family_id, bad)
        out.extend(bad.issues)
        for mr in f.modifiers:
            if mr.reads_as and catalog.family(mr.reads_as) is None:
                bad = _Bad(mr.layer, LAYER_KO.get(mr.layer, mr.layer))
                bad(f"{f.family_id} 수식 토큰 규칙: reads_as {mr.reads_as!r} family를 찾지 못했다")
                out.extend(bad.issues)
        for r in f.relations:
            bad = _Bad(r.layer, LAYER_KO.get(r.layer, r.layer))
            for s in r.src:
                if s not in known:
                    bad(f"{f.family_id} 관계식 {r.rule!r}: 출처 {s!r}를 찾지 못했다")
            if not r.src:
                bad(f"{f.family_id} 관계식 {r.rule!r}: src가 없다")
            out.extend(bad.issues)
    return out


def fingerprint_of(units: str, temperature: str, model_id: str, groups: Sequence[tuple[str, str]],
                   families: Sequence[Family], sources: Sequence[Source]) -> str:
    """카탈로그 지문 = 병합 내용의 정규 JSON 해시(층 파일 경로는 들지 않는다, 정렬해서 키 순서와 무관)."""
    return content_hash({"units": units, "temperature": temperature, "model": model_id,
                         "groups": sorted(groups), "families": sorted(families, key=lambda f: f.family_id),
                         "sources": sorted(sources, key=lambda s: s.source_id)})


def _merge_layer(pl: ParsedLayer, fam: dict[str, Family], src: dict[str, Source],
                 groups: tuple[tuple[str, str], ...], specs: Mapping[str, ParameterSpec], bad: _Bad) -> None:
    """층 하나를 아래 층 병합 결과(`fam`·`src` 사본)에 적용하고 병합 검사 이슈를 `bad`에 남긴다."""
    for s in pl.sources:
        if s.source_id in src:
            bad(f"출처 ID {s.source_id}가 아래 층에 이미 있다(다른 ID를 쓰세요)")
        src[s.source_id] = s
    for f in pl.families:
        if f.family_id in fam:
            bad(f"family {f.family_id}가 아래 층에 이미 있다 — 덮어쓰기는 overrides로")
            continue
        fam[f.family_id] = f
    for ov in pl.overrides:
        target = fam.get(ov.family_id)
        if target is None or target.layer == pl.layer:
            bad(f"overrides.{ov.family_id}: 아래 층에 없는 family")
            continue
        fam[ov.family_id] = _apply_override(target, ov, pl.layer, specs, bad)
    trial = Catalog(UNITS, TEMPERATURE, MODEL_ID, pl.groups or groups, tuple(fam.values()), tuple(src.values()))
    for i in validate_merged(trial, specs):    # 아래 층까지는 이미 통과 → 새 이슈는 이 층 탓
        bad(i.message)


def merge(layers: Sequence[ParsedLayer | None],
          specs: Mapping[str, ParameterSpec] | None = None) -> tuple[Catalog, list[LayerIssue]]:
    """builtin → team(나열 순) → user 순서로 병합. 로컬 층은 미리 적용해 보고 오류가 있으면 그 층 전체를 버린다(이슈).
    family는 단위로 더하고, 아래 층 family 값은 `overrides`로만 칸 단위로 바꾼다. 출처는 그 층과 아래 층에서 찾는다."""
    specs = specs or {}
    issues: list[LayerIssue] = []
    groups: tuple[tuple[str, str], ...] = tuple((g, g) for g in GROUPS)
    families: dict[str, Family] = {}
    sources: dict[str, Source] = {}
    fp = fingerprint_of(UNITS, TEMPERATURE, MODEL_ID, groups, (), ())
    for pl in layers:
        if pl is None:
            continue
        bad = _Bad(pl.layer, pl.label)
        fam = dict(families)
        src = dict(sources)
        new_groups = pl.groups or groups
        new_fp = fp
        try:
            _merge_layer(pl, fam, src, groups, specs, bad)
            if not bad.issues:
                # 지문도 층 적용 안에서 계산한다: 지문을 못 내는 값(정규 JSON 실패)이 남은 층 때문에 카탈로그 전체가
                # 실패하지 않게, 그런 층은 여기서 이슈가 되고 버려진다. 마지막에 받아들인 층의 지문이 카탈로그 지문.
                new_fp = fingerprint_of(UNITS, TEMPERATURE, MODEL_ID, new_groups, tuple(fam.values()),
                                        tuple(src.values()))
        except Exception as e:  # noqa: BLE001 - 로컬 층 하나의 예상 못 한 오류는 그 층만 버린다(§3.1)
            if pl.layer == "builtin":
                raise
            bad(f"병합 중 오류 {type(e).__name__}: {e}")
        if bad.issues:
            issues.extend(bad.issues)
            continue
        families, sources, groups, fp = fam, src, new_groups, new_fp
    fams = tuple(sorted(families.values(), key=lambda f: f.family_id))
    srcs = tuple(sorted(sources.values(), key=lambda s: s.source_id))
    return Catalog(UNITS, TEMPERATURE, MODEL_ID, groups, fams, srcs, fp), issues


# ---------------------------------------------------------------- 별칭

def alias_index(catalog: Catalog) -> dict[str, str]:
    """별칭 → family(층 사이 겹침은 위 층이 이긴다)."""
    rank = {lay: i for i, lay in enumerate(LAYERS)}
    out: dict[str, str] = {}
    for f in sorted(catalog.families, key=lambda f: (rank.get(f.layer, 0), f.family_id)):
        for a in f.aliases:
            out[a] = f.family_id
    return out


NOT_ALIAS_PREFIX_MIN = 4          # 붙여 쓴 길이가 이 이상인 not_aliases는 접미 변형(복수형·붙여 쓴 낱말)도 막는다


def excluded_spans(tokens: Sequence[str], not_aliases: Iterable[str]) -> tuple[tuple[int, int], ...]:
    """이름 토큰 안에서 `not_aliases`(정규화 형식)가 덮는 [시작, 끝) 구간(단계 22 K2). 토큰 경계에서 시작해 토큰을 `_`
    없이 이어 붙인 글자가 not_alias(`_`를 뺀 글자)로 시작하면 그 글자가 걸친 토큰까지 — 붙여 쓰기·나눠 쓰기·접미 변형도
    막는다(`silicone` → `silicones`·`SiliconeGel`·`silicone_rubber`, `sio_2` → `si_o_2`·`SiO2`). 붙여 쓴 길이가
    `NOT_ALIAS_PREFIX_MIN` 미만이면 접미 없이 토큰 끝에서 끝날 때만(`si_c` → `SiC`·`si-c`, `sic_x`는 아님).
    not_alias가 이름의 마지막 토큰 중간에서 끝나면(접미 변형) 그 토큰은 이름의 첫 토큰이거나 not_alias 자기 토큰 경계에서
    시작해야 한다(`silicon_rubbers` ⊇ `silicon_rubber`) — 아니면 not_alias 낱말 하나가 이름의 다른 낱말 첫 글자까지 걸친
    우연이라 막지 않는다(`silicon_emc`·`silicon_encapsulant`의 `silicon`+`e` ≠ `silicone`, K2 최종 검증 잔여)."""
    out: list[tuple[int, int]] = []
    for a in not_aliases:
        c = a.replace("_", "")
        if not c:
            continue
        cuts: set[int] = set()            # not_alias 자기 토큰 경계(붙여 쓴 글자 위치)
        n = 0
        for part in a.split("_")[:-1]:
            n += len(part)
            cuts.add(n)
        for i in range(len(tokens)):
            acc = ""
            for j in range(i, len(tokens)):
                start = len(acc)
                acc += tokens[j]
                if len(acc) >= len(c):
                    partial = len(acc) > len(c)
                    if acc.startswith(c) and (len(c) >= NOT_ALIAS_PREFIX_MIN or not partial) \
                            and (not partial or j == i or start in cuts):
                        out.append((i, j + 1))
                    break
                if not c.startswith(acc):
                    break
    return tuple(out)


def _blocked_alias(not_alias: str, aliases: Iterable[str]) -> str:
    """not_alias 하나가 통째로 막는(그 별칭 이름 전체가 막힌 구간 안인) 별칭, 없으면 ""."""
    for x in aliases:
        toks = x.split("_")
        if (0, len(toks)) in excluded_spans(toks, (not_alias,)):
            return x
    return ""


def exact_alias(catalog: Catalog, aliases: Mapping[str, str], names: Iterable[str]) -> str | None:
    """표의 분류 칸 "제안: … — 확인 필요"에 보일 family(표시용, 확정 아님). 재료 제안 창과 같은 이름 매칭
    (`matching.classify`, 단계 22 K2 §6.3~§6.5)을 이름만으로(값·위치 없이) 돌려 확신도 high·medium의 1위, 아니면(low)
    None. `aliases` = 기억한 이름(사용자·팀 별칭, 이름 전체 → family). 값·위치까지 창과 같게 보려면
    `MaterialAdvisor.suggestions`를 쓴다(PKG 재료 표가 쓰는 쪽)."""
    from .matching import classify          # matching이 이 모듈을 쓴다(순환 import 피함)

    cls = classify(list(names), {}, None, catalog, aliases)
    return cls.family_id if cls.confidence in ("high", "medium") and cls.family_id else None


# ---------------------------------------------------------------- 표시

# 기본 참고값표(resources/knowledge/catalog.yaml) note의 옛 표현 → 화면·MCP 표시. note는 참고값표 지문(→ 계획 해시·판정
# 기록)에 들어가므로 파일은 그대로 두고 보일 때만 바꾼다. 문장 조각으로 맞춰 팀·사용자 글의 다른 표현은 건드리지 않는다.
_PLAIN_NOTE = (("이 계열 밖", "이 재료 종류 밖"), ("로는 비물리 —", "로는 물리적으로 불가능한 값 —"),
               ("사용자 카탈로그에서", "내 참고값표에서"), ("몰드 수지 계열을", "몰드 수지 종류를"),
               ("굽힘 강성 몫은", "굽힘 강성 기여도는"))


def plain_note(text: str) -> str:
    """참고값표 note의 표시 글(저장 값은 그대로)."""
    for old, new in _PLAIN_NOTE:
        text = text.replace(old, new)
    return text


# ---------------------------------------------------------------- 계획 근거

def basis_from(catalog: Catalog, families: Iterable[MaterialFamily],
               specs: Mapping[str, ParameterSpec] | None = None) -> KnowledgeBasis | None:
    """분류된 재료(카탈로그에 있는 family만)의 파라미터 항목·관계식을 얼린다. 분류가 하나도 없으면 None."""
    fams = sorted({f.material: f for f in families if catalog.family(f.family_id) is not None}.values(),
                  key=lambda f: f.material)
    if not fams:
        return None
    entries: list[BasisEntry] = []
    rels: list[BasisRelation] = []
    labels: dict[str, str] = {}
    for mf in fams:
        fam = catalog.family(mf.family_id)
        assert fam is not None
        labels[fam.family_id] = fam.label_ko
        for p in fam.params:
            if (specs is not None and p.name not in specs) or p.estimate:
                continue                    # 추정 항목은 판정 근거가 아니다(§3.10 — 그 키는 항목이 없는 키처럼 판정 안 함)
            entries.append(BasisEntry(f"{mf.material}.{p.name}", fam.family_id, p.typical, p.range, p.limit,
                                      p.ratio_to, p.limit_layer, p.limit_src or p.src, p.limit_reason,
                                      (str(p.limit_basis[0]), str(p.limit_basis[1]))))
        rels.extend(BasisRelation(mf.material, r.rule, r.grade, r.src) for r in fam.relations)
    return KnowledgeBasis(catalog.fingerprint, catalog.temperature, tuple(fams),
                          tuple(sorted(entries, key=lambda e: e.key)), tuple(rels), tuple(sorted(labels.items())))


def check_material_key(material: str) -> bool:
    return bool(_MATERIAL_RE.match(material))

"""재료 제안 구조(단계 22 K2 §6.6, GUI·에이전트 공용): 분류 후보 + 값·탐색 범위 제안 + 적용 계획.

- 값: family 권장 모델(`models[0]`)·경화 형식의 파라미터만. 이력 중앙값(K4, n ≥ 3) → 병합 카탈로그 `typical`(그 값이 온
  층이 출처). 비 항목(`ratio_to`)은 대상 값 × 비. 제안 값은 유효 한계 안으로 맞추고 맞췄으면 `notes`에 적는다. 유효 한계 =
  모델 하드 범위 ∩ 쪽별 병합 절대 한계(`search_bounds.merge_limit` — 쪽마다 사용자 절대 한계가 있으면 그것, 없으면 그
  family 카탈로그 한계, 비 항목은 카탈로그 비 한계 × 대상 값; 표·컴파일러와 같은 규칙). 유효 한계가 뒤집히면(사용자
  한계와 카탈로그 한계 충돌, 예: 사용자 상한 < 카탈로그 하한) 그 파라미터는 값·범위를 제안하지 않고(지금 값 유지)
  `held`·`notes`에 원인을 적는다.
- 범위: 같은 우선순위의 `range`(로그 키도 그대로)를 유효 한계로 자른다. 한 점·자른 뒤 빈 범위·제안 값이 범위 밖·제안 값이
  범위 끝 1% 안(정규화 좌표 — 사용자 지정 범위의 탐색 눈금(상한 ≥ 10 × 하한이면 로그)과 로그 키(비율 규칙)의 로그 눈금 중
  하나라도)이면 그 범위 대신 제안 값 기준 자동 규칙(×0.5~×2 로그·±0.3 분율, `search_bounds.key_bounds`, 유효 한계로
  자름)을 낸다(출처 "auto" — 적용하면 그 키의 사용자 지정 범위를 지우고 자동으로 둔다) + `notes`에 이유.
  **절대 한계는 쓰지 않는다**(분류하면 카탈로그 한계가 기본으로 적용된다).
- 속도 항(`cs_c`·`cs_p`, 단계 22 §3.11): 재료가 이미 둘 중 하나를 갖고 있거나 에이전트가 값을 줄 때만 채운다. 기본은 속도
  항이 없는 한 속도 카드라, 그 밖에는 참고값을 `notes` 한 줄로만 알린다. 추정인 항복·경화 값도 탄소성+파단 층에서는 그 값을
  이미 쓰는 재료에만 채운다(탄성 + 파단 카드가 탄소성 카드로 바뀌지 않게).
- 층 `material_model`은 바꾸지 않는다. 층 모드가 명시되어 권장과 다르면 그 모드에 유효한 파라미터만 채우고 `notes`에
  적는다. 다른 경화 형식의 기준값은 `clears`로 지운다(`HARDENING_PARAMS`).
- 원본 카드 재료: 분류만(값·범위 없음). 값 카드 재료: 값을 적용하면 카드 값과 달라진다는 `notes`.
- 이름 확인 필요(K2 최종 검증, `name_notes`): 적용할 family(low면 1위 후보)의 이름 근거에 이름 겹침·재료 토큰 다름·경계
  이름·모르는 옆 낱말 표시가 있거나 수식 토큰 규칙이 걸렸으면 그 이유를 `notes` 맨 앞에 적는다. 메모는 최종 결과(적용할
  family·확신도·"이 이름 기억" 기본값)에서 만든다(K2 마지막 검증 — 메모가 결과와 어긋나지 않게).
- 적용 계획(`apply_plan`): low 확신도는 사람이 family를 직접 고른 행(`chosen`)만. 별칭 기억은 사람이 확인한 규칙 행
  (`source == "rules"`)의 재료 키만 — 에이전트 제안(`source == "agent"`)·층 이름·`.k` 이름은 기억하지 않는다. 가져온 PKG의
  재료 키(`imported` — 기본 키가 `.k` 재료 제목·부품 이름에서 온다)도 기억하지 않는다."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping, Sequence

from ..cohesive import COH_REQUIRED, COHESIVE, uses_param
from ..hardening import RATE_KEYS, RATE_WHERE
from ..materials import ParameterSpec
from ..search_bounds import (Limit, auto_rule_text, key_bounds, legacy_log, limit_conflict, limit_text, merge_limit,
                             model_lower, norm_limit)
from .catalog import ESTIMATE_NOTE, HARDENING_PARAMS, LAYER_KO, LAYERS, Catalog, Family, ParamEntry
from .matching import CONFIDENCES, NAME_KIND_KO, Classification, FamilyCandidate, classify, evidence_text
from .plausibility import AT_LIMIT_FRACTION, position

BASE_PARAMS = ("rho", "nu", "static_e", "dynamic_e")
EROSION_PARAMS = ("tens_stress", "tens_strain", "comp_pressure", "comp_strain")
ALL_HARDENING: tuple[str, ...] = tuple(dict.fromkeys(p for ps in HARDENING_PARAMS.values() for p in ps))
HISTORY_MIN = 3                    # 이력 중앙값을 쓰는 최소 건수(K4)
VALUE_ORIGINS = ("history", "user", "team", "builtin", "agent")
BOUND_ORIGINS = ("catalog", "history", "auto")       # auto = 제안 값 기준 자동 규칙(사용자 지정 범위를 지움)
SOURCES = ("rules", "agent")
MODE_KO = {"auto": "자동", "elastic": "탄성", "plastic": "탄소성", "plastic_erosion": "탄소성+파단(요소 삭제)",
           "cohesive": "점착 요소"}
CONFIDENCE_KO = {"high": "높음", "medium": "보통", "low": "낮음", "assigned": "지정됨"}
ORIGIN_KO = {"history": "과거 피팅 기록", "user": "사용자", "team": "팀", "builtin": "기본", "agent": "AI 에이전트",
             "catalog": "참고값표", "auto": "자동 규칙"}
NOTE_RAW_CARD = "원본 카드 재료 — 재료 종류만 적용합니다(값·범위는 카드 원본)"
NOTE_VALUE_CARD = "값 카드 연결 재료 — 값을 적용하면 카드 값과 달라져 '수정됨'이 됩니다"
NOTE_NO_PARAMS = "이 재료 종류는 참고값표 값이 없습니다 — 재료 종류만 적용합니다"
LIMIT_SIDE_KO = {"user": "사용자 절대 한계", "catalog": "참고값표 한계", "": "모델 한계"}
_REL = 1e-9

__all__ = ["ApplyPlan", "CardRef", "FamilyCandidate", "HistoryPrior", "MaterialInput", "MaterialProposal",
           "ProposedBound", "ProposedValue", "apply_plan", "changed_count", "evidence_text", "history_map",
           "check_note", "mode_allows", "name_notes", "near_edge", "propose", "propose_for", "proposal_values",
           "BASE_PARAMS",
           "CONFIDENCE_KO", "EROSION_PARAMS", "MODE_KO", "ORIGIN_KO"]


# ---------------------------------------------------------------- 데이터

@dataclass(frozen=True, slots=True)
class ProposedValue:
    param: str
    value: float
    origin: str                    # history | user | team | builtin | agent
    n_history: int = 0


@dataclass(frozen=True, slots=True)
class ProposedBound:
    param: str
    lower: float
    upper: float
    origin: str                    # catalog | history | auto(자동 규칙: 적용하면 사용자 지정 범위를 지운다)


@dataclass(frozen=True, slots=True)
class HistoryPrior:
    """이력 사전값(K4가 채운다): 파라미터 → 중앙값·건수·제안 범위."""
    param: str
    median: float
    n: int
    lower: float | None = None
    upper: float | None = None


@dataclass(frozen=True, slots=True)
class CardRef:
    """재료에 연결된 재료카드(표시·규칙용): kind value|raw, 카드 이름(신뢰하지 않는 입력, 매칭에만), 값 카드 mode."""
    kind: str
    name: str = ""
    mode: str = ""


@dataclass(frozen=True, slots=True)
class MaterialInput:
    """재료 키 하나의 제안 입력. `names` = 매칭 이름(재료 키·층 이름·`.k` 부품 이름·카드 이름, 신뢰하지 않음),
    `values` = 그 재료의 파라미터 → 값(입력한 값, 기본값 칸 제외), `roles` = 적층 위치 집합(None = 모름),
    `mode` = 층 재료 모델(auto·elastic·plastic·plastic_erosion; 값 카드면 카드 mode), `imported` = 가져온 PKG의 재료
    키(이름이 `.k`에서 왔을 수 있다 — 별칭으로 기억하지 않는다)."""
    material: str
    names: tuple[str, ...] = ()
    layer_names: tuple[str, ...] = ()
    values: tuple[tuple[str, float], ...] = ()
    roles: frozenset[str] | None = None
    mode: str = "auto"
    card: CardRef | None = None
    current_family: str = ""
    current_by: str = ""
    imported: bool = False

    def value_map(self) -> dict[str, float]:
        return dict(self.values)


@dataclass(frozen=True, slots=True)
class MaterialProposal:
    """재료 키 하나의 제안. `family_id` = 적용할 family(low면 사람이 고르기 전까지 ""), `confidence` = high|medium|low|
    assigned(이미 분류됨), `source` = rules(이 규칙) | agent(K5), `chosen` = 사람이 제안 창에서 family를 직접 고름.
    `values`·`bounds`·`clears`는 파라미터 이름(재료 키 없이). `imported` = 가져온 PKG의 재료 키(별칭 기억 안 함)."""
    material: str
    current_family: str
    candidates: tuple[FamilyCandidate, ...]
    family_id: str
    confidence: str
    source: str
    values: tuple[ProposedValue, ...]
    bounds: tuple[ProposedBound, ...]
    mode_hint: str
    hardening: str
    clears: tuple[str, ...]
    notes: tuple[str, ...]
    raw_card: bool
    note: str = ""
    layer_names: tuple[str, ...] = field(default=())
    chosen: bool = False
    imported: bool = False
    held: tuple[str, ...] = ()           # 유효 한계가 뒤집혀(사용자·카탈로그 한계 충돌) 제안하지 않은 파라미터(지금 값 유지)
    # 에이전트 제안이 이미 정한 분류를 바꾼다(단계 22 K5 검증 수정): 바뀌는 지금 family ID, 바뀐 계열 카탈로그 물리 한계가
    # 더 넓은(또는 없어지는) 파라미터, 사람이 그 행을 켤 때 보일 확인 문구. 분류를 바꾸지 않으면 모두 빈 값
    reclassify: str = ""
    wider: tuple[str, ...] = ()
    confirm: str = ""

    @property
    def applicable(self) -> bool:
        """적용할 수 있다: family가 있고, low면 사람이 직접 고른 행."""
        return bool(self.family_id) and (self.confidence != "low" or self.chosen)

    @property
    def rememberable(self) -> bool:
        """"이 이름 기억"을 쓸 수 있다: 사람이 확인하는 규칙 행이고 적용할 수 있으며(low는 고른 뒤), 재료 키가 가져온
        `.k` 이름에서 오지 않았다(§0a-6)."""
        return self.source == "rules" and self.applicable and not self.imported

    @property
    def remember_default(self) -> bool:
        """"이 이름 기억"의 기본값: 기억할 수 있고, 규칙 분류가 high이면서 적용할 family가 그 1위이고 이름 근거가 정확 별칭
        (또는 이미 기억한 이름) 일치일 때만 켠다. 접두·유사·짧은 별칭·이름 없음(값·위치만)·1위가 아닌 family를 고름·이미
        분류됨(assigned)은 끈다 — 잘못 맞춘 이름을 기억하면 다음에 2.5점(기억한 이름)으로 굳는다."""
        top = self.candidates[0] if self.candidates else None
        return (self.rememberable and self.confidence == "high" and top is not None
                and top.family_id == self.family_id and top.name_kind in ("exact", "remembered"))

    def candidate(self, family_id: str | None = None) -> FamilyCandidate | None:
        fid = self.family_id if family_id is None else family_id
        return next((c for c in self.candidates if c.family_id == fid), None)

    def evidence(self) -> str:
        """근거 한 줄. 후보에 없는 family를 사람이 고르면 "직접 고름"."""
        c = self.candidate()
        if c is None and self.family_id:
            return "직접 고름"
        return evidence_text(c if c is not None else (self.candidates[0] if self.candidates else None))


@dataclass(frozen=True, slots=True)
class ApplyPlan:
    """제안 적용 계획(표의 편집 상태로 넣고, 저장 경로가 서비스를 부른다). 키는 `재료.파라미터`.
    `families` = 재료 → (family ID, by), `remember` = 별칭으로 기억할 (재료 키, family) — 사람이 확인한 규칙 행만.
    `bounds` = 사용자 지정 범위로 넣을 범위(출처 `origins`), `autos` = 사용자 지정 범위를 지우고 자동으로 둘 키."""
    values: dict[str, float] = field(default_factory=dict)
    clears: tuple[str, ...] = ()
    bounds: dict[str, tuple[float, float]] = field(default_factory=dict)
    origins: dict[str, str] = field(default_factory=dict)
    families: dict[str, tuple[str, str]] = field(default_factory=dict)
    remember: tuple[tuple[str, str], ...] = ()
    skipped: tuple[str, ...] = ()
    autos: tuple[str, ...] = ()


# ---------------------------------------------------------------- 모드·경화 형식

def mode_allows(mode: str, param: str) -> bool:
    """이 재료 모드가 쓰는 파라미터(표의 `applicable`과 같은 규칙): 탄성 = ρ·ν·E·동적 E, 탄소성 = 침식 키 제외,
    탄소성+EROSION·자동 = 전부, 점착 요소 = ρ·ν·E·동적 E와 `coh_*`(그 밖의 모드는 `coh_*`를 쓰지 않는다)."""
    if not uses_param(mode, param):
        return False
    if mode == "elastic":
        return param in BASE_PARAMS
    if mode == "plastic":
        return param not in EROSION_PARAMS
    return True


def _is_estimate(family: Family, param: str) -> bool:
    e = family.param(param)
    return e is not None and e.estimate


def _rate_note(family: Family) -> str:
    """속도 항을 쓰지 않는 재료에 보일 참고값 한 줄(값으로는 채우지 않는다)."""
    got = [f"{p} {e.typical:g}" for p in RATE_KEYS if (e := family.param(p)) is not None]
    return (f"속도 항 참고값({', '.join(got)})은 넣지 않았습니다 — 속도가 다른 충격 곡선이 2개 이상이고 속도 항까지 맞출 때만 "
            f"{RATE_WHERE}에 시작값으로 넣으세요")


def _plan_params(family: Family, inp: MaterialInput, specs: Mapping[str, ParameterSpec],
                 given: Iterable[str] = ()) -> tuple[list[str], tuple[str, ...], str, str, list[str]]:
    """(채울 파라미터, 지울 파라미터, 권장 모드, 권장 경화 형식, 메모). `given` = 에이전트가 값을 준 파라미터."""
    hint = family.models[0] if family.models else None
    layer = inp.mode if inp.mode in MODE_KO else "auto"
    notes: list[str] = []
    have = inp.value_map()
    entries = [p for p in specs if family.param(p) is not None and uses_param(layer, p)]
    if not set(RATE_KEYS) & (set(have) | set(given)):
        # 속도 항은 값이 있으면 카드에 바로 들어간다(단계 29 §17) — 쓰지 않는 재료에는 채우지 않는다
        if layer in ("plastic", "plastic_erosion") and set(RATE_KEYS) & set(entries):
            notes.append(_rate_note(family))
        entries = [p for p in entries if p not in RATE_KEYS]
    if layer == "plastic_erosion":
        # 추정 항복·경화 값은 탄성 + 파단 카드를 탄소성 카드로 바꾸므로, 그 값을 이미 쓰는 재료에만 채운다(§3.11)
        entries = [p for p in entries if p not in ALL_HARDENING or p in have or p in given or not _is_estimate(family, p)]
    if hint is None:
        # 권장 모델이 없으면 층 모드에 유효한 카탈로그 값만. 자동 모드는 기본 물성 + 이미 값이 있는 파라미터만
        # (새 경화·침식 값을 더하면 자동 모드의 실제 모델이 바뀐다).
        want = [p for p in entries if mode_allows(layer, p) and (layer != "auto" or p in BASE_PARAMS or p in have)]
        return want, (), "", "", notes
    eff = hint.mode if layer == "auto" else layer
    if layer != "auto" and layer != hint.mode:
        notes.append(f"층 모델 {MODE_KO[layer]} — 참고값표 권장 {MODE_KO.get(hint.mode, hint.mode)}")
    if eff == "elastic":
        # 탄성: 경화 값을 쓰지 않는다. 층이 자동이고 권장이 탄성이면 다른 경화 형식 값을 지운다(권장 모델을 따름).
        clears = tuple(p for p in ALL_HARDENING if p in have) if layer == "auto" else ()
        return [p for p in entries if p in BASE_PARAMS], clears, hint.mode, hint.hardening, notes
    if hint.hardening == "none" or eff == COHESIVE:
        # 층이 탄소성인데 권장이 탄성(경화 없음)이거나 점착 요소: 경화 값은 건드리지 않는다
        return ([p for p in entries if mode_allows(eff, p) and p not in ALL_HARDENING], (), hint.mode, hint.hardening,
                notes)
    keep = set(HARDENING_PARAMS.get(hint.hardening, ()))
    want = [p for p in entries if mode_allows(eff, p) and (p not in ALL_HARDENING or p in keep)]
    clears = tuple(p for p in ALL_HARDENING if p not in keep and p in have)
    return want, clears, hint.mode, hint.hardening, notes


@dataclass(frozen=True, slots=True)
class _Window:
    """제안 값의 유효 한계 [lo, hi]와 쪽마다 그 끝을 정한 한계 이름(사용자 절대 한계·카탈로그 한계·모델 한계)."""
    lo: float
    hi: float
    names: tuple[str, str]


def _effective(spec: ParameterSpec | None, user: Limit | None, catalog: Limit | None,
               value: float | None = None) -> _Window | None:
    """제안 값의 유효 한계 = 모델 하드 범위 ∩ 쪽별 병합 절대 한계(`search_bounds.merge_limit`: 쪽마다 사용자 한계가 있으면
    그것이 이기고, 없으면 카탈로그 한계 — 표·`key_bounds`·컴파일러와 같은 규칙). 하한 ≥ 상한(뒤집힘: 사용자 한계와
    카탈로그 한계가 충돌하거나 모델 범위와 겹치지 않음)이면 None — 그 파라미터는 제안하지 않는다. `value` = 제안 값(연질
    재료면 모델 하한이 연질 하한, `search_bounds.model_lower`)."""
    lim, origin = merge_limit(user, catalog)
    lo = model_lower(spec, lim, value) if spec is not None else -math.inf
    hi = float(spec.upper) if spec is not None else math.inf
    names = [LIMIT_SIDE_KO[""], LIMIT_SIDE_KO[""]]
    a, b = lim
    if a is not None and math.isfinite(a) and a >= lo:
        lo, names[0] = a, LIMIT_SIDE_KO.get(origin[0], LIMIT_SIDE_KO[""])
    if b is not None and math.isfinite(b) and b <= hi:
        hi, names[1] = b, LIMIT_SIDE_KO.get(origin[1], LIMIT_SIDE_KO[""])
    return _Window(lo, hi, (names[0], names[1])) if lo < hi else None


def _conflict_note(p: str, spec: ParameterSpec | None, user: Limit | None, catalog: Limit | None,
                   src: str = "", value: float | None = None) -> str:
    """유효 한계가 뒤집힌 파라미터의 메모: 쪽별 병합 유효 한계와 원인. 사용자 한쪽 한계가 카탈로그 반대쪽 한계를 넘어
    뒤집힌 경우의 원인은 표·저장·컴파일 오류와 같은 문구(`search_bounds.limit_conflict`, `src` = 카탈로그 한계 출처 id).
    그 밖(사용자 한계 자체가 뒤집힘 · 모델 범위와 겹치지 않음)은 이 메모의 문구."""
    u = norm_limit(user)
    lim, origin = merge_limit(user, catalog)
    m_lo = model_lower(spec, lim, value) if spec is not None else -math.inf
    m_hi = float(spec.upper) if spec is not None else math.inf
    lo = m_lo if lim[0] is None else max(lim[0], m_lo)
    hi = m_hi if lim[1] is None else min(lim[1], m_hi)
    tail = f"유효 한계(쪽마다 사용자 한계 우선) [{lo:g} ~ {hi:g}]가 뒤집혔습니다 — 값·탐색 범위를 제안하지 않고 지금 값을 둡니다"
    conflict = limit_conflict(lim, origin, src)
    if conflict:
        return f"{p}: {tail}. {conflict}"
    if u[0] is not None and u[1] is not None and not u[0] < u[1]:
        why = f"사용자 절대 한계 [{limit_text(u)}]가 뒤집혀"
    else:
        what = LIMIT_SIDE_KO["user" if "user" in origin else "catalog"]
        why = f"{what} [{limit_text(lim)}]가 모델 한계 [{m_lo:g} ~ {m_hi:g}]와 겹치지 않아"
    return f"{p}: {why} {tail}. PKG 표에서 절대 한계를 고치세요"


def near_edge(x: float, lo: float, hi: float, spec: ParameterSpec | None) -> bool:
    """x가 [lo, hi] 끝 1% 안(`plausibility.AT_LIMIT_FRACTION`): 사용자 지정 범위의 탐색 눈금(상한 ≥ 10 × 하한이면 로그)과
    로그 키(비율 규칙)의 로그 눈금 중 하나라도."""
    logs = {legacy_log(lo, hi), spec is None or spec.bound_rule != "fraction"}
    for log in logs:
        pos = position(x, lo, hi, log)
        if pos is not None and (pos <= AT_LIMIT_FRACTION or pos >= 1.0 - AT_LIMIT_FRACTION):
            return True
    return False


@dataclass(frozen=True, slots=True)
class _Values:
    values: tuple[ProposedValue, ...]
    bounds: tuple[ProposedBound, ...]
    clears: tuple[str, ...]
    mode_hint: str
    hardening: str
    notes: tuple[str, ...]
    held: tuple[str, ...]


def proposal_values(family: Family, inp: MaterialInput, specs: Mapping[str, ParameterSpec], *,
                    history: Mapping[str, HistoryPrior] | None = None,
                    limits: Mapping[str, Limit] | None = None,
                    ) -> tuple[tuple[ProposedValue, ...], tuple[ProposedBound, ...], tuple[str, ...], str, str,
                               tuple[str, ...]]:
    """(값, 범위, 지울 파라미터, 권장 모드, 권장 경화 형식, 메모). `history` = 파라미터 → 이력 사전값(K4),
    `limits` = 그 재료 키의 사용자 절대 한계(PKG 표의 저장 전 상태 포함 — 값을 맞추고 범위를 자를 때만, 제안은 한계를
    쓰지 않는다). 유효 한계가 뒤집힌 파라미터는 값·범위에서 빠지고 메모에 원인이 남는다(`MaterialProposal.held`)."""
    v = _proposal_values(family, inp, specs, history=history, limits=limits)
    return v.values, v.bounds, v.clears, v.mode_hint, v.hardening, v.notes


def _proposal_values(family: Family, inp: MaterialInput, specs: Mapping[str, ParameterSpec], *,
                     history: Mapping[str, HistoryPrior] | None = None,
                     limits: Mapping[str, Limit] | None = None,
                     overrides: Mapping[str, float] | None = None) -> _Values:
    history = history or {}
    limits = limits or {}
    overrides = overrides or {}
    want, clears, mode_hint, hardening, notes = _plan_params(family, inp, specs, overrides)
    have = inp.value_map()
    if inp.mode == COHESIVE:
        need = [p for p in COH_REQUIRED if family.param(p) is None and p not in have and p not in overrides]
        if need:
            notes.append(f"참고값표에 값이 없는 필수 항목: {', '.join(need)} — 시험이나 제품 자료의 값을 직접 넣으세요")
    values: dict[str, ProposedValue] = {}
    bounds: list[ProposedBound] = []
    pending_ratio: list[tuple[str, ParamEntry]] = []
    cat_limits: dict[str, Limit] = {}
    clipped: set[str] = set()
    held: list[str] = []

    def ref_of(e: ParamEntry) -> float | None:
        ref = values[e.ratio_to].value if e.ratio_to in values else have.get(e.ratio_to)
        return None if ref is None or not math.isfinite(float(ref)) or float(ref) <= 0 else float(ref)

    def fit(p: str, pv: ProposedValue, cat: Limit | None, e: ParamEntry) -> None:
        """제안 값을 유효 한계 안으로(맞췄으면 메모). 유효 한계가 뒤집히면 제안하지 않는다(지금 값 유지, 메모)."""
        cat_limits[p] = cat
        win = _effective(specs.get(p), limits.get(p), cat, pv.value)
        if win is None:
            held.append(p)
            notes.append(_conflict_note(p, specs.get(p), limits.get(p), cat, ", ".join(e.limit_src or e.src), pv.value))
            return
        x = min(max(pv.value, win.lo), win.hi)
        if x != pv.value:
            clipped.add(p)
            notes.append(f"{p}: 제안 값 {pv.value:g}이 {win.names[0 if x == win.lo else 1]} 밖이라 한계 끝 {x:g}로 "
                         "맞췄습니다 — 한계에 닿음으로 판정될 수 있습니다")
            pv = ProposedValue(p, x, pv.origin, pv.n_history)
        values[p] = pv

    for p in want:
        e = family.param(p)
        assert e is not None
        if e.ratio_to:
            pending_ratio.append((p, e))
            continue
        h = history.get(p)
        if p in overrides:
            pv = ProposedValue(p, float(overrides[p]), "agent")
        elif h is not None and h.n >= HISTORY_MIN and math.isfinite(h.median):
            pv = ProposedValue(p, float(h.median), "history", int(h.n))
        else:
            pv = ProposedValue(p, float(e.typical), e.layer)
        fit(p, pv, e.limit, e)
    for p, e in pending_ratio:
        ref = ref_of(e)
        if ref is None:
            notes.append(f"{p}: 기준 {e.ratio_to} 값이 없어 비 항목을 제안하지 않습니다")
            continue
        pv = ProposedValue(p, float(overrides[p]), "agent") if p in overrides else \
            ProposedValue(p, float(e.typical) * ref, e.layer)
        fit(p, pv, (e.limit[0] * ref, e.limit[1] * ref), e)
    for p in [q for q in specs if q in overrides and q not in want and q not in clears and uses_param(inp.mode, q)]:
        # 에이전트가 카탈로그 권장 밖 파라미터(카탈로그 항목 없음·층 모드가 안 쓰는 키)에 값을 줬다: 사용자 한계·카탈로그
        # 한계(항목이 있으면)로만 맞추고, 범위는 아래 자동 규칙
        e = family.param(p)
        cat = None if e is None or e.ratio_to else e.limit
        win = _effective(specs.get(p), limits.get(p), cat, float(overrides[p]))
        if win is None:
            held.append(p)
            continue
        x = float(overrides[p])
        if not win.lo <= x <= win.hi:
            clipped.add(p)
            x = min(max(x, win.lo), win.hi)
        values[p] = ProposedValue(p, x, "agent")
        cat_limits[p] = cat
    for p in [q for q in specs if q in values]:
        spec = specs.get(p)
        if spec is None or spec.role == "fixed":
            continue
        e = family.param(p)
        pv = values[p]
        if e is None or p not in want:
            # 카탈로그 권장 밖 에이전트 값: 제안 값 기준 자동 규칙(사용자 한계 + 카탈로그 기본 한계)
            kb = key_bounds(spec, pv.value, None, limits.get(p), cat_limits.get(p))
            bounds.append(ProposedBound(p, kb.lower, kb.upper, "auto"))
            continue
        h = history.get(p)
        if pv.origin == "history" and h is not None and h.lower is not None and h.upper is not None:
            lo0, hi0, origin, what = float(h.lower), float(h.upper), "history", "이력 범위"
        else:
            k = (ref_of(e) or 1.0) if e.ratio_to else 1.0
            lo0, hi0, origin, what = e.range[0] * k, e.range[1] * k, "catalog", "참고값표 범위"
        win = _effective(spec, limits.get(p), cat_limits.get(p), pv.value)
        assert win is not None                      # 뒤집힌 파라미터는 values에 없다
        lo, hi = max(lo0, win.lo), min(hi0, win.hi)
        reason = ""
        if not lo0 < hi0:
            reason = f"{what}가 한 점이라"
        elif not lo < hi:
            reason = f"{what}가 절대 한계 밖이라"
        elif not lo <= pv.value <= hi:
            reason = f"제안 값이 {what} 밖이라"
        elif near_edge(pv.value, lo, hi, spec):
            reason = f"제안 값이 {what} 끝(1% 안)이라"
        if not reason:
            bounds.append(ProposedBound(p, lo, hi, origin))
            continue
        # 대신 제안 값 기준 자동 규칙(표·컴파일러와 같은 key_bounds, 사용자 한계 + 카탈로그 기본 한계로 자름)
        kb = key_bounds(spec, pv.value, None, limits.get(p), None if e.ratio_to else e.limit)
        bounds.append(ProposedBound(p, kb.lower, kb.upper, "auto"))
        notes.append(f"{p}: {reason} 탐색 범위는 제안 값 기준 자동 규칙({auto_rule_text(spec)}, 유효 한계로 자름)으로 "
                     "둡니다")
        if p not in clipped and near_edge(pv.value, kb.lower, kb.upper, spec):
            notes.append(f"{p}: 제안 값이 유효 한계 끝이라 한계에 닿음으로 판정될 수 있습니다")
    order = list(specs)
    vals = tuple(sorted(values.values(), key=lambda v: order.index(v.param) if v.param in order else 99))
    est = [v.param for v in vals if v.origin in LAYERS and (e := family.param(v.param)) is not None and e.estimate]
    if est:
        # 추정 항목(단계 22 §3.10): 값이 어디서 왔는지 사람·에이전트가 같은 말로 보게
        notes.append(f"{ESTIMATE_NOTE}: {', '.join(est)} — 직접 잰 값이 없어 문헌에서 어림한 출발점입니다(물리 한계가 아니고 "
                     "물리 타당성 판정도 하지 않음). 시험으로 맞추세요")
    return _Values(vals, tuple(bounds), clears, mode_hint, hardening, tuple(notes),
                   tuple(sorted(held, key=lambda q: order.index(q) if q in order else 99)))


# ---------------------------------------------------------------- 이름 확인 필요 메모

def check_note(confidence: str, remember: bool) -> str:
    """확인 요청 꼬리 문구 — 최종 확신도와 "이 이름 기억" 기본값을 그대로 적는다(메모가 결과와 어긋나지 않게)."""
    return (f"일치 정도는 {CONFIDENCE_KO.get(confidence, confidence)}이고 '이 이름을 이 재료 종류로 기억'은 기본으로 "
            f"{'켭니다' if remember else '끕니다'}. 재료 종류를 확인하세요")


def name_notes(classification: Classification | None, family_id: str, catalog: Catalog, *,
               confidence: str | None = None, remember: bool | None = None) -> tuple[str, ...]:
    """이름 근거의 확인 필요 표시(§6.3) → 메모. 최종 결과에서 만든다(K2 마지막 검증): `family_id` = 적용할 family(없으면
    low), `confidence` = 그 제안의 확신도, `remember` = "이 이름 기억" 기본값(`MaterialProposal.remember_default`). 둘을
    주지 않으면 분류 결과로 본다(family가 분류 1위면 그 확신도, 아니면 low · 기억 기본값은 high + 1위 + 정확·기억한 이름).
    적용할 family의 후보, family가 없으면(low) 1위 후보의 이름 겹침만. 수식 토큰 규칙으로 버린 일치(`Classification.modified`)가
    있으면 그 이유도(low 포함 — 왜 그 계열이 아닌지, 버린 계열이 다른 근거로 최종 계열이면 그 근거), 옆 낱말 규칙이 걸린
    일치(`Classification.neighbors`)가 최종 계열에 걸렸으면 그 이유도. 별칭·not_alias·수식 토큰은 카탈로그 문자열이라 그대로
    보인다(재료 이름·옆 낱말·기억한 이름은 신뢰하지 않는 입력이라 메모에 넣지 않음)."""
    if classification is None:
        return ()
    c = classification.candidate(family_id) if family_id else \
        (classification.candidates[0] if classification.candidates else None)
    top = classification.candidates[0] if classification.candidates else None
    if confidence is None:
        confidence = classification.confidence if family_id and family_id == classification.family_id else "low"
    if remember is None:
        remember = bool(family_id) and confidence == "high" and top is not None and top.family_id == family_id \
            and top.name_kind in ("exact", "remembered")
    tail = check_note(confidence, remember)

    def label(fid: str) -> str:
        f = catalog.family(fid)
        return f.label_ko if f is not None else fid

    def layer(fid: str) -> str:
        f = catalog.family(fid)
        return LAYER_KO.get(f.layer, f.layer) if f is not None else ""
    out: list[str] = []
    for kind in c.cautions() if c is not None else ():
        if kind == "overlap":
            short, long_ = sorted((c.alias, c.overlap), key=len)
            other = _overlap_partner(classification, c, catalog)
            both = f"'{label(c.family_id)}'·'{label(other)}' " if other else ""
            head = f"이름 겹침: 이름이 다른 이름 {short}에도, 더 긴 다른 이름 {long_}의 앞부분에도 맞아 {both}두 재료 종류가 모두 후보입니다"
            why = "값·위치 근거로도 가려지지 않아" if c.values_n or c.role_match else "값·위치 근거가 없어"
            out.append(f"{head} — {tail}" if family_id else f"{head} — {why} 재료 종류를 직접 고르세요")
        elif kind == "foreign" and family_id:
            out.append(f"재료 토큰이 '{label(c.family_id)}' 재료 종류와 다름: 이름에 이 재료 종류로 보지 않는 재료 이름"
                       f"({c.foreign})이 같이 있습니다 — {tail}")
        elif kind == "boundary" and family_id:
            term = f" {c.boundary_term}" if c.boundary_term else ""
            out.append(f"경계 이름: '{label(c.boundary)}' 재료 종류가 뺀 이름(not_aliases){term}({layer(c.boundary)}) 안에서 "
                       f"'{label(c.family_id)}' 재료 종류 다른 이름 {c.alias}({layer(c.family_id)})가 맞았습니다 — "
                       f"'{label(c.family_id)}' 재료 종류로 두지만 {tail}")
    for m in classification.modified[:1]:
        head = f"수식 토큰: 이름에서 다른 이름 {m.head} 옆에 수식 토큰 {m.token}이(가) 붙어"
        src = f"(수식 토큰 규칙: {LAYER_KO.get(m.layer, m.layer)})"
        if not family_id:
            out.append(f"{head} '{label(m.family_id)}' 재료 종류로 보지 않습니다{src} — 맞는 재료 종류가 참고값표에 없으면 종류 미지정으로 "
                       "두세요")
        elif family_id == m.family_id:
            # 버린 계열이 다른 근거로 최종 계열이 됐다(기억한 이름·남은 이름 근거·값·위치·사람이 고름) — 그 근거를 적는다
            if family_id != classification.family_id or c is None:
                why = "자동으로 정한 결과가 아니라 고른 재료 종류입니다"
            elif c.name_kind == "remembered":
                why = "기억한 이름으로 정했습니다"
            elif c.name_score > 0:
                why = f"남은 이름 근거({NAME_KIND_KO.get(c.name_kind, c.name_kind)} {c.alias})로 정했습니다"
            else:
                why = "값·위치 근거로 정했습니다"
            out.append(f"{head} 그 이름은 '{label(m.family_id)}' 재료 종류 근거로 쓰지 않았습니다{src} — "
                       f"'{label(family_id)}' 재료 종류는 {why} — {tail}")
        elif m.reads_as and family_id == m.reads_as:
            out.append(f"{head} '{label(m.family_id)}' 재료 종류로 보지 않습니다 — '{label(m.reads_as)}' 재료 종류로 읽었습니다"
                       f"{src} — {tail}")
        else:
            out.append(f"{head} '{label(m.family_id)}' 재료 종류로 보지 않습니다{src} — {tail}")
    for nb in classification.neighbors[:1]:
        if family_id and family_id != nb.family_id and not (c is not None and c.neighbor):
            continue                                    # 최종 계열과 상관없는 이름의 옆 낱말
        head = (f"모르는 옆 낱말: 이름에서 '{label(nb.family_id)}' 재료 종류 다른 이름 {nb.head} 옆에 위치·번호·순서가 아닌 낱말이 "
                f"붙어 철자가 비슷한 다른 재료(예: silicon ↔ silicone)일 수 있습니다"
                f"(옆 낱말 규칙: {LAYER_KO.get(nb.layer, nb.layer)})")
        out.append(f"{head} — '{label(family_id)}' 재료 종류로 두지만 {tail}" if family_id
                   else f"{head} — 맞는 재료 종류를 직접 고르거나 종류 미지정으로 두세요")
    return tuple(out)


def _overlap_partner(classification: Classification, c: FamilyCandidate, catalog: Catalog) -> str:
    """이름 겹침 상대 family: 모든 family 순위(`ranked`, 후보 3위 밖 포함)에서 c의 겹침 별칭으로 맞은 family, 없으면 그
    별칭을 가진 family(카탈로그). 못 찾으면 ""."""
    pool = classification.ranked or classification.candidates
    hit = next((x.family_id for x in pool if x.family_id != c.family_id and x.overlap and x.alias == c.overlap), "")
    if not hit:
        hit = next((x.family_id for x in pool if x.family_id != c.family_id and x.overlap == c.alias), "")
    if not hit:
        hit = next((f.family_id for f in catalog.families if f.family_id != c.family_id and c.overlap in f.aliases), "")
    return hit


# ---------------------------------------------------------------- 제안

def propose_for(inp: MaterialInput, family_id: str, catalog: Catalog, specs: Mapping[str, ParameterSpec], *,
                classification: Classification | None = None, confidence: str = "", source: str = "rules",
                chosen: bool = False, history: Mapping[str, HistoryPrior] | None = None,
                limits: Mapping[str, Limit] | None = None, note: str = "",
                overrides: Mapping[str, float] | None = None
                ) -> MaterialProposal:
    """정해진 family(사람이 고름·이미 분류됨·에이전트)로 재료 하나의 제안을 만든다. family가 ""면 값 없는 제안.
    `overrides` = 에이전트가 준 값(파라미터 → 값, K5): 그 파라미터는 카탈로그·이력 값 대신 이 값(출처 "agent")을 같은
    유효 한계 규칙으로 맞추고(맞췄으면 `notes` — 부르는 쪽이 값이 바뀌었는지 보고 거절한다), 범위는 같은 규칙(카탈로그
    범위가 값을 담지 못하면 자동 규칙). 원본 카드 재료·값 없는 family에서는 쓰지 않는다."""
    if source not in SOURCES:
        raise ValueError(f"제안 출처는 rules|agent: {source!r}")
    cls = classification
    cands = cls.candidates if cls is not None else ()
    if cls is not None and family_id and all(c.family_id != family_id for c in cands):
        picked = cls.candidate(family_id)
        if picked is not None:
            cands = (*cands, picked)          # 사람이 후보 밖에서 고른 family의 근거도 보인다
    conf = confidence or (cls.confidence if cls is not None else "low")
    if conf not in CONFIDENCES:
        raise ValueError(f"일치 정도는 high|medium|low|assigned: {conf!r}")
    fam = catalog.family(family_id) if family_id else None
    raw = inp.card is not None and inp.card.kind == "raw"
    notes: list[str] = []
    values: tuple[ProposedValue, ...] = ()
    bounds: tuple[ProposedBound, ...] = ()
    clears: tuple[str, ...] = ()
    held: tuple[str, ...] = ()
    mode_hint = hardening = ""
    if fam is not None:
        if fam.models:
            mode_hint, hardening = fam.models[0].mode, fam.models[0].hardening
        if raw:
            notes.append(NOTE_RAW_CARD)
        elif not fam.params:
            notes.append(NOTE_NO_PARAMS)
        else:
            pv = _proposal_values(fam, inp, specs, history=history, limits=limits, overrides=overrides)
            values, bounds, clears, mode_hint, hardening, held = (pv.values, pv.bounds, pv.clears, pv.mode_hint,
                                                                  pv.hardening, pv.held)
            notes.extend(pv.notes)
            if inp.card is not None and inp.card.kind == "value" and values:
                notes.append(NOTE_VALUE_CARD)
    out = MaterialProposal(inp.material, inp.current_family, cands, family_id if fam is not None else "", conf,
                           source, values, bounds, mode_hint, hardening, clears, tuple(notes), raw, note,
                           inp.layer_names, chosen, inp.imported, held)
    if conf == "assigned":
        return out
    # 이름 메모는 최종 결과(적용할 family·확신도·"이 이름 기억" 기본값)에서 만들어 맨 앞에 둔다(K2 마지막 검증)
    named = name_notes(cls, out.family_id, catalog, confidence=out.confidence, remember=out.remember_default)
    return replace(out, notes=named + out.notes) if named else out


def propose(inp: MaterialInput, catalog: Catalog, specs: Mapping[str, ParameterSpec],
            remembered: Mapping[str, str] | None = None, *,
            history: Mapping[str, Mapping[str, HistoryPrior]] | None = None,
            limits: Mapping[str, Limit] | None = None) -> MaterialProposal:
    """규칙 제안(§6.3~§6.6): 이미 분류된 재료는 그 family로 값만 제안(확신도 "assigned"), 아니면 이름·값·위치로
    분류한다(low면 family 없음). `history` = family ID → 파라미터 → 이력 사전값(K4)."""
    cls = classify(inp.names, inp.value_map(), inp.roles, catalog, remembered)
    fid = inp.current_family if inp.current_family and catalog.family(inp.current_family) else cls.family_id
    conf = "assigned" if inp.current_family and catalog.family(inp.current_family) else cls.confidence
    return propose_for(inp, fid, catalog, specs, classification=cls, confidence=conf,
                       history=(history or {}).get(fid), limits=limits)


def changed_count(p: MaterialProposal, current: Mapping[str, float]) -> int:
    """적용하면 바뀌는 값 수(제안 값이 지금 값과 다른 것 + 지금 값이 있는 지울 파라미터). `current` = 파라미터 → 값."""
    n = 0
    for v in p.values:
        x = current.get(v.param)
        if x is None or not math.isclose(float(x), v.value, rel_tol=_REL, abs_tol=0.0):
            n += 1
    return n + sum(1 for c in p.clears if c in current)


def apply_plan(proposals: Iterable[MaterialProposal], remember: Iterable[str] = ()) -> ApplyPlan:
    """적용할 수 있는 제안(`applicable`)만 계획에 넣는다. low인데 사람이 고르지 않은 행은 `skipped`.
    `remember` = "이 이름 기억"을 켠 재료 키 — 기억할 수 있는 행(`rememberable`: 규칙 행, 가져온 PKG 재료 키 아님)만
    기억한다(에이전트 제안·`.k` 이름은 기억하지 않음). 범위 출처 "auto"는 `autos`(사용자 지정 범위를 지움)."""
    rem = set(remember)
    values: dict[str, float] = {}
    clears: list[str] = []
    bounds: dict[str, tuple[float, float]] = {}
    origins: dict[str, str] = {}
    families: dict[str, tuple[str, str]] = {}
    pairs: list[tuple[str, str]] = []
    skipped: list[str] = []
    autos: list[str] = []
    for p in proposals:
        if not p.applicable:
            skipped.append(p.material)
            continue
        families[p.material] = (p.family_id, "agent" if p.source == "agent" else "user")
        if p.rememberable and p.material in rem:
            pairs.append((p.material, p.family_id))
        if p.raw_card:
            continue
        for v in p.values:
            values[f"{p.material}.{v.param}"] = v.value
        clears += [f"{p.material}.{c}" for c in p.clears]
        for b in p.bounds:
            key = f"{p.material}.{b.param}"
            if b.origin == "auto":
                autos.append(key)
                continue
            bounds[key] = (b.lower, b.upper)
            origins[key] = b.origin
    return ApplyPlan(values, tuple(clears), bounds, origins, families, tuple(pairs), tuple(skipped), tuple(autos))


def history_map(stats: Sequence[object]) -> dict[str, HistoryPrior]:
    """K4 `HistoryStat` 같은 객체(param·n·median, 선택 lower·upper) → 파라미터 → 사전값(K2에선 빈 입력)."""
    out: dict[str, HistoryPrior] = {}
    for s in stats:
        param = getattr(s, "param", None)
        n = getattr(s, "n", 0)
        med = getattr(s, "median", None)
        if not isinstance(param, str) or med is None:
            continue
        out[param] = HistoryPrior(param, float(med), int(n), getattr(s, "lower", None), getattr(s, "upper", None))
    return out

"""물리 타당성 판정(단계 22 K1 §5): 등급, 판정 규칙, 원인 모으기, 문구.

`check`는 계획 근거(`KnowledgeBasis`)와 값만 보고 판정한다(순수 계산). 원인(§5.3)은 application이 Stage 요약에서
사실(`CauseFacts`)을 모아 `explain`에 넘긴다. 판정 파일에는 원인을 저장하지 않는다(읽을 때 다시 계산)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Iterable, Mapping, Sequence

from ..ball_layer import BALL_LAYER
from ..hashing import OMIT_DEFAULT
from ..material_modes import MODE_KO
from .catalog import LAYER_KO, SOURCE_BASIS, KnowledgeBasis, Pair, parse_relation, rule_limit_text


class Grade(StrEnum):
    OK = "ok"
    UNCLASSIFIED = "unclassified"
    CAUTION = "caution"
    AT_LIMIT = "at_limit"
    UNPHYSICAL = "unphysical"


GRADE_ORDER: tuple[Grade, ...] = (Grade.OK, Grade.UNCLASSIFIED, Grade.CAUTION, Grade.AT_LIMIT, Grade.UNPHYSICAL)
GRADE_KO: Mapping[str, str] = {Grade.OK: "정상", Grade.UNCLASSIFIED: "판정 못 함(종류 미지정)",
                               Grade.CAUTION: "주의(문헌 범위 밖)", Grade.AT_LIMIT: "한계에 닿음",
                               Grade.UNPHYSICAL: "물리적으로 불가능"}
GUARD_GRADES = frozenset({Grade.CAUTION, Grade.AT_LIMIT, Grade.UNPHYSICAL})   # 자동 Lock → 수동, 이유 필수
AT_LIMIT_FRACTION = 0.01          # 상자·절대 한계 끝 1% 안 = 한계에 붙음(digest at_bound·run_view와 같은 값, 시험)
ROOM_TEMPERATURE_KO = "참고값표 값은 상온 기준입니다"
SIDE_KO = {"lower": "하한", "upper": "상한"}

LockMode = str          # "auto" | "manual" | "manual_by_guard"


def grade_rank(g: str) -> int:
    return GRADE_ORDER.index(Grade(g))


def worst(grades: Iterable[str]) -> Grade:
    """가장 나쁜 등급(순서 ok < unclassified < caution < at_limit < unphysical). 빈 목록 → ok."""
    out = Grade.OK
    for g in grades:
        if grade_rank(g) > grade_rank(out):
            out = Grade(g)
    return out


@dataclass(frozen=True, slots=True)
class SearchedKey:
    """탐색한 키 하나: 상자(마지막 DOE 상자, 없으면 계획 상자), 유효 하드 범위, 로그 여부, 한계 출처(쪽마다)."""
    key: str
    box: Pair
    hard: Pair
    log: bool = False
    limit_origin: tuple[str, str] = ("", "")


@dataclass(frozen=True, slots=True)
class Finding:
    key: str
    value: float
    unit: str
    grade: Grade
    rule: str                     # limit | range | box | abs_limit | relation
    side: str = ""                # lower | upper | ""
    range: Pair | None = None
    limit: Pair | None = None
    limit_layer: str = ""
    limit_src: tuple[str, ...] = ()
    limit_reason: str = ""
    ratio_to: str = ""
    ref_value: float | None = None
    relation: str = ""
    family_id: str = ""
    origin: str = ""              # abs_limit: 그 쪽 하드 한계 출처 user | catalog | ""(모델 범위)
    limit_basis: tuple[str, str] = field(default=SOURCE_BASIS, metadata={OMIT_DEFAULT: True})   # 한계 근거(규칙 표시)

    def ratio_value(self) -> float | None:
        if not self.ratio_to or not self.ref_value:
            return None
        return self.value / self.ref_value


@dataclass(frozen=True, slots=True)
class Cause:
    code: str
    keys: tuple[str, ...]
    text: str
    short: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    worst: Grade
    findings: tuple[Finding, ...] = ()
    unclassified: tuple[str, ...] = ()
    unchecked: tuple[str, ...] = ()
    causes: tuple[Cause, ...] = ()
    basis: str = "plan"
    catalog_fingerprint: str = ""
    temperature: str = "room"
    labels: tuple[tuple[str, str], ...] = ()      # family_id → label_ko(문구용)

    def key_grades(self) -> dict[str, Grade]:
        """키 → 그 키 판정들의 worst."""
        out: dict[str, Grade] = {}
        for f in self.findings:
            out[f.key] = worst((out.get(f.key, Grade.OK), f.grade))
        return out

    def flagged(self, minimum: Grade = Grade.CAUTION) -> tuple[str, ...]:
        """`"<grade>:<key>"`(주의 이상, 정렬) — 승인 기록·확정 파일·발행 경고용."""
        return tuple(sorted(f"{g}:{k}" for k, g in self.key_grades().items() if grade_rank(g) >= grade_rank(minimum)))

    def keys_with(self, grade: Grade) -> tuple[str, ...]:
        return tuple(sorted(k for k, g in self.key_grades().items() if g == grade))

    def limit_layers(self) -> tuple[str, ...]:
        """판정에 쓴 카탈로그 한계의 층(builtin·team·user)."""
        return tuple(sorted({f.limit_layer for f in self.findings if f.limit_layer}))

    def label(self, family_id: str) -> str:
        return dict(self.labels).get(family_id, family_id)

    def counts(self) -> dict[str, int]:
        """요약 칸 수: 주의·한계에 붙음·비물리는 키 수, 미판정은 재료 수."""
        kg = self.key_grades()
        out = {g: sum(1 for v in kg.values() if v == g) for g in (Grade.CAUTION, Grade.AT_LIMIT, Grade.UNPHYSICAL)}
        out[Grade.UNCLASSIFIED] = len(self.unclassified)
        return out


def summary_text(verdict: Verdict) -> str:
    """"주의 2 · 한계에 붙음 0 · 비물리 0 · 미판정 1"."""
    c = verdict.counts()
    return " · ".join(f"{GRADE_KO[g]} {c[g]}" for g in (Grade.CAUTION, Grade.AT_LIMIT, Grade.UNPHYSICAL,
                                                       Grade.UNCLASSIFIED))


# ---------------------------------------------------------------- 판정(§5.2)

def _t(x: float, log: bool) -> float:
    return math.log10(x) if log else x


def position(x: float, lo: float, hi: float, log: bool) -> float | None:
    """[lo, hi] 안 정규화 위치(로그 키는 log10 공간). 폭이 0이거나 로그인데 양수가 아니면 None."""
    use_log = log and lo > 0 and hi > 0 and x > 0
    if not (math.isfinite(x) and math.isfinite(lo) and math.isfinite(hi)):
        return None
    a, b = _t(lo, use_log), _t(hi, use_log)
    if not b > a:
        return None
    return (_t(x, use_log) - a) / (b - a)


def _edge(pos: float | None) -> str:
    if pos is None:
        return ""
    if pos <= AT_LIMIT_FRACTION:
        return "lower"
    if pos >= 1.0 - AT_LIMIT_FRACTION:
        return "upper"
    return ""


def check(basis: KnowledgeBasis | None, values: Mapping[str, float], *, scope_materials: Iterable[str],
          searched: Sequence[SearchedKey] = (), units: Mapping[str, str] | None = None,
          basis_kind: str = "plan") -> Verdict:
    """§5.2 판정. `values` = 병합 값(키 `재료.파라미터`), `units` = 파라미터 이름 → 단위.
    `scope_materials`의 재료만 본다. family가 없는 재료는 `unclassified`, 항목이 없는 키는 `unchecked`."""
    units = units or {}
    sk = {s.key: s for s in searched}
    findings: list[Finding] = []
    unclassified: list[str] = []
    unchecked: list[str] = []
    for m in sorted(set(scope_materials)):
        fid = basis.family_of(m) if basis is not None else None
        if basis is None or fid is None:
            unclassified.append(m)
            continue
        prefix = f"{m}."
        for key in sorted(k for k in values if k.startswith(prefix)):
            p = key[len(prefix):]
            x = float(values[key])
            e = basis.entry(key)
            if e is None or not math.isfinite(x):
                unchecked.append(key)
                continue
            ref: float | None = None
            xr = x
            if e.ratio_to:
                rv = values.get(f"{m}.{e.ratio_to}")
                if rv is None or not math.isfinite(float(rv)) or float(rv) <= 0:
                    unchecked.append(key)
                    continue
                ref = float(rv)
                xr = x / ref
            common = dict(key=key, value=x, unit=units.get(p, ""), range=e.range, limit=e.limit,
                          limit_layer=e.limit_layer, limit_src=e.limit_src, limit_reason=e.limit_reason,
                          ratio_to=e.ratio_to, ref_value=ref, family_id=e.family_id, limit_basis=e.limit_basis)
            mine: list[Finding] = []
            if xr < e.limit[0]:
                mine.append(Finding(grade=Grade.UNPHYSICAL, rule="limit", side="lower", **common))
            elif xr > e.limit[1]:
                mine.append(Finding(grade=Grade.UNPHYSICAL, rule="limit", side="upper", **common))
            s = sk.get(key)
            if s is not None:
                side = _edge(position(x, s.box[0], s.box[1], s.log))
                if side:
                    mine.append(Finding(grade=Grade.AT_LIMIT, rule="box", side=side, **common))
                side = _edge(position(x, s.hard[0], s.hard[1], s.log))
                if side:
                    origin = s.limit_origin[0 if side == "lower" else 1]
                    mine.append(Finding(grade=Grade.AT_LIMIT, rule="abs_limit", side=side, origin=origin, **common))
            if not (e.range[0] <= xr <= e.range[1]):
                mine.append(Finding(grade=Grade.CAUTION, rule="range",
                                    side="lower" if xr < e.range[0] else "upper", **common))
            if not mine:
                mine.append(Finding(grade=Grade.OK, rule="range", **common))
            findings.extend(mine)
        for r in basis.relations:
            if r.material != m:
                continue
            try:
                rel = parse_relation(r.rule)
            except ValueError:
                continue
            vals = {k[len(prefix):]: float(v) for k, v in values.items() if k.startswith(prefix)}
            if rel.holds(vals) is not False:
                continue
            names = rel.lhs.names() or rel.rhs.names()
            key = f"{m}.{names[0]}"
            findings.append(Finding(key=key, value=vals[names[0]], unit=units.get(names[0], ""), grade=Grade(r.grade),
                                    rule="relation", relation=r.rule, limit_src=r.src,
                                    family_id=fid))
    grades = [f.grade for f in findings] + ([Grade.UNCLASSIFIED] if unclassified else [])
    return Verdict(worst(grades), tuple(findings), tuple(unclassified), tuple(sorted(set(unchecked))), (),
                   basis_kind, basis.catalog_fingerprint if basis else "", basis.temperature if basis else "room",
                   basis.labels if basis else ())


def lock_mode(verdict: Verdict | None, plan_lock: str) -> LockMode:
    """plan `manual` → manual, plan `auto` + worst ∈ {주의, 한계에 붙음, 비물리} → manual_by_guard, 그 밖 auto
    (Lock을 내지 않는 Stage = plan_lock `"none"` → 늘 auto)."""
    if plan_lock == "manual":
        return "manual"
    if plan_lock == "auto" and verdict is not None and verdict.worst in GUARD_GRADES:
        return "manual_by_guard"
    return "auto"


# ---------------------------------------------------------------- 원인(§5.3)

CAUSE_ORDER = ("AT_SEARCH_BOUND", "AT_ABS_LIMIT", "COLLINEAR", "NOT_IDENTIFIED", "MODEL_FORM", "INPUT_SCALE",
               "RELATION")
MODEL_FORM_FLAGS = {"POST_PEAK_MISMATCH": "피크 뒤", "CURVE_TRUNCATED": "끝 구간", "FAILURE_MISMATCH": "파손"}


@dataclass(frozen=True, slots=True)
class CauseFacts:
    """application이 Stage 요약에서 모은 사실. `correlated` = (a, b, r), `stage_flags` = 플래그 이름(`:case` 앞),
    `input_scale` = (키, 초기점 지표비 r ≥ 1)."""
    correlated: tuple[tuple[str, str, float], ...] = ()
    flat_keys: tuple[str, ...] = ()
    stage_flags: tuple[str, ...] = ()
    input_scale: tuple[tuple[str, float], ...] = ()


def _limit_source_text(f: Finding) -> str:
    if f.rule == "abs_limit":
        if f.origin == "user":
            return "사용자 지정"
        if f.origin == "catalog":
            mark = rule_limit_text(f.limit_basis, f.side)
            return ("참고값표" + (f", {', '.join(f.limit_src)}" if f.limit_src else "")
                    + (f" · {mark}" if mark else ""))
        return "모델 범위"
    return ", ".join(f.limit_src)


def limit_mark(f: Finding) -> str:
    """판정 문구·표의 한계 뒤에 붙이는 근거 표시(" · 규칙 한계" 등, 출처 기반이면 "")."""
    mark = rule_limit_text(f.limit_basis)
    return f" · {mark}" if mark else ""


def explain(verdict: Verdict, facts: CauseFacts) -> Verdict:
    """주의 이상인 키마다 해당하는 원인 후보를 붙인다(고정 문구, 순서 = CAUSE_ORDER)."""
    kg = verdict.key_grades()
    bad = sorted(k for k, g in kg.items() if g in GUARD_GRADES)
    out: list[Cause] = []
    flags = {f.split(":", 1)[0] for f in facts.stage_flags}
    ratios = dict(facts.input_scale)
    for key in bad:
        mine = [f for f in verdict.findings if f.key == key]
        for f in mine:
            if f.rule == "box":
                s = SIDE_KO.get(f.side, "")
                out.append(Cause("AT_SEARCH_BOUND", (key,),
                                 f"탐색 범위 {s}에 붙었습니다 — 범위를 넓히기 전에 물리 범위부터 확인하세요",
                                 f"탐색 범위 {s}에 붙음"))
        for f in mine:
            if f.rule == "abs_limit":
                out.append(Cause("AT_ABS_LIMIT", (key,),
                                 f"절대 한계({_limit_source_text(f)})에 붙었습니다 — 모델·데이터가 값을 한계로 밀고 있습니다",
                                 f"절대 한계 {SIDE_KO.get(f.side, '')}에 붙음"))
        for a, b, r in facts.correlated:
            if key in (a, b):
                other = b if key == a else a
                out.append(Cause("COLLINEAR", (key, other),
                                 f"{key}는 {other}와 함께 움직입니다(상관 {r:.2f}, 추정) — 둘 중 하나를 고정하면 정해질 수 있습니다",
                                 f"{key}는 {other}와 함께 움직임(추정)"))
        if key in facts.flat_keys:
            out.append(Cause("NOT_IDENTIFIED", (key,),
                             f"{key}를 바꿔도 목적함수 값이 거의 변하지 않습니다(추정) — 이 데이터로는 정해지지 않습니다",
                             f"{key}는 이 데이터로 정해지지 않음(추정)"))
        for flag, part in MODEL_FORM_FLAGS.items():
            if flag in flags:
                out.append(Cause("MODEL_FORM", (key,),
                                 f"곡선 {part} 불일치 — 모델 형식(경화·파손)이 데이터와 맞지 않아 값이 대신 보상하고 있을 수 있습니다",
                                 f"곡선 {part} 불일치(모델 형식)"))
        if key in ratios:
            r = ratios[key]
            out.append(Cause("INPUT_SCALE", (key,),
                             f"초기점 지표비 ×{r:.3g} — 시험 데이터 단위·형상·지그 입력을 먼저 확인하세요",
                             f"초기점 지표비 ×{r:.3g}(입력 확인)"))
        for f in mine:
            if f.rule == "relation":
                out.append(Cause("RELATION", (key,), f"{f.relation} 위반", f"{f.relation} 위반"))
    rank = {c: i for i, c in enumerate(CAUSE_ORDER)}
    out.sort(key=lambda c: (c.keys[0], rank.get(c.code, 99)))
    return replace(verdict, causes=tuple(out))


# ---------------------------------------------------------------- 문구

def fmt(x: float | None) -> str:
    return "" if x is None else f"{x:g}"


def finding_text(f: Finding, label: str = "") -> str:
    """판정 하나의 설명(원인 제외)."""
    unit = f" {f.unit}" if f.unit and f.unit != "-" else ""
    lab = label or f.family_id
    shown = fmt(f.ratio_value()) if f.ratio_to else fmt(f.value)
    head = f"{f.key} = {fmt(f.value)}{unit}" + (f" (÷ {f.ratio_to} = {shown})" if f.ratio_to else "")
    lunit = "" if f.ratio_to else unit
    layer = LAYER_KO.get(f.limit_layer, f.limit_layer)
    if f.rule == "limit" and f.limit:
        reason = f", 이유: {f.limit_reason}" if f.limit_reason else ""
        return (f"{head} — {lab} 물리 한계 {fmt(f.limit[0])}~{fmt(f.limit[1])}{lunit} 밖"
                f"({layer}, 출처 {', '.join(f.limit_src)}{reason}{limit_mark(f)}): {GRADE_KO[f.grade]}.")
    if f.rule == "range" and f.range:
        if f.grade == Grade.OK:
            return f"{head} — {lab} 범위 {fmt(f.range[0])}~{fmt(f.range[1])}{lunit} 안: {GRADE_KO[f.grade]}."
        lim = f"(한계 {fmt(f.limit[0])}~{fmt(f.limit[1])} 안{limit_mark(f)})" if f.limit else ""
        return f"{head} — {lab} 일반 범위 {fmt(f.range[0])}~{fmt(f.range[1])}{lunit} 밖{lim}: {GRADE_KO[f.grade]}."
    if f.rule == "box":
        return f"{head} — 탐색 범위 {SIDE_KO.get(f.side, '')}에 붙음: {GRADE_KO[f.grade]}."
    if f.rule == "abs_limit":
        return f"{head} — 절대 한계({_limit_source_text(f)}) {SIDE_KO.get(f.side, '')}에 붙음: {GRADE_KO[f.grade]}."
    if f.rule == "relation":
        return f"{head} — 관계식 {f.relation} 위반(출처 {', '.join(f.limit_src)}): {GRADE_KO[f.grade]}."
    return f"{head}: {GRADE_KO[f.grade]}."


# 볼이 띄엄띄엄 있는 층을 낮춘 E로 넣은 솔더: 막기만 하지 않고 맞는 모델을 알려 준다
_BALL_HINT = (f"볼이 띄엄띄엄 있는 층이면 재료 모델을 '{MODE_KO[BALL_LAYER]}'로 두고 솔더 본래 값과 채움 비율을 넣으세요.")


def model_hint(f: Finding) -> str:
    """한계 아래로 낮춘 솔더의 E·ρ에 붙이는 안내, 해당 없으면 ""."""
    low = f.rule == "limit" and f.side == "lower" and f.key.partition(".")[2] in ("static_e", "rho")
    return _BALL_HINT if low and f.family_id == "metal.solder" else ""


_RULE_ORDER = ("limit", "abs_limit", "box", "relation", "range")


def key_message(verdict: Verdict, key: str) -> str:
    """키 하나의 한 줄 메시지: 가장 나쁜 판정 설명 + "원인 후보: a · b."(있을 때)."""
    mine = [f for f in verdict.findings if f.key == key]
    if not mine:
        return ""
    top = max(mine, key=lambda f: (grade_rank(f.grade), -_RULE_ORDER.index(f.rule) if f.rule in _RULE_ORDER else -9))
    text = finding_text(top, verdict.label(top.family_id))
    shorts = [c.short or c.text for c in verdict.causes if c.keys and c.keys[0] == key]
    if shorts:
        text = text[:-1] if text.endswith(".") else text
        text += ". 원인 후보: " + " · ".join(shorts) + "."
    hint = model_hint(top)
    return f"{text} {hint}" if hint else text


def verdict_lines(verdict: Verdict, minimum: Grade = Grade.CAUTION) -> list[str]:
    """주의 이상 키마다 한 줄(키 순)."""
    return [key_message(verdict, k) for k, g in sorted(verdict.key_grades().items())
            if grade_rank(g) >= grade_rank(minimum)]


def causes_for(verdict: Verdict, key: str) -> list[Cause]:
    return [c for c in verdict.causes if c.keys and c.keys[0] == key]


# ---------------------------------------------------------------- 저장 형(§5.5)

@dataclass(frozen=True, slots=True)
class PlausibilityRecord:
    """`<result_dir>/plausibility.json`(worker, 계획 근거). 원인은 저장하지 않는다."""
    stage_id: str
    worst: Grade
    plan_lock: str
    lock_mode: str
    catalog_fingerprint: str = ""
    temperature: str = "room"
    findings: tuple[Finding, ...] = ()
    unclassified: tuple[str, ...] = ()
    unchecked: tuple[str, ...] = ()
    schema: int = 1
    basis: str = "plan"
    labels: tuple[tuple[str, str], ...] = field(default=())

    def verdict(self) -> Verdict:
        return Verdict(self.worst, self.findings, self.unclassified, self.unchecked, (), self.basis,
                       self.catalog_fingerprint, self.temperature, self.labels)


def record_of(stage_id: str, verdict: Verdict, plan_lock: str) -> PlausibilityRecord:
    return PlausibilityRecord(stage_id, verdict.worst, plan_lock, lock_mode(verdict, plan_lock),
                              verdict.catalog_fingerprint, verdict.temperature, verdict.findings,
                              verdict.unclassified, verdict.unchecked, 1, verdict.basis, verdict.labels)

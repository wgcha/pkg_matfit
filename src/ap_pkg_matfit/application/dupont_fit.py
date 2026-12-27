"""테이프 고속(듀폰 지그)의 노멀·전단 케이스의 변수 판정과 초기값 추정(계약 stage28-tape-impact §8.5·§9, stage30-tape-shear §6·§7).

`tape_fit`과 같은 모양의 서비스라 변수 고르기 창·추정 창·[변수 추천]이 시험만 보고 골라 쓴다. 계산은 빠른 계산기
(`dupont_identify`)만 쓴다: 판정은 케이스마다 0.1 s, 추정은 1~3 s. 아무것도 쓰지 않는다.

- 확정값을 받는 단계(`rated`)는 고속 강도 기울기와 고속 파괴에너지를, 받지 않는 단계(정적 시험 대신 저속 케이스)는 속도 항 없이
  수직 강도와 파괴에너지 I을 본다.
- 추정은 재료 표가 정한다: 수직 강도와 파괴에너지 I이 있으면 고정하고 고속 값 둘을, 하나라도 비어 있으면 가장 느린 속도의 케이스로 그
  둘을 찾는다. 비어 있는 기준 속도도 함께 제안한다. 한 속도 카드(`estimate_speed`)는 표의 값과 상관없이 그 속도의 케이스로 정적 두
  값만, 정적 시험이 없는 속도 항까지(`estimate_rates`)는 네 값과 기준 속도를 한 번에 찾는다(§9.1).
- 두 방향은 흐름이 같고 다른 것(재료 값의 이름, 계산기, 이름표)은 `FitSide` 한 줄에 모은다: 노멀 `DupontFit`, 전단 `ShearFit`.
- 전단의 빈 기준 속도(`coh_edot_s`·`coh_edot_g2`)는 솔버가 모드 I의 값을 대신 쓴다. 추정은 대신 쓰는 값을 쓰지 않고 늘 자기 칸을
  채운다: 그래야 노멀의 추정이 모드 I의 기준 속도를 바꿔도 전단 값의 뜻이 바뀌지 않는다. 판정만 솔버처럼 대신 쓰는 값으로 본다.
- 속도가 오를 때 파괴 에너지는 커지기도 줄기도 하므로 어느 쪽이든 그대로 제안한다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any

import numpy as np

from ap_pkg_matfit.domain import dupont_case, dupont_shear_case
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.dupont_calc import ImpactCase, ImpactCurve
from ap_pkg_matfit.domain.dupont_identify import (
    NORMAL_READING, RATED, STATIC, ImpactEstimate, ImpactJudgement, Reading, estimate, judge, speed_levels,
)
from ap_pkg_matfit.domain.dupont_shear_calc import ShearCase
from ap_pkg_matfit.domain.dupont_spec import DupontSpec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.domain.tape_plan import ArmElastic
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC, TestKind

from .project_service import dataset_meta_path, load_observation
from .recipe_combos import specimen_package
from .speed_plan import SpeedChoice, default_speed, first_choice, same_speed, saved_stages, speed_choices, static_base
from .speed_scope import REFERENCE_RATES
from .tape_fit import (
    LABELS, PARAM_OF, SPREAD, TOO_FAR, CaseSenses, KeyNote, StartValue, TapeEstimate, case_curve, ready_cases,
)
from .tape_impact_recipes import TAPE_IMPACT_LINK, TapeImpactRecipeLink
from .tape_shear_recipes import TAPE_SHEAR_LINK

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.specimens import CaseSpec

    from .project_service import ProjectManifest, ProjectService
    from .recipe_links import LinkEnv, RecipeLinkService

FRAME, SHEAR_FRAME = "frame", "shear"
_SPEED_OF = {"strength_rate": "edot_strength", "energy_inf": "edot_energy"}      # 고속 값 → 함께 있어야 하는 기준 속도
_ENERGIES = ("energy", "energy_inf")
REFERENCE_RATE = 2.0                   # 비어 있는 기준 속도의 출발값 1/s(정적 시험의 속도 수준)
EMPTY = "값이나 기준 속도가 비어 있어 판정하지 못함. 시편 설계 탭의 [초기값 추정]으로 먼저 넣으세요"
ROUGH = "해석과 속도를 정하는 시점이 다를 수 있어 어림값입니다. 피팅의 시작값으로만 쓰세요"
OVERWRITES = "정적 시험(DCB·ENF)으로 정한 값이 있으면 이 속도의 값으로 바뀝니다. 두 값을 모두 쓰려면 속도 항까지를 고르세요"
BARELY = f"{LABELS['coh_t0']}에 닿지 않는 테이프와 하중이 거의 같아 실제 값이 더 클 수 있습니다. 팁의 속도나 질량을 올리세요"
INTACT = "테이프가 떨어진 케이스가 없어 값이 부정확할 수 있습니다. 팁의 속도나 질량을 올리세요"
_WORDS = (("고속 파괴 에너지", "energy_inf"), ("파괴 에너지", "energy"), ("최대 응력", "strength"), ("고속 강도 기울기", "strength_rate"))
_NEEDS = {"static_e": "탄성계수가", "nu": "푸아송비가", "rho": "밀도가"}
_TAPE_NEEDS = {**_NEEDS, "coh_t0": "수직 강도가", "coh_s0": "전단 강도가", "coh_g1c": "파괴에너지 I이",
               "coh_g2c": "파괴에너지 II가", "coh_edot_t": "강도의 기준 변형률 속도가",
               "coh_edot_g1": "파괴에너지의 기준 변형률 속도가"}


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


@dataclass(frozen=True, slots=True)
class FitSide:
    """한 방향의 시험에서 다른 것. 맞추는 순서와 메모의 짜임은 두 방향이 같다."""
    kind: str                          # 시편 종류(`tape_fit.PARAM_OF`)
    link: TapeImpactRecipeLink
    reading: Reading                   # 계산기와 견주는 방법
    offset_note: Callable[[DupontSpec], str]
    flat: str                          # 평탄 비율의 재료 파라미터
    empty: str                         # 정적 두 값을 부르는 말(뒤에 "비어 있어")
    slow_note: str = ""                # 저속 케이스로 찾은 정적 값의 한계({rate} = 그때의 테이프 속도)

    @property
    def test(self) -> TestKind:
        return self.link.layout.test

    @property
    def params(self) -> Mapping[str, str]:
        """계산기의 계수 이름 → 재료 파라미터."""
        return PARAM_OF[self.kind]

    @property
    def speeds(self) -> dict[str, str]:
        """기준 속도의 계산기 이름 → 재료 파라미터(이 방향의 자기 칸)."""
        return {speed: REFERENCE_RATES[self.params[name]][0] for name, speed in _SPEED_OF.items()}

    @property
    def rates(self) -> frozenset[str]:
        """이 방향의 속도 값: 고속 값 둘과 그 기준 속도 둘의 재료 파라미터."""
        return frozenset((*(self.params[name] for name in RATED), *self.speeds.values()))

    def label(self, name: str) -> str:
        return LABELS[self.params[name]]


NORMAL = FitSide(FRAME, TAPE_IMPACT_LINK, NORMAL_READING, dupont_case.offset_note, "coh_fg1", "수직 강도나 파괴에너지 I이")
SHEAR = FitSide(SHEAR_FRAME, TAPE_SHEAR_LINK, dupont_shear_case.SHEAR_READING, dupont_shear_case.offset_note, "coh_fg2",
                "전단 강도나 파괴에너지 II가",
                "이 정적 값은 테이프 속도 약 {rate:,.0f} /s 이하에서 같다고 본 값입니다. 더 느린 속도의 값은 정적 시험(ENF)으로 찾으세요")
SIDES: Mapping[str, FitSide] = {s.kind: s for s in (NORMAL, SHEAR)}


@dataclass(frozen=True, slots=True)
class FrameCase:
    """추정에 넣는 케이스 하나. 값이 같으면 같은 것이라 화면은 계산하는 동안 무엇이 바뀌었는지 이것을 견주어 안다."""
    case_id: str
    material: str
    impact: ImpactCase | ShearCase
    law: ModeLaw                       # 그 방향의 지금 재료 값(비어 있는 값은 0·None)
    curve: tuple[bytes, bytes]
    remark: str = ""                   # 팁이나 시편이 가운데에서 벗어났을 때의 안내
    kind: str = FRAME

    @property
    def keys(self) -> tuple[str, ...]:
        """맞출 계수: 정적 값이 둘 다 있으면 고속 값, 아니면 정적 값."""
        return RATED if self.law.strength > 0 and self.law.energy > 0 else STATIC


# ---------------------------------------------------------------- 재료 값 → 계산기 입력

def empty_value_text(frame: TapeFrame, key: str) -> str | None:
    """시편 재료의 빈 기준값 `<재료>.<이름>`을 채우라는 글. 이 시편이 꼭 필요로 하는 값이 아니면 None."""
    material, _, name = key.partition(".")
    for who, own, names in (("테이프", frame.tape_material, _TAPE_NEEDS), ("창판", frame.panel_material, _NEEDS)):
        if material == own and name in names:
            return f"{who} 재료의 {names[name]} 비어 있습니다 — 시편 설계 탭에서 넣으세요"
    return None


def _value(values: Mapping[str, float], frame: TapeFrame, material: str, *names: str) -> float:
    """처음으로 있는 값. 모두 비어 있으면 마지막 이름을 채우라는 INVALID_INPUT."""
    for name in names:
        if f"{material}.{name}" in values:
            return float(values[f"{material}.{name}"])
    key = f"{material}.{names[-1]}"
    raise _invalid(empty_value_text(frame, key) or f"재료 값 {key}이(가) 비어 있습니다")


def _modulus(values: Mapping[str, float], frame: TapeFrame, side: FitSide) -> float:
    """그 방향의 강성. 빈 전단 강성은 재료 모델과 같은 규칙(수직/(2(1+ν)))."""
    m = frame.tape_material
    if side is SHEAR and f"{m}.coh_g" in values:
        return float(values[f"{m}.coh_g"])
    modulus = _value(values, frame, m, "coh_e", "dynamic_e", "static_e")
    return modulus / (2.0 * (1.0 + _value(values, frame, m, "nu"))) if side is SHEAR else modulus


def _law(values: Mapping[str, float], frame: TapeFrame, side: FitSide = NORMAL) -> ModeLaw:
    """그 방향의 법칙. 비어 있는 강도·에너지·속도 값은 0(고속 파괴에너지는 None)으로 둔다."""
    m, names, speeds = frame.tape_material, side.params, side.speeds

    def of(name: str) -> float:
        return float(values.get(f"{m}.{name}", 0.0))
    inf = values.get(f"{m}.{names['energy_inf']}")
    return ModeLaw(_modulus(values, frame, side), of(names["strength"]), of(names["energy"]), of(side.flat),
                   of(names["strength_rate"]), of(speeds["edot_strength"]), None if inf is None else float(inf),
                   of(speeds["edot_energy"]))


def solver_values(values: Mapping[str, float], frame: TapeFrame, side: FitSide) -> dict[str, float]:
    """빈 기준 속도에 솔버가 대신 쓰는 값(전단은 모드 I의 값)을 넣은 재료 값."""
    out, m = dict(values), frame.tape_material
    for name in RATED:
        own, *others = REFERENCE_RATES[side.params[name]]
        for other in others:
            if f"{m}.{own}" not in out and f"{m}.{other}" in out:
                out[f"{m}.{own}"] = out[f"{m}.{other}"]
    return out


def _impact(case: CaseSpec, frame: TapeFrame, spec: DupontSpec, values: Mapping[str, float], side: FitSide
            ) -> ImpactCase | ShearCase:
    load, m = dict(case.load), frame.panel_material
    panel = ArmElastic(_value(values, frame, m, "dynamic_e", "static_e"), _value(values, frame, m, "nu"),
                       _value(values, frame, m, "rho"))
    empty = [what for name, what in (("velocity", "팁의 속도"), ("mass", "팁의 질량"), ("end_time", "종료 시간"))
             if not load.get(name, 0.0) > 0]
    if empty:
        raise _invalid(f"케이스 {case.case_id}의 {'·'.join(empty)} 값이 없습니다 — 2번 {side.test.model_tab_label} 탭의 케이스별 "
                       "하중에서 넣으세요")
    at = load["velocity"], load["mass"], load["end_time"]
    if side is NORMAL:
        return dupont_case.case_of(frame, spec, panel, *at)
    for name in STATIC:                                      # 전단 계산에는 벌어지는 쪽의 법칙도 들어간다
        _value(values, frame, frame.tape_material, NORMAL.params[name])
    return dupont_shear_case.case_of(frame, spec, panel, _law(values, frame), *at)


def frame_case(case: CaseSpec, frame: TapeFrame, spec: DupontSpec, values: Mapping[str, float], t: np.ndarray, f: np.ndarray,
               side: FitSide = NORMAL) -> FrameCase:
    """시편·시험 조건과 재료 값, 측정한 하중–시간(float64) → 추정에 넣는 케이스."""
    return FrameCase(case.case_id, frame.tape_material, _impact(case, frame, spec, values, side), _law(values, frame, side),
                     (t.tobytes(), f.tobytes()), side.offset_note(spec), side.kind)


# ---------------------------------------------------------------- 계산(기억해 둔다)

@lru_cache(maxsize=256)
def _curve(kind: str, case: ImpactCase | ShearCase, law: ModeLaw, rated: bool) -> ImpactCurve:
    return SIDES[kind].reading.simulate(case, law, rated=rated)


@lru_cache(maxsize=256)
def _judged(kind: str, case: ImpactCase | ShearCase, law: ModeLaw, rated: bool) -> ImpactJudgement:
    return judge(case, law, rated=rated, how=SIDES[kind].reading)


@lru_cache(maxsize=64)
def _estimated(kind: str, case: ImpactCase | ShearCase, law: ModeLaw, curve: tuple[bytes, bytes], keys: tuple[str, ...]
               ) -> ImpactEstimate:
    t, f = (np.frombuffer(b) for b in curve)
    return estimate(case, law, t, f, keys, how=SIDES[kind].reading)


_CLEAR: dict[tuple[object, ...], bool] = {}                 # (데이터셋, 하중) → `reads_both`. 데이터셋 ID는 내용의 해시다


def clear_curves(projects: ProjectService) -> Callable[[str], bool]:
    """케이스의 곡선 하나로 한 속도 카드의 두 값을 모두 정할 수 있는가(`speed_plan.default_speed`의 `clear`). 화면이 자주 부르므로 추정하지
    않고 곡선의 모양만 본다(`dupont_shear_case.reads_both`). 전단 케이스만 보고 다른 시험은 늘 거짓이라, 그 처음 속도는 가장 빠른 것이다."""
    def clear(case_id: str) -> bool:
        case = projects.load().case(case_id)
        if case is None or case.test_id != TAPE_SHEAR.test_id or case.dataset_id is None:
            return False
        load = dict(case.load)
        at = load.get("velocity", 0.0), load.get("mass", 0.0), load.get("end_time", 0.0)
        if (key := (case.dataset_id, *at)) not in _CLEAR:
            try:
                _CLEAR[key] = min(at) > 0 and dupont_shear_case.reads_both(*case_curve(projects, case, AxisKind.TIME, "하중–시간"), *at)
            except (MatfitError, ValueError, OSError):       # 읽지 못하는 데이터는 그 케이스를 쓸 때 알린다
                return False
        return _CLEAR[key]
    return clear


def _filled(case: FrameCase) -> ModeLaw:
    """추정에 넣는 법칙: 비어 있는 기준 속도는 제안할 값으로, 정적 값을 맞출 때는 그 자리만 채운다."""
    law = case.law
    if case.keys == STATIC:
        law = ModeLaw(law.modulus, 1.0, 1.0, law.fg)
    return replace(law, **{speed: REFERENCE_RATE for speed in _SPEED_OF.values() if not getattr(law, speed) > 0})


def _words(text: str, side: FitSide) -> str:
    """판정의 글을 재료 표의 이름으로(앞에 붙은 "이름: "은 뺀다)."""
    text = text.partition(": ")[2]
    for old, name in _WORDS:
        text = text.replace(old, side.label(name))
    return text


def _key_notes(material: str, side: FitSide, rated: bool, found: ImpactJudgement | None) -> tuple[KeyNote, ...]:
    """변수마다의 판정. 고속 값이나 그 기준 속도가 비어 있으면 판정하지 않고 채우라고만 알린다."""
    levels, why = (dict(found.levels), dict(found.notes)) if found is not None else ({}, {})
    status = {s.name: s.status for s in found.senses} if found is not None else {}
    out = []
    for name in RATED if rated else STATIC:
        key = f"{material}.{side.params[name]}"
        if name not in levels:
            out.append(KeyNote(key, status="empty", caution=EMPTY))
        elif levels[name] == "no":
            out.append(KeyNote(key, _words(why[name], side), "weak" if status[name] == "fit" else status[name]))
        else:
            out.append(KeyNote(key, caution=_words(why[name], side) if levels[name] == "caution" else ""))
    return tuple(out)


def _has_rated(law: ModeLaw) -> bool:
    return any(getattr(law, name) and getattr(law, speed) > 0 for name, speed in _SPEED_OF.items())


def is_rated(key: str) -> bool:
    """앞 단계의 확정값을 받는 단계에서 찾는 고속 값인가."""
    return key.partition(".")[2] in {side.params[name] for side in SIDES.values() for name in RATED}


# ---------------------------------------------------------------- 속도 수준

def speed_text(rates: Iterable[float | None]) -> str:
    """고속 값을 맞추는 케이스들의 테이프 속도가 한 수준뿐이면 경고 글, 아니면 ""."""
    known = [r for r in rates if r is not None]
    if speed_levels(known) != 1:
        return ""
    about = float(f"{math.exp(sum(map(math.log, known)) / len(known)):.2g}")
    return (f"이 값은 이 속도(약 {about:,.0f} /s)에서만 맞는 것이 확인됩니다. 다른 속도의 케이스를 하나 더 피팅하거나 검증 역할로 "
            "넣으세요")


def speed_note(found: Iterable[CaseSenses]) -> str:
    """`speed_text`를 판정 결과로."""
    return speed_text(c.rate for c in found if not c.error)


# ---------------------------------------------------------------- 서비스

class DupontFit:
    """노멀(두께 방향) 시험의 판정과 추정."""
    side = NORMAL

    def __init__(self, projects: ProjectService, links: RecipeLinkService) -> None:
        self._projects = projects
        self._links = links

    def coupon_kinds(self, case_ids: Iterable[str] | None = None) -> dict[str, str]:
        """테이프 고속 케이스 → 시편 종류("frame"·"shear"). None = 프로젝트의 모든 케이스. 계산 없이 바로 나온다."""
        m = self._projects.load()
        want = None if case_ids is None else set(case_ids)
        out: dict[str, str] = {}
        for c in m.cases:
            if c.test_id == self.side.test.test_id and (want is None or c.case_id in want):
                pkg = m.package(specimen_package(m, c) or "")
                if pkg is not None and pkg.frame is not None:
                    out[c.case_id] = self.side.kind
        return out

    def checks(self) -> tuple[str, ...]:
        """검증 역할 케이스: 고속 단계가 있는 계획은 이 케이스들도 풀어 비교하므로 속도 수준에 함께 센다."""
        return tuple(c.case_id for c in self._projects.load().cases if c.test_id == self.side.test.test_id and c.role != "fit")

    def judge(self, case_ids: Sequence[str], values: Mapping[str, float] | None = None, *, rated: bool = True
              ) -> tuple[CaseSenses, ...]:
        """케이스마다 이 재료 값에서 변수의 판정과 테이프 속도. `rated` = 앞 단계의 확정값을 받는 단계인가. 확정·재료 값이 없는
        케이스는 이유(`error`)만 남긴다."""
        env = self._links.env()
        base, side = env.project.baseline.as_dict() if values is None else values, self.side
        out = []
        for cid in dict.fromkeys(case_ids):
            case = env.project.case(cid)
            if case is None or case.test_id != self.side.test.test_id:
                continue
            try:
                recipe = _recipe(env, case, side)
                frame = recipe.package.frame
                impact, law = _impact(case, frame, recipe.spec, base, side), _law(solver_values(base, frame, side), frame, side)
                for name in STATIC:
                    _value(base, frame, frame.tape_material, side.params[name])      # 비어 있으면 채우라는 오류
                found = _judged(side.kind, impact, law, rated) if not rated or _has_rated(law) else None
            except MatfitError as e:
                out.append(CaseSenses(cid, error=e.message))
            else:
                out.append(CaseSenses(cid, side.kind, frame.tape_material, rate=found.curve.rate if found is not None else None,
                                      remark=side.offset_note(recipe.spec),
                                      notes=_key_notes(frame.tape_material, side, rated, found)))
        return tuple(out)

    def coupon_cases(self, package: PackageSpec, values: Mapping[str, float]) -> tuple[FrameCase, ...]:
        """화면의 시편과 재료 값(저장 전 값 포함)으로 추정에 넣을 케이스. 추정할 수 없으면 이유를 담은 INVALID_INPUT."""
        env = self._links.env()
        return tuple(self._fit_case(env, c, values)
                     for c in ready_cases(env, self.side.link, package, self.side.test.model_tab_label, "하중–시간"))

    def fit_cases(self, case_ids: Sequence[str], lost: dict[str, str] | None = None) -> tuple[FrameCase, ...]:
        """저장된 재료 값으로 추정에 넣을 케이스(에이전트). 창처럼 피팅 역할만 쓰고, 확정·데이터가 없는 케이스는 뺀다(`lost`를 주면 뺀
        케이스와 까닭을 넣는다)."""
        env = self._links.env()
        base, out = env.project.baseline.as_dict(), []
        for cid in dict.fromkeys(case_ids):
            case = env.project.case(cid)
            if case is None or case.test_id != self.side.test.test_id or case.role != "fit":
                continue
            try:
                out.append(self._fit_case(env, case, base))
            except MatfitError as e:
                if lost is not None:
                    lost[cid] = e.message
        return tuple(out)

    def _fit_case(self, env: Any, case: CaseSpec, values: Mapping[str, float]) -> FrameCase:
        recipe = _recipe(env, case, self.side)
        t, f = case_curve(self._projects, case, AxisKind.TIME, "하중–시간")
        return frame_case(case, recipe.package.frame, recipe.spec, values, t, f, self.side)

    def has_static(self) -> bool:
        """데이터가 있고 이 방향의 값을 정할 수 있는 시편의 테이프 정적 피팅 케이스가 프로젝트에 있는가(정적 값은 그 시험으로 정한다)."""
        m = self._projects.load()
        return any(c.test_id == TAPE_STATIC.test_id and c.role == "fit" and c.dataset_id and static_base(m, c, self.side.test)
                   for c in m.cases)

    def speed_choices(self, cases: Sequence[FrameCase]) -> tuple[tuple[SpeedChoice, ...], SpeedChoice]:
        """([초기값 추정] 창에서 고를 수 있는 것, 처음 고르는 것). 이 케이스들로 만든 4번 탭과 같은 목록이고, 처음은 저장된 계획을
        따른다(`speed_plan.first_choice`)."""
        m, own, test = self._projects.load(), {c.case_id for c in cases}, self.side.test.test_id
        choices = speed_choices(replace(m, cases=tuple(c for c in m.cases if c.test_id != test or c.case_id in own)), test)
        return choices, first_choice(choices, saved_stages(self._projects.recipe_texts()), m, test, clear=clear_curves(self._projects))

    def estimate_for(self, choice: SpeedChoice, cases: Sequence[FrameCase], stopped: Callable[[], bool] = lambda: False
                     ) -> TapeEstimate:
        """고른 것에 맞는 추정: 한 속도 카드, 정적 시험이 없는 속도 항까지, 정적 시험 위의 속도 항."""
        if choice.group is not None:
            found = self.estimate_speed([c for c in cases if c.case_id in choice.group.case_ids], stopped)
            return replace(found, notes=(*found.notes, OVERWRITES)) if found.values and self.has_static() else found
        return (self.estimate if self.has_static() else self.estimate_rates)(cases, stopped)

    def estimate_keys(self, keys: Iterable[str], cases: Sequence[FrameCase]) -> TapeEstimate:
        """이 변수들(`<재료>.<이름>`)의 시작값. 정적 값만 물으면 창의 한 속도 카드와 같은 값(고를 속도가 여럿이면 창이 처음 고르는 것, 그것이
        속도 항까지면 `default_speed`의 속도), 고속 값도 물으면 창의 속도 항까지와 같은 값이다(창이 막은 때는 그 까닭을 메모에)."""
        names, params = {k.partition(".")[2] for k in keys}, self.side.params
        choices, first = self.speed_choices(cases)
        if not names & {params[n] for n in STATIC} or names & {params[n] for n in RATED}:
            found = self.estimate_for(choices[-1], cases)
            return found if choices[-1].enabled else replace(found, notes=(*found.notes, f"고속 값: {choices[-1].reason}"))
        if first.group is None:
            fastest = default_speed([c.group for c in choices if c.group is not None], clear_curves(self._projects))
            first = next(c for c in choices if c.group == fastest)
        return self.estimate_for(first, cases)

    @staticmethod
    def estimate(cases: Sequence[FrameCase], stopped: Callable[[], bool] = lambda: False) -> TapeEstimate:
        """케이스마다 추정해 재료 값마다 하나로 모은다. 정적 값이 비어 있으면 가장 느린 속도의 케이스만 쓴다. `stopped()`가 참이면 남은
        케이스를 건너뛴다(결과를 버릴 때)."""
        slow = _slowest([c for c in cases if c.keys == STATIC])
        found, failed = _found(slow or cases, stopped)
        values, spreads = _merged(found)
        return TapeEstimate((*values, *_reference_rates(found)), (*_notes(found, slow, len(cases)), *spreads), failed)

    @staticmethod
    def estimate_speed(cases: Sequence[FrameCase], stopped: Callable[[], bool] = lambda: False) -> TapeEstimate:
        """한 속도 카드의 시작값: 이 케이스들(같은 속도)로 속도에 따른 변화 없이 정적 두 값을 찾는다. 표에 값이 있어도 새로 찾는다."""
        found, failed = _found([_emptied(c) for c in cases], stopped)
        values, spreads = _merged(found)
        notes = (f"{_names(found)}의 곡선만으로 속도에 따른 변화 없이 두 값을 찾았습니다. 다른 속도에서는 맞지 않을 수 있습니다",
                 *spreads, *_remarks(found)) if found else ()
        return TapeEstimate(values, notes, failed)

    @staticmethod
    def estimate_rates(cases: Sequence[FrameCase], stopped: Callable[[], bool] = lambda: False) -> TapeEstimate:
        """속도 항까지의 시작값(정적 시험이 없을 때): 가장 느린 속도의 케이스로 정적 두 값과 기준 속도를 찾고, 그 값에 고정해 나머지
        케이스로 고속 두 값을 찾는다. 표에 값이 있어도 새로 찾는다."""
        slow = _slowest(cases)
        base, failed = _found([_emptied(c) for c in slow], stopped)
        if not base:
            return TapeEstimate((), (), failed)
        values, spreads = _merged(base)
        side, slowest = _side(base), _slow_rate(base)
        rate, got = slowest or REFERENCE_RATE, {v.key.partition(".")[2]: v.value for v in values}
        known = {**{name: got[side.params[name]] for name in STATIC}, **{speed: rate for speed in side.speeds}}
        fast, lost = _found([replace(c, law=replace(c.law, **known)) for c in cases if c not in slow], stopped)
        rated, more = _merged(fast)
        rates = tuple(StartValue(f"{base[0][0].material}.{key}", rate, "", (), suggested=True,
                                 remark="정적 값을 찾은 케이스의 테이프 속도") for key in side.speeds.values())
        notes = [f"{_names(base)}의 곡선에서 {side.label('strength')}와 {side.label('energy')}, 기준 속도를 찾았습니다"
                 + (f". 그 값에 고정하고 {_names(fast)}의 곡선에서 고속 값을 찾았습니다" if fast else ""), *_slow_limit(side, slowest)]
        if text := speed_text(e.judgement.curve.rate for _c, e in fast):
            notes.append(text)
        return TapeEstimate((*values, *rates, *rated), (*notes, *spreads, *more, *_remarks([*base, *fast])), (*failed, *lost))

    @classmethod
    def law_issue(cls, cases: Sequence[FrameCase], values: Mapping[str, float], frame: TapeFrame) -> str:
        """이 재료 값의 법칙이 이 테이프 두께와 케이스의 속도에서 성립하지 않으면 이유. 비어 있는 값이 있으면 ""."""
        try:
            law = _law(solver_values(values, frame, cls.side), frame, cls.side)
        except MatfitError:
            return ""
        if not (law.strength > 0 and law.energy > 0):
            return ""
        why = law.issue(float(frame.tape_thickness_mm))
        for c in cases if not why else ():
            try:
                _curve(cls.side.kind, c.impact, law, True)
            except MatfitError as e:
                return e.message
        return why


class ShearFit(DupontFit):
    """전단 시험의 판정과 추정: 모드 II의 네 값과 그 기준 속도 둘."""
    side = SHEAR


def _recipe(env: Any, case: CaseSpec, side: FitSide) -> Any:
    pair = side.link.linked(case)
    if pair is None:
        raise _invalid("확정한 시험 레시피가 없습니다")
    return side.link.load(env.files, *pair, check_files=False)


def _side(found: Sequence[tuple[FrameCase, ImpactEstimate]]) -> FitSide:
    return SIDES[found[0][0].kind]


def _emptied(case: FrameCase) -> FrameCase:
    """정적 두 값을 비운 케이스: 추정이 그 둘을 찾는다."""
    return replace(case, law=replace(case.law, strength=0.0, energy=0.0))


def _slowest(cases: Sequence[FrameCase]) -> Sequence[FrameCase]:
    """가장 느린 케이스와 속도가 같은(`SAME_SPEED`배 안) 케이스들."""
    slowest = min((c.impact.velocity_mm_s for c in cases), default=0.0)
    return [c for c in cases if same_speed(c.impact.velocity_mm_s, slowest)]


def _found(cases: Iterable[FrameCase], stopped: Callable[[], bool]
           ) -> tuple[list[tuple[FrameCase, ImpactEstimate]], tuple[str, ...]]:
    """(케이스마다의 추정, 추정하지 못한 케이스와 이유)."""
    found, failed = [], []
    for c in cases:
        if stopped():
            break
        try:
            found.append((c, _estimated(c.kind, c.impact, _filled(c), c.curve, c.keys)))
        except MatfitError as e:
            failed.append(f"{c.case_id}: {e.message}")
    return found, tuple(failed)


def base_rates(env: LinkEnv, cases: Iterable[CaseSpec], side: FitSide = NORMAL) -> dict[str, float]:
    """이 케이스들로 정적 두 값을 찾는 단계의 기준 속도(`RecipeLink.base_rates`): 곡선에서 어림한 테이프 속도. 데이터가 없거나 어림할 수
    없으면 빈 것."""
    base, own = env.project.baseline.as_dict(), []
    for case in cases:
        if case.dataset_id is None or side.link.linked(case) is None:
            continue
        try:
            recipe, target = _recipe(env, case, side), load_observation(env.files, dataset_meta_path(case.dataset_id)).target
            if target.x_kind == AxisKind.TIME:
                own.append(_emptied(frame_case(case, recipe.package.frame, recipe.spec, base, np.asarray(target.x, dtype=np.float64),
                                               np.asarray(target.y, dtype=np.float64), side)))
        except MatfitError:
            continue
    found, _failed = _found(_slowest(own), lambda: False)
    rate = _slow_rate(found)
    return {} if rate is None else {f"{found[0][0].material}.{key}": rate for key in side.speeds.values()}


def _barely_yields(case: FrameCase, found: ImpactEstimate) -> bool:
    """맞춘 곡선이 강도에 닿지 않는 테이프의 곡선과 맞춤 오차 안에서 같은가. 그러면 실제 강도가 얼마나 더 큰지 알 수 없다."""
    def unbroken(law: ModeLaw) -> ModeLaw:                   # 속도를 더한 강도에 닿을 수 없다: 재료 표의 기준 속도가 높으면 그 아래에서 닿으므로 쓰지 않는다
        return replace(law, strength_rate=100 * law.strength, edot_strength=REFERENCE_RATE)
    impact, seen = case.impact, SIDES[case.kind].reading.seen
    if isinstance(impact, ShearCase):
        impact = replace(impact, mode1=unbroken(impact.mode1))
    never = _curve(case.kind, impact, unbroken(replace(_filled(case), **dict(found.values))), True)
    at, curve = never.time, found.judgement.curve
    force = seen(curve.time, curve.force)
    gap = np.interp(at, curve.time, force) - seen(at, never.force)
    return bool(math.sqrt((gap ** 2).mean()) <= found.error * force.max())


def _quality(case: FrameCase, found: ImpactEstimate, name: str) -> int:
    """평균에 쓸 순서(작을수록 먼저). 0 = 믿을 만함, 1 = 테이프가 떨어지지 않은 곡선에서 나온 파괴 에너지(실제의 몇 분의 1로 나와도
    곡선이 맞는다)와 전단의 강도, 다른 값과 나뉘지 않은 곡선에서 나온 강도, 2 = 곡선이 잘 맞지 않거나 강도에 겨우 닿음, 3 = 정하기
    어려움."""
    levels = dict(found.judgement.levels)
    if levels[name] == "no":
        return 3
    if found.reference_only or name not in _ENERGIES and _barely_yields(case, found):
        return 2
    return int(_unbroken_matters(SIDES[case.kind], name) and found.judgement.curve.break_time is None
               or name not in _ENERGIES and "no" in levels.values())


def _unbroken_matters(side: FitSide, name: str) -> bool:
    """테이프가 떨어지지 않은 곡선으로는 이 값이 부정확한가: 파괴 에너지, 그리고 전단은 강도도(틀린 두 값이 만드는 곡선이 거의 같다)."""
    return name in _ENERGIES or side is SHEAR


def _merged(found: Sequence[tuple[FrameCase, ImpactEstimate]]) -> tuple[tuple[StartValue, ...], tuple[str, ...]]:
    """(재료 값마다 케이스별 추정값과 그 가운데 가장 믿을 만한 케이스들의 기하 평균, 그 케이스들이 서로 다르면 알리는 메모).
    `TOO_FAR`배 넘게 다르면 평균도 믿을 수 없으므로 정하기 어려운 값으로 둔다."""
    rows: dict[str, list[tuple[int, str, float, str, ImpactEstimate]]] = {}
    for c, e in found:
        for name, value in e.values:
            rows.setdefault(f"{c.material}.{SIDES[c.kind].params[name]}", []).append((_quality(c, e, name), c.case_id, value, name, e))
    out, notes = [], []
    for key, items in rows.items():
        best = min(r[0] for r in items)
        good = [r for r in items if r[0] == best]
        _q, _cid, _v, name, e = good[0]
        side = _side(found)
        why = _words(dict(e.judgement.notes).get(name, ""), side)
        spread = max(r[2] for r in good) / min(r[2] for r in good)
        if best < 3 and spread > SPREAD:
            notes.append(f"{side.label(name)}: 케이스마다 추정값이 {spread:.1f}배까지 다릅니다. 데이터의 하중과 케이스의 속도·질량을 "
                         "확인하세요")
        reason = why if best == 3 else f"케이스마다 {spread:.1f}배 다름" if spread > TOO_FAR else ""
        intact = best == 1 and _unbroken_matters(side, name) and all(r[4].judgement.curve.break_time is None for r in good)
        caution = ""
        if not reason and best == 2 and not any(r[4].reference_only for r in good):
            caution = BARELY.replace(NORMAL.label("strength"), side.label("strength"))
        elif not reason and best == 2:
            caution = f"계산 곡선이 측정 곡선과 최대 하중의 {100 * max(r[4].error for r in good):.0f} %만큼 달라 참고용"
        elif not reason and not (intact and side is SHEAR) and all(dict(r[4].judgement.levels)[name] == "caution" for r in good):
            caution = why
        elif not reason and intact:
            caution = INTACT
        out.append(StartValue(key, math.exp(sum(math.log(r[2]) for r in good) / len(good)), reason, tuple((r[1], r[2]) for r in items),
                              caution, not reason and best < 2 and not (intact and name in _ENERGIES), "어림값"))
    return tuple(out), tuple(notes)


def _slow_rate(found: Sequence[tuple[FrameCase, ImpactEstimate]]) -> float | None:
    """정적 값을 찾은 케이스들의 테이프 속도(기하 평균, 두 자리)."""
    rates = [r for c, e in found if c.keys == STATIC and (r := e.judgement.curve.rate) is not None]
    return float(f"{math.exp(sum(map(math.log, rates)) / len(rates)):.2g}") if rates else None


def _names(found: Sequence[tuple[FrameCase, ImpactEstimate]]) -> str:
    return f"케이스 {', '.join(c.case_id for c, _e in found)}"


def _remarks(found: Sequence[tuple[FrameCase, ImpactEstimate]]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(c.remark for c, _e in found if c.remark))


def _reference_rates(found: Sequence[tuple[FrameCase, ImpactEstimate]]) -> tuple[StartValue, ...]:
    """비어 있는 기준 속도의 제안. 정적 값을 이 시험의 저속 케이스로 찾았으면 그때의 테이프 속도, 아니면 `REFERENCE_RATE`."""
    if not found:
        return ()
    c, slow = found[0][0], _slow_rate(found)
    return tuple(StartValue(f"{c.material}.{key}", slow or REFERENCE_RATE, "", (), suggested=True,
                            remark="비어 있어 " + ("이 케이스의 테이프 속도를" if slow else "정적 시험의 속도 수준을") + " 제안함")
                 for speed, key in SIDES[c.kind].speeds.items() if not getattr(c.law, speed) > 0)


def _slow_limit(side: FitSide, rate: float | None) -> tuple[str, ...]:
    """저속 케이스에서 찾은 정적 값의 한계를 알리는 메모."""
    return (side.slow_note.format(rate=rate),) if side.slow_note and rate is not None else ()


def _notes(found: Sequence[tuple[FrameCase, ImpactEstimate]], slow: Sequence[FrameCase], count: int) -> tuple[str, ...]:
    """창에 보일 메모: 무엇을 고정했는지, 기준 속도, 속도 수준, 오프셋. `count` = 고른 케이스 수."""
    if not found:
        return ()
    c, side = found[0][0], _side(found)
    out = []
    if slow:
        rate = _slow_rate(found)
        out.append(f"{side.empty} 비어 있어 " + (f"가장 느린 케이스 {', '.join(c.case_id for c in slow)}로 " if count > len(slow) else "")
                   + "속도에 따른 변화 없이 두 값을 찾았습니다. 저장한 뒤 다시 누르면 고속 값을 찾습니다")
        if rate is not None and any(0 < getattr(c.law, speed) < rate for speed in side.speeds):
            out.append(f"이 정적 값은 테이프 속도 약 {rate:,.0f} /s에서 잰 값인데 기준 속도가 그보다 낮아 서로 어긋납니다. "
                       f"{'와 '.join(LABELS[key] for key in side.speeds.values())}를 {rate:,.0f} /s로 넣으세요")
        out += _slow_limit(side, rate)
    else:
        out.append(f"{side.label('strength')} {c.law.strength:.4g} MPa와 {side.label('energy')} {c.law.energy:.4g} N/mm는 재료 표의 값에 "
                   "고정했습니다. 느린 케이스로 이 둘을 찾으려면 두 칸을 비우고 다시 누르세요")
        out.append(f"기준 속도는 정적 시험 때 테이프가 {'늘어난' if side is NORMAL else '미끄러진'} 속도와 같은 수준이어야 합니다. 그보다 낮으면 "
                   "정적 값과 어긋납니다")
    if text := speed_text(e.judgement.curve.rate for x, e in found if x.keys == RATED):
        out.append(text)
    return (*out, *_remarks(found))


def frame_side(manifest: ProjectManifest, package: PackageSpec) -> FitSide:
    """듀폰 프레임 시편의 값을 정하는 방향: 창판이 테이프 가운데에서 벗어난 시편(노멀 시험에는 쓸 수 없다)과 전단 케이스만 쓰는 시편은
    전단, 그 밖은 노멀."""
    if package.frame is not None and package.frame.panel_shift_b_mm:
        return SHEAR
    tests = {c.test_id for c in manifest.cases if specimen_package(manifest, c) == package.package_id}
    return SHEAR if SHEAR.test.test_id in tests and NORMAL.test.test_id not in tests else NORMAL


def dupont_fit_for(app: Any, test_id: str = TAPE_IMPACT.test_id) -> DupontFit | None:
    """그 시험(테이프 고속, 테이프 고속 전단)의 서비스를 `App`(또는 같은 모양)으로 만든다. 프로젝트·시험 레시피 서비스가 없으면 None."""
    projects, links = getattr(app, "project_service", None), getattr(app, "recipe_links", None)
    make = ShearFit if test_id == TAPE_SHEAR.test_id else DupontFit
    return None if projects is None or links is None else make(projects, links)


__all__ = ["BARELY", "EMPTY", "INTACT", "OVERWRITES", "NORMAL", "REFERENCE_RATE", "ROUGH", "SHEAR", "SIDES", "DupontFit", "FitSide", "FrameCase",
           "ShearFit", "base_rates", "clear_curves", "dupont_fit_for", "empty_value_text", "frame_case", "frame_side", "is_rated", "solver_values", "speed_note",
           "speed_text"]

"""테이프 정적 케이스의 변수 판정과 초기값 추정(계약 stage27c-tape-tab §6).

- `key_notes(case_ids)`: 피팅 변수마다 이 케이스들의 하중 곡선으로 정할 수 있는지(`tape_identify.identify`).
- `coupon_cases(package, values)` → `estimate(cases)`: 등록한 측정 곡선으로 재료 시작값을 추정한다(`tape_identify.estimate`).
- 결과 자료형·이름표·케이스 고르기는 테이프 고속(`dupont_fit`)도 함께 쓴다.

판정은 케이스마다 0.2~0.7 s, 추정은 2~8 s 걸리므로 화면에서는 배경 작업으로 부른다. 결과는 확정한 시편·재료 값·데이터로 기억해
창을 다시 열거나 에이전트가 같은 것을 물으면 바로 나온다. 아무것도 쓰지 않는다: 값은 사람이 재료 표에서 저장한다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.tape_beam import BeamCase
from ap_pkg_matfit.domain.tape_case import empty_value_text
from ap_pkg_matfit.domain.tape_coupon import TapeCoupon
from ap_pkg_matfit.domain.tape_identify import DRIFT_BEND, DRIFT_ZERO, BeamEstimate, ParamDrift, ParamSense, estimate, identify
from ap_pkg_matfit.domain.tape_plan import ArmElastic, beam_case
from ap_pkg_matfit.domain.tape_static import TapeAssembly, build_assembly
from ap_pkg_matfit.domain.test_kinds import TAPE_STATIC

from .recipe_combos import specimen_package
from .tape_recipes import TAPE_LINK

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.specimens import CaseSpec

    from .project_service import ProjectService
    from .recipe_links import RecipeLink, RecipeLinkService

KIND_TEXT = {"dcb": "DCB", "enf": "ENF", "frame": "듀폰 프레임", "shear": "듀폰 프레임(전단)"}
# 시편 종류 → 계산기의 계수 이름(`ModeLaw`) → 재료 파라미터
PARAM_OF: Mapping[str, Mapping[str, str]] = {
    "dcb": {"modulus": "coh_e", "strength": "coh_t0", "energy": "coh_g1c", "fg": "coh_fg1"},
    "enf": {"modulus": "coh_g", "strength": "coh_s0", "energy": "coh_g2c", "fg": "coh_fg2"},
    "frame": {"strength": "coh_t0", "energy": "coh_g1c", "strength_rate": "coh_t1", "energy_inf": "coh_g1c_inf"},
    "shear": {"strength": "coh_s0", "energy": "coh_g2c", "strength_rate": "coh_s1", "energy_inf": "coh_g2c_inf"}}
# 재료 표 머리글과 같은 이름(시험이 확인한다)
LABELS: Mapping[str, str] = {
    "coh_e": "수직 강성", "coh_t0": "수직 강도", "coh_g1c": "파괴에너지 I", "coh_fg1": "평탄 비율 I",
    "coh_g": "전단 강성", "coh_s0": "전단 강도", "coh_g2c": "파괴에너지 II", "coh_fg2": "평탄 비율 II",
    "coh_t1": "고속 강도 기울기", "coh_edot_t": "강도 기준 속도", "coh_g1c_inf": "고속 파괴에너지 I",
    "coh_edot_g1": "파괴에너지 기준 속도", "coh_s1": "고속 전단 강도 기울기", "coh_edot_s": "전단 강도 기준 속도",
    "coh_g2c_inf": "고속 파괴에너지 II", "coh_edot_g2": "파괴에너지 II 기준 속도"}
_DOMAIN_WORDS = {"modulus": "강성 계수", "strength": "최대 응력", "energy": "파괴 에너지", "fg": "평탄 구간 비율 fg"}
# 피팅 변수 → 그 값을 정하는 시편 종류
_KINDS_OF_KEY: Mapping[str, tuple[str, ...]] = {
    "coh_t0": ("dcb", "frame"), "coh_g1c": ("dcb", "frame"), "coh_s0": ("enf", "shear"), "coh_g2c": ("enf", "shear"),
    "coh_t1": ("frame",), "coh_g1c_inf": ("frame",), "coh_s1": ("shear",), "coh_g2c_inf": ("shear",)}
_ONE_AT_A_TIME = Lock()                # 닫았다 바로 다시 연 창이 앞 창이 하던 계산을 기다려 그 결과를 쓴다
SPREAD = 1.5                           # 케이스별 추정값이 이 비를 넘게 다르면 알린다
TOO_FAR = 4.0                          # 이 비를 넘으면 평균의 자동 탐색 범위(1/2~2배)가 모든 케이스의 값을 담지 못한다
STIFFNESS_FAR = 2.0                    # 추정한 강성이 지금 재료 값과 이 비를 넘게 다르면 알린다
DOUBTS: Mapping[str, str] = {"misfit": "계산 곡선과 측정 곡선이 잘 맞지 않음", "stiffness": "처음 기울기가 있을 수 없는 값"}


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


@dataclass(frozen=True, slots=True)
class KeyNote:
    """변수 하나의 판정. `reason` = 정하기 어려운 이유(정할 수 있으면 ""), `status` = `ParamSense.status`(값이 비어 있어
    판정하지 않았으면 "empty"), `caution` = 정할 수 있어도 조심할 이유."""
    key: str
    reason: str = ""
    status: str = "fit"
    caution: str = ""

    @property
    def can_fit(self) -> bool:
        return not self.reason


@dataclass(frozen=True, slots=True)
class CaseSenses:
    """케이스 하나의 판정 결과. 판정하지 못했으면 `error`에 이유. 테이프 고속은 `senses` 대신 `notes`에 변수마다의 판정을 담는다."""
    case_id: str
    kind: str = ""
    material: str = ""
    senses: tuple[ParamSense, ...] = ()
    error: str = ""
    notes: tuple[KeyNote, ...] = ()
    rate: float | None = None          # 테이프 고속: 계산기가 낸 테이프 속도 1/s(항복하지 않으면 None)
    remark: str = ""                   # 케이스 전체에 붙는 안내


@dataclass(frozen=True, slots=True)
class FitCase:
    """추정에 넣는 케이스 하나: 1차원 계산기의 시편, 고정할 평탄 비율, 측정 곡선(float64 바이트). 값이 같으면 같은 것이라
    화면은 계산하는 동안 무엇이 바뀌었는지 이것을 견주어 안다."""
    case_id: str
    kind: str
    material: str
    beam: BeamCase
    fg: float
    curve: tuple[bytes, bytes]
    modulus_now: float | None = None   # 지금 재료 값에서 이 시편이 보는 방향의 강성(비어 있고 채울 수도 없으면 None)


@dataclass(frozen=True, slots=True)
class StartValue:
    """재료 값 하나의 추정. `by_case` = 케이스별 추정값, `value` = 그 기하 평균(정할 수 있는 케이스가 있으면 그것만)."""
    key: str
    value: float
    reason: str                        # 정하기 어려운 이유("" = 정할 수 있음)
    by_case: tuple[tuple[str, float], ...]
    caution: str = ""                  # 정할 수 있어도 조심할 이유: 변위 오차에 약하거나 자료가 이상함("" = 없음)
    suggested: bool = False            # 창에서 처음부터 체크해 둘 값인가
    remark: str = ""                   # 정할 수 있는 값에 붙이는 설명

    @property
    def can_fit(self) -> bool:
        return not self.reason

    @property
    def level(self) -> Literal["yes", "caution", "no"]:
        return "no" if self.reason else "caution" if self.caution else "yes"


@dataclass(frozen=True, slots=True)
class TapeEstimate:
    values: tuple[StartValue, ...] = ()
    notes: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()       # 추정하지 못한 케이스와 이유


# ---------------------------------------------------------------- 재료 값 → 법칙

def _value(values: Mapping[str, float], coupon: TapeCoupon, key: str) -> float:
    if key not in values:
        raise _invalid(empty_value_text(coupon, key) or f"재료 값 {key}이(가) 비어 있습니다")
    return float(values[key])


def _beam(assembly: TapeAssembly, values: Mapping[str, float]) -> BeamCase:
    """확정한 시편과 지그 → 계산기 입력. 판은 탄성계수만 쓴다(푸아송비·밀도는 이 계산에 들어가지 않는다)."""
    e = _value(values, assembly.coupon, f"{assembly.coupon.arm_material}.static_e")
    return beam_case(assembly, ArmElastic(e, 0.3, 1e-9))


def _flat(values: Mapping[str, float], material: str, kind: str) -> float:
    return float(values.get(f"{material}.{PARAM_OF[kind]['fg']}", 0.0))


def _modulus(values: Mapping[str, float], coupon: TapeCoupon) -> float:
    """이 시편이 보는 방향의 강성. 빈 강성은 재료 모델과 같은 규칙(`plastic_erosion@1`: 수직 = E, 전단 = 수직/(2(1+ν)))."""
    m = coupon.tape_material
    modulus = values.get(f"{m}.{PARAM_OF[coupon.kind]['modulus']}")
    if modulus is None:
        modulus = values.get(f"{m}.coh_e")
        if modulus is None:
            modulus = _value(values, coupon, f"{m}.static_e")
        if coupon.kind == "enf":
            modulus = modulus / (2.0 * (1.0 + _value(values, coupon, f"{m}.nu")))
    return float(modulus)


def mode_law(values: Mapping[str, float], coupon: TapeCoupon) -> ModeLaw:
    """이 시편이 보는 방향의 법칙."""
    m, names = coupon.tape_material, PARAM_OF[coupon.kind]
    modulus = _modulus(values, coupon)
    strength, energy = (_value(values, coupon, f"{m}.{names[n]}") for n in ("strength", "energy"))
    return ModeLaw(modulus, strength, energy, _flat(values, m, coupon.kind))


def fit_case(case_id: str, assembly: TapeAssembly, values: Mapping[str, float], x: np.ndarray, y: np.ndarray) -> FitCase:
    """배치와 재료 값, 측정한 하중–변위(float64) → 추정에 넣는 케이스."""
    coupon = assembly.coupon
    try:
        now = _modulus(values, coupon)
    except MatfitError:                                      # 아직 비어 있다: 견줄 값이 없을 뿐 추정은 할 수 있다
        now = None
    return FitCase(case_id, coupon.kind, coupon.tape_material, _beam(assembly, values),
                   _flat(values, coupon.tape_material, coupon.kind), (x.tobytes(), y.tobytes()), now)


# ---------------------------------------------------------------- 계산(기억해 둔다)

@lru_cache(maxsize=256)
def _senses(beam: BeamCase, law: ModeLaw, end_mm: float) -> tuple[ParamSense, ...]:
    return identify(beam, law, end_mm)


@lru_cache(maxsize=32)
def _estimated(beam: BeamCase, curve: tuple[bytes, bytes], fg: float) -> BeamEstimate:
    x, y = (np.frombuffer(b) for b in curve)
    return estimate(beam, x, y, fg=fg)


def _why(kind: str, sense: ParamSense) -> str:
    if sense.status == "fit":
        return ""
    if sense.status == "weak":
        return "곡선이 거의 바뀌지 않음"
    return f"{LABELS[PARAM_OF[kind][sense.partner]]} 값을 바꿀 때와 곡선이 같은 모양으로 바뀜"


def _share(drift: ParamDrift) -> float:
    """변위 오차가 섞이면 값이 작아지는 몫(0~1)."""
    return 1.0 - math.exp(-drift.worst)


def _caution(estimated: BeamEstimate, drift: ParamDrift) -> str:
    """정할 수 있는 계수라도 조심할 이유."""
    if estimated.doubt:
        return DOUBTS[estimated.doubt]
    if drift.steady:
        return ""
    share = _share(drift)
    how = "절반 넘게" if share >= 0.5 else f"약 {100 * share:.0f} %"
    error = f"가 {100 * DRIFT_BEND:g} %" if drift.bend >= drift.zero else f" 영점이 {DRIFT_ZERO:g} mm"
    return f"변위{error} 어긋나면 {how} 달라짐"


def _suggested(estimated: BeamEstimate, drift: ParamDrift) -> bool:
    """창에서 처음부터 체크할 값인가. 강성은 탐색하지 않아 틀린 값을 넣으면 바로잡을 기회가 없으므로 "예"일 때만, 강도와
    파괴 에너지는 작은 변위 오차로 달라지는 양이 자동 탐색 범위(1/2~2배) 안이면 체크한다."""
    if estimated.doubt:
        return False
    return drift.steady or (drift.name != "modulus" and _share(drift) < 0.5)


def suggested_params(kinds: Iterable[str]) -> frozenset[str]:
    """이 종류의 시편들이 있으면 기본으로 고를 변수 이름(DCB·듀폰 프레임 = 수직 방향, ENF·전단 프레임 = 전단 방향)."""
    return frozenset(PARAM_OF[k][n] for k in kinds if k in PARAM_OF for n in ("strength", "energy"))


def missing_coupon(key: str, kinds: Iterable[str]) -> str:
    """그 변수를 정하는 시편이 없으면 이유, 있거나 접착 변수가 아니면 ""."""
    need = _KINDS_OF_KEY.get(key.partition(".")[2], ())
    return "" if not need or not set(need).isdisjoint(kinds) else f"{KIND_TEXT[need[0]]} 시편 케이스가 있어야 정할 수 있음"


def determines(kind: str, names: Iterable[str]) -> bool:
    """이 종류의 시편으로 이 재료 값들 가운데 하나라도 정할 수 있는가."""
    return any(kind in _KINDS_OF_KEY.get(n, ()) for n in names)


def is_fit_param(key: str) -> bool:
    """테이프 시험으로 정하는 변수(최대 응력·파괴 에너지와 그 고속 값)인가."""
    return key.partition(".")[2] in _KINDS_OF_KEY


def combine_senses(found: Iterable[CaseSenses]) -> dict[str, KeyNote]:
    """케이스별 판정 → 변수마다 하나. 같은 변수를 보는 케이스 가운데 하나라도 정할 수 있으면 정할 수 있다."""
    out: dict[str, KeyNote] = {}
    for c in found:
        for n in c.notes:
            old = out.get(n.key)
            if old is None or (bool(n.reason), bool(n.caution)) < (bool(old.reason), bool(old.caution)):
                out[n.key] = n
        for s in c.senses:
            if s.name not in ("strength", "energy"):
                continue
            key, why = f"{c.material}.{PARAM_OF[c.kind][s.name]}", _why(c.kind, s)
            if key not in out or not why:
                out[key] = KeyNote(key, f"{KIND_TEXT[c.kind]}로 정하기 어려움: {why}" if why else "", s.status)
    return out


# ---------------------------------------------------------------- 서비스

def ready_cases(env: Any, link: RecipeLink, package: PackageSpec, tab: str, data: str) -> list[CaseSpec]:
    """추정에 넣을 케이스: 화면의 시편(저장 전 값 포함)으로 확정했고 데이터가 있는 피팅 케이스. 하나도 없으면 이유를 담은
    INVALID_INPUT. `tab` = 확정하는 2번 하위 탭 이름, `data` = 등록할 곡선의 이름."""
    mine = [c for c in env.project.cases if link.handles(c) and specimen_package(env.project, c) == package.package_id]
    fit = [c for c in mine if c.role == "fit"]
    if not fit:
        what = "검증용뿐입니다 — 3번 탭에서 역할을 피팅으로 바꾸세요" if mine else f"없습니다 — 2번 {tab} 탭에서 만드세요"
        raise _invalid(f"이 시편을 쓰는 케이스가 {what}")
    linked = [c for c in fit if link.linked(c) is not None]
    if not linked:
        raise _invalid(f"이 시편의 시험 레시피를 확정하지 않았습니다 — 2번 {tab} 탭에서 [시험 레시피 확정]을 누르세요")
    with_data = [c for c in linked if c.dataset_id]
    if not with_data:
        raise _invalid(f"이 시편의 케이스에 시험 데이터가 없습니다 — 3번 탭에서 {data} 데이터를 등록하세요")
    screen = replace(env.project, cases=tuple(with_data), packages=tuple(
        package if p.package_id == package.package_id else p for p in env.project.packages))
    stale = link.stale(replace(env, project=screen))
    ready = [c for c in with_data if c.case_id not in stale]
    if not ready:
        raise _invalid(f"{stale[with_data[0].case_id]} — 저장한 뒤 2번 {tab} 탭에서 [시험 레시피 확정]을 다시 하세요")
    return ready


def case_curve(projects: ProjectService, case: CaseSpec, x_kind: AxisKind, data: str) -> tuple[np.ndarray, np.ndarray]:
    """케이스에 등록한 목표 곡선(가로축이 `x_kind`가 아니면 INVALID_INPUT)."""
    if not case.dataset_id:
        raise _invalid("시험 데이터가 없습니다")
    target = projects.observation(case.case_id).target
    if target.x_kind != x_kind:
        raise _invalid(f"케이스 {case.case_id}의 데이터가 {data} 곡선이 아닙니다 — 3번 탭에서 다시 등록하세요")
    return np.asarray(target.x, dtype=np.float64), np.asarray(target.y, dtype=np.float64)


class TapeFit:
    def __init__(self, projects: ProjectService, links: RecipeLinkService) -> None:
        self._projects = projects
        self._links = links

    # ------------------------------------------------------------ 변수 판정
    def coupon_kinds(self, case_ids: Iterable[str] | None = None) -> dict[str, str]:
        """테이프 케이스 → 시편 종류("dcb"|"enf"). None = 프로젝트의 모든 테이프 케이스. 계산 없이 바로 나온다."""
        m = self._projects.load()
        want = None if case_ids is None else set(case_ids)
        out: dict[str, str] = {}
        for c in m.cases:
            if c.test_id == TAPE_STATIC.test_id and (want is None or c.case_id in want):
                pkg = m.package(specimen_package(m, c) or "")
                if pkg is not None and pkg.tape is not None:
                    out[c.case_id] = pkg.tape.kind
        return out

    def judge(self, case_ids: Sequence[str], values: Mapping[str, float] | None = None) -> tuple[CaseSenses, ...]:
        """케이스마다 지금 재료 값에서 계수의 민감도. 확정·데이터·재료 값이 없는 케이스는 이유(`error`)만 남긴다."""
        env = self._links.env()
        base = env.project.baseline.as_dict() if values is None else values
        out = []
        for cid in dict.fromkeys(case_ids):
            case = env.project.case(cid)
            if case is None or case.test_id != TAPE_STATIC.test_id:
                continue
            try:
                recipe = self._recipe(env, case)
                coupon = recipe.package.tape
                x, _y = self._curve(case)
                found = _senses(_beam(build_assembly(coupon, recipe.jig), base), mode_law(base, coupon), float(x[-1]))
            except MatfitError as e:
                out.append(CaseSenses(cid, error=e.message))
            else:
                out.append(CaseSenses(cid, coupon.kind, coupon.tape_material, found))
        return tuple(out)

    def key_notes(self, case_ids: Sequence[str]) -> dict[str, KeyNote]:
        """변수 → 판정(판정한 변수만)."""
        return combine_senses(self.judge(case_ids))

    # ------------------------------------------------------------ 초기값 추정
    def coupon_cases(self, package: PackageSpec, values: Mapping[str, float]) -> tuple[FitCase, ...]:
        """화면의 시편과 재료 값(저장 전 값 포함)으로 추정에 넣을 케이스: 이 시편으로 확정했고 데이터가 있는 피팅 케이스.
        추정할 수 없으면 이유를 담은 INVALID_INPUT."""
        env = self._links.env()
        return tuple(self._fit_case(env, c, values) for c in ready_cases(env, TAPE_LINK, package, "테이프 정적", "하중–변위"))

    def fit_cases(self, case_ids: Sequence[str], lost: dict[str, str] | None = None) -> tuple[FitCase, ...]:
        """저장된 재료 값으로 추정에 넣을 케이스(에이전트). 창처럼 피팅 역할만 쓰고, 확정·데이터가 없는 케이스는 뺀다(`lost`를 주면 뺀
        케이스와 까닭을 넣는다)."""
        env = self._links.env()
        base, out = env.project.baseline.as_dict(), []
        for cid in dict.fromkeys(case_ids):
            case = env.project.case(cid)
            if case is None or case.test_id != TAPE_STATIC.test_id or case.role != "fit":
                continue
            try:
                out.append(self._fit_case(env, case, base))
            except MatfitError as e:
                if lost is not None:
                    lost[cid] = e.message
        return tuple(out)

    def _fit_case(self, env: Any, case: CaseSpec, values: Mapping[str, float]) -> FitCase:
        recipe = self._recipe(env, case)
        x, y = self._curve(case)
        return fit_case(case.case_id, build_assembly(recipe.package.tape, recipe.jig), values, x, y)

    @staticmethod
    def _recipe(env: Any, case: CaseSpec) -> Any:
        pair = TAPE_LINK.linked(case)
        if pair is None:
            raise _invalid("확정한 시험 레시피가 없습니다")
        recipe = TAPE_LINK.load(env.files, *pair)
        if recipe.package.tape is None:
            raise _invalid("확정한 시험 레시피에 테이프 시편 정보가 없습니다")
        return recipe

    def _curve(self, case: CaseSpec) -> tuple[np.ndarray, np.ndarray]:
        return case_curve(self._projects, case, AxisKind.DISPLACEMENT, "하중–변위")

    @staticmethod
    def estimate(cases: Sequence[FitCase], stopped: Callable[[], bool] = lambda: False) -> TapeEstimate:
        """케이스마다 추정해 재료 값마다 하나로 모은다. `stopped()`가 참이면 남은 케이스를 건너뛴다(결과를 버릴 때)."""
        found: list[tuple[FitCase, BeamEstimate]] = []
        failed = []
        for c in cases:
            if stopped():
                break
            try:
                with _ONE_AT_A_TIME:
                    found.append((c, _estimated(c.beam, c.curve, c.fg)))
            except MatfitError as e:
                failed.append(f"{c.case_id}: {e.message}")
        values = _merged(found)
        return TapeEstimate(values, _notes(found, values, len(cases) > 1), tuple(failed))


def _merged(found: Sequence[tuple[FitCase, BeamEstimate]]) -> tuple[StartValue, ...]:
    """재료 값마다 케이스별 추정값과 기하 평균. 정할 수 있는 케이스가 있으면 그것만 평균하고 조심할 이유는 그 가운데 가장 많이
    달라지는 것을 쓴다. 케이스마다 `TOO_FAR`배 넘게 다르면 평균도 믿을 수 없으므로 정하기 어려운 값으로 둔다."""
    rows: dict[str, list[tuple[str, float, str, BeamEstimate, ParamDrift]]] = {}
    for c, e in found:
        why = {s.name: _why(c.kind, s) for s in e.senses}
        for drift in e.drifts:
            key = f"{c.material}.{PARAM_OF[c.kind][drift.name]}"
            rows.setdefault(key, []).append((c.case_id, getattr(e, drift.name), why[drift.name], e, drift))
    out = []
    for key, items in rows.items():
        good = [r for r in items if not r[2]]
        reason = "" if good else items[0][2]
        spread = max(r[1] for r in items) / min(r[1] for r in items)
        if not reason and spread > TOO_FAR:
            reason = f"케이스마다 {spread:.1f}배 다름"
        used = [r[1] for r in good or items]
        worst = max(good, key=lambda r: (bool(r[3].doubt), r[4].worst), default=None)
        fine = worst is not None and not reason
        out.append(StartValue(key, math.exp(sum(math.log(v) for v in used) / len(used)), reason,
                              tuple((r[0], r[1]) for r in items), _caution(worst[3], worst[4]) if fine else "",
                              fine and _suggested(worst[3], worst[4])))
    return tuple(out)


def _notes(found: Sequence[tuple[FitCase, BeamEstimate]], values: Sequence[StartValue], several: bool) -> tuple[str, ...]:
    """계산기의 메모를 재료 표의 이름으로 바꿔 모은다. 케이스가 여럿이면 앞에 케이스를 붙인다. 고정한 평탄 비율은 끝에 한 번만."""
    out, fixed = [], []
    for c, e in found:
        for text in e.notes:
            for name, word in _DOMAIN_WORDS.items():
                text = text.replace(word, LABELS[PARAM_OF[c.kind][name]])
            if text.startswith(LABELS[PARAM_OF[c.kind]["fg"]]):
                fixed.append(text)
            else:
                out.append(f"{c.case_id}: {text}" if several else text)
    now = {f"{c.material}.{PARAM_OF[c.kind]['modulus']}": c.modulus_now for c, _e in found}
    for v in values:
        label = LABELS[v.key.partition(".")[2]]
        spread = max(x for _c, x in v.by_case) / min(x for _c, x in v.by_case)
        if spread > SPREAD and (v.can_fit or v.reason.startswith("케이스마다")):      # 모두 어려운 값은 달라도 알릴 것이 없다
            out.append(f"{label}: 케이스마다 추정값이 {spread:.1f}배까지 다릅니다. "
                       "데이터의 하중(시편 전체 폭)과 변위를 확인하세요")
        old = now.get(v.key)
        if old and v.can_fit and not 1 / STIFFNESS_FAR <= v.value / old <= STIFFNESS_FAR:
            out.append(f"{label}: 추정값이 지금 재료 값 {old:.4g}의 {v.value / old:.2g}배입니다. 시험한 테이프가 재료 표의 "
                       "재료와 같은지, 변위에 다른 휨이 섞이지 않았는지 확인하세요")
    return (*out, *dict.fromkeys(fixed))


def tape_fit_for(app: Any) -> TapeFit | None:
    """`App`(또는 같은 모양)의 서비스로 만든다. 프로젝트·시험 레시피 서비스가 없으면 None."""
    projects, links = getattr(app, "project_service", None), getattr(app, "recipe_links", None)
    return None if projects is None or links is None else TapeFit(projects, links)


__all__ = ["KIND_TEXT", "LABELS", "PARAM_OF", "SPREAD", "TOO_FAR", "CaseSenses", "FitCase", "KeyNote", "StartValue",
           "TapeEstimate", "TapeFit", "case_curve", "combine_senses", "determines", "fit_case", "is_fit_param", "missing_coupon", "mode_law",
           "ready_cases", "suggested_params", "tape_fit_for"]

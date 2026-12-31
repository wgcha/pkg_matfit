"""기능을 시험해 볼 예제 하중과 예제 시험 데이터(가상 곡선). 사람이 단추를 눌렀을 때만 만든다. 화면 없이 부를 수 있다.

- 예제 하중: 시험마다 쓸 하중 조건(속도·질량, `EXAMPLES`)으로 `ex_…` 케이스를 만든다.
- 예제 시험 데이터: 재료 값을 재료 표의 시작값에서 조금 옮긴 '정답'으로 바꿔 시험용 가상 솔버에 넣은 하중 곡선이다. 형상·확정한 시험
  모델·하중은 프로젝트의 것을 그대로 쓴다. 정답은 데이터와 함께 저장해 화면에 보인다: 해석 계획을 돌려 되찾는지 견준다.

곡선에는 늘 가상 표시(`synthetic`)가 있다: 실제 솔버로도 최적화할 수 있고, 그 결과에는 예제 표시가 붙는다(`example_mark`). 실제 시험
데이터가 있는 케이스는 건드리지 않는다. 가상 솔버의 계산은 bootstrap이 넣는다(`respond`).
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

import numpy as np

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, FILL
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, is_compression, is_tape
from ap_pkg_matfit.domain.lowpass import window_s
from ap_pkg_matfit.domain.material_cards import CARD_MODE, ELASTIC_EROSION_MODE, effective_material_modes
from ap_pkg_matfit.domain.material_modes import BRITTLE, STRENGTH, mode_uses
from ap_pkg_matfit.domain.materials import ParameterSet, with_raw_cards
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import (CHIT_IMPACT, COMPRESSION_IMPACT, COMPRESSION_STATIC, FOUR_POINT, TAPE_IMPACT,
                                             TAPE_SHEAR, TAPE_STATIC, TEST_KINDS, THREE_POINT)

from .dupont_fit import clear_curves
from .evaluations import BuiltModel, ModelBuilder, _mid_card_context, material_rate
from .material_card_library import read_project_card
from .package_import import package_mesh_loader
from .plan_builder import fit_cases
from .ports import ProfileCatalog, ProjectFiles, ProjectInputs, RecipeSpec, SimulationCase
from .project_service import ProjectManifest, ProjectService, dataset_meta_path
from .recipe_combos import condition_method
from .recipe_compiler import RecipeCompiler
from .recipe_links import RecipeLink, RecipeLinkService, case_card_context, link_for
from .registry import Registry

EXAMPLE_PROFILE = "mock_test"           # 예제 곡선을 계산하는 실행 설정(시험용 가상 솔버)
MATERIAL_MODEL = "plastic_erosion@1"
DEFAULT_MESH = "aligned_hexa_v1"        # 방법이 메쉬를 정하지 않는 시험 레시피
# 반복 시험 5개의 하중 배율(평균 1): 산포 분석(3개 이상)을 해 볼 수 있고, 평균 곡선은 정답의 곡선 그대로다
SCATTER = (1.01, 0.97, 1.03, 0.99, 1.00)
# 예제 곡선은 가상 솔버로 계산한 것이라 실제 솔버가 정답을 되찾는다고 말할 수 없다
REAL_SOLVER = "실제 솔버로도 돌릴 수 있지만 찾은 값은 다를 수 있습니다."
# 깨진 뒤에도 깨진 변위의 이 배율까지 더 누른다. 해석은 시험 기록이 끝난 변위에서 멈추는데, 유한요소는 요소 가운데의 변형률로 파손을 재므로
# (두께에 3개면 겉면의 0.85배) 가상 솔버보다 늦게 깨진다. 그 앞에서 멈추면 파단 변위를 잴 수 없다
AFTER_BREAK = 1.6
# 정답의 값 하나를 시작값으로 되돌려도 곡선이 최대 하중의 이만큼도 바뀌지 않으면 이 곡선에 나타나지 않는 값이다
SEEN = 0.01

Values = Mapping[str, float]            # 재료 하나의 {이름: 값}
Respond = Callable[[SimulationCase, Any], Mapping[str, CurveSeries]]


# ---------------------------------------------------------------- 시험마다의 예제 하중

@dataclass(frozen=True, slots=True)
class ExampleLoad:
    """예제 하중 하나. 새 케이스 ID = `ex_<tag>`(`{target}` = 시편 이름). `load` = 설명서 기본 하중에서 바꿀 칸."""
    tag: str
    load: tuple[tuple[str, float], ...] = ()
    role: Literal["fit", "validation"] = "fit"


@dataclass(frozen=True, slots=True)
class ExampleSet:
    """시험 하나의 예제. `answer` = 재료의 시작값 → 정답으로 바꿀 값. 가로축이 변위인 시험의 곡선은 `reach_mm`(또는 시편 높이의
    `reach_ratio`)까지 누른 것이고, `grows`면 균열이 자라 기울기가 꺾일 때까지 더 누른다. 가로축이 시간인 시험의 기록은 적어도
    `lasts_s`다. `breaks`면 정답을 가진 재료에 파손 값이 있어야 한다: 이 시험들의 기본 합격 기준은 파단을 견주고, 파손 값은 케이스마다
    다를 수 없다. `otherwise` = `answer`의 값이 곡선에 하나도 나타나지 않을 때 함께 옮길 값."""
    loads: tuple[ExampleLoad, ...]
    answer: Callable[[Values], dict[str, float]]
    otherwise: Callable[[Values], dict[str, float]] | None = None
    breaks: bool = False
    reach_mm: float = 0.0
    reach_ratio: float = 0.0
    grows: bool = False
    lasts_s: float = 0.0


def _times(p: Values, **ratios: float) -> dict[str, float]:
    return {k: p[k] * r for k, r in ratios.items() if k in p}


def _bend(p: Values) -> dict[str, float]:
    return _times(p, static_e=1.15)


def _chit(p: Values) -> dict[str, float]:
    e = p.get("dynamic_e", p.get("static_e"))
    return {} if e is None else {"dynamic_e": 1.2 * e}


def _chit_break(p: Values) -> dict[str, float]:
    """뒷면을 눌러 탄성계수가 곡선에 나타나지 않는 조건: 깨지는 값을 찾는다."""
    return _times(p, tens_strain=1.15) or _times(p, tens_stress=1.15)


def _tape(p: Values) -> dict[str, float]:
    """전단 값은 조금만 옮긴다: 고속 전단에서는 속도 항이 더해져, 많이 옮기면 처음 시도 횟수(변수마다 10번)로 다 못 찾는다."""
    return _times(p, coh_t0=1.2, coh_g1c=1.25, coh_s0=1.1, coh_g2c=1.1)


def _tape_fast(p: Values) -> dict[str, float]:
    """정적 값은 테이프 정적의 정답과 같고, 빠를수록 강도와 파괴 에너지가 커진다(기준 속도 2 1/s, `*MAT_240`의 속도 항). 듀폰 시험의
    속도에서 정적 값의 1.2배쯤이라, 한 속도로 맞춰도 정답이 시작값 기준 탐색 범위(0.5 ~ 2배)의 가운데 가까이에 있다."""
    s = {**p, **_tape(p)}
    out = _tape(p)
    for strength, slope, rate, energy, fast, fast_rate in (
            ("coh_t0", "coh_t1", "coh_edot_t", "coh_g1c", "coh_g1c_inf", "coh_edot_g1"),
            ("coh_s0", "coh_s1", "coh_edot_s", "coh_g2c", "coh_g2c_inf", "coh_edot_g2")):
        if strength in s:
            out |= {slope: 0.03 * s[strength], rate: p.get(rate, 2.0)}
        if energy in s:
            out |= {fast: 1.15 * s[energy], fast_rate: p.get(fast_rate, 2.0)}
    return out


def _compression(p: Values) -> dict[str, float]:
    return _times(p, sigma_y=1.2, etan=1.3)


def _compression_impact(p: Values) -> dict[str, float]:
    """준정적 압축의 정답 + 속도 항(Cowper–Symonds). 5 m/s에서 항복이 준정적의 1.25배쯤이다."""
    return {**_compression(p), "cs_c": 0.5 * p.get("cs_c", 2.0e5), "cs_p": p.get("cs_p", 4.0)}


def _speeds(prefix: str, *speeds: float, slow: float = 0.0) -> tuple[ExampleLoad, ...]:
    """속도(m/s)마다 하중 하나. `slow` 이하는 맞춘 값을 견줄 검증 케이스."""
    return tuple(ExampleLoad(f"{prefix}{10 * v:.0f}", (("velocity", 1000.0 * v),), "validation" if v <= slow else "fit")
                 for v in speeds)


# 시험 ID → 예제. 새 시험 종류를 더하면 여기도 채운다(tests/unit/test_example_loads.py가 빠진 시험을 알린다)
EXAMPLES: Mapping[str, ExampleSet] = {
    THREE_POINT.test_id: ExampleSet((ExampleLoad("bend"),), _bend, reach_mm=1.5, breaks=True),
    FOUR_POINT.test_id: ExampleSet((ExampleLoad("bend4"),), _bend, reach_mm=1.5, breaks=True),
    # 가상 솔버에서는 10 μs도 안 되어 깨진다. 실제 해석에서는 닿기 전의 틈과 진동 때문에 늦어, 기록을 더 길게 남긴다
    CHIT_IMPACT.test_id: ExampleSet(_speeds("chit", 2.5, 3.2), _chit, otherwise=_chit_break, breaks=True, lasts_s=2.5e-5),
    TAPE_STATIC.test_id: ExampleSet((ExampleLoad("{target}"),), _tape, reach_mm=0.5, grows=True),
    # 1 m/s는 처음 질량으로 테이프가 떨어지지 않아 피팅에서 빼 두고 맞춘 값을 견주는 데 쓴다
    TAPE_IMPACT.test_id: ExampleSet(_speeds("fast", 1.0, 2.0, 3.0, slow=1.0), _tape_fast, lasts_s=6.0e-4),
    TAPE_SHEAR.test_id: ExampleSet(_speeds("shear", 1.0, 2.0, 3.0, slow=1.0), _tape_fast, lasts_s=6.0e-4),
    # 높이의 5 %: 더 누르면 처음 기울기를 잴 점이 모자란다(계약 stage29 §14.3)
    COMPRESSION_STATIC.test_id: ExampleSet((ExampleLoad("comp"),), _compression, reach_ratio=0.05),
    COMPRESSION_IMPACT.test_id: ExampleSet(_speeds("hit", 3.0, 5.0), _compression_impact),
}

# 재료 표가 빈 재료에 넣는 시작값(교과서 수준의 일반값, 단위 MPa·N/mm·ton/mm³). 예시 템플릿의 값과 같다
_METAL = {"rho": 2.7e-9, "nu": 0.33, "static_e": 7.0e4}
_DIE = {"rho": 2.33e-9, "nu": 0.28, "static_e": 1.3e5}
_MOLD = {"rho": 2.0e-9, "nu": 0.3, "static_e": 2.0e4, "tens_strain": 0.03}
_PLASTIC = {"sigma_y": 80.0, "etan": 2.0e3}
_TAPE = {"rho": 1.2e-9, "nu": 0.4, "static_e": 200.0, "coh_e": 200.0, "coh_g": 80.0, "coh_t0": 2.5, "coh_g1c": 0.12,
         "coh_s0": 4.5, "coh_g2c": 0.4}
_BALLS = {"rho": 7.4e-9, "nu": 0.35, "static_e": 5.0e4, FILL: 0.3}
_CYLINDER = {**_METAL, "sigma_y": 200.0, "etan": 1.0e3}
_PAIRS = {"coh_t0": "coh_s0", "coh_s0": "coh_t0", "coh_g1c": "coh_g2c", "coh_g2c": "coh_g1c"}
_NEEDED = ("rho", "nu", "static_e")
_NEEDED_BY_MODE = {"cohesive": ("coh_t0", "coh_s0", "coh_g1c", "coh_g2c"), "plastic": ("sigma_y",),
                   "plastic_erosion": ("sigma_y",), BRITTLE: (STRENGTH,), BALL_LAYER: (FILL,)}
_BREAKS = ("tens_strain", "tens_stress")            # 이 가운데 하나가 있으면 인장으로 깨진다
_BREAK_MODES = ("auto", ELASTIC_EROSION_MODE, "plastic_erosion")


# ---------------------------------------------------------------- 결과

@dataclass(frozen=True, slots=True)
class ExampleInfo:
    """예제 데이터와 함께 저장하는 것(`meta.json`의 import.example). answer = 찾아야 할 값, start = 만들 때의 시작값, unseen = 정답을
    시작값에서 옮겼지만 이 곡선에는 나타나지 않는 값."""
    answer: tuple[tuple[str, float], ...] = ()
    start: tuple[tuple[str, float], ...] = ()
    unseen: tuple[tuple[str, float], ...] = ()

    @property
    def values(self) -> dict[str, float]:
        return {**dict(self.unseen), **dict(self.answer)}

    @staticmethod
    def of(meta: Mapping[str, Any]) -> "ExampleInfo | None":
        """데이터의 meta.json → 예제 정보. 예제 데이터가 아니면 None."""
        raw = (meta.get("import") or {}).get("example") if isinstance(meta.get("import"), dict) else None
        if not isinstance(raw, dict):
            return None
        return ExampleInfo(*(tuple((str(k), float(v)) for k, v in raw.get(f) or ()) for f in ("answer", "start", "unseen")))


@dataclass(frozen=True, slots=True)
class ExampleResult:
    """한 번의 [예제 하중 추가]·[예제 데이터 넣기]가 한 일. added = 새로 만든 케이스, filled = 데이터를 넣은 케이스, kept = 이미 데이터가
    있어 그대로 둔 케이스, materials = 재료 표의 빈칸에 넣은 시작값, waiting = 시험 모델을 확정하지 않아 건너뛴 시편."""
    added: tuple[str, ...] = ()
    filled: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    materials: tuple[tuple[str, float], ...] = ()
    waiting: tuple[str, ...] = ()


@dataclass(frozen=True, eq=False, slots=True)
class _Made:
    case: CaseSpec
    curves: tuple[CurveSeries, ...]
    info: ExampleInfo


def _refuse(code: ErrorCode, message: str, path: str = "example") -> MatfitError:
    return MatfitError(code, message, issues=(Issue(code, path, message),))


def number(v: float) -> str:
    """화면 글의 숫자(유효 숫자 4자리)."""
    return f"{v:.4g}" if abs(v) < 1e4 else f"{float(f'{v:.4g}'):g}" if abs(v) >= 1e6 else f"{float(f'{v:.4g}'):.0f}"


def _answers(info: ExampleInfo, test_id: str) -> tuple[list[str], list[str]]:
    """(속도와 무관한 정답, 속도 항의 정답) 글 — "emc.static_e 23000(시작값 20000)"."""
    kind, start = TEST_KINDS.get(test_id), dict(info.start)
    out: tuple[list[str], list[str]] = ([], [])
    for k, v in info.answer:
        rate = kind is not None and kind.rate_by_stage and k.partition(".")[2] in kind.rate_params
        out[rate].append(f"{k} {number(v)}" + (f"(시작값 {number(start[k])})" if k in start else ""))
    return out


def answer_text(info: ExampleInfo, test_id: str) -> str:
    """찾아야 할 값 모두 — 해석 계획을 돌려 되찾는지 견줄 정답."""
    fixed, rates = _answers(info, test_id)
    if not info.answer:
        return "지금 재료 값으로는 이 시험의 곡선에 나타나는 재료 값이 없습니다"
    return "찾아야 할 값: " + ", ".join(fixed + [f"속도 항 {r}" for r in rates])


def answer_guide(info: ExampleInfo, test_id: str) -> str:
    """`answer_text`를 한두 줄로 줄이고(속도 항은 개수만) 견주는 법을 붙인 글."""
    kind = TEST_KINDS.get(test_id)
    fixed, rates = _answers(info, test_id)
    if not info.answer or kind is None:
        return answer_text(info, test_id) + ("." if info.answer else " — 다른 조건으로 맞춘 값을 견주는 데 쓰세요.")
    values = "찾아야 할 값: " + ", ".join(fixed + ([f"속도 항 {len(rates)}개"] if rates else [])) + "."
    if rates:
        return f"{values} 시험용 가상 솔버에서 한 속도 카드로 맞추면 속도 항만큼 커진 값이 나옵니다. {REAL_SOLVER}"
    after = kind.rate == "dynamic" and not kind.rate_by_stage
    where = "정적 단계의 확정값을 받는 단계에서 " if after else ""
    alone = next((f" 앞 단계가 없으면 {k} 대신 {k.partition('.')[0]}.static_e를 찾으세요." for k, _v in info.answer
                  if after and k.endswith(".dynamic_e")), "")
    return f"{values} 시험용 가상 솔버(mock_test)로 {where}이 변수만 찾으면 이 값에 가깝게 나와야 합니다.{alone} {REAL_SOLVER}"


def filled_text(materials: Sequence[tuple[str, float]]) -> str:
    """재료 표의 빈칸에 넣은 시작값(`ExampleResult.materials`) 글: 재료 이름, 한두 칸만 채운 재료는 칸까지("emc.tens_strain")."""
    of: dict[str, list[str]] = {}
    for k, _v in materials:
        of.setdefault(k.partition(".")[0], []).append(k)
    return ", ".join(name for mat, keys in of.items() for name in (keys if len(keys) <= 2 else [mat]))


# ---------------------------------------------------------------- 재료 값

def _amounts(package: PackageSpec) -> dict[str, float]:
    """재료 이름 → 두께 합(가져온 모델은 연결한 재료의 부피 합)."""
    out: dict[str, float] = {}
    if (imp := package.imported) is not None:
        volume = {p.pid: abs(float(p.volume_mm3)) for p in imp.parts}
        for lk in imp.links:
            if lk.mode == "link" and lk.material:
                out[lk.material] = out.get(lk.material, 0.0) + volume.get(lk.pid, 0.0)
        return out
    for la in package.layers:
        if la.material:
            out[la.material] = out.get(la.material, 0.0) + float(la.thickness_mm)
    return out


def _own(values: Values, material: str) -> dict[str, float]:
    """재료 하나의 {이름: 값}."""
    return {n: v for k, v in values.items() for owner, _, n in (k.partition("."),) if owner == material}


def _start_of(package: PackageSpec, material: str, mode: str) -> dict[str, float]:
    """재료 표가 비었을 때 넣을 시작값."""
    if is_tape(package):
        return dict(_TAPE if mode == "cohesive" else _METAL)
    if is_compression(package):
        return dict(_CYLINDER)
    if mode == BALL_LAYER:
        return dict(_BALLS)
    die = material.startswith(("die", "si"))
    base = _DIE if die else _MOLD
    if mode == BRITTLE:                             # 파단변형률은 쓰지 않는다
        return {n: base[n] for n in _NEEDED} | {STRENGTH: 400.0 if die else 130.0}
    return {**base, **(_PLASTIC if mode in ("plastic", "plastic_erosion") else {})}


def missing_values(m: ProjectManifest, package: PackageSpec, breaks: bool = False) -> dict[str, float]:
    """이 시편의 재료 가운데 꼭 있어야 할 값이 빈 재료의 빈칸에 넣을 시작값. 값이 다 있는 재료, 재료카드를 적용한 재료와 적혀 있는
    값은 건드리지 않는다. 값을 일부 적은 재료는 꼭 있어야 할 칸만 채운다: 적혀 있는 값과 어울리지 않는 재료가 되지 않게. `breaks`면 정답을 가질 재료(가장
    두꺼운 것)의 파손 변형률도 꼭 있어야 할 칸이다."""
    modes = dict(effective_material_modes(package, m.material_cards))
    base, linked = m.baseline.as_dict(), {lk.material for lk in m.material_cards}
    out: dict[str, float] = {}
    for mat in _amounts(package):
        mode = modes.get(mat, "auto")
        own = _own(base, mat)
        needed = [n for n in (*_NEEDED, *_NEEDED_BY_MODE.get(mode, ())) if n not in own]
        if mat in linked or not needed:
            continue
        start = _start_of(package, mat, mode)
        for n in needed if own else start:
            pair = _PAIRS.get(n, "")                 # 전단 값만 비었으면 적혀 있는 인장 값에 맞춰 키우거나 줄인다(거꾸로도)
            out[f"{mat}.{n}"] = start[n] * (own[pair] / start[pair] if pair in own else 1.0)
    if breaks and (found := _movable(m, package, {**out, **base})):
        mat, own = found[0]
        if mat not in linked and modes.get(mat, "auto") in _BREAK_MODES and not any(n in own for n in _BREAKS):
            out |= {f"{mat}.{n}": v for n, v in _start_of(package, mat, modes.get(mat, "auto")).items() if n in _BREAKS}
    return out


def _movable(m: ProjectManifest, package: PackageSpec, values: Values) -> list[tuple[str, dict[str, float]]]:
    """정답을 가질 수 있는 (재료, 그 재료 모델이 쓰는 값), 두꺼운 것부터. 찾을 수 없는 원본 카드·탄성·볼층 등가 모드는 뺀다."""
    modes = dict(effective_material_modes(package, m.material_cards))
    amounts = sorted(_amounts(package).items(), key=lambda a: -a[1])
    return [(mat, {n: v for n, v in _own(values, mat).items() if mode_uses(mode, n)}) for mat, _amount in amounts
            if (mode := modes.get(mat, "auto")) not in ("elastic", BALL_LAYER, CARD_MODE)]


def _answer_values(m: ProjectManifest, package: PackageSpec, move: Callable[[Values], dict[str, float]] | None,
                   start: Values) -> dict[str, float]:
    """정답 {재료.이름: 값}: 옮길 값이 있는 재료 하나(가장 두꺼운 것)의 값만 옮긴다."""
    for mat, own in _movable(m, package, start) if move is not None else ():
        if moved := move(own):
            return {f"{mat}.{n}": v for n, v in moved.items()}
    return {}


# ---------------------------------------------------------------- 곡선 다듬기

def _peak(c: CurveSeries) -> int:
    return int(np.argmax(np.abs(c.y)))


def _upto(c: CurveSeries, end: float) -> CurveSeries:
    """`end`까지 자른 곡선(끝점은 보간)."""
    if end >= float(c.x[-1]):
        return c
    keep = c.x < end * (1 - 1e-9)
    return replace(c, x=np.append(c.x[keep], end), y=np.append(c.y[keep], np.interp(end, c.x, c.y)))


def _even(c: CurveSeries, step: float) -> CurveSeries:
    """점 간격이 `step` 이하인 고른 간격의 곡선(하중계 기록처럼)."""
    n = max(math.ceil(float(c.x[-1] - c.x[0]) / step), 200)
    x = np.linspace(float(c.x[0]), float(c.x[-1]), n + 1)
    return replace(c, x=x, y=np.interp(x, c.x, c.y))


def _bends(c: CurveSeries) -> float | None:
    """처음부터 그은 기울기가 처음 기울기의 85 % 아래로 떨어지는 변위(균열이 자라기 시작한 곳), 없으면 None."""
    slope = np.abs(c.y[1:]) / c.x[1:]
    low = np.flatnonzero(slope < 0.85 * slope[0])
    return float(c.x[1 + int(low[0])]) if low.size else None


def _loaded_until(c: CurveSeries) -> float:
    """하중이 최대의 5 % 아래로 잦아드는 시각(끝까지 걸려 있으면 마지막 시각)."""
    on = np.flatnonzero(np.abs(c.y) >= 0.05 * float(np.abs(c.y).max()))
    return float(c.x[min(int(on[-1]) + 1, c.x.size - 1)])


# ---------------------------------------------------------------- 서비스

class ExampleLoadService:
    """[예제 하중 추가]·[예제 데이터 넣기]. `respond(시뮬레이션 케이스, 확정 스냅샷)` = 시험용 가상 솔버의 곡선 {이름: 곡선}."""

    def __init__(self, files: ProjectFiles, registry: Registry, catalog: ProfileCatalog, projects: ProjectService,
                 links: RecipeLinkService, respond: Respond) -> None:
        self._files, self._registry, self._catalog = files, registry, catalog
        self._projects, self._links, self._respond = projects, links, respond

    # -------------------------------------------------------------- 읽기

    def info(self, case_id: str) -> ExampleInfo | None:
        """케이스의 데이터가 예제 데이터면 그 정보, 아니면 None."""
        case = self._projects.load().case(case_id)
        return self._info(case) if case is not None else None

    def _info(self, case: CaseSpec) -> ExampleInfo | None:
        meta = self._meta(case)
        return ExampleInfo.of(meta) if meta is not None else None

    def _meta(self, case: CaseSpec) -> dict[str, Any] | None:
        if case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            return None
        try:
            meta = json.loads(self._files.read_bytes(dataset_meta_path(case.dataset_id)))
        except ValueError:
            return None
        return meta if isinstance(meta, dict) else None

    # -------------------------------------------------------------- 만들기

    def add(self, kind: str, condition_id: str, package_ids: Sequence[str]) -> ExampleResult:
        """조건(시험 레시피)과 시편마다 그 시험의 예제 하중 케이스를 만들고 예제 데이터를 넣는다. 다시 누르면 없는 것만 만든다. 시험
        모델을 확정하지 않은 시편은 건너뛰고, 확정한 시편이 하나도 없으면 INVALID_STATE(먼저 할 일을 적은 글)."""
        method = condition_method(condition_id)
        combos = {p: self._links.combo_status(kind, method, p) for p in dict.fromkeys(package_ids)}
        ready = {p: st for p, st in combos.items() if st.state == "확정" and st.recipe_hash}
        if not ready:
            raise _refuse(ErrorCode.INVALID_STATE, f"먼저 [시험 레시피 확정]을 누르세요({', '.join(combos) or method} 확정 전) — "
                                                   "예제 시험 데이터는 확정한 시험 모델로 계산합니다")
        before = {s.specimen_id for s in self._projects.load().specimens}
        fresh: list[_Made] = []
        late: list[_Made] = []
        kept: list[str] = []
        blanks: dict[str, float] = {}
        try:
            for p, st in ready.items():
                snapshot = self._links.service(kind).confirmed(st.combo_id, st.recipe_hash)    # type: ignore[union-attr]
                for case in self._new_cases(kind, condition_id, p, snapshot, [m.case for m in fresh]):
                    now = self._projects.load().case(case.case_id)
                    if now is not None and now.dataset_id is not None:
                        kept.append(case.case_id)
                        continue
                    made = self._make(now or case, [*fresh, *late], blanks)
                    (fresh if now is None else late).append(made)
        except MatfitError:
            self._projects.drop_unused_specimens({s.specimen_id for s in self._projects.load().specimens} - before)
            raise
        self._fill_blanks(blanks)
        first = [t for t in dict.fromkeys(m.case.test_id for m in fresh) if not self._has_cases(t)]
        for made in fresh:
            self._projects.add_case(made.case, join_stages=False)
        for made in (*fresh, *late):
            self._register(made)
        for test_id in first:                    # 케이스가 없던 시험의 피팅 단계만 채운다(4번 탭의 새 단계와 같은 고르기)
            for cid in fit_cases(self._projects.load(), test_id, clear=clear_curves(self._projects)):
                self._projects.join_stages(cid)
        return ExampleResult(tuple(m.case.case_id for m in fresh), tuple(m.case.case_id for m in (*fresh, *late)), tuple(kept),
                             tuple(blanks.items()), tuple(p for p in combos if p not in ready))

    def fill(self, case_id: str) -> ExampleResult:
        """케이스 하나에 예제 데이터를 넣는다(하중은 케이스의 속도·질량 그대로). 예제 데이터가 이미 있으면 다시 만든다. 실제 시험 데이터가
        있거나 시험 레시피를 확정하지 않은 케이스면 INVALID_STATE."""
        case = self._projects.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if case.dataset_id is not None and self._info(case) is None:
            raise _refuse(ErrorCode.INVALID_STATE, f"{case_id}에 등록한 시험 데이터가 있어 예제 데이터를 넣지 않았습니다", "dataset_id")
        link = link_for(case)
        if link is None or link.linked(case) is None:
            raise _refuse(ErrorCode.INVALID_STATE, f"{case_id}: 먼저 2. 모델에서 [시험 레시피 확정]을 누르세요 — 예제 시험 데이터는 확정한 "
                                                   "시험 모델로 계산합니다", "test_recipe")
        blanks: dict[str, float] = {}
        made = self._make(case, (), blanks)
        self._fill_blanks(blanks)
        self._register(made)
        return ExampleResult((), (case_id,), (), tuple(blanks.items()))

    # -------------------------------------------------------------- 케이스

    def _new_cases(self, kind: str, condition_id: str, package_id: str, snapshot: Any, planned: Sequence[CaseSpec]) -> list[CaseSpec]:
        """조건·시편의 예제 케이스(저장 안 함, 확정본에 연결). 같은 조건·시편에 이미 만든 예제가 있으면 그 이름을 쓴다."""
        m = self._projects.load()
        specimen = self._projects.specimen_for(package_id)
        base = self._links.case_for_condition(kind, condition_id, "ex", specimen)
        link = link_for(base)
        assert link is not None
        known = [*m.cases, *planned]
        out: list[CaseSpec] = []
        for test_id in self._tests(link, base):
            of_test = link.retarget(base, test_id)
            for ex in EXAMPLES[test_id].loads if test_id in EXAMPLES else ():
                name = "ex_" + ex.tag.format(target=package_id)
                mine = [c for c in known if c.case_id == name or c.case_id.startswith(f"{name}_")]
                cid = next((c.case_id for c in mine if (c.specimen_id, c.condition_id, c.test_id)
                            == (specimen, condition_id, test_id)), None) or _free(name, {c.case_id for c in known})
                load = tuple(sorted({**dict(of_test.load), **dict(ex.load)}.items()))
                case = link.link_case(replace(of_test, case_id=cid, load=load, role=ex.role), snapshot)
                known.append(case)
                out.append(case)
        return out

    @staticmethod
    def _tests(link: RecipeLink, base: CaseSpec) -> tuple[str, ...]:
        """조건 하나가 받는 시험: 케이스마다 방식을 고르는 연결(압축)은 같은 탭의 시험 모두, 그 밖은 조건의 시험."""
        if not link.per_case_test:
            return (base.test_id,)
        tab = TEST_KINDS.require(base.test_id).model_tab
        return tuple(k.test_id for k in TEST_KINDS.all(include_legacy=False) if k.recipe_link == link.kind and k.model_tab == tab)

    def _has_cases(self, test_id: str) -> bool:
        return any(c.test_id == test_id for c in self._projects.load().cases)

    # -------------------------------------------------------------- 곡선

    def _make(self, case: CaseSpec, made: Sequence[_Made], blanks: dict[str, float]) -> _Made:
        """케이스의 예제 곡선. `blanks`에는 재료 표의 빈칸에 넣어야 하는 시작값을 더한다."""
        m = self._projects.load()
        ex = EXAMPLES.get(case.test_id)
        specimen = next((s for s in m.specimens if s.specimen_id == case.specimen_id), None)
        package = m.package(specimen.package_id) if specimen is not None else None
        if ex is None or package is None:
            raise _refuse(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id}: 예제 데이터가 없는 시험이거나 시편을 찾을 수 없습니다")
        blanks |= missing_values(m, package, ex.breaks)
        start = {**blanks, **m.baseline.as_dict()}
        # 이미 만든 예제 데이터의 정답이 있으면 그 값을 쓴다: 같은 재료의 시험들이 서로 맞고, 그사이 재료 표의 시작값이 바뀌어도(맞춘 값을
        # 넣음) 정답은 그대로다
        infos = [*(i for c in m.cases if (i := self._info(c)) is not None), *(x.info for x in made)]
        known = {k: v for i in infos for k, v in i.values.items()}
        first = _answer_values(m, package, ex.answer, start)
        more = _answer_values(m, package, ex.otherwise, start)
        answer = {**{k: known.get(k, v) for k, v in first.items()}, **{k: known[k] for k in more if k in known}}
        got = self._solve(m, case, ex, package, start, answer)
        if more and not got.info.answer and not set(first) & set(known):
            got = self._solve(m, case, ex, package, start, {**answer, **more})
        return got

    def _solve(self, m: ProjectManifest, case: CaseSpec, ex: ExampleSet, package: PackageSpec, start: Values, answer: Values) -> _Made:
        """정답 재료 값으로 푼 곡선과, 그 곡선에 나타나는 정답."""
        case = replace(case, dataset_id=None)
        m = replace(m, cases=(*(c for c in m.cases if c.case_id != case.case_id), case),
                    baseline=ParameterSet.of({**start, **answer}))
        run = _CaseRun(self, m, case, package, start)
        curve = self._curve(run, ex, package)
        x, top = curve.x, float(np.abs(curve.y).max())
        if not top > 0:
            raise _refuse(ErrorCode.NUMERICAL_FAILURE, f"케이스 {case.case_id}: 예제 곡선의 하중이 0입니다 — 하중과 재료 값을 확인하세요")

        def seen(keys: Sequence[str]) -> bool:
            back = run.again({k: start.get(k) for k in keys})
            return back is None or float(np.abs(np.interp(x, back.x, back.y, right=0.0) - curve.y).max()) >= SEEN * top

        shown = {k: v for k, v in answer.items() if start.get(k) != v}
        out = {k for k in shown if not seen(_with_partner(k, shown))}
        info = ExampleInfo(tuple((k, v) for k, v in shown.items() if k not in out),
                           tuple((k, start[k]) for k in shown if k in start and k not in out),
                           tuple((k, v) for k, v in answer.items() if k in out or k not in shown))
        curves = tuple(replace(curve, y=curve.y * s, synthetic=True, source_sha256=None, history=(), label=f"r{i + 1:02d}")
                       for i, s in enumerate(SCATTER))
        return _Made(case, curves, info)

    def _curve(self, run: "_CaseRun", ex: ExampleSet, package: PackageSpec) -> CurveSeries:
        kind = TEST_KINDS.require(run.case.test_id)
        if kind.x_axis == AxisKind.TIME.value:
            window = max(float(dict(run.case.load)["end_time"]), ex.lasts_s)
            for _ in range(4):                               # 하중이 잦아들 때까지 해석 시간을 늘린다
                c = run.at_time(window)
                end = _loaded_until(c)
                if end < float(c.x[-1]) or float(c.x[-1]) < 0.99 * window:
                    break
                window *= 2.0
            shortest = max(ex.lasts_s, 1.2 * window_s(kind.lowpass_hz) if kind.lowpass_hz else 0.0)
            return _even(_upto(c, max(1.15 * end, shortest)), min(1e-6, end / 200))
        tall = package.compression or package.imported
        reach = ex.reach_mm or ex.reach_ratio * (float(tall.height_mm) if tall is not None else 1.0)
        c = first = run.at_reach(reach)
        if ex.grows:                                         # 균열이 자라 기울기가 꺾인 뒤까지 누른다
            for _ in range(6):
                if (bend := _bends(c)) is not None and 1.6 * bend <= reach:
                    return _upto(c, 1.6 * bend)
                reach *= 2.0
                c = run.at_reach(reach)
            return first                                     # 연한 점착제의 ENF처럼 균열이 자라지 않는다: 처음 변위까지만
        i = _peak(c)
        return _upto(c, AFTER_BREAK * float(c.x[i])) if i < c.x.size - 1 else c

    # -------------------------------------------------------------- 저장

    def _fill_blanks(self, blanks: Values) -> None:
        now = self._projects.load().baseline.as_dict()
        if new := {k: v for k, v in blanks.items() if k not in now}:
            self._projects.update_baseline(new)

    def _register(self, made: _Made) -> None:
        self._projects.add_example_curves(made.case.case_id, made.curves, {"example": made.info})


def _with_partner(key: str, shown: Values) -> tuple[str, ...]:
    """시작값으로 되돌려 볼 값들: 속도 항은 짝(강도 기울기와 기준 속도 등)이 함께 있어야 해 함께 되돌린다."""
    mat, _, name = key.partition(".")
    pairs = (("coh_t1", "coh_edot_t"), ("coh_g1c_inf", "coh_edot_g1"), ("coh_s1", "coh_edot_s"), ("coh_g2c_inf", "coh_edot_g2"),
             ("cs_c", "cs_p"))
    return next((tuple(k for n in p if (k := f"{mat}.{n}") in shown) for p in pairs if name in p), (key,))


def _free(name: str, taken: set[str]) -> str:
    new, n = name, 2
    while new in taken:
        new, n = f"{name}_{n}", n + 1
    return new


class _CaseRun:
    """케이스 하나를 시험용 가상 솔버로 푼다: 확정한 시험 모델을 한 번 컴파일하고, 하중과 재료 값을 바꿔 가며 부른다."""

    def __init__(self, service: ExampleLoadService, m: ProjectManifest, case: CaseSpec, package: PackageSpec, start: Values) -> None:
        s = self._s = service
        self._m, self.case, self._start = m, case, start
        self._values = m.baseline.as_dict()
        link = link_for(case)
        self._link = link
        method = condition_method(case.condition_id) if case.condition_id else None
        svc = s._links.service(link.kind) if link is not None else None
        try:
            mesh = getattr(svc.method(method), "mesh_id", None) if method and svc is not None else None  # type: ignore[attr-defined]
        except MatfitError:
            mesh = None
        self._profile = s._catalog.execution(EXAMPLE_PROFILE)
        self._recipe = RecipeSpec(1, "example", 1, EXAMPLE_PROFILE,
                                  ProjectInputs(package.package_id, MATERIAL_MODEL, mesh or DEFAULT_MESH), stages=())
        self._plan: Any = None                                   # 처음 푼 하중으로 컴파일한 계획(확정본·재료·메쉬)
        self._builder: ModelBuilder | None = None
        self._last: tuple[BuiltModel, Any] | None = None

    def _solve(self, load: Values) -> CurveSeries:
        s = self._s
        case = replace(self.case, load=tuple(sorted({**dict(self.case.load), **load}.items())))
        if self._builder is None:
            m = replace(self._m, cases=tuple(case if c.case_id == case.case_id else c for c in self._m.cases))
            plan = self._plan = RecipeCompiler(
                s._registry, m, s._catalog, s._files, s._links.services,
                card_reader=lambda cid, sha: read_project_card(s._files, cid, sha)
            ).compile(self._recipe, self._profile, recipe_sha256="", mode="verify", case_ids=(case.case_id,))
            self._builder = ModelBuilder(s._registry, plan.package, plan.mesh, plan.link_snapshots(),
                                         package_mesh=package_mesh_loader(s._files))
        built = self._builder.build(case)
        self._last = built, self._builder.snapshot_for(case)
        return self._respond(self._values)

    def _respond(self, values: Values) -> CurveSeries:
        assert self._last is not None
        (built, snapshot), plan = self._last, self._plan
        model = self._s._registry.get("material", MATERIAL_MODEL)
        state = with_raw_cards(model.resolve(ParameterSet.of(dict(values)), plan.material_modes,        # type: ignore[attr-defined]
                                             material_rate(built.case.test_id)), plan.raw_cards)
        context = case_card_context(_mid_card_context(self._profile.solver_ref, plan.package), built.case, plan.link_snapshots())
        curves = self._s._respond(SimulationCase("example", built.case, built.setup, built.geometry, built.mesh, state, context), snapshot)
        return curves[built.profile.curve]

    def at_time(self, end_s: float) -> CurveSeries:
        return self._solve({"end_time": end_s})

    def at_reach(self, end_mm: float) -> CurveSeries:
        """끝 변위까지 누른 하중–변위(테이프 정적의 속도와 시간은 연결이 정한다)."""
        auto = self._link.auto_load(self._s._files, self._m, self.case, end_mm) if self._link is not None else None
        return self._solve(auto if auto is not None else {"end_time": end_mm / float(dict(self.case.load)["velocity"])})

    def again(self, changed: Mapping[str, float | None]) -> CurveSeries | None:
        """마지막 모델을 재료 값 일부(None = 지움)만 바꿔 다시 푼 곡선. 풀 수 없는 값이면 None."""
        values = {k: v for k, v in {**self._values, **changed}.items() if v is not None}
        try:
            return self._respond(values)
        except MatfitError:
            return None


__all__ = ["EXAMPLES", "ExampleInfo", "ExampleLoad", "ExampleLoadService", "ExampleResult", "ExampleSet", "answer_guide",
           "answer_text", "filled_text", "missing_values", "number"]

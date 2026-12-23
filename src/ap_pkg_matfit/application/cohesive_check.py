"""점착 요소 1개 확인(계약 stage26-tape-cohesive §9): 값 모으기 → 덱 폴더 쓰기 → 돌린 결과와 기댓값 비교.

`*MAT_240` 카드의 필드 순서·부호·속도식을 솔버가 우리와 같게 읽는지 본다. 기댓값은 카드에 쓰는 필드를 `domain.cohesive`
법칙에 넣어 만든다. 판정은 네 가지다: 초기 강성, 최대 응력, 파괴 에너지, 외부 일 곡선 모양(평탄 구간 몫 fg까지 본다).
솔버 글·판독은 `CohesiveCheckIO`, 파일은 `ProjectFiles`(확인 폴더 기준)가 맡는다.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any, Literal

import numpy as np

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.cohesive import (
    COH_PARAMS, COH_REQUIRED, COHESIVE, ModeLaw, law_from_fields, uses_param, work_at,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import MaterialModel, ParameterSet

from .knowledge_service import KnowledgeService
from .ports import CardContext, CohesiveCheckIO, CohesiveCheckRun, MaterialEncoder, ProjectFiles

CHECK_FILE = "check.json"
CHECK_KIND = "matfit_cohesive_check"
CHECK_SCHEMA = 2                   # 2 = 기댓값에 초기 강성·d1·d2, 덱에 시간 간격 배율·출력 간격
MATERIAL = "tape"                  # 확인 덱의 재료 키(재료 번호 1)
AREA_MM2 = 1.0
REQUIRED = ("rho", "nu", "static_e", *COH_REQUIRED)
RATE_PARAMS = ("coh_t1", "coh_s1", "coh_g1c_inf", "coh_g2c_inf")
END_FACTOR = 1.2                   # 끝 변위 = 파단 변위 × 이 값
MIN_STEPS = 20_000                 # 케이스마다 확보할 계산 스텝 수
MIN_YIELD_STEPS = 200              # 그중 항복 변위 d1까지의 스텝 수
HISTORY_ROWS = 1000                # `glstat` 줄 수(d1까지 MIN_YIELD_ROWS가 안 되면 더 촘촘히)
MIN_YIELD_ROWS = 20
MAX_STEPS = 2_000_000
TSSFAC = 0.9
KINETIC_LIMIT = 0.01               # 위 면 운동 에너지가 파괴 에너지의 이 몫을 넘으면 경고
TOLERANCE = 0.02                   # 최대 응력·파괴 에너지·일 곡선
STIFFNESS_TOLERANCE = 0.05
_ELASTIC = 0.9                     # 초기 강성을 구하는 구간의 끝(d1에 대한 몫 — 강도가 조금 낮아도 항복 전만 보게)
_END_REACHED = 0.98                # 이력이 끝 시각의 이 몫까지 있어야 끝까지 돈 것으로 본다
_TAIL = 0.05                       # 파단했는지 보는 끝 구간(끝 시각에 대한 몫)
_TAIL_STRESS = 0.01                # 끝 구간 평균 응력이 기댓값의 이 몫보다 크면 아직 붙어 있는 것
_AXES: Mapping[str, Literal["x", "z"]] = {"tension": "z", "shear": "x"}


@dataclass(frozen=True, slots=True)
class CheckCase:
    """확인 계산 하나와 기댓값. `rate` = 변형률 속도 1/s(속도 항을 켠 케이스만, 아니면 None)."""
    name: str
    direction: str                 # tension | shear
    rate: float | None
    velocity_mm_s: float
    end_time_s: float
    end_displacement_mm: float
    tssfac: float                  # 시간 간격 배율(끝 시각이 정해진 속도 케이스는 낮춰서 스텝 수를 확보)
    history_dt_s: float            # `glstat` 출력 간격
    steps: int                     # 추정 계산 스텝 수
    initial_stiffness_mpa_mm: float            # 강성 계수 ÷ 두께
    max_stress_mpa: float
    fracture_energy_n_mm: float
    yield_displacement_mm: float               # d1: 최대 응력에 닿는 변위
    plateau_end_displacement_mm: float         # d2: 평탄 구간의 끝
    failure_displacement_mm: float             # df: 파단


@dataclass(frozen=True, slots=True)
class CheckPlan:
    family: str
    thickness_mm: float
    rate: float | None
    values: tuple[tuple[str, float], ...]
    cases: tuple[CheckCase, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CaseResult:
    name: str
    status: str                    # pass | fail | missing
    initial_stiffness_mpa_mm: float | None = None      # 항복 전 기록이 모자라면 None
    max_stress_mpa: float | None = None
    fracture_energy_n_mm: float | None = None
    stiffness_error: float | None = None       # (결과 − 기댓값) ÷ 기댓값
    stress_error: float | None = None
    energy_error: float | None = None
    curve_error: float | None = None           # 외부 일 곡선의 최대 차이 ÷ 파괴 에너지
    message: str = ""


def missing_values(values: Mapping[str, float]) -> tuple[str, ...]:
    return tuple(n for n in REQUIRED if n not in values)


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


def make_case(name: str, direction: str, mode: ModeLaw, dt: float, h: float, rate: float | None = None) -> CheckCase:
    """한 방향 법칙 → 케이스. `dt` = 추정 한계 시간 간격 s(실제 간격 = `tssfac`·dt).

    속도 항이 없으면 끝 시각을, 있으면(끝 시각 = 끝 변위 ÷ (rate·두께)) `tssfac`를 정해 스텝 수를 확보한다."""
    stress, d1, d2, df = mode.points(h, rate)
    dist = END_FACTOR * df
    need = max(MIN_STEPS, MIN_YIELD_STEPS * dist / d1)
    end = need * dt if rate is None else dist / (rate * h)
    tssfac = min(TSSFAC, end / (need * dt))
    rows = max(HISTORY_ROWS, MIN_YIELD_ROWS * dist / d1)
    return CheckCase(name, direction, rate, dist / end, end, dist, tssfac, end / rows, math.ceil(end / (tssfac * dt)),
                     mode.modulus / h, stress, mode.energy_at(rate), d1, d2, df)


def _case_warnings(c: CheckCase, rho: float, h: float) -> list[str]:
    out = []
    if c.steps > MAX_STEPS:
        stiff = c.rate is None or c.tssfac < TSSFAC        # 항복 변위가 아주 작아 늘어난 스텝
        out.append(f"{c.name}: 추정 스텝 수가 {c.steps:,}개로 많습니다({MAX_STEPS:,}개 초과) — "
                   + ("강성 계수(coh_e·coh_g)를 낮추면 줄어듭니다" if stiff else "변형률 속도를 올리면 줄어듭니다"))
    kinetic = 0.5 * (rho * h / 2) * c.velocity_mm_s ** 2
    if kinetic > KINETIC_LIMIT * c.fracture_energy_n_mm:
        out.append(f"{c.name}: 위 면의 운동 에너지가 약 {kinetic:.3g} N/mm로 파괴 에너지의 "
                   f"{kinetic / c.fracture_energy_n_mm:.1%}라 외부 일에 섞입니다({KINETIC_LIMIT:.0%} 초과) — "
                   "변형률 속도를 낮춰서 비교하세요")
    return out


def _stiffness(case: CheckCase, d: np.ndarray, w: np.ndarray, stress: float) -> float | None:
    """항복 전(0 < δ ≤ 0.9·d1) 외부 일 W = W0 + ½·K·δ²·면적의 최소제곱 K. W0 = 위 면이 처음 움직일 때의 운동 에너지.
    결과가 더 일찍 항복했으면(`stress`/K < d1) 구간을 줄여 다시 구한다."""
    end, k = _ELASTIC * case.yield_displacement_mm, None
    while np.count_nonzero(sel := d <= end) >= 3:
        x = d[sel] ** 2 / 2
        x = x - x.mean()
        k = float(x @ w[sel] / (x @ x)) / AREA_MM2
        if k <= 0 or stress <= 0 or _ELASTIC * stress / k >= 0.99 * end:
            break
        end = _ELASTIC * stress / k
    return k


def judge(case: CheckCase, work: np.ndarray) -> CaseResult:
    """외부 일 [[t, W], …] → 판정. 변위 δ = 속도·t, 파괴 에너지 = 끝의 W ÷ 면적, 최대 응력 = max(ΔW/Δδ) ÷ 면적(끝 변위의
    1/1000보다 촘촘한 기록은 그 간격으로 묶는다 — ASCII 자릿수 때문에 생기는 잡음), 일 곡선 = 법칙의 적분과의 최대 차이."""
    a = np.asarray(work, dtype=float).reshape(-1, 2)
    a = a[~(a[:, 0] <= 0)]                     # t = 0 줄은 위 면이 움직이기 전이라 뺀다
    if len(a) < 3 or not np.isfinite(a).all():
        return CaseResult(case.name, "fail", message="결과 이력이 비었거나 숫자가 아닌 값이 있습니다")
    t, w = a[:, 0], a[:, 1]
    d = case.velocity_mm_s * t
    grid = np.linspace(d[0], d[-1], HISTORY_ROWS + 1)
    stress = float(np.max(np.diff(np.interp(grid, d, w)) / np.diff(grid))) / AREA_MM2
    energy = float(w[-1]) / AREA_MM2
    stiffness = _stiffness(case, d, w, stress)
    ek = None if stiffness is None else stiffness / case.initial_stiffness_mpa_mm - 1.0
    es = stress / case.max_stress_mpa - 1.0
    eg = energy / case.fracture_energy_n_mm - 1.0
    expected = work_at(d, case.max_stress_mpa, case.yield_displacement_mm, case.plateau_end_displacement_mm,
                       case.failure_displacement_mm)
    ec = float(np.max(np.abs(w / AREA_MM2 - expected))) / case.fracture_energy_n_mm
    k = min(int(np.searchsorted(t, t[-1] - _TAIL * case.end_time_s)), len(t) - 2)
    tail = float((w[-1] - w[k]) / (d[-1] - d[k])) / AREA_MM2
    why = []
    if t[-1] < _END_REACHED * case.end_time_s:
        why.append(f"계산이 끝까지 가지 않았습니다(끝 시각 {case.end_time_s:.4g} s 중 {t[-1]:.4g} s)")
    elif tail > _TAIL_STRESS * case.max_stress_mpa:
        why.append(f"요소가 끝까지 떨어지지 않았습니다(끝 구간에도 응력 {tail:.3g} MPa)")
    if ek is None:
        why.append("항복 전 기록이 모자라 초기 강성을 구할 수 없습니다(출력 간격을 줄이세요)")
    elif not abs(ek) <= STIFFNESS_TOLERANCE:
        why.append(f"초기 강성 오차 {ek:+.1%}")
    if not abs(es) <= TOLERANCE:
        why.append(f"최대 응력 오차 {es:+.1%}")
    if not abs(eg) <= TOLERANCE:
        why.append(f"파괴 에너지 오차 {eg:+.1%}")
    if not ec <= TOLERANCE:
        why.append(f"일 곡선 모양 차이 {ec:.1%}")
    return CaseResult(case.name, "fail" if why else "pass", stiffness, stress, energy, ek, es, eg, ec, "; ".join(why))


class CohesiveCheckService:
    """확인 폴더 하나(`files`·`io`의 루트)의 덱 쓰기와 비교."""

    def __init__(self, files: ProjectFiles, io: CohesiveCheckIO, model: MaterialModel, encoder: MaterialEncoder,
                 knowledge: KnowledgeService) -> None:
        self._files = files
        self._io = io
        self._model = model
        self._encoder = encoder
        self._knowledge = knowledge

    # -------------------------------------------------------------- 값·기댓값

    def values(self, family: str, overrides: Mapping[str, float]) -> dict[str, float]:
        """family 대표값(`rho`·`nu`·`static_e`·`coh_*`) ← 직접 준 값."""
        out: dict[str, float] = {}
        if family:
            fam = self._knowledge.catalog().family(family)
            if fam is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"참고값표에 없는 재료 종류: {family} — matfit knowledge families로 "
                                                       "목록을 보세요")
            out = {p.name: float(p.typical) for p in fam.params
                   if p.name in ("rho", "nu", "static_e", *COH_PARAMS) and not p.ratio_to}
        known = {s.name for s in self._model.parameters()}
        bad = sorted(k for k in overrides if k not in known or not uses_param(COHESIVE, k))
        if bad:
            raise _invalid(f"점착 요소 재료에 없는 값 이름: {', '.join(bad)}")
        return {**out, **{k: float(v) for k, v in overrides.items()}}

    def _state(self, values: Mapping[str, float], rated: bool) -> Any:
        return self._model.resolve(ParameterSet.of({f"{MATERIAL}.{k}": v for k, v in values.items()}),
                                   ((MATERIAL, COHESIVE),), "dynamic" if rated else "static")

    def plan(self, values: Mapping[str, float], thickness: float, rate: float | None = None,
             family: str = "") -> CheckPlan:
        miss = missing_values(values)
        if miss:
            raise _invalid(f"필수 값이 없습니다: {', '.join(miss)}")
        for what, x in (("두께", thickness), ("변형률 속도", rate)):
            if x is not None and not (math.isfinite(x) and x > 0):
                raise _invalid(f"{what} 값은 0보다 커야 합니다: {x:g}")
        if rate is not None and not any(values.get(p, 0.0) > 0 for p in RATE_PARAMS):
            raise _invalid(f"변형률 속도 케이스에는 속도 계수가 필요합니다: {', '.join(RATE_PARAMS)} 중 하나 이상과 그 기준 속도")
        cases = [c for r in ((None,) if rate is None else (None, rate)) for c in self._cases(values, thickness, r)]
        warn = [w for c in cases for w in _case_warnings(c, values["rho"], thickness)]
        return CheckPlan(family, float(thickness), rate, tuple(sorted(values.items())), tuple(cases), tuple(warn))

    def _cases(self, values: Mapping[str, float], h: float, rate: float | None) -> list[CheckCase]:
        fields = dict(self._state(values, rate is not None).materials[0].fields)
        law = law_from_fields(fields)
        assert law is not None                                 # cohesive 모드의 결과는 늘 emod를 갖는다
        dt = h * math.sqrt(law.rho / max(law.mode1.modulus, law.mode2.modulus))
        out = []
        for direction, mode in (("tension", law.mode1), ("shear", law.mode2)):
            name = direction if rate is None else f"{direction}_rate"
            try:
                out.append(make_case(name, direction, mode, dt, h, rate))
            except MatfitError as e:
                raise _invalid(f"{name}: {e.message}") from e
        return out

    # -------------------------------------------------------------- 덱 쓰기

    def write(self, plan: CheckPlan) -> CheckPlan:
        """케이스 폴더마다 `main.k`·`material.k`, 위에 `check.json`. 다른 파일은 지우지 않는다. 글을 모두 만든 뒤에 쓰고
        `check.json`을 맨 먼저 써서, 쓰다가 멈춘 폴더에도 다시 쓸 수 있다."""
        if self._io.occupied():
            if not self._files.exists(CHECK_FILE):
                raise _invalid(f"{CHECK_FILE}이 없는, 비어 있지 않은 폴더에는 쓰지 않습니다 — 새 폴더를 주세요")
            self._check_body()
        ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, ((MATERIAL, 1),))
        values = dict(plan.values)
        decks = []
        for c in plan.cases:
            run = CohesiveCheckRun(c.name, _AXES[c.direction], plan.thickness_mm, c.velocity_mm_s, c.end_time_s,
                                   c.history_dt_s, c.tssfac)
            card = self._encoder.encode(self._state(values, c.rate is not None), ctx).text
            decks += [(f"{c.name}/main.k", self._io.deck_text(run)), (f"{c.name}/material.k", card)]
        body = {"kind": CHECK_KIND, "schema": CHECK_SCHEMA, "unit_system": U.REQUIRED_UNIT_SYSTEM, "family": plan.family,
                "thickness_mm": plan.thickness_mm, "rate_1_s": plan.rate, "area_mm2": AREA_MM2, "values": values,
                "cases": [asdict(c) for c in plan.cases]}
        text = json.dumps(body, ensure_ascii=False, indent=2) + "\n"
        self._files.write_bytes_atomic(CHECK_FILE, text.encode("utf-8"), "cohesive_check")
        for rel, deck in decks:
            self._files.write_bytes_atomic(rel, deck.encode("utf-8"), "cohesive_check_deck")
        old = [c.name for c in plan.cases if self._io.result_files(c.name)]
        if not old:
            return plan
        note = f"예전 결과 파일이 남아 있습니다({', '.join(old)}) — 다시 돌린 뒤 비교하세요"
        return replace(plan, warnings=(*plan.warnings, note))

    # -------------------------------------------------------------- 비교

    def _check_body(self) -> Mapping[str, Any]:
        d = self._files.read_json(CHECK_FILE)
        if not isinstance(d, dict) or d.get("kind") != CHECK_KIND:
            raise _invalid(f"{CHECK_FILE}을 읽을 수 없습니다: 점착 요소 확인 파일이 아닙니다")
        return d

    def _read_check(self) -> tuple[CheckCase, ...]:
        if not self._files.exists(CHECK_FILE):
            raise MatfitError(ErrorCode.NOT_FOUND, f"{CHECK_FILE}이 없습니다 — matfit cohesive deck으로 만든 폴더를 주세요")
        d = self._check_body()
        if d.get("schema") != CHECK_SCHEMA:
            raise _invalid(f"{CHECK_FILE}이 다른 버전의 형식입니다 — matfit cohesive deck으로 다시 만드세요")
        try:
            cases = tuple(CheckCase(**c) for c in d["cases"])
            for c in cases:
                nums = (c.velocity_mm_s, c.end_time_s, c.initial_stiffness_mpa_mm, c.max_stress_mpa,
                        c.fracture_energy_n_mm, c.yield_displacement_mm)
                if c.direction not in _AXES or c.name not in (c.direction, f"{c.direction}_rate") \
                        or not all(math.isfinite(float(x)) and float(x) > 0 for x in nums) \
                        or not c.yield_displacement_mm <= c.plateau_end_displacement_mm < c.failure_displacement_mm:
                    raise ValueError(f"케이스 값 오류: {c.name}")
        except (KeyError, TypeError, ValueError) as e:
            raise _invalid(f"{CHECK_FILE}을 읽을 수 없습니다: {e}") from e
        return cases

    def compare(self) -> tuple[tuple[CheckCase, CaseResult], ...]:
        out = []
        for c in self._read_check():
            try:
                work = self._io.external_work(c.name)
            except MatfitError as e:
                out.append((c, CaseResult(c.name, "fail", message=e.message)))
                continue
            out.append((c, CaseResult(c.name, "missing", message="결과 없음") if work is None else judge(c, work)))
        return tuple(out)


__all__ = ["CHECK_FILE", "CaseResult", "CheckCase", "CheckPlan", "CohesiveCheckService", "judge", "make_case",
           "missing_values"]

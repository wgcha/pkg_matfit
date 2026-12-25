"""테이프 단계가 찾은 값을 같은 곡선에서 어림한 값과 견준 기록(계약 stage28-tape-impact §9 "확정값과 어림값 견주기").

정적 시험은 합격 기준 안에서 강도가 0.65 ~ 1.5배까지 달라질 수 있어, 합격한 값이 크게 틀려도 곡선만 봐서는 모른다. 그래서 단계가
끝날 때 [초기값 추정]과 같은 계산(`tape_fit`·`dupont_fit`)으로 어림한 값과 견주어 `<단계 결과 폴더>/estimate_check.json`에 남긴다.
어림하지 못한 케이스는 견주지 못했다는 것과 까닭을 같은 파일에 남긴다. 6번 탭·HTML 리포트·발행 기록·에이전트 요약은 이 파일의 글만
읽는다. 합격 판정에는 쓰지 않는다.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import numpy as np

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import Geometry
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import ObservationSet

from ._snapshot import run_dir
from .dupont_fit import NORMAL, SHEAR, DupontFit, frame_case, is_rated, solver_values
from .ports import ProjectFiles
from .recipe_compiler import RunPlan, StagePlan
from .tape_fit import LABELS, StartValue, TapeEstimate, TapeFit, fit_case, is_fit_param

FILE = "estimate_check.json"
FAR = 1.25                         # 찾은 값과 어림값이 이 비를 넘게 다르면 알린다
# 전단 강도가 어림값보다 클 때의 문턱. 5 kHz로 거른 곡선은 강도가 ±20 % 틀려도 합격하므로 더 일찍 알려야 한다. 어림한 전단 강도는 실제보다
# 작게 나오는 일이 거의 없어(계약 stage30 §6.2: 1 / 2 m/s에서 1.02 / 1.13배) 이만큼 크면 찾은 값이 틀린 것이고, 작은 쪽은 어림값이
# 큰 탓일 수 있어 FAR를 그대로 쓴다
FAR_ABOVE = 1.15
_RESTART = "시편 설계 탭의 [초기값 추정] 값에서 다시 시작하거나 이 단계의 시도 횟수를 늘리세요"
# 떨어지지 않는 조건(예: 50 g·1 m/s)에서는 강도가 1.4배 틀려도 하중이 거의 같아 확인이 되지 않는다
_SLOW_CASE = (". 느린 속도의 테이프 고속 케이스를 검증 역할로 넣으면 수직 강도를 따로 확인할 수 있습니다(테이프가 떨어질 만큼 질량을 "
              "올려야 차이가 보입니다)")
_ADVICE = {
    "static": f"곡선이 맞아도 값은 틀릴 수 있습니다. {_RESTART}",
    "rated": f"곡선이 맞아도 값은 틀릴 수 있습니다. 앞 단계에서 받은 정적 값이 맞는지 먼저 보고, {_RESTART}"}


def _estimate(st: StagePlan, geometries: Mapping[str, Geometry], observations: Mapping[str, ObservationSet],
              values: dict[str, float], rated: bool, stopped: Callable[[], bool]) -> TapeEstimate:
    """단계의 피팅 케이스마다 실행에 쓴 형상과 곡선으로 어림한다."""
    static, fast = [], []
    for case in st.cases:
        geo, target = geometries[case.case_id], observations[case.case_id].target
        x, y = np.asarray(target.x, dtype=np.float64), np.asarray(target.y, dtype=np.float64)
        if geo.tape is not None:
            static.append(fit_case(case.case_id, geo.tape, values, x, y))
        elif (asm := geo.dupont or geo.dupont_shear) is not None:
            side, tape = SHEAR if geo.dupont is None else NORMAL, asm.frame.tape_material
            known = solver_values(values, asm.frame, side)             # 단계가 실제로 쓴 기준 속도
            for name in () if rated else ("strength", "energy"):       # 정적 값을 찾는 저속 단계: 그 둘을 비워야 어림이 찾는다
                known.pop(f"{tape}.{side.params[name]}", None)
            fast.append(frame_case(case, asm.frame, asm.spec, known, x, y, side))
    return TapeFit.estimate(static, stopped) if static else DupontFit.estimate(fast, stopped)


def _ratio(found: float, estimate: float) -> float:
    return max(found / estimate, estimate / found) if found > 0 and estimate > 0 else float("inf")


def _is_far(found: float, estimate: float, shear_strength: bool) -> bool:
    return _ratio(found, estimate) > (FAR_ABOVE if shear_strength and found > estimate else FAR)


def _note(stage_id: str, far: list[tuple[StartValue, float]], units: Mapping[str, str], called: str, advice: str) -> str:
    parts = []
    for i, (v, found) in enumerate(far):
        unit, ratio = units.get(v.key, ""), _ratio(found, v.value)
        parts.append(f"{LABELS[v.key.partition('.')[2]]} {v.value:.3g} {unit}와 {'' if i else called + ' '}{found:.3g} {unit}가 "
                     + (f"{ratio:.2f}배" if ratio < FAR else f"{ratio:.1f}배" if ratio < 100 else "크게")
                     + (f"(어림값도 부정확할 수 있음: {v.caution})" if v.caution and not v.suggested else ""))
    return f"단계 {stage_id}: 곡선에서 어림한 {', '.join(parts)} 다릅니다 — {advice}"


def _missed(stage_id: str, failed: Iterable[str]) -> str:
    """어림하지 못해 견주지 못한 케이스와 까닭(`케이스: 까닭`)을 알리는 글."""
    return (f"단계 {stage_id}: 곡선에서 값을 어림하지 못해, 찾은 값이 맞는지 견주지 못했습니다({' / '.join(failed)}) — 시편 설계 탭의 "
            "[초기값 추정]이나 검증 역할 케이스로 확인하세요")


def _unchecked(stage_id: str, values: Sequence[StartValue], curves: str) -> str:
    """어림값이 부정확해 찾은 값과 견주지 않은 변수를 알리는 글. 고칠 법은 어림의 까닭 글 끝 문장이다."""
    advice = next((t for v in values if (t := (v.reason or v.caution).rpartition(". ")[2]).endswith("세요")),
                  "다른 속도의 케이스를 검증 역할로 넣어 확인하세요")
    names = ", ".join(LABELS[v.key.partition(".")[2]] for v in values)
    return f"단계 {stage_id}: {curves}으로는 {names}를 확인하지 못했습니다. 합격해도 값이 틀릴 수 있습니다 — {advice}"


def missed_record(stage_id: str, error: Exception) -> dict[str, Any]:
    """`check_stage`가 끝까지 가지 못했을 때 대신 남길 기록."""
    why = error.message if isinstance(error, MatfitError) else f"예상하지 못한 오류 {type(error).__name__}: {error}"
    return {"stage_id": stage_id, "notes": [_missed(stage_id, [why])], "differs": [], "values": []}


def check_stage(st: StagePlan, geometries: Mapping[str, Geometry], observations: Mapping[str, ObservationSet],
                values: ParameterSet, units: Mapping[str, str], *, locked: bool, stopped: Callable[[], bool]
                ) -> dict[str, Any]:
    """단계 결과 폴더에 남길 기록 `{stage_id, notes, differs, values}`. `values` = 이 단계가 끝난 재료 값(기준값 ← 앞 확정값 ← 최적 후보),
    `locked` = 그 값을 확정했는가. 데이터가 정하지 못하는 값(판정이 "어려움")과 이 단계가 찾지 않은 값은 넣지 않는다. 견주지 못한 값은
    그렇다고 알린다: 합격해도 값이 크게 틀릴 수 있다."""
    assert st.search is not None
    final = values.as_dict()
    rated = any(map(is_rated, st.search.keys))
    is_shear = any(geometries[c.case_id].dupont_shear is not None for c in st.cases)
    estimated = _estimate(st, geometries, observations, final, rated, stopped)
    asked = [v for v in estimated.values if v.key in st.search.keys and is_fit_param(v.key)]
    seen = [v for v in asked if v.can_fit]
    # 전단의 어림한 강도는 빠른 속도에서 실제보다 크게 나온다: 판정이 "주의"면 다르다고 해서 찾은 값을 의심하지 않는다
    unsure = {v.key for v in seen if v.caution and v.key.endswith((".coh_s0", ".coh_s1")) and is_shear}
    far = [v for v in seen if v.key not in unsure and _is_far(final[v.key], v.value, is_shear and v.key.endswith(".coh_s0"))]
    advice = _ADVICE["rated" if rated else "static"] + (_SLOW_CASE if any(v.key.endswith(".coh_t0") for v in far) else "")
    note = _note(st.stage_id, [(v, final[v.key]) for v in far], units, "확정값" if locked else "찾은 값", advice)
    lost = [v for v in asked if v.key in unsure or not v.can_fit]
    curves = "이 속도의 곡선" if any(geometries[c.case_id].tape is None for c in st.cases) else "이 곡선"
    notes = [*([note] if far else []), *([_unchecked(st.stage_id, lost, curves)] if lost else []),
             *([_missed(st.stage_id, estimated.failed)] if estimated.failed else [])]
    return {"stage_id": st.stage_id, "notes": notes, "differs": [v.key for v in far],
            "values": [{"key": v.key, "found": final[v.key], "estimate": v.value, "caution": v.caution} for v in seen]}


def _texts(record: object, name: str) -> tuple[str, ...]:
    """읽은 기록의 글 목록. 파일이 없거나(예전 실행, 테이프가 아닌 단계) 모양이 다르면 빈 튜플."""
    rows = record.get(name) if isinstance(record, Mapping) else None
    return tuple(r for r in rows if isinstance(r, str)) if isinstance(rows, list) else ()


def notes_of(record: object) -> tuple[str, ...]:
    """사용자에게 보일 글."""
    return _texts(record, "notes")


def run_notes(files: ProjectFiles, run_id: str, plan: RunPlan) -> tuple[str, ...]:
    """실행에 남은 모든 단계의 글(단계 순). 읽지 못하는 기록은 글이 없는 것으로 본다."""
    out: list[str] = []
    for st in plan.stages:
        rel = f"{run_dir(run_id)}/{st.result_dir}/{FILE}"
        try:
            out += notes_of(files.read_json(rel)) if st.kind == "fit" and files.exists(rel) else ()
        except (MatfitError, ValueError, OSError):
            continue
    return tuple(out)


def differing_keys(record: object) -> tuple[str, ...]:
    """어림값과 많이 다른 변수."""
    return _texts(record, "differs")


__all__ = ["FAR", "FAR_ABOVE", "FILE", "check_stage", "differing_keys", "missed_record", "notes_of", "run_notes"]

"""한 속도 카드의 판정과 알림(계약 stage28-tape-impact §9.1, stage30-tape-shear §7). 실행 상태와 합격 판정은 바꾸지 않는다.

*한 속도 시험* = 앞 단계 확정값이 없으면 속도 항을 끄는 시험(`TestKind.rate_by_stage`) 가운데, 그 피팅 단계가 하나도 확정값을 받지 않고
그 시험의 속도 값(`TestKind.rate_params`)을 찾지도 않는 것. 한 계획에 시험이 여럿이면 시험마다 따로 정한다. 컴파일러(재료 값에서 속도
값을 뺀다)와 알림이 같은 판정을 쓴다. 계획은 `RunPlan`과 `plan.json`(dict) 모두 받는다.
"""
from __future__ import annotations

from collections.abc import Container, Iterable, Mapping, Sequence
from itertools import product
from types import SimpleNamespace
from typing import Any

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind

from .speed_plan import speed_groups, speeds_text

SINGLE_SPEED = "SINGLE_SPEED"                  # 에이전트 결과 요약의 깃발
# 속도 계수 → 함께 있어야 하는 기준 변형률 속도(앞의 것이 비어 있으면 뒤의 것을 쓴다: 재료 모델의 규칙과 같다)
REFERENCE_RATES: Mapping[str, tuple[str, ...]] = {
    "coh_t1": ("coh_edot_t",), "coh_g1c_inf": ("coh_edot_g1",),
    "coh_s1": ("coh_edot_s", "coh_edot_t"), "coh_g2c_inf": ("coh_edot_g2", "coh_edot_g1")}
FitStage = tuple[str, object, Sequence[str]]    # 피팅 단계의 (시험, 받는 확정값, 찾는 값 `<재료>.<이름>`)


def _rated_kinds(stages: Iterable[FitStage | tuple[str, object]]) -> dict[TestKind, bool]:
    """속도 항을 단계에서 켜고 끄는 시험 → 속도 항까지 맞추는가(계획에 나온 순서)."""
    out: dict[TestKind, bool] = {}
    for test, lock, *keys in stages:
        kind = TEST_KINDS.get(test)
        if kind is not None and kind.rate_by_stage:
            out[kind] = out.get(kind, False) or bool(lock) or any(map(kind.finds_rates, keys))
    return out


def one_speed_kinds(stages: Iterable[FitStage | tuple[str, object]]) -> tuple[TestKind, ...]:
    """피팅 단계들 가운데 한 속도 시험의 설명서. 찾는 값을 적지 않은 단계는 속도 값을 찾지 않는 것으로 본다."""
    return tuple(k for k, rated in _rated_kinds(stages).items() if not rated)


def _own_rates(stages: Sequence[FitStage], given: Container[str], materials: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """속도 항까지인 시험이 찾거나 재료 표 `given`에 있는 그 시험의 속도 계수 → 기준 속도의 자리(앞의 것부터 쓴다)."""
    searched = {k for _test, _lock, keys in stages for k in keys}
    own = dict.fromkeys(n for kind, rated in _rated_kinds(stages).items() if rated for part in kind.fit_keys for n in part
                        if n in kind.rate_params)
    return {key: tuple(f"{m}.{speed}" for speed in REFERENCE_RATES.get(name, ())) for m, name in product(materials, own)
            if (key := f"{m}.{name}") in searched or key in given}


def borrowed_rates(stages: Sequence[FitStage], given: Container[str], materials: Iterable[str]) -> dict[str, tuple[str, str]]:
    """제 기준 속도의 자리가 비어 있어 다른 시험의 것을 대신 쓰는 속도 계수 {계수: (빈 자리, 대신 쓰는 자리)}."""
    return {key: (speeds[0], other) for key, speeds in _own_rates(stages, given, materials).items()
            if (other := next((r for r in speeds if r in given), "")) and other != speeds[0]}


def unused_rates(stages: Sequence[FitStage], given: Container[str], materials: Iterable[str]) -> dict[str, str]:
    """한 속도 시험이 있어 쓰지 않는 속도 값 {재료 표 `given`의 `<재료>.<이름>`: 사용자 글 이름}. 속도 항까지인 다른 시험이 찾는
    속도 값과 그 기준 속도는 남긴다."""
    kinds, names = _rated_kinds(stages), tuple(materials)
    kept: set[str] = set()
    for key, speeds in _own_rates(stages, given, names).items():
        kept.update([key, *[r for r in speeds if r in given][:1]])
    return {key: text for k, rated in kinds.items() if not rated
            for name, text in zip(k.rate_params, k.rate_labels, strict=True)
            for m in names if (key := f"{m}.{name}") in given and key not in kept}


def used_speeds(cases: Iterable[Any], test: str) -> str:
    """단계의 케이스들이 쓰는 속도 "3 m/s"·"1, 3 m/s"(역할과 산포 대표 케이스도 가리지 않는다). 속도가 없으면 ""."""
    groups = speed_groups((SimpleNamespace(case_id=str(i), test_id=test, role="fit", dataset_id=None, load=_get(c, "load") or ())
                           for i, c in enumerate(cases)), test)
    return speeds_text(groups) if groups else ""


def _get(row: Any, name: str) -> Any:
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _one_speed(plan: Any) -> tuple[list[tuple[TestKind, str, tuple[str, ...]]], bool]:
    """(한 속도 시험마다 (설명서, 쓴 속도, 찾은 값 `<재료>.<이름>`), 속도를 고르는 시험이 여럿인가). 재료 값에 쓰지 않을 속도 값이 남은
    계획(이 기능 전의 실행)은 카드에도 속도 항이 있어 한 속도가 아니라고 본다."""
    fits = [s for s in _get(plan, "stages") or () if _get(s, "kind") == "fit"]
    stages = [(str(_get(s, "test_id")), _get(s, "lock_source"), tuple(map(str, _get(_get(s, "search"), "keys") or ()))) for s in fits]
    found = []
    for kind in one_speed_kinds(stages):
        cases = [c for s in fits if _get(s, "test_id") == kind.test_id for c in _get(s, "cases") or ()]
        keys = tuple(dict.fromkeys(k for test, _lock, own in stages if test == kind.test_id for k in own))
        found.append((kind, used_speeds(cases, kind.test_id), keys))
    given = {k for k, _v in _get(_get(plan, "baseline"), "values") or ()} if found else set()
    if unused_rates(stages, given, {k.partition(".")[0] for _kind, _used, keys in found for k in keys}):
        return [], False
    return found, len(_rated_kinds(stages)) > 1


def speed_scope(plan: Any, test: str = "") -> str:
    """이 카드를 어느 속도에서 쓸 수 있는지 알리는 글. 한 속도 시험이 없으면 "". 속도를 고르는 시험이 여럿인 계획은 어느 값의 속도인지도
    적는다. `test` = 이 시험의 것만."""
    found, many = _one_speed(plan)
    speeds = [(f"{kind.speed_values[0]} 값은 " if many else "") + f"시험 속도 {used}" for kind, used, _keys in found
              if used and test in ("", kind.test_id)]
    if not speeds:
        return ""
    return (f"이 카드{'의' if many else '는'} {', '.join(speeds)} 곡선만으로 맞췄고 속도 항이 없습니다. 다른 속도에서는 맞지 않을 수 "
            "있습니다")


def card_note(plan: Any) -> str:
    """재료카드 파일에 적는 영문 주석 한 줄. 한 속도 시험이 없으면 ""."""
    found, many = _one_speed(plan)
    notes = [f"{'MIXED SPEEDS' if ',' in used else 'SINGLE SPEED'} {used}"
             + (f" ({' '.join(dict.fromkeys(k.partition('.')[2].removeprefix('coh_').upper() for k in keys))})" if many else "")
             for _kind, used, keys in found if used]
    return f"{', '.join(notes)} - NO RATE TERMS" if notes else ""


def material_notes(plan: Any) -> tuple[tuple[str, str], ...]:
    """재료카드 라이브러리의 메모에 남길 (재료, `speed_scope`의 글): 그 속도에서 맞춘 재료만. 한 속도 시험이 없으면 빈 것."""
    text = speed_scope(plan)
    return tuple((m, text) for m in sorted({k.partition(".")[0] for _kind, used, keys in _one_speed(plan)[0] if used
                                            for k in keys})) if text else ()


__all__ = ["REFERENCE_RATES", "SINGLE_SPEED", "FitStage", "borrowed_rates", "card_note", "material_notes", "one_speed_kinds", "speed_scope",
           "unused_rates", "used_speeds"]

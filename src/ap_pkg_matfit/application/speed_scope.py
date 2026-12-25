"""한 속도 카드의 판정과 알림(계약 stage28-tape-impact §9.1). 실행 상태와 합격 판정은 바꾸지 않는다.

*한 속도 계획* = 앞 단계 확정값이 없으면 속도 항을 끄는 시험(`TestKind.rate_by_stage`)의 피팅 단계가 있고, 그 가운데 확정값을 받는 것이
하나도 없는 계획. 컴파일러(재료 값에서 속도 값을 뺀다)와 알림이 같은 판정을 쓴다. 계획은 `RunPlan`과 `plan.json`(dict) 모두 받는다.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind

from .speed_plan import speed_groups, speeds_text

SINGLE_SPEED = "SINGLE_SPEED"                  # 에이전트 결과 요약의 깃발


def one_speed_kinds(stages: Iterable[tuple[str, object]]) -> tuple[TestKind, ...]:
    """피팅 단계의 (시험, 받는 확정값)들이 한 속도 계획이면 그 시험의 설명서, 아니면 빈 튜플. 셋째 칸으로 찾는 키(`<재료>.<이름>`)를
    주면 그 시험의 속도 값(`TestKind.rate_params`)을 찾는 단계가 있는 계획도 한 속도가 아니다(확정값 없이 속도 항까지 함께 맞춤)."""
    own = [(k, lock, more[0] if more else ()) for test, lock, *more in stages
           if (k := TEST_KINDS.get(test)) is not None and k.rate_by_stage]
    if any(lock or k.finds_rates(keys) for k, lock, keys in own):
        return ()
    return tuple(dict.fromkeys(k for k, _lock, _keys in own))


def used_speeds(cases: Iterable[Any], test: str) -> str:
    """단계의 케이스들이 쓰는 속도 "3 m/s"·"1, 3 m/s"(역할과 산포 대표 케이스도 가리지 않는다). 속도가 없으면 ""."""
    groups = speed_groups((SimpleNamespace(case_id=str(i), test_id=test, role="fit", dataset_id=None, load=_get(c, "load") or ())
                           for i, c in enumerate(cases)), test)
    return speeds_text(groups) if groups else ""


def _get(row: Any, name: str) -> Any:
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _one_speed(plan: Any) -> tuple[str, frozenset[str]]:
    """한 속도 계획이면 (쓴 속도, 그 속도에서 맞춘 재료), 아니면 빈 것. 재료 값에 속도 값이 남은 계획(이 기능 전의 실행)은 카드에도 속도
    항이 있어 아니라고 본다."""
    fits = [s for s in _get(plan, "stages") or () if _get(s, "kind") == "fit"]
    kinds = one_speed_kinds((str(_get(s, "test_id")), _get(s, "lock_source"), _get(_get(s, "search"), "keys") or ())
                            for s in fits)
    if not kinds:
        return "", frozenset()
    given = {k for k, _v in _get(_get(plan, "baseline"), "values") or ()}
    own = [s for s in fits if str(_get(s, "test_id")) in {k.test_id for k in kinds}]
    materials = frozenset(str(k).partition(".")[0] for s in own for k in _get(_get(s, "search"), "keys") or ())
    if given & {f"{m}.{name}" for m in materials for k in kinds for name in k.rate_params}:
        return "", frozenset()
    return used_speeds([c for s in own for c in _get(s, "cases") or ()], kinds[0].test_id), materials


def speed_scope(plan: Any) -> str:
    """이 카드를 어느 속도에서 쓸 수 있는지 알리는 글. 한 속도 계획이 아니면 ""."""
    speeds, _materials = _one_speed(plan)
    return speeds and f"이 카드는 시험 속도 {speeds} 곡선만으로 맞췄고 속도 항이 없습니다. 다른 속도에서는 맞지 않을 수 있습니다"


def card_note(plan: Any) -> str:
    """재료카드 파일에 적는 영문 주석 한 줄. 한 속도 계획이 아니면 ""."""
    speeds, _materials = _one_speed(plan)
    return speeds and f"{'MIXED SPEEDS' if ',' in speeds else 'SINGLE SPEED'} {speeds} - NO RATE TERMS"


def material_notes(plan: Any) -> tuple[tuple[str, str], ...]:
    """재료카드 라이브러리의 메모에 남길 (재료, `speed_scope`의 글): 그 속도에서 맞춘 재료만. 한 속도 계획이 아니면 빈 것."""
    text = speed_scope(plan)
    return tuple((m, text) for m in sorted(_one_speed(plan)[1])) if text else ()


__all__ = ["SINGLE_SPEED", "card_note", "material_notes", "one_speed_kinds", "speed_scope", "used_speeds"]

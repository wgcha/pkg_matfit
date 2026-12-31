"""4번 탭 [+ 단계 추가]가 만드는 계획 초안: 케이스가 있는 시험을 이어 단계로 놓는다. 순수 함수만 있다(Qt·파일 없음).

- 한 계획에 함께 풀 수 있는 시험끼리 묶는다(`plan_groups`): PKG 시험은 PKG가 같은 것끼리, 테이프·압축 시험은 재료 이름이 같은 시편끼리.
- 정적 시험을 앞에 둔다. 충격 시험은 그 확정값을 받고, 앞 단계가 찾은 값은 다시 찾지 않는다. 더 찾을 값이 없는 시험은 넣지 않는다.
- 속도 항을 단계에서 켜고 끄는 시험(`TestKind.rate_by_stage`)은 한 속도 카드로 시작한다(사용자 결정 2026-12-24). 같은 값을 찾는 정적
  단계는 빼 두었다가 속도 칸에서 속도 항까지를 고르면 바탕으로 되돌린다(`speed_plan.choose_speed`).
- 사용자가 만든 단계는 빼거나 바꾸지 않는다. 이어 넣을 때(`next_stage`) 앞 단계에 넘길 값 이름이 없으면 그 이름만 채운다.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.geometry import COMPRESSION_TESTS, TAPE_TESTS, is_imported
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind

from .eval_budget import suggested_evaluations
from .plan_builder import StageModel, StageRow, follow_defaults
from .recipe_combos import specimen_package
from .recipe_links import material_names
from .speed_plan import BASE_LOCK, NewRow, SourceOf, choose_speed, is_static_kin, speed_choices

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.specimens import CaseSpec

CasesOf = Callable[[str], tuple[str, ...]]             # 시험 → 새 단계에 넣을 케이스(`plan_builder.fit_cases`)
Group = tuple[str, ...]                                # 한 계획에 함께 풀 수 있는 대상: ("pkg", PKG ID) · ("tape", 재료 …) · ("compression", 재료 …)


@dataclass(frozen=True, slots=True)
class PlanDraft:
    """계획의 단계 전부(있던 것과 새로 넣은 것), 속도 고르기가 되돌릴 수 있게 빼 둔 단계, 안내 글."""
    rows: tuple[StageRow, ...]
    removed: tuple[StageRow, ...]
    note: str


@dataclass
class _Work:
    """초안을 만드는 동안의 단계들과, 넣지 않은 시험."""
    manifest: Any
    new_row: NewRow
    source_of: SourceOf | None
    rows: list[StageRow]
    removed: tuple[StageRow, ...] = ()
    same: list[TestKind] = field(default_factory=list)          # 앞 단계가 이미 찾는 값뿐이다
    waiting: list[TestKind] = field(default_factory=list)       # 정적 단계가 있는데 이 시험의 데이터가 아직 없다

    def add(self, test: str, cases: tuple[str, ...], *, keep: bool) -> bool:
        """이 시험의 단계를 뒤에 넣는다. `keep` = 있던 정적 단계를 바탕으로 남긴다(속도 항까지). 넣었으면 참."""
        kind = TEST_KINDS.require(test)
        return self._add_by_speed(kind, cases, keep) if kind.rate_by_stage else self._add_linked(kind, cases)

    def _named(self, test: str, cases: tuple[str, ...], role: Any) -> StageRow:
        taken = (r.stage_id for r in self.removed)
        row = self.new_row(test, cases, role)
        # 변수를 보지 않고 채운 시험 종류 기본값이면 찾는 변수에 맞는 기본 목표로 바꾼다(굽힘에서 탄성계수만 찾으면 '기울기만')
        objective, gate = follow_defaults((row.objective, row.gate_profile), (row.test, ()), (row.test, row.material_keys))
        return replace(row, stage_id=StageModel(rows=list(self.rows)).new_id(taken), objective=objective, gate_profile=gate)

    def _add_linked(self, kind: TestKind, cases: tuple[str, ...]) -> bool:
        at = next((i for i, r in reversed(list(enumerate(self.rows))) if r.material_keys and _rate(r) == "static"), None)
        linked = at is not None and kind.rate == "dynamic"
        row = self._named(kind.test_id, cases, "dynamic" if linked else "static")
        found = {k for r in self.rows for k in r.material_keys}
        if row.material_keys and found:
            keys = tuple(k for k in row.material_keys if k not in found)
            if not keys:
                self.same.append(kind)
                return False
            row = replace(row, max_evaluations=suggested_evaluations(len(keys)))
            row.set_keys(keys)
        if linked:
            base = self.rows[at] = replace(self.rows[at], lock_output=self.rows[at].lock_output or BASE_LOCK)      # type: ignore[index]
            row = replace(row, lock_from=f"{base.stage_id}.{base.lock_output}")
        self.rows.append(row)
        return True

    def _add_by_speed(self, kind: TestKind, cases: tuple[str, ...], keep: bool) -> bool:
        test, choices = kind.test_id, speed_choices(self.manifest, kind.test_id, self.source_of)
        static = any(is_static_kin(r.test, kind) for r in self.rows)
        one = next((c for c in choices if c.group is not None and set(cases) & set(c.group.case_ids)), None)
        if static and (one is None or not one.group.has_data or keep and not choices[-1].enabled):        # type: ignore[union-attr]
            self.waiting.append(kind)
            return False
        self.rows.append(self._named(test, cases, "static"))
        if static:
            rows, self.removed, _ = choose_speed(self.rows, choices[-1] if keep else one, self.manifest, test,       # type: ignore[arg-type]
                                                 self._named, self.removed, self.source_of)
            self.rows = list(rows)
        return True


def _rate(row: StageRow) -> str:
    return TEST_KINDS.resolve(row.test).rate


def _group_of(manifest: Any, case: "CaseSpec") -> Group | None:
    """이 케이스를 어느 계획에 넣을 수 있는가. 시편을 모르면 None."""
    package = manifest.package(specimen_package(manifest, case) or "")
    if package is None:
        return None
    if case.test_id in TAPE_TESTS:
        return "tape", *material_names(package)
    if case.test_id in COMPRESSION_TESTS and not is_imported(package):
        return "compression", *material_names(package)
    return "compression" if case.test_id in COMPRESSION_TESTS else "pkg", package.package_id


def plan_groups(manifest: Any, cases_of: CasesOf) -> dict[Group, dict[str, tuple[str, ...]]]:
    """함께 풀 수 있는 대상 → {시험: 케이스}. 시험이 많은 묶음이 앞이고, 묶음 안은 시험 등록 순서다(예전 시험은 뒤)."""
    known = {c.case_id: c for c in manifest.cases}
    found: dict[Group, dict[str, tuple[str, ...]]] = {}
    for kind in sorted(TEST_KINDS.all(), key=lambda k: k.legacy):
        for cid in cases_of(kind.test_id):
            group = _group_of(manifest, known[cid]) if cid in known else None
            if group is not None:
                tests = found.setdefault(group, {})
                tests[kind.test_id] = (*tests.get(kind.test_id, ()), cid)
    return dict(sorted(found.items(), key=lambda g: -len(g[1])))


def draft_plan(manifest: Any, new_row: NewRow, cases_of: CasesOf, planned: Collection[str] = (),
               source_of: SourceOf | None = None) -> PlanDraft | None:
    """새 계획의 초안: 아직 계획에 없는 시험이 든 첫 묶음의 시험을 모두 단계로 놓는다(`planned` = 저장된 계획이 쓰는 케이스). 케이스가
    하나도 없으면 None."""
    groups = plan_groups(manifest, cases_of)
    if not groups:
        return None
    done = {(_group_of(manifest, c), c.test_id) for c in manifest.cases if c.case_id in planned}
    left = [g for g, tests in groups.items() if any((g, t) not in done for t in tests)]
    pick = next(iter(left or groups))
    work = _Work(manifest, new_row, source_of, [])
    for test, cases in groups[pick].items():
        work.add(test, cases, keep=False)
    return PlanDraft(tuple(work.rows), work.removed, _draft_note(work, pick, {g: groups[g] for g in left if g != pick}))


def next_stage(rows: Sequence[StageRow], manifest: Any, new_row: NewRow, cases_of: CasesOf, removed: Sequence[StageRow] = (),
               source_of: SourceOf | None = None) -> PlanDraft | None:
    """단계가 있는 계획에 이어 넣기: 이 계획과 함께 풀 수 있는 시험 가운데 아직 단계가 없는 첫 시험. 없으면 None. 속도 고르기 시험이 이미
    있으면 그 바탕이 될 정적 시험은 넣지 않는다(속도 칸에서 속도 항까지를 고르면 앞에 들어간다)."""
    known = {c.case_id: c for c in manifest.cases}
    here = {_group_of(manifest, known[cid]) for r in rows for cid in r.cases if cid in known}
    group = next(iter(here)) if len(here) == 1 else None
    if group is None:
        return None
    by_speed = [k for r in rows if (k := TEST_KINDS.get(r.test)) is not None and k.rate_by_stage]
    for test, cases in plan_groups(manifest, cases_of).get(group, {}).items():
        if any(r.test == test for r in rows) or any(is_static_kin(test, k) for k in by_speed):
            continue
        work = _Work(manifest, new_row, source_of, list(rows), tuple(removed))
        if work.add(test, cases, keep=True):
            made = next(r for r in work.rows if r.test == test)
            took = f" {made.lock_from.partition('.')[0]}에서 찾은 값을 받습니다." if made.lock_from else ""
            return PlanDraft(tuple(work.rows), work.removed, f"{_label(test)} 단계를 더했습니다.{took}")
    return None


# ---------------------------------------------------------------- 안내 글

def _label(test: str) -> str:
    return TEST_KINDS.require(test).label


def _draft_note(work: _Work, pick: Group, others: Mapping[Group, Mapping[str, Any]]) -> str:
    names = [_label(r.test) for r in work.rows]
    where = f" ({pick[1]})" if pick[0] == "pkg" and any(g[0] == "pkg" for g in others) else ""         # PKG마다 계획이 따로다
    out = [f"{' → '.join(names)}{where} 계획을 만들었습니다." + (" 앞 단계에서 찾은 값은 다음 단계가 받습니다."
                                                         if any(r.lock_from for r in work.rows) else "")]
    if any(TEST_KINDS.require(r.test).start_estimate for r in work.rows):      # 곡선으로 정할 수 있는지는 그 창이 계산한다
        out.append("곡선으로 정하기 어려운 변수가 있는지 [케이스·피팅 변수 고르기]에서 확인하세요.")
    if work.removed:
        out.append(f"{', '.join(_label(r.test) for r in work.removed)} 곡선은 속도 칸에서 '속도 항까지'를 고르면 함께 씁니다.")
    if work.same:
        out.append(f"{', '.join(k.label for k in work.same)} 시험은 앞 단계와 찾는 값이 같아 넣지 않았습니다.")
    if work.waiting:
        out.append(f"{', '.join(k.label for k in work.waiting)} 시험은 데이터를 넣은 뒤 [+ 단계 추가]로 더하세요.")
    if others:
        rest = [", ".join(map(_label, tests)) + (f" ({g[1]})" if g[0] == "pkg" and pick[0] == "pkg" else "")
                for g, tests in others.items()]
        out.append(f"{', '.join(rest)} 시험은 이 계획에 함께 넣을 수 없습니다. 저장한 뒤 계획 파일 목록의 '새 계획'으로 따로 만드세요.")
    return " ".join(out)


__all__ = ["Group", "PlanDraft", "draft_plan", "next_stage", "plan_groups"]

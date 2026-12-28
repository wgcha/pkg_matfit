"""속도 고르기(계약 stage28-tape-impact §9.1, stage29-compression §17): 한 속도의 곡선만으로 카드를 정할지, 속도가 다른 곡선으로 속도
항까지 맞출지.

앞 단계 확정값이 없으면 속도 항을 끄는 시험(`TestKind.rate_by_stage`)이면 어느 것이든 쓴다. 시험 이름은 여기 적지 않는다. 고른 것은
따로 저장하지 않는다: 계획의 단계(케이스·`lock_from`·찾는 키)가 곧 고른 것이고, `current_choice`가 단계에서 다시 읽는다. 속도 항까지는
바탕 단계의 확정값을 받는 모양이 기본이고, 바탕이 될 정적 데이터가 없을 때 시험 종류가 `TestKind.rate_base`로 고른다: 가장 느린 속도의
단계를 바탕으로 두거나("slowest"), 한 단계가 모든 속도로 정적 이름 값과 속도 항을 함께 찾는다("joint", 함께 맞춤).
한 계획에 그런 시험이 둘이면(테이프의 노멀과 전단, stage30-tape-shear §7) 시험마다 따로 고르고, 정적 단계 하나를 나눠 받을 수 있다.
순수 함수만 있다(Qt·파일 없음).
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal

import yaml

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind

from .eval_budget import suggested_evaluations
from .scatter_service import representative_tag

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.specimens import CaseSpec

StageRow = Any                         # `plan_builder.StageRow`(그 모듈이 이 모듈을 쓰므로 가져오지 않는다)
SAME_SPEED = 1.15                      # 묶음에서 가장 느린 것의 이 배까지는 같은 속도로 본다
RATES = "rates"                        # `SpeedChoice.key`: 속도 항까지
BASE_LOCK = "static_properties"        # 바탕 단계에 넘길 값 이름이 없을 때 채우는 이름
_AFTER = "speed_plan.after"            # 시험이 둘인 계획에서 빼 둔 정적 단계의 `raw`에만 적는 칸: 빼기 전에 그 뒤에 있던 단계 ID들(되돌릴 때 지운다)
NEED_SPEEDS = "속도가 다른 시험 곡선이 2개 이상 있어야 고를 수 있습니다"
# 고르기 칸의 설명 한 줄: 한 속도 카드, 속도 항까지(빈칸 = `TestKind.speed_values`), 직접 고름
ONE_SPEED_NOTE = "이 속도의 곡선만으로 {} 값을 정합니다(속도 항 없음)"
RATES_NOTE = "앞 단계에서 찾은 값은 그대로 두고 {}만 더 찾습니다"
# 바탕이 정적 시험이 아니라 이 시험의 느린 단계라서 찾을 수 없는 속도 값이 있을 때(`TestKind.slow_base_unseen`): 뒤에 그 까닭을 붙인다
SLOW_BASE_NOTE = "가장 느린 곡선에서 찾은 값을 바탕으로 속도에 따른 변화를 찾습니다."
# 함께 맞춤(`TestKind.rate_base` "joint"): 앞 단계가 없으니 RATES_NOTE를 쓰지 않는다. 빈칸 = (정적 이름 값, 찾는 속도 값), 고정 = 찾지 않는 속도 값
JOINT = "joint"
JOINT_NOTE = "속도가 다른 곡선을 한 단계에서 함께 맞춥니다(찾는 값: {}, {})"
JOINT_FIXED = " · {}는 재료 값(없으면 참고값표의 값)으로 고정"
OWN_SPEED_NOTE = "단계 표가 두 방식과 다릅니다. 하나를 고르면 표가 그 방식으로 바뀝니다"

SourceOf = Callable[[str], str | None]              # 보통 `ScatterService.source_of`
Clear = Callable[[str], bool]                       # 케이스의 곡선 하나로 한 속도 카드의 두 값을 모두 정할 수 있는가. 보통 `dupont_fit.clear_curves`
# (시험, 케이스, 단계의 속도 구분) → 새 단계. 피팅 변수는 그 구분에서 찾을 수 있는 `TestKind.fit_keys`, 나머지는 시험 종류의 기본값이다
NewRow = Callable[[str, tuple[str, ...], Literal["static", "dynamic"]], StageRow]
Changed = tuple[list[StageRow], Sequence[StageRow], str]      # (단계들, 되돌릴 수 있게 빼 둔 단계들, 안내 글)


@dataclass(frozen=True, slots=True)
class SpeedGroup:
    """같은 속도로 보는 피팅 케이스들. 속도는 기하 평균, `has_data` = 시험 데이터가 있는 케이스가 있다."""
    speed_mm_s: float
    case_ids: tuple[str, ...]
    has_data: bool


@dataclass(frozen=True, slots=True)
class SpeedChoice:
    """고르기 칸의 항목 하나. `group` = 한 속도 카드의 케이스 묶음(속도 항까지는 None), `reason` = 고를 수 없는 까닭."""
    key: str
    text: str
    enabled: bool
    reason: str
    group: SpeedGroup | None


# ---------------------------------------------------------------- 케이스 → 속도 묶음

def fitting_cases(cases: Iterable[CaseSpec], test: str, source_of: SourceOf | None = None) -> tuple[CaseSpec, ...]:
    """그 시험의 피팅 역할 케이스(받은 순서). 산포 대표 케이스(`<케이스>_pNN`)는 뺀다."""
    cases = tuple(cases)
    ids = [c.case_id for c in cases]
    return tuple(c for c in cases if c.test_id == test and c.role == "fit"
                 and representative_tag(c.case_id, ids, source_of) is None)


def same_speed(speed_mm_s: float, slowest_mm_s: float) -> bool:
    """묶음에서 가장 느린 속도와 같은 속도로 보는가(3.45 m/s는 3 m/s와 같다: 곱셈의 소수 오차는 봐준다)."""
    return speed_mm_s <= SAME_SPEED * slowest_mm_s * (1 + 1e-9)


def _speed(case: CaseSpec) -> float:
    return float(dict(case.load).get("velocity", 0.0))


def _by_speed(cases: Iterable[CaseSpec]) -> list[list[CaseSpec]]:
    """같은 속도끼리 묶은 케이스(느린 것부터). 속도가 없는 케이스는 뺀다."""
    found: list[list[CaseSpec]] = []
    for c in sorted((c for c in cases if _speed(c) > 0), key=_speed):
        if found and same_speed(_speed(c), _speed(found[-1][0])):
            found[-1].append(c)
        else:
            found.append([c])
    return found


def _group(cases: Sequence[CaseSpec]) -> SpeedGroup:
    return SpeedGroup(float(f"{math.exp(sum(math.log(_speed(c)) for c in cases) / len(cases)):.6g}"),
                      tuple(c.case_id for c in cases), any(c.dataset_id is not None for c in cases))


def speed_groups(cases: Iterable[CaseSpec], test: str, source_of: SourceOf | None = None) -> tuple[SpeedGroup, ...]:
    """피팅 케이스를 하중의 속도로 묶은 것(느린 것부터). 속도가 없는 케이스는 뺀다."""
    return tuple(_group(g) for g in _by_speed(fitting_cases(cases, test, source_of)))


def not_faster(cases: Iterable[CaseSpec], base: Iterable[CaseSpec]) -> tuple[tuple[SpeedGroup, ...], bool]:
    """속도 항을 찾는 케이스 가운데 바탕의 케이스보다 빠르지 않은(느리거나 같은 속도) 묶음과, 모두 그런가. 바탕의 속도가 여럿이면 가장
    빠른 것보다 빠르지 않은 묶음을 돌려주고, "모두"는 가장 느린 것과 견준다."""
    base = {c.case_id: c for c in base}
    cases = {c.case_id: c for c in cases}
    groups = _by_speed({**base, **cases}.values())
    under = [i for i, g in enumerate(groups) if any(c.case_id in base for c in g)]
    found = [i for i, g in enumerate(groups) if any(c.case_id in cases for c in g)]
    slow = [i for i in found if under and i <= under[-1]]
    return (tuple(_group([c for c in groups[i] if c.case_id in cases]) for i in slow),
            bool(slow) and found[-1] <= under[0])


def default_speed(groups: Sequence[SpeedGroup], clear: Clear | None = None) -> SpeedGroup | None:
    """한 속도 카드의 처음 묶음: `clear`가 참인 케이스가 있는 묶음 가운데 가장 빠른 것(전단은 너무 빠르면 강도를 정하기 어렵다,
    `dupont_fit.clear_curves`). 그런 묶음이 없으면 데이터가 있는 가장 빠른 것(빨라야 재료가 끝까지 가서 값이 모두 정해진다), 없으면 가장
    빠른 것."""
    def told(g: SpeedGroup) -> bool:
        return clear is not None and g.has_data and any(map(clear, g.case_ids))
    return max(groups, key=lambda g: (told(g), g.has_data, g.speed_mm_s), default=None)


def base_speed(groups: Sequence[SpeedGroup]) -> SpeedGroup | None:
    """정적 단계 대신 속도 항의 바탕이 되는 묶음: 데이터가 있는 가장 느린 것, 없으면 가장 느린 것."""
    return min(groups, key=lambda g: (not g.has_data, g.speed_mm_s), default=None)


def speeds_text(groups: Iterable[SpeedGroup]) -> str:
    """"1, 2.5 m/s"."""
    return ", ".join(f"{g.speed_mm_s / 1000:.3g}" for g in groups) + " m/s"


# ---------------------------------------------------------------- 고를 수 있는 것과 지금 고른 것

def is_static_kin(test: str, kind: TestKind) -> bool:
    """같은 계열의 정적 시험인가."""
    other = TEST_KINDS.get(test)
    return other is not None and other.family == kind.family and other.rate == "static"


def _static_names(kind: TestKind) -> set[str]:
    """이 시험이 정적 단계에서 받는 값의 이름."""
    return {name for part in kind.fit_keys for name in part} - set(kind.rate_params)


def _can_fix(manifest: Any, case: CaseSpec, names: Iterable[str]) -> bool:
    """이 케이스의 시편으로 이 값들 가운데 하나라도 정할 수 있는가(DCB는 수직 값, ENF는 전단 값). 테이프 시편이 아니거나 모르면 참."""
    from .recipe_combos import specimen_package            # 그 모듈들이 이 모듈을 쓴다
    from .tape_fit import determines

    package = manifest.package(specimen_package(manifest, case) or "") if hasattr(manifest, "package") else None
    return package is None or package.tape is None or determines(package.tape.kind, names)


def static_base(manifest: Any, case: CaseSpec, kind: TestKind) -> bool:
    """이 정적 케이스로 이 시험의 바탕이 되는 값을 정할 수 있는가."""
    return _can_fix(manifest, case, _static_names(kind))


def _static_cases(manifest: Any, kind: TestKind, source_of: SourceOf | None) -> tuple[str, tuple[str, ...]] | None:
    """데이터가 있는 같은 계열 정적 시험의 (시험, 피팅 케이스). 이 시험의 값을 정할 수 있는 시편이 하나도 없으면 None."""
    for test in TEST_KINDS.ids():
        if is_static_kin(test, kind):
            cases = [c for c in fitting_cases(manifest.cases, test, source_of) if c.dataset_id is not None]
            if any(static_base(manifest, c, kind) for c in cases):
                return test, tuple(c.case_id for c in cases)
    return None


def speed_choices(manifest: Any, test: str, source_of: SourceOf | None = None) -> tuple[SpeedChoice, ...]:
    """속도 묶음마다 "한 속도 카드 · 2 m/s", 맨 끝에 "속도 항까지 · 1, 2, 3 m/s"(고를 수 없으면 `enabled` 거짓 + 까닭)."""
    groups = speed_groups(manifest.cases, test, source_of)
    used = tuple(g for g in groups if g.has_data)
    ok = len(used) > 1 or bool(used) and _static_cases(manifest, TEST_KINDS.require(test), source_of) is not None
    shown = used if ok else groups
    return (*(SpeedChoice(f"speed:{g.speed_mm_s:g}", f"한 속도 카드 · {speeds_text((g,))}" + ("" if g.has_data else " · 데이터 없음"),
                          True, "", g) for g in groups),
            SpeedChoice(RATES, "속도 항까지" + (f" · {speeds_text(shown)}" if shown else ""), ok, "" if ok else NEED_SPEEDS, None))


def _finds(row: StageRow, kind: TestKind) -> bool:
    """이 시험이 정하는 값을 찾는 단계인가(변수를 아직 고르지 않은 단계도 그렇다고 본다)."""
    names = {name for part in kind.fit_keys for name in part}
    return not row.material_keys or any(k.partition(".")[2] in names for k in row.material_keys)


def current_choice(rows: Sequence[StageRow], manifest: Any, test: str, source_of: SourceOf | None = None) -> SpeedChoice | None:
    """계획의 단계에서 읽은 지금 고른 것. 여러 속도를 한 단계에 섞었거나(함께 맞춤 모양은 빼고), 확정값을 잇지 않은 채 같은 값을 찾는
    단계가 더 있거나, 받는 확정값이 앞 단계의 것이 아니거나, 바탕보다 빠르지 않은 속도에서 속도 항을 찾으면 None(직접 고름)."""
    kind, choices = TEST_KINDS.require(test), speed_choices(manifest, test, source_of)
    own = [r for r in rows if r.test == test]
    if any(r.lock_from for r in own):
        return choices[-1] if _linked(rows, manifest, test) else None
    if len(own) != 1 or not own[0].cases or any(is_static_kin(r.test, kind) and _finds(r, kind) for r in rows):
        return None
    used = tuple(g for g in speed_groups(manifest.cases, test, source_of) if g.has_data)
    if _is_joint(own[0], kind, used):                                 # 정적 데이터가 있으면 속도 항까지는 그 바탕을 받는 모양이다
        return choices[-1] if _static_cases(manifest, kind, source_of) is None else None
    if kind.rate_base == JOINT and kind.finds_rates(own[0].material_keys):
        return None                                                   # 속도 값을 찾는 한 속도 단계는 어느 방식도 아니다
    return next((c for c in choices if c.group is not None and set(own[0].cases) <= set(c.group.case_ids)), None)


def _linked(rows: Sequence[StageRow], manifest: Any, test: str) -> bool:
    """이 시험의 단계가 속도 항까지의 모양인가: 바탕이 아닌 단계는 모두 앞 단계의 넘길 값이나 확정값 파일을 받고, 바탕도 이 시험이면 더
    느리다(함께 맞추는 시험에는 이 시험의 바탕이 없다)."""
    joint = TEST_KINDS.require(test).rate_base == JOINT
    cases = {c.case_id: c for c in manifest.cases}
    outputs: dict[str, StageRow] = {}
    bases: list[StageRow] = []
    for r in rows:
        if r.test == test and r.lock_from and not r.lock_from.startswith("project:"):
            base = outputs.get(r.lock_from)
            if base is None:
                return False
            if base.test == test and joint:
                return False
            if base.test == test and not base.lock_from:
                own, under = ([cases[cid] for cid in x.cases if cid in cases] for x in (r, base))
                if not_faster(own, under)[0]:
                    return False
            bases.append(base)
        if r.lock_output:
            outputs[f"{r.stage_id}.{r.lock_output}"] = r
    return all(r.lock_from or any(r is b for b in bases) for r in rows if r.test == test)


def saved_stages(texts: Iterable[str]) -> list[list[StageRow]]:
    """저장된 계획 파일의 글마다 `current_choice`가 읽는 칸만 담은 단계들(받은 순서). 계획으로 읽지 못하는 글은 건너뛴다."""
    out = []
    for text in texts:
        try:
            out.append([SimpleNamespace(stage_id=str(s.get("id")), test=str(s.get("test")), lock_from=str(s.get("lock_from") or ""),
                                        lock_output=str((s.get("outputs") or {}).get("lock") or ""),
                                        **{k: tuple(str(v) for v in s.get(k) or ()) for k in ("cases", "material_keys")})
                        for s in yaml.safe_load(text)["stages"]])
        except (yaml.YAMLError, AttributeError, KeyError, TypeError, ValueError):
            continue
    return out


def first_choice(choices: Sequence[SpeedChoice], plans: Iterable[Sequence[StageRow]], manifest: Any, test: str,
                 source_of: SourceOf | None = None, clear: Clear | None = None) -> SpeedChoice:
    """[초기값 추정] 창이 처음 고르는 것(`choices` 가운데). 저장된 계획(`plans`, 최근 것부터)이 하나라도 속도 항까지면 속도 항까지, 아니면
    한 속도 계획의 속도, 그것도 없으면 `default_speed`. `manifest` = 계획을 읽을 프로젝트(창이 보는 케이스보다 넓을 수 있다)."""
    planned = [c for rows in plans if (c := current_choice(rows, manifest, test, source_of)) is not None]
    if choices[-1].enabled and any(c.group is None for c in planned):
        return choices[-1]
    single = [c for c in choices if c.group is not None]
    for p in planned:
        for c in single if p.group is not None else ():
            if set(c.group.case_ids) & set(p.group.case_ids):
                return c
    first = default_speed([c.group for c in single], clear)
    return next(c for c in single if c.group == first)


def choice_note(choice: SpeedChoice | None, test: str, rows: Sequence[StageRow] = ()) -> str:
    """고르기 칸 옆의 설명 한 줄(None = 직접 고름). 시험마다 다른 것은 찾는 값의 이름뿐이다. 속도 항까지가 함께 맞춤 모양이면(`rows` =
    계획의 단계에 확정값 없이 속도 값을 찾는 이 시험의 단계가 있다) 앞 단계를 받는 글 대신 함께 맞춤의 글이다."""
    if choice is None:
        return OWN_SPEED_NOTE
    kind = TEST_KINDS.require(test)
    one, more = kind.speed_values
    if choice.group is not None:
        return ONE_SPEED_NOTE.format(one)
    joint = next((r for r in rows if r.test == test and stage_role(r) == "joint"), None)
    if joint is None:
        own = kind.slow_base_reason and any(r.test == test and not r.lock_from for r in rows)
        return f"{SLOW_BASE_NOTE} {kind.slow_base_reason}" if own else RATES_NOTE.format(more)
    found = {k.partition(".")[2] for k in joint.material_keys}
    names = [label for name, label in zip(kind.rate_params, kind.rate_labels, strict=True) if name in found]
    fixed = _fixed_rates(joint, kind)
    return JOINT_NOTE.format(one, ", ".join(names)) + (JOINT_FIXED.format(", ".join(fixed)) if fixed else "")


# ---------------------------------------------------------------- 고르기 → 단계

def choose_speed(rows: Sequence[StageRow], choice: SpeedChoice, manifest: Any, test: str, new_row: NewRow,
                 removed: Sequence[StageRow] = (), source_of: SourceOf | None = None,
                 ) -> tuple[tuple[StageRow, ...], tuple[StageRow, ...], str]:
    """고른 것에 맞춘 (단계들, 계획에서 빼 두어 되돌릴 수 있는 단계들, 안내 글). `rows`에는 이 시험의 단계가 하나는 있어야 하고
    그 가운데 마지막 단계가, 앞 단계 확정값을 받는 단계가 있으면 그 마지막이 남는다(ID·시도 횟수·합격 기준 유지). `removed` = 앞서 빼 둔
    단계(그사이 지워진 케이스는 뺀다)."""
    kind = TEST_KINDS.require(test)
    _, at = max((bool(r.lock_from), i) for i, r in enumerate(rows) if r.test == test)
    used = tuple(g for g in speed_groups(manifest.cases, test, source_of) if g.has_data)
    known = {c.case_id for c in manifest.cases}
    removed = [replace(r, cases=left) for r in removed if (left := tuple(c for c in r.cases if c in known))]
    others = {k for r in rows if r.test != test and (k := TEST_KINDS.get(r.test)) is not None
              and k.rate_by_stage and k.family == kind.family}
    static = None if choice.group is not None else _static_cases(manifest, kind, source_of)
    if others:
        out, held, note = _beside(rows, at, choice.group, kind, others, new_row, removed, used, static, manifest)
    elif choice.group is not None:
        out, held, note = _one_speed(rows, at, choice.group, kind, new_row, removed, used, manifest)
    else:
        out, held, note = _with_rates(rows, at, used, kind, new_row, removed, static)
    return (replace(out[0], parallel=False), *out[1:]), tuple(held), note           # 첫 단계는 앞 단계와 동시에 돌 수 없다


# ---------------------------------------------------------------- 속도 고르기 시험이 둘인 계획

def _beside(rows: Sequence[StageRow], at: int, group: SpeedGroup | None, kind: TestKind, others: Iterable[TestKind], new_row: NewRow,
            removed: Sequence[StageRow], used: Sequence[SpeedGroup], static: tuple[str, tuple[str, ...]] | None, manifest: Any) -> Changed:
    """다른 시험이 함께 있는 계획에서 이 시험만 바꾼다(`group` = 한 속도 카드, None = 속도 항까지). 정적 단계는 두 시험이 나눠 쓸 수
    있으므로 빼거나 줄이기 전의 모양과 자리를 들고 있다가, 어느 쪽부터 되돌려도 처음 계획이 되게 한다."""
    names = {k: _static_names(k) for k in (kind, *others)}
    held_static = {r.stage_id: r for r in removed if is_static_kin(r.test, kind)}
    kept = [r for r in removed if r.test != kind.test_id and r.stage_id not in held_static]      # 다른 시험을 고를 때 빼 둔 단계
    own = [r for r in removed if r.test == kind.test_id]
    order = _order(rows, removed)

    def joined(row: StageRow, kinds: Iterable[TestKind]) -> StageRow:
        """줄이기 전의 모양에서, 지금 이 단계가 찾지 않는 시험(`kinds`)의 값과 케이스를 되찾은 단계."""
        full = held_static.get(row.stage_id)
        lost = {n for k in kinds if full is not None and row.material_keys and not _finds(row, k) for n in names[k]}
        more = [k for k in full.material_keys if k.partition(".")[2] in lost] if full is not None else []
        if full is None or not more:
            return row
        keys = _in_order((*row.material_keys, *more), full.material_keys)
        wide = _with_values(row, keys, _in_order((*row.cases, *full.cases), full.cases), manifest)
        return replace(wide, max_evaluations=full.max_evaluations) if row.auto_evaluations and set(keys) == set(full.material_keys) else wide

    before = {r.stage_id: joined(r, names) for r in rows if is_static_kin(r.test, kind)}
    before = {k: replace(r, parallel=r.parallel or k in held_static and held_static[k].parallel) for k, r in before.items()}
    before = {**{k: r for k, r in held_static.items() if k not in before}, **before}             # 정적 단계마다 가장 넓은 모양
    if group is not None:
        out, held, note = _one_speed(rows, at, group, kind, new_row, own, used, manifest)
        done: set[str] = set()
    else:
        rows, others_names = [joined(r, (kind,)) for r in rows], {n for k in others for n in names[k]}
        back = [r for k, h in held_static.items() if not any(r.stage_id == k for r in rows) and _finds(h, kind)
                and (r := _without(h, others_names, new_row, manifest)) is not None]
        if static is not None and not back:
            rows = _with_shared_base(rows, kind, new_row, manifest, static)
        out, held, note = _with_rates(rows, at, used, kind, new_row, [*own, *back], static)
        out = _to_places(_without_rivals(out, others, kind, new_row, manifest), kind)
        done = names[kind]
    # 앞 단계가 빠져 첫 단계가 되면 동시에 풀 수 없다: 앞 단계가 돌아오면 다시 동시에 푼다
    out = [replace(r, parallel=i > 0 and before[r.stage_id].parallel) if r.stage_id in before else r for i, r in enumerate(out)]
    if group is None:
        out = _beside_as_before(out, rows[at], kind)
    now = {r.stage_id: r for r in out}
    for stage_id, r in before.items():
        left = r if stage_id in now else _without(r, done, new_row, manifest)
        if left is not None and not (stage_id in now and set(r.material_keys) <= set(now[stage_id].material_keys)
                                     and r.parallel == now[stage_id].parallel):
            kept.append(replace(left, raw={**left.raw, _AFTER: order[order.index(stage_id) + 1:] if stage_id in order else []}))
    return out, [*kept, *(r for r in held if not is_static_kin(r.test, kind))], note


def _in_order(items: Iterable[str], like: Sequence[str]) -> tuple[str, ...]:
    """겹치는 것을 빼고 `like`에 있는 것은 그 순서로 앞에, 나머지는 받은 순서로 뒤에."""
    items = tuple(dict.fromkeys(items))
    return (*(x for x in dict.fromkeys(like) if x in items), *(x for x in items if x not in like))


def _place(ids: Sequence[str], row: StageRow) -> int | None:
    """빼 둔 단계가 되돌아올 자리: 빼기 전에 뒤에 있던 단계 가운데 맨 앞의 것 앞. 모르면 None."""
    return next((i for i, stage_id in enumerate(ids) if stage_id in row.raw.get(_AFTER, ())), None)


def _order(rows: Sequence[StageRow], removed: Sequence[StageRow]) -> list[str]:
    """계획의 단계와, 자리를 아는 빼 둔 단계의 ID를 빼기 전의 순서로."""
    ids = [r.stage_id for r in rows]
    for r in removed:
        if r.stage_id not in ids and (i := _place(ids, r)) is not None:
            ids.insert(i, r.stage_id)
    return ids


def _to_places(rows: Sequence[StageRow], kind: TestKind) -> list[StageRow]:
    """되돌린 정적 단계를 빼기 전의 자리로(이 시험의 단계보다는 앞)."""
    out = list(rows)
    for r in [r for r in rows if _AFTER in r.raw]:
        i = next(i for i, x in enumerate(out) if x is r)
        del out[i]
        place = _place([x.stage_id for x in out], r)
        first = next(i for i, x in enumerate(out) if x.test == kind.test_id)
        out.insert(i if place is None else min(place, first), replace(r, raw={k: v for k, v in r.raw.items() if k != _AFTER}))
    return out


def _beside_as_before(rows: Sequence[StageRow], old: StageRow, kind: TestKind) -> list[StageRow]:
    """앞의 다른 시험 단계와 동시에 풀던 단계(`old`)는 바탕이 그보다 앞 차례에 끝나면 그대로 동시에 푼다."""
    out = list(rows)
    at = max(i for i, r in enumerate(out) if r.test == kind.test_id)
    base = next((i for i, r in enumerate(out) if out[at].lock_from == f"{r.stage_id}.{r.lock_output}"), at)
    start = max((i for i in range(at) if i == 0 or not out[i].parallel), default=0)              # 바로 앞 차례의 첫 단계
    if old.parallel and base < start and not {k for r in out[start:at] for k in r.material_keys} & set(out[at].material_keys):
        out[at] = replace(out[at], parallel=True)
    return out


# ---------------------------------------------------------------- 단계 바꾸기

def _one_speed(rows: Sequence[StageRow], at: int, group: SpeedGroup, kind: TestKind, new_row: NewRow,
               removed: Sequence[StageRow], used: Sequence[SpeedGroup], manifest: Any) -> Changed:
    """이 시험의 단계 하나와 한 묶음의 케이스만 남긴다. 같은 값을 찾는 정적 단계도 뺀다(속도가 다른 값이 섞인다). 다른 시험의 단계가 그
    확정값을 받고 있으면 이 시험의 값만 뺀다."""
    out: list[StageRow] = []
    gone: list[StageRow] = []
    cut: list[StageRow] = []
    for i, r in enumerate(rows):
        if i == at:
            out.append(_with_keys(replace(r, cases=group.case_ids, lock_from=""), "static", new_row))
        elif is_static_kin(r.test, kind) and _finds(r, kind) and _taken(r, rows, kind) and (
                left := _without(r, _static_names(kind), new_row, manifest)) is not None:
            out.append(left)
            cut.append(left)
        elif r.test == kind.test_id or is_static_kin(r.test, kind) and _finds(r, kind):
            gone.append(r)
        else:
            out.append(r)
    held = _returning([*removed, *gone], kind, used)
    back, lost = ([r for r in gone if any(r is h for h in held) == want] for want in (True, False))
    notes = [f"계획에서 뺀 {_names(lost, kind)}"] if lost else []
    if back:
        notes.append(f"계획에서 뺀 {_names(back, kind)}. 속도 항까지를 다시 고르면 돌아옵니다")
    if cut:
        notes.append(f"{_names(cut, kind)}에서 {kind.speed_values[0]}만 뺐습니다(다른 시험이 받는 단계)")
    return out, held, " · ".join(notes) or f"{speeds_text((group,))} 곡선만 쓰도록 바꿨습니다"


def _taken(row: StageRow, rows: Sequence[StageRow], kind: TestKind) -> bool:
    """다른 시험의 단계가 이 단계의 확정값을 받는가."""
    return bool(row.lock_output) and any(r.lock_from == f"{row.stage_id}.{row.lock_output}" and r.test != kind.test_id for r in rows)


def _without(row: StageRow, names: Iterable[str], new_row: NewRow, manifest: Any) -> StageRow | None:
    """이 값들을 찾지 않게 한 정적 단계: 남은 값을 정하지 못하는 시편의 케이스도 뺀다. 찾을 값이 남지 않으면 None."""
    names = set(names)
    keys = tuple(k for k in row.material_keys or new_row(row.test, row.cases, "static").material_keys if k.partition(".")[2] not in names)
    return _with_values(row, keys, row.cases, manifest) if keys else None


def _with_values(row: StageRow, keys: tuple[str, ...], case_ids: Iterable[str], manifest: Any) -> StageRow:
    """변수와, 그 변수를 정할 수 있는 시편의 케이스. 시도 횟수는 권장값(자동)이던 단계만 새 변수 수의 권장값으로 바꾼다."""
    names, want = {k.partition(".")[2] for k in keys}, tuple(case_ids)
    known = {c.case_id: c for c in manifest.cases}
    return replace(row, material_keys=keys, cases=tuple(c for c in want if c not in known or _can_fix(manifest, known[c], names)),
                   max_evaluations=suggested_evaluations(len(keys)) if row.auto_evaluations else row.max_evaluations)


def _with_shared_base(rows: Sequence[StageRow], kind: TestKind, new_row: NewRow, manifest: Any, static: tuple[str, tuple[str, ...]]
                      ) -> Sequence[StageRow]:
    """다른 시험이 확정값을 받는 정적 단계가 있고 이 시험의 값을 찾는 정적 단계가 없으면, 그 단계에 이 시험의 값과 케이스를 더한다(정적
    단계 하나를 나눠 받는다)."""
    kin = [r for r in rows if is_static_kin(r.test, kind)]
    base = next((r for r in kin if r.test == static[0] and _taken(r, rows, kind)), None)
    if base is None or any(_finds(r, kind) for r in kin):
        return rows
    more = [k for k in new_row(*static, "static").material_keys if k.partition(".")[2] in _static_names(kind)]
    keys = _in_order((*base.material_keys, *more), new_row(*static, "static").material_keys)        # 어느 시험을 먼저 골랐든 같은 단계
    wide = _with_values(base, keys, _in_order((*base.cases, *static[1]), static[1]), manifest)
    return [wide if r is base else r for r in rows]


def _without_rivals(rows: Sequence[StageRow], others: Iterable[TestKind], kind: TestKind, new_row: NewRow, manifest: Any
                    ) -> list[StageRow]:
    """정적 단계에서, 한 속도 카드로 남아 있는 다른 시험이 찾는 값을 뺀다(같은 값을 두 단계가 찾지 않게)."""
    single = [k for k in others if not any(r.lock_from for r in rows if r.test == k.test_id)]
    names = {n for k in single for n in _static_names(k)}
    return [(_without(r, names, new_row, manifest) or r) if is_static_kin(r.test, kind)
            and any(k.partition(".")[2] in names for k in r.material_keys) else r for r in rows]


def _returning(removed: Sequence[StageRow], kind: TestKind, used: Sequence[SpeedGroup]) -> list[StageRow]:
    """빼 둔 단계 가운데 속도 항까지를 고르면 바탕으로 되돌리는 것: 정적 단계 모두, 없으면 가장 느린 속도만 쓰던 이 시험의 마지막 단계."""
    static = [r for r in removed if is_static_kin(r.test, kind)]
    return static or [r for r in removed if _is_slow_base(r, kind, used)][-1:]


def _is_slow_base(row: StageRow, kind: TestKind, used: Sequence[SpeedGroup]) -> bool:
    """정적 단계 대신 바탕이 될 수 있는 이 시험의 단계인가: 확정값을 받지 않고 가장 느린 속도의 케이스만 쓴다(더 빠른 속도가 있을 때).
    함께 맞추는 시험(`TestKind.rate_base` "joint")에는 그런 단계가 없다."""
    return (kind.rate_base != JOINT and len(used) > 1 and row.test == kind.test_id and not row.lock_from and bool(row.cases)
            and set(row.cases) <= set(used[0].case_ids))


def _with_rates(rows: Sequence[StageRow], at: int, used: Sequence[SpeedGroup], kind: TestKind, new_row: NewRow,
                removed: Sequence[StageRow], static: tuple[str, tuple[str, ...]] | None) -> Changed:
    """바탕 단계를 앞에 두고 그 확정값을 받게 한다. 바탕이 없는 함께 맞춤이면 `_joint`. 이 시험의 다른 단계는 뺀다(되돌리지 않는다)."""
    base, put, note = _base_for(rows, at, used, kind, new_row, removed, static)
    if base is None and not put and not note:
        return _joint(rows, at, used, kind, new_row, removed)
    if gone := [r for i, r in enumerate(rows) if r.test == kind.test_id and i != at and r is not base]:
        note = f"계획에서 뺀 {_names(gone, kind)} · {note}"
    head = [r for r in rows[:at] if r.test != kind.test_id or r is base]
    tail = [r for r in rows[at + 1:] if r.test != kind.test_id and r is not base]
    if base is None:
        head += put
        base = put[-1] if put else None
    elif not any(r is base for r in head):                            # 뒤에 있던 바탕을 앞으로 옮긴다
        base = replace(base, parallel=False)
        head.append(base)
    lock = str(rows[at].raw.get("lock_from") or "")                   # 바탕 단계가 없다: 불러온 계획이 받던 확정값 파일
    if base is not None:
        ready = replace(base, lock_output=base.lock_output or BASE_LOCK)
        if ready.test == kind.test_id:
            if not _is_slow_base(ready, kind, used):
                ready = replace(ready, cases=used[0].case_ids)
            used = used[1:]
        reset = not ready.material_keys or bool({k.partition(".")[2] for k in ready.material_keys} & set(kind.rate_params))
        if reset:
            ready = _with_keys(ready, "static", new_row)
        ready = _joint_base(ready, kind, new_row, fresh=reset)
        head = [ready if r is base else r for r in head]
        lock = f"{ready.stage_id}.{ready.lock_output}"
    stage = replace(rows[at], cases=tuple(cid for g in used for cid in g.case_ids), lock_from=lock, parallel=False)
    stage = _with_keys(stage, "dynamic", new_row)
    if base is not None and base.test == kind.test_id:                # 느린 단계를 바탕으로는 찾을 수 없는 속도 값은 고르지 않는다
        seen = tuple(k for k in stage.material_keys if k.partition(".")[2] not in kind.slow_base_unseen)
        if seen and seen != stage.material_keys:
            stage = replace(stage, material_keys=seen, max_evaluations=suggested_evaluations(len(seen)) if stage.auto_evaluations
                            else stage.max_evaluations)
    return [*head, stage, *tail], (), note


def _base_for(rows: Sequence[StageRow], at: int, used: Sequence[SpeedGroup], kind: TestKind, new_row: NewRow,
              removed: Sequence[StageRow], static: tuple[str, tuple[str, ...]] | None) -> tuple[StageRow | None, list[StageRow], str]:
    """(계획에 있는 바탕 단계, 앞에 넣을 단계들(마지막이 바탕), 안내 글). 계획에 있는 정적 단계 → 빼 둔 단계 → 불러온 계획이 받던 확정값
    파일(단계 없음) → 정적 시험(`static` = (시험, 케이스))의 새 단계 → 가장 느린 속도의 단계(계획에 있는 이 시험의 단계 → 새 단계).
    함께 맞추는 시험은 정적 단계가 이 시험이 정하는 값을 찾지 않아도 그 값을 더 찾게 해(`_joint_base`) 바탕으로 쓰고, 마지막 갈래 대신
    (None, [], "")를 돌려준다(바탕 없음)."""
    others = [*reversed(rows[:at]), *reversed(rows[at + 1:])]
    statics = [r for r in others if is_static_kin(r.test, kind)]
    for r in statics:
        if _finds(r, kind):
            return r, [], f"앞 단계의 확정값을 받도록 바꿨습니다({_names((r,), kind)})"
    for r in statics:                                                 # 함께 맞추는 시험만: 정적 이름 값을 더 찾게 해 바탕으로 쓴다
        if _finds(wider := _joint_base(r, kind, new_row), kind):
            gone = [k.partition(".")[2] for k in r.material_keys if k not in wider.material_keys]
            return r, [], (f"앞 단계의 확정값을 받도록 바꿨습니다({_names((r,), kind)}) · {r.stage_id}에서 "
                           f"{kind.speed_values[0]}도 찾습니다" + (f"({', '.join(dict.fromkeys(gone))}는 뺐습니다)" if gone else ""))
    free = [r for r in others if r.test == kind.test_id and not r.lock_from]
    back = _returning(removed, kind, used)
    if back and not (free and back[-1].test == kind.test_id):         # 이 시험의 단계를 새로 만들었으면 옛것은 되돌리지 않는다
        return None, back, f"계획에 되돌린 {_names(back, kind)}"
    if str(rows[at].raw.get("lock_from") or "").startswith("project:"):
        return None, [], "불러온 계획이 쓰던 확정값 파일을 다시 받도록 바꿨습니다"
    made = _joint_base(new_row(*static, "static"), kind, new_row, fresh=True) if static is not None else None
    if made is None or len(used) > 1 and not _finds(made, kind):      # 정적 데이터가 다른 값만 정하는 시편이다
        if kind.rate_base == JOINT:
            return None, [], ""
        if free:
            own = next((r for r in free if _is_slow_base(r, kind, used)), free[0])
            return own, [], f"가장 느린 속도 {speeds_text(used[:1])}의 단계를 앞에 두었습니다: {own.stage_id}"
        made = new_row(kind.test_id, used[0].case_ids, "static")
        return None, [made], f"가장 느린 속도 {speeds_text(used[:1])}의 단계를 앞에 넣었습니다: {made.stage_id}({', '.join(made.cases)})"
    return None, [made], f"정적 값을 찾는 단계를 앞에 넣었습니다: {made.stage_id}({', '.join(made.cases)})"


def _joint_base(row: StageRow, kind: TestKind, new_row: NewRow, *, fresh: bool = False) -> StageRow:
    """함께 맞추는 시험(`TestKind.rate_base` "joint")의 바탕이 될 같은 계열 정적 단계. 이 시험이 정하는 값을 하나도 찾지 않으면(정적
    시험은 기준값이 있을 때만 σy·Etan을 기본으로 고른다, `TestKind.fit_keys` 둘째 칸) 이 시험의 정적 구분 기본 변수 가운데 그 정적 시험도
    정하는 것(두 설명서의 `fit_keys`, 속도 값 빼고)을 더 찾게 한다 — 바탕이 정적 이름 값을 넘겨야 이 시험의 단계가 속도 항만 찾는다.
    그때 정적 시험의 기본 변수 가운데 이 시험이 정하지 않는 것(`_base_only`, 준정적 압축의 static_e: 크로스헤드 변위로는 작게 나와
    [변수 추천]도 고르지 않는다)은 뺀다. 바탕이 넘길 값은 이 시험이 받는 정적 이름 값이고, 빼면 재료 값을 쓴다. `fresh` = 속도 칸이
    기본 변수로 새로 채운 단계: 이 시험이 정하는 값을 이미 찾아도 그런 변수를 뺀다(사용자가 고른 단계는 고른 대로 둔다). 빼고 나면 이
    시험이 정하는 값이 남지 않을 때는 빼지 않는다. 변수는 `new_row`(이 시험 · 그 단계의 케이스 · 정적 구분)가 고른 것이라 후보
    규칙(탐색할 수 없는 키)을 따른다. 시도 횟수는 권장값이던 단계만 따라간다. 그 밖의 시험·단계는 그대로 돌려준다."""
    if kind.rate_base != JOINT or not is_static_kin(row.test, kind) or not row.material_keys:
        return row
    found = _finds(row, kind)
    if found and not fresh:
        return row
    names = {n for part in TEST_KINDS.require(row.test).fit_keys for n in part} - set(kind.rate_params)
    more = () if found else [k for k in new_row(kind.test_id, row.cases, "static").material_keys if k.partition(".")[2] in names]
    drop = _base_only(row.test, kind)
    keys = tuple(dict.fromkeys((*(k for k in row.material_keys if k.partition(".")[2] not in drop), *more)))
    if not _finds_own(keys, kind):
        keys = tuple(dict.fromkeys((*row.material_keys, *more)))
    if keys == row.material_keys:
        return row
    return replace(row, material_keys=keys,
                   max_evaluations=suggested_evaluations(len(keys)) if row.auto_evaluations else row.max_evaluations)


def _base_only(static_test: str, kind: TestKind) -> set[str]:
    """정적 시험의 기본 변수(설명서 `fit_keys`) 가운데 함께 맞추는 시험 `kind`가 정하지 않는 이름: 바탕 단계가 넘기지 않는다."""
    own = {n for part in kind.fit_keys for n in part}
    return {n for part in TEST_KINDS.require(static_test).fit_keys for n in part} - own - set(kind.rate_params)


def _finds_own(keys: Iterable[str], kind: TestKind) -> bool:
    """찾는 키 가운데 이 시험이 정하는 값이 있는가(`_finds`와 달리 빈 키는 아니다)."""
    names = {n for part in kind.fit_keys for n in part}
    return any(k.partition(".")[2] in names for k in keys)


def _joint(rows: Sequence[StageRow], at: int, used: Sequence[SpeedGroup], kind: TestKind, new_row: NewRow,
           removed: Sequence[StageRow]) -> Changed:
    """바탕 없이 이 시험의 한 단계가 데이터가 있는 모든 속도의 곡선으로 정적 이름 값과 속도 값을 함께 찾는다. 이 시험의 다른 단계는
    뺀다(되돌리지 않는다). 빼 둔 단계는 그대로 들고 있다(정적 데이터가 생기면 바탕으로 돌아온다)."""
    stage = _joint_keys(replace(rows[at], cases=tuple(cid for g in used for cid in g.case_ids), lock_from="", parallel=False),
                        len(used), kind, new_row)
    gone = [r for i, r in enumerate(rows) if r.test == kind.test_id and i != at]
    out = [stage if i == at else r for i, r in enumerate(rows) if i == at or r.test != kind.test_id]
    fixed = _fixed_rates(stage, kind)
    note = f"{speeds_text(used)} 곡선을 한 단계에서 함께 맞추도록 바꿨습니다" + (f"({', '.join(fixed)}는 고정)" if fixed else "")
    return out, tuple(removed), f"계획에서 뺀 {_names(gone, kind)} · {note}" if gone else note


def joint_rate_count(speeds: int, kind: TestKind) -> int:
    """함께 맞춤에서 찾을 속도 값의 수: 속도 묶음 수 − 1까지(설명서 `rate_params` 순서). 속도 2개 → C만, 3개 이상 → C·p."""
    return min(max(speeds - 1, 0), len(kind.rate_params))


def _joint_keys(row: StageRow, speeds: int, kind: TestKind, new_row: NewRow) -> StageRow:
    """함께 맞춤 단계의 변수: 정적 구분의 기본 변수 + 동적 구분의 기본 변수 가운데 속도 값(`joint_rate_count`개까지). 시도 횟수는
    `_with_keys`와 같은 규칙."""
    own = set(kind.rate_params[:joint_rate_count(speeds, kind)])
    static = [k for k in new_row(row.test, row.cases, "static").material_keys if k.partition(".")[2] not in kind.rate_params]
    rates = [k for k in new_row(row.test, row.cases, "dynamic").material_keys if k.partition(".")[2] in own]
    keys = tuple(dict.fromkeys((*static, *rates)))
    return replace(row, material_keys=keys or row.material_keys,
                   max_evaluations=suggested_evaluations(len(keys)) if row.auto_evaluations and keys else row.max_evaluations)


def _fixed_rates(row: StageRow, kind: TestKind) -> list[str]:
    """함께 맞춤 단계가 찾지 않아 재료 값으로 고정되는 속도 값의 이름(설명서 `rate_labels`)."""
    found = {k.partition(".")[2] for k in row.material_keys}
    return [label for name, label in zip(kind.rate_params, kind.rate_labels, strict=True) if name not in found]


def _is_joint(row: StageRow, kind: TestKind, used: Sequence[SpeedGroup]) -> bool:
    """함께 맞춤 모양의 단계인가: 함께 맞추는 시험이고, 확정값을 받지 않고, 속도 값을 찾고, 데이터가 있는 모든 속도(2개 이상)를 쓴다."""
    return (kind.rate_base == JOINT and len(used) > 1 and not row.lock_from and kind.finds_rates(row.material_keys)
            and set(row.cases) == {cid for g in used for cid in g.case_ids})


def stage_role(row: StageRow) -> Literal["static", "dynamic", "joint"]:
    """단계가 찾을 수 있는 변수의 구분(`ProjectService.fit_key_options`의 role): 확정값을 받으면 dynamic, 함께 맞추는 시험에서 확정값
    없이 속도 값을 찾으면 joint(정적 변수 + 속도 값), 그 밖은 static."""
    if row.lock_from:
        return "dynamic"
    kind = TEST_KINDS.get(row.test)
    return "joint" if kind is not None and kind.rate_base == JOINT and kind.finds_rates(row.material_keys) else "static"


def _with_keys(row: StageRow, role: Literal["static", "dynamic"], new_row: NewRow) -> StageRow:
    """변수를 그 구분의 기본값으로. 시도 횟수는 권장값(자동)이던 단계만 새 변수 수의 권장값으로 바꾼다."""
    fresh = new_row(row.test, row.cases, role)
    return replace(row, material_keys=fresh.material_keys or row.material_keys,
                   max_evaluations=fresh.max_evaluations if row.auto_evaluations and fresh.material_keys else row.max_evaluations)


def _names(rows: Sequence[StageRow], kind: TestKind) -> str:
    word = "정적 단계" if all(is_static_kin(r.test, kind) for r in rows) else "단계"
    return f"{word}: {', '.join(r.stage_id for r in rows)}"


__all__ = ["JOINT", "JOINT_NOTE", "NEED_SPEEDS", "OWN_SPEED_NOTE", "RATES", "SAME_SPEED", "SpeedChoice", "SpeedGroup", "base_speed",
           "choice_note", "choose_speed", "current_choice", "default_speed", "first_choice", "fitting_cases", "is_static_kin", "joint_rate_count",
           "not_faster", "same_speed", "saved_stages", "speed_choices", "speed_groups", "speeds_text", "stage_role", "static_base"]

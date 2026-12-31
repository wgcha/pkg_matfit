"""헤드리스 계획 조립(단계 20 A2 §9.5): Stage 편집기의 순수 모델(Qt 비의존)과 에이전트 초안 레시피 조립.

`StageModel`·`StageRow` 등은 `ui/stage_model.py`에서 그대로 옮겼다(동작·기본값 불변, ui는 이 이름을 다시 내보낸다):
레시피 dict ↔ 편집 행, Wave 미리보기, 즉시 표시용 문제 목록. 최종 판정은 `RunService.validate_recipe`(·`compile_plan`)가
한다. Wave 번호는 컴파일러와 같은 `stage_waves`(`recipe_compiler`)로 계산한다 — 이 모듈은 `run_service`를 import하지
않는다(`run_service`도 이 모듈을 import하지 않는다: 순환 여지 없음, `test_layering`).

에이전트 초안(`draft_recipe`)은 GUI 4. 해석 계획과 같은 규칙으로 행을 만든다: 목적함수·게이트 프로필 = 시험 종류
기본(`stage_defaults`, 굽힘은 찾는 변수에 맞는 '맞출 목표'), 게이트 정책 = "stop", 케이스 = 그 시험의 fit 케이스(`fit_cases`), 평가 수 = 변수 수 × 10
(`suggested_evaluations`). 합격 기준(게이트·목적함수)과 발행 방식은 입력으로 받지 않는다(§9.7 — 사람만 바꾼다). 굽힘의 '맞출 목표'만
이름으로 받고, 에이전트가 그 목표를 써도 되는지는 `goal_policy`가 정한다(계약 stage38-bend-goals §9).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from types import MappingProxyType, SimpleNamespace
from typing import Any, Callable, Iterable, Mapping, Sequence

import yaml

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.fit_goals import FitGoal, default_goal, goal_by_key, goal_of
from ap_pkg_matfit.domain.geometry import TAPE_TESTS, mixed_plan_text, package_test_issue
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

# 권장 평가 수는 speed_plan도 쓰므로 아래 층 모듈에 둔다(run_service → recipe_compiler → speed_plan이 이 모듈에
# 닿지 않게, test_layering). 이름은 여기서도 내보낸다
from .eval_budget import DEFAULT_EVALUATIONS, EVALS_PER_VARIABLE, suggested_evaluations
from .recipe_combos import specimen_package
from .recipe_compiler import REPLAY_REF, stage_waves
from .speed_plan import Clear, base_speed, default_speed, fitting_cases, not_faster, speed_groups

DEFAULT_OPTIMIZER = "lhs_search@1"
ADAPTIVE_OPTIMIZER = "adaptive_lhs@3"      # @1·@2 레시피도 그대로 실행된다(재현·재개용)
UNPLANNED_OPTIMIZERS = (REPLAY_REF,)       # 프로그램만 쓰는 탐색 방법(끝난 실행 다시 고르기). 계획에는 고를 수 없다
GATE_POLICIES = ("stop", "continue_with_warning")
LOCK_MODES = ("auto", "manual")
# 기본값이었다가 새 판으로 바뀐 목적함수(이슈 88: 충격 F–t 시작점 정렬·상승 기울기). 화면에는 목적함수 선택이 없어
# 예전 기본값은 사용자가 고른 값이 아니므로 불러올 때 새 판으로 올린다(예전 실행 결과는 계획 스냅샷 그대로).
SUPERSEDED_OBJECTIVES = {"impact_curve_damage_v1": "impact_curve_damage_v2"}


def _keys_text(v: object) -> tuple[str, ...]:
    if isinstance(v, str):
        return tuple(k.strip() for k in v.split(",") if k.strip())
    return tuple(str(k) for k in (v or ()))


@dataclass
class StageRow:
    """UI 편집용 Stage 값. `raw`는 원본 dict(모르는 키·키 순서 보존용)."""
    stage_id: str = ""
    test: str = "bending.3point@1"
    cases: tuple[str, ...] = ()
    material_keys: tuple[str, ...] = ()
    max_evaluations: int = 12
    optimizer: str = DEFAULT_OPTIMIZER
    objective: str = "bending_stiffness_v1"
    gate_policy: str = "stop"
    gate_profile: str = "bending_qualification_v1"
    parallel: bool = False
    lock_output: str = ""
    lock_from: str = ""
    lock_confirmation: str = "auto"
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def auto_evaluations(self) -> bool:
        """시도 횟수가 변수 수의 권장값 그대로인가(사람이 바꾸지 않았다고 본다)."""
        return self.max_evaluations == suggested_evaluations(len(self.material_keys))

    @property
    def goal(self) -> FitGoal | None:
        """지금 목적함수·합격 기준에 맞는 '맞출 목표'. 직접 고친 계획과 목표가 없는 시험은 None."""
        return goal_of(goals_of(self.test), self.objective, self.gate_profile)

    def set_goal(self, key: str) -> None:
        """'맞출 목표'를 고른다(`slope`·`slope_strength`·`full`). 이 시험에 없는 목표면 INVALID_INPUT."""
        goal = goal_by_key(goals_of(self.test), key)
        if goal is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"시험 {self.test}에는 맞출 목표 '{key}'이(가) 없습니다")
        self.objective, self.gate_profile = goal.objective, goal.gate

    def set_keys(self, keys: Iterable[str]) -> None:
        """피팅 변수를 바꾼다. 목표가 바꾸기 전 변수의 기본 목표이면 새 변수의 기본 목표로 따라가고, 사람이 고른 목표와 저장된
        계획의 다른 목표는 그대로 둔다."""
        new = tuple(keys)
        self.objective, self.gate_profile = follow_defaults(
            (self.objective, self.gate_profile), (self.test, self.material_keys), (self.test, new))
        self.material_keys = new

    def set_test(self, test: str) -> None:
        """시험을 바꾼다. 목적함수·합격 기준이 앞 시험의 기본값이면 새 시험의 기본값으로 바꾼다."""
        self.objective, self.gate_profile = follow_defaults(
            (self.objective, self.gate_profile), (self.test, self.material_keys), (test, self.material_keys))
        self.test = test

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "StageRow":
        opt = d.get("optimizer") or {}
        gate = d.get("gate") or {}
        outputs = d.get("outputs") or {}
        return cls(
            stage_id=str(d.get("id", "")), test=str(d.get("test", "")), cases=_keys_text(d.get("cases")),
            material_keys=_keys_text(d.get("material_keys")), max_evaluations=int(opt.get("max_evaluations", 1)),
            optimizer=str(opt.get("id", DEFAULT_OPTIMIZER)), objective=str(d.get("objective", "")),
            gate_policy=str(gate.get("policy", "stop")), gate_profile=str(gate.get("profile", "")),
            parallel=bool(d.get("parallel", False)), lock_output=str(outputs.get("lock", "")),
            lock_from=str(d.get("lock_from", "")), lock_confirmation=str(d.get("lock_confirmation", "auto")),
            raw=copy.deepcopy(dict(d)))

    def to_dict(self) -> dict[str, Any]:
        d = copy.deepcopy(self.raw)
        d["id"] = self.stage_id
        d["test"] = self.test
        d["cases"] = list(self.cases)
        if self.lock_from:
            d["lock_from"] = self.lock_from
        else:
            d.pop("lock_from", None)
        d["material_keys"] = list(self.material_keys)
        opt = dict(d.get("optimizer") or {})
        opt["id"] = self.optimizer
        opt["max_evaluations"] = int(self.max_evaluations)
        d["optimizer"] = opt
        d["objective"] = self.objective
        d["gate"] = {**dict(d.get("gate") or {}), "policy": self.gate_policy, "profile": self.gate_profile}
        if self.lock_output:
            d["outputs"] = {**dict(d.get("outputs") or {}), "lock": self.lock_output}
        else:
            d.pop("outputs", None)
        for key, value, default in (("parallel", self.parallel, False),
                                    ("lock_confirmation", self.lock_confirmation, "auto")):
            if value != default or key in self.raw:
                d[key] = value
            else:
                d.pop(key, None)
        return d


class StageModel:
    def __init__(self, recipe: Mapping[str, Any] | None = None, rows: list[StageRow] | None = None) -> None:
        self.recipe: dict[str, Any] = copy.deepcopy(dict(recipe or {}))
        self.rows: list[StageRow] = rows if rows is not None else []

    @classmethod
    def from_recipe(cls, recipe: Mapping[str, Any]) -> "StageModel":
        rows = [StageRow.from_dict(s) for s in recipe.get("stages", []) if isinstance(s, Mapping)]
        return cls(recipe, rows)

    def upgrade_objectives(self) -> list[str]:
        """예전 기본 목적함수(`SUPERSEDED_OBJECTIVES`)를 새 판으로 바꾸고 바꾼 Stage ID를 돌려준다."""
        changed = []
        for r in self.rows:
            new = SUPERSEDED_OBJECTIVES.get(r.objective)
            if new is not None:
                r.objective = new
                changed.append(r.stage_id)
        return changed

    def to_recipe(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in self.recipe.items():
            out[k] = [r.to_dict() for r in self.rows] if k == "stages" else copy.deepcopy(v)
        if "stages" not in out:
            out["stages"] = [r.to_dict() for r in self.rows]
        return out

    # ---- 편집
    def add(self, row: StageRow | None = None) -> int:
        r = row or StageRow(stage_id=self.new_id())
        self.rows.append(r)
        return len(self.rows) - 1

    def new_id(self, taken: Iterable[str] = ()) -> str:
        """쓰지 않는 단계 ID. `taken` = 표에 없지만 되돌아올 수 있는 단계의 ID."""
        ids = {*taken, *(r.stage_id for r in self.rows)}
        n = len(self.rows) + 1
        while f"stage{n}" in ids:
            n += 1
        return f"stage{n}"

    def remove(self, i: int) -> None:
        del self.rows[i]
        if self.rows:
            self.rows[0].parallel = False

    def move(self, i: int, delta: int) -> int:
        j = i + delta
        if not (0 <= i < len(self.rows) and 0 <= j < len(self.rows)):
            return i
        self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
        self.rows[0].parallel = False
        return j

    def set_parallel(self, i: int, value: bool) -> None:
        if i == 0 and value:
            raise ValueError("첫 단계는 병렬로 둘 수 없다(앞 단계가 없음)")
        self.rows[i].parallel = bool(value)

    def set_optimizer(self, ref: str) -> None:
        for r in self.rows:
            r.optimizer = ref

    # ---- 미리보기·즉시 검사
    def waves(self) -> tuple[int, ...]:
        return stage_waves([SimpleNamespace(parallel=r.parallel) for r in self.rows])  # type: ignore[arg-type]

    def lock_order_issues(self) -> dict[int, str]:
        """Lock 참조가 앞 Stage의 Lock 출력이 아닌 행 → 사유. 컴파일러와 같은 규칙: `project:` 파일 참조가 아니면
        `<앞 Stage ID>.<outputs.lock>` 중 하나여야 한다(recipe_compiler '선행 단계의 outputs.lock이 아니다')."""
        out: dict[int, str] = {}
        for i, r in enumerate(self.rows):
            ref = r.lock_from
            if not ref or ref.startswith("project:"):
                continue
            before = {f"{x.stage_id}.{x.lock_output}" for x in self.rows[:i] if x.stage_id and x.lock_output}
            if ref in before:
                continue
            later = next((j for j, x in enumerate(self.rows) if j >= i and x.lock_output
                          and f"{x.stage_id}.{x.lock_output}" == ref), None)
            if later == i:
                out[i] = f"앞 단계 확정값 받기 {ref}는 이 단계 자신의 넘길 값 이름입니다 — 앞 단계의 확정값만 받을 수 있습니다."
            elif later is not None:
                out[i] = (f"앞 단계 확정값 받기 {ref}는 뒤(행 {later + 1})의 단계입니다 — 앞 단계의 확정값만 받을 수 있습니다"
                          "(순서를 바꾸거나 참조를 고르세요).")
            else:
                out[i] = f"앞 단계 확정값 받기 {ref}는 앞 단계의 넘길 값 이름이 아닙니다(단계 ID·넘길 값 이름을 확인하세요)."
        return out

    def issues(self) -> list[tuple[int, str]]:
        """(행 번호, 메시지). PKG 시험과 테이프 시험이 섞임·빈 ID·중복 ID·첫 행 병렬·Lock 참조 순서·같은 Wave 키 겹침·같은
        Wave Lock 참조·manual인데 Lock 없음."""
        out: list[tuple[int, str]] = []
        seen: dict[str, int] = {}
        waves = self.waves()
        lock_order = self.lock_order_issues()
        if mixed := mixed_plan_text(r.test for r in self.rows):
            first = self.rows[0].test in TAPE_TESTS
            out.append((next(i for i, r in enumerate(self.rows) if (r.test in TAPE_TESTS) != first), mixed))
        for i, r in enumerate(self.rows):
            if i in lock_order:
                out.append((i, lock_order[i]))
            if not r.stage_id.strip():
                out.append((i, "단계 ID가 비어 있습니다."))
            elif r.stage_id in seen:
                out.append((i, f"단계 ID 중복: {r.stage_id} (행 {seen[r.stage_id] + 1})"))
            else:
                seen[r.stage_id] = i
            if i == 0 and r.parallel:
                out.append((i, "첫 단계는 병렬로 둘 수 없습니다."))
            if r.lock_confirmation == "manual" and not r.lock_output:
                out.append((i, "검토 후 확정(manual)에는 넘길 값 이름이 있어야 합니다."))
            if not r.material_keys:
                out.append((i, "피팅 변수가 없습니다."))
        for i, r in enumerate(self.rows):
            for j in range(i):
                o = self.rows[j]
                if waves[i] != waves[j]:
                    continue
                both = sorted(set(r.material_keys) & set(o.material_keys))
                if both:
                    out.append((i, f"같은 실행 차례의 {o.stage_id}와 피팅 변수가 겹칩니다: {', '.join(both)}"))
                if r.lock_from.split(".")[0] == o.stage_id:
                    out.append((i, f"같은 실행 차례의 {o.stage_id} 확정값을 참조할 수 없습니다(직렬로 바꾸세요)."))
        return out


# ---------------------------------------------------------------- 헤드리스 초안(단계 20 A2 §9.5)

# 템플릿 레시피(`project_templates._recipe`·`_PUBLISH`)와 같은 값(시험으로 고정)
DEFAULT_GATE_POLICY = "stop"
DEFAULT_SEED = 7
DEFAULT_MATERIAL_MODEL = "plastic_erosion@1"
DEFAULT_MESH = "aligned_hexa_v1"
DEFAULT_PUBLISH: Mapping[str, Any] = MappingProxyType({
    "approval_mode": "manual", "outputs": ("html", "csv", "lsdyna_mat"), "retention_profile": "keep_best_and_failed"})
ADAPTIVE_SETTING_KEY = "optimizer.adaptive"      # GUI 1. 환경 '적응형 탐색' 사용자 설정(`env_page.ADAPTIVE_KEY`)
AGENT_RECIPE_PREFIX = "agent_"
RECIPE_ISSUE_ROW = -1                            # draft_recipe issues의 레시피 머리(행 아님) 문제


@dataclass(frozen=True, slots=True)
class StageDraft:
    """에이전트 Stage 초안. 게이트·목적함수 칸이 없다(§9.7: 합격 기준은 사람만 바꾼다 — 시험 종류 기본값을 쓴다). `goal`은 굽힘의
    '맞출 목표' 이름이고 비면 찾는 변수에 맞는 기본 목표다."""
    stage_id: str
    test: str
    cases: tuple[str, ...] = ()                 # 비면 그 시험의 fit 케이스(`fit_cases`)
    material_keys: tuple[str, ...] = ()
    max_evaluations: int | None = None          # None = suggested_evaluations(키 수)
    optimizer: str | None = None                # None = adaptive면 ADAPTIVE_OPTIMIZER, 아니면 DEFAULT_OPTIMIZER
    parallel: bool = False
    lock_output: str = ""
    lock_from: str = ""
    lock_confirmation: str = "auto"
    goal: str = ""                              # slope·slope_strength·full(`fit_goals.FitGoal.key`)


def plan_optimizers(refs: Iterable[str]) -> tuple[str, ...]:
    """등록된 탐색 방법 가운데 계획에 고를 수 있는 것."""
    return tuple(r for r in refs if r not in UNPLANNED_OPTIMIZERS)


def goals_of(test_id: str) -> tuple[FitGoal, ...]:
    """이 시험에서 고를 수 있는 '맞출 목표'(3점·4점굽힘). 다른 시험과 모르는 시험은 비어 있다."""
    k = TEST_KINDS.match(test_id)
    return k.goals if k is not None else ()


def stage_defaults(test_id: str, keys: Iterable[str] = ()) -> tuple[str, str]:
    """새 Stage의 (목적함수, 게이트 프로필) = 시험 종류 기본(`TEST_KINDS.resolve`, GUI `stage_page._defaults`와 같은 규칙).
    '맞출 목표'가 있는 시험은 찾는 변수 `keys`에 맞는 기본 목표다: 준정적 탄성계수만 찾으면 '기울기만'(계약 stage38-bend-goals)."""
    k = TEST_KINDS.resolve(test_id)
    goal = default_goal(goals_of(test_id), keys, k.objective)
    return (k.objective, k.gate_profile) if goal is None else (goal.objective, goal.gate)


def follow_defaults(now: tuple[str, str], old: tuple[str, Iterable[str]], new: tuple[str, Iterable[str]]) -> tuple[str, str]:
    """시험이나 피팅 변수를 바꾼 뒤의 (목적함수, 게이트 프로필). `now`가 바꾸기 전 (시험, 변수) `old`의 기본값이면 `new`의
    기본값으로 따라가고, 아니면(사람이 고른 값·저장된 계획의 다른 값) 그대로 둔다."""
    return stage_defaults(*new) if tuple(now) == stage_defaults(*old) else (now[0], now[1])


def fit_cases(manifest: Any, test_id: str, source_of: Callable[[str], str | None] | None = None, *,
              lock_from: str = "", clear: Clear | None = None) -> tuple[str, ...]:
    """새 Stage에 자동으로 넣는 케이스(4번 탭과 에이전트 초안이 함께 쓴다): 그 시험의 `role == "fit"` 케이스(매니페스트 순서),
    산포 대표 케이스(`<케이스>_pNN`)는 뺀다. `source_of`는 보통 `ScatterService.source_of`. 앞 단계 확정값(`lock_from`)이 없으면 속도
    항을 끄는 시험(`TestKind.rate_by_stage`)은 한 속도(`speed_plan.default_speed`, `clear`는 그 인자)의 케이스만 넣는다."""
    cases = tuple(getattr(manifest, "cases", ()) or ())
    kind = TEST_KINDS.get(test_id)
    if kind is not None and kind.rate_by_stage and not lock_from:
        group = default_speed(speed_groups(cases, test_id, source_of), clear)
        if group is not None:
            return group.case_ids
    return tuple(c.case_id for c in fitting_cases(cases, test_id, source_of))


def _draft_cases(manifest: Any, drafts: Sequence[StageDraft], i: int,
                 source_of: Callable[[str], str | None] | None, clear: Clear | None = None) -> tuple[str, ...]:
    """초안 i의 케이스: 준 것, 비었으면 `fit_cases`. 속도 항까지의 두 단계가 같은 시험이면(`TestKind.rate_by_stage`) 뒤 단계가 확정값을
    받는 바탕에는 가장 느린 속도를, 그 확정값을 받는 단계에는 바탕보다 빠른 속도만 넣는다. 함께 맞춤(`TestKind.rate_base` "joint",
    확정값 없이 속도 값을 찾는 단계)에는 모든 속도를 넣는다."""
    d, kind = drafts[i], TEST_KINDS.get(drafts[i].test)
    if given := _keys_text(d.cases):
        return given
    if kind is not None and kind.rate_base == "joint" and not d.lock_from and kind.finds_rates(_keys_text(d.material_keys)):
        return tuple(c.case_id for c in fitting_cases(manifest.cases, d.test, source_of))
    cases = fit_cases(manifest, d.test, source_of, lock_from=d.lock_from, clear=clear)
    if kind is None or not kind.rate_by_stage:
        return cases
    if not d.lock_from:
        out = f"{d.stage_id}.{d.lock_output}"
        linked = bool(d.lock_output) and any(x.test == d.test and x.lock_from == out for x in drafts[i + 1:])
        base = base_speed(speed_groups(manifest.cases, d.test, source_of)) if linked else None
        return cases if base is None else base.case_ids
    at = next((k for k, x in enumerate(drafts[:i]) if x.test == d.test and f"{x.stage_id}.{x.lock_output}" == d.lock_from), None)
    if at is None:
        return cases
    known, under = {c.case_id: c for c in manifest.cases}, _draft_cases(manifest, drafts, at, source_of, clear)
    slow, _all = not_faster([known[cid] for cid in cases], [known[cid] for cid in under if cid in known])
    skip = {cid for g in slow for cid in g.case_ids}
    return tuple(cid for cid in cases if cid not in skip) or cases         # 다 빠지면 컴파일 검사가 속도를 알린다


def agent_recipe_id(recipe_id: str) -> str:
    """에이전트 레시피의 레시피 `id`(= 파일 이름 줄기): `agent_<recipe_id>`."""
    return f"{AGENT_RECIPE_PREFIX}{recipe_id}"


def agent_recipe_path(recipe_id: str) -> str:
    """에이전트 레시피 위치 `recipes/agent_<recipe_id>.yaml`(최상위 — GUI 목록·케이스 삭제 때 레시피 고침이 최상위만 본다)."""
    return f"recipes/{agent_recipe_id(recipe_id)}.yaml"


def recipe_yaml(recipe: Mapping[str, Any]) -> str:
    """레시피 dict → YAML 글(GUI `view_models.dump_recipe`와 같은 바이트)."""
    return yaml.safe_dump(dict(recipe), allow_unicode=True, sort_keys=False)


def default_publish() -> dict[str, Any]:
    """`DEFAULT_PUBLISH`의 YAML로 쓸 수 있는 사본(목록은 list)."""
    return {k: list(v) if isinstance(v, tuple) else v for k, v in DEFAULT_PUBLISH.items()}


def _base_inputs(base: Mapping[str, Any] | None) -> Mapping[str, Any]:
    pi = (base or {}).get("project_inputs")
    return pi if isinstance(pi, Mapping) else {}


def plan_id(path: str) -> str:
    """계획 파일 경로 → 계획 `id`(파일 이름 줄기, 템플릿과 같은 규칙). ID에 쓸 수 없는 글자는 `_`로, 남는 글자가 없으면 plan."""
    stem = PurePosixPath(path.replace("\\", "/")).stem.lower()
    return re.sub(r"[^a-z0-9_-]+", "_", stem).strip("_-")[:64] or "plan"


def new_plan_path(existing: Iterable[str], typed: str = "") -> str:
    """새 계획을 저장할 곳: 사용자가 적은(`typed`) 아직 없는 `recipes/` 파일, 아니면 쓰지 않는 `recipes/plan.yaml`·`plan_2.yaml` …."""
    have = {p.lower() for p in existing}
    typed = typed.replace("\\", "/")
    if typed.startswith("recipes/") and typed.lower() not in have:
        return typed
    rel, n = "recipes/plan.yaml", 1
    while rel in have:
        n += 1
        rel = f"recipes/plan_{n}.yaml"
    return rel


def plan_head(recipe_id: str, package_id: str, profile: str, *, base: Mapping[str, Any] | None = None, revision: int = 1,
              created_by: str | None = None) -> dict[str, Any]:
    """새 계획의 머리말(단계 목록은 빈 자리). 에이전트 초안과 4번 탭의 새 계획이 함께 쓴다. `seed`·재료 모델·메쉬·`validation`은
    `base`에서(없으면 템플릿과 같은 상수), `publish`는 언제나 기본값이다."""
    base = base or {}
    pi = _base_inputs(base)
    seed = base.get("seed")
    head: dict[str, Any] = {"schema_version": 1, "id": recipe_id, "revision": int(revision)}
    if created_by is not None:
        head["created_by"] = created_by
    head |= {
        "seed": int(seed) if isinstance(seed, int) and not isinstance(seed, bool) and seed >= 0 else DEFAULT_SEED,
        "execution_profile": profile,
        "project_inputs": {"package": package_id,
                           "material_model": str(pi.get("material_model") or DEFAULT_MATERIAL_MODEL),
                           "mesh": str(pi.get("mesh") or DEFAULT_MESH)},
        "stages": []}
    if isinstance(base.get("validation"), Mapping):
        head["validation"] = copy.deepcopy(dict(base["validation"]))
    head["publish"] = default_publish()
    return head


def plan_target(manifest: Any, test_ids: Sequence[str], case_ids: Sequence[str]) -> str:
    """새 계획의 대상(PKG·시편): 케이스가 쓰는 첫 대상, 없으면 그 시험에 쓸 수 있는 첫 대상. 아무것도 없으면 빈 글.
    확정한 시험 레시피가 있으면 부르는 쪽이 `recipe_links.plan_package`로 바꾼다."""
    want = set(case_ids)
    for c in manifest.cases:
        if c.case_id in want and (pid := specimen_package(manifest, c)):
            return pid
    fits = (p.package_id for p in manifest.packages if any(package_test_issue(p, t) is None for t in test_ids))
    return next(fits, "")


def draft_recipe(manifest: Any, drafts: Sequence[StageDraft], *, recipe_id: str, base: Mapping[str, Any] | None,
                 execution_profile: str | None, package_id: str, adaptive: bool, created_by: str,
                 revision: int = 1, source_of: Callable[[str], str | None] | None = None, clear: Clear | None = None,
                 ) -> tuple[dict[str, Any], list[tuple[int, str]]]:
    """에이전트 초안 레시피 dict와 문제 목록(비면 저장해도 된다).

    ① 행 = `StageRow(test, cases or `_draft_cases`, material_keys, max_evaluations or suggested_evaluations, optimizer or
    (ADAPTIVE if adaptive else DEFAULT), objective·gate_profile = stage_defaults(test, keys) 또는 준 `goal`, gate_policy = "stop", …)`.
    ② `StageModel(머리, 행).to_recipe()`(GUI와 같은 `to_dict` 규칙). ③ 머리: `schema_version 1`, `id = agent_<recipe_id>`,
    `revision`(새 파일 1, 덮어쓰면 호출자가 기존 + 1), `created_by`, `seed`·`validation`·`project_inputs.material_model`·
    `mesh`는 `base`에서(없으면 상수), `project_inputs.package = package_id`, `execution_profile`(입력 > base >
    매니페스트 `default_profile`), `publish = DEFAULT_PUBLISH`(base의 publish·Stage·게이트·목적함수는 가져오지 않음).
    ④ 문제 = `StageModel.issues()` + 시험 종류에 기본이 없는 시험·그 시험에 없는 목표·케이스 없음·실행 프로필 없음(행 번호, 레시피 머리는
    `RECIPE_ISSUE_ROW`)."""
    base = base or {}
    issues: list[tuple[int, str]] = []
    rows: list[StageRow] = []
    for i, d in enumerate(drafts):
        keys = _keys_text(d.material_keys)
        cases = _draft_cases(manifest, drafts, i, source_of, clear)
        if TEST_KINDS.match(d.test) is None:
            issues.append((i, f"시험 {d.test}에 시험 종류 기본(목적함수·합격 기준)이 없습니다 — 등록된 시험 ID를 쓰세요."))
        if not cases:
            issues.append((i, f"시험 {d.test}의 fit 케이스가 없습니다 — 케이스를 직접 주거나 데이터를 먼저 등록하세요."))
        objective, gate_profile = stage_defaults(d.test, keys)
        optimizer = d.optimizer or (ADAPTIVE_OPTIMIZER if adaptive else DEFAULT_OPTIMIZER)
        n_eval = d.max_evaluations if d.max_evaluations is not None else suggested_evaluations(len(keys))
        rows.append(StageRow(
            stage_id=d.stage_id, test=d.test, cases=cases, material_keys=keys, max_evaluations=int(n_eval),
            optimizer=optimizer, objective=objective, gate_policy=DEFAULT_GATE_POLICY, gate_profile=gate_profile,
            parallel=bool(d.parallel), lock_output=d.lock_output, lock_from=d.lock_from,
            lock_confirmation=d.lock_confirmation))
        if d.goal:
            try:
                rows[-1].set_goal(d.goal)
            except MatfitError as e:
                issues.append((i, e.message))
    profile = execution_profile or str(base.get("execution_profile") or "") or \
        str(getattr(manifest, "default_profile", "") or "")
    if not profile:
        issues.append((RECIPE_ISSUE_ROW, "솔버 실행 설정이 정해지지 않았습니다(계획 파일·프로젝트 기본값)."))
    model = StageModel(plan_head(agent_recipe_id(recipe_id), package_id, profile, base=base, revision=revision,
                                 created_by=created_by), rows)
    issues = [*model.issues(), *issues]
    return model.to_recipe(), sorted(issues, key=lambda t: t[0])


__all__ = [
    "DEFAULT_OPTIMIZER", "ADAPTIVE_OPTIMIZER", "GATE_POLICIES", "LOCK_MODES", "SUPERSEDED_OBJECTIVES", "_keys_text",
    "DEFAULT_EVALUATIONS", "EVALS_PER_VARIABLE", "suggested_evaluations", "StageRow", "StageModel",
    "DEFAULT_GATE_POLICY", "DEFAULT_SEED", "DEFAULT_MATERIAL_MODEL", "DEFAULT_MESH", "DEFAULT_PUBLISH",
    "ADAPTIVE_SETTING_KEY", "AGENT_RECIPE_PREFIX", "RECIPE_ISSUE_ROW", "StageDraft", "UNPLANNED_OPTIMIZERS", "plan_optimizers",
    "goals_of", "stage_defaults", "follow_defaults", "fit_cases",
    "agent_recipe_id", "agent_recipe_path", "recipe_yaml", "default_publish", "plan_id", "new_plan_path", "plan_head",
    "plan_target", "draft_recipe",
]

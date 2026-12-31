"""기본값과 다른 설정 수집(단계 20 A2 §9.7.2): 계획 + 프로젝트 + 카탈로그 → `NONDEFAULT_*` 플래그, 실행 스냅샷
`runs/<id>/snapshot/nondefault.json` 쓰기·읽기.

기본값 출처(코드):
- 게이트: `catalog.builtin_gate(TestKind.gate_profile, "stop")` — **내장 리소스**(프로젝트 `config/profiles/gates/` 덮어쓰기는
  기본이 아니다). TestKind = `TEST_KINDS.match(stage.test_id)`(모르는 시험이면 기본 없음 → 플래그).
- 목적함수: `catalog.builtin_objective(TestKind.objective)`(예전 기본 `SUPERSEDED_OBJECTIVES` 왼쪽도 다르므로 플래그).
- '맞출 목표'가 있는 시험(굽힘, 계약 stage38-bend-goals): 위 두 프로필 대신 목표의 짝과 견준다(`_expected_profiles`). 기본 목표와
  그보다 기준이 낮지 않은 목표는 플래그가 없고, 기준을 낮춘 목표와 직접 고친 짝은 플래그다.
- 종료시간: `ProjectService.auto_end_time(case_id)`(직접 정한 케이스만 본다).
- 탐색 범위: `replace(project, search_bounds=(), search_limits=()).key_bounds(key, spec, 카탈로그 기본 한계)`(초기값 기준
  자동 범위, 사용자 범위·절대 한계 없음, 단계 22 K5: 재료 분류의 카탈로그 물리 한계는 기본에 든다 — 프로젝트는
  `ProjectService.default_limits`, 계획은 `RunPlan.knowledge.limit_for`). 절대 한계 플래그는 사용자 한계가 실제로 좁힌
  쪽만(`limit_origins`가 `user`인 쪽 — 카탈로그 한계만으로는 플래그 없음). 카탈로그·이력 제안 범위를 적용한 키(manifest
  `bound_origins`, 계획 `SearchSpace.origins`)는 기본과 같아도 플래그(사람이 제안을 검토했다는 표시). 추가 탐색 키
  (`sources[i] == "continued"`)는 건너뛴다.

플래그는 제출 때 동결한다(`snapshot_nondefault`, GUI 실행 포함): 계산이 실패해도 제출은 막지 않고 `error`에 사유를 쓴다.
`plan.json`·`plan_hash`는 그대로(별도 파일). 예전 실행에는 파일이 없고 플래그도 없다(`read_nondefault` → None)."""
from __future__ import annotations

import dataclasses
from typing import Any, Callable, Mapping

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE, STRENGTH, default_goal, goal_of
from ap_pkg_matfit.domain.materials import ParameterSpec
from ap_pkg_matfit.domain.nondefault import (
    GATE_FLAG, OBJECTIVE_FLAG, FlagDetail, NondefaultReport, bounds_differ, bounds_flag, build_report,
    end_time_differs, end_time_flag, gate_differs, objective_differs,
)
from ap_pkg_matfit.domain.search_bounds import KeyBounds, Limit, limit_side
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind

from ._snapshot import run_dir
from .ports import ProfileCatalog, ProjectFiles
from .project_service import ProjectManifest

NONDEFAULT_SNAPSHOT = "snapshot/nondefault.json"      # 실행 폴더 기준
CONTINUED_SOURCE = "continued"

AutoEndTime = Callable[[str], "float | None"]


def nondefault_rel(run_id: str) -> str:
    """`runs/<id>/snapshot/nondefault.json`(프로젝트 상대)."""
    return f"{run_dir(run_id)}/{NONDEFAULT_SNAPSHOT}"


# ---------------------------------------------------------------- 키 하나(탐색 범위)

ORIGIN_FLAGGED = ("catalog", "history")              # 이 출처 표시가 붙은 범위는 기본과 같아도 플래그(단계 22 K5)


def default_bounds(project: ProjectManifest, key: str, spec: ParameterSpec,
                   default_limit: Limit | None = None) -> KeyBounds:
    """기본 탐색 범위: 사용자 범위·절대 한계를 뺀 `key_bounds`(초기값 ×0.5~×2·±0.3, 초기값이 없으면 모델 범위).
    `default_limit` = 그 키의 카탈로그 기본 한계(재료 분류, 단계 22 K5 — 컴파일러와 같게 자동 범위를 자른다)."""
    return dataclasses.replace(project, search_bounds=(), search_limits=()).key_bounds(key, spec, default_limit)


def user_limit_side(spec: ParameterSpec, kb: KeyBounds) -> str:
    """사용자 절대 한계가 모델 한계를 실제로 좁힌 쪽(`limit_origin`이 user인 쪽만, `search_bounds.limit_side` 규칙):
    "" | "lower" | "upper" | "both". 카탈로그 기본 한계만으로 좁혀진 쪽은 기본이다."""
    side = limit_side(spec, kb)
    origin = tuple(kb.limit_origin) + ("", "")
    lo = side in ("lower", "both") and origin[0] == "user"
    hi = side in ("upper", "both") and origin[1] == "user"
    return "both" if lo and hi else "lower" if lo else "upper" if hi else ""


def bounds_nondefault(project: ProjectManifest, key: str, spec: ParameterSpec,
                      default_limit: Limit | None = None) -> bool:
    """지금 프로젝트의 그 키 탐색 범위(`key_bounds`)가 기본과 다른가(§9.7.2 `BOUNDS` 판정 — 계획 판정과 같은 규칙).
    `fit_key_options`·`bounds_set`의 키별 `nondefault`. `default_limit` = 카탈로그 기본 한계(`ProjectService.default_limits`).
    카탈로그·이력 제안 범위 출처(`bound_origins`)가 붙은 키는 참."""
    kb = project.key_bounds(key, spec, default_limit)
    d = default_bounds(project, key, spec, default_limit)
    return (bounds_differ(kb.lower, kb.upper, user_limit_side(spec, kb), d.lower, d.upper)
            or project.origins().get(key) in ORIGIN_FLAGGED)


def case_end_time_nondefault(case: Any, auto_end_time: AutoEndTime) -> bool:
    """케이스 하나의 `NONDEFAULT_END_TIME` 판정(`case_set`·`data_summary`): 직접 정한 종료시간이 자동값과 다름(자동값 없음
    포함). 자동 종료시간 케이스는 자동값을 계산하지 않고 거짓."""
    if not bool(getattr(case, "end_time_manual", False)):
        return False
    end = dict(getattr(case, "load", ()) or ()).get("end_time")
    return end_time_differs(True, None if end is None else float(end), auto_end_time(case.case_id))


# ---------------------------------------------------------------- 계획 전체

def material_specs(registry: Any, model_ref: str) -> dict[str, ParameterSpec]:
    """재료 모델 파라미터 {이름: ParameterSpec}(모델을 못 찾으면 빈 dict — 그 계획의 범위 기본을 구할 수 없다)."""
    try:
        model = registry.get("material", model_ref)
    except MatfitError:
        return {}
    return {s.name: s for s in model.parameters()}


def _diff(plan_value: Any, default_value: Any) -> tuple[Any, Any]:
    """dataclass 두 값의 다른 칸만({칸: 값}). 기본이 없으면 (계획 값 전체, None)."""
    if default_value is None:
        return plan_value, None
    if not (dataclasses.is_dataclass(plan_value) and dataclasses.is_dataclass(default_value)
            and type(plan_value) is type(default_value)):
        return plan_value, default_value
    names = [f.name for f in dataclasses.fields(plan_value)
             if getattr(plan_value, f.name) != getattr(default_value, f.name)]
    return ({n: getattr(plan_value, n) for n in names}, {n: getattr(default_value, n) for n in names})


def _builtin(catalog: Any, name: str, *args: str) -> Any:
    fn = getattr(catalog, name, None)
    return None if fn is None else fn(*args)


def _expected_profiles(kind: TestKind, st: Any) -> tuple[str, str]:
    """견줄 기본 (목적함수, 합격 기준) 프로필. '맞출 목표'가 있는 시험은 찾는 변수의 기본 목표와 그보다 기준이 낮지 않은 목표('파손까지',
    기본이 '기울기만'이면 '기울기와 강도'도)를 기본으로 치고, 그 밖은 기본 목표와 견준다."""
    default = default_goal(kind.goals, st.search.keys if st.search is not None else (), kind.objective)
    if default is None:
        return kind.objective, kind.gate_profile
    now = goal_of(kind.goals, getattr(st.objective, "objective_id", ""), getattr(st.gate, "profile_id", ""))
    allowed = (default, FULL, *((STRENGTH,) if default is SLOPE else ()))
    goal = now if now is not None and now in allowed else default
    return goal.objective, goal.gate


def plan_details(plan: Any, project: ProjectManifest, catalog: ProfileCatalog, registry: Any,
                 auto_end_time: AutoEndTime) -> list[FlagDetail]:
    """계획의 기본값과 다른 설정 근거 목록(Stage 순서). 예외는 밖으로(호출자가 `error`로 남긴다)."""
    specs = material_specs(registry, getattr(plan, "material_model_ref", ""))
    out: list[FlagDetail] = []
    auto_cache: dict[str, float | None] = {}

    def auto(cid: str) -> float | None:
        if cid not in auto_cache:
            auto_cache[cid] = auto_end_time(cid)
        return auto_cache[cid]

    for st in plan.stages:
        kind = TEST_KINDS.match(st.test_id)
        want_objective, want_gate = ("", "") if kind is None else _expected_profiles(kind, st)
        if st.gate is not None:
            d = None if kind is None else _builtin(catalog, "builtin_gate", want_gate, "stop")
            if gate_differs(st.gate, d):
                p, dv = _diff(st.gate, d)
                out.append(FlagDetail(GATE_FLAG, st.stage_id, p, dv))
        if st.objective is not None:
            d = None if kind is None else _builtin(catalog, "builtin_objective", want_objective)
            if objective_differs(st.objective, d):
                p, dv = _diff(st.objective, d)
                out.append(FlagDetail(OBJECTIVE_FLAG, st.stage_id, p, dv))
        for case in st.cases:
            if not bool(getattr(case, "end_time_manual", False)):
                continue
            end = dict(case.load).get("end_time")
            a = auto(case.case_id)
            if end_time_differs(True, None if end is None else float(end), a):
                out.append(FlagDetail(end_time_flag(case.case_id), st.stage_id, {"end_time_s": end},
                                      {"end_time_s": a}))
        space = st.search
        if space is None:
            continue
        n = len(space.keys)
        sources = space.sources if len(space.sources) == n else ("",) * n
        limited = space.limited if len(space.limited) == n else ("",) * n
        origins = space.limit_origins if len(space.limit_origins) == n else (("user", "user"),) * n
        marks = space.origins if len(space.origins) == n else ("",) * n
        basis = getattr(plan, "knowledge", None)
        for i, key in enumerate(space.keys):
            if sources[i] == CONTINUED_SOURCE:
                continue
            user_side = _user_side(limited[i], origins[i])
            plan_box = {"lower": space.lower[i], "upper": space.upper[i], "limited": user_side}
            if marks[i] in ORIGIN_FLAGGED:
                plan_box["origin"] = marks[i]
            spec = specs.get(key.partition(".")[2])
            if spec is None:
                out.append(FlagDetail(bounds_flag(key), st.stage_id, plan_box, None))
                continue
            d = default_bounds(project, key, spec, None if basis is None else basis.limit_for(key))
            if (bounds_differ(space.lower[i], space.upper[i], user_side, d.lower, d.upper)
                    or marks[i] in ORIGIN_FLAGGED):
                out.append(FlagDetail(bounds_flag(key), st.stage_id, plan_box, {"lower": d.lower, "upper": d.upper}))
    return out


def _user_side(limited: str, origin: tuple[str, str]) -> str:
    """계획 `SearchSpace.limited`의 쪽 중 출처가 사용자 한계인 쪽만(카탈로그 한계만으로 좁힌 쪽은 기본). 출처 기록이 없는
    예전 계획(`limit_origins` 빈 튜플)은 모두 사용자 한계(그때는 카탈로그 한계가 없었다)."""
    o = tuple(origin) + ("", "")
    lo = limited in ("lower", "both") and o[0] == "user"
    hi = limited in ("upper", "both") and o[1] == "user"
    return "both" if lo and hi else "lower" if lo else "upper" if hi else ""


def plan_flags(plan: Any, project: ProjectManifest, catalog: ProfileCatalog, registry: Any,
               auto_end_time: AutoEndTime) -> NondefaultReport:
    """계획 → 보고서(`flags` 정렬, Stage별 목록, 근거). 예외는 밖으로(`snapshot_nondefault`·`safe_plan_flags`가 잡는다)."""
    details = plan_details(plan, project, catalog, registry, auto_end_time)
    return build_report(details, [st.stage_id for st in plan.stages])


def safe_plan_flags(compute: Callable[[], NondefaultReport]) -> NondefaultReport:
    """계산 실패를 `error`로 바꾼 보고서(플래그는 경고 — 실패가 제출·검증을 막지 않는다)."""
    try:
        return compute()
    except Exception as e:  # noqa: BLE001 - 어떤 계산 실패든 보고서의 error로
        msg = e.message if isinstance(e, MatfitError) else str(e)
        return NondefaultReport.failed(f"{type(e).__name__}: {msg}")


# ---------------------------------------------------------------- 실행 스냅샷

def write_nondefault(files: ProjectFiles, run_id: str, report: NondefaultReport) -> None:
    files.write_json_atomic(nondefault_rel(run_id), report.as_dict(), kind="nondefault")


def snapshot_nondefault(files: ProjectFiles, run_id: str, compute: Callable[[], NondefaultReport]) -> NondefaultReport:
    """제출 때 동결: 계산(실패하면 `error`) → `snapshot/nondefault.json`. 파일 쓰기도 실패하면 그대로 둔다(제출을 막지
    않는다 — 파일 없음 = 플래그 없음)."""
    report = safe_plan_flags(compute)
    try:
        write_nondefault(files, run_id, report)
    except Exception:  # noqa: BLE001 - 보조 기록
        pass
    return report


def read_nondefault(files: ProjectFiles, run_id: str) -> dict[str, Any] | None:
    """`snapshot/nondefault.json`(없거나 못 읽거나 형식이 아니면 None — 예전 실행). `flags`는 문자열 목록, `stages`는
    {Stage: [플래그]}로 정리해 준다."""
    rel = nondefault_rel(run_id)
    try:
        if not files.exists(rel):
            return None
        data = files.read_json(rel)
    except (MatfitError, ValueError, OSError):
        return None
    if not isinstance(data, Mapping):
        return None
    flags = [str(f) for f in data.get("flags") or [] if isinstance(f, str)]
    raw_stages = data.get("stages")
    stages = {str(k): [str(f) for f in v if isinstance(f, str)]
              for k, v in (raw_stages.items() if isinstance(raw_stages, Mapping) else ()) if isinstance(v, list)}
    details = [d for d in data.get("details") or [] if isinstance(d, Mapping)]
    err = data.get("error")
    return {"v": data.get("v"), "flags": sorted(set(flags)), "stages": stages, "details": details,
            "error": err if isinstance(err, str) else None}


__all__ = ["NONDEFAULT_SNAPSHOT", "ORIGIN_FLAGGED", "nondefault_rel", "default_bounds", "user_limit_side",
           "bounds_nondefault", "case_end_time_nondefault",
           "material_specs", "plan_details", "plan_flags", "safe_plan_flags", "write_nondefault",
           "snapshot_nondefault", "read_nondefault"]

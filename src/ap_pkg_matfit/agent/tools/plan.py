"""계획 도구(단계 20 A2 §9.3, since 0.5.0): `fit_key_options`(R0, core)·`plan_validate`(R0, core)·`bounds_set`(R1)·
`plan_draft`(R1, core).

- `fit_key_options`: 4. 해석 계획 › 최적화 피팅 키 후보(`ProjectService.fit_key_options`) + 키별 `nondefault`(§9.7.2 BOUNDS).
- `plan_validate`: `RunService.compile_plan`(제출과 같은 컴파일) → Stage 요약·비용 추정(`agent_policy.plan_jobs`·
  `estimate`, 원문 `plan_estimate`를 대신)·정책 미리보기(`agent_policy.evaluate`, 잠금·장부 기록 없음)·플래그
  (`NONDEFAULT_*` + `STALE_RECIPE:<case>` + 굽힘의 `GOAL_LOWERED:<단계>`). 컴파일 실패는 오류가 아니라 `valid: false` + `issues`.
- `bounds_set`: 사용자 탐색 범위·절대 한계를 지금 값에 **병합**(clear 먼저, 그다음 덮어쓰기)해 `set_search_bounds`·
  `set_search_limits`(전체 교체 서비스). 쓰기 전에 `check_bounds`로 전부 검사(하나라도 틀리면 아무것도 쓰지 않음).
- `plan_draft`: `plan_builder.draft_recipe`로 `recipes/agent_<recipe_id>.yaml`을 만든다(게이트·목적함수·발행 칸은 입력에
  없다 — 합격 기준은 사람만 바꾼다, §9.7.1). 있는 파일은 `expected_recipe_sha256`이 맞아야 덮어쓴다(CONFLICT
  `recipe_exists`·`recipe_changed`). 저장 뒤 같은 컴파일로 검증한다. 굽힘 단계의 `goal`(맞출 목표)은 `application/goal_policy`가
  허락한 것만 받고, 그 밖(합격 기준을 낮추는 것)은 저장하기 전에 POLICY_DENIED `HUMAN_ONLY`다(계약 stage38-bend-goals §9).
- 굽힘 피팅 단계의 요약 행에는 `goal`·`goal_advice`(실행 전 제안)가 더 있다. 다른 시험의 행에는 없다.

쓰기 도구(`bounds_set`·`plan_draft`)는 `guard.write_project`(§9.4 4단계: 열린 프로젝트 → 잠금 → 전환 검사 → 기대 해시)
안에서 핸들러 전체를 돈다. 등록: 이 모듈은 `PLAN_TOOLS`만 정의한다(`toolset.build_toolset()` 등록은 P4, §9.13)."""
from __future__ import annotations

import dataclasses
import re
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping, Sequence

import yaml

from ap_pkg_matfit.application import agent_policy as P
from ap_pkg_matfit.application import goal_policy as GP
from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application.dupont_fit import clear_curves
from ap_pkg_matfit.application.nondefault import bounds_nondefault
from ap_pkg_matfit.domain.digest import clip_text
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.fit_goals import BEND_GOALS, FULL
from ap_pkg_matfit.domain.geometry import is_tape
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.nondefault import bounds_flag
from ap_pkg_matfit.domain.search_bounds import check_bounds

from .. import guard
from ..spec import Tier, ToolContext, ToolSpec
from .common import (
    SOFT_RESULT_BYTES, fit_budget, id_prop, invalid, object_schema, recipe_rel, size_of, with_hash,
)

SINCE = "0.5.0"
MAX_KEYS = 60                   # fit_key_options 키 행
MAX_BOUNDS = 40                 # bounds_set 목록 입력
MAX_STAGES = 8                  # plan_draft Stage 수
MAX_EVALUATIONS = 2000
MAX_CASE_IDS = 50
MAX_ISSUES = 20
REASON_MAX = 80
ADVICE_MAX = 300                # goal_advice의 글
ADVICE_SHORT = 80               # 결과가 상한을 넘을 때
RECIPE_PATH_MAX = 200
RECIPE_ID_MAX = 40
SHA_LEN = 64
STALE_PREFIX = "STALE_RECIPE:"

RECIPE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")          # 레시피 user_id 규칙(agent_ 접두사 포함 ≤ 64)
USER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")            # recipe-v1 user_id
PLUGIN_REF_RE = re.compile(r"^[a-z0-9_.]+@[0-9]+$")               # recipe-v1 plugin_ref
MATERIAL_KEY_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")         # recipe-v1 material_key
LOCK_FROM_RE = re.compile(r"^(?:[a-z0-9_-]+\.[a-z0-9_]+|project:[^#]+#sha256=[0-9a-f]{64})$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")

BOUND_SOURCES = ("manual", "catalog", "history")      # bounds_set 범위 출처(단계 22 K5)
SOURCE_REL_TOL = 1e-6
PLAN_HINT = ("plan_validate",)
INVALID_HINTS = ("fit_key_options", "request_human_action")
HUMAN_HINT = ("request_human_action",)


def _hints(**by_code: tuple[str, ...]) -> Mapping[str, tuple[str, ...]]:
    return MappingProxyType(dict(by_code))


def _now(ctx: ToolContext, app: Any) -> str:
    clock = ctx.workspace.clock() or getattr(app, "clock", None)
    if clock is not None:
        return str(clock.now_utc())
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _issue_rows(issues: Sequence[Issue]) -> list[dict[str, Any]]:
    return [{"code": str(i.code), "path": i.path, "message": clip_text(i.message, 300), "severity": i.severity}
            for i in issues]


def _shrink(data: dict[str, Any], lists: Sequence[str], limit: int = SOFT_RESULT_BYTES) -> dict[str, Any]:
    """§9.3.5: `stages`는 되도록 줄이지 않고 Stage 안 `cases`·`keys`를 먼저 반씩 줄인다(`<키>_more`), 그다음 `goal_advice`의 글(코드와
    권하는 목표는 남긴다), 그다음 `lists`."""
    while size_of(data) > limit:
        cands = [(k == "cases", len(st.get(k) or []), i, k) for i, st in enumerate(data.get("stages") or [])
                 for k in ("cases", "keys") if len(st.get(k) or []) > 1]
        if not cands:
            break
        _c, n, i, k = max(cands)
        st = data["stages"][i]
        keep = n // 2
        st[k] = st[k][:keep]
        st[f"{k}_more"] = int(st.get(f"{k}_more") or 0) + (n - keep)
    if size_of(data) > limit:
        for a in (a for st in data.get("stages") or [] for a in st.get("goal_advice") or []):
            a["message"], a["others"] = clip_text(a["message"], ADVICE_SHORT), []
    return fit_budget(data, lists, limit)


# ---------------------------------------------------------------- 컴파일 요약(plan_validate·plan_draft 공용)

def _stage_rows(plan: Any) -> list[dict[str, Any]]:
    rows = []
    for st in plan.stages:
        rows.append({
            "stage_id": st.stage_id, "kind": st.kind, "test_id": st.test_id,
            "cases": [c.case_id for c in st.cases],
            "keys": list(st.search.keys) if st.search is not None else [],
            "max_evaluations": int(st.max_evaluations), "wave": int(st.wave), "optimizer": st.optimizer_ref,
            "objective_id": None if st.objective is None else st.objective.objective_id,
            "gate_profile": None if st.gate is None else st.gate.profile_id,
            "gate_policy": None if st.gate is None else st.gate.policy})
    return rows


def _add_goals(app: Any, rows: Sequence[dict[str, Any]], stages: Sequence[GP.GoalStage], package_id: str) -> None:
    """'맞출 목표'가 있는 시험의 피팅 단계 행에 `goal`(직접 고친 계획은 null)과 `goal_advice`(실행 전 제안, 없으면 빈 목록)를 더한다."""
    by_id = {r["stage_id"]: r for r in rows}
    for i, st in enumerate(stages):
        if not st.has_goals or st.stage_id not in by_id:
            continue
        g = st.goal
        by_id[st.stage_id].update(
            goal=None if g is None else {"key": g.key, "label": g.label},
            goal_advice=[{"code": a.code, "message": clip_text(a.message, ADVICE_MAX), "recommend": a.recommend, "others": list(a.others)}
                         for a in GP.advise_stage(app.goal_advisor, app.project_files, stages, i, package_id)])


def _seen_results(app: Any, datasets: Mapping[str, str | None] | None = None) -> GP.Solved:
    """시험 데이터의 가장 최근 결과가 '파손까지'인지 보는 판정. `datasets`를 비우면 프로젝트 케이스의 지금 데이터로 본다."""
    if datasets is None:
        datasets = {c.case_id: c.dataset_id for c in app.project_service.load().cases}
    return lambda test, cases: GP.solved_past_failure(app.run_reader, test, cases, datasets)


def goal_flags(app: Any, plan: Any) -> list[str]:
    """`GOAL_LOWERED:<단계>`(판정은 `goal_policy.lowered_flags`). 사람이 4번 탭에서 정한 목표일 수 있어 막지 않고 알린다."""
    return list(GP.lowered_flags(GP.stages_of_plan(plan), _seen_results(app)))


def continued_goal_flags(app: Any, run_id: str) -> list[str]:
    """이전 실행의 목표 그대로 이어지는 추가 탐색에도 같은 판정을 한다."""
    stages, datasets = GP.frozen_stages(app.run_reader.plan(run_id))
    return list(GP.lowered_flags(stages, _seen_results(app, datasets)))


def stale_flags(app: Any, plan: Any) -> list[str]:
    links = getattr(app, "recipe_links", None)
    if links is None:
        return []
    try:
        stale = set(links.stale_cases())
    except MatfitError:
        return []
    cases = {c.case_id for st in plan.stages for c in st.cases}
    return [f"{STALE_PREFIX}{c}" for c in sorted(cases & stale)]


def policy_preview(ctx: ToolContext, app: Any, profile: Any, cost: P.Cost, stage_evals: Sequence[int],
                   profile_only: bool) -> dict[str, Any]:
    """§9.8.4 1~3단계 미리보기(예산 잠금·장부 기록·승인 요청 없음). 호스트가 없으면 닫힌 쪽(POLICY_INVALID)."""
    load = guard.policy(ctx)
    host = ctx.workspace.host
    try:
        totals = P.ledger_totals(P.read_ledger(getattr(host, "agent_files", None)), ctx.session.session_id,
                                 _now(ctx, app))
    except Exception:  # noqa: BLE001 - 미리보기: 장부를 못 읽으면 빈 합계
        totals = P.LedgerTotals()
    refs = guard.run_refs(ctx, app, totals.runs)
    return P.evaluate(load, profile, cost, stage_evals, totals, refs, profile_only=profile_only).summary()


def _compile_summary(ctx: ToolContext, app: Any, rel: str, *, profile_id: str | None = None,
                     case_ids: Sequence[str] = (), mode: str = "recipe", with_policy: bool = True) -> dict[str, Any]:
    """`compile_plan` 한 번 → valid·issues·plan_hash·stages·estimate·(policy)·flags. 컴파일 실패는 `valid: false`."""
    rs = app.run_service
    data: dict[str, Any] = {"valid": False, "issues": [], "issues_more": 0, "recipe_sha256": None,
                            "plan_hash": None, "profile_id": None, "stages": [], "estimate": None, "flags": [],
                            "flags_error": None}
    if with_policy:
        data["policy"] = None
    try:
        plan, profile, warnings = rs.compile_plan(rel, profile_id or None, tuple(case_ids), mode)  # type: ignore[arg-type]
    except MatfitError as e:
        issues = e.issues or (Issue(e.code, "recipe", e.message),)
        data["issues"] = _issue_rows(issues[:MAX_ISSUES])
        data["issues_more"] = max(len(issues) - MAX_ISSUES, 0)
        try:
            data["recipe_sha256"] = sha256_bytes(app.project_files.read_bytes(rel))
        except (MatfitError, OSError):
            pass
        return data
    data["valid"] = True
    data["issues"] = _issue_rows(warnings[:MAX_ISSUES])
    data["issues_more"] = max(len(warnings) - MAX_ISSUES, 0)
    data["recipe_sha256"] = plan.recipe_sha256
    data["plan_hash"] = plan.plan_hash()
    data["profile_id"] = profile.profile_id
    data["stages"] = _stage_rows(plan)
    _add_goals(app, data["stages"], GP.stages_of_plan(plan), plan.package.package_id)
    jobs = P.plan_jobs(plan, profile, True)
    job_s = None
    if jobs > 0:
        try:
            job_s = P.job_seconds(rs, getattr(app, "project_files", None), profile.profile_id)
        except Exception:  # noqa: BLE001 - 추정 보조 정보
            job_s = None
    cost = P.estimate(jobs, profile, job_s)
    data["estimate"] = cost.estimate()
    if with_policy:
        data["policy"] = policy_preview(ctx, app, profile, cost, P.stage_evaluations(plan), mode == "model_only")
    report = rs.plan_flags(plan)
    data["flags"] = sorted({*report.flags, *stale_flags(app, plan), *goal_flags(app, plan)})
    data["flags_error"] = report.error
    return data


# ---------------------------------------------------------------- fit_key_options (R0, core)

def _fit_key_options(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    ps = app.project_service
    m = ps.load()
    pkg = args.get("package_id") or None
    if pkg is not None and m.package(pkg) is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"PKG를 찾을 수 없습니다: {pkg}",
                          issues=(Issue(ErrorCode.NOT_FOUND, "package_id", f"프로젝트에 없는 PKG입니다: {pkg}"),))
    test = str(args.get("test") or "") or None
    specs = ps.material_specs()
    opts = ps.fit_key_options(str(args["role"]), pkg, test)
    dl = ps.default_limits(m)
    know, fams_all, uncl_all = _knowledge_rows(app, m)
    rows = []
    for o in sorted(opts, key=lambda o: not o.enabled):       # 탐색 가능한 키 먼저(같은 묶음 안은 서비스 순서)
        spec = specs.get(o.key.partition(".")[2])
        rows.append({"key": o.key, "unit": o.unit, "lower": o.lower, "upper": o.upper, "enabled": o.enabled,
                     "reason": clip_text(o.reason, REASON_MAX), "has_baseline": o.has_baseline, "role": o.role,
                     "bounds_source": o.bounds_source,
                     "nondefault": bool(spec is not None and bounds_nondefault(m, o.key, spec, dl.get(o.key))),
                     **know(o.key)})
    mats = {r["key"].partition(".")[0] for r in rows}
    data = {"role": args["role"], "package_id": pkg, **({"test": test} if test else {}),
            "families": {k: fams_all[k] for k in sorted(mats) if k in fams_all},
            "unclassified": sorted(k for k in mats if k not in fams_all or k in uncl_all),
            "keys": rows[:MAX_KEYS], "keys_more": max(len(rows) - MAX_KEYS, 0)}
    return fit_budget(data, ("keys",))


def _knowledge_rows(app: Any, m: Any) -> tuple[Any, dict[str, str], set[str]]:
    """(키 → 카탈로그 칸 함수, 재료 → family 분류, 판정에서 분류 없는 재료)(단계 22 K5 §9.3). 칸 = catalog_range·
    catalog_limit·catalog_src·grade(지금 기준값 판정). 재료 지식이 없거나 못 읽으면 칸 없음."""
    kn = getattr(app, "knowledge", None)
    fams = {f.material: f.family_id for f in m.material_families}
    cat = None
    grades: dict[str, str] = {}
    unclassified: set[str] = set()
    if kn is not None:
        try:
            cat = kn.catalog()
            verdict = kn.check_baseline(m)
            grades = {k: str(g) for k, g in verdict.key_grades().items()}
            unclassified = set(verdict.unclassified)
        except MatfitError:
            cat, grades, unclassified = None, {}, set()

    def row(key: str) -> dict[str, Any]:
        """카탈로그 항목이 있는 키만 칸을 더한다(결과 8 KB 안에 키 목록을 지키려고 — 분류는 최상위 `families`)."""
        mat, _, param = key.partition(".")
        fid = fams.get(mat)
        fam = cat.family(fid) if cat is not None and fid else None
        e = fam.param(param) if fam is not None else None
        if e is None:
            return {}
        plain = not e.ratio_to
        out: dict[str, Any] = {
            "catalog_range": [float(e.range[0]), float(e.range[1])] if plain else None,
            # 추정 항목(단계 22 §3.10)은 물리 한계가 없다: 범위는 문헌 어림이고 limit은 모델 입력 범위일 뿐
            "catalog_limit": [float(e.limit[0]), float(e.limit[1])] if plain and not e.estimate else None,
            "catalog_src": list(dict.fromkeys((*e.src, *e.limit_src)))}
        if key in grades:
            out["grade"] = grades[key]
        return out
    return row, fams, unclassified


FIT_KEY_OPTIONS = ToolSpec(
    name="fit_key_options", title="피팅 변수 후보", tier=Tier.R0, since=SINCE, handler=_fit_key_options, core=True,
    input_schema=object_schema({
        "role": {"type": "string", "enum": ["static", "dynamic", "joint"],
                 "description": "단계 역할: static(첫 정적 단계), dynamic(앞 단계 확정값을 받는 동적 단계), joint(충격 압축의 "
                                "함께 맞춤: 앞 단계 확정값 없이 속도가 다른 곡선으로 정적 값과 속도 항을 함께 찾는 단계)"},
        "package_id": id_prop("이 PKG의 재료만(생략하면 프로젝트 모든 PKG의 재료)"),
        "test": {"type": "string", "maxLength": 80,
                 "description": "단계의 시험 ID(예 compression.impact@1). 주면 그 시험이 속도 값으로 쓰는 속도 항(cs_c·cs_p)도 "
                                "후보에 낸다(생략하면 기준값에 있는 속도 항만)"}}, ["role"]),
    hints=_hints(NOT_FOUND=("project_overview",)),
    description=(
        "화면: 4. 해석 계획 › 최적화. 피팅(탐색)할 수 있는 피팅 변수 후보를 준다: keys[{key(<재료>.<파라미터>), unit, lower, upper"
        "(지금 탐색 범위), enabled, reason(탐색할 수 없는 이유, enabled=false일 때), has_baseline(기준값 있음), role, "
        "bounds_source(auto 초기값 기준·manual 사용자 지정·model 모델 한계·limit 절대 한계), nondefault(탐색 범위가 자동 "
        "범위와 다름 = 결과 요약 NONDEFAULT_BOUNDS 플래그), 참고값표 항목이 있는 변수만 catalog_range·catalog_limit(일반 "
        "범위·물리 한계, 비율 항목은 null — 출처 id catalog_src와 함께)·grade(지금 기준값 판정)}], families{재료: family_id}, "
        "unclassified[종류 미지정 재료]. lower·upper는 참고값표의 한계를 이미 반영한다. "
        "탐색 가능한 변수가 먼저 온다. plan_draft의 material_keys와 bounds_set의 key는 이 목록에서 고르고 지어내지 않는다. "
        "role은 첫 단계면 static, 앞 단계 확정값을 받는(lock_from) 단계면 dynamic, 충격 압축(compression.impact@1)을 "
        "lock_from 없이 속도 항까지 찾는 단계면 joint(test와 함께)."))


# ---------------------------------------------------------------- bounds_set (R1)

def _num(v: object) -> float | None:
    return None if v is None else float(v)  # type: ignore[arg-type]


def _bounds_set(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    bounds = list(args.get("bounds") or [])
    clear_b = [str(k) for k in args.get("clear_bounds") or []]
    limits = list(args.get("limits") or [])
    clear_l = [str(k) for k in args.get("clear_limits") or []]
    if not (bounds or clear_b or limits or clear_l):
        raise invalid("bounds", "바꿀 것이 없습니다(bounds·clear_bounds·limits·clear_limits 중 하나 이상 필요)", INVALID_HINTS)
    with guard.write_project(ctx, args) as app:
        ps = app.project_service
        m = ps.load()
        specs = ps.material_specs()
        # 테이프 시편의 재료 값(coh_*)은 시편을 줘야 나온다(PKG는 주지 않아도 지금과 같다)
        known = {o.key for pid in (None, *(p.package_id for p in m.packages if is_tape(p)))
                 for o in ps.fit_key_options("static", pid)}
        issues: list[Issue] = []

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        def check_key(key: str, path: str) -> None:
            if key not in known or specs.get(key.partition(".")[2]) is None:
                bad(path, f"모르는 재료 이름입니다: {key} — fit_key_options 목록에서 고르세요")

        dl = ps.default_limits(m)
        origins: dict[str, str] = {}
        seen: dict[str, str] = {}
        for i, b in enumerate(bounds):
            k = str(b["key"])
            check_key(k, f"bounds.{i}.key")
            if k in seen:
                bad(f"bounds.{i}.key", f"같은 변수가 두 번 있습니다: {k}")
            seen[k] = "bounds"
            if not float(b["lower"]) < float(b["upper"]):
                bad(f"bounds.{i}", f"{k}: 하한이 상한보다 작아야 합니다")
            src = str(b.get("source") or "manual")
            if src != "manual":
                msg = _source_issue(app, m, k, src, float(b["lower"]), float(b["upper"]))
                if msg:
                    bad(f"bounds.{i}.source", msg)
                else:
                    origins[k] = src
        for i, k in enumerate(clear_b):
            if k in seen:
                bad(f"clear_bounds.{i}", f"같은 변수가 bounds와 clear_bounds에 모두 있습니다: {k}")
        seen = {}
        for i, b in enumerate(limits):
            k = str(b["key"])
            check_key(k, f"limits.{i}.key")
            if k in seen:
                bad(f"limits.{i}.key", f"같은 변수가 두 번 있습니다: {k}")
            seen[k] = "limits"
            if b.get("lower") is None and b.get("upper") is None:
                bad(f"limits.{i}", f"{k}: lower·upper 중 하나는 줘야 합니다(한계를 지우려면 clear_limits)")
        for i, k in enumerate(clear_l):
            if k in seen:
                bad(f"clear_limits.{i}", f"같은 변수가 limits와 clear_limits에 모두 있습니다: {k}")
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"bounds_set 입력에 문제가 {len(issues)}건 있습니다: {issues[0].message}",
                              issues=tuple(issues))
        _refuse_wider_limits(app, m, limits)

        old_b = m.manual_bounds()
        old_l = m.limits()
        new_b = dict(old_b)
        for k in clear_b:
            new_b.pop(k, None)
        for b in bounds:
            new_b[str(b["key"])] = (float(b["lower"]), float(b["upper"]))
        new_l = dict(old_l)
        for k in clear_l:
            new_l.pop(k, None)
        for b in limits:
            new_l[str(b["key"])] = (_num(b.get("lower")), _num(b.get("upper")))
        touch_b = bool(bounds or clear_b)
        touch_l = bool(limits or clear_l)
        b_rows = tuple(sorted((k, lo, hi) for k, (lo, hi) in new_b.items()))
        l_rows = tuple(sorted(((k, lo, hi) for k, (lo, hi) in new_l.items()), key=lambda t: t[0]))
        hyp = dataclasses.replace(
            m, search_bounds=b_rows if touch_b else m.search_bounds, bounds_auto=True if touch_b else m.bounds_auto,
            search_limits=l_rows if touch_l else m.search_limits)
        touched = sorted({str(b["key"]) for b in bounds} | set(clear_b) | {str(b["key"]) for b in limits}
                         | set(clear_l))
        for k in touched:
            spec = specs.get(k.partition(".")[2])
            if spec is None:
                continue                                     # 모르는 키를 지우기만 함(지금 프로젝트에 없는 재료)
            for msg in check_bounds(k, spec, hyp.key_bounds(k, spec, dl.get(k)), _limit_src(app, m, k)):
                bad(k, msg)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"탐색 범위·한계 검사에서 문제가 {len(issues)}건 나왔습니다: {issues[0].message}",
                              issues=tuple(issues))
        if touch_b:
            ps.set_search_bounds(list(b_rows), origins=origins)
        if touch_l:
            ps.set_search_limits(list(l_rows))
        m2 = ps.load()
        dl2 = ps.default_limits(m2)
        rows = []
        for k in touched:
            spec = specs.get(k.partition(".")[2])
            if spec is None:
                continue
            kb = m2.key_bounds(k, spec, dl2.get(k))
            rows.append({"key": k, "unit": spec.unit, "lower": kb.lower, "upper": kb.upper, "initial": kb.initial,
                         "source": kb.source, "log": kb.log, "limit_lower": kb.limit[0], "limit_upper": kb.limit[1],
                         "limit_origin": list(kb.limit_origin), "origin": m2.origins().get(k, ""),
                         "nondefault": bounds_nondefault(m2, k, spec, dl2.get(k))})
        changed = [k for k in touched
                   if (old_b.get(k), old_l.get(k)) != (m2.manual_bounds().get(k), m2.limits().get(k))]
        set_keys = sorted(set(m2.manual_bounds()) | set(m2.limits()) | set(m2.origins()))
        flags = [bounds_flag(k) for k in set_keys
                 if specs.get(k.partition(".")[2]) is not None
                 and bounds_nondefault(m2, k, specs[k.partition(".")[2]], dl2.get(k))]
        data = {"bounds": rows, "changed": changed, "flags": flags, **guard.result_meta(app)}
    return fit_budget(data, ("bounds", "flags", "changed"))


_BOUND_ITEM = {"type": "object", "additionalProperties": False, "required": ["key", "lower", "upper"],
               "properties": {"key": {"type": "string", "maxLength": 80, "description": "<재료>.<파라미터>"},
                              "lower": {"type": "number", "description": "탐색 하한(그 변수의 단위)"},
                              "upper": {"type": "number", "description": "탐색 상한(그 변수의 단위)"},
                              "source": {"type": "string", "enum": list(BOUND_SOURCES), "default": "manual",
                                         "description": ("범위 출처: manual(직접), catalog(fit_key_options·"
                                                         "material_knowledge의 참고값표 range 그대로), history(과거 "
                                                         "피팅 기록의 제안 범위 그대로). catalog·history는 서버가 같은지 확인")}}}
_LIMIT_ITEM = {"type": "object", "additionalProperties": False, "required": ["key"],
               "properties": {"key": {"type": "string", "maxLength": 80, "description": "<재료>.<파라미터>"},
                              "lower": {"type": "number", "description": "절대 하한(생략 = 모델 한계)"},
                              "upper": {"type": "number", "description": "절대 상한(생략 = 모델 한계)"}}}
_KEY_LIST = {"type": "array", "maxItems": MAX_BOUNDS, "items": {"type": "string", "maxLength": 80}}

BOUNDS_SET = ToolSpec(
    name="bounds_set", title="탐색 범위·절대 한계 설정", tier=Tier.R1, since=SINCE, handler=_bounds_set,
    input_schema=with_hash({
        "bounds": {"type": "array", "maxItems": MAX_BOUNDS, "items": _BOUND_ITEM,
                   "description": "사용자 탐색 범위(변수별 하한·상한). 지금 값에 병합해 덮어쓴다"},
        "clear_bounds": {**_KEY_LIST, "description": "사용자 범위를 지울 변수(자동 범위로 돌림, 덮어쓰기보다 먼저)"},
        "limits": {"type": "array", "maxItems": MAX_BOUNDS, "items": _LIMIT_ITEM,
                   "description": "사용자 절대 한계(탐색 방법이 범위를 옮겨도 넘지 않는 선, 한쪽만 줄 수 있음)"},
        "clear_limits": {**_KEY_LIST, "description": "절대 한계를 지울 변수(모델 한계만)"},
    }),
    hints=_hints(INVALID_INPUT=("fit_key_options",), CONFLICT=("project_overview",)),
    description=(
        "화면: 4. 해석 계획 › 최적화(R1, 기대 해시 필수). 피팅 변수의 탐색 범위(bounds)·절대 한계(limits)를 지금 프로젝트 값에 "
        "병합한다(clear_* 먼저, 그다음 덮어쓰기; 준 변수만 바뀜). 쓰기 전에 모두 검사하고 하나라도 틀리면(모르는 변수·"
        "하한≥상한·모델 한계 밖·초기값이 범위 밖) 아무것도 쓰지 않는다. 기본 탐색 범위는 초기값(기준값) ×0.5~×2(비율 "
        "계수) 또는 ±0.3(비중 계수)이다. 기본과 다른 범위·한계는 허용되지만 결과 요약에 NONDEFAULT_BOUNDS:<key>로 "
        "표시된다(사람이 검토). 종류가 지정된 재료는 참고값표의 물리 한계가 기본 절대 한계다: 범위·초기값이 그 밖이면 "
        "INVALID_INPUT, 절대 한계를 참고값표보다 넓히면 POLICY_DENIED PLAUSIBILITY_LIMIT(사람만 가능 — "
        "request_human_action). 참고값표·과거 피팅 기록의 범위를 source로 적용하면 출처가 남고 NONDEFAULT_BOUNDS로 "
        "표시된다. data: bounds[{key, unit, lower, upper, initial, "
        "source, log, limit_lower, limit_upper, limit_origin, origin, nondefault}](바꾼 변수), changed[], "
        "flags[NONDEFAULT_BOUNDS:<key>], manifest_hash(다음 쓰기에 그대로), project_root. 변수는 fit_key_options에서 "
        "고른다."))


def _entry(app: Any, m: Any, key: str) -> tuple[str, Any]:
    """키 → (재료 분류 family ID, 병합 카탈로그 항목 | None). 분류·지식 없음 → ("", None)."""
    mat, _, param = key.partition(".")
    fid = m.family_of(mat) or ""
    kn = getattr(app, "knowledge", None)
    if not fid or kn is None:
        return fid, None
    try:
        fam = kn.family(fid)
    except MatfitError:
        return fid, None
    return fid, (fam.param(param) if fam is not None else None)


def _limit_src(app: Any, m: Any, key: str) -> str:
    _fid, e = _entry(app, m, key)
    return ", ".join(e.limit_src or e.src) if e is not None else ""


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= SOURCE_REL_TOL * max(abs(a), abs(b), 1e-300)


def _source_issue(app: Any, m: Any, key: str, source: str, lower: float, upper: float) -> str:
    """`bounds[].source`가 catalog·history면 그 범위가 정말 카탈로그 range·이력 제안 범위인지(상대 1e-6). 문제가 없으면 ""."""
    fid, e = _entry(app, m, key)
    if not fid:
        return f"{key}: 재료 종류가 지정되지 않아 {source} 범위가 없습니다. source manual로 주세요"
    if source == "catalog":
        if e is None or e.ratio_to:
            return f"{key}: {fid}에 이 파라미터의 참고값표 범위가 없습니다(비율 항목 포함). source manual로 주세요"
        if not (_close(lower, float(e.range[0])) and _close(upper, float(e.range[1]))):
            return (f"{key}: 참고값표 범위 [{float(e.range[0]):g}, {float(e.range[1]):g}]와 다릅니다. 그대로 쓰거나 "
                    "source manual로 주세요")
        return ""
    kn = getattr(app, "knowledge", None)
    param = key.partition(".")[2]
    stat = None
    if kn is not None:
        try:
            stat = next((h for h in kn.history_stats(fid) if h.param == param), None)
        except MatfitError:
            stat = None
    lo, hi = (getattr(stat, "lower", None), getattr(stat, "upper", None)) if stat is not None else (None, None)
    if lo is None or hi is None:
        return f"{key}: {fid} 과거 피팅 기록의 제안 범위가 없습니다. source manual로 주세요"
    if not (_close(lower, float(lo)) and _close(upper, float(hi))):
        return f"{key}: 과거 피팅 기록의 제안 범위 [{float(lo):g}, {float(hi):g}]와 다릅니다. 그대로 쓰거나 source manual로 주세요"
    return ""


def _refuse_wider_limits(app: Any, m: Any, limits: Sequence[Mapping[str, Any]]) -> None:
    """분류된 재료 키의 사용자 절대 한계를 카탈로그 물리 한계보다 넓히면 거절(단계 22 K5 §9.3, 사람만 — 로컬 카탈로그 한계
    변경도 사람만). 좁히기·한쪽 생략(그쪽은 카탈로그 기본)은 허용."""
    for b in limits:
        k = str(b["key"])
        fid, e = _entry(app, m, k)
        if e is None or e.ratio_to or e.estimate:
            continue                         # 추정 항목은 카탈로그 물리 한계가 없다(모델 범위는 컴파일이 막는다)
        lo, hi = float(e.limit[0]), float(e.limit[1])
        ulo, uhi = _num(b.get("lower")), _num(b.get("upper"))
        if (ulo is not None and ulo < lo) or (uhi is not None and uhi > hi):
            src = ", ".join(e.limit_src or e.src)
            raise guard.GuardError(
                ErrorCode.POLICY_DENIED,
                f"{k}: 절대 한계를 참고값표의 물리 한계 [{lo:g} ~ {hi:g}]({fid}, 출처 {src or '-'})보다 넓힐 수 없습니다. "
                "에이전트는 참고값표의 한계를 넘는 값을 쓰지 않습니다. 정말 필요하면 사람에게 근거와 함께 요청하세요",
                hint=("request_human_action",), retryable=False,
                detail=(("reason", "PLAUSIBILITY_LIMIT"), ("key", k), ("catalog_limit", f"{lo:g} ~ {hi:g}"),
                        ("limit_src", src)))


# ---------------------------------------------------------------- plan_validate (R0, core)

def _existing_recipe(app: Any, raw: object, path: str) -> str:
    rel = recipe_rel(raw, path)
    if not app.project_files.exists(rel):
        raise MatfitError(ErrorCode.NOT_FOUND, f"계획 파일을 찾을 수 없습니다: {rel}",
                          issues=(Issue(ErrorCode.NOT_FOUND, path, f"파일을 찾을 수 없습니다: {rel}"),))
    return rel


def _plan_validate(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    rel = _existing_recipe(app, args["recipe_path"], "recipe_path")
    data = _compile_summary(ctx, app, rel, profile_id=args.get("profile_id") or None,
                            case_ids=[str(c) for c in args.get("case_ids") or []], mode=str(args["mode"]))
    return _shrink({"recipe_path": rel, "mode": args["mode"], **data}, ("issues", "flags", "stages"))


PLAN_VALIDATE = ToolSpec(
    name="plan_validate", title="계획 검사·비용 추정", tier=Tier.R0, since=SINCE, handler=_plan_validate, core=True,
    input_schema=object_schema({
        "recipe_path": {"type": "string", "maxLength": RECIPE_PATH_MAX,
                        "description": "프로젝트 안의 계획 파일 경로 recipes/<이름>.yaml(plan_draft 결과의 recipe_path)"},
        "profile_id": id_prop("솔버 실행 설정 ID(생략하면 계획 파일 → 프로젝트 기본 → 서버 기본)"),
        "case_ids": {"type": "array", "maxItems": MAX_CASE_IDS, "items": {"type": "string", "maxLength": 80},
                     "description": "model_only(모델 생성만)에서 모델을 만들 케이스(생략 = 계획 케이스 전부)"},
        "mode": {"type": "string", "enum": ["recipe", "model_only"], "default": "recipe",
                 "description": "recipe = 최적화 실행, model_only = 모델 생성만(해석 0건)"}}, ["recipe_path"]),
    hints=_hints(NOT_FOUND=("plan_draft",), INVALID_INPUT=("plan_draft",)),
    description=(
        "화면: 4. 해석 계획 › 최적화(읽기, 실행 요청 전 확인). 계획 파일을 실행 요청과 똑같이 검사해 본다(파일·실행을 만들지 않음). "
        "data: valid(검사 통과), issues[{code, path, message, severity}](실패면 오류 목록, 성공이면 경고), "
        "recipe_sha256(계획 파일 식별값), plan_hash, profile_id, stages[{stage_id, kind, test_id, cases, keys 피팅 변수, "
        "max_evaluations 최대 시도 횟수, wave 실행 차례, optimizer 탐색 방법, objective_id, gate_profile 합격 기준 세트, "
        "gate_policy 기준 미달 시 동작, 굽힘만: goal{key, label} 맞출 목표(직접 고친 계획은 null)·goal_advice[{code, message, "
        "recommend 권하는 목표, others}]}], estimate{jobs(솔버 해석 수), job_s, est_wall_s(예상 소요 시간, 같은 설정의 "
        "기록이 없으면 null·basis no_history)}, policy{verdict: allowed|needs_approval|denied, reasons}(에이전트 허용 "
        "기준 미리보기 — needs_approval이면 run_submit이 사람 승인을 요청한다), flags(NONDEFAULT_GATE·"
        "NONDEFAULT_OBJECTIVE·NONDEFAULT_END_TIME:<case>·NONDEFAULT_BOUNDS:<key> = 기본값과 다른 설정, STALE_RECIPE:<case>"
        " = 시험 레시피를 다시 확정해야 함, GOAL_LOWERED:<단계> = '파손까지'로 푼 결과가 나온 케이스를 더 낮은 "
        "목표로 맞춤). valid=false는 오류가 아니다: issues를 보고 plan_draft·bounds_set 등으로 고친 뒤 "
        "다시 부른다. 합격 기준·목적함수 플래그는 사람이 바꾼 합격 기준이라는 뜻(에이전트가 바꿀 수 없음)."))


# ---------------------------------------------------------------- plan_draft (R1, core)

def _stage_drafts(app: Any, m: Any, stages: Sequence[Mapping[str, Any]]) -> list[PB.StageDraft]:
    issues: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    tests = set(app.registry.refs("test"))
    optimizers = set(PB.plan_optimizers(app.registry.refs("optimizer")))
    case_ids = {c.case_id for c in m.cases}
    out = []
    for i, s in enumerate(stages):
        p = f"stages.{i}"
        sid, test = str(s["stage_id"]), str(s["test"])
        if not USER_ID_RE.fullmatch(sid):
            bad(f"{p}.stage_id", f"단계 ID 형식(^[a-z0-9][a-z0-9_-]{{0,63}}$)이 아닙니다: {sid!r}")
        if not PLUGIN_REF_RE.fullmatch(test) or test not in tests:
            bad(f"{p}.test", f"등록되지 않은 시험입니다: {test!r} (registry_list kind=test)")
        keys = PB._keys_text(s["material_keys"])
        if not keys:
            bad(f"{p}.material_keys", "피팅 변수가 없습니다(쉼표 목록) — fit_key_options에서 고르세요")
        for k in keys:
            if not MATERIAL_KEY_RE.fullmatch(k):
                bad(f"{p}.material_keys", f"피팅 변수 형식(<재료>.<파라미터>)이 아닙니다: {k!r}")
        cases = PB._keys_text(s.get("cases") or "")
        for c in cases:
            if c not in case_ids:
                bad(f"{p}.cases", f"프로젝트에 없는 케이스입니다: {c!r}")
        opt = s.get("optimizer") or None
        if opt is not None and opt not in optimizers:
            bad(f"{p}.optimizer", f"계획에 고를 수 없는 탐색 방법입니다: {opt!r} (registry_list kind=optimizer)")
        goal = str(s.get("goal") or "")
        if goal and not PB.goals_of(test):
            bad(f"{p}.goal", f"맞출 목표(goal)는 굽힘 시험에만 있습니다: {test!r}. 이 단계에서는 빼세요")
        lock_out = str(s.get("lock_output") or "")
        if lock_out and not USER_ID_RE.fullmatch(lock_out):
            bad(f"{p}.lock_output", f"넘길 값 이름(lock_output) 형식이 아닙니다: {lock_out!r}")
        lock_from = str(s.get("lock_from") or "")
        if lock_from and not LOCK_FROM_RE.fullmatch(lock_from):
            bad(f"{p}.lock_from", f"앞 단계 확정값 받기(lock_from)는 <앞 단계 ID>.<넘길 값 이름> 형식이어야 합니다: {lock_from!r}")
        n_eval = s.get("max_evaluations")
        out.append(PB.StageDraft(
            stage_id=sid, test=test, cases=cases, material_keys=keys,
            max_evaluations=None if n_eval is None else int(n_eval), optimizer=opt, parallel=bool(s.get("parallel")),
            lock_output=lock_out, lock_from=lock_from, lock_confirmation=str(s.get("lock_confirmation") or "auto"), goal=goal))
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"plan_draft 단계 입력에 문제가 {len(issues)}건 있습니다: {issues[0].message}",
                          issues=tuple(issues))
    return out


def _read_yaml(app: Any, rel: str, path: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(app.project_files.read_bytes(rel).decode("utf-8-sig"))
    except (MatfitError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise invalid(path, f"계획 파일을 읽을 수 없습니다: {rel}: {getattr(e, 'message', e)}") from None
    if not isinstance(data, dict):
        raise invalid(path, f"계획 파일 형식이 아닙니다(mapping 아님): {rel}")
    return data


def _recipe_conflict(reason: str, message: str, app: Any, **detail: str) -> guard.GuardError:
    return guard.GuardError(ErrorCode.CONFLICT, message, hint=PLAN_HINT, retryable=False,
                            detail=(("reason", reason), *detail.items(), ("project_root", guard.root_of(app))))


def _plan_package(app: Any, m: Any, case_ids: Sequence[str], base: Mapping[str, Any] | None) -> str:
    links = getattr(app, "recipe_links", None)
    pick = links.plan_package(case_ids) if links is not None else None
    if pick is not None and pick.conflict:
        if pick.message:                    # 테이프: 시편들의 재료 이름이 다르다
            raise invalid("stages", pick.message, INVALID_HINTS)
        used = ", ".join(f"{pid}({', '.join(cs)})" for pid, cs in pick.cases.items())
        raise invalid("stages", f"단계의 케이스에 확정된 시험 레시피의 PKG가 서로 다릅니다: {used}. 한 계획은 PKG 하나만 씁니다(같은 "
                                "PKG로 확정한 케이스만 고르세요)", INVALID_HINTS)
    if pick is not None and pick.package_id is not None:
        return str(pick.package_id)
    pi = (base or {}).get("project_inputs")
    base_pkg = pi.get("package") if isinstance(pi, Mapping) else None
    if isinstance(base_pkg, str) and m.package(base_pkg) is not None:
        return base_pkg
    if not m.packages:
        raise invalid("stages", "프로젝트에 PKG가 없습니다", INVALID_HINTS)
    return str(m.packages[0].package_id)


def _refuse_lower_goals(app: Any, stages: Sequence[GP.GoalStage], package_id: str) -> None:
    """합격 기준을 낮추는 '맞출 목표'면 POLICY_DENIED `HUMAN_ONLY`(판정은 `goal_policy.refusals`, 쓰기 전에 부른다)."""
    found = GP.refusals(
        stages, lambda i: GP.advise_stage(app.goal_advisor, app.project_files, stages, i, package_id, FULL), _seen_results(app))
    if not found:
        return
    r = found[0]
    raise guard.GuardError(
        ErrorCode.POLICY_DENIED, r.message, hint=HUMAN_HINT, retryable=False,
        detail=(("reason", "HUMAN_ONLY"), ("stage_id", r.stage_id), ("goal", r.goal), ("why", r.code),
                *((("run_id", r.run_id),) if r.run_id else ()), ("project_root", guard.root_of(app))),
        issues=tuple(Issue(ErrorCode.POLICY_DENIED, f"stages.{x.index}.goal", x.message) for x in found))


def _plan_draft(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    recipe_id = str(args["recipe_id"])
    if not RECIPE_ID_RE.fullmatch(recipe_id):
        raise invalid("recipe_id", f"계획 파일 ID(recipe_id) 형식(^[a-z0-9][a-z0-9_-]{{0,39}}$)이 아닙니다: {recipe_id!r}")
    stages_in = list(args["stages"])
    if not stages_in:
        raise invalid("stages", "단계가 하나 이상 있어야 합니다")
    exp_sha = args.get("expected_recipe_sha256") or None
    if exp_sha is not None and not SHA_RE.fullmatch(exp_sha):
        raise invalid("expected_recipe_sha256", "64자리 소문자 16진수(recipe_sha256)여야 합니다")
    profile = args.get("execution_profile") or None
    if profile is not None and not USER_ID_RE.fullmatch(profile):
        raise invalid("execution_profile", f"솔버 실행 설정 ID 형식이 아닙니다: {profile!r}")
    with guard.write_project(ctx, args) as app:
        ps = app.project_service
        m = ps.load()
        drafts = _stage_drafts(app, m, stages_in)
        base = None
        if args.get("base_recipe"):
            base = _read_yaml(app, _existing_recipe(app, args["base_recipe"], "base_recipe"), "base_recipe")
        source_of = getattr(getattr(app, "scatter", None), "source_of", None)
        clear = clear_curves(ps)
        all_cases = [c for d in drafts for c in (d.cases or PB.fit_cases(m, d.test, source_of, lock_from=d.lock_from, clear=clear))]
        package_id = _plan_package(app, m, list(dict.fromkeys(all_cases)), base)
        rel = PB.agent_recipe_path(recipe_id)
        files = app.project_files
        revision = 1
        created = not files.exists(rel)
        if not created:
            current = sha256_bytes(files.read_bytes(rel))
            if exp_sha is None:
                raise _recipe_conflict("recipe_exists", f"계획 파일 {rel}이 이미 있습니다. 덮어쓰려면 plan_validate로 받은 "
                                       "recipe_sha256을 expected_recipe_sha256에 주세요", app, path=rel,
                                       current_sha256=current)
            if exp_sha != current:
                raise _recipe_conflict("recipe_changed", f"계획 파일 {rel}이 그사이 바뀌었습니다. plan_validate로 다시 "
                                       "읽으세요", app, path=rel, expected_sha256=exp_sha, current_sha256=current)
            try:
                old_rev = _read_yaml(app, rel, "recipe_id").get("revision")
                revision = int(old_rev) + 1 if isinstance(old_rev, int) and old_rev >= 1 else 1
            except MatfitError:
                revision = 1
        recipe, issues = PB.draft_recipe(
            m, drafts, recipe_id=recipe_id, base=base, execution_profile=profile, package_id=package_id,
            adaptive=True, created_by=f"agent:{ctx.session.session_id}", revision=revision, source_of=source_of,
            clear=clear)
        if issues:
            rows = tuple(Issue(ErrorCode.INVALID_INPUT,
                               "execution_profile" if row == PB.RECIPE_ISSUE_ROW else f"stages.{row}", msg)
                         for row, msg in issues)
            raise MatfitError(ErrorCode.INVALID_INPUT, f"계획 초안에 문제가 {len(rows)}건 있습니다: {rows[0].message}", issues=rows)
        model = PB.StageModel.from_recipe(recipe)
        goal_stages = GP.stages_of_rows(model.rows)
        _refuse_lower_goals(app, goal_stages, package_id)
        text = PB.recipe_yaml(recipe)
        ref = ps.save_recipe(rel, text)
        if ctx.call_info is not None:
            ctx.call_info.add_created("recipe", rel)
        summary = _compile_summary(ctx, app, rel, with_policy=False)
        if not summary["stages"]:                     # 컴파일 실패: 쓴 초안 행을 보여 준다
            summary["stages"] = [{"stage_id": r.stage_id, "kind": "fit", "test_id": r.test, "cases": list(r.cases),
                                  "keys": list(r.material_keys), "max_evaluations": r.max_evaluations, "wave": w,
                                  "optimizer": r.optimizer, "objective_id": r.objective,
                                  "gate_profile": r.gate_profile, "gate_policy": r.gate_policy}
                                 for r, w in zip(model.rows, model.waves(), strict=True)]
            _add_goals(app, summary["stages"], goal_stages, package_id)
        summary["recipe_sha256"] = ref.sha256
        data = {"recipe_path": rel, "recipe_id": recipe["id"], "revision": revision, "created": created,
                "package_id": package_id, "execution_profile": recipe["execution_profile"], **summary,
                **guard.result_meta(app)}
    return _shrink(data, ("issues", "flags", "stages"))


_STAGE_ITEM = {
    "type": "object", "additionalProperties": False, "required": ["stage_id", "test", "material_keys"],
    "properties": {
        "stage_id": {"type": "string", "maxLength": 64, "description": "단계 ID(소문자·숫자·_·-)"},
        "test": {"type": "string", "maxLength": 80, "description": "시험 ID(예 bending.3point@1, registry_list)"},
        "material_keys": {"type": "string", "maxLength": 1000,
                          "description": "피팅 변수 쉼표 목록(예 \"emc.static_e, die.static_e\", fit_key_options)"},
        "cases": {"type": "string", "maxLength": 2000,
                  "description": "케이스 ID 쉼표 목록(생략·\"\" = 그 시험의 fit 케이스, 산포 대표 케이스 제외. 테이프 고속·고속 전단은 "
                                 "lock_from이 없으면 가장 빠른 속도만(고속 전단은 두 값을 모두 정할 수 있는 가장 빠른 속도), 뒤 단계가 lock_from으로 받는 바탕이면 가장 느린 속도만. 충격 압축은 "
                                 "lock_from이 없으면 가장 빠른 속도만, material_keys에 cs_c가 있으면 모든 속도)"},
        "max_evaluations": {"type": "integer", "minimum": 1, "maximum": MAX_EVALUATIONS,
                            "description": "최대 시도 횟수(생략 = max(12, 변수 수 × 10))"},
        "optimizer": {"type": "string", "maxLength": 80,
                      "description": "탐색 방법 ID(생략 = adaptive_lhs@3 적응형 LHS, registry_list kind=optimizer)"},
        "parallel": {"type": "boolean", "description": "앞 단계와 동시에 실행(같은 실행 차례, 첫 단계는 안 됨)"},
        "lock_output": {"type": "string", "maxLength": 64, "description": "이 단계가 뒤 단계에 넘길 값의 이름(뒤 단계가 받음)"},
        "lock_from": {"type": "string", "maxLength": 200,
                      "description": "앞 단계 확정값 받기: <앞 단계 ID>.<lock_output>. 고속 전단의 바탕은 ENF나 고속 전단 단계만 된다"},
        "goal": {"type": "string", "enum": [g.key for g in BEND_GOALS],
                 "description": "굽힘(3점·4점) 단계의 맞출 목표: slope 기울기만(시험이 파손하기 전까지의 탄성계수), slope_strength 기울기와 "
                                "강도(같은 기준 + 시험의 최대 하중에서 층별 강도 계산, 해석 수 같음), full 파손까지. 생략 = 기본(찾는 변수가 "
                                "모두 static_e면 slope, 아니면 full). 고를 수 있는 것: 기본 목표, goal_advice의 recommend가 권한 목표, "
                                "full, 그리고 slope가 되면 slope_strength도. 그 밖과, 같은 시험 데이터의 가장 최근 결과가 full로 푼 것인데 "
                                "낮추는 것(생략한 기본값 포함)은 POLICY_DENIED HUMAN_ONLY — full로 두거나 request_human_action으로 사람에게 "
                                "4. 해석 계획 탭의 '맞출 목표'를 부탁한다"},
        "lock_confirmation": {"type": "string", "enum": ["auto", "manual"],
                              "description": "결과 확정 방식: auto 자동 확정(합격 판정이 통과면), manual 검토 후 확정(사람 또는 run_confirm_lock)"}}}

PLAN_DRAFT = ToolSpec(
    name="plan_draft", title="계획 파일 초안", tier=Tier.R1, since=SINCE, handler=_plan_draft, core=True,
    input_schema=with_hash({
        "recipe_id": {"type": "string", "maxLength": RECIPE_ID_MAX,
                      "description": "계획 파일 ID(소문자·숫자·_·-, ≤40) → recipes/agent_<recipe_id>.yaml"},
        "stages": {"type": "array", "maxItems": MAX_STAGES, "items": _STAGE_ITEM,
                   "description": "단계 1~8개(순서 = 실행 순서)"},
        "base_recipe": {"type": "string", "maxLength": RECIPE_PATH_MAX,
                        "description": "seed·validation·재료 모델·메쉬를 가져올 계획 파일 recipes/…(단계·합격 기준·목적함수·"
                                       "내보내기 설정은 가져오지 않음)"},
        "execution_profile": id_prop("계획 파일의 솔버 실행 설정(생략 = base_recipe → 프로젝트 기본)"),
        "expected_recipe_sha256": {"type": "string", "maxLength": SHA_LEN,
                                   "description": "같은 recipe_id 파일이 이미 있을 때만: 덮어쓸 계획 파일의 recipe_sha256"},
    }, ["recipe_id", "stages"]),
    hints=_hints(INVALID_INPUT=INVALID_HINTS, NOT_FOUND=("plan_validate",), CONFLICT=("project_overview",)),
    description=(
        "화면: 4. 해석 계획 › 최적화(R1, 기대 해시 필수). 단계 초안으로 계획 파일 recipes/agent_<recipe_id>.yaml을 만들거나 "
        "덮어쓰고 바로 검사한다. 합격 기준은 사람만 바꾼다: 단계의 gate·gate_policy·gate_profile·objective와 publish는 "
        "입력에 없고(주면 INVALID_INPUT) 시험 종류 기본 목적함수·합격 기준 세트, 기준 미달 시 멈춤(stop), 내보내기 "
        "manual(수동)을 쓴다 — 바꾸려면 request_human_action(change_acceptance). 굽힘은 goal(맞출 목표)을 고르되 기준을 "
        "낮추면 POLICY_DENIED HUMAN_ONLY다. 생략 기본: cases = 그 시험의 "
        "fit 케이스, max_evaluations = max(12, 변수 수×10), optimizer = adaptive_lhs@3, PKG = 케이스에 확정된 시험 "
        "레시피의 PKG. 테이프 고속(tape.impact@1)·고속 전단(tape.shear@1)은 lock_from이 없으면 한 속도 카드, 속도 항까지는 "
        "바탕 단계(정적 시험이나 가장 느린 속도) + lock_from이다. "
        "충격 압축(compression.impact@1)도 같고(바탕은 준정적 압축), 준정적 곡선 없이 속도가 다른 충격 곡선뿐이면 "
        "lock_from 없이 함께 찾는다(role joint). 어느 쪽인지 사용자에게 묻는다. 같은 파일이 있으면 "
        "expected_recipe_sha256이 맞아야 덮어쓴다(없으면 CONFLICT recipe_exists, "
        "다르면 recipe_changed). data: recipe_path, recipe_id, revision, created, recipe_sha256, valid, issues, "
        "package_id, stages, estimate, flags(뜻은 plan_validate), manifest_hash, "
        "project_root. valid=false면 issues대로 고쳐 다시 부른다. 실행은 run_submit."))

PLAN_TOOLS: tuple[ToolSpec, ...] = (FIT_KEY_OPTIONS, BOUNDS_SET, PLAN_DRAFT, PLAN_VALIDATE)

__all__ = ["PLAN_TOOLS", "FIT_KEY_OPTIONS", "BOUNDS_SET", "PLAN_DRAFT", "PLAN_VALIDATE"]

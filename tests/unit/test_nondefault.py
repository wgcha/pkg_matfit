"""기본값과 다른 설정 판정(단계 20 A2 §9.7.2): `domain/nondefault`(허용차·플래그·보고서)와
`application/nondefault`(계획 + 프로젝트 + 카탈로그 → 플래그), `FileProfileCatalog.builtin_*`."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.nondefault import (
    bounds_nondefault, case_end_time_nondefault, default_bounds, plan_details, plan_flags, read_nondefault,
    safe_plan_flags, snapshot_nondefault,
)
from ap_pkg_matfit.domain import nondefault as N
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE, STRENGTH
from ap_pkg_matfit.infrastructure.files.profiles import BUILTIN_PROFILES
from tests.fixtures.make_project import RECIPE_PATH, make_project, write_config_profile


# ---------------------------------------------------------------- domain: 허용차·판정

def test_close_uses_relative_tolerance_with_scale_floor():
    assert N.close(1.0, 1.0, 0.0, 1e-5)
    assert N.close(1.0, 1.0 + 0.9e-5, 0.0, 1e-5)
    assert not N.close(1.0, 1.0 + 1.1e-5, 0.0, 1e-5)
    assert not N.close(0.0, 1e-9, 0.0, 1e-5)                   # 0 근처: scale이 없으면 아주 작은 차이도 다름
    assert N.close(0.0, 0.9e-5, 1.0, 1e-5)                     # scale(기본 범위 폭)이 바닥
    assert not N.close(0.0, 1.1e-5, 1.0, 1e-5)
    assert not N.close(float("nan"), 1.0, 1.0, 1.0)
    assert N.close(float("inf"), float("inf"), 0.0, 1e-5) and not N.close(float("inf"), 1.0, 0.0, 1e-5)


def test_end_time_rule():
    assert not N.end_time_differs(False, 5.0, 1.0)             # 자동 종료시간 케이스는 언제나 거짓
    assert not N.end_time_differs(False, 5.0, None)
    assert N.end_time_differs(True, 1.0, None)                 # 직접 정했는데 자동값을 못 구함
    assert not N.end_time_differs(True, 1.0 * (1 + 0.9e-3), 1.0)
    assert N.end_time_differs(True, 1.0 * (1 + 1.1e-3), 1.0)
    assert N.END_TIME_REL_TOL == 1e-3 and N.BOUNDS_REL_TOL == 1e-5


def test_bounds_rule_tolerance_scale_and_limited():
    assert not N.bounds_differ(10.0, 40.0, "", 10.0, 40.0)
    tol = 1e-5 * 40.0                                           # rel × max(|a|, |b|, 폭 30) — 상한 쪽은 값 40이 바닥
    assert not N.bounds_differ(10.0, 40.0 + 0.9 * tol, "", 10.0, 40.0)
    assert N.bounds_differ(10.0, 40.0 + 1.1 * tol, "", 10.0, 40.0)
    tol = 1e-5 * 30.0                                           # 하한 쪽: 값 10보다 폭 30이 크다(scale)
    assert not N.bounds_differ(10.0 + 0.9 * tol, 40.0, "", 10.0, 40.0)
    assert N.bounds_differ(10.0 + 1.1 * tol, 40.0, "", 10.0, 40.0)
    assert not N.bounds_differ(0.25e-5, 0.6, "", 0.0, 0.6)     # 하한 0: 폭 0.6이 scale
    assert N.bounds_differ(1e-5, 0.6, "", 0.0, 0.6)
    assert N.bounds_differ(10.0, 40.0, "upper", 10.0, 40.0)   # 절대 한계가 모델 한계를 좁힘


def test_report_dedupes_sorts_and_keeps_empty_stages():
    d = [N.FlagDetail(N.bounds_flag("b.x"), "s2", {"lower": 1.0}, {"lower": 2.0}),
         N.FlagDetail(N.GATE_FLAG, "s1", {"policy": "continue_with_warning"}, {"policy": "stop"}),
         N.FlagDetail(N.bounds_flag("b.x"), "s2", {"lower": 9.0}, None),           # 같은 (Stage, 플래그) → 첫 근거
         N.FlagDetail(N.end_time_flag("c1"), "s1", {"end_time_s": 1.0}, {"end_time_s": float("nan")})]
    r = N.build_report(d, ["s1", "s2", "s3"])
    assert r.flags == ("NONDEFAULT_BOUNDS:b.x", "NONDEFAULT_END_TIME:c1", "NONDEFAULT_GATE")
    assert dict(r.stages) == {"s1": ("NONDEFAULT_END_TIME:c1", "NONDEFAULT_GATE"), "s2": ("NONDEFAULT_BOUNDS:b.x",),
                              "s3": ()}
    out = r.as_dict()
    assert out["v"] == 1 and out["error"] is None and out["stages"]["s3"] == []
    assert [x["flag"] for x in out["details"]] == list(r.flags)
    assert out["details"][0]["plan"] == {"lower": 1.0} and out["details"][1]["default"] == {"end_time_s": None}
    json.dumps(out, allow_nan=False)
    bad = N.NondefaultReport.failed("boom").as_dict()
    assert bad == {"v": 1, "flags": [], "stages": {}, "details": [], "error": "boom"}
    assert N.is_nondefault_flag("NONDEFAULT_GATE") and not N.is_nondefault_flag("PLATEAU")


# ---------------------------------------------------------------- application: 계획 → 플래그

@pytest.fixture()
def proj(tmp_path):
    fx = make_project(tmp_path)
    return fx, fx.app()


def _flags(app, plan=None, auto=None):
    rs = app.run_service
    plan = plan or rs.compile_plan(RECIPE_PATH)[0]
    ps = app.project_service
    return plan_flags(plan, ps.load(), app.profile_catalog, app.registry, auto or ps.auto_end_time)


def test_fixture_plan_flags_manual_bounds_and_old_objective(proj):
    fx, app = proj
    r = _flags(app)
    assert r.error is None
    assert r.flags == ("NONDEFAULT_BOUNDS:die.static_e", "NONDEFAULT_BOUNDS:emc.dynamic_e",
                       "NONDEFAULT_BOUNDS:emc.static_e", "NONDEFAULT_OBJECTIVE")      # 고정 범위 + 예전 충격 목적함수
    assert r.stage_flags("impact_fit") == ("NONDEFAULT_BOUNDS:emc.dynamic_e", "NONDEFAULT_OBJECTIVE")
    assert r.stage_flags("validation") == ()
    obj = next(d for d in r.details if d.flag == N.OBJECTIVE_FLAG)
    assert obj.plan["objective_id"] == "impact_curve_damage_v1" and obj.default["objective_id"] == "impact_curve_damage_v2"


def test_auto_bounds_have_no_flags_and_tolerance_boundary(proj):
    fx, app = proj
    ps = app.project_service
    ps.set_search_bounds([])                                    # 사용자 범위 없음 = 자동 범위
    plan = app.run_service.compile_plan(RECIPE_PATH)[0]
    assert not [f for f in _flags(app, plan).flags if f.startswith(N.BOUNDS_PREFIX)]
    m = ps.load()
    spec = ps.material_specs()["static_e"]
    d = default_bounds(m, "die.static_e", spec)
    st = plan.stages[0]
    i = st.search.keys.index("die.static_e")

    def with_lower(v):
        lower = list(st.search.lower)
        lower[i] = v
        s = replace(st, search=replace(st.search, lower=tuple(lower)))
        return replace(plan, stages=(s, *plan.stages[1:]))

    tol = N.BOUNDS_REL_TOL * max(d.lower, d.upper - d.lower)       # 폭이 scale
    assert "NONDEFAULT_BOUNDS:die.static_e" not in _flags(app, with_lower(d.lower + 0.5 * tol)).flags
    assert "NONDEFAULT_BOUNDS:die.static_e" in _flags(app, with_lower(d.lower + 2.0 * tol)).flags
    cont = replace(st, search=replace(st.search, lower=tuple(v * 1.5 for v in st.search.lower),
                                      sources=("continued",) * len(st.search.keys)))
    assert not [f for f in _flags(app, replace(plan, stages=(cont, *plan.stages[1:]))).flags
                if f.startswith(N.BOUNDS_PREFIX) and f.split(":")[1] in st.search.keys]


def test_limits_flag_only_when_they_narrow_the_model_limit(proj):
    fx, app = proj
    ps = app.project_service
    ps.set_search_bounds([])
    spec = ps.material_specs()["static_e"]
    ps.set_search_limits([("die.static_e", spec.lower / 10, None)])     # 모델 한계보다 넓음 → 실제로 좁히지 않음
    m = ps.load()
    assert not bounds_nondefault(m, "die.static_e", spec)
    assert "NONDEFAULT_BOUNDS:die.static_e" not in _flags(app).flags
    d = default_bounds(m, "die.static_e", spec)
    ps.set_search_limits([("die.static_e", None, d.upper * 0.9)])        # 자동 상한을 자름
    m = ps.load()
    assert bounds_nondefault(m, "die.static_e", spec)
    det = next(x for x in plan_details(app.run_service.compile_plan(RECIPE_PATH)[0], m, app.profile_catalog,
                                       app.registry, ps.auto_end_time) if x.flag == "NONDEFAULT_BOUNDS:die.static_e")
    assert det.plan["limited"] == "upper" and det.default == {"lower": d.lower, "upper": d.upper}


def test_old_project_bounds_auto_false_ignores_template_ranges(proj):
    fx, app = proj
    ps = app.project_service
    m = ps.load()
    ps.save(replace(m, bounds_auto=False))                              # 예전 프로젝트: search_bounds는 무시
    assert not [f for f in _flags(app).flags if f.startswith(N.BOUNDS_PREFIX)]


def test_gate_project_override_and_policy_and_builtin_catalog(proj):
    fx, app = proj
    cat = app.profile_catalog
    builtin = cat.builtin_gate("bending_qualification_v1", "stop")
    assert builtin is not None and builtin == cat.gate("bending_qualification_v1", "stop")
    assert "NONDEFAULT_GATE" not in _flags(app).flags
    raw = json.loads((BUILTIN_PROFILES / "gates" / "bending_qualification_v1.json").read_text(encoding="utf-8"))
    raw["max_rel_error_pct"] = float(raw.get("max_rel_error_pct", 10.0)) + 5.0
    write_config_profile(fx.root, "gates", "bending_qualification_v1", raw)   # 프로젝트가 내장 임계값을 덮음
    app2 = fx.app()
    assert app2.profile_catalog.gate("bending_qualification_v1", "stop") != builtin
    assert app2.profile_catalog.builtin_gate("bending_qualification_v1", "stop") == builtin
    r = _flags(app2)
    assert r.stage_flags("static_fit") and "NONDEFAULT_GATE" in r.stage_flags("static_fit")
    gd = next(d for d in r.details if d.flag == N.GATE_FLAG)
    assert set(gd.plan) == {"max_rel_error_pct"}
    text = (fx.root / RECIPE_PATH).read_text(encoding="utf-8")
    (fx.root / RECIPE_PATH).write_text(text.replace("{policy: stop, profile: impact_qualification_v1}",
                                                    "{policy: continue_with_warning, profile: impact_qualification_v1}"),
                                       encoding="utf-8")
    assert "NONDEFAULT_GATE" in _flags(app).stage_flags("impact_fit")
    assert cat.builtin_gate("no_such_gate", "stop") is None and cat.builtin_objective("no_such") is None
    assert cat.builtin_gate("../gates/x", "stop") is None
    assert cat.builtin_objective("impact_curve_damage_v2") == cat.objective("impact_curve_damage_v2")


def test_unknown_test_or_catalog_without_builtin_is_flagged(proj):
    fx, app = proj
    ps = app.project_service
    plan = app.run_service.compile_plan(RECIPE_PATH)[0]
    st = replace(plan.stages[0], test_id="nosuch.kind@1")
    r = plan_flags(replace(plan, stages=(st, *plan.stages[1:])), ps.load(), app.profile_catalog, app.registry,
                   ps.auto_end_time)
    assert {"NONDEFAULT_GATE", "NONDEFAULT_OBJECTIVE"} <= set(r.stage_flags("static_fit"))

    class Bare:                                         # builtin_*가 없는 카탈로그(시험 대역) → 기본 없음 = 플래그
        pass
    r = plan_flags(plan, ps.load(), Bare(), app.registry, ps.auto_end_time)
    assert "NONDEFAULT_GATE" in r.stage_flags("static_fit")


def test_end_time_flags_manual_vs_auto(proj):
    fx, app = proj
    ps = app.project_service
    auto = ps.auto_end_time("bend_a_front")
    assert auto is not None and auto > 0
    case = ps.load().case("bend_a_front")
    assert not case.end_time_manual
    ps.update_case(replace(case, load=tuple(sorted({**dict(case.load), "end_time": auto * 3}.items()))))
    assert not [f for f in _flags(app).flags if f.startswith(N.END_TIME_PREFIX)]   # 자동 케이스는 값이 달라도 거짓
    ps.set_end_time("bend_a_front", auto * (1 + 0.5e-3))                          # 화면 값 다시 적기 = 기본
    assert "NONDEFAULT_END_TIME:bend_a_front" not in _flags(app).flags
    assert not case_end_time_nondefault(ps.load().case("bend_a_front"), ps.auto_end_time)
    ps.set_end_time("bend_a_front", auto * 1.5)
    r = _flags(app)
    assert "NONDEFAULT_END_TIME:bend_a_front" in r.stage_flags("static_fit")
    det = next(d for d in r.details if d.flag == "NONDEFAULT_END_TIME:bend_a_front")
    assert det.plan == {"end_time_s": auto * 1.5} and det.default == {"end_time_s": auto}
    assert case_end_time_nondefault(ps.load().case("bend_a_front"), ps.auto_end_time)
    ps.set_end_time("bend_a_front", auto)
    assert "NONDEFAULT_END_TIME:bend_a_front" in _flags(app, auto=lambda cid: None).flags   # 자동값 없음 + manual


def test_snapshot_helpers_never_raise(proj, monkeypatch):
    fx, app = proj
    files = app.project_files

    def boom():
        raise MatfitError(ErrorCode.INVALID_INPUT, "계산 실패")
    r = snapshot_nondefault(files, "run-x", boom)
    assert r.error == "MatfitError: 계산 실패" and r.flags == ()
    assert read_nondefault(files, "run-x") == {"v": 1, "flags": [], "stages": {}, "details": [],
                                                "error": "MatfitError: 계산 실패"}
    assert read_nondefault(files, "run-none") is None
    (fx.root / "runs" / "run-x" / "snapshot" / "nondefault.json").write_text("[1, 2]", encoding="utf-8")
    assert read_nondefault(files, "run-x") is None
    monkeypatch.setattr(files, "write_json_atomic", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    assert snapshot_nondefault(files, "run-y", lambda: N.NondefaultReport()).error is None   # 쓰기 실패도 삼킴
    assert safe_plan_flags(lambda: 1 / 0).error.startswith("ZeroDivisionError")


# ---------------------------------------------------------------- 맞출 목표(굽힘): 기준을 낮춘 목표만 표시

@pytest.mark.parametrize("keys,goal,flags", [
    (None, SLOPE, ()), (None, STRENGTH, ()), (None, FULL, ()),                       # 탄성계수만 찾는 단계
    (("emc.static_e", "emc.sigma_y"), FULL, ()),
    (("emc.static_e", "emc.sigma_y"), SLOPE, (N.GATE_FLAG, N.OBJECTIVE_FLAG)),       # 기본보다 기준을 낮췄다
    (("emc.static_e", "emc.sigma_y"), STRENGTH, (N.GATE_FLAG, N.OBJECTIVE_FLAG))])
def test_goal_flags(proj, keys, goal, flags):
    fx, app = proj
    plan = app.run_service.compile_plan(RECIPE_PATH)[0]
    st, cat = plan.stages[0], app.profile_catalog
    space = st.search if keys is None else replace(st.search, keys=keys)
    st = replace(st, objective=cat.objective(goal.objective), gate=cat.gate(goal.gate, "stop"), search=space)
    details = plan_details(replace(plan, stages=(st,)), app.project_service.load(), cat, app.registry,
                           app.project_service.auto_end_time)
    assert tuple(sorted(d.flag for d in details if d.flag in (N.GATE_FLAG, N.OBJECTIVE_FLAG))) == flags


def test_edited_goal_pair_is_flagged(proj):
    fx, app = proj
    plan = app.run_service.compile_plan(RECIPE_PATH)[0]
    cat = app.profile_catalog
    st = replace(plan.stages[0], objective=cat.objective(SLOPE.objective))           # 합격 기준은 '파손까지'의 것
    details = plan_details(replace(plan, stages=(st,)), app.project_service.load(), cat, app.registry,
                           app.project_service.auto_end_time)
    assert [d.flag for d in details if d.flag in (N.GATE_FLAG, N.OBJECTIVE_FLAG)] == [N.GATE_FLAG]

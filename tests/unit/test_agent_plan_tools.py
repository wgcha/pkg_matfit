"""계획 도구(단계 20 A2 §9.3 P1): `fit_key_options`·`bounds_set`·`plan_validate` — 지역 레지스트리로 시험한다
(`build_toolset()` + `PLAN_TOOLS` + `HUMAN_TOOLS`; `toolset.py` 등록은 P4). `plan_draft`는
`tests/integration/test_agent_plan_draft.py`.

- 명세: 등급·since·core·§4 스키마·설명 길이·hint 이름이 지역 레지스트리에 있음.
- `fit_key_options`: 탐색 가능한 키 먼저, 키별 `nondefault`, 없는 PKG → NOT_FOUND(hint project_overview).
- `bounds_set`: 병합·clear·한계, 모르는 키·하한≥상한·모델 한계 밖·초기값 밖·같은 키 충돌 → INVALID_INPUT이고
  **아무것도 쓰지 않음**, 기대 해시(없음·틀림), `read_only` → POLICY_DENIED, 플래그.
- `plan_validate`: 제출과 같은 컴파일(plan_hash·잡 수 = `plan_jobs`), 정책 미리보기(호스트 있음 = 허용, 없음 =
  POLICY_INVALID, 장부·승인 요청 없음), 컴파일 실패 = `valid: false`, NOT_FOUND(hint plan_draft), 경로 오류,
  model_only 잡 0, `STALE_RECIPE:<case>`, 결과 크기 줄이기."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ap_pkg_matfit.agent.schema_rules import schema_issues
from ap_pkg_matfit.agent.spec import MAX_DESCRIPTION, AgentSession, Mode, Tier, ToolContext
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.tools import plan as T
from ap_pkg_matfit.agent.tools.common import SOFT_RESULT_BYTES, size_of
from ap_pkg_matfit.agent.tools.human import HUMAN_TOOLS
from ap_pkg_matfit.application import agent_policy as P
from ap_pkg_matfit.domain.hashing import sha256_bytes
from tests.fixtures.agent_host import make_host
from tests.fixtures.make_project import RECIPE_PATH, make_project

H0 = "0" * 64
BOUND_FLAGS = ["NONDEFAULT_BOUNDS:die.static_e", "NONDEFAULT_BOUNDS:emc.dynamic_e", "NONDEFAULT_BOUNDS:emc.static_e"]


def _registry():
    reg = build_toolset()
    for spec in (*T.PLAN_TOOLS, *HUMAN_TOOLS):
        reg.register(spec)
    return reg


REG = _registry()


@pytest.fixture
def proj(tmp_path):
    fx = make_project(tmp_path)
    return fx, fx.app()


def _ctx(app, mode: Mode = Mode.OPERATE) -> ToolContext:
    return ToolContext(app, AgentSession("ses-20261218T090000-abcdef", mode, "pytest"))


def _ok(ctx, name, args=None):
    env = REG.call(ctx, name, {} if args is None else args)
    assert env["ok"], env.get("error")
    return env["data"]


def _err(ctx, name, args=None):
    env = REG.call(ctx, name, {} if args is None else args)
    assert not env["ok"], env.get("data")
    return env["error"]


def _project_json(fx) -> bytes:
    return (fx.root / "project.json").read_bytes()


# ---------------------------------------------------------------- 명세

def test_plan_tool_specs():
    names = {s.name: s for s in T.PLAN_TOOLS}
    assert list(names) == ["fit_key_options", "bounds_set", "plan_draft", "plan_validate"]
    tiers = {"fit_key_options": Tier.R0, "plan_validate": Tier.R0, "bounds_set": Tier.R1, "plan_draft": Tier.R1}
    core = {"fit_key_options", "plan_validate", "plan_draft"}
    registered = {s.name for s in REG.specs()}
    for name, s in names.items():
        assert s.tier == tiers[name] and s.since == "0.5.0" and s.core == (name in core), name
        assert schema_issues(s.input_schema) == () and s.title and len(s.description) <= MAX_DESCRIPTION, name
        assert all(h in registered for hs in s.hints.values() for h in hs), name
        if s.tier == Tier.R1:
            assert "expected_manifest_hash" in s.input_schema["required"], name
    # 합격 기준 칸은 입력 스키마에 없다(§9.7.1)
    stage = names["plan_draft"].input_schema["properties"]["stages"]["items"]
    assert stage["additionalProperties"] is False
    assert not {"gate", "gate_policy", "gate_profile", "objective"} & set(stage["properties"])
    assert "publish" not in names["plan_draft"].input_schema["properties"]
    assert stage["properties"]["cases"]["type"] == "string"          # 깊이 4 안(§9.12)


# ---------------------------------------------------------------- fit_key_options

def test_fit_key_options_rows_and_nondefault(proj):
    _fx, app = proj
    ctx = _ctx(app, Mode.READ_ONLY)
    data = _ok(ctx, "fit_key_options", {"role": "static"})
    rows = {r["key"]: r for r in data["keys"]}
    assert data["role"] == "static" and data["package_id"] is None and data["keys_more"] == 0
    assert set(data["keys"][0]) == {"key", "unit", "lower", "upper", "enabled", "reason", "has_baseline", "role",
                                    "bounds_source", "nondefault"}
    assert rows["die.static_e"]["nondefault"] and rows["die.static_e"]["bounds_source"] == "manual"
    assert not rows["die.sigma_y"]["nondefault"] and rows["die.sigma_y"]["bounds_source"] == "model"
    assert size_of(data) <= SOFT_RESULT_BYTES
    dyn = _ok(ctx, "fit_key_options", {"role": "dynamic", "package_id": "pkg_a"})["keys"]
    enabled = [r["enabled"] for r in dyn]
    assert enabled == sorted(enabled, reverse=True) and enabled[0] and not enabled[-1]   # 탐색 가능 먼저
    assert {r["key"]: r["nondefault"] for r in dyn}["emc.dynamic_e"]
    off = [r for r in dyn if not r["enabled"]]
    assert all(r["reason"] for r in off)


def test_fit_key_options_errors(proj):
    _fx, app = proj
    ctx = _ctx(app, Mode.READ_ONLY)
    err = _err(ctx, "fit_key_options", {"role": "static", "package_id": "pkg_zz"})
    assert err["code"] == "NOT_FOUND" and err["hint"] == ["project_overview"]
    err = _err(ctx, "fit_key_options", {"role": "both"})
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "role"


# ---------------------------------------------------------------- bounds_set

def test_bounds_set_merges_and_flags(proj):
    fx, app = proj
    ctx = _ctx(app, Mode.ASSIST)
    ps = app.project_service
    h0 = ps.manifest_hash()
    out = _ok(ctx, "bounds_set", {"expected_manifest_hash": h0, "bounds": [{"key": "die.sigma_y", "lower": 10.0,
                                                                            "upper": 1000.0}]})
    m = ps.load()
    assert m.manual_bounds() == {"die.static_e": (1.0e5, 1.6e5), "emc.dynamic_e": (2.0e4, 4.0e4),
                                 "emc.static_e": (1.5e4, 2.5e4), "die.sigma_y": (10.0, 1000.0)}   # 병합(나머지 그대로)
    assert out["changed"] == ["die.sigma_y"] and out["manifest_hash"] == ps.manifest_hash() != h0
    assert out["project_root"] == str(fx.root.resolve())
    (row,) = out["bounds"]
    assert (row["key"], row["lower"], row["upper"], row["source"], row["nondefault"]) == ("die.sigma_y", 10.0, 1000.0,
                                                                                        "manual", True)
    assert {"unit", "initial", "log", "limit_lower", "limit_upper"} <= set(row)
    assert out["flags"] == sorted(BOUND_FLAGS + ["NONDEFAULT_BOUNDS:die.sigma_y"])
    # clear 먼저, 그다음 덮어쓰기: die.static_e는 자동 범위로 → 플래그 빠짐
    out = _ok(ctx, "bounds_set", {"expected_manifest_hash": out["manifest_hash"], "clear_bounds": ["die.static_e"],
                                  "bounds": [{"key": "emc.static_e", "lower": 1.6e4, "upper": 2.4e4}]})
    m = ps.load()
    assert "die.static_e" not in m.manual_bounds() and m.manual_bounds()["emc.static_e"] == (1.6e4, 2.4e4)
    assert out["changed"] == ["die.static_e", "emc.static_e"]
    rows = {r["key"]: r for r in out["bounds"]}
    assert rows["die.static_e"]["source"] == "auto" and not rows["die.static_e"]["nondefault"]
    assert "NONDEFAULT_BOUNDS:die.static_e" not in out["flags"]
    # 같은 값 다시: 바뀐 것 없음(그래도 쓰기 성공)
    again = _ok(ctx, "bounds_set", {"expected_manifest_hash": out["manifest_hash"],
                                    "bounds": [{"key": "emc.static_e", "lower": 1.6e4, "upper": 2.4e4}]})
    assert again["changed"] == []


def test_bounds_set_limits(proj):
    _fx, app = proj
    ctx = _ctx(app)
    ps = app.project_service
    out = _ok(ctx, "bounds_set", {"expected_manifest_hash": ps.manifest_hash(),
                                  "limits": [{"key": "die.sigma_y", "upper": 500.0}]})
    assert ps.load().limits() == {"die.sigma_y": (None, 500.0)}
    (row,) = out["bounds"]
    assert row["limit_lower"] is None and row["limit_upper"] == 500.0 and row["upper"] <= 500.0 and row["nondefault"]
    assert "NONDEFAULT_BOUNDS:die.sigma_y" in out["flags"] and ps.load().manual_bounds().keys() == {
        "die.static_e", "emc.dynamic_e", "emc.static_e"}                       # 범위는 건드리지 않음
    out = _ok(ctx, "bounds_set", {"expected_manifest_hash": out["manifest_hash"], "clear_limits": ["die.sigma_y"]})
    assert ps.load().limits() == {} and out["changed"] == ["die.sigma_y"]
    assert "NONDEFAULT_BOUNDS:die.sigma_y" not in out["flags"]
    err = _err(ctx, "bounds_set", {"expected_manifest_hash": out["manifest_hash"], "limits": [{"key": "die.sigma_y"}]})
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "limits.0"


@pytest.mark.parametrize("args,path", [
    ({"bounds": [{"key": "die.nope", "lower": 1.0, "upper": 2.0}]}, "bounds.0.key"),
    ({"bounds": [{"key": "die.sigma_y", "lower": 5.0, "upper": 5.0}]}, "bounds.0"),
    ({"bounds": [{"key": "die.sigma_y", "lower": 1.0, "upper": 9.0}, {"key": "die.sigma_y", "lower": 2.0,
                                                                     "upper": 8.0}]}, "bounds.1.key"),
    ({"bounds": [{"key": "die.sigma_y", "lower": 1.0, "upper": 9.0}], "clear_bounds": ["die.sigma_y"]},
     "clear_bounds.0"),
    ({"limits": [{"key": "die.sigma_y", "upper": 9.0}], "clear_limits": ["die.sigma_y"]}, "clear_limits.0"),
    # 쓰기 전 check_bounds: 하나는 맞아도 하나가 틀리면 아무것도 쓰지 않는다
    ({"bounds": [{"key": "die.sigma_y", "lower": 10.0, "upper": 900.0},
                 {"key": "die.swift_e0", "lower": 0.5, "upper": 5.0}]}, "die.swift_e0"),       # 모델 한계 밖
    ({"bounds": [{"key": "die.static_e", "lower": 1.4e5, "upper": 1.6e5}]}, "die.static_e"),   # 초기값 범위 밖
    ({}, "bounds"),
])
def test_bounds_set_invalid_writes_nothing(proj, args, path):
    fx, app = proj
    ctx = _ctx(app)
    before = _project_json(fx)
    err = _err(ctx, "bounds_set", {"expected_manifest_hash": app.project_service.manifest_hash(), **args})
    assert err["code"] == "INVALID_INPUT" and path in [i["path"] for i in err["issues"]]
    assert err["hint"] and err["hint"][0] == "fit_key_options"
    assert _project_json(fx) == before


def test_bounds_set_hash_and_mode(proj):
    fx, app = proj
    before = _project_json(fx)
    args = {"bounds": [{"key": "die.sigma_y", "lower": 10.0, "upper": 900.0}]}
    err = _err(_ctx(app), "bounds_set", args)
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "expected_manifest_hash"
    err = _err(_ctx(app), "bounds_set", {**args, "expected_manifest_hash": H0})
    assert err["code"] == "CONFLICT" and err["detail"]["reason"] == "hash_mismatch"
    assert err["hint"] == ["project_overview"]
    err = _err(_ctx(app, Mode.READ_ONLY), "bounds_set", {**args, "expected_manifest_hash":
                                                          app.project_service.manifest_hash()})
    assert err["code"] == "POLICY_DENIED"
    assert _project_json(fx) == before


# ---------------------------------------------------------------- plan_validate

def test_plan_validate_matches_submit_compile(proj):
    fx, app = proj
    ctx = _ctx(app, Mode.READ_ONLY)
    data = _ok(ctx, "plan_validate", {"recipe_path": RECIPE_PATH})
    plan, profile, warnings = app.run_service.compile_plan(RECIPE_PATH)
    assert data["valid"] and data["recipe_path"] == RECIPE_PATH and data["mode"] == "recipe"
    assert data["plan_hash"] == plan.plan_hash() and data["profile_id"] == profile.profile_id == "mock_test"
    assert data["recipe_sha256"] == sha256_bytes((fx.root / RECIPE_PATH).read_bytes())
    assert data["estimate"]["jobs"] == P.plan_jobs(plan, profile, True) == 30 * 2 + 24 * 2 + 2
    assert data["estimate"]["basis"] == "no_history" and data["estimate"]["est_wall_s"] is None
    assert [i["severity"] for i in data["issues"]] == ["warning"] * len(warnings) and data["issues_more"] == 0
    assert [(s["stage_id"], s["kind"]) for s in data["stages"]] == [("static_fit", "fit"), ("impact_fit", "fit"),
                                                                    ("validation", "validate")]
    st = data["stages"][0]
    assert st == {"stage_id": "static_fit", "kind": "fit", "test_id": "bending.3point@1",
                  "cases": ["bend_a_front", "bend_a_rear"], "keys": ["die.static_e", "emc.static_e"],
                  "max_evaluations": 30, "wave": 0, "optimizer": "lhs_search@1",
                  "objective_id": "bending_stiffness_v1", "gate_profile": "bending_qualification_v1",
                  "gate_policy": "stop"}
    # 픽스처 레시피: 사용자 탐색 범위 3개 + 예전(대체된) 충격 목적함수
    assert data["flags"] == BOUND_FLAGS + ["NONDEFAULT_OBJECTIVE"] and data["flags_error"] is None
    # 호스트 없음: 정책을 읽을 수 없어 닫힌 쪽
    assert data["policy"] == {"verdict": "denied", "reasons": ["POLICY_INVALID"]}
    assert not (fx.root / "runs").exists() or not any((fx.root / "runs").iterdir())   # 실행·파일 없음


def test_plan_validate_policy_preview_with_host(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    fx = make_project(tmp_path / "a")
    app = hf.host.open_project(fx.root)
    ctx = hf.ctx(app, Mode.READ_ONLY)
    data = _ok(ctx, "plan_validate", {"recipe_path": RECIPE_PATH})
    assert data["policy"] == {"verdict": "allowed", "reasons": []}
    assert hf.ledger() == [] and hf.files_under("agent/approvals") == []     # 미리보기: 장부·승인 요청 없음
    hf.write_policy({"solvers": {"mock@1": {"stage_max_evaluations": 20}}})
    data = _ok(ctx, "plan_validate", {"recipe_path": RECIPE_PATH})
    assert data["policy"]["verdict"] == "needs_approval" and "STAGE_EVALUATIONS" in data["policy"]["reasons"]
    hf.write_policy("{oops")
    assert _ok(ctx, "plan_validate", {"recipe_path": RECIPE_PATH})["policy"] == {"verdict": "denied",
                                                                                 "reasons": ["POLICY_INVALID"]}


def test_plan_validate_model_only_and_case_ids(proj):
    _fx, app = proj
    data = _ok(_ctx(app), "plan_validate", {"recipe_path": RECIPE_PATH, "mode": "model_only",
                                            "case_ids": ["bend_a_front"]})
    assert data["valid"] and data["mode"] == "model_only" and data["estimate"]["jobs"] == 0
    assert {c for s in data["stages"] for c in s["cases"]} == {"bend_a_front"}


def test_plan_validate_compile_failure_is_valid_false(proj):
    fx, app = proj
    text = (fx.root / RECIPE_PATH).read_text(encoding="utf-8").replace("bend_a_rear", "bend_zz")
    (fx.root / "recipes" / "broken.yaml").write_text(text, encoding="utf-8")
    data = _ok(_ctx(app), "plan_validate", {"recipe_path": "recipes/broken.yaml"})
    assert not data["valid"] and data["issues"] and data["plan_hash"] is None and data["stages"] == []
    assert data["estimate"] is None and data["policy"] is None and data["flags"] == []
    assert data["recipe_sha256"] == sha256_bytes(text.encode("utf-8"))
    assert any("bend_zz" in i["message"] for i in data["issues"])


def test_plan_validate_errors(proj):
    _fx, app = proj
    ctx = _ctx(app)
    err = _err(ctx, "plan_validate", {"recipe_path": "recipes/none.yaml"})
    assert err["code"] == "NOT_FOUND" and err["hint"] == ["plan_draft"]
    for bad in ("../x.yaml", "inputs/x.yaml", "recipes/x.txt", "C:/recipes/x.yaml"):
        err = _err(ctx, "plan_validate", {"recipe_path": bad})
        assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "recipe_path", bad
    err = _err(ctx, "plan_validate", {"recipe_path": RECIPE_PATH, "mode": "verify"})
    assert err["code"] == "INVALID_INPUT"


def test_plan_validate_stale_recipe_flag(proj, monkeypatch):
    _fx, app = proj
    monkeypatch.setattr(app.recipe_links, "stale_cases", lambda kind=None: ("bend_a_front", "not_in_plan"))
    flags = _ok(_ctx(app), "plan_validate", {"recipe_path": RECIPE_PATH})["flags"]
    assert "STALE_RECIPE:bend_a_front" in flags and "STALE_RECIPE:not_in_plan" not in flags


def test_plan_validate_flags_error_does_not_fail(proj, monkeypatch):
    _fx, app = proj

    def boom(*_a, **_k):
        raise RuntimeError("계산 실패(시험)")

    monkeypatch.setattr("ap_pkg_matfit.application.nondefault.plan_details", boom)
    data = _ok(_ctx(app), "plan_validate", {"recipe_path": RECIPE_PATH})
    assert data["valid"] and data["flags"] == [] and "RuntimeError" in data["flags_error"]


def test_shrink_keeps_stages_and_counts():
    stages = [{"stage_id": f"s{i}", "cases": [f"case_{i}_{j:04d}" for j in range(300)], "keys": ["a.b"] * 5}
              for i in range(3)]
    data = T._shrink({"valid": True, "issues": [], "flags": [], "stages": stages}, ("issues", "flags", "stages"))
    assert size_of(data) <= SOFT_RESULT_BYTES and len(data["stages"]) == 3
    for st in data["stages"]:
        assert len(st["cases"]) + st["cases_more"] == 300 and len(st["cases"]) >= 1
    assert json.loads(json.dumps(data, ensure_ascii=False)) == data
    assert Path(T.__file__).name == "plan.py"

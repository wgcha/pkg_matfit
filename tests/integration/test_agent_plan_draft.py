"""`plan_draft`(단계 20 A2 §9.3·§9.7.1 P1) — 지역 레지스트리(`build_toolset()` + `PLAN_TOOLS` + `HUMAN_TOOLS`).

- 합격 기준은 사람만: `stages[].gate`·`gate_policy`·`gate_profile`·`objective`·최상위 `publish` → INVALID_INPUT(파일
  없음). 결과 레시피: gate·objective = TestKind 기본, 정책 stop, publish manual, `created_by: agent:<세션>`,
  기본 평가 수·최적화기(adaptive_lhs@3)·fit 케이스.
- 기대 해시 필수·틀림 → CONFLICT. 같은 파일: `recipe_exists`(sha 없음)·`recipe_changed`(sha 틀림) → 맞으면 revision+1.
- GUI `list_recipes`에 보이고, 케이스 삭제 때 `_rewrite_recipes`(레시피 정리기)가 에이전트 레시피도 고친다.
- 사람이 게이트를 바꾼 레시피 → `plan_validate` `NONDEFAULT_GATE`. 감사 끝 줄 `created`.
- Stage 입력 오류(모르는 시험·케이스·최적화기, 같은 Wave 키 겹침, Lock 참조 형식) → INVALID_INPUT, 아무것도 안 씀.
(preauthorized 레시피 `run_submit` → HUMAN_ONLY는 `run_submit` 소유 P4 시험.)"""
from __future__ import annotations

import json

import pytest
import yaml

from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.spec import AgentSession, Mode, ToolContext
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.tools.human import HUMAN_TOOLS
from ap_pkg_matfit.agent.tools.plan import PLAN_TOOLS
from ap_pkg_matfit.domain.hashing import sha256_bytes
from tests.fixtures.make_project import RECIPE_PATH, make_project

SESSION = "ses-20261218T090000-abcdef"
AGENT_REL = "recipes/agent_t1.yaml"
STAGES = [
    {"stage_id": "s1", "test": "bending.3point@1", "material_keys": "die.static_e, emc.static_e",
     "lock_output": "static_properties"},
    {"stage_id": "s2", "test": "impact.compact@1", "material_keys": "emc.dynamic_e", "lock_from": "s1.static_properties"},
]


def _registry():
    reg = build_toolset()
    for spec in (*PLAN_TOOLS, *HUMAN_TOOLS):
        reg.register(spec)
    return reg


REG = _registry()


@pytest.fixture
def proj(tmp_path):
    fx = make_project(tmp_path)
    return fx, fx.app()


def _ctx(app, mode: Mode = Mode.ASSIST) -> ToolContext:
    return ToolContext(app, AgentSession(SESSION, mode, "pytest"))


def _call(ctx, name, args):
    return REG.call(ctx, name, args)


def _ok(ctx, name, args):
    env = _call(ctx, name, args)
    assert env["ok"], env.get("error")
    return env["data"]


def _err(ctx, name, args):
    env = _call(ctx, name, args)
    assert not env["ok"], env.get("data")
    return env["error"]


def _draft(app, stages=STAGES, **extra):
    return {"expected_manifest_hash": app.project_service.manifest_hash(), "recipe_id": "t1", "stages": stages,
            **extra}


def _recipe(fx, rel=AGENT_REL) -> dict:
    return yaml.safe_load((fx.root / rel).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 합격 기준 칸 거부

@pytest.mark.parametrize("field,value", [("gate", {"policy": "continue_with_warning"}),
                                         ("gate_policy", "continue_with_warning"),
                                         ("gate_profile", "bending_qualification_v1"),
                                         ("objective", "bending_stiffness_v1")])
def test_acceptance_fields_are_refused(proj, field, value):
    fx, app = proj
    stages = [{**STAGES[0], field: value}, STAGES[1]]
    err = _err(_ctx(app), "plan_draft", _draft(app, stages))
    assert err["code"] == "INVALID_INPUT" and [i["path"] for i in err["issues"]] == [f"stages.0.{field}"]
    assert err["hint"] == ["fit_key_options", "request_human_action"]
    assert not (fx.root / AGENT_REL).exists()


def test_publish_is_refused(proj):
    fx, app = proj
    err = _err(_ctx(app), "plan_draft", _draft(app, publish={"approval_mode": "auto"}))
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "publish"
    assert not (fx.root / AGENT_REL).exists()


# ---------------------------------------------------------------- 결과 레시피

def test_draft_writes_default_acceptance_and_validates(proj):
    fx, app = proj
    h0 = app.project_service.manifest_hash()
    data = _ok(_ctx(app), "plan_draft", _draft(app))
    assert (data["recipe_path"], data["recipe_id"], data["revision"], data["created"]) == (AGENT_REL, "agent_t1", 1,
                                                                                           True)
    assert data["valid"] and data["package_id"] == "pkg_a" and data["execution_profile"] == "mock_test"
    assert data["manifest_hash"] == h0 == app.project_service.manifest_hash()     # 레시피는 project.json 밖
    assert data["project_root"] == str(fx.root.resolve())
    assert data["recipe_sha256"] == sha256_bytes((fx.root / AGENT_REL).read_bytes())
    assert data["estimate"]["jobs"] == 20 * 2 + 12 * 2 + 2 and "policy" not in data
    # 합격 기준 기본 → 게이트·목적함수 플래그 없음(사용자 탐색 범위 플래그만)
    assert data["flags"] == ["NONDEFAULT_BOUNDS:die.static_e", "NONDEFAULT_BOUNDS:emc.dynamic_e",
                             "NONDEFAULT_BOUNDS:emc.static_e"]
    r = _recipe(fx)
    assert list(r)[:4] == ["schema_version", "id", "revision", "created_by"]
    assert r["id"] == "agent_t1" and r["created_by"] == f"agent:{SESSION}" and r["revision"] == 1
    assert r["publish"]["approval_mode"] == "manual" and "validation" not in r
    s1, s2 = r["stages"]
    assert s1["gate"] == {"policy": "stop", "profile": "bending_qualification_v1"}
    assert s1["objective"] == "bending_stiffness_v1"
    assert s2["gate"] == {"policy": "stop", "profile": "impact_qualification_v1"}
    assert s2["objective"] == "impact_curve_damage_v2"
    assert s1["optimizer"] == {"id": "adaptive_lhs@3", "max_evaluations": 20}            # max(12, 2 × 10)
    assert s2["optimizer"] == {"id": "adaptive_lhs@3", "max_evaluations": 12}            # max(12, 1 × 10)
    assert s1["cases"] == ["bend_a_front", "bend_a_rear"] and s2["cases"] == ["impact_a_30", "impact_a_44"]
    assert s1["outputs"] == {"lock": "static_properties"} and s2["lock_from"] == "s1.static_properties"
    # 검증 결과 = plan_validate
    again = _ok(_ctx(app, Mode.READ_ONLY), "plan_validate", {"recipe_path": AGENT_REL})
    assert again["plan_hash"] == data["plan_hash"] and again["recipe_sha256"] == data["recipe_sha256"]
    assert again["stages"] == data["stages"]
    # 감사 끝 줄: 만든 파일
    recs = [json.loads(x) for x in (fx.root / AUDIT_REL).read_text(encoding="utf-8").splitlines()]
    end = [x for x in recs if x["tool"] == "plan_draft" and x.get("phase") == "end"][-1]
    assert end["created"] == [{"kind": "recipe", "ref": AGENT_REL}]


def test_draft_options_and_base_recipe(proj):
    fx, app = proj
    base = (fx.root / RECIPE_PATH).read_text(encoding="utf-8").replace("seed: 7", "seed: 11")
    (fx.root / "recipes" / "base2.yaml").write_text(base, encoding="utf-8")
    stages = [{"stage_id": "s1", "test": "bending.3point@1", "material_keys": "die.static_e",
               "cases": "bend_a_front", "max_evaluations": 5, "optimizer": "lhs_search@1",
               "lock_output": "static_properties", "lock_confirmation": "manual"},
              {"stage_id": "s2", "test": "impact.compact@1", "material_keys": "emc.dynamic_e",
               "cases": "impact_a_30, impact_a_44", "lock_from": "s1.static_properties"}]
    data = _ok(_ctx(app), "plan_draft", _draft(app, stages, base_recipe="recipes/base2.yaml",
                                               execution_profile="mock_test"))
    assert data["valid"]
    r = _recipe(fx)
    assert r["seed"] == 11 and r["validation"]["profile"] == "drop_rank_v1"
    assert r["publish"]["approval_mode"] == "manual"                                 # base 발행은 가져오지 않음
    s1 = r["stages"][0]
    assert s1["cases"] == ["bend_a_front"] and s1["optimizer"] == {"id": "lhs_search@1", "max_evaluations": 5}
    assert s1["lock_confirmation"] == "manual"
    assert s1["gate"] == {"policy": "stop", "profile": "bending_qualification_v1"}   # base 게이트 아님(기본)
    err = _err(_ctx(app), "plan_draft", {**_draft(app, stages, base_recipe="recipes/none.yaml"),
                                         "recipe_id": "t2"})
    assert err["code"] == "NOT_FOUND" and err["hint"] == ["plan_validate"]


# ---------------------------------------------------------------- 기대 해시·덮어쓰기

def test_expected_hashes_and_overwrite(proj):
    fx, app = proj
    ctx = _ctx(app)
    args = _draft(app)
    no_hash = {k: v for k, v in args.items() if k != "expected_manifest_hash"}
    err = _err(ctx, "plan_draft", no_hash)
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "expected_manifest_hash"
    err = _err(ctx, "plan_draft", {**args, "expected_manifest_hash": "0" * 64})
    assert err["code"] == "CONFLICT" and err["detail"]["reason"] == "hash_mismatch"
    assert err["hint"] == ["project_overview"]
    assert not (fx.root / AGENT_REL).exists()
    first = _ok(ctx, "plan_draft", args)
    sha1 = first["recipe_sha256"]
    err = _err(ctx, "plan_draft", args)
    assert err["code"] == "CONFLICT" and err["hint"] == ["plan_validate"] and not err["retryable"]
    assert err["detail"] == {"reason": "recipe_exists", "path": AGENT_REL, "current_sha256": sha1,
                             "project_root": str(fx.root.resolve())}
    err = _err(ctx, "plan_draft", {**args, "expected_recipe_sha256": "a" * 64})
    assert err["detail"]["reason"] == "recipe_changed" and err["detail"]["current_sha256"] == sha1
    assert err["detail"]["expected_sha256"] == "a" * 64
    err = _err(ctx, "plan_draft", {**args, "expected_recipe_sha256": "XYZ"})
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "expected_recipe_sha256"
    assert sha256_bytes((fx.root / AGENT_REL).read_bytes()) == sha1                 # 거부: 그대로
    sha_v = _ok(ctx, "plan_validate", {"recipe_path": AGENT_REL})["recipe_sha256"]
    assert sha_v == sha1
    stages = [{**STAGES[0], "max_evaluations": 30}, STAGES[1]]
    second = _ok(ctx, "plan_draft", {**_draft(app, stages), "expected_recipe_sha256": sha_v})
    assert (second["revision"], second["created"]) == (2, False) and second["recipe_sha256"] != sha1
    r = _recipe(fx)
    assert r["revision"] == 2 and r["stages"][0]["optimizer"]["max_evaluations"] == 30


def test_mode_tier(proj):
    fx, app = proj
    err = _err(_ctx(app, Mode.READ_ONLY), "plan_draft", _draft(app))
    assert err["code"] == "POLICY_DENIED"
    assert not (fx.root / AGENT_REL).exists()
    assert _ok(_ctx(app, Mode.OPERATE), "plan_draft", _draft(app))["created"]


# ---------------------------------------------------------------- Stage 입력 오류

@pytest.mark.parametrize("stage0,path", [
    ({"test": "bending.9point@1"}, "stages.0.test"),
    ({"cases": "bend_a_front, bend_zz"}, "stages.0.cases"),
    ({"optimizer": "nope@1"}, "stages.0.optimizer"),
    ({"material_keys": " , "}, "stages.0.material_keys"),
    ({"material_keys": "Die-E"}, "stages.0.material_keys"),
    ({"stage_id": "S 1"}, "stages.0.stage_id"),
])
def test_stage_input_errors_write_nothing(proj, stage0, path):
    fx, app = proj
    stages = [{**STAGES[0], **stage0}, STAGES[1]]
    err = _err(_ctx(app), "plan_draft", _draft(app, stages))
    assert err["code"] == "INVALID_INPUT" and path in [i["path"] for i in err["issues"]]
    assert not (fx.root / AGENT_REL).exists()


def test_draft_issues_map_to_stage_rows(proj):
    fx, app = proj
    stages = [{"stage_id": "a", "test": "bending.3point@1", "material_keys": "die.static_e"},
              {"stage_id": "b", "test": "impact.compact@1", "material_keys": "die.static_e", "parallel": True}]
    err = _err(_ctx(app), "plan_draft", _draft(app, stages))
    assert err["code"] == "INVALID_INPUT" and "stages.1" in [i["path"] for i in err["issues"]]
    err = _err(_ctx(app), "plan_draft", _draft(app, [{**STAGES[1], "stage_id": "s1"}, STAGES[1]]))
    assert err["code"] == "INVALID_INPUT"                                            # 같은 Stage ID·앞 Lock 없음
    err = _err(_ctx(app), "plan_draft", {**_draft(app), "recipe_id": "Agent"})
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "recipe_id"
    assert not any(p.name.startswith("agent_") for p in (fx.root / "recipes").iterdir())


# ---------------------------------------------------------------- GUI·케이스 삭제·사람 변경

def test_gui_lists_agent_recipe_and_case_delete_prunes_it(proj):
    _ui = pytest.importorskip("ap_pkg_matfit.ui._files")
    fx, app = proj
    _ok(_ctx(app), "plan_draft", _draft(app))
    assert AGENT_REL in _ui.list_recipes(fx.root)
    app.project_service.delete_case("bend_a_rear")
    assert _recipe(fx)["stages"][0]["cases"] == ["bend_a_front"]
    assert any(rel == AGENT_REL for rel, _st, _e in app.project_service.last_recipe_refs)


def test_human_changed_gate_is_flagged(proj):
    fx, app = proj
    _ok(_ctx(app), "plan_draft", _draft(app))
    p = fx.root / AGENT_REL
    text = p.read_text(encoding="utf-8")
    assert text.count("policy: stop") == 2
    p.write_text(text.replace("policy: stop", "policy: continue_with_warning", 1), encoding="utf-8")
    data = _ok(_ctx(app, Mode.READ_ONLY), "plan_validate", {"recipe_path": AGENT_REL})
    assert data["valid"] and "NONDEFAULT_GATE" in data["flags"] and "NONDEFAULT_OBJECTIVE" not in data["flags"]
    assert data["stages"][0]["gate_policy"] == "continue_with_warning"

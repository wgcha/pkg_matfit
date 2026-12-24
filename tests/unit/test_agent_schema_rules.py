"""세 모델 공통 입력 스키마 부분집합(단계 20 §4): 등록 도구 전부 통과, 금지 형태는 각각 잡는다."""
from __future__ import annotations

import copy

import pytest

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.schema_rules import schema_issues
from ap_pkg_matfit.agent.spec import MAX_DESCRIPTION, NAME_RE, Tier
from ap_pkg_matfit.agent.toolset import build_toolset

A1_TOOLS = {"server_info", "project_overview", "registry_list", "env_check", "run_list", "run_status",
            "run_events_digest", "result_run_digest", "result_stage_digest", "result_case_digest", "result_compare",
            "result_diagnose"}
A3_TOOLS = {"run_wait": Tier.R0, "journal_read": Tier.R0, "journal_note": Tier.R1}   # since 0.2.0
PROGRAM_TOOLS = {"project_recent", "project_open"}                                     # since 0.4.0(§10.4), R0
# A2(§9.3.1, since 0.5.0): 도구 → (등급, core). R0 10·R1 8·R2 7 = 25
A2_TOOLS = {
    "package_get": (Tier.R0, False), "model_preview": (Tier.R0, False), "combo_status": (Tier.R0, True),
    "data_summary": (Tier.R0, False), "data_preview_table": (Tier.R0, False), "fit_key_options": (Tier.R0, True),
    "plan_validate": (Tier.R0, True), "run_continue_preview": (Tier.R0, False), "verify_grid": (Tier.R0, False),
    "request_human_action": (Tier.R0, True),
    "project_create": (Tier.R1, True), "package_patch": (Tier.R1, False), "case_set": (Tier.R1, False),
    "bounds_set": (Tier.R1, False), "plan_draft": (Tier.R1, True), "data_import": (Tier.R1, False),
    "scatter_make_cases": (Tier.R1, False), "result_export": (Tier.R1, False),
    "combo_confirm": (Tier.R2, True), "run_submit": (Tier.R2, True), "run_cancel": (Tier.R2, False),
    "run_resume": (Tier.R2, False), "run_continue": (Tier.R2, False), "run_confirm_lock": (Tier.R2, False),
    "verify_submit": (Tier.R2, False),
}
# 단계 22 K5(§9.1, since 0.6.0): 재료 지식 도구 → (등급, core). R0 3·R1 1 = 4
K5_TOOLS = {"material_knowledge": (Tier.R0, False), "fit_advise": (Tier.R0, False),
            "plausibility_check": (Tier.R0, True), "material_propose": (Tier.R1, True)}
# 단계 25 §10(since 0.7.0): 시험 레시피 라이브러리 도구 → (등급, core)
LIBRARY_TOOLS = {"recipe_library_list": (Tier.R0, False), "recipe_library_load": (Tier.R1, False)}
# 단계 27 T2-2 §9(since 0.9.0): 시험 레시피 값·하중 케이스 도구 → (등급, core)
METHOD_TOOLS = {"method_get": (Tier.R0, False), "method_patch": (Tier.R1, False), "case_add": (Tier.R1, False)}
# 기대 해시(H)가 필수인 A2 도구 — project.json에 의존하는 쓰기 도구(§9.3.1 "해시" 열)
A2_HASH = {"package_patch", "case_set", "bounds_set", "plan_draft", "data_import", "scatter_make_cases",
           "combo_confirm", "run_submit", "run_continue", "verify_submit"}
A2_APPROVAL = {"run_submit", "run_resume", "run_continue", "verify_submit"}     # 비용 도구(A 입력)

OK = {"type": "object", "additionalProperties": False, "required": ["run_id"],
      "properties": {"run_id": {"type": "string", "description": "실행", "maxLength": 80},
                     "n": {"type": "integer", "minimum": 0, "maximum": 5, "default": 1},
                     "kind": {"type": "string", "enum": ["a", "b"], "default": "a"},
                     "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                     "opt": {"type": "object", "properties": {"x": {"type": "number"}}, "required": [],
                             "additionalProperties": False}}}


def test_all_registered_tools_pass_subset_rules():
    reg = build_toolset()
    names = {s.name for s in reg.specs()}
    assert names == A1_TOOLS | set(A3_TOOLS) | PROGRAM_TOOLS | set(A2_TOOLS) | set(K5_TOOLS) | set(LIBRARY_TOOLS) \
        | set(METHOD_TOOLS)
    assert TOOLSET_VERSION == "0.10.0" and len(names) == 51 and len(A2_TOOLS) == 25
    assert sorted(t.name for t, _c in A2_TOOLS.values()) == sorted(["R0"] * 10 + ["R1"] * 8 + ["R2"] * 7)
    for s in reg.specs():
        assert schema_issues(s.input_schema) == (), s.name
        assert NAME_RE.fullmatch(s.name) and len(s.description) <= MAX_DESCRIPTION and s.title
        if s.name in A1_TOOLS:
            assert s.tier == Tier.R0 and s.since == "0.1.0" and s.deprecated_by is None
        elif s.name in PROGRAM_TOOLS:
            assert s.tier == Tier.R0 and s.since == "0.4.0" and s.core and s.deprecated_by is None
        elif s.name in A2_TOOLS:
            assert (s.tier, s.core) == A2_TOOLS[s.name] and s.since == "0.5.0" and s.deprecated_by is None, s.name
            props, req = s.input_schema["properties"], s.input_schema["required"]
            assert ("expected_manifest_hash" in req) == (s.name in A2_HASH), s.name
            assert ("approval_id" in props and "rationale" in props) == (s.name in A2_APPROVAL), s.name
        elif s.name in K5_TOOLS:
            assert (s.tier, s.core) == K5_TOOLS[s.name] and s.since == "0.6.0" and s.deprecated_by is None, s.name
            assert "expected_manifest_hash" not in s.input_schema["properties"], s.name     # 프로젝트를 쓰지 않는다
            assert "approval_id" not in req and len(s.name) <= 50
        elif s.name in LIBRARY_TOOLS:
            assert (s.tier, s.core) == LIBRARY_TOOLS[s.name] and s.since == "0.7.0" and s.deprecated_by is None, s.name
            assert ("expected_manifest_hash" in s.input_schema["required"]) == (s.tier == Tier.R1), s.name
        elif s.name in METHOD_TOOLS:
            assert (s.tier, s.core) == METHOD_TOOLS[s.name] and s.since == "0.9.0" and s.deprecated_by is None, s.name
            assert ("expected_manifest_hash" in s.input_schema["required"]) == (s.tier == Tier.R1), s.name
        else:
            assert s.tier == A3_TOOLS[s.name] and s.since == "0.2.0" and s.deprecated_by is None
        assert all(h in names for hs in s.hints.values() for h in hs), s.name


def test_valid_schema_passes():
    assert schema_issues(OK) == ()
    assert schema_issues({"type": "object", "properties": {}, "required": [], "additionalProperties": False}) == ()


def _with(path, key, value):
    s = copy.deepcopy(OK)
    node = s
    for p in path:
        node = node[p]
    node[key] = value
    return s


@pytest.mark.parametrize("kw", ["$ref", "$defs", "anyOf", "oneOf", "allOf", "not", "patternProperties", "if", "then",
                                "else", "const", "nullable"])
def test_forbidden_keywords_are_caught(kw):
    issues = schema_issues(_with(("properties", "run_id"), kw, [] if kw.endswith("Of") else {}))
    assert any(f"금지 키워드 {kw}" in i for i in issues)
    assert schema_issues(_with((), kw, {}))


def test_type_arrays_non_string_enums_and_missing_additional_properties_are_caught():
    assert any("타입 배열" in i for i in schema_issues(_with(("properties", "run_id"), "type", ["string", "null"])))
    assert any("enum은 문자열만" in i for i in schema_issues(_with(("properties", "kind"), "enum", ["a", 1])))
    assert any("enum은 string" in i for i in schema_issues(
        _with(("properties", "n"), "enum", ["1", "2"])))
    top = copy.deepcopy(OK)
    del top["additionalProperties"]
    assert any("additionalProperties" in i for i in schema_issues(top))
    nested = copy.deepcopy(OK)
    del nested["properties"]["opt"]["additionalProperties"]
    assert any("$.opt" in i and "additionalProperties" in i for i in schema_issues(nested))
    open_map = _with(("properties", "opt"), "additionalProperties", {"type": "string"})
    assert schema_issues(open_map)
    assert schema_issues(_with((), "type", "array"))
    no_required = copy.deepcopy(OK)
    del no_required["required"]
    assert any("required" in i for i in schema_issues(no_required))
    assert any("허용되지 않는 키워드 pattern" in i for i in schema_issues(
        _with(("properties", "run_id"), "pattern", "^r")))


def test_depth_limit():
    leaf = {"type": "string"}
    node = leaf
    for _ in range(4):
        node = {"type": "object", "properties": {"k": node}, "required": [], "additionalProperties": False}
    assert any("깊이" in i for i in schema_issues(node))                # 5단
    shallow = {"type": "object", "properties": {"k": {"type": "object", "properties": {"j": leaf}, "required": [],
                                                      "additionalProperties": False}},
               "required": [], "additionalProperties": False}
    assert schema_issues(shallow) == ()

"""도구 묶음 하위 호환(단계 20 A3 §10): `tests/fixtures/agent_toolset_snapshot.json`과 비교해 금지 변경(도구 삭제·이름
변경, 필수 필드 추가, 필드·enum 값 삭제, 타입 변경 …)은 실패, 추가는 통과. 바뀌면 TOOLSET_VERSION 마이너 올림.

추가를 확인한 뒤 스냅샷 다시 쓰기: `python -m ap_pkg_matfit.agent.compat > tests/fixtures/agent_toolset_snapshot.json`
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.compat import compat_issues, snapshot, version_issues
from ap_pkg_matfit.agent.toolset import build_toolset

SNAPSHOT = Path(__file__).resolve().parents[1] / "fixtures" / "agent_toolset_snapshot.json"


def _current() -> dict:
    return snapshot(build_toolset())


def _old() -> dict:
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_current_toolset_is_compatible_with_snapshot():
    old, new = _old(), _current()
    assert compat_issues(old, new) == [], "금지 변경: 이름 변경·삭제·필수 추가는 <이름>_v2 추가 + deprecated_by"
    assert version_issues(old, new) == []
    assert new["toolset_version"] == TOOLSET_VERSION


def test_snapshot_descriptions_are_not_part_of_compat():
    new = _current()
    assert "description" not in json.dumps(new["tools"]["run_status"]["input_schema"])


def _edit(fn):
    new = copy.deepcopy(_old())
    fn(new)
    return new


@pytest.mark.parametrize("change, expect", [
    (lambda s: s["tools"].pop("run_status"), "도구 삭제"),
    (lambda s: s["tools"].__setitem__("run_state", s["tools"].pop("run_status")), "도구 삭제"),
    (lambda s: s["tools"]["run_list"]["input_schema"]["required"].append("limit"), "필수 필드 추가"),
    (lambda s: s["tools"]["run_wait"]["input_schema"]["properties"].pop("after_seq"), "입력 필드 삭제"),
    (lambda s: s["tools"]["registry_list"]["input_schema"]["properties"]["kind"]["enum"].remove("solver"),
     "enum 값 삭제"),
    (lambda s: s["tools"]["run_list"]["input_schema"]["properties"]["limit"].__setitem__("type", "string"),
     "타입 변경"),
    (lambda s: s["tools"]["run_list"]["input_schema"]["properties"]["limit"].__setitem__("maximum", 20), "좁힘"),
    (lambda s: s["tools"]["run_list"]["input_schema"]["properties"]["limit"].__setitem__("default", 5),
     "default 변경"),
    (lambda s: s["tools"]["run_status"]["input_schema"]["properties"]["run_id"].__setitem__("enum", ["a"]),
     "enum 추가"),
    (lambda s: s["tools"]["run_list"].__setitem__("tier", "R1"), "tier 변경"),
    (lambda s: s["error_codes"].remove("POLICY_DENIED"), "오류 코드 삭제"),
])
def test_forbidden_changes_are_caught(change, expect):
    issues = compat_issues(_old(), _edit(change))
    assert issues and any(expect in i for i in issues), issues


def test_additions_pass_with_minor_bump():
    def add(s):
        s["tools"]["new_tool"] = {"tier": "R0", "since": "0.3.0", "core": False, "deprecated_by": None,
                                  "input_schema": {"type": "object", "properties": {}, "required": [],
                                                   "additionalProperties": False}}
        s["tools"]["run_list"]["input_schema"]["properties"]["status"] = {"type": "string", "enum": ["a"]}
        s["tools"]["registry_list"]["input_schema"]["properties"]["kind"]["enum"].append("rig")
        s["tools"]["run_list"]["input_schema"]["properties"]["limit"]["maximum"] = 100   # 넓힘
        s["error_codes"].append("NEW_CODE")
    old = _old()
    new = _edit(add)
    assert compat_issues(old, new) == []
    assert version_issues(old, new)                      # 같은 버전이면 마이너를 올리라고 한다
    maj, mnr, _ = old["toolset_version"].split(".")
    new["toolset_version"] = f"{maj}.{int(mnr) + 1}.0"   # 스냅샷 다음 마이너
    assert version_issues(old, new) == []
    assert version_issues(old, _edit(lambda s: s.__setitem__("toolset_version", "0.1.9")))   # 내려감
    assert version_issues(old, copy.deepcopy(old)) == []


def test_a1_tools_were_added_compatibly_from_0_1_0():
    """0.1.0(A1 12개) → 0.2.0(run_wait·journal_* 추가) → 0.4.0(project_recent·project_open 추가)은 추가만이다."""
    new = _current()
    old = copy.deepcopy(new)
    old["toolset_version"] = "0.1.0"
    for name in [n for n, t in new["tools"].items() if t["since"] != "0.1.0"]:
        del old["tools"][name]
    assert len(old["tools"]) == 12 and compat_issues(old, new) == [] and version_issues(old, new) == []


def test_program_tools_were_added_compatibly_from_0_3_0():
    """0.3.0 → 0.4.0(§10.4): 프로그램 단위 도구 둘(R0·core) 추가만, 기존 도구 모양은 그대로."""
    new = _current()
    added = sorted(n for n, t in new["tools"].items() if t["since"] == "0.4.0")
    assert added == ["project_open", "project_recent"]
    assert all(new["tools"][n]["tier"] == "R0" and new["tools"][n]["core"] for n in added)
    old = copy.deepcopy(new)
    old["toolset_version"] = "0.3.0"
    for name in [n for n, t in new["tools"].items() if t["since"] in ("0.4.0", "0.5.0", "0.6.0", "0.7.0")]:
        del old["tools"][name]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.3.0"})          # 추가했는데 그대로면 실패


A2_CORE = {"combo_status", "fit_key_options", "plan_validate", "request_human_action", "project_create", "plan_draft",
           "combo_confirm", "run_submit"}


def test_a2_tools_were_added_compatibly_from_0_4_0():
    """0.4.0 → 0.5.0(A2 §9.3): 25개 추가만(기존 17개 항목은 스냅샷 그대로), since 0.5.0, core 8개 → core 22개."""
    new = _current()
    snap = _old()
    added = sorted(n for n, t in new["tools"].items() if t["since"] == "0.5.0")
    assert len(added) == 25 and snap["toolset_version"] == TOOLSET_VERSION
    assert {n for n in added if new["tools"][n]["core"]} == A2_CORE
    new = copy.deepcopy(new)
    new["toolset_version"] = "0.5.0"
    for name in [n for n, t in _current()["tools"].items() if t["since"] in ("0.6.0", "0.7.0", "0.9.0")]:
        del new["tools"][name]
    assert len(new["tools"]) == 42 and sum(1 for t in new["tools"].values() if t["core"]) == 22
    old = copy.deepcopy(new)
    old["toolset_version"] = "0.4.0"
    for name in added:
        del old["tools"][name]
    assert len(old["tools"]) == 17 and all(snap["tools"][n] == t for n, t in old["tools"].items())
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.4.0"})          # 추가했는데 그대로면 실패


K5_TOOLS = {"material_knowledge": ("R0", False), "fit_advise": ("R0", False), "plausibility_check": ("R0", True),
            "material_propose": ("R1", True)}


def test_k5_knowledge_tools_were_added_compatibly_from_0_5_0():
    """0.5.0 → 0.6.0(단계 22 K5 §9.1): 재료 지식 도구 4개 추가(R0 셋·R1 하나, core 2개) + `bounds_set.bounds[].source`
    선택 필드 추가만 → full 46 / core 24. 기존 42개 항목은 `source` 필드 말고 그대로."""
    new = _current()
    added = {n: (t["tier"], t["core"]) for n, t in new["tools"].items() if t["since"] == "0.6.0"}
    assert added == K5_TOOLS
    new = copy.deepcopy(new)
    new["toolset_version"] = "0.6.0"
    for name in [n for n, t in new["tools"].items() if t["since"] in ("0.7.0", "0.9.0")]:
        del new["tools"][name]
    assert len(new["tools"]) == 46 and sum(1 for t in new["tools"].values() if t["core"]) == 24
    old = copy.deepcopy(new)
    old["toolset_version"] = "0.5.0"
    for name in added:
        del old["tools"][name]
    item = old["tools"]["bounds_set"]["input_schema"]["properties"]["bounds"]["items"]["properties"]
    del item["source"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.5.0"})          # 추가했는데 그대로면 실패


def test_recipe_library_tools_were_added_compatibly_from_0_6_0():
    """0.6.0 → 0.7.0(단계 25 §10): 시험 레시피 라이브러리 도구 2개(R0·R1, core 아님) 추가만."""
    new = _current()
    added = {n: (t["tier"], t["core"]) for n, t in new["tools"].items() if t["since"] == "0.7.0"}
    assert added == {"recipe_library_list": ("R0", False), "recipe_library_load": ("R1", False)}
    new = copy.deepcopy(new)
    new["toolset_version"] = "0.7.0"
    old = copy.deepcopy(new)
    old["toolset_version"] = "0.6.0"
    for name in added:
        del old["tools"][name]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.6.0"})          # 추가했는데 그대로면 실패


def test_tape_coupon_field_was_added_compatibly_from_0_7_0():
    """0.7.0 → 0.8.0(단계 27 T2-1 §6): `package_patch.tape` 선택 필드 하나만 더함."""
    new = copy.deepcopy(_current())
    new["toolset_version"] = "0.8.0"
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.8.0"]
    old = copy.deepcopy(new)
    old["toolset_version"] = "0.7.0"
    del old["tools"]["package_patch"]["input_schema"]["properties"]["tape"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.7.0"})          # 추가했는데 그대로면 실패


def test_method_tools_were_added_compatibly_from_0_8_0():
    """0.8.0 → 0.9.0(단계 27 T2-2 §9): 시험 레시피 값·하중 케이스 도구 3개(core 아님) 추가만 → full 51 / core 24."""
    new = _current()
    assert len(new["tools"]) == 51 and sum(1 for t in new["tools"].values() if t["core"]) == 24
    added = {n: (t["tier"], t["core"]) for n, t in new["tools"].items() if t["since"] == "0.9.0"}
    assert added == {"method_get": ("R0", False), "method_patch": ("R1", False), "case_add": ("R1", False)}
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.9.0", "0.8.0"
    for name in added:
        del old["tools"][name]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.8.0"})          # 추가했는데 그대로면 실패


def test_fit_advise_start_values_changed_only_the_answer_in_0_10_0():
    """0.9.0 → 0.10.0(단계 27 T2-2): `fit_advise` 응답에 선택 칸 `start_values`만 더했다. 입력과 도구 목록은 그대로다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.10.0"]
    assert "start_values" in build_toolset().get("fit_advise").description


def test_material_knowledge_estimate_changed_only_the_answer_in_0_11_0():
    """0.10.0 → 0.11.0(단계 22 §3.10): `material_knowledge` 상세 params에 추정 항목만 싣는 선택 칸 `estimate`를 더했다.
    입력·도구 목록은 그대로다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] in ("0.10.0", "0.11.0")]
    assert "estimate" in build_toolset().get("material_knowledge").description


def test_dupont_frames_added_only_optional_fields_in_0_12_0():
    """0.11.0 → 0.12.0(단계 28 B5): `package_patch`에 선택 필드 `frame`(듀폰 프레임의 치수와 재료 이름)만 더했다. 도구 수와
    필수 묶음은 그대로다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.12.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.12.0", "0.11.0"
    del old["tools"]["package_patch"]["input_schema"]["properties"]["frame"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.11.0"})         # 칸을 더했는데 그대로면 실패


def test_compression_added_only_optional_fields_in_0_13_0():
    """0.12.0 → 0.13.0(단계 29 C3b): `package_patch`의 선택 필드 `compression`(압축 시편), `case_add`의 선택 칸 test·
    velocity_mm_s·mass_g, `fit_key_options`의 선택 칸 test와 역할 enum `joint`만 더했다. 도구 수와 필수 묶음은 그대로다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.13.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.13.0", "0.12.0"
    tools = old["tools"]
    del tools["package_patch"]["input_schema"]["properties"]["compression"]
    for name in ("test", "velocity_mm_s", "mass_g"):
        del tools["case_add"]["input_schema"]["properties"][name]
    del tools["fit_key_options"]["input_schema"]["properties"]["test"]
    role = tools["fit_key_options"]["input_schema"]["properties"]["role"]
    role["enum"] = [v for v in role["enum"] if v != "joint"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.12.0"})         # 칸을 더했는데 그대로면 실패


def test_shear_added_only_an_optional_field_in_0_14_0():
    """0.13.0 → 0.14.0(단계 30 B3): `package_patch`의 `frame`에 선택 칸 `panel_shift_b_mm`(고속 전단 시편의 창판 벗어남)만
    더했다. 시험 종류 `tape_shear`는 글로 받는 `kind`의 새 값이라 입력 모양이 바뀌지 않는다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.14.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.14.0", "0.13.0"
    del old["tools"]["package_patch"]["input_schema"]["properties"]["frame"]["properties"]["panel_shift_b_mm"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.13.0"})         # 칸을 더했는데 그대로면 실패


def test_overmold_added_only_a_result_field_in_0_15_0():
    """0.14.0 → 0.15.0(단계 34): `package_get` 결과의 blocks[]에 `overmold`만 더했다. 도구와 입력 칸은 그대로다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.15.0"]
    assert "overmold" in build_toolset().get("package_get").description


def test_sigma_added_only_an_optional_field_in_0_16_0():
    """0.15.0 → 0.16.0: `scatter_make_cases`의 선택 칸 `sigma`(±kσ 대표 케이스)만 더했다. 분위의 기본값은 그대로다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.16.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.16.0", "0.15.0"
    del old["tools"]["scatter_make_cases"]["input_schema"]["properties"]["sigma"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.15.0"})         # 칸을 더했는데 그대로면 실패


def test_bend_goals_added_only_an_optional_field_in_0_17_0():
    """0.16.0 → 0.17.0(단계 38 §9): `plan_draft` 단계의 선택 칸 `goal`(맞출 목표)만 더했다. 다시 고르기와 파손한 층 고르기는 사람
    전용이라 새 도구가 없다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.17.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.17.0", "0.16.0"
    stage = old["tools"]["plan_draft"]["input_schema"]["properties"]["stages"]["items"]
    del stage["properties"]["goal"]
    assert "goal" not in stage["required"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.16.0"})         # 칸을 더했는데 그대로면 실패


def test_brittle_added_only_an_enum_value_in_0_18_0():
    """0.17.0 → 0.18.0(단계 39 §6): `package_patch` 층 재료 모델에 `brittle`(취성)만 더했다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.18.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.18.0", "0.17.0"
    layer = old["tools"]["package_patch"]["input_schema"]["properties"]["layers"]["items"]["properties"]
    layer["material_model"]["enum"].remove("brittle")
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.17.0"})         # 값을 더했는데 그대로면 실패


def test_remove_toe_added_only_an_optional_field_in_0_19_0():
    """0.18.0 → 0.19.0: `data_import`의 선택 칸 `remove_toe`(처음 휜 구간 보정, 안 주면 예전처럼 보정하지 않음)만 더했다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.19.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.19.0", "0.18.0"
    schema = old["tools"]["data_import"]["input_schema"]
    assert schema["properties"].pop("remove_toe")["default"] is False and "remove_toe" not in schema["required"]
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.18.0"})         # 칸을 더했는데 그대로면 실패


def test_ball_layer_added_only_an_enum_value_in_0_20_0():
    """0.19.0 → 0.20.0(계약 ball-layer §6): `package_patch` 층 재료 모델에 `ball_layer`(볼층 등가)만 더했다."""
    new = _current()
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.20.0"]
    old = copy.deepcopy(new)
    new["toolset_version"], old["toolset_version"] = "0.20.0", "0.19.0"
    layer = old["tools"]["package_patch"]["input_schema"]["properties"]["layers"]["items"]["properties"]
    layer["material_model"]["enum"].remove("ball_layer")
    assert compat_issues(old, new) == [] and version_issues(old, new) == []
    assert version_issues(old, {**new, "toolset_version": "0.19.0"})         # 값을 더했는데 그대로면 실패


def test_balls_added_only_a_result_field_in_0_21_0():
    """0.20.0 → 0.21.0(계약 ball-array §7): `package_get` 결과에 `balls`(볼 배열)만 더했다. 도구와 입력 칸은 그대로다."""
    new = _current()
    assert TOOLSET_VERSION == "0.21.0" and _old()["toolset_version"] == "0.21.0"
    assert not [n for n, t in new["tools"].items() if t["since"] == "0.21.0"]
    assert "balls" in build_toolset().get("package_get").description

"""헤드리스 계획 조립(단계 20 A2 §9.5, `application/plan_builder.py`): ui 재내보내기 동등성, 같은 행 → 같은 레시피,
`draft_recipe` 규칙·왕복, 상수 = 템플릿·GUI 설정 키, Qt·run_service를 import하지 않음."""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import plan_draft as PD
from ap_pkg_matfit.application.project_templates import _recipe as template_recipe
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE, STRENGTH
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from ap_pkg_matfit.ui import stage_model as UI
from ap_pkg_matfit.ui.view_models import dump_recipe
from tests.fixtures.make_project import CASES, recipe_text

SRC = Path(PB.__file__).resolve().parents[1]
CREATED_BY = "agent:ses-20261208T090000-abcdef"
VARIANTS = [{}, {"parallel_impact": True}, {"lock_confirmation": "manual"},
            {"validation": False, "optimizer": "adaptive_lhs@1"}]


def _manifest(cases=CASES, default_profile: str = "mock_test"):
    return SimpleNamespace(cases=tuple(cases), default_profile=default_profile)


def _drafts() -> list[PB.StageDraft]:
    return [PB.StageDraft("static_fit", "bending.3point@1", (), ("die.static_e", "emc.static_e"),
                          lock_output="static_properties"),
            PB.StageDraft("impact_fit", "impact.compact@1", ("impact_a_30",), ("emc.dynamic_e",),
                          max_evaluations=7, optimizer="lhs_search@1", lock_from="static_fit.static_properties")]


def _draft(**kw):
    args = dict(recipe_id="r1", base=None, execution_profile=None, package_id="pkg_a", adaptive=True,
                created_by=CREATED_BY)
    args.update(kw)
    drafts = args.pop("drafts", None) or _drafts()
    manifest = args.pop("manifest", None) or _manifest()
    return PB.draft_recipe(manifest, drafts, **args)


# ---------------------------------------------------------------- 재내보내기·동등성

def test_ui_stage_model_reexports_the_same_objects():
    assert set(UI.__all__) >= {"StageRow", "StageModel", "DEFAULT_OPTIMIZER", "ADAPTIVE_OPTIMIZER", "GATE_POLICIES",
                               "LOCK_MODES", "SUPERSEDED_OBJECTIVES", "_keys_text", "DEFAULT_EVALUATIONS",
                               "EVALS_PER_VARIABLE", "suggested_evaluations"}
    for name in UI.__all__:
        assert getattr(UI, name) is getattr(PB, name), name
    assert UI.StageModel is PB.StageModel and UI.StageRow is PB.StageRow


@pytest.mark.parametrize("kw", VARIANTS)
def test_same_rows_give_same_recipe_through_ui_and_plan_builder(kw):
    d = yaml.safe_load(recipe_text(**kw))
    ui_model = UI.StageModel.from_recipe(d)
    pb_model = PB.StageModel(d, [PB.StageRow.from_dict(s) for s in d["stages"]])
    assert ui_model.to_recipe() == pb_model.to_recipe() == d
    assert ui_model.waves() == pb_model.waves()
    assert ui_model.issues() == pb_model.issues() == []


def test_gui_new_row_rule_matches_draft_rule():
    """GUI [Stage 추가](`StagePage._new_row`)는 `stage_defaults(test, keys)`·`cases_for(test)`·`suggested_evaluations`로 행을 만든다
    — 같은 시험이면 `draft_recipe` 행과 같은 dict. 변수를 나중에 고르면 목표가 따라간다(`StageRow.set_keys`)."""
    stage_page = pytest.importorskip("ap_pkg_matfit.ui.pages.stage_page")
    page = SimpleNamespace(model=PB.StageModel(), _speed_removed=(), adaptive_check=SimpleNamespace(isChecked=lambda: True))
    cases, keys = ("bend_a_front", "bend_a_rear"), ("die.static_e",)
    for test in ("bending.3point@1", "impact.compact@1", "impact.chit@1"):
        row = stage_page.StagePage._new_row(page, test, ())
        assert (row.objective, row.gate_profile) == PB.stage_defaults(test)
    at_once = stage_page.StagePage._new_row(page, "bending.3point@1", cases, keys)
    later = stage_page.StagePage._new_row(page, "bending.3point@1", cases)
    later.set_keys(keys)
    later.max_evaluations = PB.suggested_evaluations(1)
    recipe, issues = _draft(drafts=[PB.StageDraft(at_once.stage_id, "bending.3point@1", (), keys)])
    assert issues == []
    assert recipe["stages"] == [at_once.to_dict()] == [later.to_dict()]


def test_draft_recipe_round_trips_through_stage_model():
    recipe, issues = _draft()
    assert issues == []
    m = PB.StageModel.from_recipe(recipe)
    assert m.to_recipe() == recipe
    assert [r.stage_id for r in m.rows] == ["static_fit", "impact_fit"]
    assert UI.StageModel.from_recipe(recipe).to_recipe() == recipe
    again, _ = PB.draft_recipe(_manifest(), [PB.StageDraft(r.stage_id, r.test, r.cases, r.material_keys,
                                                           r.max_evaluations, r.optimizer, r.parallel,
                                                           r.lock_output, r.lock_from, r.lock_confirmation)
                                             for r in m.rows],
                               recipe_id="r1", base=None, execution_profile=None, package_id="pkg_a", adaptive=True,
                               created_by=CREATED_BY)
    assert again == recipe


# ---------------------------------------------------------------- draft_recipe 규칙

def test_draft_uses_test_kind_defaults_stop_manual_publish_and_created_by():
    recipe, issues = _draft()
    assert issues == []
    assert list(recipe)[:4] == ["schema_version", "id", "revision", "created_by"]
    assert recipe["id"] == "agent_r1" and recipe["revision"] == 1 and recipe["created_by"] == CREATED_BY
    assert recipe["seed"] == PB.DEFAULT_SEED and recipe["execution_profile"] == "mock_test"
    assert recipe["project_inputs"] == {"package": "pkg_a", "material_model": PB.DEFAULT_MATERIAL_MODEL,
                                        "mesh": PB.DEFAULT_MESH}
    assert recipe["publish"] == PB.default_publish()
    assert "validation" not in recipe
    for st in recipe["stages"]:
        objective, gate = PB.stage_defaults(st["test"], st["material_keys"])
        assert st["objective"] == objective
        assert st["gate"] == {"policy": "stop", "profile": gate}
    s0, s1 = recipe["stages"]
    assert s0["objective"] == SLOPE.objective                               # 굽힘에서 탄성계수만 찾으면 '기울기만'
    kind = TEST_KINDS.get(s1["test"])
    assert (s1["objective"], s1["gate"]["profile"]) == (kind.objective, kind.gate_profile)
    assert s0["cases"] == ["bend_a_front", "bend_a_rear"]                   # fit 케이스 전부(시험 순서)
    assert s0["optimizer"] == {"id": PB.ADAPTIVE_OPTIMIZER, "max_evaluations": 20}   # 2키 × 10
    assert s0["outputs"] == {"lock": "static_properties"}
    assert s1["cases"] == ["impact_a_30"] and s1["optimizer"] == {"id": "lhs_search@1", "max_evaluations": 7}
    assert s1["lock_from"] == "static_fit.static_properties"
    off, _ = _draft(adaptive=False, drafts=[PB.StageDraft("s", "bending.3point@1", (), ("die.static_e",))])
    assert off["stages"][0]["optimizer"]["id"] == PB.DEFAULT_OPTIMIZER
    assert off["stages"][0]["optimizer"]["max_evaluations"] == PB.DEFAULT_EVALUATIONS


def test_draft_takes_only_seed_validation_model_mesh_from_base():
    base = yaml.safe_load(recipe_text())
    base["seed"] = 11
    base["project_inputs"]["mesh"] = "other_mesh"
    base["publish"] = {"approval_mode": "preauthorized", "preauthorization_policy": "p1"}
    base["execution_profile"] = "local_dyna"
    recipe, issues = _draft(base=base)
    assert issues == []
    assert recipe["seed"] == 11 and recipe["validation"] == base["validation"]
    assert recipe["project_inputs"] == {"package": "pkg_a", "material_model": "plastic_erosion@1", "mesh": "other_mesh"}
    assert recipe["publish"] == PB.default_publish()                         # base의 발행 방식은 가져오지 않는다
    assert [s["id"] for s in recipe["stages"]] == ["static_fit", "impact_fit"]
    assert recipe["stages"][1]["objective"] == "impact_curve_damage_v2"      # base의 예전 목적함수 아님
    assert recipe["execution_profile"] == "local_dyna"                        # 입력 > base > 프로젝트 기본
    assert _draft(base=base, execution_profile="mock_test")[0]["execution_profile"] == "mock_test"
    assert _draft(manifest=_manifest(default_profile="x_prof"))[0]["execution_profile"] == "x_prof"
    _, issues = _draft(manifest=_manifest(default_profile=""))
    assert issues and issues[0][0] == PB.RECIPE_ISSUE_ROW


def test_draft_issues_unknown_test_empty_cases_and_stage_model_issues():
    drafts = [PB.StageDraft("a", "nosuch.test@1", ("bend_a_front",), ("die.static_e",)),
              PB.StageDraft("a", "bending.4point@1", (), (), parallel=True),
              PB.StageDraft("c", "bending.3point@1", ("bend_a_front",), ("die.static_e",), parallel=True)]
    _, issues = _draft(drafts=drafts)
    rows = {}
    for row, msg in issues:
        rows.setdefault(row, []).append(msg)
    assert any("시험 종류 기본" in m for m in rows[0])
    assert any("fit 케이스가 없습니다" in m for m in rows[1])
    assert any("중복" in m for m in rows[1]) and any("피팅 변수" in m for m in rows[1])
    assert any("피팅 변수가 겹칩니다" in m for m in rows[2])
    assert [r for r, _ in issues] == sorted(r for r, _ in issues)


def test_fit_cases_skips_validation_and_scatter_representatives():
    base = CASES[0]
    from dataclasses import replace
    rep = replace(base, case_id="bend_a_front_p05")
    copy_like = replace(base, case_id="bend_a_front_p10")
    m = _manifest(cases=(*CASES, rep, copy_like))
    assert PB.fit_cases(m, "impact.compact@1") == ("impact_a_30", "impact_a_44")     # drop_*는 validation 역할
    assert PB.fit_cases(m, "bending.3point@1") == ("bend_a_front", "bend_a_rear")
    src = {"bend_a_front_p05": "bend_a_front"}.get                                    # 산포 출처가 맞는 것만 대표
    assert PB.fit_cases(m, "bending.3point@1", src) == ("bend_a_front", "bend_a_rear", "bend_a_front_p10")


def test_a_fast_tape_draft_without_a_lock_takes_the_fastest_speed():
    from dataclasses import replace
    cases = tuple(replace(CASES[0], case_id=f"frame_{v}", test_id="tape.impact@1", load=(("velocity", 1000.0 * v),)) for v in (1, 2, 3))
    recipe, issues = _draft(manifest=_manifest(cases), drafts=[
        PB.StageDraft("slow", "tape.impact@1", ("frame_1",), ("tape.coh_t0",), lock_output="static_properties"),
        PB.StageDraft("one", "tape.impact@1", (), ("tape.coh_t0",)),
        PB.StageDraft("fast", "tape.impact@1", (), ("tape.coh_t1",), lock_from="slow.static_properties")])
    assert issues == [] and [s["cases"] for s in recipe["stages"]] == [["frame_1"], ["frame_3"], ["frame_2", "frame_3"]]


def test_a_tape_draft_with_rates_starts_from_the_slowest_speed():
    """케이스를 비운 바탕 단계에는 데이터가 있는 가장 느린 속도, 그 확정값을 받는 단계에는 나머지 속도."""
    from dataclasses import replace
    cases = tuple(replace(CASES[0], case_id=f"frame_{v}", test_id="tape.impact@1", load=(("velocity", 1000.0 * v),),
                          dataset_id=f"ds_{v}" if v > 1 else None) for v in (1, 2, 3, 4))
    recipe, issues = _draft(manifest=_manifest(cases), drafts=[
        PB.StageDraft("slow", "tape.impact@1", (), ("tape.coh_t0",), lock_output="out"),
        PB.StageDraft("fast", "tape.impact@1", (), ("tape.coh_t1",), lock_from="slow.out")])
    assert issues == [] and [s["cases"] for s in recipe["stages"]] == [["frame_2"], ["frame_3", "frame_4"]]


def test_recipe_yaml_matches_gui_dump_and_passes_recipe_schema():
    recipe, _ = _draft()
    text = PB.recipe_yaml(recipe)
    assert text == dump_recipe(recipe)
    spec = load_recipe_text(text, "yaml")                    # 스키마(선택 created_by 포함)·판독기 통과
    assert spec.id == "agent_r1" and spec.publish.approval_mode == "manual"
    bad = dict(recipe, created_by="x" * 81)
    with pytest.raises(MatfitError):
        load_recipe_text(PB.recipe_yaml(bad), "yaml")
    assert PB.agent_recipe_path("r1") == "recipes/agent_r1.yaml" and PB.agent_recipe_id("r1") == "agent_r1"


# ---------------------------------------------------------------- 상수 = 템플릿·GUI

def test_constants_match_template_recipe_and_env_page_setting_key():
    tmpl = yaml.safe_load(template_recipe("t", "", "mock_test"))
    assert tmpl["seed"] == PB.DEFAULT_SEED
    assert tmpl["project_inputs"]["material_model"] == PB.DEFAULT_MATERIAL_MODEL
    assert tmpl["project_inputs"]["mesh"] == PB.DEFAULT_MESH
    assert tmpl["publish"] == PB.default_publish()
    assert PB.StageRow().gate_policy == PB.DEFAULT_GATE_POLICY == "stop"
    env_src = (SRC / "ui" / "pages" / "env_page.py").read_text(encoding="utf-8")
    consts = {t.id: n.value.value for n in ast.parse(env_src).body if isinstance(n, ast.Assign)
              for t in n.targets if isinstance(t, ast.Name) and isinstance(n.value, ast.Constant)}
    assert consts["ADAPTIVE_KEY"] == PB.ADAPTIVE_SETTING_KEY


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    names += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    return names


def test_plan_builder_has_no_qt_ui_or_run_service_import():
    names = _imports(Path(PB.__file__))
    assert not [n for n in names if "PySide" in n or "Qt" in n or n.startswith("ap_pkg_matfit.ui")]
    assert not [n for n in names if n.endswith("run_service")]
    assert "recipe_compiler" in names


def test_new_plan_head_is_what_templates_and_agent_drafts_write():
    """4번 탭의 새 계획 머리말 = 템플릿 레시피의 머리말(에이전트 초안은 여기에 만든 이만 더한다)."""
    tmpl = yaml.safe_load(template_recipe("plan", "  []\n", "mock_test"))
    assert PB.plan_head("plan", "pkg_a", "mock_test") == {**tmpl, "stages": []}
    assert list(PB.plan_head("plan", "pkg_a", "mock_test")) == list(tmpl)
    agent, _issues = _draft()
    head = PB.plan_head("agent_r1", "pkg_a", "mock_test", created_by=CREATED_BY)
    assert list(agent) == list(head) and {**agent, "stages": []} == head


@pytest.mark.parametrize("path,want", [("recipes/plan.yaml", "plan"), ("recipes/My Plan-2.yaml", "my_plan-2"),
                                       ("recipes\\tape.yml", "tape"), ("recipes/굽힘.yaml", "plan"),
                                       ("recipes/_x.yaml", "x"), ("recipes/" + "a" * 80 + ".yaml", "a" * 64)])
def test_plan_id_is_the_file_stem_in_id_letters(path, want):
    assert PB.plan_id(path) == want


def test_new_plan_path_never_names_an_existing_file():
    assert PB.new_plan_path([]) == "recipes/plan.yaml"
    assert PB.new_plan_path(["recipes/Plan.yaml", "recipes/plan_2.yaml"]) == "recipes/plan_3.yaml"
    assert PB.new_plan_path(["recipes/a.yaml"], "recipes\\b.yaml") == "recipes/b.yaml"
    assert PB.new_plan_path(["recipes/a.yaml"], "recipes/A.yaml") == "recipes/plan.yaml"
    assert PB.new_plan_path([], "other/a.yaml") == "recipes/plan.yaml"


# ---------------------------------------------------------------- 맞출 목표(3점·4점굽힘)

BEND, E, E2, SY = "bending.3point@1", "die.static_e", "emc.static_e", "emc.sigma_y"


def _pair(goal):
    return goal.objective, goal.gate


def test_default_goal_of_a_new_stage():
    assert PB.stage_defaults(BEND) == PB.stage_defaults(BEND, (E, SY)) == _pair(FULL)
    assert PB.stage_defaults(BEND, (E, E2)) == PB.stage_defaults("bending.4point@1", (E,)) == _pair(SLOPE)
    for test in ("impact.compact@1", "impact.chit@1"):                      # 다른 시험은 변수와 무관하게 그대로
        k = TEST_KINDS.get(test)
        assert PB.stage_defaults(test, (E,)) == PB.stage_defaults(test) == (k.objective, k.gate_profile)
        assert PB.goals_of(test) == ()
    assert PB.goals_of("no.such@1") == ()


def _row(keys, goal):
    return PB.StageRow(stage_id="s", test=BEND, material_keys=keys, objective=goal.objective, gate_profile=goal.gate)


def test_goal_follows_the_keys_until_a_person_chooses():
    r = _row((), FULL)                                      # 새 행: 아직 변수가 없다
    r.set_keys([E])
    assert r.goal is SLOPE and r.material_keys == (E,)
    r.set_keys((E, SY))
    assert r.goal is FULL
    r.set_keys((E,))
    r.set_goal("slope_strength")                            # 사람이 고른 목표는 변수를 바꿔도 남는다
    r.set_keys((E, SY))
    assert r.goal is STRENGTH
    old = _row((E,), FULL)                                  # 저장된 계획(예전 기본): 변수를 더해도 그대로
    old.set_keys((E, E2))
    assert old.goal is FULL


def test_goal_when_the_test_changes_and_edited_pairs():
    r = _row((E,), SLOPE)
    r.set_test("impact.compact@1")
    k = TEST_KINDS.get("impact.compact@1")
    assert (r.objective, r.gate_profile, r.goal) == (k.objective, k.gate_profile, None)
    r.set_test(BEND)
    assert r.goal is SLOPE
    edited = PB.StageRow(test=BEND, material_keys=(E,), objective="my_v1", gate_profile=SLOPE.gate)
    edited.set_keys((E, SY))
    assert edited.goal is None and edited.objective == "my_v1"
    with pytest.raises(MatfitError):
        edited.set_goal("nope")


def test_plan_draft_uses_the_goal_of_the_keys():
    """4번 탭 [+ 단계 추가]: 행을 만든 쪽이 변수를 보지 않고 기본값을 채웠어도 변수에 맞는 목표가 된다. 앞 단계가 찾는 값을 뺀 뒤에도
    따라간다."""
    work = PD._Work(None, lambda test, cases, role: PB.StageRow(test=test, cases=cases, material_keys=(E, SY)), None, [])
    assert work.add(BEND, ("a",), keep=False) and work.rows[0].goal is FULL
    work = PD._Work(None, lambda test, cases, role: PB.StageRow(test=test, cases=cases, material_keys=(E,)), None, [])
    assert work.add(BEND, ("a",), keep=False) and work.rows[0].goal is SLOPE
    work = PD._Work(None, lambda test, cases, role: PB.StageRow(test=test, cases=cases, material_keys=(E, SY)), None,
                    [PB.StageRow(stage_id="s1", material_keys=(SY,))])
    assert work.add(BEND, ("a",), keep=False) and (work.rows[1].material_keys, work.rows[1].goal) == ((E,), SLOPE)

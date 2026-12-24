"""테이프 고속 전단 시험 레시피(계약 stage30-tape-shear §3·§7): 확정과 다시 확정 사유, 저장 폴더, 노멀과 전단을 함께 넣은 계획의 컴파일.
치수·재료 값은 일반 예시값이다."""
from __future__ import annotations

import shutil
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.speed_scope import card_note, speed_scope
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.application.tape_shear_recipes import TAPE_SHEAR_LINK
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import frame_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR
from tests.fixtures.tape_impact import ImpactProject, tape_impact_registered, write_impact_recipe
from tests.fixtures.tape_shear import (
    BASELINE, METHOD, NORMAL_FRAME, NORMAL_KEYS, NORMAL_METHOD, NORMAL_RATES, SHEAR_A, SHEAR_B, SHEAR_CASES, SHEAR_KEYS, SHEAR_RATES,
    make_shear_project, measured, stage, tape_shear_registered,
)

OK = ("확정", "")
FOLDERS = ("tape_impact_recipes", "tape_shear_recipes", "tape_recipes", "test_recipes")


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered(), tape_shear_registered():
        yield


@pytest.fixture(scope="module")
def template(registered, tmp_path_factory):  # noqa: ANN001, ANN201
    base = tmp_path_factory.mktemp("shear_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, _app = make_shear_project(base)
    return fx.root


@pytest.fixture()
def env(template, tmp_path):  # noqa: ANN001, ANN201
    root = shutil.copytree(template, tmp_path / "shear", ignore=shutil.ignore_patterns(".runtime"))
    app = ImpactProject(root).app()
    return SimpleNamespace(root=root, app=app, ps=app.project_service, links=app.recipe_links,
                           svc=app.recipe_links.service(TAPE_SHEAR_LINK.kind))


def tree(env, folder: str) -> dict[str, bytes]:  # noqa: ANN001
    base = env.root / folder
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def states(env, link=TAPE_SHEAR_LINK) -> dict[str, tuple[str, str]]:  # noqa: ANN001
    return {s.package_id: (s.state, s.reason) for s in env.links.combo_table(link.kind)}


def compiled(env, *stages: str):  # noqa: ANN001, ANN201
    plan, _profile, warnings = env.app.run_service.compile_plan(write_impact_recipe(env.root, stages, package=NORMAL_FRAME))
    return plan, [w.message for w in warnings]


def rates_of(plan) -> dict[str, float]:  # noqa: ANN001
    """재료 값에 남은 속도 값."""
    return {k: v for k, v in plan.baseline.as_dict().items() if k.partition(".")[2] in TAPE_SHEAR.rate_params}


# ---------------------------------------------------------------- 확정

def test_confirming_writes_only_the_shear_folder(env):
    before = {f: tree(env, f) for f in FOLDERS}
    assert set(before["tape_shear_recipes"]) >= {"index.json", f"{METHOD}/method.json", f"{METHOD}--{SHEAR_A}/confirmed.json"}
    assert not [k for k in before["tape_impact_recipes"] if "shear" in k] and not before["tape_recipes"] and not before["test_recipes"]
    m = env.svc.method(METHOD)
    env.svc.save_method(replace(m, spec=replace(m.spec, tip=replace(m.spec.tip, cap_radius_mm=50.0))))
    assert [r.error for r in env.links.confirm_combos(TAPE_SHEAR_LINK.kind, METHOD, (SHEAR_A, SHEAR_B))] == [None, None]
    after = {f: tree(env, f) for f in FOLDERS}
    assert after.pop("tape_shear_recipes") != before.pop("tape_shear_recipes") and after == before
    assert env.svc.confirmed(f"{METHOD}--{SHEAR_A}").spec.tip.cap_radius_mm == 50.0
    normal = env.links.service(TAPE_IMPACT_LINK.kind)                                 # 반대 방향도 같다
    shear = tree(env, "tape_shear_recipes")
    m = normal.method(NORMAL_METHOD)
    normal.save_method(replace(m, spec=replace(m.spec, jig_plate=replace(m.spec.jig_plate, thickness_mm=6.0))))
    assert normal.confirm_combo(NORMAL_METHOD, NORMAL_FRAME).spec.jig_plate.thickness_mm == 6.0
    assert tree(env, "tape_shear_recipes") == shear and states(env) == {SHEAR_A: OK, SHEAR_B: OK}


def test_a_changed_specimen_or_jig_needs_a_new_confirmation(env):
    assert states(env) == {SHEAR_A: OK, SHEAR_B: OK} and env.links.stale() == {}
    frame = env.ps.load().package(SHEAR_B).frame
    env.ps.update_package(frame_package(SHEAR_B, replace(frame, panel_shift_b_mm=4.0)))            # 창판을 붙인 자리만 바꾼다
    why = f"시편 {SHEAR_B}의 치수나 재료 이름이 확정 때와 다릅니다"
    assert states(env) == {SHEAR_A: OK, SHEAR_B: ("재확정 필요", why)} and env.links.stale() == {"shear_3": why}
    with pytest.raises(MatfitError) as e:
        compiled(env, stage(TAPE_SHEAR, "card", ["shear_3"], SHEAR_KEYS))
    assert [(i.path, i.message) for i in e.value.issues] == [
        ("cases.shear_3.test_recipe", f"케이스 shear_3: {why} — 테이프 고속 전단 탭에서 [시험 레시피 확정]을 다시 하세요")]
    compiled(env, stage(TAPE_SHEAR, "card", ["shear_2"], SHEAR_KEYS))                              # 다른 시편은 그대로 쓴다
    m = env.svc.method(METHOD)
    env.svc.save_method(replace(m, spec=replace(m.spec, specimen_offset_b_mm=6.0)))
    changed = f"시험 레시피 {METHOD}의 받침·지그 판·팁·메쉬 값이 확정 때와 다릅니다"
    assert env.links.stale() == {"shear_2": changed, "shear_3": why}
    assert states(env, TAPE_IMPACT_LINK) == {NORMAL_FRAME: OK}
    assert [r.error for r in env.links.confirm_combos(TAPE_SHEAR_LINK.kind, METHOD, (SHEAR_A, SHEAR_B))] == [None, None]
    assert env.links.stale() == {} and env.svc.confirmed(f"{METHOD}--{SHEAR_B}").package.frame.panel_shift_b_mm == 4.0


def test_a_new_case_starts_from_the_shear_defaults(env):
    case = env.links.case_for_condition(TAPE_SHEAR_LINK.kind, METHOD, "shear_n", f"spec_{SHEAR_A}")
    assert (case.test_id, case.load, case.jig_profile_id) == (TAPE_SHEAR.test_id, TAPE_SHEAR.load_defaults, "jig.dupont.shear@1")
    env.ps.add_case(case, join_stages=False)
    env.links.autolink_new_case("shear_n")
    m = env.ps.load()
    assert TAPE_SHEAR_LINK.linked(m.case("shear_n")) == TAPE_SHEAR_LINK.linked(m.case("shear_2"))
    env.ps.update_case(replace(m.case("shear_n"), load=(("end_time", 6.0e-3), ("mass", 1.0e-6), ("velocity", 2000.0))))
    recipe = write_impact_recipe(env.root, [stage(TAPE_SHEAR, "card", ["shear_2"], SHEAR_KEYS)])
    plan, _p, warnings = env.app.run_service.compile_plan(recipe, mode="model_only", case_ids=("shear_n",))
    told = {w.path: w.message for w in warnings}
    assert "10.5 mm 아래의 지그에 닿을 수 있습니다" in told["cases.shear_n.load.end_time"] and "cases.shear_n.load.mass" in told
    assert [r.recipe_id for r in plan.tape_shear_recipes] == [f"{METHOD}--{SHEAR_A}"] and plan.tape_impact_recipes == ()


# ---------------------------------------------------------------- 한 계획의 두 시험

def test_two_one_speed_tests_leave_no_rate_value(env):
    plan, warnings = compiled(env, stage(TAPE_IMPACT, "normal", ["imp_3"], NORMAL_KEYS), stage(TAPE_SHEAR, "shear", ["shear_2"], SHEAR_KEYS))
    assert rates_of(plan) == {} and sum("한 속도 카드라서" in w for w in warnings) == 1
    assert plan.baseline.as_dict() == {k: v for k, v in BASELINE.items() if k.partition(".")[2] not in TAPE_SHEAR.rate_params}
    assert {r.recipe_id for r in plan.tape_impact_recipes} == {f"{NORMAL_METHOD}--{NORMAL_FRAME}"}
    assert {r.recipe_id for r in plan.tape_shear_recipes} == {f"{METHOD}--{SHEAR_A}"}
    assert card_note(plan) == "SINGLE SPEED 3 m/s (T0 G1C), SINGLE SPEED 2 m/s (S0 G2C) - NO RATE TERMS"
    assert speed_scope(plan).startswith("이 카드의 수직 강도와 파괴 에너지 값은 시험 속도 3 m/s, 전단 강도와 파괴 에너지 II 값은 시험 속도 "
                                        "2 m/s 곡선만으로")


def test_only_the_rated_side_keeps_its_rate_values(env):
    """속도 항까지인 쪽의 속도 값과, 그쪽의 느린 단계에서 어림한 기준 속도만 남는다."""
    slow = measured(SHEAR_A, 2000.0).rate
    plan, _w = compiled(env, stage(TAPE_IMPACT, "normal", ["imp_3"], NORMAL_KEYS),
                        stage(TAPE_SHEAR, "low", ["shear_2"], SHEAR_KEYS, lock="static"),
                        stage(TAPE_SHEAR, "high", ["shear_3"], SHEAR_RATES, lock_from="low.static"))
    left = rates_of(plan)
    assert left == {**{k: BASELINE[k] for k in SHEAR_RATES}, **dict.fromkeys(("tape.coh_edot_s", "tape.coh_edot_g2"), left["tape.coh_edot_s"])}
    assert left["tape.coh_edot_s"] == pytest.approx(slow, rel=0.15)
    assert card_note(plan) == "SINGLE SPEED 3 m/s (T0 G1C) - NO RATE TERMS" and speed_scope(plan, TAPE_SHEAR.test_id) == ""
    plan, _w = compiled(env, stage(TAPE_IMPACT, "low", ["imp_2"], NORMAL_KEYS, lock="static"),
                        stage(TAPE_IMPACT, "high", ["imp_3"], NORMAL_RATES, lock_from="low.static"),
                        stage(TAPE_SHEAR, "shear", ["shear_2"], SHEAR_KEYS))
    assert set(rates_of(plan)) == {*NORMAL_RATES, "tape.coh_edot_t", "tape.coh_edot_g1"}
    assert card_note(plan) == "SINGLE SPEED 2 m/s (S0 G2C) - NO RATE TERMS" and speed_scope(plan, TAPE_IMPACT.test_id) == ""


def test_the_base_rate_does_not_follow_the_table(env):
    """기준 속도는 곡선에서 어림한다: 재료 표의 전단 값이 틀려도 같고, 가장 느린 케이스만 쓴다."""
    cases = [env.ps.load().case(c) for c in SHEAR_CASES]
    want = TAPE_SHEAR_LINK.base_rates(env.links.env(), cases)
    assert want and want == TAPE_SHEAR_LINK.base_rates(env.links.env(), cases[:1])
    env.ps.save(replace(env.ps.load(), baseline=ParameterSet.of({**BASELINE, "tape.coh_s0": 60.0, "tape.coh_g2c": 0.01})))
    assert TAPE_SHEAR_LINK.base_rates(env.links.env(), cases) == want
    assert TAPE_SHEAR_LINK.base_rates(env.links.env(), [replace(c, dataset_id=None) for c in cases]) == {}


def test_values_this_test_cannot_see_are_refused(env):
    with pytest.raises(MatfitError) as e:
        compiled(env, stage(TAPE_SHEAR, "card", ["shear_2"], ("tape.coh_s0", "tape.coh_t0")))
    assert [i.message for i in e.value.issues] == [f"tape.coh_t0: {TAPE_SHEAR.unseen_reason}"]
    env.ps.save(replace(env.ps.load(), baseline=ParameterSet.of(
        {k: v for k, v in BASELINE.items() if "edot" not in k and k not in (*SHEAR_RATES, *NORMAL_RATES)})))
    env.ps.update_case(replace(env.ps.load().case("shear_2"), dataset_id=None))                   # 기준 속도를 어림할 데이터가 없다
    with pytest.raises(MatfitError) as e:
        compiled(env, stage(TAPE_SHEAR, "low", ["shear_2"], SHEAR_KEYS, lock="static"),
                 stage(TAPE_SHEAR, "high", ["shear_3"], SHEAR_RATES, lock_from="low.static"))
    missing = [i.message for i in e.value.issues if "기준 변형률 속도" in i.message]
    assert missing and all(any(f"{k}를 찾으려면 기준 변형률 속도 {ref}" in m for m in missing)
                           for k, ref in zip(SHEAR_RATES, ("tape.coh_edot_s", "tape.coh_edot_g2")))

"""실행 전 '맞출 목표' 제안: 판정표와, 계획 검사(컴파일 경고)·해석 조건(파손 끄기·짧은 종료 시간). 값은 모두 지어낸 값."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application import recipe_compiler as RC
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from ap_pkg_matfit.domain import goal_advice as A
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE, STRENGTH
from ap_pkg_matfit.domain.materials import EROSION_FIELDS, ParameterSet, RawMaterialCard, with_raw_cards, without_failure
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, THREE_POINT
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from tests.fixtures.broken_bend import MODEL_BREAK_MM, broken_project, register_broken, set_baseline, write_recipe
from tests.fixtures.lsdyna_cases import BASE, small_case
from tests.fixtures.make_project import RECIPE_PATH

X = np.linspace(0.0, 1.0, 201)
E = ("emc.static_e",)
PARAMS = {**BASE, "die.sigma_y": 900.0, "emc.dynamic_e": 2.6e4, "emc.tens_strain": 0.03}


def fd(y: np.ndarray, synthetic: bool = False) -> CurveSeries:
    return CurveSeries(X, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", None, synthetic=synthetic)


BROKEN = np.where(X <= 0.6, 50 * X, 0.0)
SOFT = np.where(X <= 0.3, 50 * X, np.where(X <= 0.6, 15 + 20 * (X - 0.3), 0.0))


def codes(goal, curves, keys=E, names=frozenset({"static_e"})) -> list[tuple[str, str | None]]:
    return [(a.code, a.recommend) for a in A.advise_before(THREE_POINT, goal, keys, names, curves)]


@pytest.mark.parametrize("goal,curve,want", [
    (FULL, fd(BROKEN), [(A.FAILURE_NOT_SEARCHED, "slope")]),
    (FULL, fd(BROKEN, synthetic=True), []),                    # 예시의 가상 데이터는 재료 표의 파손값으로 만들어 시점이 맞는다
    (FULL, fd(50 * X), [(A.NO_FAILURE_IN_DATA, "slope")]),
    (FULL, fd(np.where(X <= 0.6, 50 * X, 21.0)), [(A.NO_FAILURE_IN_DATA, "slope")]),      # 30 % 강하: '파손까지'로는 파손이 아니다
    (FULL, fd(SOFT), [(A.FAILURE_NOT_SEARCHED, "slope"), (A.CURVE_BENDS, None)]),
    (SLOPE, fd(BROKEN), []), (STRENGTH, fd(BROKEN), []), (SLOPE, fd(50 * X), []),
    (SLOPE, fd(SOFT), [(A.CURVE_BENDS, None)]), (None, fd(BROKEN), []), (None, fd(SOFT), [(A.CURVE_BENDS, None)])])
def test_table(goal, curve, want) -> None:
    assert codes(goal, {"c1": curve}) == want


@pytest.mark.parametrize("noise", [0.005, 0.01, 0.03])
def test_noise_is_not_taken_for_a_failure(noise: float) -> None:
    """급락이 없는 데이터: 하중이 작은 앞부분에서 잡음으로 절반이 떨어져도 '파손으로 떨어진다'고 하지 않는다."""
    for seed in range(20):
        e = np.random.default_rng(seed).normal(0.0, noise * 50, X.size)
        assert codes(FULL, {"c1": fd(50 * X + e)}) == [(A.NO_FAILURE_IN_DATA, "slope")], seed
        assert codes(FULL, {"c1": fd(BROKEN + 0.6 * e)}) == [(A.FAILURE_NOT_SEARCHED, "slope")], seed


def test_yield_values_or_a_searched_yield_explain_the_bend() -> None:
    assert codes(SLOPE, {"c1": fd(SOFT)}, names=frozenset({"static_e", "sigma_y"})) == []
    assert codes(SLOPE, {"c1": fd(SOFT)}, names=frozenset({"swift_k"})) == []
    assert codes(SLOPE, {"c1": fd(SOFT)}, keys=(*E, "die.sigma_y")) == []
    assert codes(SLOPE, {"c1": fd(SOFT)}, names=None) == []                # 원본 카드가 있어 값을 모른다


def test_searching_the_failure_value_needs_no_advice() -> None:
    assert codes(FULL, {"c1": fd(BROKEN)}, keys=(*E, "emc.tens_strain")) == []


def test_cases_are_named_and_other_ways_are_given() -> None:
    first, second = A.advise_before(THREE_POINT, FULL, E, {"sigma_y"}, {"a": fd(BROKEN), "b": fd(50 * X)})
    assert "케이스 a의" in first.message and len(first.others) == 2 and "인장 파단변형률" in first.others[1]
    assert "케이스 b " in second.message and second.others


def test_other_tests_have_no_goal_advice() -> None:
    kind = TEST_KINDS.get("tape.shear@1") or TEST_KINDS.get("impact.compact@1")
    assert A.advise_before(kind, None, E, set(), {"c": fd(BROKEN)}) == ()


def test_used_names_follow_the_material_mode() -> None:
    keys = ("a.sigma_y", "a.static_e", "b.tens_strain", "b.sigma_y", "c.tens_strain", "other.sigma_y")
    assert A.used_material_names("abc", {"a": "elastic", "b": "plastic"}, keys) == {"static_e", "sigma_y", "tens_strain"}
    assert A.used_material_names("a", {"a": "elastic"}, keys) == {"static_e"}
    assert A.used_material_names("b", {"b": "plastic"}, keys) == {"sigma_y"}


# ---------------------------------------------------------------- 계획 검사와 해석 조건

def _compiled(fx) -> tuple:
    rs = fx.app().run_service
    plan = rs.compile_plan(RECIPE_PATH)[0]
    return plan, [w for w in rs.last_warnings if w.path.startswith("stages[0]")]


def test_compile_warns_about_the_goal_once(tmp_path: Path) -> None:
    fx = broken_project(tmp_path)
    plan, warns = _compiled(fx)
    assert [(w.path, "파손값을 찾지 않습니다" in w.message) for w in warns] == [("stages[0].objective", True)]
    assert plan.stages[0].no_failure is False                      # '파손까지'는 예전 그대로
    write_recipe(fx, "slope")
    assert _compiled(fx)[1] == []


def test_existing_failure_warnings_mention_the_goal_and_are_not_doubled(tmp_path: Path) -> None:
    fx = broken_project(tmp_path)
    set_baseline(fx.app(), drop=("emc.tens_strain",))
    _, warns = _compiled(fx)
    assert [w.path for w in warns] == ["stages[0].material_keys"] and A.SLOPE_HINT in warns[0].message
    set_baseline(fx.app(), emc_tens_strain=0.03)
    register_broken(fx.app(), "bend_a_front", residual=None)
    _, warns = _compiled(fx)
    assert [w.path for w in warns] == ["stages[0].cases"] and A.SLOPE_HINT in warns[0].message
    write_recipe(fx, "slope")                                      # 이 목표는 파손이 없어도 된다
    assert _compiled(fx)[1] == []


@pytest.mark.parametrize("goal", ["slope", "slope_strength"])
def test_slope_stage_solves_without_failure_and_only_as_far_as_needed(tmp_path: Path, goal: str) -> None:
    fx = broken_project(tmp_path, goal, stages=2)
    plan, _ = _compiled(fx)
    bend, impact = plan.stages[:2]
    assert (bend.no_failure, impact.no_failure) == (True, False)
    case, at = bend.cases[0], 0.6 * MODEL_BREAK_MM
    assert dict(case.load)["end_time"] == pytest.approx(at * RC.FAILURE_MARGIN / 100.0, rel=0.02)      # 속도 100 mm/s
    own = fx.app().project_service.load().case(case.case_id)
    assert dict(own.load)["end_time"] == 0.015 and impact.cases[0] == fx.app().project_service.load().case("impact_a_30")


def test_manual_end_time_is_kept_and_never_lengthened(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, "slope")
    ps = fx.app().project_service
    m = ps.load()

    def with_case(**kw) -> tuple:
        ps.save(dataclasses.replace(m, cases=tuple(
            dataclasses.replace(c, **kw) if c.case_id == "bend_a_front" else c for c in m.cases)))
        return dict(_compiled(fx)[0].stages[0].cases[0].load)["end_time"]
    assert with_case(end_time_manual=True) == 0.015
    assert with_case(load=(("end_time", 0.002), ("velocity", 100.0))) == 0.002


def test_plan_hash_of_other_goals_does_not_mention_the_new_field(tmp_path: Path) -> None:
    from ap_pkg_matfit.domain.hashing import to_jsonable
    full = to_jsonable(_compiled(broken_project(tmp_path / "a"))[0])
    slope = to_jsonable(_compiled(broken_project(tmp_path / "b", "slope"))[0])
    assert "no_failure" not in full["stages"][0] and slope["stages"][0]["no_failure"] is True       # type: ignore[index]


def test_replay_optimizer_cannot_be_written_in_a_plan_file(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, optimizer=RC.REPLAY_REF)
    with pytest.raises(MatfitError) as e:
        fx.app().run_service.compile_plan(RECIPE_PATH)
    assert any("다시 고를 때만" in i.message for i in e.value.issues)


# ---------------------------------------------------------------- 파손 끄기

def test_without_failure_only_drops_the_erosion_inputs(tmp_path: Path) -> None:
    model = broken_project(tmp_path).app().registry.get("material", "plastic_erosion@1")
    values = ParameterSet.of({"emc.rho": 2e-9, "emc.nu": 0.3, "emc.static_e": 2e4, "emc.sigma_y": 90.0,
                              "emc.tens_strain": 0.03, "emc.tens_stress": 70.0})
    state = model.resolve(values, (), "static")
    off = without_failure(state)
    before, after = dict(state.materials[0].fields), dict(off.materials[0].fields)
    assert set(before) & set(EROSION_FIELDS) and before.keys() - after.keys() == set(before) & set(EROSION_FIELDS)
    assert after == {k: v for k, v in before.items() if k in after} and off.parameters == state.parameters
    assert without_failure(off) is off
    raw = RawMaterialCard("die", "c", "0" * 64, "*MAT_024", "*MAT_ADD_EROSION\n", (), ())
    assert without_failure(with_raw_cards(state, (raw,))).raw_cards == (raw,)


def test_solver_deck_has_no_failure_card(tmp_path: Path) -> None:
    case = small_case(params=PARAMS)
    files = LocalProjectFiles(tmp_path)

    def deck(state, name: str) -> str:
        sc = dataclasses.replace(case, material=state)
        out = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(sc, sc.setup.output_request, WorkspaceRef(name))
        return "".join((tmp_path / i.path).read_text(encoding="utf-8") for i in out.includes)
    assert "*MAT_ADD_EROSION" in deck(case.material, "a")
    off = deck(without_failure(case.material), "b")
    assert "*MAT_ADD_EROSION" not in off and "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE" in off


KINEMATIC_BREAKING = """*KEYWORD
*MAT_PLASTIC_KINEMATIC
       301   2.33e-9  125000.0      0.28    5000.0       0.0       0.0
       0.0       0.0       0.0
*MAT_ADD_EROSION
       301       0.0       0.0       0.0       0.0       0.0       1.0       1.0
       0.0     500.0       0.0       0.0       0.0       0.0       0.0       0.0
*END
"""


def test_raw_card_with_failure_is_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """원본 카드는 글자 그대로 쓰므로 파손을 끌 수 없다: 알리기만 한다."""
    monkeypatch.setenv(LIBRARY_ENV, str(tmp_path / "lib"))
    fx = broken_project(tmp_path, "slope")
    (tmp_path / "die.k").write_text(KINEMATIC_BREAKING, encoding="utf-8")
    app = fx.app()
    (card,) = app.material_cards.commit(tmp_path / "die.k")
    app.project_service.apply_material_card("die", card.card_id)
    assert card.kind == "raw"
    _, warns = _compiled(fx)
    assert [w.path for w in warns] == ["stages[0].objective"]
    assert "*MAT_ADD_EROSION" in warns[0].message and "재료 die의" in warns[0].message
    write_recipe(fx, "full")
    assert not any("*MAT_ADD_EROSION" in w.message for w in _compiled(fx)[1])

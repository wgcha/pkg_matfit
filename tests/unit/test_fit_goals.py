"""맞출 목표(기울기만·기울기와 강도·파손까지): 짝 찾기, 기본 목표, 프로필, 예전 해시 불변. 값은 모두 지어낸 값."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.fit_goals import (
    BEND_GOALS, FULL, SLOPE, STRENGTH, default_goal, goal_by_key, goal_of, judges_before_failure,
)
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.objectives import Evaluation, GatePolicy, MetricSpec, ObjectiveSpec
from ap_pkg_matfit.domain.test_kinds import FOUR_POINT, TEST_KINDS, THREE_POINT
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog

STATIC = "bending_stiffness_v1"
# 새 필드(비교 구간·기울기 구간·강도)를 넣기 전에 잰 해시. 이 값이 바뀌면 저장된 계획의 해시도 바뀐다.
HASH_BEFORE = "9caa68cb0de076e668322cc17594404653f17117ba59b174903543493cb57448"


@pytest.fixture
def catalog(tmp_path: Path) -> FileProfileCatalog:
    return FileProfileCatalog(tmp_path)


def test_goal_is_the_pair_of_objective_and_gate() -> None:
    for g in BEND_GOALS:
        assert goal_of(BEND_GOALS, g.objective, g.gate) is g
        assert goal_by_key(BEND_GOALS, g.key) is g
    assert goal_of(BEND_GOALS, SLOPE.objective, FULL.gate) is None          # 직접 고친 계획
    assert goal_of(BEND_GOALS, "my_own_v1", SLOPE.gate) is None
    assert goal_of((), FULL.objective, FULL.gate) is None
    assert goal_by_key(BEND_GOALS, "nope") is None


def test_only_bending_tests_have_goals_and_their_defaults_stay() -> None:
    assert THREE_POINT.goals == FOUR_POINT.goals == BEND_GOALS
    for k in TEST_KINDS.all():
        if k.goals:
            assert k.family == "bending" and goal_of(k.goals, k.objective, k.gate_profile) is FULL
    assert [k.test_id for k in TEST_KINDS.all() if k.goals] == ["bending.3point@1", "bending.4point@1"]


@pytest.mark.parametrize("keys,want", [
    (("emc.static_e",), SLOPE), (("emc.static_e", "die.static_e"), SLOPE),
    ((), FULL), (("emc.static_e", "emc.sigma_y"), FULL), (("emc.dynamic_e",), FULL), (("emc.tens_strain",), FULL)])
def test_default_goal_follows_the_searched_values(keys: tuple[str, ...], want: object) -> None:
    assert default_goal(BEND_GOALS, keys, STATIC) is want


def test_default_goal_without_goals_is_none() -> None:
    assert default_goal((), ("emc.static_e",), "tape_static_v1") is None


def test_judges_before_failure() -> None:
    assert [judges_before_failure(g) for g in (SLOPE, STRENGTH, FULL, None)] == [True, True, False, False]


def test_builtin_profiles(catalog: FileProfileCatalog) -> None:
    slope, strength = catalog.objective(SLOPE.objective), catalog.objective(STRENGTH.objective)
    assert [(m.name, m.weight, m.required_pct, m.challenge_pct) for m in slope.metrics] == [("stiffness", 1.0, 10.0, 5.0)]
    assert (slope.r2_weight, slope.stiffness_range, slope.failure_rule.drop_fraction) == (0.2, (0.1, 0.5), 0.2)
    assert slope.compare_range == strength.compare_range == "before_failure"
    assert not slope.strength and strength.strength
    assert dataclasses.replace(strength, objective_id=slope.objective_id, strength=False) == slope      # 강도 말고는 같은 값
    gate = catalog.gate(SLOPE.gate, "stop")
    assert (gate.required_metrics, gate.max_rel_error_pct, gate.min_r2) == (("stiffness",), 10.0, None)
    for g in BEND_GOALS:
        assert isinstance(catalog.builtin_gate(g.gate, "stop"), GatePolicy) and catalog.builtin_objective(g.objective)


def _spec(**kw: object) -> ObjectiveSpec:
    return ObjectiveSpec("t", "force_displacement", (MetricSpec("stiffness"),), **kw)  # type: ignore[arg-type]


def test_new_fields_stay_out_of_old_hashes(catalog: FileProfileCatalog) -> None:
    raw = to_jsonable(catalog.objective(STATIC))
    assert not {"stiffness_range", "strength", "compare_range"} & set(raw)      # type: ignore[arg-type]
    assert content_hash(catalog.objective(STATIC)) == HASH_BEFORE
    ev = Evaluation("c", (), None, None, "not_evaluated", None)
    assert "compare_until" not in to_jsonable(ev)                               # type: ignore[operator]
    assert "compare_until" in to_jsonable(dataclasses.replace(ev, compare_until=0.4))      # type: ignore[operator]


@pytest.mark.parametrize("kw", [
    {"stiffness_range": (0.1, 0.5)},                                                            # 파손 전 비교가 아니다
    {"compare_range": "before_failure", "stiffness_range": (0.5, 0.1)},
    {"compare_range": "before_failure", "stiffness_range": (0.1, 1.2)},
    {"compare_range": "before_failure", "failure_required": True},
    {"compare_range": "before_failure", "failure_weight": 0.5},
    {"strength": True},
    {"compare_range": "to_the_end"}])
def test_bad_settings_are_refused(kw: dict) -> None:
    with pytest.raises(MatfitError):
        _spec(**kw)


def test_before_failure_is_for_displacement_curves_without_failure_metrics() -> None:
    with pytest.raises(MatfitError):
        ObjectiveSpec("t", "force_time", (MetricSpec("peak_force"),), compare_range="before_failure")
    with pytest.raises(MatfitError):
        ObjectiveSpec("t", "force_displacement", (MetricSpec("failure_displacement"),), compare_range="before_failure")

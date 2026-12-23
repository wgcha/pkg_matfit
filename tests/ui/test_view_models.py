"""Qt 없이 검증 가능한 화면 입력 초안·표시 변환."""
from __future__ import annotations

from pathlib import Path

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.ui.view_models import (RecipeDraft, best_candidate_errors, build_stage_recipe, load_recipe_dict,
                                          run_time_text, stage_ids, status_label, to_project_relative)
from tests.fixtures.make_project import recipe_text


def test_build_stage_recipe_keeps_one_stage():
    data = load_recipe_dict(recipe_text())
    assert stage_ids(data) == ["static_fit", "impact_fit"]
    d = RecipeDraft("recipes/x.yaml", "impact_fit", ("impact_a_30",), ("emc.dynamic_e",), 9)
    out = build_stage_recipe(data, d)
    assert [s["id"] for s in out["stages"]] == ["impact_fit"] and "validation" not in out
    assert out["stages"][0]["cases"] == ["impact_a_30"] and out["stages"][0]["optimizer"]["max_evaluations"] == 9
    assert d.target_path == "recipes/_fit_impact_fit.yaml" and out["id"] == "fit_impact_fit"
    assert data["stages"][1]["optimizer"]["max_evaluations"] == 24      # 원본 불변
    with pytest.raises(MatfitError) as e:
        build_stage_recipe(data, RecipeDraft("r", "nope"))
    assert e.value.code == ErrorCode.NOT_FOUND


def test_best_candidate_errors_picks_lowest_mean():
    rows = [
        {"stage_id": "s", "candidate_id": "c0001", "case_id": "a", "metric": "stiffness", "rel_error_pct": "5"},
        {"stage_id": "s", "candidate_id": "c0002", "case_id": "a", "metric": "stiffness", "rel_error_pct": "-1"},
        {"stage_id": "s", "candidate_id": "c0002", "case_id": "a", "metric": "max_load", "rel_error_pct": ""},
    ]
    assert best_candidate_errors(rows) == [("s", "a:stiffness", -1.0)]


def test_misc_helpers(tmp_path):
    assert status_label("cancelled") == "취소됨"
    assert to_project_relative(tmp_path, str(tmp_path / "recipes" / "a.yaml")) == "recipes/a.yaml"
    assert to_project_relative(tmp_path, "recipes/a.yaml") == "recipes/a.yaml"
    with pytest.raises(MatfitError):
        to_project_relative(tmp_path, str(Path(tmp_path).parent / "other.yaml"))
    assert run_time_text("", "run-20261208T090000Z-ab12cd") == run_time_text("2026-12-08T09:00:00Z", "x")

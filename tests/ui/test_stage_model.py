"""ui/stage_model.py (Qt 비의존): 레시피 dict 왕복, 병렬·Wave, 첫 행 병렬 거부, 최적화기 일괄 변경, 즉시 검사."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
import yaml

from ap_pkg_matfit.ui import stage_model
from ap_pkg_matfit.ui.stage_model import ADAPTIVE_OPTIMIZER, StageModel, StageRow
from tests.fixtures.make_project import recipe_text


def _recipe(**kw) -> dict:
    return yaml.safe_load(recipe_text(**kw))


@pytest.mark.parametrize("kw", [{}, {"parallel_impact": True}, {"lock_confirmation": "manual"},
                                {"validation": False, "optimizer": "adaptive_lhs@1"}])
def test_recipe_dict_round_trip_is_identical(kw):
    d = _recipe(**kw)
    m = StageModel.from_recipe(d)
    assert m.to_recipe() == d
    assert list(m.to_recipe()) == list(d)                       # 최상위 키 순서도 유지
    assert [list(s) for s in m.to_recipe()["stages"]] == [list(s) for s in d["stages"]]


def test_round_trip_keeps_unknown_and_explicit_default_keys():
    d = _recipe()
    d["stages"][0]["parallel"] = False
    d["stages"][0]["optimizer"]["batch_size"] = 3
    assert StageModel.from_recipe(d).to_recipe() == d


def test_set_parallel_changes_waves_and_first_row_is_rejected():
    m = StageModel.from_recipe(_recipe())
    assert m.waves() == (0, 1)
    m.add(StageRow(stage_id="third", material_keys=("x.y",)))
    m.set_parallel(2, True)
    assert m.waves() == (0, 1, 1)
    m.set_parallel(1, True)
    assert m.waves() == (0, 0, 0)
    with pytest.raises(ValueError):
        m.set_parallel(0, True)
    assert m.rows[0].parallel is False
    out = m.to_recipe()["stages"]
    assert [s.get("parallel", False) for s in out] == [False, True, True]


def test_move_and_remove_keep_first_row_serial():
    m = StageModel.from_recipe(_recipe(parallel_impact=True))
    assert m.waves() == (0, 0)
    j = m.move(1, -1)
    assert j == 0 and m.rows[0].stage_id == "impact_fit" and m.rows[0].parallel is False
    m.remove(0)
    assert [r.stage_id for r in m.rows] == ["static_fit"] and m.waves() == (0,)
    assert m.move(0, -1) == 0                                    # 범위 밖 이동은 무시


def test_set_optimizer_applies_to_all_stages():
    m = StageModel.from_recipe(_recipe())
    m.set_optimizer(ADAPTIVE_OPTIMIZER)
    assert {s["optimizer"]["id"] for s in m.to_recipe()["stages"]} == {ADAPTIVE_OPTIMIZER}
    assert [s["optimizer"]["max_evaluations"] for s in m.to_recipe()["stages"]] == [30, 24]


def test_issues_flag_duplicates_overlap_same_wave_lock_and_manual_without_lock():
    m = StageModel.from_recipe(_recipe())
    assert m.issues() == []
    m.rows[1].parallel = True                     # 같은 Wave에서 static_fit Lock 참조
    msgs = " ".join(t for _, t in m.issues())
    assert "Lock을 참조" in msgs
    m.rows[1].lock_from = ""
    m.rows[1].material_keys = ("emc.static_e",)   # 굽힘 키와 겹침
    assert any("겹칩니다" in t for _, t in m.issues())
    m.rows[1].material_keys = ("emc.dynamic_e",)
    assert m.issues() == []
    m.rows[1].stage_id = "static_fit"
    m.rows[1].lock_confirmation = "manual"
    msgs = [t for _, t in m.issues()]
    assert any("중복" in t for t in msgs) and any("manual" in t for t in msgs)
    m.rows[0].stage_id = ""
    assert any(i == 0 and "비어" in t for i, t in m.issues())


def test_lock_order_issue_matches_compiler_rule():
    """Lock 참조는 앞 Stage의 `<ID>.<Lock 출력>`이어야 한다(컴파일러 '선행 단계의 outputs.lock이 아니다'와 같은 규칙)."""
    m = StageModel.from_recipe(_recipe())
    ref = m.rows[1].lock_from
    assert ref and m.lock_order_issues() == {}
    m.move(1, -1)                                  # 받는 Stage가 앞으로 → 뒤 Stage 참조
    assert list(m.lock_order_issues()) == [0] and "뒤(행 2)" in m.lock_order_issues()[0]
    assert (0, m.lock_order_issues()[0]) in m.issues()
    m.move(0, 1)
    assert m.lock_order_issues() == {}
    m.rows[1].lock_from = "nowhere.lock"           # 없는 Stage
    assert "앞 Stage의 Lock 출력이 아닙니다" in m.lock_order_issues()[1]
    m.rows[1].lock_from = f"{m.rows[1].stage_id}.x"
    m.rows[1].lock_output = "x"                     # 자기 자신
    assert "자신" in m.lock_order_issues()[1]
    m.rows[1].lock_from = "project:locks/a.json#sha256=0"
    assert m.lock_order_issues() == {}             # project: 파일 참조는 컴파일러가 파일로 검사

def test_new_row_ids_are_unique():
    m = StageModel()
    a, b = m.add(), m.add()
    assert m.rows[a].stage_id != m.rows[b].stage_id


def test_stage_model_has_no_qt_import():
    tree = ast.parse(Path(stage_model.__file__).read_text(encoding="utf-8"))
    names = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    names += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert not [n for n in names if "PySide" in n or "Qt" in n]


def test_upgrade_objectives_replaces_old_impact_default():
    """이슈 88: 예전 기본 충격 목적함수(v1)는 불러올 때 시작점 정렬판(v2)으로 올린다. 다른 목적함수는 그대로."""
    d = _recipe()
    m = StageModel.from_recipe(d)
    before = {r.stage_id: r.objective for r in m.rows}
    changed = m.upgrade_objectives()
    assert changed == [sid for sid, o in before.items() if o == "impact_curve_damage_v1"] and changed
    for r in m.rows:
        assert r.objective == stage_model.SUPERSEDED_OBJECTIVES.get(before[r.stage_id], before[r.stage_id])
    assert m.upgrade_objectives() == []
    assert {s["objective"] for s in m.to_recipe()["stages"]} <= {"bending_stiffness_v1", "impact_curve_damage_v2"}

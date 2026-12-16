"""단계 7 P0 공용 DTO: 기본값 호환·패키지 검사·재료 모드·지그 덮어쓰기·종료 시간·상태."""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.events import TERMINAL, MessageCode, RunStatus
from ap_pkg_matfit.application.ports import StageSpec
from ap_pkg_matfit.application.project_service import PROJECT_SCHEMA, ProjectManifest
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    MAX_LAYERS, Layer, PackageSpec, material_modes, validate_package,
)
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.optimization import SearchSpace
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec, Specimen
from ap_pkg_matfit.domain.tests import (
    IMPACTOR_PRESETS, JIG_OVERRIDABLE, JigProfile, apply_jig_overrides, auto_end_time_s,
)


def _pkg(n: int, modes: tuple[str, ...] | None = None, materials: tuple[str, ...] | None = None) -> PackageSpec:
    layers = tuple(
        Layer(f"l{i}", 0.1, (materials[i] if materials else f"m{i}"), True,
              (modes[i] if modes else "auto"))  # type: ignore[arg-type]
        for i in range(n))
    return PackageSpec("pkg_a", 14.0, 2.0, layers)


def _case(**kw: object) -> CaseSpec:
    base = dict(case_id="c1", specimen_id="s1", test_id="bending.3point@1", jig_profile_id="jig.3pt.std@1",
                orientation="front", dataset_id=None, role="fit", load=(("velocity", 100.0),))
    base.update(kw)
    return CaseSpec(**base)  # type: ignore[arg-type]


def _strip(obj: object, keys: set[str]) -> object:
    if isinstance(obj, dict):
        return {k: _strip(v, keys) for k, v in obj.items() if k not in keys}
    if isinstance(obj, list):
        return [_strip(v, keys) for v in obj]
    return obj


def test_old_project_json_decodes_with_defaults() -> None:
    m = ProjectManifest(
        schema_version=PROJECT_SCHEMA, project_id="p", name="p", unit_system=U.REQUIRED_UNIT_SYSTEM,
        packages=(_pkg(2),), specimens=(Specimen("s1", "pkg_a"),),
        cases=(_case(jig_overrides=(("support_span_mm", 8.0),), impactor=ImpactorSpec("steel")),),
        baseline=ParameterSet((("m0.e", 1.0),)), search_bounds=(), default_profile="local_dyna")
    data = _strip(to_jsonable(m), {"material_model", "jig_overrides", "impactor"})
    old = decode(ProjectManifest, data)
    assert old.packages[0].layers[0].material_model == "auto"
    assert old.cases[0].jig_overrides == ()
    assert old.cases[0].impactor is None
    # 새 필드 왕복
    assert decode(ProjectManifest, to_jsonable(m)) == m


def test_other_dto_defaults() -> None:
    sp = SearchSpace(("a.b",), (1.0,), (2.0,), ("MPa",))
    assert sp.hard_lower == () and sp.hard_upper == ()
    assert {f.name: f.default for f in dataclasses.fields(StageSpec)}["parallel"] is False
    assert {f.name: f.default for f in dataclasses.fields(StageSpec)}["lock_confirmation"] == "auto"
    assert U.UNIT_SYSTEM_LABEL == "ton-mm-s-N-MPa-mJ"
    assert U.REQUIRED_UNIT_SYSTEM == "ton-mm-s-N-MPa"
    assert IMPACTOR_PRESETS["steel"] == (2.1e5, 0.30)


def test_validate_package_layer_count() -> None:
    assert validate_package(_pkg(MAX_LAYERS)) == ()
    assert validate_package(_pkg(1)) == ()
    assert any(i.path == "package.layers" for i in validate_package(_pkg(0)))
    assert any(i.path == "package.layers" for i in validate_package(_pkg(11)))
    bad = validate_package(_pkg(1, modes=("nope",)))
    assert [i.path for i in bad] == ["package.layers[0].material_model"]


def test_material_modes() -> None:
    pkg = _pkg(3, modes=("plastic", "auto", "elastic"), materials=("emc", "die", "attach"))
    assert material_modes(pkg) == (("attach", "elastic"), ("emc", "plastic"))
    assert material_modes(_pkg(2)) == ()
    same = _pkg(2, modes=("plastic", "plastic"), materials=("emc", "emc"))
    assert material_modes(same) == (("emc", "plastic"),)
    conflict = _pkg(2, modes=("plastic", "elastic"), materials=("emc", "emc"))
    with pytest.raises(MatfitError) as ei:
        material_modes(conflict)
    assert ei.value.code is ErrorCode.INVALID_INPUT
    assert ei.value.issues[0].path == "package.layers[1].material_model"


def test_apply_jig_overrides() -> None:
    jig = JigProfile("jig.3pt.std@1", "three_point", 1.0, 10.0, 1.0)
    new, issues = apply_jig_overrides(jig, (("punch_radius_mm", 2.0), ("support_span_mm", 8.0)))
    assert issues == ()
    assert new.support_span_mm == 8.0 and new.punch_radius_mm == 2.0
    assert new.profile_id == jig.profile_id and new.initial_gap_mm == jig.initial_gap_mm
    new2, issues2 = apply_jig_overrides(jig, (("initial_gap_mm", 0.02), ("support_span_mm", -1.0)))
    assert new2 == jig
    assert [i.path for i in issues2] == ["jig_overrides.initial_gap_mm", "jig_overrides.support_span_mm"]
    assert all(i.code is ErrorCode.INVALID_INPUT for i in issues2)
    assert "initial_gap_mm" not in JIG_OVERRIDABLE


def test_auto_end_time() -> None:
    assert auto_end_time_s("three_point", 0.0, 0.3173, 100.0, 0.01) == pytest.approx(3.173e-3, rel=1e-12)
    assert auto_end_time_s("four_point", 0.0, 0.3173, 100.0, 0.01) == pytest.approx(3.173e-3, rel=1e-12)
    assert auto_end_time_s("compact_impact", 0.0, 2e-3, 1000.0, 0.01) == pytest.approx(3.01e-3, rel=1e-12)  # 1.5배 창
    for args in (("three_point", 0.0, 0.0, 100.0, 0.01), ("three_point", 0.0, 1.0, 0.0, 0.01),
                 ("bogus", 0.0, 1.0, 1.0, 0.0)):
        with pytest.raises(MatfitError) as ei:
            auto_end_time_s(*args)  # type: ignore[arg-type]
        assert ei.value.code is ErrorCode.INVALID_INPUT


def test_awaiting_lock_status() -> None:
    assert RunStatus.AWAITING_LOCK == "awaiting_lock"
    assert RunStatus.AWAITING_LOCK not in TERMINAL
    assert MessageCode.LOCK_AWAITING == "LOCK_AWAITING"
    assert MessageCode.LOCK_CONFIRMED == "LOCK_CONFIRMED"

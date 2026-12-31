from __future__ import annotations

import pytest

from ap_pkg_matfit.application.registry import Registry
from ap_pkg_matfit.bootstrap import build_registry
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending


def _reg(tmp_path) -> Registry:
    class _Clock:
        def now_utc(self) -> str:
            return "2026-12-08T00:00:00Z"
    return build_registry(LocalProjectFiles(tmp_path), None, _Clock())


def test_duplicate_registration_conflicts():
    reg = Registry()
    reg.register("test", "bending.3point@1", ThreePointBending())
    with pytest.raises(MatfitError) as e:
        reg.register("test", "bending.3point@1", ThreePointBending())
    assert e.value.code == ErrorCode.REGISTRY_CONFLICT


def test_missing_ref_not_found():
    with pytest.raises(MatfitError) as e:
        Registry().get("material", "plastic_erosion@1")
    assert e.value.code == ErrorCode.NOT_FOUND


@pytest.mark.parametrize("ref", ["Bending@1", "bending.3point", "bending@x", "", "a b@1"])
def test_ref_format_rejected(ref):
    with pytest.raises(MatfitError) as e:
        Registry().register("test", ref, object())
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_unknown_kind_rejected():
    with pytest.raises(MatfitError) as e:
        Registry().register("widget", "x@1", object())  # type: ignore[arg-type]
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_explicit_registration_list(tmp_path):
    reg = _reg(tmp_path)
    assert reg.refs("test") == ("bending.3point@1", "bending.4point@1", "compression.impact@1", "compression.static@1",
                                "impact.chit@1", "impact.compact@1", "tape.impact@1", "tape.shear@1",
                                "tape.static@1")
    assert reg.refs("material") == ("plastic_erosion@1",)
    assert reg.refs("optimizer") == ("adaptive_lhs@1", "adaptive_lhs@2", "adaptive_lhs@3", "lhs_search@1",  # @3: 재중심·SRSM
                                     "replay@1")                                       # 다시 고르기(계약 stage38)
    assert reg.refs("solver") == ("lsdyna@1", "mock@1")  # 단계 4: lsdyna@1 등록


def test_check_combination(tmp_path):
    reg = _reg(tmp_path)
    assert list(reg.check_combination("mock@1", "bending.3point@1", "plastic_erosion@1")) == []
    assert list(reg.check_combination("lsdyna@1", "bending.3point@1", "plastic_erosion@1")) == []
    issues = reg.check_combination("abaqus@1", "bending.3point@1", "plastic_erosion@1")
    assert [i.code for i in issues] == [ErrorCode.NOT_FOUND]

    class _Model:
        model_ref = "other@1"
        schema_version = 1
    reg.register("material", "other@1", _Model())
    issues = reg.check_combination("mock@1", "bending.3point@1", "other@1")
    assert issues and issues[0].path == "material"

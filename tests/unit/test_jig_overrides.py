"""P2(단계 7): 케이스 지그 덮어쓰기와 충격체 조건 검사(시험 플러그인 3종)."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import build_geometry
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
from tests.fixtures.lsdyna_cases import small_pkg

BEND = (("end_time", 0.01), ("velocity", 100.0))
IMPACT = (("end_time", 0.001), ("mass", 1e-4), ("velocity", 1000.0))
PLUGINS = {
    "bending.3point@1": (ThreePointBending, "jig.3pt.std@1", BEND),
    "bending.4point@1": (FourPointBending, "jig.4pt.std@1", BEND),
    "impact.compact@1": (CompactImpact, "jig.impact.std@1", IMPACT),
}


def _case(test_id: str, overrides=(), impactor=None) -> tuple[object, CaseSpec]:
    cls, prof, load = PLUGINS[test_id]
    return cls(), CaseSpec("c1", "s1", test_id, prof, "front", None, "fit", load,
                           jig_overrides=tuple(sorted(overrides)), impactor=impactor)


def _paths(plugin, case) -> list[str]:
    return [i.path for i in plugin.validate(case)]


@pytest.mark.parametrize("test_id", list(PLUGINS))
def test_span_and_radius_reflected_in_geometry(test_id):
    ov = [("support_span_mm", 8.0), ("punch_radius_mm", 1.5), ("support_radius_mm", 0.8),
          ("jig_length_mm", 6.0)]
    if test_id == "bending.4point@1":
        ov.append(("load_span_mm", 4.0))
    plugin, case = _case(test_id, ov)
    assert _paths(plugin, case) == []
    setup = plugin.setup(case)
    assert setup.jig.support_span_mm == 8.0 and setup.flexure.span_mm == 8.0
    assert setup.jig.initial_gap_mm == 0.01 and setup.jig.profile_id == case.jig_profile_id
    geo = build_geometry(small_pkg(), setup)
    assert geo.flexure.span_mm == 8.0
    sup = [j for j in geo.jigs if j.role == "support"]
    assert sorted(j.center_x for j in sup) == [-4.0, 4.0] and all(j.radius == 0.8 for j in sup)
    punches = [j for j in geo.jigs if j.role == "punch"]
    assert all(j.radius == 1.5 for j in punches)
    assert all(j.y_max - j.y_min == pytest.approx(6.0) for j in geo.jigs)
    if test_id == "bending.4point@1":
        assert geo.flexure.load_span_mm == 4.0
        assert sorted(j.center_x for j in punches) == [-2.0, 2.0]


def test_no_overrides_same_setup_as_before():
    import importlib
    for test_id in PLUGINS:
        plugin, case = _case(test_id)
        setup = plugin.setup(case)
        profiles = importlib.import_module(type(plugin).__module__).JIG_PROFILES
        assert setup.jig is profiles[case.jig_profile_id]
        assert setup.impactor is None


@pytest.mark.parametrize("test_id", list(PLUGINS))
def test_forbidden_and_bad_values(test_id):
    plugin, case = _case(test_id, [("initial_gap_mm", 0.02), ("support_span_mm", -1.0)])
    assert sorted(_paths(plugin, case)) == ["jig_overrides.initial_gap_mm", "jig_overrides.support_span_mm"]
    with pytest.raises(MatfitError) as e:
        plugin.setup(case)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_four_point_load_span_recheck():
    plugin = FourPointBending()
    for ov in ([("load_span_mm", 10.0)], [("load_span_mm", 12.0)], [("support_span_mm", 4.0)]):
        _, case = _case("bending.4point@1", ov)
        paths = _paths(plugin, case)
        assert len(paths) == 1 and paths[0].startswith("jig_overrides."), (ov, paths)
        msg = " ".join(i.message for i in plugin.validate(case))
        assert "하중 스팬" in msg and "span" not in msg, msg            # 화면 문구는 한국어(스팬)
    _, ok = _case("bending.4point@1", [("load_span_mm", 3.0), ("support_span_mm", 6.0)])
    assert _paths(plugin, ok) == []


@pytest.mark.parametrize("test_id", ["bending.3point@1", "bending.4point@1"])
def test_impactor_only_for_impact(test_id):
    plugin, case = _case(test_id, impactor=ImpactorSpec())
    assert _paths(plugin, case) == ["impactor"]


def test_impactor_conditions():
    plugin = CompactImpact()
    for imp in (ImpactorSpec(), ImpactorSpec("steel"), ImpactorSpec("urethane", hourglass=False),
                ImpactorSpec("custom", e_mpa=100.0, nu=0.0), ImpactorSpec("aluminum", e_mpa=6.9e4)):
        _, case = _case("impact.compact@1", impactor=imp)
        assert _paths(plugin, case) == []
        assert plugin.setup(case).impactor == imp
    bad = {
        ImpactorSpec("custom"): ["impactor.e_mpa", "impactor.nu"],
        ImpactorSpec("custom", e_mpa=0.0, nu=0.3): ["impactor.e_mpa"],
        ImpactorSpec("custom", e_mpa=10.0, nu=0.5): ["impactor.nu"],
        ImpactorSpec("custom", e_mpa=10.0, nu=-0.1): ["impactor.nu"],
        ImpactorSpec("steel", e_mpa=float("nan")): ["impactor.e_mpa"],
        ImpactorSpec("glass"): ["impactor.material"],  # type: ignore[arg-type]
    }
    for imp, want in bad.items():
        _, case = _case("impact.compact@1", impactor=imp)
        assert _paths(plugin, case) == want, imp

import ast
import dataclasses
from pathlib import Path

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tests import JigProfile
from ap_pkg_matfit.plugins.test_types import compact_impact, four_point, three_point

from conftest import PLUGINS, make_case

ALL = list(PLUGINS)


@pytest.mark.parametrize("tid", ALL)
def test_validate_ok(tid):
    plugin = PLUGINS[tid][0]()
    assert plugin.test_ref == tid
    assert tuple(plugin.validate(make_case(tid))) == ()


@pytest.mark.parametrize("tid", ALL)
def test_validate_missing_and_nonpositive_load(tid):
    plugin = PLUGINS[tid][0]()
    issues = plugin.validate(make_case(tid, load=(("velocity", 100.0),)))
    paths = {i.path for i in issues}
    assert "load.end_time" in paths
    assert all(i.code == ErrorCode.INVALID_INPUT for i in issues)
    load = tuple((k, -1.0 if k == "velocity" else v) for k, v in PLUGINS[tid][2])
    assert "load.velocity" in {i.path for i in plugin.validate(make_case(tid, load=load))}


def test_impact_requires_mass():
    issues = compact_impact.CompactImpact().validate(
        make_case("impact.compact@1", load=(("end_time", 1e-3), ("velocity", 1e3))))
    assert [i.path for i in issues] == ["load.mass"]


@pytest.mark.parametrize("tid", ALL)
def test_validate_bad_profile_and_test_id(tid):
    plugin = PLUGINS[tid][0]()
    issues = plugin.validate(make_case(tid, jig="jig.unknown@1"))
    assert [i.path for i in issues] == ["jig_profile_id"]
    other = next(t for t in ALL if t != tid)
    issues = plugin.validate(make_case(tid, case_test_id=other))
    assert [i.path for i in issues] == ["test_id"]
    with pytest.raises(MatfitError) as e:
        plugin.setup(make_case(tid, jig="jig.unknown@1"))
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues


def test_profile_kind_mismatch(monkeypatch):
    wrong = JigProfile("jig.x@1", "four_point", 1.0, 10.0, 1.0, load_span_mm=5.0)
    monkeypatch.setattr(three_point, "JIG_PROFILES", {"jig.x@1": wrong})
    issues = three_point.ThreePointBending().validate(make_case("bending.3point@1", jig="jig.x@1"))
    assert [i.path for i in issues] == ["jig_profile_id"]
    assert issues[0].code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("ls", [10.0, 12.0])
def test_four_point_load_span_ge_span(monkeypatch, ls):
    base = four_point.JIG_PROFILES["jig.4pt.std@1"]
    monkeypatch.setattr(four_point, "JIG_PROFILES", {"p@1": dataclasses.replace(base, load_span_mm=ls)})
    issues = four_point.FourPointBending().validate(make_case("bending.4point@1", jig="p@1"))
    assert len(issues) == 1 and issues[0].code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("tid,kind,channels", [
    ("bending.3point@1", "prescribed_velocity", ("punch_force", "punch_displacement")),
    ("bending.4point@1", "prescribed_velocity", ("punch_force", "punch_displacement")),
    ("impact.compact@1", "initial_velocity", ("contact_force", "impactor_displacement")),
])
def test_setup_load_and_channels(tid, kind, channels):
    s = PLUGINS[tid][0]().setup(make_case(tid))
    assert s.test_id == tid and s.case_id == "c1" and s.orientation == "front"
    assert s.load.kind == kind and s.load.velocity_mm_s > 0
    assert tuple(c.name for c in s.output_request.channels) == channels
    assert all(c.sampling_dt_s > 0 for c in s.output_request.channels)
    assert s.jig.initial_gap_mm == 0.01
    assert s.flexure.span_mm == 10.0
    if tid == "impact.compact@1":
        assert s.load.impactor_mass_t == 1e-4
    else:
        assert s.load.impactor_mass_t is None
    if tid == "bending.4point@1":
        assert s.flexure.load_span_mm == 5.0


@pytest.mark.parametrize("tid,curve,curves", [
    ("bending.3point@1", "force_displacement", ("force_displacement",)),
    ("bending.4point@1", "force_displacement", ("force_displacement",)),
    ("impact.compact@1", "force_time", ("force_time", "force_displacement")),
])
def test_profile_curves(tid, curve, curves):
    p = PLUGINS[tid][0]().profile(make_case(tid))
    assert p.test_id == tid and p.curve == curve and p.curves == curves
    assert "max_load" in p.metrics and "failure_stress" in p.metrics
    if tid == "impact.compact@1":
        assert {"peak_force", "impulse", "rise_time", "contact_time"} <= set(p.metrics)


def test_all_profiles_gap():
    for mod in (three_point, four_point, compact_impact):
        assert all(p.initial_gap_mm == 0.01 for p in mod.JIG_PROFILES.values())


def test_no_cross_imports_between_test_types():
    names = {"three_point", "four_point", "compact_impact"}
    for mod in (three_point, four_point, compact_impact):
        path = Path(mod.__file__)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        own = path.stem
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""] + [a.name for a in node.names]
            for m in mods:
                assert not any(part in names - {own} for part in m.split(".")), (own, m)


@pytest.mark.parametrize("tid,mod", [("bending.3point@1", three_point), ("bending.4point@1", four_point)])
@pytest.mark.parametrize("gap", [0.012, 0.0, 0.05])
def test_standard_bending_profile_gap_must_be_0_01(monkeypatch, tid, mod, gap):
    base = next(iter(mod.JIG_PROFILES.values()))
    monkeypatch.setattr(mod, "JIG_PROFILES", {"g@1": dataclasses.replace(base, initial_gap_mm=gap)})
    plugin = PLUGINS[tid][0]()
    issues = plugin.validate(make_case(tid, jig="g@1"))
    assert [i.path for i in issues] == ["jig_profile_id"]
    assert issues[0].code == ErrorCode.INVALID_INPUT and "0.01" in issues[0].message
    with pytest.raises(MatfitError):
        plugin.setup(make_case(tid, jig="g@1"))


def test_plugins_share_common_validation():
    from ap_pkg_matfit.domain import tests as dt
    for mod in (three_point, four_point, compact_impact):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        assert "validate_case(" in src and "def _issue" not in src
    assert dt.STANDARD_BENDING_GAP_MM == 0.01

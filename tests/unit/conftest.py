"""단계 2 공통 fixture: 작은 패키지·3점 기본 프로필·작은 MeshSpec."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, build_geometry
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending

PLUGINS = {
    "bending.3point@1": (ThreePointBending, "jig.3pt.std@1",
                         (("end_time", 0.01), ("velocity", 100.0))),
    "bending.4point@1": (FourPointBending, "jig.4pt.std@1",
                         (("end_time", 0.01), ("velocity", 100.0))),
    "impact.compact@1": (CompactImpact, "jig.impact.std@1",
                         (("end_time", 0.001), ("mass", 1e-4), ("velocity", 1000.0))),
}


def make_case(test_id: str, *, jig: str | None = None, load=None, orientation="front",
              case_test_id: str | None = None) -> CaseSpec:
    _, prof, default_load = PLUGINS[test_id]
    return CaseSpec(case_id="c1", specimen_id="s1", test_id=case_test_id or test_id,
                    jig_profile_id=jig or prof, orientation=orientation, dataset_id=None,
                    role="fit", load=default_load if load is None else load)


def make_setup(test_id: str, **kw):
    cls = PLUGINS[test_id][0]
    return cls().setup(make_case(test_id, **kw))


def make_pkg(**kw) -> PackageSpec:
    args = dict(package_id="pkg1", length_mm=14.0, width_mm=2.0,
                layers=(Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    args.update(kw)
    return PackageSpec(**args)


@pytest.fixture
def small_pkg() -> PackageSpec:
    return make_pkg()


@pytest.fixture
def setup3():
    return make_setup("bending.3point@1")


@pytest.fixture
def small_spec() -> MeshSpec:
    return MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0, max_size_z_mm=0.1)


@pytest.fixture
def geo3(small_pkg, setup3):
    return build_geometry(small_pkg, setup3)

"""단계 22 K1 적층 위치·중심 단면(§6.4): 층 PKG 위치, 블록 PKG 중심 단면, 가져온 PKG = 모름."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.domain.knowledge.stack import center_stack, stack_roles


def layered(*layers: tuple[str, float]) -> PackageSpec:
    return PackageSpec("syn", 10.0, 8.0, tuple(Layer(f"L{i}", t, m) for i, (m, t) in enumerate(layers)))


def test_layered_roles_bottom_top_thin_thick():
    pkg = layered(("sub", 0.30), ("daf", 0.02), ("die", 0.20), ("emc", 0.48))   # H = 1.0
    roles = stack_roles(pkg)
    assert roles == {"sub": {"bottom"}, "daf": {"interlayer_thin"}, "die": {"interlayer_thick"},
                     "emc": {"top_cover"}}
    st = center_stack(pkg)
    assert [s.material for s in st] == ["sub", "daf", "die", "emc"]
    assert st[2].z_bottom == pytest.approx(0.32) and st[2].z_center == pytest.approx(0.42)
    assert st[0].width == 8.0 and st[0].length == 10.0


def test_thin_threshold_is_strict_and_roles_union():
    pkg = layered(("a", 0.5), ("b", 0.1), ("a", 0.4))                 # H = 1.0, 0.1 = 0.1·H → thick
    roles = stack_roles(pkg)
    assert roles["a"] == {"bottom", "top_cover"} and roles["b"] == {"interlayer_thick"}
    assert stack_roles(layered(("only", 1.0))) == {"only": {"bottom", "top_cover"}}


def test_block_package_center_section():
    pkg = PackageSpec(
        "syn", 14.0, 14.0,
        (Layer("b0", 0.3, "sub", block=0), Layer("b1", 0.2, "die", block=1), Layer("b1b", 0.4, "emc", block=1),
         Layer("b2", 0.25, "side", block=2)),
        blocks=(Block("base", 14.0, 14.0), Block("mid", 6.0, 6.0, 0, 0.5, 0.0), Block("off", 3.0, 3.0, 0, 5.0, 5.0)))
    st = center_stack(pkg)
    assert [s.material for s in st] == ["sub", "die", "emc"]          # 중심을 덮지 않는 블록 off는 빠진다
    assert st[1].width == 6.0 and st[1].block == 1 and st[1].z_bottom == pytest.approx(0.3)
    roles = stack_roles(pkg)
    assert roles == {"sub": {"bottom"}, "die": {"interlayer_thick"}, "emc": {"top_cover"}}
    assert "side" not in roles                                         # 단면 밖 재료 = 모름


def test_imported_package_is_unknown():
    pkg = replace(layered(("a", 1.0)), kind="imported")
    assert center_stack(pkg) is None and stack_roles(pkg) == {}

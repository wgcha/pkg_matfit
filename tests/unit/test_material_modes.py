"""P2(단계 7): 층별 재료 모드 → resolve 필드 → 같은 인코더의 키워드, 1·10층 패키지 메쉬·덱."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application.ports import SimulationCase
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, build_geometry, material_modes
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import mesh_hexa
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    KW_001, KW_024, KW_EROSION, Mat024ErosionEncoder,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
from tests.fixtures.lsdyna_cases import BASE, SMALL_SPEC, card_ctx

FULL = {**BASE, "die.sigma_y": 300.0, "die.etan": 100.0, "die.tens_strain": 0.05, "die.comp_strain": 0.1}


def _keywords(state) -> list[str]:
    text = Mat024ErosionEncoder().encode(state, card_ctx()).text
    return [ln for ln in text.splitlines() if ln.startswith("*")]


@pytest.mark.parametrize("mode, expected", [
    (None, [KW_024, KW_EROSION, KW_001]),
    ("auto", [KW_024, KW_EROSION, KW_001]),
    ("elastic", [KW_001, KW_001]),
    ("plastic", [KW_024, KW_001]),
    ("plastic_erosion", [KW_024, KW_EROSION, KW_001]),
])
def test_mode_keywords(mode, expected):
    values = ParameterSet.of(FULL)
    modes = () if mode is None else (("die", mode),)
    state = PlasticErosion().resolve(values, modes)
    assert _keywords(state) == expected
    assert state.parameters == values   # Lock 해시 입력은 그대로
    die = dict(state.materials[0].fields)
    if mode == "elastic":
        assert sorted(die) == ["e", "pr", "ro"]


def test_auto_equals_no_modes():
    values = ParameterSet.of(FULL)
    assert PlasticErosion().resolve(values) == PlasticErosion().resolve(values, (("die", "auto"),))


def test_plastic_requires_sigma_y():
    for mode in ("plastic", "plastic_erosion"):
        with pytest.raises(MatfitError) as e:
            PlasticErosion().resolve(ParameterSet.of(BASE), (("emc", mode),))
        assert e.value.code == ErrorCode.INVALID_INPUT
        assert [i.path for i in e.value.issues] == ["emc.sigma_y"]


def test_unknown_mode_rejected():
    with pytest.raises(MatfitError) as e:
        PlasticErosion().resolve(ParameterSet.of(BASE), (("die", "hyperelastic"),))
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_elastic_drops_plastic_and_erosion_even_with_etan_only():
    vals = {**BASE, "emc.etan": 10.0, "emc.tens_stress": 50.0}
    with pytest.raises(MatfitError):
        PlasticErosion().resolve(ParameterSet.of(vals))   # auto: etan without sigma_y
    state = PlasticErosion().resolve(ParameterSet.of(vals), (("emc", "elastic"),))
    assert sorted(dict(state.materials[1].fields)) == ["e", "pr", "ro"]


def _pkg(n: int, modes: tuple[str, str] = ("auto", "auto")) -> PackageSpec:
    layers = tuple(Layer(f"l{i}", 0.1, ("die", "emc")[i % 2], material_model=modes[i % 2]) for i in range(n))
    return PackageSpec("pkg", 14.0, 2.0, layers)


@pytest.mark.parametrize("n", [1, 10])
def test_layer_count_mesh_and_deck(tmp_path, n):
    pkg = _pkg(n, ("elastic", "plastic"))
    modes = material_modes(pkg)
    case = CaseSpec("c1", "s1", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                    (("end_time", 0.01), ("velocity", 100.0)))
    setup = ThreePointBending().setup(case)
    geo = build_geometry(pkg, setup)
    mesh = mesh_hexa(geo, SMALL_SPEC)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    assert len([p for p in mesh.parts if p.role == "layer"]) == n
    values = ParameterSet.of({**FULL, "emc.sigma_y": 50.0})
    state = PlasticErosion().resolve(values, modes)
    sim = SimulationCase("job.c1", case, setup, geo, mesh, state, card_ctx())
    deck = LsDynaDeckBuilder(LocalProjectFiles(tmp_path), Mat024ErosionEncoder()).build(
        sim, setup.output_request, WorkspaceRef("d"))
    model = (tmp_path / deck.includes[0].path).read_text(encoding="utf-8")
    assert all(len(ln) <= 80 for ln in model.splitlines())
    material = (tmp_path / deck.includes[1].path).read_text(encoding="utf-8")
    kws = [ln for ln in material.splitlines() if ln.startswith("*")]
    # 1층: emc 층 없음 → 모드 맵은 die만, emc 카드는 auto(sigma_y 있음 → *MAT_024)
    assert modes == ((("die", "elastic"),) if n == 1 else (("die", "elastic"), ("emc", "plastic")))
    assert kws == [KW_001, KW_024]

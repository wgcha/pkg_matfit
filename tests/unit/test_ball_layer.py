"""볼층 등가 재료 '볼층 등가(방향별)'(계약 docs/contracts/ball-layer.md): 식, 모드 규칙, 카드와 되읽기, 피팅 변수, 알림, 방향을 나눠 쓰는
계산, 메쉬의 절점 순서. 값은 모두 지어낸 값."""
from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

import numpy as np
import pytest
import yaml
from chit_block_helpers import COMBOS, deep, standin_bundle
from test_overmold import FINE, om
from test_pkg_blocks import pkg2, setup

from ap_pkg_matfit.application import example_loads as EX
from ap_pkg_matfit.application.fit_advisor import advisor_for
from ap_pkg_matfit.application.project_service import fit_key_conflicts
from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
from ap_pkg_matfit.domain import ball_layer as BL
from ap_pkg_matfit.domain import material_modes as MM
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import build_geometry
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.history import hardening_of
from ap_pkg_matfit.domain.knowledge.plausibility import Finding, Grade, Verdict, key_message
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import mesh_hexa
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    BALL_TAG, KW_001, KW_002, Mat024ErosionEncoder, decode_cards, decoded_to_parameters,
)
from ap_pkg_matfit.infrastructure.solvers.mock import _bending_ei
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.ui.fit_keys import key_caution, recommended_keys
from tests.fixtures.lsdyna_cases import BASE, card_ctx, small_pkg
from tests.fixtures.make_project import BASELINE, make_project, recipe_text
from tests.unit.test_mock_chit import _d, _ft, _nofail
from tests.unit.test_name_matching import CAT, SPECS

BALLS = (("emc", BL.BALL_LAYER),)
VALUES = {**BASE, "emc.rho": 7.0e-9, "emc.nu": 0.35, "emc.static_e": 4.8e4, "emc.ball_fill": 0.25}
LEFT = {"emc.dynamic_e": 9.0e4, "emc.sigma_y": 30.0, "emc.etan": 100.0, "emc.tens_stress": 40.0, "emc.cs_c": 1e3, "emc.cs_p": 4.0}


def state(values: dict[str, float] = VALUES, modes=BALLS, rate: str = "dynamic"):
    return PlasticErosion().resolve(ParameterSet.of(values), modes, rate)


def ball_fields(values: dict[str, float] = VALUES, rate: str = "dynamic") -> dict[str, float]:
    return dict(next(m for m in state(values, rate=rate).materials if m.material == "emc").fields)


def card(values: dict[str, float] = VALUES, modes=BALLS) -> str:
    return Mat024ErosionEncoder().encode(state(values, modes), card_ctx()).text


# ---------------------------------------------------------------- 식과 모드 규칙

def test_fill_ratio_is_the_ball_volume_over_the_cell() -> None:
    assert BL.fill_ratio(2.0, 4.0, 1.0) == pytest.approx(4 / 3 * math.pi / 16)
    for bad, words in (((0.0, 4.0, 1.0), "볼 지름"), ((2.0, -1.0, 1.0), "볼 간격"), ((2.0, 4.0, math.nan), "층 두께"),
                       ((4.0, 4.0, 1.0), "볼 부피가 층 부피보다")):
        with pytest.raises(ValueError, match=words):
            BL.fill_ratio(*bad)


def test_the_layer_is_stiff_only_through_the_thickness() -> None:
    b = BL.effective(7.0e-9, 4.8e4, 0.25, 0.8)
    assert (b.rho, b.e_thick) == (pytest.approx(1.75e-9), pytest.approx(9600.0))
    assert b.e_plane < 0.06 * b.e_thick and b.g_thick == pytest.approx(0.23 * b.e_thick)
    assert BL.effective(7.0e-9, 4.8e4, 0.25, 0.4).e_plane == b.e_plane                      # η는 두께 방향만 바꾼다


def test_fields_ignore_leftovers_and_the_load_rate() -> None:
    f = ball_fields()
    assert (f["e"], f["ec"], f["pr"]) == (pytest.approx(0.04 * 0.25 * 4.8e4), pytest.approx(0.9 * 0.25 * 4.8e4), 0.0)
    assert ball_fields({**VALUES, **LEFT}) == f == ball_fields({**VALUES, **LEFT}, rate="static")
    assert ball_fields({**VALUES, "emc.ball_eta": 0.5})["ec"] == pytest.approx(0.5 * 0.25 * 4.8e4)


def test_missing_fill_ratio_is_told() -> None:
    with pytest.raises(MatfitError) as e:
        state({k: v for k, v in VALUES.items() if k != "emc.ball_fill"})
    assert e.value.code == ErrorCode.INVALID_INPUT and [i.path for i in e.value.issues] == ["emc.ball_fill"]
    assert MM.MODE_KO[BL.BALL_LAYER] in e.value.issues[0].message


# ---------------------------------------------------------------- 카드

def _cells(line: str) -> list[str]:
    return [line[i:i + 10] for i in range(0, len(line), 10)]


def test_card_numbers_by_direction() -> None:
    lines = card().splitlines()
    assert [ln for ln in lines if ln.startswith("*MAT")] == [KW_001, KW_002] and max(map(len, lines)) <= 80
    at = lines.index(KW_002)
    assert lines[at + 1] == "emc" and all(ln.startswith(BALL_TAG) for ln in lines[at - 2:at])
    rows = [_cells(ln) for ln in lines[at + 2:at + 10] if not ln.startswith("$")]
    b = BL.effective(7.0e-9, 4.8e4, 0.25)
    assert [float(x) for x in rows[0]] == [2, *(pytest.approx(v, rel=1e-3) for v in (b.rho, b.e_plane, b.e_plane, b.e_thick)), 0, 0, 0]
    assert [float(x) for x in rows[1][:6]] == [*(pytest.approx(v, rel=1e-3) for v in (b.g_plane, b.g_thick, b.g_thick)), 0, 0, 0]
    assert [float(x) for x in rows[2]] == [0, 0, 0, 0, 0, 0, 1, 0] and not any(float(x) for x in rows[3])


def test_other_modes_do_not_see_the_new_values() -> None:
    assert card({**VALUES, "emc.ball_eta": 0.7}, ()) == card({k: v for k, v in VALUES.items() if ".ball_" not in k}, ())


def test_card_reads_back_and_an_edited_card_is_refused() -> None:
    values = {**VALUES, "emc.ball_eta": 0.85}
    text = card(values)
    assert decoded_to_parameters(decode_cards(text), {1: "die", 2: "emc"}).as_dict() == pytest.approx(values)
    lines = text.splitlines()
    k = next(i for i, ln in enumerate(lines) if i > lines.index(KW_002) + 1 and not ln.startswith("$"))
    assert float(_cells(lines[k])[4]) == pytest.approx(0.85 * 0.25 * 4.8e4, rel=1e-3)
    edited = "\n".join([*lines[:k], lines[k][:40] + f"{'5000.0':>10}" + lines[k][50:], *lines[k + 1:]])
    with pytest.raises(MatfitError, match="EC"):
        decoded_to_parameters(decode_cards(edited), {1: "die", 2: "emc"})
    lone = "\n".join(ln for ln in lines if not ln.startswith(BALL_TAG))                       # 다른 곳에서 만든 *MAT_002
    assert "emc" not in {k.partition(".")[0] for k in decoded_to_parameters(decode_cards(lone), {1: "die", 2: "emc"}).as_dict()}


def test_exported_card_comes_back_as_a_raw_card_without_our_note() -> None:
    got = next(c for c in LsDynaMaterialCardReader().split(card().encode("utf-8"), "out.k") if c.title == "emc")
    assert got.status == "raw" and got.base_keyword.startswith("*MAT_ORTHOTROPIC_ELASTIC") and "matfit-ball" not in got.text


# ---------------------------------------------------------------- 요소 절점 순서(AOPT 0: c축 = 절점 1·2·4 면의 법선)

def _normals(mesh, names: set[str]) -> dict[str, np.ndarray]:
    row = {int(n): i for i, n in enumerate(mesh.node_ids)}
    out = {}
    for p in (p for p in mesh.parts if p.name in names):
        el = mesh.elements[mesh.element_part_ids == p.part_id]
        x = mesh.nodes[np.vectorize(row.__getitem__)(el[:, :4])]
        c = np.cross(x[:, 1] - x[:, 0], x[:, 3] - x[:, 0])
        out[p.name] = np.abs(c / np.linalg.norm(c, axis=1)[:, None])
    return out


@pytest.mark.parametrize("pkg", [small_pkg(), pkg2(), om()], ids=["layers", "blocks", "overmold"])
def test_bend_mesh_puts_the_c_axis_through_the_thickness(pkg) -> None:
    got = _normals(mesh_hexa(build_geometry(pkg, setup("bending.3point@1")), FINE), {la.name for la in pkg.layers})
    assert set(got) == {la.name for la in pkg.layers}
    assert all(np.allclose(c, (0, 0, 1)) for c in got.values())


@pytest.mark.parametrize("pkg", [deep(), om()], ids=["blocks", "overmold"])
@pytest.mark.parametrize("load, side", COMBOS)
def test_impact_mesh_puts_the_c_axis_through_the_thickness(load, side, pkg) -> None:
    got = _normals(standin_bundle(pkg, load, side).mesh, {la.name for la in pkg.layers})       # 충격 방향 = 두께 방향 = x
    assert set(got) == {la.name for la in pkg.layers}
    assert all(np.allclose(c, (1, 0, 0)) for c in got.values())


# ---------------------------------------------------------------- 가상 솔버·추천이 쓰는 방향

def test_mock_bends_with_the_plane_modulus_and_presses_with_the_other() -> None:
    def emc(**f: float) -> dict:
        d = _nofail(_d("compression", "front"))
        own = next(m for m in d["material"]["materials"] if m["material"] == "emc")
        own["fields"] |= f
        return d
    soft = emc(e=400.0, ec=9000.0)
    assert _ft(soft) == _ft(emc(e=9000.0)) != _ft(emc(e=400.0))
    assert _bending_ei(soft) == _bending_ei(emc(e=400.0)) < _bending_ei(emc(e=9000.0))


def _project(tmp_path: Path, **values: float):
    app = make_project(tmp_path, validation=False).app()
    ps = app.project_service
    pkg = ps.load().package("pkg_a")
    ps.update_package(dataclasses.replace(pkg, layers=(pkg.layers[0], dataclasses.replace(pkg.layers[1], material_model="ball_layer"))))
    base = {**BASELINE, "emc.rho": 7.0e-9, "emc.nu": 0.35, "emc.static_e": 4.8e4, "emc.ball_fill": 0.25, **values}
    ps.save(dataclasses.replace(ps.load(), baseline=ParameterSet.of(base)))
    return app


def test_fit_keys_offer_only_the_thickness_efficiency(tmp_path: Path) -> None:
    ps = _project(tmp_path).project_service
    hit = {o.key: o.reason for o in ps.fit_key_options("dynamic", "pkg_a", "impact.chit@1")}
    assert hit["emc.ball_eta"] == "" and hit["emc.static_e"] == MM.BALL_FIXED_E and hit["emc.ball_fill"]
    assert "emc.sigma_y" not in hit or hit["emc.sigma_y"]
    assert "die.ball_eta" not in hit or hit["die.ball_eta"]
    bend = ps.fit_key_options("static", "pkg_a", "bending.3point@1")
    assert not [k for k in recommended_keys("bending.3point@1", bend) if k.startswith("emc.")]
    assert "굽힘 곡선에 거의" in key_caution("bending.3point@1", "emc.ball_eta").text
    got = fit_key_conflicts(PlasticErosion(), ParameterSet.of(VALUES), dict(BALLS),
                            ["emc.static_e", "emc.sigma_y", "emc.ball_eta", "die.ball_eta"], {})
    assert got["emc.static_e"] == MM.BALL_FIXED_E and "쓰이지 않는 값" in got["emc.sigma_y"] and "에만 쓰는 값" in got["die.ball_eta"]
    assert "emc.ball_eta" not in got


def test_start_value_advice_uses_the_plane_modulus(tmp_path: Path) -> None:
    app = _project(tmp_path)
    fa, m = advisor_for(app), app.project_service.load()
    assert fa._modulus(m, "emc", True) == pytest.approx(0.04 * 0.25 * 4.8e4) and fa._modulus(m, "emc") == 4.8e4  # noqa: SLF001
    empty = dataclasses.replace(m, baseline=ParameterSet.of(BASELINE))
    assert fa._modulus(empty, "emc", True) is None                                            # noqa: SLF001


# ---------------------------------------------------------------- 알림

def test_plan_check_warns_of_a_lowered_modulus_and_of_gpu_dyna(tmp_path: Path) -> None:
    def warnings(root: Path, solver_mode: str = "", **values: float) -> dict[str, str]:
        app = _project(root, **values)
        catalog = FileProfileCatalog(root / "proj")
        c = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(root / "proj"))
        data = yaml.safe_load(recipe_text(budgets=(4, 3), validation=False))
        data["stages"] = [{**data["stages"][0], "material_keys": ["die.static_e"]}]
        c.compile(load_recipe_text(json.dumps(data), "json"),
                  dataclasses.replace(catalog.execution("mock_test"), solver_mode=solver_mode), recipe_sha256="0" * 64)
        return {w.path: w.message for w in c.warnings}
    plain = warnings(tmp_path / "a")
    assert "baseline.emc.static_e" not in plain and "execution_profile.solver_mode" not in plain
    assert "두 번 낮아집니다" in warnings(tmp_path / "b", **{"emc.static_e": 6000.0})["baseline.emc.static_e"]
    assert "확인하지 못했으니" in warnings(tmp_path / "c", "gpu")["execution_profile.solver_mode"]


def test_solder_below_its_limit_is_pointed_to_this_model() -> None:
    f = Finding("solder.static_e", 6000.0, "MPa", Grade.UNPHYSICAL, "limit", "lower", limit=(2.0e4, 1.0e5), family_id="metal.solder")

    def told(x: Finding) -> bool:
        return MM.MODE_KO[BL.BALL_LAYER] in key_message(Verdict(x.grade, (x,)), x.key)
    assert told(f) and told(dataclasses.replace(f, key="solder.rho"))
    assert not any(map(told, (dataclasses.replace(f, side="upper"), dataclasses.replace(f, family_id="metal.copper"),
                              dataclasses.replace(f, key="solder.sigma_y"))))


def test_proposal_history_and_example_data(tmp_path: Path) -> None:
    fam = next(f for f in CAT.families if f.param("sigma_y") is not None)
    got = P.propose_for(P.MaterialInput("x", ("x",), (), (("sigma_y", 50.0),), frozenset(), "ball_layer"), fam.family_id, CAT, SPECS)
    assert {v.param for v in got.values} <= set(BL.BALL_PARAMS) and got.clears == ()
    assert any("ball_fill" in n for n in got.notes)
    assert hardening_of("ball_layer", ("sigma_y", "etan")) == "none"
    ps = _project(tmp_path).project_service
    m = ps.load()
    pkg = m.package("pkg_a")
    assert "emc" not in dict(EX._movable(m, pkg, m.baseline.as_dict()))                       # noqa: SLF001
    none = dataclasses.replace(m, baseline=ParameterSet.of({k: v for k, v in BASELINE.items() if k.startswith("die.")}))
    assert {k for k in EX.missing_values(none, pkg) if k.startswith("emc.")} == {"emc.rho", "emc.nu", "emc.static_e", "emc.ball_fill"}

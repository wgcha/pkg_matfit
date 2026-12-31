"""볼 배열 — 볼 자리와 마스킹·검사·저장·해시·굽힘/소형충격 메쉬·받침 높이·접촉·덱·가상 솔버(계약 ball-array.md). 치수는 지어낸 값."""
from __future__ import annotations

import dataclasses
import json
import math

import numpy as np
import pytest
from chit_block_helpers import COMBOS, mesh_for, mid_map, sim_case, standin_bundle
from test_chit_blocks_deck import _contacts
from test_pkg_blocks import _deck, _section_ei, _sim_case, setup

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.ball_array import MAX_MASKS, BallArray, BallMask, ball_mesh, ball_side, roller_sag
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, fill_ratio
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import (
    Block, Layer, PackageSpec, build_geometry, package_balls, package_height, split_balls, validate_package,
)
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.mesh import BALL_ARC_MAX, MeshSpec, mesh_hexa
from ap_pkg_matfit.domain.pkg_mesh_estimate import estimate_package
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.mock import _bending_ei, _deck_payload, _respond

H = 0.2
HOLE = BallMask(4.0, 3.0, 1.0, 0.0)


def flat(balls: BallArray | None = BallArray(0.3, 0.8, (HOLE,))) -> PackageSpec:
    """볼층 + 기판 + 몰딩을 한 블록으로 쌓은 14 × 10 PKG."""
    return PackageSpec("pkg_pop", 14.0, 10.0, (Layer("ball", H, "die"), Layer("sub", 0.3, "die"), Layer("mold", 0.4, "emc")), balls=balls)


def molded() -> PackageSpec:
    """볼층 위 기판, 그 위에 다이를 감싸는 몰딩."""
    return PackageSpec("pkg_pop", 14.0, 10.0, (
        Layer("ball", H, "die"), Layer("sub", 0.3, "die", block=1), Layer("die", 0.2, "die", block=2), Layer("mold", 0.4, "emc", block=3)),
        blocks=(Block("ball", 14.0, 10.0), Block("sub", 14.0, 10.0, 0), Block("die", 6.0, 5.0, 1), Block("mold", 14.0, 10.0, 1, overmold=True)),
        balls=BallArray(0.3, 0.8))


def paths(pkg: PackageSpec) -> list[str]:
    return [i.path for i in validate_package(pkg)]


# ---------------------------------------------------------------- 볼 자리와 마스킹

def test_equal_pitch_centered_and_same_volume_as_the_balls():
    plan = package_balls(flat(BallArray(0.3, 0.8)))
    c = plan.centers()
    assert (plan.nu, plan.nv, plan.count) == (18, 13, 234)
    assert np.allclose(np.diff(np.unique(c[:, 0])), 0.8) and np.allclose(c.mean(axis=0), 0.0)
    assert np.abs(c).max(axis=0) + 0.15 == pytest.approx((6.95, 4.95))                    # 볼이 밑면 안에 다 든다
    assert plan.side_mm**2 * H == pytest.approx(math.pi / 6 * 0.3**3)
    assert plan.side_mm**2 / 0.8**2 == pytest.approx(fill_ratio(0.3, 0.8, H))             # '볼층 등가'의 채움 비율과 같다


def test_masks_remove_every_ball_they_touch():
    plan, whole = package_balls(flat()), package_balls(flat(BallArray(0.3, 0.8)))
    c = plan.centers()
    near = (np.abs(whole.centers() - (1.0, 0.0)) < (2.0 + 0.15, 1.5 + 0.15)).all(axis=1)  # 지름만큼 넓게 본다
    assert plan.count == whole.count - near.sum() > 0
    assert not (np.abs(c - (1.0, 0.0)) < (2.15 - 1e-6, 1.65 - 1e-6)).all(axis=1).any()
    two = package_balls(flat(BallArray(0.3, 0.8, (HOLE, HOLE, BallMask(1.0, 20.0, -7.0)))))      # 겹쳐도, 밖으로 나가도 된다
    assert two.count == plan.count - 13 and two.centers()[:, 0].min() > -6.5
    assert plan.inside(c).all() and not plan.inside([(1.0, 0.0), (99.0, 0.0), tuple(c[0] + 0.4)]).any()


def test_turning_moves_balls_and_masks_together():
    plan = package_balls(flat(BallArray(0.3, 0.8, (BallMask(4.0, 3.0, 3.0, 1.0),))))
    got = plan.moved(True, -1.0, 1.0, 0.5, -0.25)
    want = np.column_stack([-plan.centers()[:, 1] + 0.5, plan.centers()[:, 0] - 0.25])
    assert {tuple(p) for p in np.round(got.centers(), 9)} == {tuple(p) for p in np.round(want, 9)}


@pytest.mark.parametrize("change, path, words", [
    (dict(diameter_mm=0.0), "package.balls.diameter_mm", "볼 지름은 0보다"),
    (dict(diameter_mm=0.15), "package.balls.diameter_mm", "볼 지름 0.15 mm보다 큽니다"),        # 층 두께가 더 크다
    (dict(pitch_mm=0.3), "package.balls.pitch_mm", "이웃한 볼과 닿습니다"),
    (dict(pitch_mm=math.nan), "package.balls.pitch_mm", "볼 간격은 0보다"),
    (dict(diameter_mm=0.21, pitch_mm=0.0301 + 0.2), "", ""),
    (dict(masks=(BallMask(0.0, 1.0),)), "package.balls.masks[0].length_mm", "마스킹 1의 길이"),
    (dict(masks=(HOLE, BallMask(1.0, 1.0, 0.0, 9.0))), "package.balls.masks[1].offset_y_mm", "PKG 밑면 밖"),
    (dict(masks=(BallMask(14.0, 10.0),)), "package.balls.masks", "놓을 볼이 하나도 없습니다"),
    (dict(masks=(HOLE,) * (MAX_MASKS + 1)), "package.balls.masks", f"{MAX_MASKS}개까지")])
def test_wrong_sizes_are_told_on_their_own_field(change, path, words):
    issues = validate_package(flat(dataclasses.replace(BallArray(0.3, 0.8), **change)))
    if not path:
        assert issues == ()
        return
    assert [i.path for i in issues] == [path] and words in issues[0].message


def test_too_many_balls_are_refused_before_making_them():
    issues = validate_package(dataclasses.replace(flat(BallArray(0.0101, 0.011)), layers=(Layer("ball", 0.01, "die"), *flat().layers[1:])))
    assert [i.path for i in issues] == ["package.balls.pitch_mm"] and "50,000개를 넘습니다" in issues[0].message


def test_balls_need_a_layer_above_and_the_plain_solder():
    one = dataclasses.replace(flat(), layers=flat().layers[:1])
    assert paths(one) == ["package.balls"]
    soft = dataclasses.replace(flat(), layers=(dataclasses.replace(flat().layers[0], material_model=BALL_LAYER), *flat().layers[1:]))
    assert paths(soft) == ["package.layers[0].material_model"]
    loose = dataclasses.replace(flat(), layers=(flat().layers[0], dataclasses.replace(flat().layers[1], bonded_to_below=False), flat().layers[2]))
    assert paths(loose) == ["package.layers[1].bonded_to_below"]
    small = dataclasses.replace(molded(), blocks=(molded().blocks[0], Block("sub", 12.0, 10.0, 0), Block("die", 6.0, 5.0, 1), Block("mold", 12.0, 10.0, 1, overmold=True)))
    assert paths(small) == ["package.balls.masks"]                                       # 기판을 벗어난 볼은 붙을 곳이 없다
    side = (BallMask(1.6, 10.0, -6.8), BallMask(1.6, 10.0, 6.8))
    assert paths(dataclasses.replace(small, balls=BallArray(0.3, 0.8, side))) == []


# ---------------------------------------------------------------- 저장·해시

def test_saved_only_when_used_and_masks_change_the_geometry_hash():
    plain = flat(None)
    assert b"balls" not in canonical_json(plain)
    assert decode(PackageSpec, json.loads(canonical_json(flat()))) == flat()
    hashes = {package_geometry_hash(p) for p in (plain, flat(), flat(BallArray(0.3, 0.8)), flat(BallArray(0.3, 0.9)))}
    assert len(hashes) == 4


def test_split_keeps_layer_order_and_height():
    view = split_balls(flat())
    assert [la.name for la in view.layers] == ["ball", "sub", "mold"] and [la.block for la in view.layers] == [0, 1, 1]
    assert package_height(view) == pytest.approx(package_height(flat())) and validate_package(view) == ()
    assert split_balls(molded()) == molded() and split_balls(flat(None)) == flat(None)


# ---------------------------------------------------------------- 메쉬

def test_one_element_per_ball_with_its_own_nodes():
    plan = package_balls(flat())
    m = ball_mesh(plan, 0.0, H)
    assert m.elements.shape == (plan.count, 8) and len(np.unique(m.elements)) == len(m.points) == 8 * plan.count
    p = m.points[m.elements]
    assert np.allclose(np.ptp(p, axis=1), (plan.side_mm, plan.side_mm, H))
    n = np.cross(p[:, 1] - p[:, 0], p[:, 3] - p[:, 0])
    assert (n[:, 2] > 0).all() and (p[:, 4, 2] > p[:, 0, 2]).all()                       # 요소 방향이 양수


@pytest.mark.parametrize("pkg", [flat(), molded()], ids=["flat", "molded"])
@pytest.mark.parametrize("side, line", [("front", "along_width"), ("rear", "along_length")])
def test_bend_mesh_passes_and_ties_every_ball(pkg, side, line):
    st = dataclasses.replace(setup(orientation=side), bend_line=line)
    if line == "along_length":
        st = dataclasses.replace(st, jig=dataclasses.replace(st.jig, support_span_mm=7.0))
    geo = build_geometry(pkg, st)
    m = mesh_hexa(geo, MeshSpec(target_size_x_mm=0.5, target_size_y_mm=0.5))
    assert m.ok, [(c.name, c.detail) for c in m.checks if not c.passed]
    n = package_balls(pkg).count
    ball = next(b for b in geo.blocks if b.balls is not None)
    assert np.count_nonzero(m.element_part_ids == ball.part_ids[0]) == n
    slave = next(s for s in m.segment_sets if s.name.startswith("tied_") and s.name.endswith("_slave") and len(s.segments) == n)
    assert len(np.unique(slave.segments)) == 4 * n                                       # 볼마다 네 절점이 기판에 묶인다
    gap = next(c for c in m.checks if c.name == ("support_gap" if side == "front" else "mid_span_gap"))
    assert gap.passed
    assert sum(b.balls is not None for b in geo.blocks) == 1


def test_supports_rise_between_balls_until_they_touch():
    plan = package_balls(flat(BallArray(0.3, 0.8)))
    r = 1.0
    free = (0.8 - plan.side_mm) / 2.0
    between, on = plan.u0 + 0.4, plan.u0
    assert roller_sag(plan, on, r, -9.0, 9.0) == 0.0
    assert roller_sag(plan, between, r, -9.0, 9.0) == pytest.approx(r - math.sqrt(r * r - free * free))
    assert roller_sag(plan, between, 0.2, -9.0, 9.0) is None                              # 볼 사이로 빠지는 가는 원통
    st = setup()
    geo = build_geometry(flat(BallArray(0.3, 0.8)), st)
    top = next(j.center_z for j in geo.jigs if j.role == "support") + st.jig.support_radius_mm
    cols = plan.columns(-9.0, 9.0)
    d = max(np.abs(cols - st.jig.support_span_mm / 2).min() - plan.side_mm / 2, 0.0)
    assert top == pytest.approx(st.jig.support_radius_mm - math.sqrt(st.jig.support_radius_mm**2 - d * d))


def test_jig_touching_balls_is_cut_finer_than_a_ball():
    st, spec = setup(), MeshSpec(target_size_x_mm=0.5, target_size_y_mm=0.5)
    with_balls, plain = (mesh_hexa(build_geometry(p, st), spec) for p in (flat(), flat(None)))

    def cut(m, name: str) -> tuple[int, float]:                                           # (면 수, 가장 긴 변)
        seg = next(x for x in m.segment_sets if x.name == name).segments
        p = m.nodes[np.searchsorted(m.node_ids, seg)]
        return len(seg), float(np.linalg.norm(p - np.roll(p, 1, axis=1), axis=2).max())

    side = package_balls(flat()).side_mm
    assert cut(with_balls, "support_left_surface")[1] <= side + 1e-9 < cut(plain, "support_left_surface")[1]
    assert cut(with_balls, "punch_surface") == cut(plain, "punch_surface")               # 볼에 닿지 않는 지그는 그대로
    assert BALL_ARC_MAX == 128


# ---------------------------------------------------------------- 굽힘 덱·가상 솔버

def test_bend_deck_contacts_and_full_integration_balls(tmp_path):
    st = setup()
    _d, text = _deck(tmp_path, _sim_case(flat(), st), "balls")
    kinds = [ln for ln in text.splitlines() if ln.startswith("*CONTACT")]
    assert kinds == ["*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE"] * 2 + ["*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE",
                                                                    "*CONTACT_TIED_SURFACE_TO_SURFACE"]
    _d, text = _deck(tmp_path, _sim_case(flat(), setup(orientation="rear")), "rear")
    kinds = [ln for ln in text.splitlines() if ln.startswith("*CONTACT")]
    assert kinds.index("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE") == 2                     # 후면은 압자만 볼에 닿는다
    _d, text = _deck(tmp_path, _sim_case(flat(None), st), "plain")
    assert "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE" not in text


def test_reduced_layers_still_solve_the_balls_fully(tmp_path):
    sc = _sim_case(flat(), dataclasses.replace(setup(), pkg_element="one_point"))
    _d, text = _deck(tmp_path, sc, "reduced")
    lines = text.splitlines()
    at = lines.index("*SECTION_SOLID")
    rows = [ln.split() for ln in lines[at + 2:at + 5]]
    assert rows == [["1", "1", "0"], ["2", "1", "0"], ["3", "-1", "0"]]
    cards = {lines[i + 1]: lines[i + 3].split() for i, ln in enumerate(lines) if ln == "$# title"}
    assert (cards["ball"][1], cards["ball"][4]) == ("3", "0") and (cards["sub"][1], cards["sub"][4]) == ("1", "1")


def test_mock_bending_barely_counts_the_balls():
    from tests.fixtures.lsdyna_cases import BASE

    e, w = BASE["die.static_e"], 10.0
    want = _section_ei([(e, w, 0.2, 0.5), (BASE["emc.static_e"], w, 0.5, 0.9)])
    got = _bending_ei(_deck_payload(_sim_case(flat(), setup())))
    assert want < got < 1.1 * want < _bending_ei(_deck_payload(_sim_case(flat(None), setup())))


def test_estimate_counts_one_element_per_ball():
    pkg = flat()
    above = dataclasses.replace(pkg, balls=None, layers=pkg.layers[1:])
    size = (0.5, 0.5, 0.2, 2)
    assert estimate_package(pkg, *size).elements == estimate_package(above, *size).elements + package_balls(pkg).count


# ---------------------------------------------------------------- 소형충격

@pytest.mark.parametrize("load, side", [*COMBOS, ("direct", "front")])
def test_impact_ties_balls_to_board_and_package(load, side):
    mesh, _plan, asm, _spec = mesh_for(flat(), load, side)
    assert not [c.name for c in mesh.checks if not c.passed]
    n = package_balls(flat()).count
    sets = {s.name: s for s in mesh.segment_sets}
    assert len(sets["package_bottom"].segments) == n                                     # 볼 밑면이 PCB(충격면)에 붙는다
    slave = next(s for k, s in sets.items() if k.startswith("tied_") and k.endswith("_slave"))
    assert len(slave.segments) == n
    b = asm.blocks[0]
    assert b.balls is not None and abs(b.layer_n[1] - b.layer_n[0]) == pytest.approx(H)


def test_tip_on_the_balls_is_refused_with_the_way_out():
    with pytest.raises(MatfitError) as e:
        mesh_for(flat(), "direct", "rear")
    assert [i.path for i in e.value.issues] == ["chit.side"] and "볼층 등가(방향별)" in e.value.issues[0].message


def test_impact_deck_and_mock():
    b = standin_bundle(flat(), "compression", "front")
    text = chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid))
    assert [t for _k, _c, t in _contacts(text)][-1] == "matfit_block_pkg" or "matfit_block_" in _contacts(text)[-1][2]
    lines = text.splitlines()
    at = max(i for i, ln in enumerate(lines) if ln == "*SECTION_SOLID")
    assert [ln.split()[1] for ln in lines[at + 2:at + 4]] == ["1", "-1"]
    plain = standin_bundle(flat(None), "compression", "front")
    peak = [max(_respond(_deck_payload(sim_case(x), x.recipe)).curves[0][3]) for x in (b, plain)]
    assert 0 < peak[0] < peak[1]                                                         # 볼층은 꽉 찬 층보다 무르다


def test_side_is_the_square_with_the_same_volume():
    assert ball_side(0.3, 0.2) ** 2 * 0.2 == pytest.approx(math.pi * 0.3**3 / 6)


# ---------------------------------------------------------------- 계획 검사

def _compiled(root, solver_mode: str = "", keep: int = 1):
    """볼 배열 PKG로 만든 예시 계획의 (오류, 경고). `keep` = 앞에서부터 남길 단계 수(2단계는 간이 소형충격)."""
    import yaml

    from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
    from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
    from tests.fixtures.make_project import make_project, recipe_text

    fx = make_project(root, budgets=(4, 3), validation=False)
    app = fx.app()
    app.project_service.update_package(PackageSpec("pkg_a", 14.0, 4.0, flat().layers, balls=BallArray(0.3, 0.8)))
    catalog = FileProfileCatalog(fx.root)
    comp = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(fx.root))
    data = yaml.safe_load(recipe_text(budgets=(4, 3), validation=False))
    data["stages"] = data["stages"][:keep]
    try:
        comp.compile(load_recipe_text(json.dumps(data), "json"),
                     dataclasses.replace(catalog.execution("mock_test"), solver_mode=solver_mode), recipe_sha256="0" * 64)
    except MatfitError as e:
        return {i.path: i.message for i in e.issues}, {}
    return {}, {w.path: w.message for w in comp.warnings}


def test_plan_check_warns_on_gpu_dyna_and_refuses_other_tests(tmp_path):
    errors, warns = _compiled(tmp_path / "a")
    assert errors == {} and "execution_profile.solver_mode" not in warns
    assert "ELFORM -1" in _compiled(tmp_path / "b", "gpu")[1]["execution_profile.solver_mode"]
    errors, _ = _compiled(tmp_path / "c", keep=2)
    assert "3점·4점굽힘과 소형충격에서만" in errors["package.balls"]

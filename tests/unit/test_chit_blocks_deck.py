"""단계 16 PR B: 다단 블록 PKG CHIT 덱(블록 TIED)·Mock·컴파일 보조(계약 stage16b §4·§6·§7·§8-4~6)."""
from __future__ import annotations

import copy
import dataclasses
import json
import re

import pytest
from chit_block_helpers import COMBOS, deep, mid_map, side3, sim_case, standin_bundle, tower

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_spec import ChitBlock, RigRecipe
from ap_pkg_matfit.domain.geometry import BLOCK_BEND_TESTS_MSG, Block, Layer, PackageSpec, validate_setup
from ap_pkg_matfit.domain.hashing import canonical_json, to_jsonable
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.mock import _chit_block_ei, _deck_payload, _respond, mock_response


def _flat(pkg: PackageSpec) -> PackageSpec:
    """같은 층의 블록 없는 PKG(블록 첫 층은 접합): 블록 안 비접합 쌍이 같다."""
    first = {next(i for i, la in enumerate(pkg.layers) if la.block == k) for k in range(len(pkg.blocks))}
    layers = tuple(dataclasses.replace(la, block=0, bonded_to_below=la.bonded_to_below or i in first)
                   for i, la in enumerate(pkg.layers))
    return PackageSpec(pkg.package_id, pkg.length_mm, pkg.width_mm, layers)


def _contacts(text: str) -> list[tuple[str, int, str]]:
    """(키워드, cid, 제목) — 접촉 카드 순서대로."""
    lines = text.splitlines()
    out = []
    for i, ln in enumerate(lines):
        if ln.startswith("*CONTACT_"):
            row = lines[i + 2]
            out.append((ln, int(row[:10]), row[10:]))
    return out


def _set_ids(text: str, kw: str) -> list[int]:
    lines = text.splitlines()
    return [int(next(x for x in lines[i + 1:] if not x.startswith("$"))[:10]) for i, ln in enumerate(lines) if ln == kw]


# ---------------------------------------------------------------- 덱

@pytest.mark.parametrize("load, side", COMBOS)
def test_block_tied_after_groove_and_unbonded_same_cids_as_flat(load, side):
    pkg = deep()
    b = standin_bundle(pkg, load, side)
    f = standin_bundle(_flat(pkg), load, side)
    assert b.mesh.ok and f.mesh.ok, [c for c in b.mesh.checks if not c.passed]
    ids = b.recipe.ids
    assert ids.contact == f.recipe.ids.contact
    text = chit_deck.model_text(b.recipe, b.mesh, mid_map(ids.mid))
    flat = chit_deck.model_text(f.recipe, f.mesh, mid_map(f.recipe.ids.mid))
    got, ref = _contacts(text), _contacts(flat)
    g = 1 if (load, side) == ("compression", "rear") else 0
    n_unbonded = 1                                       # mid_die/mid_emc만(블록 첫 층 bonded=False는 무시)
    assert len(got) == 4 + n_unbonded + g + (len(pkg.blocks) - 1)
    assert got[:len(ref)] == ref                         # k0..k3·비접합·홈 cid·제목이 블록 없는 덱과 같다
    assert [t for _, _, t in got if t.startswith("matfit_layer_")] == ["matfit_layer_mid_die_mid_emc"]
    tied = got[len(ref):]
    assert [t for _, _, t in tied] == ["matfit_block_mid", "matfit_block_cap"]
    assert [c for _, c, _ in got] == [ids.contact + k for k in range(len(got))]
    assert all(kw == "*CONTACT_TIED_SURFACE_TO_SURFACE_ID" for kw, _, _ in tied)
    # 블록 TIED 카드: ssid = slave, msid = master 세그먼트 세트, sstyp = mstyp = 0, 마찰 0
    sets = {s.name: s.set_id for s in b.mesh.segment_sets}
    lines = text.splitlines()
    for name in ("mid", "cap"):
        i = next(k for k, ln in enumerate(lines) if ln.endswith(f"matfit_block_{name}"))
        row = [int(lines[i + 2][k:k + 10]) for k in range(0, 40, 10)]
        assert row == [sets[f"tied_{name}_slave"], sets[f"tied_{name}_master"], 0, 0]
        assert float(lines[i + 4][:10]) == 0.0 and float(lines[i + 4][10:20]) == 0.0
    assert text.rindex("matfit_block_cap") > max(text.rindex(t) for _, _, t in ref)
    assert text.rstrip().endswith("*END")
    # 80자, 세트 ID는 같은 종류 안에서 중복 없음
    assert all(len(ln) <= 80 and "\t" not in ln for ln in lines)
    for kw in ("*SET_SEGMENT", "*SET_PART_LIST"):
        sids = _set_ids(text, kw)
        assert len(sids) == len(set(sids)), kw
    assert {ids.set + 10, ids.set + 11, ids.set + 12, ids.set + 13} <= set(_set_ids(text, "*SET_SEGMENT"))


@pytest.mark.parametrize("load, side", COMBOS)
def test_block_output_mapping_same_as_flat(load, side):
    b = standin_bundle(tower(), load, side)
    f = standin_bundle(_flat(tower()), load, side)
    mb = chit_deck.output_mapping(sim_case(b), b.recipe)
    mf = chit_deck.output_mapping(sim_case(f), f.recipe)
    assert mb.channels[0] == mf.channels[0]              # 하중 채널(rcforc cid) 그대로
    db, df = mb.channels[1], mf.channels[1]
    assert (db.channel, db.source, db.component, db.sign) == (df.channel, df.source, df.component, df.sign)
    tip = next(s for s in b.mesh.node_sets if s.name == "tip_history").node_ids[0]
    assert db.entity_id == int(tip) and mb.curves == mf.curves


def test_sensor_section_mapping_unchanged_for_blocks():
    b = standin_bundle(tower(), "bending", "rear", legacy_force=False)
    f = standin_bundle(_flat(tower()), "bending", "rear", legacy_force=False)
    assert chit_deck.output_mapping(sim_case(b), b.recipe).channels[0] == \
        chit_deck.output_mapping(sim_case(f), f.recipe).channels[0]
    text = chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid))
    assert "*DATABASE_CROSS_SECTION_PLANE_ID" in text and "matfit_block_top" in text


def test_unbonded_pairs_within_block_only():
    b = standin_bundle(deep(), "compression", "front")
    lay = chit_deck._Parts(b.recipe, b.mesh)        # noqa: SLF001
    assert [(lo.name, hi.name) for lo, hi in lay.unbonded_pairs()] == [("mid_die", "mid_emc")]
    f = standin_bundle(_flat(deep()), "compression", "front")
    assert [(lo.name, hi.name) for lo, hi in chit_deck._Parts(f.recipe, f.mesh).unbonded_pairs()] == \
        [("mid_die", "mid_emc")]                    # noqa: SLF001


# ---------------------------------------------------------------- 레시피 JSON 왕복

def test_block_recipe_json_roundtrip_keeps_blocks():
    b = standin_bundle(side3(), "compression", "front")
    data = json.loads(canonical_json(b.recipe))
    assert [x["name"] for x in data["package"]["blocks"]] == ["base", "left", "right"]
    back: RigRecipe = decode(RigRecipe, data)
    assert back == b.recipe
    assert back.package.blocks == side3().blocks and [la.block for la in back.package.layers] == [0, 1, 2]


# ---------------------------------------------------------------- Mock

def _peak(d: dict) -> float:
    return max(next(y for n, _, _, y in _respond(d).curves if n == "force_time"))


@pytest.mark.parametrize("load", ["compression", "bending"])
def test_mock_single_block_equals_flat(load):
    one = PackageSpec("pkg_pop", 6.0, 6.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")),
                      blocks=(Block("base", 6.0, 6.0),))
    b = standin_bundle(one, load, "front")
    f = standin_bundle(_flat(one), load, "front")
    cb = mock_response(sim_case(b), b.recipe).curves
    cf = mock_response(sim_case(f), f.recipe).curves
    for (nb, _, xb, yb), (nf, _, xf, yf) in zip(cb, cf):
        assert nb == nf
        assert xb == pytest.approx(xf, rel=1e-9) and yb == pytest.approx(yf, rel=1e-9)


def test_mock_compression_stiffness_lower_on_taller_stack():
    """전면 압축: 위 블록 위 타점(경로 top → base)이 바닥 블록만 지나는 타점보다 강성이 작다(같은 접촉 재료 emc)."""
    b = standin_bundle(tower(), "compression", "front")
    d = _deck_payload(sim_case(b), b.recipe)
    d["chit"]["asm"]["tip"]["diameter"] = 2.0            # r = 1: 위 블록 밖 타점에서 원판에 위 블록이 들지 않게
    on_top = copy.deepcopy(d)
    off_top = copy.deepcopy(d)
    off_top["chit"]["asm"]["tip"]["center_a"] = -5.0     # 위 블록 a = [−2, 4] 밖, 바닥 블록 안
    assert _peak(on_top) < _peak(off_top)


def test_mock_sibling_boundary_width_counted_once():
    """굽힘: 팁 축이 맞닿은 형제 경계(a = 0)면 EI = (EI(왼쪽 단면) + EI(오른쪽 단면)) / 2."""
    e_die, e_emc = 1.3e5, 2.0e4
    blocks = [ChitBlock("base", 0, -1, -7.0, 7.0, -7.0, 7.0, 0, (1.0, 1.2)),
              ChitBlock("left", 1, 0, -5.0, 0.0, -3.0, 3.0, 1, (1.2, 1.5)),
              ChitBlock("right", 2, 0, 0.0, 5.0, -3.0, 3.0, 2, (1.2, 1.6))]
    layers = [{"material": "die"}, {"material": "emc"}, {"material": "die"}]
    d = {"material": {"materials": [{"material": "die", "fields": {"e": e_die}},
                                    {"material": "emc", "fields": {"e": e_emc}}]}}

    def sec(rects):
        ea = sum(e * w * (z1 - z0) for e, w, z0, z1 in rects)
        zn = sum(e * w * (z1 - z0) * (z0 + z1) / 2 for e, w, z0, z1 in rects) / ea
        return sum(e * (w * (z1 - z0) ** 3 / 12 + w * (z1 - z0) * ((z0 + z1) / 2 - zn) ** 2) for e, w, z0, z1 in rects)

    base = [(e_die, 14.0, 1.0, 1.2)]
    left, right = [(e_emc, 6.0, 1.2, 1.5)], [(e_die, 6.0, 1.2, 1.6)]
    got = _chit_block_ei(d, blocks, layers, 0.0)
    assert got == pytest.approx((sec(base + left) + sec(base + right)) / 2, rel=1e-12)
    assert got != pytest.approx(sec(base + left + right), rel=1e-3)
    assert _chit_block_ei(d, blocks, layers, -2.0) == pytest.approx(sec(base + left), rel=1e-12)
    # 후면(n이 바깥쪽으로 감소)도 같은 값
    rear = [dataclasses.replace(b, layer_n=tuple(-v for v in b.layer_n)) for b in blocks]
    assert _chit_block_ei(d, rear, layers, 0.0) == pytest.approx(got, rel=1e-12)


@pytest.mark.parametrize("load, side", COMBOS)
def test_mock_block_curves_finite(load, side):
    b = standin_bundle(side3(), load, side)
    for _n, _k, x, y in mock_response(sim_case(b), b.recipe).curves:
        assert all(v == v and abs(v) < 1e12 for v in (*x, *y)) and max(y) > 0


# ---------------------------------------------------------------- 간이 충격 거절 유지

def test_compact_impact_still_rejects_block_packages():
    from conftest import PLUGINS, make_case
    cls, _prof, _load = PLUGINS["impact.compact@1"]
    setup = cls().setup(make_case("impact.compact@1"))
    issues = validate_setup(tower(), setup)
    assert any(i.path == "package.blocks" and BLOCK_BEND_TESTS_MSG in i.message for i in issues)
    assert "3점·4점굽힘과 CHIT 충격에서만 지원" in BLOCK_BEND_TESTS_MSG



def test_compiler_rejects_block_package_for_compact_impact(tmp_path):
    """컴파일: 간이 충격 케이스는 블록 PKG 거절 유지(새 문구), 굽힘 케이스는 이 거절에 걸리지 않는다."""
    import yaml

    from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
    from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
    from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
    from tests.fixtures.make_project import make_project, recipe_text

    fx = make_project(tmp_path, budgets=(4, 3))
    app = fx.app()
    app.project_service.update_package(PackageSpec("pkg_a", 14.0, 2.0, (
        Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"), Layer("top", 0.2, "emc", block=1)),
        blocks=(Block("base", 14.0, 2.0), Block("top", 4.0, 1.0, 0))))
    catalog = FileProfileCatalog(fx.root)
    comp = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(fx.root))
    spec = load_recipe_text(json.dumps(yaml.safe_load(recipe_text(budgets=(4, 3)))), "json")
    with pytest.raises(MatfitError) as e:
        comp.compile(spec, catalog.execution("mock_test"), recipe_sha256="0" * 64)
    assert e.value.code == ErrorCode.INVALID_INPUT
    msgs = [i.message for i in e.value.issues if i.path == "package.blocks"]
    assert msgs and all(BLOCK_BEND_TESTS_MSG in m and "impact.compact@1" in m for m in msgs)

def test_recipe_keyword_titles_fit_name_limit():
    """블록 이름 최대 32자에서도 제목 줄이 80자 안."""
    long = "b" * 32
    pkg = dataclasses.replace(tower(), blocks=(tower().blocks[0], dataclasses.replace(tower().blocks[1], name=long)))
    b = standin_bundle(pkg, "compression", "front")
    text = chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid))
    assert re.search(rf"^\s*\d+matfit_block_{long}$", text, re.M)
    assert all(len(ln) <= 80 for ln in text.splitlines())
    assert to_jsonable(b.asm)["blocks"][1]["name"] == long

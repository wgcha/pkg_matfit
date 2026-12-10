"""P2(단계 7): 충격체 재질 — 덱(강체 golden 불변·변형체 키워드), nodout 판독, Mock 직렬 스프링."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, RawResultRef, SimulationCase
from ap_pkg_matfit.domain.geometry import build_geometry
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import mesh_hexa
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna import deck as D
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader, parse_nodout
from ap_pkg_matfit.infrastructure.solvers.mock import mock_response
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from tests.fixtures.lsdyna_cases import BASE, SMALL_SPEC, card_ctx, small_case, small_pkg

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna"
GOLDEN_URETHANE = FIX / "impact_urethane_small.k"
LOAD = (("end_time", 0.001), ("mass", 1e-4), ("velocity", 1000.0))


def _case(impactor: ImpactorSpec | None, overrides=()) -> SimulationCase:
    spec = CaseSpec("c1", "s1", "impact.compact@1", "jig.impact.std@1", "front", None, "fit", LOAD,
                    jig_overrides=overrides, impactor=impactor)
    setup = CompactImpact().setup(spec)
    geo = build_geometry(small_pkg(), setup)
    mesh = mesh_hexa(geo, SMALL_SPEC)
    state = PlasticErosion().resolve(ParameterSet.of(BASE))
    return SimulationCase("job.c1", spec, setup, geo, mesh, state, card_ctx())


def _build(tmp_path, case: SimulationCase, target: str = "d"):
    files = LocalProjectFiles(tmp_path)
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request,
                                                                  WorkspaceRef(target))
    return deck, (tmp_path / deck.includes[0].path).read_text(encoding="utf-8")


def _section(text: str, kw: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index(kw) + 1
    out = []
    while not lines[i].startswith("*"):
        if not lines[i].startswith("$"):
            out.append(lines[i])
        i += 1
    return out


def test_rigid_and_none_match_existing_deck(tmp_path):
    _, base = _build(tmp_path, small_case("impact.compact@1"), "base")
    for i, imp in enumerate((None, ImpactorSpec(), ImpactorSpec("rigid", hourglass=True))):
        deck, text = _build(tmp_path, _case(imp), f"r{i}")
        assert text == base
        assert deck.output_mapping.channels[1].source == "rbdout"
        meta = json.loads((tmp_path / f"r{i}" / "deck_meta.json").read_text(encoding="utf-8"))
        assert "impactor" in meta


def test_urethane_hourglass_velocity_nodout(tmp_path):
    case = _case(ImpactorSpec("urethane"))
    deck, text = _build(tmp_path, case)
    lines = text.splitlines()
    assert all(len(ln) <= 80 and "\t" not in ln for ln in lines)
    assert text.encode("utf-8") == GOLDEN_URETHANE.read_bytes()
    hg = _section(text, "*HOURGLASS")
    assert [int(hg[0][:10]), int(hg[0][10:20]), float(hg[0][20:30])] == [1, 6, 0.1]
    parts = _section(text, "*PART")
    imp_row = next(ln for ln in parts if ln[:10].strip() == "103")
    assert int(imp_row[40:50]) == 1   # hgid
    assert all(int(ln[40:50]) == 0 for ln in parts if ln[:10].strip().isdigit() and ln[:10].strip() != "103")
    assert "*INITIAL_VELOCITY_RIGID_BODY" not in text
    ivg = _section(text, "*INITIAL_VELOCITY_GENERATION")
    assert int(ivg[0][:10]) == 103 and int(ivg[0][10:20]) == 2 and float(ivg[0][50:60]) == -1000.0
    el = _section(text, "*MAT_ELASTIC")
    assert int(el[0][:10]) == 1003 and float(el[0][20:30]) == 25.0 and float(el[0][30:40]) == 0.49
    assert len(_section(text, "*MAT_RIGID")) == 2 * 3   # 지지 2개만 강체(3줄씩)
    nid = D.impactor_top_node(case)
    assert int(_section(text, "*DATABASE_HISTORY_NODE")[0][:10]) == nid
    assert "*DATABASE_NODOUT" in text
    ch = deck.output_mapping.channels[1]
    assert ch == ChannelMap("impactor_displacement", "nodout", nid, "z", -1.0)
    meta = json.loads((tmp_path / "d" / "deck_meta.json").read_text(encoding="utf-8"))
    assert meta["impactor"]["material"] == "urethane"


def test_top_node_is_top_center_of_impactor(tmp_path):
    case = _case(ImpactorSpec("steel"))
    nid = D.impactor_top_node(case)
    i = int(np.nonzero(case.mesh.node_ids == nid)[0][0])
    pid = next(p.part_id for p in case.mesh.parts if p.jig_name == "impactor")
    used = np.unique(case.mesh.elements[case.mesh.element_part_ids == pid])
    zs = case.mesh.nodes[np.isin(case.mesh.node_ids, used), 2]
    assert case.mesh.nodes[i, 2] == pytest.approx(zs.max())
    assert case.mesh.nodes[i, 1] == pytest.approx(1.0)   # 폭 2 mm 중앙


def test_steel_no_hourglass_custom_values(tmp_path):
    _, text = _build(tmp_path, _case(ImpactorSpec("steel")), "s")
    assert "*HOURGLASS" not in text and "*MAT_ELASTIC" in text
    el = _section(text, "*MAT_ELASTIC")
    assert float(el[0][20:30]) == 2.1e5 and float(el[0][30:40]) == 0.3
    _, text = _build(tmp_path, _case(ImpactorSpec("custom", e_mpa=1234.0, nu=0.25, hourglass=True)), "c")
    el = _section(text, "*MAT_ELASTIC")
    assert float(el[0][20:30]) == 1234.0 and float(el[0][30:40]) == 0.25 and "*HOURGLASS" in text
    _, text = _build(tmp_path, _case(ImpactorSpec("urethane", hourglass=False)), "u")
    assert "*HOURGLASS" not in text


def test_mass_equals_density_times_volume():
    case = _case(ImpactorSpec("aluminum"))
    ro = D.impactor_density(case)
    pid = next(p.part_id for p in case.mesh.parts if p.jig_name == "impactor")
    idx = D._part_node_index(case.mesh, pid)
    vol = float(D._hexa_volumes(np.asarray(case.mesh.nodes), idx).sum())
    assert ro * vol == pytest.approx(1e-4, rel=1e-9)


def test_impactor_radius_override_changes_geometry(tmp_path):
    case = _case(ImpactorSpec("steel"), overrides=(("punch_radius_mm", 2.0),))
    imp = next(j for j in case.geometry.jigs if j.name == "impactor")
    assert imp.radius == 2.0 and case.setup.jig.punch_radius_mm == 2.0
    _, text = _build(tmp_path, case)
    assert all(len(ln) <= 80 for ln in text.splitlines())


def test_parse_nodout_fixture_and_reader(tmp_path):
    data = parse_nodout((FIX / "nodout").read_text(encoding="utf-8"))
    assert sorted(data) == [17, 205]
    arr = data[205]
    assert arr.shape == (5, 4)
    assert arr[:, 0].tolist() == [0.0, 2.5e-4, 5.0e-4, 7.5e-4, 1.0e-3]
    assert arr[-1, 3] == pytest.approx(-1.0)
    assert data[17][2, 3] == pytest.approx(-0.123)   # 붙은 고정 폭 숫자
    wd = tmp_path / "job"
    wd.mkdir()
    (wd / "nodout").write_bytes((FIX / "nodout").read_bytes())
    lines = []
    for k in range(5):
        t = 2.5e-4 * k
        lines.append(f"  master    1 time {t:12.5E} x {0.0:12.5E} y {0.0:12.5E} z {-10.0 * k:12.5E}")
    (wd / "rcforc").write_text("\n".join(lines) + "\n", encoding="utf-8")
    mapping = OutputMapping(
        (ChannelMap("contact_force", "rcforc", 1, "z", -1.0),
         ChannelMap("impactor_displacement", "nodout", 205, "z", -1.0)),
        (("force_time", "time", "contact_force"),
         ("force_displacement", "impactor_displacement", "contact_force")))
    res = LsDynaResultReader(LocalProjectFiles(tmp_path)).read(
        RawResultRef("x.s.c0001.c1", WorkspaceRef("job"), ()), mapping)
    fd = dict(res.curves)["force_displacement"]
    assert fd.x[-1] == pytest.approx(1.0) and fd.y[-1] == pytest.approx(40.0)


def test_mock_series_spring_only_for_deformable():
    base = mock_response(small_case("impact.compact@1"))
    rigid = mock_response(_case(ImpactorSpec("rigid")))
    none = mock_response(_case(None))
    assert base.curves == none.curves
    assert dict((c[0], c[3]) for c in rigid.curves) == dict((c[0], c[3]) for c in base.curves)
    soft = mock_response(_case(ImpactorSpec("urethane")))
    peak = lambda p: max(dict((c[0], c[3]) for c in p.curves)["force_time"])  # noqa: E731
    assert peak(soft) < peak(base)
    steel = mock_response(_case(ImpactorSpec("steel")))
    assert peak(soft) < peak(steel) <= peak(base)

"""이슈 #24: CHIT 하중 = 센서 파트만 자른 단면력(secforc).

- 시험기 원본 `*DATABASE_CROSS_SECTION_PLANE_ID` 판독, 기본 인터페이스 = 센서 단면
- model.k: 센서 파트 하나만 담은 파트 세트 + 단면 평면, case.k: `*DATABASE_SECFORC`
- 판독: binout `/secforc`, 압축 하중이 양(+)
- 옛 하중 채널(rig 접촉 rcforc)의 인터페이스 해시는 그대로
"""
from __future__ import annotations

import dataclasses
import json

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, RawResultRef
from ap_pkg_matfit.application.rig_service import RigRecord, apply_roles, default_interface, section_force
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, RigInterface, suggest_roles
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import read_rig
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import binout_secforc, read_lsda
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader
from tests.fixtures.lsda_writer import lsda_bytes
from tests.unit.test_lsdyna_chit_deck import STANDIN, _case, _kw_lines, _mid_map, _recipe

SENSOR = 6534840
PLANE = (-37.13, 39.9987, 40.2672, -36.13, 39.9987, 40.2672, -37.13, 41.9987, 43.2672)


@pytest.fixture(scope="module")
def sb():
    return _recipe(axis_force=None)          # 기본 인터페이스 = 센서 단면


def test_rig_cross_section_is_read():
    m = read_rig(STANDIN.read_bytes(), "rig.k").model
    assert [(c.csid, c.psid, c.plane) for c in m.cross_sections] == [(1, 7, PLANE)]
    assert next(s for s in m.sets if s.sid == 7).members == (SENSOR,)


def test_default_interface_uses_sensor_section():
    m = read_rig(STANDIN.read_bytes(), "rig.k").model
    f = default_interface(m, suggest_roles(m.parts)).force
    assert f == ForceChannelSpec("section", SENSOR, "x", 1.0, PLANE)
    # 원본 단면이 센서를 담지 않으면 평면을 비운다(덱이 센서 bbox로 정함)
    other = dataclasses.replace(m, cross_sections=tuple(dataclasses.replace(c, psid=9) for c in m.cross_sections))
    assert section_force(other, SENSOR, "x").section_plane == ()


def test_legacy_force_hash_unchanged():
    """section_plane은 OMIT_DEFAULT: 옛 rcforc 채널의 인터페이스 해시가 전환 전과 같다."""
    itf = RigInterface("-x", 10011, (1.0, 2.0, 3.0), ForceChannelSpec("rig", 109, "x", 1.0))
    assert content_hash(itf) == "724be7809b735296b6880eeb0bdb30460aa4b6cc8883e1c44a43e75619879683"


def test_model_has_sensor_only_section(sb):
    r = sb.recipe
    text = chit_deck.model_text(r, sb.mesh, _mid_map(r.ids.mid))
    lines = text.splitlines()
    i = lines.index("$# sensor_section")
    sid = int(lines[i + 2][:10])
    assert sid == r.ids.set + chit_deck.SET_SECTION_PARTS
    assert [int(lines[i + 4][k:k + 10]) for k in range(0, len(lines[i + 4]), 10)] == [SENSOR]
    rows = _kw_lines(text, "*DATABASE_CROSS_SECTION_PLANE_ID")
    assert int(rows[0][:10]) == chit_deck.SECTION_CSID
    card1 = [float(rows[1][k:k + 10]) for k in range(0, 70, 10)]
    assert card1 == [sid, *PLANE[:6]]
    assert [float(rows[2][k:k + 10]) for k in range(0, 30, 10)] == list(PLANE[6:])
    assert all(len(ln) <= 80 for ln in lines)
    # 다른 생성 세트 ID와 겹치지 않는다
    sids = [int(lines[j + 3][:10]) for j, ln in enumerate(lines) if ln in ("*SET_PART_LIST", "*SET_SEGMENT")]
    assert len(sids) == len(set(sids))


def test_case_requests_secforc_and_mapping(sb):
    c = _case(sb)
    case = chit_deck.case_text(c, sb.recipe, c.setup.output_request)
    assert "*DATABASE_SECFORC" in case
    force = chit_deck.output_mapping(c, sb.recipe).channels[0]
    assert (force.source, force.entity_id, force.component, force.sign) == ("secforc", 1, "x", -1.0)


def test_legacy_recipe_has_no_section():
    b = _recipe()
    c = _case(b)
    assert "CROSS_SECTION" not in chit_deck.model_text(b.recipe, b.mesh, _mid_map(b.recipe.ids.mid))
    assert "*DATABASE_SECFORC" not in chit_deck.case_text(c, b.recipe, c.setup.output_request)
    assert chit_deck.output_mapping(c, b.recipe).channels[0].source == "rcforc"


def test_default_plane_from_sensor_bbox(sb):
    r = sb.recipe
    force = dataclasses.replace(r.rig.interface.force, section_plane=())
    r2 = dataclasses.replace(r, rig=dataclasses.replace(r.rig, interface=dataclasses.replace(r.rig.interface,
                                                                                            force=force)))
    p = chit_deck.section_plane(r2)
    part = next(q for q in r.rig_parts if q.pid == SENSOR)
    c = 0.5 * (np.asarray(part.bbox.lo) + np.asarray(part.bbox.hi))
    assert np.allclose(p[0:3], c) and np.allclose(np.asarray(p[3:6]) - c, (1.0, 0.0, 0.0))
    assert chit_deck.section_sign(r2) == -1.0


def test_secforc_read_from_binout_compression_positive(tmp_path):
    t = [0.0, 1e-6, 2e-6]
    tree = {"/secforc/metadata/ids": [1]}
    for k, (tk, fx) in enumerate(zip(t, (0.0, -10.0, -20.0)), 1):
        d = f"/secforc/d{k:06d}/"
        tree.update({d + "time": [tk], d + "x_force": [fx], d + "y_force": [0.5], d + "z_force": [0.0]})
    blob = lsda_bytes(tree)
    assert binout_secforc(read_lsda([blob]))[1][:, 1].tolist() == [0.0, -10.0, -20.0]
    wd = tmp_path / "job"
    wd.mkdir()
    (wd / "binout0000").write_bytes(blob)
    (wd / "deck_meta.json").write_text(json.dumps({"end_time_s": 2e-6}), encoding="utf-8")
    m = OutputMapping((ChannelMap("contact_force", "secforc", 1, "x", -1.0),), (("force_time", "time", "contact_force"),))
    res = LsDynaResultReader(LocalProjectFiles(tmp_path)).read(RawResultRef("r.s.c0001.a", WorkspaceRef("job"), ()), m)
    assert res.curve("force_time").y.tolist() == [0.0, 10.0, 20.0]


def test_dropping_sensor_falls_back():
    m = read_rig(STANDIN.read_bytes(), "rig.k").model
    roles = suggest_roles(m.parts)
    rec = RigRecord(dataclasses.replace(m, rig_id="r"), RigConfig("r", m.sha256, roles, default_interface(m, roles)),
                    None)  # type: ignore[arg-type]
    cfg = apply_roles(rec, {SENSOR: "drop"})
    assert cfg.interface.force.contact == "tip"

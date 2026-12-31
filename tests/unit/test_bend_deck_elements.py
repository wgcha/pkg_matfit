"""굽힘 LS-DYNA 덱의 요소·접촉 카드(계약 bend-deck-elements): GPU 덱(예전 카드) 대비 달라진 줄을 하나하나 본다. 치수는 예시 값이다."""
from __future__ import annotations

import dataclasses
import difflib
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, RawResultRef
from ap_pkg_matfit.domain.energy_check import FLAG_NOTES, KINETIC_FLAG
from ap_pkg_matfit.domain.pkg_mesh import DEFAULT_PKG_ELEMENT, PKG_ELEMENT_LABELS
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder, punch_kinetic
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
from tests.fixtures import legacy_bend as LB
from tests.fixtures.lsdyna_cases import small_case

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna"
BEND = OutputMapping((ChannelMap("punch_force", "rcforc", 3, "z", -1.0), ChannelMap("punch_displacement", "rbdout", 103, "z", -1.0)),
                     (("force_displacement", "punch_displacement", "punch_force"),))
AUTO = "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE"
ONE_WAY = "*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE"
HG_CARD = [1, 6, 0.1, 0, 1.5, 0.06, 0.1, 0.1]
ABC = [[1, 0.1, 0, 1.025, 2, 2, 0, 1], [0] * 8, [1, 1, 0, 0]]


def _build(tmp_path, case, target, gpu=False):
    deck = LsDynaDeckBuilder(LocalProjectFiles(tmp_path), Mat024ErosionEncoder(), gpu).build(
        case, case.setup.output_request, WorkspaceRef(target))
    text = (tmp_path / deck.includes[0].path).read_text(encoding="utf-8")
    return deck, text, json.loads((tmp_path / target / "deck_meta.json").read_text(encoding="utf-8"))


def _with(case, element):
    return dataclasses.replace(case, setup=dataclasses.replace(case.setup, pkg_element=element))


def _cards(text, kw):
    """키워드 묶음마다 숫자 칸(주석 줄 제외)."""
    out, on = [], False
    for ln in text.splitlines():
        if ln.startswith("*"):
            on = ln == kw
            if on:
                out.append([])
        elif on and not ln.startswith("$"):
            out[-1].append([float(ln[i:i + 10]) for i in range(0, len(ln.rstrip()), 10)])
    return out


def _parts(text):
    """{pid: (secid, hgid)}"""
    out, lines = {}, text.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("$#") and ln.split()[-1] == "tmid":
            v = [int(lines[i + 1][k:k + 10]) for k in range(0, 80, 10)]
            out[v[0]] = (v[1], v[4])
    return out


@pytest.mark.parametrize("test_id", ["bending.3point@1", "bending.4point@1"])
def test_default_deck_is_full_integration_with_one_way_abc(tmp_path, test_id):
    case = small_case(test_id)
    assert DEFAULT_PKG_ELEMENT == "full" == case.setup.pkg_element
    old_deck, old, old_meta = _build(tmp_path, case, "gpu", gpu=True)
    deck, new, meta = _build(tmp_path, case, "dyna")
    n = len(case.geometry.jigs)
    assert old.count(AUTO) == n and ONE_WAY not in old
    assert new.count(ONE_WAY) == n and AUTO not in new
    for before, after in zip(_cards(old, AUTO), _cards(new, ONE_WAY)):
        assert after[:3] == before and after[3:] == ABC              # 앞의 세 카드(slave = 지그, 마찰)는 그대로
    assert _cards(new, "*SECTION_SOLID") == [[[1, -1, 0], [2, 1, 0]]]
    assert "*HOURGLASS" not in new and {hg for _s, hg in _parts(new).values()} == {0}
    assert _cards(new, "*CONTROL_ENERGY") == [[[2, 2, 2, 2]]] and _cards(new, "*DATABASE_GLSTAT") == _cards(new, "*DATABASE_RCFORC")
    # 그 밖의 줄은 하나도 다르지 않다
    gone = [ln[2:] for ln in difflib.ndiff(old.splitlines(), new.splitlines()) if ln.startswith("- ")]
    assert gone.count(AUTO) == n and len(gone) == n + 1
    assert deck.output_mapping == old_deck.output_mapping
    assert "static_check" in meta and "static_check" not in old_meta
    assert all(len(ln) <= 80 for ln in new.splitlines())


def test_one_point_choice_puts_stiffness_hourglass_on_layers(tmp_path):
    case = small_case()
    text = _build(tmp_path, _with(case, "one_point"), "one")[1]
    assert _cards(text, "*SECTION_SOLID") == [[[1, 1, 0], [2, 1, 0]]] and _cards(text, "*HOURGLASS") == [[HG_CARD]]
    assert _parts(text) == {1: (1, 1), 2: (1, 1), 101: (2, 0), 102: (2, 0), 103: (2, 0)}      # 강체 지그는 필요 없다
    assert text.count(ONE_WAY) == 3


@pytest.mark.parametrize("element,layer", [("full", 0), ("one_point", 1)])
def test_elastic_jigs_stay_one_point_with_hourglass_control(tmp_path, element, layer):
    case = _with(LB.sim_case(LB.configs()["3pt_offset_steel_rear"]), element)
    text = _build(tmp_path, case, "elastic")[1]
    parts = _parts(text)
    assert {hg for sec, hg in parts.values() if sec == 1} == {layer}
    assert {hg for sec, hg in parts.values() if sec == 2} == {1} and _cards(text, "*HOURGLASS") == [[HG_CARD]]


def test_gpu_deck_ignores_the_choice_and_shared_model_is_not_mixed(tmp_path):
    case = small_case()
    gpu = [_build(tmp_path, _with(case, e), f"runs/r1/jobs/{e}/attempt-0001", gpu=True) for e in PKG_ELEMENT_LABELS]
    assert gpu[0][1] == gpu[1][1]
    dyna = _build(tmp_path, case, "runs/r1/jobs/d/attempt-0001")
    # 같은 실행에서 GPU 후보와 LS-DYNA 검증이 model.k를 나눠 쓰지 않는다
    assert len({d[0].includes[0].path for d in (gpu[0], gpu[1], dyna)}) == 3
    assert (tmp_path / gpu[0][0].includes[0].path).read_text(encoding="utf-8") == gpu[0][1] != dyna[1]


def test_impact_deck_is_unchanged_and_refuses_the_choice(tmp_path):
    case = small_case("impact.compact@1")
    assert _build(tmp_path, case, "a")[1] == _build(tmp_path, case, "b", gpu=True)[1]
    for test_id, plugin, element, want in (("bending.3point@1", ThreePointBending, "other", ["pkg_element"]),
                                           ("bending.3point@1", ThreePointBending, "one_point", []),
                                           ("bending.4point@1", FourPointBending, "one_point", []),
                                           ("impact.compact@1", CompactImpact, "one_point", ["pkg_element"])):
        spec = dataclasses.replace(small_case(test_id).case, pkg_element=element)
        assert [i.path for i in plugin().validate(spec)] == want


# ------------------------------------------------------------ 하중 속도 점검
def _flags(tmp_path, rows, static=True):
    """가짜 rcforc·rbdout(끝 시각 0.01 s)에 만든 glstat(시각, 운동, 내부 에너지)을 얹어 읽은 표시."""
    wd = tmp_path / "job"
    wd.mkdir(exist_ok=True)
    for f in ("rcforc", "rbdout"):
        shutil.copy(FIX / f, wd / f)
    meta = {"end_time_s": 0.01} | ({"static_check": {"start_s": 0.001, "carried_mj": 2.0}} if static else {})
    (wd / "deck_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    if rows:
        (wd / "glstat").write_text("".join(
            f" time........................... {t:12.5E}\n kinetic energy................. {k:12.5E}\n"
            f" internal energy................ {e:12.5E}\n hourglass energy .............. {0.0:12.5E}\n" for t, k, e in rows),
            encoding="utf-8")
    raw = RawResultRef("r.s.c0001.case_a", WorkspaceRef("job"), ())
    res = LsDynaResultReader(LocalProjectFiles(tmp_path)).read(raw, BEND)
    assert res.termination == "normal" and res.curve("force_displacement").y.tolist()[-1] == 40.0
    return res.quality_flags


def test_too_fast_loading_is_marked_after_removing_the_punch(tmp_path):
    slow = [(0.0, 2.0, 0.0), (0.0005, 3.0, 1.0), (0.005, 2.9, 20.0), (0.01, 2.9, 100.0)]       # 압자 2 mJ를 빼면 0.9 / 20
    assert _flags(tmp_path, slow) == ()
    assert _flags(tmp_path, [*slow[:2], (0.005, 3.2, 20.0), slow[3]]) == (KINETIC_FLAG,)
    assert "속도를 낮추거나" in FLAG_NOTES[KINETIC_FLAG]


def test_no_energy_record_or_older_deck_reads_as_before(tmp_path):
    assert _flags(tmp_path, []) == ()
    assert _flags(tmp_path, [(0.0, 0.0, 0.0), (0.01, 90.0, 100.0)], static=False) == ()


@pytest.mark.parametrize("name", ["3pt_small_default_front", "3pt_offset_steel_rear", "3pt_unbonded3_rear_alu", "4pt_default_front"])
def test_carried_energy_is_the_punch_only(tmp_path, name):
    """끌려가는 압자의 운동 에너지 = ½·밀도·부피·v². 부피는 반원 셸(두께 = 반지름의 20 %)의 넓이 × 축 길이."""
    case = LB.sim_case(LB.configs()[name])
    ro = {"rigid": 7.85e-9, "steel": 7.85e-9, "aluminum": 2.7e-9}
    want = sum(0.5 * ro[j.material] * 0.5 * np.pi * j.radius ** 2 * (1 - 0.8 ** 2) * (j.y_max - j.y_min) * 100.0 ** 2
               for j in case.geometry.jigs if j.role == "punch")
    assert punch_kinetic(case) == pytest.approx(want, rel=0.02)
    meta = _build(tmp_path, case, "d")[2]["static_check"]
    assert meta["carried_mj"] == punch_kinetic(case) and meta["start_s"] == pytest.approx(1e-4 + 0.1 * (0.01 - 1e-4))

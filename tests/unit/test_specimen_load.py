"""소재에 가해진 하중(계약 stage33-specimen-load): 값 정리, 표(CSV), 어느 접촉을 읽는가, 결과 파일 읽기."""
from __future__ import annotations

import csv
import dataclasses
import io

import numpy as np
import pytest
from chit_block_helpers import deep, mid_map, standin_bundle
from chit_q2_helpers import package
from test_overmold import om

from ap_pkg_matfit.application.specimen_loads import CSV_HEADER, drawn, specimen_load_csv
from ap_pkg_matfit.domain.chit_spec import ContactOptions
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimen_load import (
    BACKING, SENSOR, SPECIMEN, LoadLine, SpecimenLoad, peak_of, pressing, thinned,
)
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck, compression_deck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.specimen_load import PLANS, load_plan, read_loads
from tests.fixtures import dupont_cases, legacy_chit, shear_cases
from tests.fixtures.lsda_writer import lsda_bytes

TIMES = np.linspace(0.0, 1.0e-4, 21)
PULSE = np.sin(np.pi * TIMES / 1.0e-4).clip(0.0)


def curve(x, y, kind=AxisKind.TIME):
    return CurveSeries(np.asarray(x, float), np.asarray(y, float), kind, AxisKind.FORCE, "s" if kind == AxisKind.TIME else "mm", "N", None)


def load(case, *lines, note="") -> SpecimenLoad:
    return SpecimenLoad("fit", "c0003", case, tuple(LoadLine(k, k, c) for k, c in lines), note)


# ---------------------------------------------------------------- 값 정리

def test_contact_force_is_positive_when_pressing_whatever_the_output_convention():
    good = curve(TIMES, 80.0 * PULSE)
    assert pressing(good) is good
    assert np.array_equal(pressing(curve(TIMES, -80.0 * PULSE)).y, good.y)


def test_peak_time_and_impulse():
    p = peak_of(curve([0.0, 1.0, 2.0, 4.0], [0.0, 10.0, 4.0, 0.0]))
    assert (p.force_n, p.at) == (10.0, 1.0) and p.impulse_ns == pytest.approx(5.0 + 7.0 + 4.0)
    assert peak_of(curve([0.0, 1.0], [0.0, 3.0], AxisKind.DISPLACEMENT)).impulse_ns is None


def test_thinning_a_drawing_keeps_the_sharp_peak():
    x = np.linspace(0.0, 1.0, 50001)
    y = np.sin(9.0 * x)
    y[31234], y[7777] = 55.0, -8.0
    tx, ty = thinned(x, y)
    assert tx.size <= 2002 and (np.diff(tx) > 0).all()
    assert (ty.max(), ty.min(), tx[0], tx[-1]) == (55.0, -8.0, 0.0, 1.0) and tx[ty.argmax()] == x[31234]
    assert thinned(x[:100], y[:100])[0].size == 100


# ---------------------------------------------------------------- 표

def test_csv_puts_every_load_on_the_specimen_times():
    text = specimen_load_csv((
        load("chit", (SPECIMEN, curve([0.0, 1.0, 2.0, 3.0], [0.0, 10.0, 5.0, 0.0])), (SENSOR, curve([0.5, 2.5], [2.0, 6.0]))),
        load("lost", note="읽지 못함"),
        load("bend", (SPECIMEN, curve([0.0, 0.5], [0.0, 7.0], AxisKind.DISPLACEMENT)))))
    rows = list(csv.DictReader(io.StringIO(text)))
    assert text.splitlines()[0] == CSV_HEADER and [r["case_id"] for r in rows] == ["chit"] * 4 + ["bend"] * 2
    assert [r["specimen_force_n"] for r in rows] == ["0", "10", "5", "0", "0", "7"]
    assert [r["sensor_force_n"] for r in rows[:4]] == ["", "3", "5", ""]              # 기록이 없는 구간은 비운다
    assert {r["backing_force_n"] for r in rows} == {""} == {r["displacement_mm"] for r in rows[:4]}
    assert [r["displacement_mm"] for r in rows[4:]] == ["0", "0.5"] and {r["time_s"] for r in rows[4:]} == {""}
    assert not drawn((load("lost"),)) and drawn((load("lost"), load("x", (SPECIMEN, curve([0, 1], [0, 1])))))


# ---------------------------------------------------------------- 읽을 접촉

def test_every_test_that_measures_elsewhere_has_a_contact_to_read():
    apart = {k.recipe_link for k in TEST_KINDS.all() if not k.load_at_specimen}
    assert apart == set(PLANS) and {k.x_axis for k in TEST_KINDS.all() if not k.load_at_specimen} == {"time"}
    assert {k.test_id for k in TEST_KINDS.all() if not k.load_at_specimen} == {
        "impact.chit@1", "tape.impact@1", "tape.shear@1", "compression.impact@1"}
    with pytest.raises(MatfitError) as e:
        load_plan("bend", None)
    assert e.value.code == ErrorCode.NOT_FOUND


def titles(text: str) -> dict[str, int]:
    """덱의 접촉 이름 → 번호."""
    rows = [ln for ln in text.splitlines() if "matfit_" in ln[10:] and ln[:10].strip().isdigit()]
    return {ln[10:].strip(): int(ln[:10]) for ln in rows}


@pytest.mark.parametrize("name", ["compression_front_alu_cap", "compression_rear_alu_cap", "compression_rear_unbonded3",
                                  "bending_rear_section", "rig_board_rear"])
def test_chit_reads_the_tip_and_groove_contacts_of_the_deck(name):
    b = legacy_chit.bundle(legacy_chit.deck_configs()[name])
    layers = sorted({la.material for la in b.recipe.package.layers})
    ids = titles(chit_deck.model_text(b.recipe, b.mesh, tuple((m, b.recipe.ids.mid + k) for k, m in enumerate(layers))))
    plan = load_plan("rig", b.recipe)
    got = {c.key: c.contact_id for c in plan.contacts}
    groove = {BACKING: ids["matfit_package_groove"]} if "matfit_package_groove" in ids else {}
    assert got == {SPECIMEN: ids["matfit_tip_target"], **groove} and bool(groove) == name.startswith("compression_rear")
    assert {(c.component, c.sign) for c in plan.contacts} == {("x", -1.0)}              # 충격 방향 -x로 미는 힘이 +
    assert ("보드 뒷면" in plan.note) == ("rear" in name) and ("받침판" in plan.note) == bool(groove)


@pytest.mark.parametrize("make", [deep, om], ids=["blocks", "overmold"])
@pytest.mark.parametrize("side", ["front", "rear"])
def test_chit_contacts_of_block_and_overmold_packages(make, side):
    """블록 안 비접합 경계와 블록·몰딩 TIED가 있어도 덱에 적힌 팁·홈 접촉의 번호를 읽는다(단계 16b·34)."""
    b = standin_bundle(make(), "compression", side)
    ids = titles(chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid)))
    want = {SPECIMEN: ids["matfit_tip_target"]} | ({BACKING: ids["matfit_package_groove"]} if side == "rear" else {})
    assert {c.key: c.contact_id for c in load_plan("rig", b.recipe).contacts} == want


@pytest.mark.parametrize("pkg", [package, deep, om], ids=["layers", "blocks", "overmold"])
@pytest.mark.parametrize("contact", ["tied", "automatic"])
@pytest.mark.parametrize("side", ["front", "rear"])
def test_directly_mounted_package_is_hit_by_the_tip_on_either_side(side, contact, pkg):
    """직접 부착(단계 35)은 보드가 없다: 뒤집어 놓아도 팁의 힘이 곧 패키지에 준 힘이고, 받침판 홈도 없다."""
    b = standin_bundle(pkg(), "direct", side, direct_contact=contact, contacts=ContactOptions(friction=0.2))
    ids = titles(chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid)))
    plan = load_plan("rig", b.recipe)
    assert [(c.key, c.contact_id) for c in plan.contacts] == [(SPECIMEN, ids["matfit_tip_target"])]
    assert "패키지에 준 힘" in plan.contacts[0].label and "보드" not in plan.note and plan.with_sensor


@pytest.mark.parametrize(("link", "cases"), [("tape_impact", dupont_cases), ("tape_shear", shear_cases)])
def test_tape_reads_the_tip_contact_of_the_deck(link, cases, tmp_path):
    c = cases.confirmed(tmp_path)
    c.build(c.case())
    ids = titles((c.files.root / "deck" / "model.k").read_text(encoding="utf-8"))
    (line,) = load_plan(link, c.recipe).contacts
    assert (line.key, line.contact_id) == (SPECIMEN, ids["matfit_tip_target"])


def test_compression_reads_the_top_platen():
    (line,) = load_plan("compression", None).contacts
    assert line.contact_id == compression_deck.CONTACT_IDS["platen_top"] != compression_deck.FORCE_CONTACT
    assert (line.component, line.sign) == ("z", -compression_deck.FORCE_SIGN)


# ---------------------------------------------------------------- 결과 파일

def _rear():
    b = legacy_chit.bundle(legacy_chit.deck_configs()["compression_rear_alu_cap"])
    plan = load_plan("rig", b.recipe)
    return plan, {c.key: c.contact_id for c in plan.contacts}


def _ascii(forces: dict[int, float]) -> str:
    return "\n".join(f"  {side}{cid:5d} time {t:12.5E} x {s * f * p:12.5E} y {0.0:12.5E} z {0.0:12.5E}"
                     for t, p in zip(TIMES, PULSE) for cid, f in forces.items() for side, s in (("master", -1.0), (" slave", 1.0)))


def _binout(forces: dict[int, float]) -> bytes:
    ids = [cid for cid in forces for _side in "sm"]
    items: dict[str, list] = {"/rcforc/metadata/ids": ids, "/rcforc/metadata/side": [0, 1] * len(forces)}
    for k, (t, p) in enumerate(zip(TIMES, PULSE), start=1):
        at = f"/rcforc/d{k:06d}/"
        items |= {at + "time": [float(t)], at + "x_force": [float(s * f * p) for f in forces.values() for s in (1.0, -1.0)],
                  at + "y_force": [0.0] * len(ids), at + "z_force": [0.0] * len(ids)}
    return lsda_bytes(items)


@pytest.mark.parametrize("source", ["rcforc", "binout0000"])
def test_loads_are_read_from_ascii_and_mpp_output(tmp_path, source):
    plan, ids = _rear()
    forces = {ids[SPECIMEN]: 90.0, ids[BACKING]: 60.0, 7: 1.0}
    files = LocalProjectFiles(tmp_path)
    files.write_bytes_atomic(f"job/{source}", _binout(forces) if source != "rcforc" else _ascii(forces).encode(), kind="raw")
    result = SimulationResult("c", (("force_time", curve(TIMES, 40.0 * PULSE)),), None, None, "normal")
    lines = read_loads(LsDynaResultReader(files), "job", plan, result)
    assert [(x.key, round(peak_of(x.curve).force_n, 3)) for x in lines] == [(SPECIMEN, 90.0), (BACKING, 60.0), (SENSOR, 40.0)]


def test_only_the_specimen_load_is_required(tmp_path):
    plan, ids = _rear()
    files, reader = LocalProjectFiles(tmp_path), LsDynaResultReader(LocalProjectFiles(tmp_path))
    result = SimulationResult("c", (("force_time", curve(TIMES, PULSE)),), None, None, "normal")
    files.write_bytes_atomic("a/rcforc", _ascii({ids[SPECIMEN]: 5.0}).encode(), kind="raw")
    assert [x.key for x in read_loads(reader, "a", plan, result)] == [SPECIMEN, SENSOR]
    files.write_bytes_atomic("b/rcforc", _ascii({ids[BACKING]: 5.0}).encode(), kind="raw")
    for folder in ("b", "none"):
        with pytest.raises(MatfitError) as e:
            read_loads(reader, folder, plan, result)
        assert e.value.code == ErrorCode.OUTPUT_MISSING


def test_a_recipe_that_already_compares_the_tip_force_shows_it_once():
    b = legacy_chit.bundle(legacy_chit.deck_configs()["compression_front_alu_cap"])
    iface = b.recipe.rig.interface
    rig = dataclasses.replace(b.recipe.rig, interface=dataclasses.replace(iface, force=dataclasses.replace(iface.force, contact="tip")))
    plan = load_plan("rig", dataclasses.replace(b.recipe, rig=rig))
    assert not plan.with_sensor and "센서 하중이 곧 소재 하중" in plan.note

"""`tools/tape_impact_decks.py --test shear`: 고속 전단의 확인 덱과 비교표(계약 stage30-tape-shear §5). 결과 파일은 빠른 계산기의 곡선으로
만든 합성이다. 두 시험이 같이 쓰는 부분(폴더 지키기, 끝까지 돌았는지 등)은 `test_tape_impact_tool`이 본다."""
from __future__ import annotations

import json

import numpy as np
import pytest
from tests.integration.test_tape_impact_tool import body, compared, failed, scaled

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_shear_calc import simulate
from ap_pkg_matfit.domain.dupont_shear_case import case_of
from ap_pkg_matfit.domain.dupont_spec import DupontSpec
from ap_pkg_matfit.domain.lowpass import lowpass
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from tests.fixtures.dupont_cases import TOOL
from tests.fixtures.lsda_writer import lsda_bytes

NAMES = ("fast", "slow", "fast_static", "fast_round")
POINTS = 1000


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("shear") / "decks"
    assert TOOL.main(["deck", "--test", "shear", "--out", str(folder)]) == 0
    return folder


@pytest.fixture
def decks(written, tmp_path):
    for p in written.rglob("*"):
        if p.name in ("check.json", "main.k", "deck_meta.json"):
            target = tmp_path / "decks" / p.relative_to(written)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(p.read_bytes())
    return tmp_path / "decks"


def write_result(folder, name, change=None):
    """LS-DYNA가 쓸 `binout0000`: 계산기의 이동과 힘. 위쪽 띠는 미끄러진 양의 2 %만큼 벌어진다."""
    case = body(folder, name)
    frame = decode(TapeFrame, case["frame"])
    fields = TOOL.material_state(frame, case["rated"], **case["tape"])
    panel, law = laws_of(frame, {m.material: dict(m.fields) for m in fields.materials})
    model = case_of(frame, decode(DupontSpec, case["spec"]), panel, law.mode1, case["velocity_mm_s"], case["mass_t"]["tip"],
                    case["end_time_s"])
    curve = simulate(model, law.mode2, rated=case["rated"])
    t = np.linspace(0.0, case["end_time_s"], POINTS + 1)

    def at(y):
        return np.interp(t, curve.time, y)

    slip = at(curve.opening)
    v = {"contact_force": 0.5 * at(curve.force), "impactor_displacement": at(curve.tip_x), "seat_force": at(curve.force),
         **{f"panel_{k}": at(curve.panel_x) for k in range(4)}, **{f"plate_{k}": at(curve.force) / model.jig_stiffness for k in range(4)},
         "ahead_panel": 0.02 * slip + 0.001, "ahead_plate": np.full(t.size, 0.001), "support_0": 0.0 * t, "support_1": 0.0 * t,
         "kinetic": np.full(t.size, 0.6), "internal": np.full(t.size, 0.38), "hourglass": np.full(t.size, 0.02)}
    if change is not None:
        change(t, v)
    channels = case["mapping"]["channels"]
    nodes = sorted({c["entity_id"] for c in channels if c["source"] == "nodout"})
    moved = {axis: np.zeros((len(nodes), t.size)) for axis in "xyz"}
    for c in channels:
        if c["source"] == "nodout":
            moved[c["component"]][nodes.index(c["entity_id"])] = c["sign"] * v[c["channel"]]
    (sensor,), (seat,) = ([c for c in channels if c["source"] == s] for s in ("secforc", "rcforc"))
    tree = {"/secforc/metadata/ids": [sensor["entity_id"]], "/nodout/metadata/ids": nodes,
            "/rcforc/metadata/ids": [seat["entity_id"]] * 2, "/rcforc/metadata/side": [0, 1]}
    for i, time in enumerate(t.tolist()):
        d, push = f"d{i + 1:06d}", seat["sign"] * float(v["seat_force"][i])
        tree |= {f"/{s}/{d}/time": [time] for s in ("secforc", "rcforc", "nodout", "glstat")}
        for axis in "xyz":
            tree[f"/nodout/{d}/{axis}_displacement"] = moved[axis][:, i].tolist()
            tree[f"/secforc/{d}/{axis}_force"] = [sensor["sign"] * float(v["contact_force"][i]) if axis == "x" else 0.0]
            tree[f"/rcforc/{d}/{axis}_force"] = [-push, push] if axis == "x" else [0.0, 0.0]
        tree |= {f"/glstat/{d}/{what}_energy": [float(v[what][i]) * model.energy_mj] for what in ("kinetic", "internal", "hourglass")}
    (folder / name / "binout0000").write_bytes(lsda_bytes(tree))


def test_deck_writes_the_four_cases_of_the_contract(written):
    d = json.loads((written / "check.json").read_text(encoding="utf-8"))
    assert [(c["name"], c["velocity_mm_s"], c["end_time_s"], c["mass_t"]["tip"], c["rated"], c["expected"]["breaks"])
            for c in d["cases"]] == [("fast", 2000.0, 1.0e-3, 2.0e-4, True, True), ("slow", 1000.0, 1.0e-3, 2.0e-4, True, False),
                                     ("fast_static", 2000.0, 1.0e-3, 2.0e-4, False, True),
                                     ("fast_round", 2000.0, 1.0e-3, 2.0e-4, True, True)]
    assert {c["test"] for c in d["cases"]} == {"shear"}
    fast, _slow, static, round_ = d["cases"]
    assert [c["expected"]["max_force_n"] for c in (fast, static)] == pytest.approx([2947.0, 1628.0], rel=5e-3)      # 계약 §10의 3
    assert fast["mass_t"] == pytest.approx({"tip": 2.0e-4, "panel": 9.9225e-6, "plate": 8.02e-5}, rel=2e-3)
    assert (fast["spec"]["tip"]["cap_radius_mm"], round_["spec"]["tip"]["cap_radius_mm"]) == (None, 50.0)
    files = ("case.k", "main.k", "material.k", "model.k", "rig_fixed.k")
    differ = {n: [f for f in files if (written / n / f).read_bytes() != (written / "fast" / f).read_bytes()] for n in NAMES[1:]}
    assert differ == {"slow": ["case.k"], "fast_static": ["material.k"], "fast_round": ["case.k", "model.k"]}


def test_calculator_results_pass(decks, capsys):
    for name in NAMES:
        write_result(decks, name)
    code, rows, out = compared(decks, capsys)
    assert code == 0 and failed(rows) == set(), out
    assert rows["fast", "파단 여부"][0].startswith("테이프 네 변 가운데 4곳이 떨어짐(미끄러짐")
    assert rows["slow", "파단 여부"][0].startswith("테이프 네 변 가운데 0곳") and ("slow", "파괴 에너지") not in rows
    for name in NAMES:
        kept = rows[name, "5 kHz로 거른 지그 판 힘의 최대"]
        want = body(decks, name)["expected"]["filtered_max_n"]
        assert float(kept[0].split()[0]) == pytest.approx(want, rel=0.01) and kept[2:] == ["참고", ""]
        assert rows[name, "위쪽 띠의 벌어짐 ÷ 미끄러짐"][0].startswith("+2.0%(")
    assert rows["fast·fast_static", "속도 항"][2] == "통과"


def spread(t, v):                      # 충격량은 그대로이고 봉우리만 낮고 넓다
    v["seat_force"] = lowpass(t, np.interp(t - 2.0e-4, t, v["seat_force"], left=0.0), 2500.0)


def test_the_filtered_peak_is_noted_but_not_judged(decks, capsys):
    for name in NAMES:
        write_result(decks, name, spread if name == "fast_round" else None)
    code, rows, out = compared(decks, capsys)
    assert code == 0, out
    assert rows["fast_round", "5 kHz로 거른 지그 판 힘의 최대"][2:] == ["참고", "계산기와 15% 넘게 다릅니다"]


@pytest.mark.parametrize(("name", "change", "items", "text"), [
    ("fast", scaled("seat_force", 1.4), {"지그 판 힘의 충격량"}, "접촉 하나가 빠졌거나"),
    ("slow", lambda t, v: v.update(panel_1=v["panel_1"] + 0.5), {"파단 여부"}, "계산기의 판정과 다릅니다"),
    ("fast_round", lambda t, v: v.update(panel_2=v["plate_2"] + 0.01), {"파단 여부"}, "3곳이 떨어짐")])
def test_each_difference_is_marked(decks, capsys, name, change, items, text):
    write_result(decks, name, change)
    code, rows, out = compared(decks, capsys)
    assert code == 1 and {item for deck, item in failed(rows) if deck == name} == items, out
    assert text in out

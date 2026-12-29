"""`tools/tape_impact_decks.py`: 확인 덱 쓰기와 비교(계약 stage28-tape-impact §7). 결과 파일은 빠른 계산기의 곡선으로 만든 합성이다."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import numpy as np
import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.dupont_calc import simulate
from ap_pkg_matfit.domain.dupont_case import case_of
from ap_pkg_matfit.domain.dupont_spec import DupontSpec
from ap_pkg_matfit.domain.rig import RigConfig, suggest_roles
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.domain.tape_plan import ArmElastic
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO
from tests.fixtures.dupont_cases import SCRIPT, TOOL
from tests.fixtures.lsda_writer import lsda_bytes

NAMES = ("fast", "slow", "fast_static", "fast_rect")
POINTS = 400


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("impact") / "decks"
    assert TOOL.main(["deck", "--out", str(folder)]) == 0
    return folder


@pytest.fixture
def decks(written, tmp_path):
    """시험마다 결과를 써 넣을 사본(비교에 쓰는 check.json과, 돌린 덱인지 보는 main.k·deck_meta.json만)."""
    for p in written.rglob("*"):
        if p.name in ("check.json", "main.k", "deck_meta.json"):
            target = tmp_path / "decks" / p.relative_to(written)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(p.read_bytes())
    return tmp_path / "decks"


def body(folder, name):
    return next(c for c in json.loads((folder / "check.json").read_text(encoding="utf-8"))["cases"] if c["name"] == name)


# ---------------------------------------------------------------- 합성 결과

def write_result(folder, name, change=None):
    """LS-DYNA가 쓸 `binout0000`: 계산기의 팁·창판·지그 판 이동과 힘, 센서는 그 절반(심과 나눠 받음), 에너지는 보존된다.
    `change(시각, 값들)`가 값을 바꾼다."""
    case = body(folder, name)
    tape, metal = case["tape"], case["panel"]
    law = ModeLaw(tape["static_e"], tape["coh_t0"], tape["coh_g1c"], 0.0, tape["coh_t1"], tape["coh_edot_t"], tape["coh_g1c_inf"],
                  tape["coh_edot_g1"])
    model = case_of(decode(TapeFrame, case["frame"]), decode(DupontSpec, case["spec"]),
                    ArmElastic(metal["static_e"], metal["nu"], metal["rho"]), case["velocity_mm_s"], case["mass_t"]["tip"],
                    case["end_time_s"])
    curve = simulate(model, law, rated=case["rated"])
    t = np.linspace(0.0, case["end_time_s"], POINTS + 1)

    def at(y):
        return np.interp(t, curve.time, y)

    plate = at(curve.panel_x - curve.opening)
    v = {"contact_force": 0.5 * at(curve.force), "impactor_displacement": at(curve.tip_x), "seat_force": at(curve.force),
         **{f"panel_{k}": at(curve.panel_x) for k in range(4)}, **{f"plate_{k}": plate.copy() for k in range(4)},
         "support_0": 0.0 * t, "support_1": 0.0 * t, "kinetic": np.full(t.size, 0.6), "internal": np.full(t.size, 0.38),
         "hourglass": np.full(t.size, 0.02)}
    if change is not None:
        t, v = change(t, v) or (t, v)
    rows = {source: [c for c in case["mapping"]["channels"] if c["source"] == source] for source in ("secforc", "rcforc", "nodout")}
    ids = {s: [c["entity_id"] for c in found] for s, found in rows.items()}
    tree = {"/secforc/metadata/ids": ids["secforc"], "/nodout/metadata/ids": ids["nodout"],
            "/rcforc/metadata/ids": ids["rcforc"] * 2, "/rcforc/metadata/side": [0, 1]}
    names = {"secforc": "force", "rcforc": "force", "nodout": "displacement"}
    for i, time in enumerate(t.tolist()):
        for source, found in rows.items():
            x = [c["sign"] * float(v[c["channel"]][i]) for c in found]
            x = [-x[0], x[0]] if source == "rcforc" else x                # slave 쪽(시편)과 master 쪽(시험기)
            tree |= {f"/{source}/d{i + 1:06d}/{axis}_{names[source]}": x if axis == "x" else [0.0] * len(x) for axis in "xyz"}
            tree[f"/{source}/d{i + 1:06d}/time"] = [time]
        tree[f"/glstat/d{i + 1:06d}/time"] = [time]
        tree |= {f"/glstat/d{i + 1:06d}/{what}_energy": [float(v[what][i]) * model.energy_mj]
                 for what in ("kinetic", "internal", "hourglass")}
    (folder / name / "binout0000").write_bytes(lsda_bytes(tree))


def compared(folder, capsys):
    """(종료 코드, {(덱, 항목): [결과, 기준, 판정, 까닭]}, 전체 출력)."""
    code = TOOL.main(["compare", str(folder)])
    out = capsys.readouterr().out
    rows = [(line.split("\t") + [""])[:6] for line in out.splitlines()[1:]]
    return code, {(r[0], r[1]): r[2:] for r in rows}, out


def failed(rows):
    return {key for key, r in rows.items() if r[2] not in ("통과", "참고")}


# ---------------------------------------------------------------- deck

def test_deck_writes_four_cases_the_program_can_read(written):
    files = ("case.k", "deck_meta.json", "main.k", "material.k", "model.k", "rig_fixed.k")
    assert sorted(p.relative_to(written).as_posix() for p in written.rglob("*") if p.is_file()) == sorted(
        ["check.json", *(f"{n}/{f}" for n in NAMES for f in files)])
    d = json.loads((written / "check.json").read_text(encoding="utf-8"))
    assert (d["kind"], d["schema"], d["unit_system"]) == ("matfit_tape_impact_check", 1, "ton-mm-s-N-MPa")
    assert [(c["name"], c["velocity_mm_s"], c["end_time_s"], c["rated"], c["expected"]["breaks"]) for c in d["cases"]] == [
        ("fast", 3000.0, 6.0e-4, True, True), ("slow", 1000.0, 1.0e-3, True, False), ("fast_static", 3000.0, 6.0e-4, False, True),
        ("fast_rect", 3000.0, 6.0e-4, True, True)]
    fast, slow, static, rect = d["cases"]
    assert fast["mass_t"] == pytest.approx({"tip": 5.0e-5, "panel": 9.9225e-6, "plate": 1.22e-4}, rel=2e-3)
    assert (fast["expected"]["max_force_n"], fast["expected"]["rate_1_s"]) == pytest.approx((2226.5, 1666.0), rel=2e-3)
    assert static["expected"]["tape_energy_mj"] == pytest.approx(0.15 * 248.0)
    # 넷의 차이: slow는 하중만, fast_static은 재료만, fast_rect는 형상만 다르다
    same = {n: [f for f in files if (written / n / f).read_bytes() == (written / "fast" / f).read_bytes()] for n in NAMES[1:]}
    assert same == {"slow": ["material.k", "model.k", "rig_fixed.k"], "fast_static": ["case.k", "main.k", "model.k", "rig_fixed.k"],
                    "fast_rect": ["case.k", "main.k", "material.k", "rig_fixed.k"]}


def test_only_what_the_check_needs_is_added_to_the_deck(written):
    """시험기는 아워글래스 에너지 계산만 켜고, main.k에는 받침의 이력 절점과 d3plot만 더한다."""
    main = (written / "fast" / "main.k").read_text(encoding="utf-8")
    support = [c["entity_id"] for c in body(written, "fast")["mapping"]["channels"] if c["channel"].startswith("support_")]
    assert main.endswith(f"material.k\n*DATABASE_HISTORY_NODE\n{support[0]:10d}{support[1]:10d}\n"
                         "*DATABASE_BINARY_D3PLOT\n    1.5e-5         0         0         0         0\n*END\n")
    writer, rig = LsDynaRigIO(), TOOL.STANDIN.read_bytes()
    source = writer.read(rig, "rig.k").model
    roles = suggest_roles(source.parts)
    config = TOOL.with_base_fix(RigConfig("r", source.sha256, roles, TOOL.default_interface(source, roles)), source, (rig,))
    fixed, _ = writer.write_fixed(rig, {}, config)
    assert b"*BOUNDARY_SPC_NODE" in fixed                     # 검사 덱도 시험기 밑면을 고정한다
    used = (written / "fast" / "rig_fixed.k").read_bytes()
    ((old, new),) = [(a, b) for a, b in zip(fixed.splitlines(), used.splitlines(), strict=True)
                     if a != b and not a.startswith(b"$")]
    assert (old.split()[0], new.split()[0]) == (b"1", b"2") and old[10:] == new[10:]


def test_deck_refuses_an_occupied_folder_and_cleans_up_after_a_failure(tmp_path, capsys, monkeypatch):
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    assert TOOL.main(["deck", "--out", str(tmp_path)]) == 2 and "새 폴더 이름을 주세요" in capsys.readouterr().err
    out, real = tmp_path / "decks", TOOL.LocalProjectFiles.write_bytes_atomic

    def write(self, rel, *args, **kw):
        if self.root == out and rel.startswith("slow/"):
            raise OSError(28, "No space left on device")
        return real(self, rel, *args, **kw)

    monkeypatch.setattr(TOOL.LocalProjectFiles, "write_bytes_atomic", write)
    assert TOOL.main(["deck", "--out", str(out)]) == 2 and "No space left" in capsys.readouterr().err
    assert [p.name for p in tmp_path.iterdir()] == ["notes.txt"]


def test_runs_as_a_script_from_another_folder(tmp_path, decks):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, str(SCRIPT), "compare", str(decks)], cwd=tmp_path, env=env, capture_output=True,
                          encoding="utf-8", timeout=120)
    assert done.returncode == 1 and done.stdout.count("아직 LS-DYNA를 돌리지 않았습니다") == 4, done.stderr


# ---------------------------------------------------------------- compare

def test_calculator_results_pass(decks, capsys):
    for name in NAMES:
        write_result(decks, name)
    code, rows, out = compared(decks, capsys)
    assert code == 0 and failed(rows) == set(), out
    assert rows["fast", "파단 여부"][0].startswith("테이프 네 변 가운데 4곳") and rows["slow", "파단 여부"][0].startswith("테이프 네 변 가운데 0곳")
    assert ("slow", "파괴 에너지") not in rows and rows["fast·fast_static", "속도 항"][0] == "지그 판 힘의 최대 2224 / 1248 N"
    assert rows["fast", "지그 판 힘의 최대"] == ["2224 N(-0%)", "계산기 2226 N", "참고", ""]
    assert rows["slow", "센서 충격량"][:2] == ["0.04745 N·s", "지그 판 힘의 충격량 0.0949 N·s"]
    assert rows["fast", "지그 판 강성"][1] == "계산기 498 kN/mm" and "까닭" in out.splitlines()[0]


def scaled(key, by, start=0.0):
    def change(t, v):
        v[key] = np.where(t >= start * t[-1], by * v[key], v[key])
    return change


def spike(_t, v):
    v["seat_force"][30] = 1.5 * v["seat_force"].max()


def one_side_holds(_t, v):
    v["panel_2"] = v["plate_2"] + 0.01


def fast_tip(t, v):                    # 팁이 거의 느려지지 않음
    v["impactor_displacement"] = 2990.0 * t


def cut(t, v):
    keep = t <= 0.8 * t[-1]
    return t[keep], {k: y[keep] for k, y in v.items()}


@pytest.mark.parametrize(("name", "change", "items", "text"), [
    ("fast", scaled("contact_force", -1.0), {"센서 힘의 부호"}, "센서 부호를 바꿔야"),
    ("fast", scaled("seat_force", 1.4), {"지그 판 힘의 충격량"}, "접촉 하나가 빠졌거나"),
    ("slow", scaled("seat_force", 0.0), {"지그 판 힘의 충격량"}, "rcforc에 나오지 않는지"),
    ("fast", one_side_holds, {"지그 판 힘의 충격량", "파단 여부"}, "3곳이 떨어짐"),
    ("slow", lambda t, v: v.update(panel_1=v["panel_1"] + 0.5), {"파단 여부"}, "계산기의 판정과 다릅니다"),
    ("fast", fast_tip, {"지그 판 힘의 충격량", "파괴 에너지"}, "다 떼는 데 드는 에너지보다 작습니다"),
    ("fast", scaled("internal", 0.6, 0.3), {"전체 에너지 변화"}, "테이프 요소의 몫은 약 27.5%"),
    ("slow", scaled("internal", 1.2), {"전체 에너지 변화"}, "처음 운동 에너지 25 mJ와 다릅니다"),
    ("fast_rect", lambda t, v: v.update(internal=v["internal"] - 0.04, hourglass=v["hourglass"] + 0.04), {"아워글래스 에너지"}, "요소 수를 늘려"),
    ("fast", cut, {"-"}, "계산이 끝까지 가지 않았습니다"),
    ("slow", scaled("kinetic", np.nan, 0.9), {"-"}, "계산이 발산했습니다")])
def test_each_difference_is_marked(decks, capsys, name, change, items, text):
    write_result(decks, name, change)
    code, rows, out = compared(decks, capsys)
    assert code == 1 and {item for deck, item in failed(rows) if deck == name} == items, out
    assert text in out


def test_the_peak_against_the_calculator_is_only_shown(decks, capsys):
    for name in NAMES:
        write_result(decks, name, spike if name == "slow" else None)
    code, rows, out = compared(decks, capsys)
    assert code == 0, out
    assert rows["slow", "지그 판 힘의 최대"][2:] == ["참고", "계산기와 30% 넘게 다릅니다"]


def test_rate_terms_must_raise_the_peak(decks, capsys):
    write_result(decks, "fast", scaled("seat_force", 0.5))
    write_result(decks, "fast_static")
    code, rows, _out = compared(decks, capsys)
    assert code == 1 and rows["fast·fast_static", "속도 항"][2] == "확인 필요"


def test_missing_results_are_not_a_pass(decks, capsys):
    write_result(decks, "fast")
    (decks / "slow" / "messag").write_text("...", encoding="utf-8")
    (decks / "fast_static" / "main.k").unlink()
    code, rows, _out = compared(decks, capsys)
    assert code == 1 and [rows[n, "-"][2] for n in NAMES[1:]] == ["결과 없음"] * 3
    assert "흔적(messag)은 있지만" in rows["slow", "-"][3] and "덱(main.k)이 없습니다" in rows["fast_static", "-"][3]


@pytest.mark.parametrize(("text", "why"), [
    (None, "check.json이 없습니다"), ('{"kind": "matfit_tape_static_check", "schema": 1}', "형식이 아닙니다"),
    ('{"kind": "matfit_tape_impact_check", "schema": 1, "cases": [{}]}', "다시 만드세요")])
def test_compare_rejects_other_folders(tmp_path, capsys, text, why):
    if text is not None:
        (tmp_path / "check.json").write_text(text, encoding="utf-8")
    assert TOOL.main(["compare", str(tmp_path)]) == 2 and why in capsys.readouterr().err

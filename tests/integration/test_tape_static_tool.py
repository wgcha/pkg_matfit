"""`tools/tape_static_decks.py`: 확인 덱 쓰기와 비교(계약 stage27-tape-static §4). 결과 파일은 1차원 계산기 곡선으로 만든 합성이다."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.tape_beam import beam_curve
from ap_pkg_matfit.domain.tape_plan import ArmElastic, TapeLoad, beam_case, carried_energy
from ap_pkg_matfit.domain.tape_static import TapeCoupon, TapeStaticJig, build_assembly
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import KW_240, decode_cards
from tests.fixtures.lsda_writer import lsda_bytes

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "tape_static_decks.py"


def _load():
    spec = importlib.util.spec_from_file_location("tape_static_decks_tool", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod                # dataclass가 모듈을 찾는다
    spec.loader.exec_module(mod)
    return mod


TOOL = _load()


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("tape") / "decks"
    assert TOOL.main(["deck", "--out", str(folder)]) == 0
    return folder


@pytest.fixture
def decks(written, tmp_path):
    """시험마다 결과를 써 넣을 사본(큰 model.k는 비교에 쓰이지 않아 뺀다)."""
    for p in written.rglob("*"):
        if p.is_file() and p.name != "model.k":
            target = tmp_path / "decks" / p.relative_to(written)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(p.read_bytes())
    return tmp_path / "decks"


# ---------------------------------------------------------------- 합성 결과

def history(folder, name, *, force=1.0, upto=1.0):
    """check.json에 남긴 값만으로 계산기를 다시 돌린 (시각, 변위, 하중, 원천 절점 번호)."""
    case = next(c for c in json.loads((folder / "check.json").read_text(encoding="utf-8"))["cases"] if c["name"] == name)
    coupon, load, tape = decode(TapeCoupon, case["coupon"]), decode(TapeLoad, case["load"]), case["tape"]
    asm = build_assembly(coupon, decode(TapeStaticJig, case["jig"]))
    law = (ModeLaw(tape["coh_e"], tape["coh_t0"], tape["coh_g1c"], tape["coh_fg1"]) if name == "dcb" else
           ModeLaw(tape["coh_g"], tape["coh_s0"], tape["coh_g2c"], tape["coh_fg2"]))
    curve = beam_curve(beam_case(asm, decode(ArmElastic, case["arm"])), law, load.end_mm, steps=300)
    n = round(300 * upto) + 1
    t = np.array([load.time_at(d / load.end_mm) for d in curve.displacement[:n]])
    node = next(ch["entity_id"] for ch in case["mapping"]["channels"] if ch["channel"] == "punch_displacement")
    return t, curve.displacement[:n], force * curve.force[:n], node


def energies(folder, name, t, kinetic):
    """(운동, 내부, 아워글라스). 운동 에너지 = 내부의 `kinetic`배 + 끌려가는 블록·롤러의 몫(실제 해석에도 들어 있다)."""
    case = next(c for c in json.loads((folder / "check.json").read_text(encoding="utf-8"))["cases"] if c["name"] == name)
    internal = 100.0 * t / t[-1]
    return kinetic * internal + carried_energy(decode(TapeLoad, case["load"]), case["carried_mass_t"], t), 0.8 * internal, 0.2 * internal


def write_binout(folder, name, *, kinetic=0.02, glstat=True, bad=None, **kw):
    """반폭 모델이 쓸 결과: 하중 절반. DCB는 위 핀이 벌어짐의 절반만 움직이고, ENF의 시편 쪽 접촉력과 롤러 변위는 −z다.
    `bad` = 가운데 운동 에너지를 이 값으로 바꾼다."""
    t, d, f, node = history(folder, name, **kw)
    ke, ie, hg = energies(folder, name, t, kinetic)
    if bad is not None:
        ke[len(ke) // 2] = bad
    tree = {"/nodout/metadata/ids": [node]}
    tree |= {"/secforc/metadata/ids": [1]} if name == "dcb" else {
        "/rcforc/metadata/ids": [1, 2, 3, 4] * 2, "/rcforc/metadata/side": [0] * 4 + [1] * 4}
    for i in range(len(t)):
        at = f"d{i + 1:06d}"
        moved, force = (d[i] / 2, [f[i] / 2]) if name == "dcb" else (-d[i], [0, 0, f[i] / 2, 0, f[i] / 4, f[i] / 4, -f[i] / 2, 9.0])
        zero = [0.0] * len(force)
        top = "secforc" if name == "dcb" else "rcforc"
        tree |= {f"/{top}/{at}/time": [float(t[i])], f"/{top}/{at}/x_force": zero, f"/{top}/{at}/y_force": zero,
                 f"/{top}/{at}/z_force": [float(v) for v in force], f"/nodout/{at}/time": [float(t[i])],
                 f"/nodout/{at}/x_displacement": [0.0], f"/nodout/{at}/y_displacement": [0.0],
                 f"/nodout/{at}/z_displacement": [float(moved)]}
        if glstat:
            tree |= {f"/glstat/{at}/time": [float(t[i])], f"/glstat/{at}/kinetic_energy": [float(ke[i])],
                     f"/glstat/{at}/internal_energy": [float(ie[i])], f"/glstat/{at}/hourglass_energy": [float(hg[i])]}
    (folder / name / "binout0000").write_bytes(lsda_bytes(tree))


def write_ascii(folder):
    """ENF 결과의 ASCII 판(rcforc·nodout·glstat)."""
    t, d, f, node = history(folder, "enf")
    ke, ie, hg = energies(folder, "enf", t, 0.02)
    rcforc, nodout, glstat = [], [], []
    for i in range(len(t)):
        rcforc += [f" {side}{cid:13d}  time {t[i]:12.5E}  x {0.0:12.5E}  y {0.0:12.5E}  z {z:12.5E}  mass  0.0000E+00"
                   for side, z in (("slave", f[i] / 2), ("master", -f[i] / 2)) for cid in (3,)]
        nodout += [f" n o d a l   p r i n t   o u t   f o r   t i m e  s t e p {i:7d}    ( at time {t[i]:14.7E} )", "",
                   " nodal point  x-disp     y-disp      z-disp", f"{node:10d}{0.0:12.4E}{0.0:12.4E}{-d[i]:12.4E}", ""]
        glstat += [f" time........................... {t[i]:13.5E}", f" kinetic energy................. {ke[i]:13.5E}",
                   f" internal energy................ {ie[i]:13.5E}", f" hourglass energy .............. {hg[i]:13.5E}", ""]
    for name, lines in (("rcforc", rcforc), ("nodout", nodout), ("glstat", glstat)):
        (folder / "enf" / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def compared(folder, capsys):
    """(종료 코드, 시편 → 표의 칸들, 전체 출력)."""
    code = TOOL.main(["compare", str(folder)])
    out = capsys.readouterr().out
    rows = {ln.split("\t")[0]: ln.split("\t") for ln in out.splitlines() if ln.startswith(("dcb", "enf"))}
    return code, rows, out


# ---------------------------------------------------------------- deck

def test_deck_writes_both_cases_and_records_the_values(written):
    assert sorted(p.relative_to(written).as_posix() for p in written.rglob("*") if p.is_file()) == [
        "check.json", *(f"{k}/{f}" for k in ("dcb", "enf") for f in ("deck_meta.json", "main.k", "material.k", "model.k"))]
    d = json.loads((written / "check.json").read_text(encoding="utf-8"))
    assert (d["kind"], d["schema"], d["unit_system"]) == ("matfit_tape_static_check", 1, "ton-mm-s-N-MPa")
    dcb, enf = d["cases"]
    assert (dcb["name"], dcb["load"]["end_mm"], enf["name"], enf["load"]["end_mm"]) == ("dcb", 15.0, "enf", 1.9)
    for case in d["cases"]:
        assert case["arm"] == {"e_mpa": 70000.0, "nu": 0.33, "rho": 2.7e-9, "yield_mpa": None}
        text = (written / case["name"] / "main.k").read_text(encoding="utf-8")
        assert text.endswith("*INCLUDE\nmodel.k\n*INCLUDE\nmaterial.k\n*END\n")
        assert "*DATABASE_HISTORY_NODE\n$#     id1" in text
        end = json.loads((written / case["name"] / "deck_meta.json").read_text(encoding="utf-8"))["end_time_s"]
        assert end == case["load"]["time_s"]
        tape = dict(next(c for c in decode_cards((written / case["name"] / "material.k").read_text(encoding="utf-8"))
                         if c.keyword == KW_240).values)
        assert [tape[k] for k in ("t0", "s0", "g1c_0", "g2c_0")] == [case["tape"][f"coh_{k}"] for k in ("t0", "s0", "g1c", "g2c")]
        assert {tape[k] for k in ("t1", "s1", "edot_t", "edot_s", "g1c_inf", "g2c_inf", "edot_g1", "edot_g2")} == {0.0}
    # 연질 DCB의 최대 하중은 계약 §8의 기준 곡선(7.5 mm에서 87.13 N), ENF는 첫 최대 하중에서 하중이 떨어지는 구간까지
    assert dcb["expected"]["max_load_n"] == pytest.approx(87.13, rel=2e-3)
    assert enf["expected"]["max_load_n"] == pytest.approx(1041.0, rel=2e-3)


def test_enf_example_breaks_the_tape(written):
    """끝 변위 전에 최대 하중을 지나 떨어지므로 최대 하중이 테이프 값을 나타낸다."""
    _, d, f, _ = history(written, "enf")
    top = int(f.argmax())
    assert d[top] < 1.75 and f[-1] < 0.99 * f[top]


def test_deck_refuses_an_occupied_folder(tmp_path, capsys):
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    assert TOOL.main(["deck", "--out", str(tmp_path)]) == 2
    assert "새 폴더 이름을 주세요" in capsys.readouterr().err
    assert TOOL.main(["deck", "--out", str(tmp_path / "notes.txt")]) == 2
    assert [p.name for p in tmp_path.iterdir()] == ["notes.txt"] and (tmp_path / "notes.txt").read_text(encoding="utf-8") == "x"


@pytest.mark.parametrize("made", [False, True])
@pytest.mark.parametrize("fail_at", [1, 2, 6])
def test_deck_leaves_nothing_behind_when_writing_fails(tmp_path, capsys, monkeypatch, made, fail_at):
    """디스크가 차는 등 쓰다가 실패하면 폴더가 처음대로이고, 같은 이름으로 다시 만들 수 있다."""
    out, real, count = tmp_path / "decks", TOOL.LocalProjectFiles.write_bytes_atomic, []
    if made:
        out.mkdir()

    def write(self, *args, **kw):
        count.append(1)
        if len(count) == fail_at:
            raise OSError(28, "No space left on device")
        return real(self, *args, **kw)

    monkeypatch.setattr(TOOL.LocalProjectFiles, "write_bytes_atomic", write)
    assert TOOL.main(["deck", "--out", str(out)]) == 2
    assert "No space left" in capsys.readouterr().err
    assert out.exists() == made and [p for p in tmp_path.rglob("*") if p != out] == []


def test_deck_can_be_written_again_where_it_stopped(tmp_path, capsys, written):
    """지우지도 못하고 멈춘 폴더: `check.json`이 맨 먼저 쓰이므로 다시 쓸 수 있다. 예전 결과가 있으면 알린다."""
    out = tmp_path / "decks"
    (out / "enf").mkdir(parents=True)
    (out / "check.json").write_bytes((written / "check.json").read_bytes())
    (out / "enf" / "binout0000").write_bytes(b"old")
    assert TOOL.main(["deck", "--out", str(out)]) == 0
    assert "예전 결과 파일이 남아 있습니다(enf)" in capsys.readouterr().out
    assert (out / "dcb" / "main.k").read_bytes() == (written / "dcb" / "main.k").read_bytes()
    (out / "check.json").write_text('{"kind": "other"}', encoding="utf-8")
    assert TOOL.main(["deck", "--out", str(out)]) == 2 and "형식이 아닙니다" in capsys.readouterr().err


def test_runs_as_a_script_from_this_source_tree(tmp_path):
    """다른 폴더에서 PYTHONPATH 없이 불러도 이 저장소의 `src`를 쓴다."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"PYTHONIOENCODING": "utf-8"}
    out = tmp_path / "새 폴더"
    done = subprocess.run([sys.executable, str(SCRIPT), "deck", "--out", str(out)], cwd=tmp_path, env=env,
                          capture_output=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr
    assert "dcb\t끝 변위 15 mm" in done.stdout and "main.k를 돌린 뒤" in done.stdout and (out / "check.json").is_file()
    where = subprocess.run([sys.executable, "-c", f"import runpy; m = runpy.run_path({str(SCRIPT)!r}); "
                            "print(m['TapeDeckInput'].__module__, __import__('ap_pkg_matfit').__file__)"],
                           cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", timeout=120)
    assert str(ROOT / "src") in where.stdout, where.stderr


# ---------------------------------------------------------------- compare

def test_compare_without_results(decks, capsys):
    code, rows, out = compared(decks, capsys)
    assert code == 1 and "하나도 없습니다" in out
    for name in ("dcb", "enf"):
        assert rows[name][1] == "결과 없음" and "아직 LS-DYNA를 돌리지 않았습니다" in rows[name][5]


@pytest.mark.parametrize(("left", "text"), [
    ((), "아직 LS-DYNA를 돌리지 않았습니다"), (("messag", "d3hsp"), "흔적(d3hsp, messag)은 있지만"),
    (("d3plot", "secforc"), "흔적(d3plot, secforc)은 있지만"), (None, "덱(main.k)이 없습니다")])
def test_a_missing_result_is_not_a_pass(decks, capsys, left, text):
    """한쪽이 통과해도 다른 쪽 결과가 없으면 종료 1이고, 어느 시편이 왜 빠졌는지 적는다."""
    write_binout(decks, "enf")
    for name in left or ():
        (decks / "dcb" / name).write_text("...", encoding="utf-8")
    if left is None:
        (decks / "dcb" / "main.k").unlink()
    code, rows, _ = compared(decks, capsys)
    assert code == 1 and rows["enf"][1] == "통과" and rows["dcb"][1] == "결과 없음" and text in rows["dcb"][5]


@pytest.mark.parametrize("ascii_enf", [False, True])
def test_compare_reads_results_through_the_app_reader(decks, capsys, ascii_enf):
    write_binout(decks, "dcb")
    code, rows, _ = compared(decks, capsys)
    assert code == 1 and rows["dcb"][1] == "통과" and rows["enf"][1] == "결과 없음"      # 한쪽만 돌려도 그쪽은 본다
    if ascii_enf:
        write_ascii(decks)
    else:
        write_binout(decks, "enf")
    code, rows, _ = compared(decks, capsys)
    assert code == 0
    for name in ("dcb", "enf"):
        assert rows[name][1] == "통과" and rows[name][4] == "2.00%" and rows[name][5] == ""
        assert all(abs(float(cell.split("(")[1].rstrip("%)"))) <= 0.5 for cell in rows[name][2:4]), rows[name]


@pytest.mark.parametrize(("kw", "texts"), [
    ({"force": 0.94}, ("초기 강성 차이 -6",)),
    ({"force": 1.12}, ("최대 하중 차이 +12",)),
    ({"force": 1.2}, ("초기 강성 차이 +2", "최대 하중 차이 +20")),
    ({"force": -1.0}, ("하중 부호가 반대입니다(최소 -87.",)),
    ({"kinetic": 0.06}, ("운동 에너지가 내부 에너지의 6.0%", "하중 시간을 늘려")),
    ({"glstat": False}, ("운동 에너지를 점검하지 못했습니다",)),
    ({"upto": 0.6}, ("계산이 끝까지 가지 않았습니다",)),
    ({"upto": 0.95}, ("계산이 끝까지 가지 않았습니다",)),
])
def test_compare_marks_what_to_check(decks, capsys, kw, texts):
    write_binout(decks, "dcb", **kw)
    code, rows, _ = compared(decks, capsys)
    assert code == 1 and rows["dcb"][1] == "확인 필요"
    assert all(t in rows["dcb"][5] for t in texts), rows["dcb"][5]
    assert rows["dcb"][5].count(";") == len(texts) - 1 or "kinetic" in kw


@pytest.mark.parametrize("kw", [{"force": 0.955}, {"force": 1.095}, {"upto": 0.995}, {"kinetic": 0.04}])
def test_compare_accepts_differences_inside_the_limits(decks, capsys, kw):
    """끌려가는 블록·롤러의 운동 에너지는 비율에 들지 않는다."""
    for name in ("dcb", "enf"):
        write_binout(decks, name, **kw)
    code, rows, out = compared(decks, capsys)
    assert code == 0, out
    if "kinetic" in kw:
        assert [rows[n][4] for n in ("dcb", "enf")] == ["4.00%", "4.00%"]


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_compare_fails_on_energies_that_are_not_numbers(decks, capsys, bad):
    write_binout(decks, "enf")
    write_binout(decks, "dcb", bad=bad)
    code, rows, _ = compared(decks, capsys)
    assert code == 1 and rows["enf"][1] == "통과" and rows["dcb"][1] == "실패" and "숫자가 아닌 값" in rows["dcb"][5]


def test_compare_reports_unreadable_results(decks, capsys):
    write_binout(decks, "dcb")
    (decks / "enf" / "glstat").write_text("time\n", encoding="utf-8")                    # 하중·변위 파일이 없다
    code, rows, _ = compared(decks, capsys)
    assert code == 1 and rows["enf"][1] == "실패" and "출력 파일 없음" in rows["enf"][5]
    (decks / "dcb" / "messag").write_text("E r r o r   t e r m i n a t i o n\n", encoding="utf-8")
    assert "솔버 오류 종료" in compared(decks, capsys)[1]["dcb"][5]


@pytest.mark.parametrize(("change", "text"), [
    (None, "check.json이 없습니다"), ("{", "JSON"), ('{"kind": "other"}', "형식이 아닙니다"),
    ('{"kind": "matfit_tape_static_check", "schema": 9}', "형식이 아닙니다"),
    ('{"kind": "matfit_tape_static_check", "schema": 1, "cases": [{"name": "dcb"}]}', "다시 만드세요"),
])
def test_compare_rejects_other_folders(tmp_path, capsys, change, text):
    if change is not None:
        (tmp_path / "check.json").write_text(change, encoding="utf-8")
    assert TOOL.main(["compare", str(tmp_path)]) == 2
    assert text in capsys.readouterr().err

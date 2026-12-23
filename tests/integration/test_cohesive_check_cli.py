"""단계 26 §9 `matfit cohesive deck·compare`: 폴더·기댓값·카드, 종료 코드, 폴더 거절. 결과는 합성(법칙으로 만든 외부 일)."""
from __future__ import annotations

import contextlib
import json
import math

import pytest

from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.cohesive_check import LsDynaCohesiveCheck
from tests.fixtures.cohesive_results import external_work, glstat_ascii, glstat_binout

H = 0.2
RATE = ["coh_t1=0.05", "coh_edot_t=2", "coh_g1c_inf=1.5", "coh_edot_g1=30"]
# polymer.psa 대표값(E 0.45, T0 0.5, S0 0.55, G1C 1.0)과 G2C 2.0
TENSION = ModeLaw(0.45, 0.5, 1.0)
TENSION_RATE = ModeLaw(0.45, 0.5, 1.0, 0.0, 0.05, 2.0, 1.5, 30.0)
SHEAR = ModeLaw(0.45 / (2 * 1.49), 0.55, 2.0)


@pytest.fixture(autouse=True)
def _settings(tmp_path, monkeypatch):
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "settings" / "settings.json"))


def _deck(folder, *more: str, sets=("coh_g2c=2.0",)) -> int:
    args = ["cohesive", "deck", "--out", str(folder), "--thickness", str(H), "--family", "polymer.psa", *more]
    return main([*args, "--set", *sets] if sets else args)


def _check(folder) -> dict:
    return json.loads((folder / "check.json").read_text(encoding="utf-8"))


def _compare(folder, capsys) -> tuple[int, dict[str, dict]]:
    capsys.readouterr()
    code = main(["cohesive", "compare", str(folder), "--json"])
    d = json.loads(capsys.readouterr().out)
    assert d["passed"] is (code == 0)
    return code, {c["expected"]["name"]: c["result"] for c in d["cases"]}


def _work(folder, name: str, law: ModeLaw):
    c = next(c for c in _check(folder)["cases"] if c["name"] == name)
    return external_work(law, H, c["rate"], c["velocity_mm_s"], c["end_time_s"],
                         round(c["end_time_s"] / c["history_dt_s"]))


def test_deck_folders_and_expected_values(tmp_path, capsys):
    out = tmp_path / "chk"
    assert _deck(out) == 0
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "check.json", "shear/main.k", "shear/material.k", "tension/main.k", "tension/material.k"]
    d = _check(out)
    assert d["values"] == {"rho": 1.012e-9, "nu": 0.49, "static_e": 0.45, "coh_t0": 0.5, "coh_s0": 0.55,
                           "coh_g1c": 1.0, "coh_g2c": 2.0}
    for c, law in zip(d["cases"], (TENSION, SHEAR)):
        t, d1, d2, df = law.points(H)
        assert (c["max_stress_mpa"], c["fracture_energy_n_mm"]) == pytest.approx((t, law.energy))
        assert (c["initial_stiffness_mpa_mm"], c["yield_displacement_mm"], c["plateau_end_displacement_mm"],
                c["failure_displacement_mm"]) == pytest.approx((law.modulus / H, d1, d2, df))
        assert c["end_displacement_mm"] == pytest.approx(1.2 * df)
        assert c["tssfac"] == 0.9 and c["steps"] == math.ceil(20_000 / 0.9)
        assert c["end_time_s"] == pytest.approx(20_000 * H * (1.012e-9 / 0.45) ** 0.5)
        assert c["velocity_mm_s"] * c["end_time_s"] == pytest.approx(c["end_displacement_mm"])
    card = (out / "tension/material.k").read_text(encoding="utf-8")
    assert "*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE_TITLE" in card and card == (
        out / "shear/material.k").read_text(encoding="utf-8")
    assert "compare" in capsys.readouterr().out


def test_rate_cases_use_the_rate_and_signed_card(tmp_path):
    out = tmp_path / "chk"
    assert _deck(out, "--rate", "100", sets=("coh_g2c=2.0", *RATE)) == 0
    c = {x["name"]: x for x in _check(out)["cases"]}
    assert list(c) == ["tension", "shear", "tension_rate", "shear_rate"]
    assert c["tension_rate"]["velocity_mm_s"] == pytest.approx(100 * H)
    assert c["tension_rate"]["max_stress_mpa"] == pytest.approx(TENSION_RATE.strength_at(100.0))
    assert c["tension_rate"]["fracture_energy_n_mm"] == pytest.approx(TENSION_RATE.energy_at(100.0))
    assert c["tension"]["max_stress_mpa"] == 0.5
    on, off = ((out / n / "material.k").read_text(encoding="utf-8") for n in ("tension_rate", "tension"))
    assert " -0.5 " in on and " -0.5 " not in off                     # 음수 T0 = 속도 항 켬


def test_fast_rate_lowers_the_time_step_factor(tmp_path):
    """속도가 끝 시각을 정하므로, 빠른 케이스는 TSSFAC를 낮춰 20,000스텝을 확보한다."""
    out = tmp_path / "chk"
    assert _deck(out, "--rate", "1000", sets=("coh_g2c=2.0", *RATE)) == 0
    c = {x["name"]: x for x in _check(out)["cases"]}
    assert c["tension"]["tssfac"] == 0.9 and c["tension_rate"]["tssfac"] < 0.2
    assert c["tension_rate"]["steps"] == pytest.approx(20_000, abs=1)
    for name in ("tension", "tension_rate"):
        lines = (out / name / "main.k").read_text(encoding="utf-8").splitlines()
        card = lines[lines.index("*CONTROL_TIMESTEP") + 2]
        assert float(card[10:20]) == pytest.approx(c[name]["tssfac"], rel=1e-4)


def test_compare_exit_codes(tmp_path, capsys):
    out = tmp_path / "chk"
    assert _deck(out, "--rate", "100", sets=("coh_g2c=2.0", *RATE)) == 0
    code, r = _compare(out, capsys)
    assert code == 1 and {x["status"] for x in r.values()} == {"missing"}           # 결과가 하나도 없음
    (out / "tension" / "binout0000").write_bytes(glstat_binout(_work(out, "tension", TENSION)))
    (out / "tension_rate" / "glstat").write_text(glstat_ascii(_work(out, "tension_rate", TENSION_RATE)))
    code, r = _compare(out, capsys)
    assert code == 0 and [x["status"] for x in r.values()] == ["pass", "missing", "pass", "missing"]
    (out / "shear" / "glstat").write_text(glstat_ascii(_work(out, "shear", ModeLaw(SHEAR.modulus, 0.6, 2.0))))
    code, r = _compare(out, capsys)
    assert code == 1 and r["shear"]["status"] == "fail" and "최대 응력 오차" in r["shear"]["message"]
    assert {"initial_stiffness_mpa_mm", "stiffness_error", "stress_error", "energy_error", "curve_error"} <= set(
        r["tension"])
    assert main(["cohesive", "compare", str(out)]) == 1
    text = capsys.readouterr().out
    head, *rows = [ln.split("\t") for ln in text.splitlines()]
    assert [len(x) for x in rows] == [len(head)] * 4 and len(head) == 7
    assert all(any(w in h for h in head) for w in ("초기 강성", "최대 응력", "파괴 에너지", "일 곡선"))
    assert rows[0][2].startswith("2.25 / 2.25 (")
    assert "tension\t통과" in text and "shear\t실패" in text and "shear_rate\t결과 없음" in text
    (out / "shear" / "glstat").write_text("broken")
    assert "glstat" in _compare(out, capsys)[1]["shear"]["message"]


def test_bad_input_exit_codes(tmp_path, capsys):
    out = tmp_path / "chk"
    assert _deck(out, sets=()) == 2
    err = capsys.readouterr().err
    assert "coh_g2c" in err and "coh_g1c" not in err and not out.exists()
    assert _deck(out, "--rate", "100") == 3 and "속도 계수" in capsys.readouterr().err
    assert _deck(out, sets=("coh_g2c=2.0", "etan=5")) == 3 and "etan" in capsys.readouterr().err
    assert _deck(out, sets=("coh_g2c",)) == 3
    assert _deck(out, sets=("coh_g2c=2.0", "coh_t0=5")) == 3 and "떨어지는 구간" in capsys.readouterr().err
    assert main(["cohesive", "deck", "--out", str(out), "--thickness", "0.2", "--family", "polymer.nope"]) == 4
    assert main(["cohesive", "compare", str(tmp_path / "nothing")]) == 4
    assert not out.exists()


def test_folder_rules(tmp_path, capsys):
    out = tmp_path / "other"
    out.mkdir()
    (out / "note.txt").write_text("keep")
    assert _deck(out) == 3 and "check.json" in capsys.readouterr().err
    assert [p.name for p in out.iterdir()] == ["note.txt"]
    (out / "check.json").write_text('{"kind": "something"}')
    assert _deck(out) == 3 and (out / "check.json").read_text() == '{"kind": "something"}'
    mine = tmp_path / "mine"
    assert _deck(mine) == 0
    (mine / "note.txt").write_text("keep")
    (mine / "tension" / "glstat").write_text("old")
    capsys.readouterr()
    assert _deck(mine, sets=("coh_g2c=1.5",)) == 0
    assert "예전 결과 파일" in capsys.readouterr().out
    assert (mine / "note.txt").read_text() == "keep" and (mine / "tension" / "glstat").read_text() == "old"
    assert _check(mine)["values"]["coh_g2c"] == 1.5


def test_too_many_steps_is_a_warning(tmp_path, capsys):
    assert _deck(tmp_path / "slow", "--rate", "0.5", sets=("coh_g2c=2.0", *RATE)) == 0
    text = capsys.readouterr().out
    assert "추정 스텝 수" in text and "변형률 속도를 올리면" in text and "운동 에너지" not in text
    assert _deck(tmp_path / "stiff", sets=("coh_g2c=2.0", "coh_e=5000")) == 0
    assert "강성 계수(coh_e·coh_g)를 낮추면" in capsys.readouterr().out


def test_kinetic_energy_warning(tmp_path, capsys):
    """위 면 운동 에너지 ½·(ρ·두께/2)·v²가 파괴 에너지의 1 %를 넘을 때만."""
    limit = (0.01 * 4 / (1.012e-9 * H)) ** 0.5 / H                    # G1C 1.0(빠르면 1.5로 간다)
    sets = ("coh_g2c=2.0", "coh_t1=0.05", "coh_edot_t=2")
    assert _deck(tmp_path / "ok", "--rate", str(0.99 * limit), sets=sets) == 0
    assert "운동 에너지" not in capsys.readouterr().out
    assert _deck(tmp_path / "fast", "--rate", str(1.01 * limit), sets=sets) == 0
    warn = [ln for ln in capsys.readouterr().out.splitlines() if "운동 에너지" in ln]
    assert len(warn) == 1 and "tension_rate" in warn[0]


def test_failed_deck_leaves_no_half_folder(tmp_path, monkeypatch, capsys):
    """한 케이스의 글을 만들지 못하면 아무것도 쓰지 않고, 쓰다가 멈춘 폴더에는 다시 쓸 수 있다."""
    out = tmp_path / "chk"
    rated = ("--rate", "100")
    sets = ("coh_g2c=2.0", *RATE)
    real_text = LsDynaCohesiveCheck.deck_text

    def text(self, run):
        if run.name == "shear_rate":
            raise MatfitError(ErrorCode.CARD_INVALID, "일부러 낸 오류")
        return real_text(self, run)

    with monkeypatch.context() as m:
        m.setattr(LsDynaCohesiveCheck, "deck_text", text)
        assert _deck(out, *rated, sets=sets) == 3 and not out.exists()
    real_write = LocalProjectFiles.write_bytes_atomic
    written = []

    def write(self, rel, *a, **k):
        if rel.startswith("shear/"):
            raise OSError("디스크 오류")
        written.append(rel)
        return real_write(self, rel, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(LocalProjectFiles, "write_bytes_atomic", write)
        with contextlib.suppress(OSError):
            assert _deck(out, *rated, sets=sets) != 0
    assert written[0] == "check.json" and (out / "tension/main.k").is_file() and not (out / "shear").exists()
    assert _deck(out, *rated, sets=sets) == 0 and (out / "shear_rate/material.k").is_file()


def test_check_file_of_another_version(tmp_path, capsys):
    out = tmp_path / "chk"
    assert _deck(out) == 0
    (out / "check.json").write_text(json.dumps({**_check(out), "schema": 1}), encoding="utf-8")
    assert main(["cohesive", "compare", str(out)]) == 3 and "다시 만드세요" in capsys.readouterr().err
    assert _deck(out) == 0 and _check(out)["schema"] == 2

"""단계 26 §9 `matfit cohesive deck·compare`: 폴더·기댓값·카드, 종료 코드, 폴더 거절. 결과는 합성(법칙으로 만든 외부 일)."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.cohesive import ModeLaw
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
    return external_work(law, H, c["rate"], c["velocity_mm_s"], c["end_time_s"])


def test_deck_folders_and_expected_values(tmp_path, capsys):
    out = tmp_path / "chk"
    assert _deck(out) == 0
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "check.json", "shear/main.k", "shear/material.k", "tension/main.k", "tension/material.k"]
    d = _check(out)
    assert d["values"] == {"rho": 1.012e-9, "nu": 0.49, "static_e": 0.45, "coh_t0": 0.5, "coh_s0": 0.55,
                           "coh_g1c": 1.0, "coh_g2c": 2.0}
    for c, law in zip(d["cases"], (TENSION, SHEAR)):
        t, _d1, _d2, df = law.points(H)
        assert (c["max_stress_mpa"], c["fracture_energy_n_mm"]) == pytest.approx((t, law.energy))
        assert c["end_displacement_mm"] == pytest.approx(1.2 * df) and c["steps"] == 20_000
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
    assert main(["cohesive", "compare", str(out)]) == 1
    text = capsys.readouterr().out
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
    assert "추정 스텝 수" in capsys.readouterr().out

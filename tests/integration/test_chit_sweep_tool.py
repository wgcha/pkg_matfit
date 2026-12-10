"""`tools/chit_sweep.py` 점검 스크립트: quick·mesh 단계 1조건이 보고서를 쓰고, 기존 --work 폴더를 거부한다."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("chit_sweep_tool", ROOT / "tools" / "chit_sweep.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod                # dataclass가 모듈을 찾는다
    spec.loader.exec_module(mod)
    return mod


def test_quick_mesh_one_condition(tmp_path, capsys):
    work = tmp_path / "sweep"
    code = _tool().main(["--work", str(work), "--quick", "--conditions", "bend-front"])
    assert code in (0, 1)                       # 대역 시험기 판독 경고가 finding이면 1
    (out,) = [p for p in work.iterdir() if p.is_dir()]
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    cases = rep["cases"]
    assert [c["key"] for c in cases] == ["bend-front-base", "bend-front-v01", "bend-front-v02"]
    assert all(c["stages"]["generate"]["ok"] and c["mesh"]["ok"] for c in cases)
    assert {c["param"] for c in cases[1:]} == {"supports.span_mm"}
    assert all(e["ok"] for c in cases[1:] for e in c["expect"])      # 지지 중심이 span 변화만큼 이동
    assert rep["extra"]["determinism"]["mesh_fingerprint_same"] is True
    assert not [f for f in rep["findings"] if f["severity"] == "error"]
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "bend-front-v02" in md and "## Findings" in md
    assert rep["extra"]["rig"]["abs_path"] not in md                  # 시험기 절대 경로는 md에 쓰지 않는다
    assert str(out / "report.md") in capsys.readouterr().out


def test_refuses_non_empty_work(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    (work / "x.txt").write_text("x", encoding="utf-8")
    assert _tool().main(["--work", str(work)]) == 2
    assert sorted(p.name for p in work.iterdir()) == ["x.txt"]

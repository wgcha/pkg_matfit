"""단계 38 `matfit bend plastic`: 결과 JSON, 소성 표 파일, 종료 코드. 값은 공통 기준 데이터(가상)."""
from __future__ import annotations

import json
from pathlib import Path

from ap_pkg_matfit.cli import main

GOLDEN = json.loads((Path(__file__).parents[1] / "fixtures/standards/bending_3point_plastic_v1.json")
                    .read_text(encoding="utf-8"))


def _write(tmp_path: Path) -> Path:
    case = GOLDEN["cases"][0]
    one = case["specimens"][0]
    (tmp_path / "s1.csv").write_text(
        "mm,N\n" + "\n".join(f"{x},{y}" for x, y in zip(one["deflection_mm"], one["force_n"])), encoding="utf-8")
    item = {"label": "S-01", "curve": "s1.csv", **{k: one[k] for k in ("span_mm", "width_mm", "thickness_mm")}}
    path = tmp_path / "input.json"
    path.write_text(json.dumps({**case["options"], "specimens": [item]}), encoding="utf-8")
    return path


def test_bend_plastic_writes_table_once(tmp_path, capsys):
    src, table = _write(tmp_path), tmp_path / "table.csv"
    assert main(["--json", "bend", "plastic", str(src), "--table", str(table)]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["procedure"] == GOLDEN["procedure"] and r["verification"] == "검증 전"
    assert len(table.read_text(encoding="utf-8").splitlines()) == 2 + len(r["table"])
    before = table.read_bytes()
    assert main(["bend", "plastic", str(src), "--table", str(table)]) == 3
    assert table.read_bytes() == before and "이미 있습니다" in capsys.readouterr().err


def test_bend_plastic_text_and_missing_curve(tmp_path, capsys):
    src = _write(tmp_path)
    assert main(["bend", "plastic", str(src)]) == 0
    assert "검증 전" in capsys.readouterr().out
    (tmp_path / "s1.csv").unlink()
    assert main(["bend", "plastic", str(src)]) == 4

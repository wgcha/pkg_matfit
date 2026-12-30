"""6번 탭 [소재 하중 저장(CSV)](계약 stage33-specimen-load §5)."""
from __future__ import annotations

import csv

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests.fixtures.make_project import submit_and_run


def test_save_the_specimen_load_where_the_user_picks(make_window, project, pump, tmp_path):
    app = project.app()
    run = submit_and_run(app, project.recipe_path)
    win = make_window(app)
    page = win.pages["report"]
    assert not page.load_btn.isEnabled() or page.run_id == run
    page.set_run(run)
    assert page.load_btn.isEnabled() and page.load_btn.text() == "소재 하중 저장(CSV)"
    starts: list[str] = []

    def pick(answer):  # noqa: ANN001, ANN202
        def choose(start: str) -> str:
            starts.append(start)
            return str(answer)
        return choose

    page.pick_save = pick("")                                       # 취소: 아무 일도 없다
    before = page.message.text()
    QTest.mouseClick(page.load_btn, Qt.LeftButton)
    assert page.message.text() == before and page._load_task is None and starts[0].endswith(f"{run}_specimen_load.csv")

    page.pick_save = pick(tmp_path / "하중")                          # 확장자를 안 적어도 .csv로
    QTest.mouseClick(page.load_btn, Qt.LeftButton)
    assert not page.load_btn.isEnabled()
    assert pump(lambda: page._load_task is None), page.message.text()
    out = tmp_path / "하중.csv"
    assert f"케이스 6개): {out}" in page.message.text() and page.load_btn.isEnabled()
    rows = list(csv.DictReader(out.read_text(encoding="utf-8").splitlines()))
    assert {r["case_id"] for r in rows} == {"bend_a_front", "bend_a_rear", "impact_a_30", "impact_a_44", "drop_a", "drop_b"}
    assert out.read_bytes() == (project.root / "runs" / run / "publish" / "specimen_load.csv").read_bytes()

    kept = tmp_path / "열린 파일.csv"                               # 바꿀 수 없는 자리: 있던 것은 그대로, 임시 파일도 남지 않는다
    kept.mkdir()
    page.pick_save = pick(kept)
    QTest.mouseClick(page.load_btn, Qt.LeftButton)
    assert pump(lambda: page._load_task is None) and "저장하지 못했습니다" in page.message.text()
    assert kept.is_dir() and not list(tmp_path.glob("*.tmp"))
    page.pick_save = pick(tmp_path / "없는 폴더" / "a.csv")
    QTest.mouseClick(page.load_btn, Qt.LeftButton)
    assert pump(lambda: page._load_task is None) and "저장하지 못했습니다" in page.message.text() and page.load_btn.isEnabled()
    page.set_run(None)
    assert not page.load_btn.isEnabled()

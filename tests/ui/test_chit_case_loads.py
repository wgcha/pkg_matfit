"""소형충격 탭 '케이스별 하중': CHIT 케이스 팁 초기 속도·질량을 GUI에서 고친다(3점굽힘 탭은 굽힘 케이스만)."""
from __future__ import annotations

from tests.fixtures.chit_project import make_chit_project


def _model(make_window, tmp_path):  # noqa: ANN001
    app = make_chit_project(tmp_path / "c", datasets=False).app()
    win = make_window(app)
    return app, win.pages["model"]


def test_chit_tab_lists_chit_cases_only(make_window, tmp_path) -> None:  # noqa: ANN001
    app, page = _model(make_window, tmp_path)
    chit_ids = [c.case_id for c in app.project_service.load().cases if "chit" in c.test_id]
    assert chit_ids
    assert [c.case_id for c in page.chit.loads.cases] == chit_ids
    assert page.bend.jig_editor.loads.cases == []          # 숨은 3점굽힘 탭에 CHIT 하중이 있으면 안 된다
    assert page.chit.tabs.tabText(page.chit.tab_index("loads")) == "케이스별 하중"
    assert page.bend.tabs.tabText(page.bend.tab_index("loads")) == "케이스별 하중"     # 두 시험 같은 자리·이름


def test_edit_velocity_and_save(make_window, tmp_path) -> None:  # noqa: ANN001
    app, page = _model(make_window, tmp_path)
    panel = page.chit
    cid = panel.loads.cases[0].case_id
    assert not panel.load_save_btn.isEnabled()
    panel.loads.set_cell(cid, "velocity", "3000")
    assert panel.load_save_btn.isEnabled()
    assert panel.save_loads()
    assert dict(app.project_service.load().case(cid).load)["velocity"] == 3000.0
    assert not panel.load_save_btn.isEnabled()
    assert "저장" in panel.load_message.text()


def test_invalid_velocity_not_saved(make_window, tmp_path) -> None:  # noqa: ANN001
    app, page = _model(make_window, tmp_path)
    panel = page.chit
    cid = panel.loads.cases[0].case_id
    before = dict(app.project_service.load().case(cid).load)["velocity"]
    panel.loads.set_cell(cid, "velocity", "-1")
    assert not panel.save_loads()
    assert dict(app.project_service.load().case(cid).load)["velocity"] == before
    assert "0보다 큰" in panel.load_message.text()

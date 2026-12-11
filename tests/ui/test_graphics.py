"""그래픽 위젯 스모크(offscreen): 3D 메쉬 뷰어, 실행 모니터(플로차트·수렴·후보 강조), 데모 띠."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt

from ap_pkg_matfit.ui.mesh_view import MeshViewer
from tests.ui.test_ui_smoke import run_worker_thread, submit_auto


def _not_blank(widget) -> bool:
    img = widget.grab().toImage()
    colors = {img.pixel(x, y) for x in range(0, img.width(), 7) for y in range(0, img.height(), 7)}
    return img.width() > 0 and len(colors) > 3


def test_mesh_viewer_loads_model_preview_and_redraws_on_rotate(make_window, project, pump, qapp):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    win.tabs.setCurrentWidget(page)
    page.sub_tabs.setCurrentIndex(page.bend_tab_index)   # 모델 보기는 3점굽힘 하위 탭에 있다
    page.picker.set_path(project.recipe_path)
    page.cases.item(0).setCheckState(Qt.Checked)
    page.generate_btn.click()
    run_worker_thread(app)
    assert pump(lambda: page.viewer.canvas.faces.shape[0] > 0, 30.0), page.viewer.info.text()
    pv = app.run_service.model_preview(page.panel.run_id, page._summaries[0]["model_id"])
    assert pv.elements.shape[1] == 8 and pv.elements.max() < len(pv.nodes) and len(pv.parts) >= 3
    canvas = page.viewer.canvas
    canvas.resize(500, 360)
    assert _not_blank(canvas)
    before = canvas.paint_count
    canvas.rotate(30, 10)
    canvas.repaint()
    assert canvas.paint_count > before
    for name, b in page.viewer.view_buttons.items():
        b.click()
        assert (canvas.yaw, canvas.pitch) != (None, None)
    page.viewer.edges_check.setChecked(False)
    assert not canvas.show_edges
    page.view_tabs.setCurrentIndex(1)               # xz 단면
    assert page.section_fig.axes


def test_mesh_viewer_standalone_block():
    v = MeshViewer()
    nodes = np.array([[i, j, k] for k in range(2) for j in range(2) for i in range(3)], dtype=float)
    els = np.array([[0, 1, 4, 3, 6, 7, 10, 9], [1, 2, 5, 4, 7, 8, 11, 10]])
    pv = type("P", (), {"model_id": "m", "nodes": nodes, "elements": els, "element_part_ids": np.array([1, 2]),
                        "parts": ((1, "emc", "layer", "emc"), (2, "punch", "jig", None))})()
    v.set_preview(pv)
    v.resize(400, 300)
    assert v.canvas.faces.shape == (10, 4) and _not_blank(v.canvas)
    assert [n for n, _ in v.canvas.legend] == ["층 emc", "가압 지그"]


def test_auto_monitor_flowchart_convergence_and_pick(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    rid = submit_auto(win, project.recipe_path)
    panel = win.pages["auto"].panel
    assert panel.demo_banner.isVisibleTo(panel)                  # Mock 솔버 → 데모 데이터 띠
    run_worker_thread(app)
    assert pump(lambda: str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings"), 30.0)
    assert pump(lambda: panel.tracker.node("approve").state in ("running", "done"), 10.0)
    assert all(n.state == "done" for n in panel.tracker.nodes[:-1])
    panel.stage_combo.setCurrentText("static_fit")
    panel.refresh_graphics()
    assert panel.convergence.figure.axes and len(panel.params.rows) == 2
    cid = panel.convergence._ids[0]                              # noqa: SLF001 - 시험에서 클릭 대상 확인
    panel.convergence.candidate_picked.emit(cid)
    assert panel.selected == cid
    assert any(ln.get_label() == f"선택 {cid}" for ln in panel.overlay.figure.axes[0].lines) or \
        cid == panel.params.candidate_id
    win.tabs.setCurrentWidget(win.pages["report"])
    rep = win.pages["report"]
    assert pump(lambda: rep.run_id == rid and rep.kpi_cards[0].value.text() != "-", 15.0)
    assert rep.demo_banner.isVisibleTo(rep) and rep.stepper.states[0] == "current"

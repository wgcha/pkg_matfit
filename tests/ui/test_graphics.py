"""그래픽 위젯 스모크(offscreen): 3D 메쉬 뷰어, 실행 모니터(플로차트·수렴·후보 강조), 데모 띠."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.ui.mesh_view import MeshViewer
from tests.ui.test_ui_smoke import run_worker_thread, submit_auto


def _not_blank(widget) -> bool:
    img = widget.grab().toImage()
    colors = {img.pixel(x, y) for x in range(0, img.width(), 7) for y in range(0, img.height(), 7)}
    return img.width() > 0 and len(colors) > 3


def test_mesh_viewer_loads_model_preview_and_redraws_on_rotate(make_window, project, pump, qapp):
    app = project.app()
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)       # 3D 미리보기는 3점굽힘 하위 탭(공통 틀 오른쪽)에 있다
    page = mp.bend
    assert page.new_method() == "bend_std"                # 굽힘 미리보기 = 시험 레시피 × 적용 PKG(메쉬·검사만)
    page.generate_btn.click()
    assert pump(lambda: not page.task_busy() and page.viewer.canvas.faces.shape[0] > 0, 60.0), page.message.text()
    pv = page._shown[0].arrays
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
    page.view_tabs.setCurrentIndex(1)               # 단면(xz)
    assert page.section_fig.axes


def test_mesh_viewer_standalone_block(qapp):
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


def test_monitor_case_switch_draws_that_cases_curves_at_once(make_window, project, pump):
    """케이스를 바꾸면 그 케이스의 해석 곡선을 바로 그린다(다음 잡이 끝나기를 기다리지 않음, 이슈 148). 단계·케이스 고르기는
    같은 강조 모양이다."""
    app = project.app()
    win = make_window(app)
    rid = submit_auto(win, project.recipe_path)
    panel = win.pages["auto"].panel
    run_worker_thread(app)
    assert pump(lambda: str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings"), 30.0)
    assert all(w.property("picker") for w in (panel.stage_combo, panel.overlay.case_combo))
    panel.stage_combo.setCurrentText("static_fit")
    combo = panel.overlay.case_combo
    panel.refresh_graphics()
    assert combo.count() >= 2, "두 케이스 이상인 단계가 필요"
    assert f"케이스 {combo.count()}개" in combo.toolTip()

    def best_line() -> bool:
        return any(ln.get_label().startswith("최적 ") for ln in panel.overlay.figure.axes[0].lines)

    panel._curve_cache.clear()                                   # noqa: SLF001 - 처음 연 화면과 같게(읽은 곡선 없음)
    combo.setCurrentIndex(0)
    panel.refresh_graphics()
    assert best_line()
    combo.setCurrentIndex(1)
    combo.activated.emit(1)                                      # 새 이벤트 없이 케이스만 바꾼다
    assert best_line()
    cases = {combo.itemText(i) for i in range(combo.count())}
    assert {jid.rsplit(".", 1)[-1] for jid in panel._curve_cache} == cases    # noqa: SLF001 - 모든 케이스를 읽어 둔다


def test_monitor_shows_search_shift_line_per_stage(make_window, project):
    """adaptive_lhs@3 탐색 범위 이동 기록(SEARCH_SHIFTED)은 단계별 최근 한 줄로 보이고, 새 실행이면 지운다."""
    from ap_pkg_matfit.application.events import MessageCode, RunEvent

    win = make_window(project.app())
    panel = win.pages["auto"].panel
    panel.set_run("r1")
    assert not panel.search_label.isVisibleTo(panel)

    def ev(seq, stage, detail):
        return RunEvent("r1", seq, "", stage, None, "running", 1, 10, MessageCode.SEARCH_SHIFTED, detail)

    panel.on_event(ev(1, "static_fit", "범위 이동 1단계: die.static_e ×2.5 (강성 비 2.5) — 새 중심 확인 평가"))
    panel.on_event(ev(2, "static_fit", "범위 이동 채택(ρ 1.00): 실측 지수 강성 1"))
    panel.on_event(ev(3, "impact_fit", "범위 유지: 초기점 예측 최적이 상자 안쪽 절반 안(최대 충격력 비 1.02)"))
    text = panel.search_label.text()
    assert panel.search_label.isVisibleTo(panel)
    assert "static_fit: 범위 이동 1단계" in text and "→ 범위 이동 채택" in text and "impact_fit: 범위 유지" in text
    for i in range(3):
        panel.on_event(ev(4 + i, "static_fit", f"DOE {i + 1}라운드 끝"))
    assert "1단계" not in panel.search_label.text()                      # 단계별 최근 3개만
    assert "탐색 범위" in panel.log.toPlainText()
    panel.set_run("r2")
    assert not panel.search_label.isVisibleTo(panel) and panel.search_label.text() == ""


def test_window_fits_small_screen_and_tabs_map_to_pages(make_window, project, qapp):
    """탭 페이지가 스크롤 영역 안에 있어 창을 노트북 화면(1280×720)보다 작게 줄일 수 있다. 탭 API는 페이지 기준."""
    win = make_window(project.app())
    assert win.minimumSizeHint().height() <= 720 and win.minimumSizeHint().width() <= 1280
    win.resize(1280, 700)
    qapp.processEvents()
    assert win.height() <= 720
    mon = win.pages["monitor"]
    win.tabs.setCurrentWidget(mon)
    assert win.tabs.currentWidget() is mon and win.tabs.widget(win.tabs.indexOf(mon)) is mon

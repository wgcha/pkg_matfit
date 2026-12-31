"""단계 16 PR C: PKG 탭 다단 블록(복합재) 화면 — 블록 표·층 표·실시간 검사·미리보기, 시험 패널 블록 단면·라벨·경고.

계약 docs/contracts/stage16c-pkg-ui.md §7.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QLabel

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.recipe_compiler import BLOCK_BEND_WARNING
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec, validate_package
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.model_editors import C_DX, C_DY, C_L, C_N, C_NAME, C_ON, C_RANGE
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO
from ap_pkg_matfit.ui.pkg_preview import block_rects, box_faces, chip_states, draw_plan_section, pick_block
from tests.fixtures.chit_project import confirm_chit_method, make_chit_project
from tests.fixtures.make_project import FakeClock, Sleeper

FAIL = QColor(theme.FAIL_BG)
# 3점 굽힘 템플릿용 2블록 PKG(굽힘 Mock 통합 시험과 같은 형상: 전면·후면 모두 검사 통과)
BEND_BLOCKS = PackageSpec("pkg_a", 14.0, 4.0, (
    Layer("sub", 0.2, "die"), Layer("top_die", 0.1, "die", block=1), Layer("top_emc", 0.2, "emc", block=1)),
    blocks=(Block("base", 14.0, 4.0), Block("top", 6.0, 2.0, 0, 0.5, 0.5)))
# CHIT 템플릿 pkg_pop(14×14, die·emc) 위 6×6 블록
CHIT_BLOCKS = PackageSpec("pkg_pop", 14.0, 14.0, (
    Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"),
    Layer("top_die", 0.1, "die", block=1), Layer("top_emc", 0.2, "emc", block=1)),
    blocks=(Block("base", 14.0, 14.0), Block("top", 6.0, 6.0, 0, 1.0, -0.5)))


def _model(make_window, app):  # noqa: ANN001
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    return win, mp, mp.package_editor


def _settle(pump) -> None:  # noqa: ANN001
    pump(lambda: False, 0.05)


def _steady_y(pump, widget, win) -> int:  # noqa: ANN001
    """배치가 자리를 잡은 뒤의 세로 위치. 글이 나온 직후에는 설명 줄이 빠지기 전의 자리(한 줄 아래)를 한 번 거치므로, 다섯 번
    이어서 같을 때까지 본다(느린 PC에서는 `_settle` 동안 이벤트가 한두 번만 돈다)."""
    seen: list[int] = []

    def same() -> bool:
        seen.append(widget.mapTo(win, QPoint(0, 0)).y())
        return len(seen) >= 5 and len(set(seen[-5:])) == 1
    assert pump(same, 5.0), seen
    return seen[-1]


def _type(pump, table, row: int, col: int, text: str) -> None:  # noqa: ANN001
    """실제 키 입력: 칸을 고르고 첫 키로 편집기를 연 뒤(QTest.keyClick) 나머지를 치고(keyClicks) Return."""
    table.setFocus()
    table.setCurrentCell(row, col)
    QTest.keyClick(table, text[0])
    assert table.state() == QAbstractItemView.EditingState
    if len(text) > 1:
        QTest.keyClicks(table.focusWidget(), text[1:])
    QTest.keyClick(table.focusWidget(), Qt.Key_Return)
    _settle(pump)


def _red(item) -> bool:  # noqa: ANN001
    bg = item.background()
    return bg.style() != Qt.NoBrush and bg.color() == FAIL


def _bend_app(tmp_path, pkg: PackageSpec | None = None):  # noqa: ANN001
    app = build_app(tmp_path / "bend", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(),
                                                                 launch_worker=False))
    pt.create_project(app.project_service, "bending_3point", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    if pkg is not None:
        app.project_service.update_package(pkg)
    return app


# ================================================================ 1. 1블록: 지금 폼 + 미리보기, 저장 바이트 불변

def test_single_block_screen_and_save_bytes_unchanged(make_window, project, pump):
    app = project.app()
    _win, mp, ed = _model(make_window, app)
    path = app.project_root / "project.json"
    before = path.read_bytes()
    assert ed.blocks_spin.value() == 1 and ed.blocks_spin.isVisibleTo(mp)
    assert not ed.block_box.isVisibleTo(mp) and not ed.layer_title.isVisibleTo(mp)
    # 미리보기·배치 검사는 블록 수와 상관없이 보인다(2026-12-15 사용자 요청: 1블록도 같게)
    assert mp.pkg_preview.isVisibleTo(mp) and mp.pkg_preview.check_card.isVisibleTo(mp)
    for w in (ed.length_spin, ed.width_spin, ed.layers_spin, ed.table):
        assert w.isVisibleTo(mp)
    assert mp.material_table.bounds_title.wordWrap()          # 탐색 범위 제목 줄바꿈(main 화면 그대로)
    assert mp.material_table.bounds.columnCount() == 7        # 절대 하한·상한 칸(stage17)도 그대로
    assert mp.pkg_save_btn.isEnabled() and ed.issues == ()
    assert mp.save_package(), mp.pkg_message.text()
    assert path.read_bytes() == before
    raw = json.loads(before)
    pkg = raw["packages"][0]
    assert "blocks" not in pkg and all("block" not in la for la in pkg["layers"])
    assert ed.package() == app.project_service.load().package(pkg["package_id"])


# ================================================================ 2. 블록 수 1→2→3

def test_block_count_rows_defaults_layers_and_materials(make_window, project, pump):
    app = project.app()
    _win, mp, ed = _model(make_window, app)
    base = ed.layers()
    ed.blocks_spin.setValue(2)
    _settle(pump)
    t = ed.block_table
    assert t.rowCount() == 2 and ed.block_mode and ed.selected_block == 1
    assert t.item(1, C_NAME).text() == "block2" and t.item(0, C_NAME).text() == "block1"
    assert float(t.item(1, C_L).text()) == 14.0 / 2 and float(t.item(1, 3).text()) == 2.0 / 2
    assert t.item(1, C_DX).text() == "0" and t.item(1, C_DY).text() == "0"
    assert ed.count_spin(1).value() == 1 and ed.on_combo(1).currentData() == 0
    assert not (t.item(0, C_DX).flags() & Qt.ItemIsEditable)          # 블록 1 dx·dy는 편집 불가
    assert t.item(1, C_RANGE).text() == "±3.5 · ±0.5"
    assert "−3.5 ~ 3.5 mm" in t.item(1, C_RANGE).toolTip()
    assert ed.table.rowCount() == 1 and ed.table.item(0, 1).text() == "b2_layer1"
    assert ed.layers()[-1] == Layer("b2_layer1", base[-1].thickness_mm, base[-1].material, True,
                                    base[-1].material_model, 1)
    assert [la.block for la in ed.layers()] == [0, 0, 1]
    assert not ed.length_spin.isVisibleTo(mp) and not ed.layers_spin.isVisibleTo(mp)
    assert mp.pkg_preview.isVisibleTo(mp) and ed.layer_title.text() == "블록 2 · block2 의 층"
    ed.blocks_spin.setValue(3)
    _settle(pump)
    assert t.rowCount() == 3 and ed.selected_block == 2
    assert ed.on_combo(2).currentData() == 1                         # 바로 앞 블록 윗면
    assert float(t.item(2, C_L).text()) == 3.5
    ed.set_cell(0, 3, "cu")                                              # 블록 3 층 재료 키
    _settle(pump)
    ed.select_block(0)
    assert [ed.table.item(r, 1).text() for r in range(ed.table.rowCount())] == [la.name for la in base]
    ed.select_block(2)
    assert ed.table.item(0, 3).text() == "cu"
    assert [la.block for la in ed.layers()] == [0, 0, 1, 2]
    assert set(mp.material_table.materials()) == {"die", "emc", "cu"}    # 모든 블록 재료 키의 합집합


def test_selecting_block_does_not_mark_unsaved(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, BEND_BLOCKS)
    _win, mp, ed = _model(make_window, app)
    assert ed.block_mode and ed.block_table.rowCount() == 2 and not mp.unsaved
    assert ed.package() == BEND_BLOCKS
    ed.select_block(1)
    ed.block_table.setCurrentCell(0, C_NAME)
    _settle(pump)
    assert ed.selected_block == 0 and not mp.unsaved
    assert mp._pkg_step()[0] == DONE                                     # noqa: SLF001


# ================================================================ 3. 실제 키 입력: 빨간 칸·저장 막기

def test_typed_offset_out_of_range_and_back(make_window, project, pump):
    app = project.app()
    _win, mp, ed = _model(make_window, app)
    ed.blocks_spin.setValue(2)
    _settle(pump)
    t = ed.block_table
    _type(pump, t, 1, C_DX, "6.5")
    assert t.item(1, C_DX).text() == "6.5"
    assert _red(t.item(1, C_DX)) and "허용 −3.5 ~ 3.5 mm" in t.item(1, C_DX).toolTip()
    assert t.item(1, C_RANGE).text() == "|dx| ≤ 3.5 초과"
    assert not mp.pkg_save_btn.isEnabled()
    assert "dx 6.5 mm" in mp.pkg_message.text()
    assert not mp.save_package()
    assert mp._pkg_step()[:2] == (REDO, "입력 오류")                       # noqa: SLF001
    chips = dict(mp.pkg_preview.chips())
    assert any("엣지" in k and not ok for k, ok in chips.items())
    _type(pump, t, 1, C_DX, "3")
    assert not _red(t.item(1, C_DX)) and t.item(1, C_RANGE).text() == "±3.5 · ±0.5"
    assert mp.pkg_save_btn.isEnabled() and ed.issues == () and mp.pkg_message.text() == ""
    # 이름 칸·층 두께 칸도 키 입력
    _type(pump, t, 1, C_NAME, "Top!")
    assert _red(t.item(1, C_NAME)) and not mp.pkg_save_btn.isEnabled()
    _type(pump, t, 1, C_NAME, "top")
    assert not _red(t.item(1, C_NAME)) and ed.layer_title.text() == "블록 2 · top 의 층"
    _type(pump, ed.table, 0, 2, "abc")
    assert _red(ed.table.item(0, 2)) and not mp.pkg_save_btn.isEnabled()
    _type(pump, ed.table, 0, 2, "0.25")
    assert not _red(ed.table.item(0, 2)) and mp.pkg_save_btn.isEnabled()
    assert ed.layers()[-1].thickness_mm == 0.25
    assert mp.save_package(), mp.pkg_message.text()
    saved = app.project_service.load().package("pkg_a")
    assert [b.name for b in saved.blocks] == ["block1", "top"] and saved.blocks[1].offset_x_mm == 3.0


# ================================================================ 4. 부모를 줄이면 자식 dx가 범위 밖(값은 그대로)

def test_shrinking_parent_makes_child_offset_red(make_window, project, pump):
    app = project.app()
    _win, mp, ed = _model(make_window, app)
    ed.blocks_spin.setValue(2)
    ed.set_block_cell(1, "offset_x_mm", "3")
    _settle(pump)
    assert ed.issues == ()
    ed.set_block_cell(0, "length_mm", "10")
    _settle(pump)
    t = ed.block_table
    assert ed.length_spin.value() == 10.0                                # 블록 1 = PKG 외곽(숨긴 스핀과 동기)
    assert t.item(1, C_DX).text() == "3" and _red(t.item(1, C_DX))      # dx는 몰래 잘리지 않는다
    assert t.item(1, C_RANGE).text() == "|dx| ≤ 1.5 초과"
    assert not mp.pkg_save_btn.isEnabled()


# ================================================================ 5. 나란히 놓기: 겹침 빨간 칸·칩, 변 맞닿음 통과

def test_side_by_side_overlap_and_touching(make_window, project, pump):
    app = project.app()
    _win, mp, ed = _model(make_window, app)
    ed.blocks_spin.setValue(3)
    for k, v in ((0, {"length_mm": "20", "width_mm": "20"}),
                 (1, {"length_mm": "6", "width_mm": "6", "offset_x_mm": "-4"}),
                 (2, {"length_mm": "6", "width_mm": "6", "offset_x_mm": "1", "on_block": "0"})):
        for key, text in v.items():
            ed.set_block_cell(k, key, text)
    _settle(pump)
    t = ed.block_table
    assert ed.on_combo(2).currentData() == 0
    assert [i.path for i in ed.issues] == ["package.blocks[2]"]
    assert _red(t.item(2, C_DX)) and _red(t.item(2, C_DY)) and t.item(2, C_RANGE).text() == "겹침"
    assert not _red(t.item(2, C_N))
    chips = dict(mp.pkg_preview.chips())
    assert chips["✕ 같은 윗면 겹침 없음"] is False
    ed.set_block_cell(2, "offset_x_mm", "2")                             # [−7, −1]과 [−1, 5]: 변만 맞닿음
    _settle(pump)
    assert ed.issues == () and not _red(t.item(2, C_DX)) and mp.pkg_save_btn.isEnabled()
    assert dict(mp.pkg_preview.chips())["✓ 같은 윗면 겹침 없음"] is True


# ================================================================ 6. 블록 사이 층 이름 중복, 같은 재료 키 다른 모델

def test_duplicate_layer_name_and_material_mode_across_blocks(make_window, project, pump):
    app = project.app()
    _win, mp, ed = _model(make_window, app)
    first = ed.layers()[0]
    ed.blocks_spin.setValue(2)
    _settle(pump)
    ed.set_cell(0, 1, first.name)                                        # 블록 2 층 이름 = 블록 1 층 이름
    _settle(pump)
    assert _red(ed.table.item(0, 1))
    assert _red(ed.block_table.item(0, C_N))                             # 안 보이는 블록 1의 같은 이름 → 층 수 칸
    assert dict(mp.pkg_preview.chips())["✕ 층 이름 유일"] is False
    assert not mp.pkg_save_btn.isEnabled()
    ed.set_cell(0, 1, "b2_top")
    ed.set_cell(0, 3, first.material)
    ed.set_mode(0, "elastic")                                            # 블록 1의 같은 재료 키는 자동
    _settle(pump)
    assert [i.path for i in ed.issues] == ["package.layers[2].material_model"]
    assert "모드" in ed.table.cellWidget(0, 4).toolTip()                 # 콤보는 툴팁·칩으로만
    assert dict(mp.pkg_preview.chips())["✕ 같은 재료 이름 = 같은 재료 모델"] is False
    assert not mp.pkg_save_btn.isEnabled()
    ed.set_mode(0, "auto")
    _settle(pump)
    assert ed.issues == () and mp.pkg_save_btn.isEnabled()


# ================================================================ 7. ▲/▼는 블록 안에서만

def test_move_layer_stays_inside_block(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, BEND_BLOCKS)
    _win, mp, ed = _model(make_window, app)
    ed.select_block(1)
    assert [ed.table.item(r, 1).text() for r in range(2)] == ["top_die", "top_emc"]
    assert not ed.move_layer(0, -1)                                      # 블록 2 첫 층은 블록 1로 못 간다
    assert ed.move_layer(1, -1)
    assert [(la.name, la.block) for la in ed.layers()] == [("sub", 0), ("top_emc", 1), ("top_die", 1)]
    assert "층 1 = 놓이는 블록 윗면" in ed.up_btn.toolTip()
    ed.select_block(0)
    assert not ed.move_layer(0, +1)                                      # 블록 1은 층 1개
    assert mp.unsaved


# ================================================================ 8. 저장 → 다시 읽기, 단계 ①·재확정 안내

def test_save_reload_and_reconfirm_notice(make_window, tmp_path, pump):
    app = make_chit_project(tmp_path / "c", datasets=False).app()
    assert confirm_chit_method(app) == ("pop_rear--pkg_pop",)        # CHIT 방법 × pkg_pop 확정
    _win, mp, ed = _model(make_window, app)
    pkg_state = lambda: mp._pkg_step()[0]  # noqa: E731, SLF001
    assert pkg_state() == DONE
    ed.blocks_spin.setValue(2)
    for key, text in (("name", "top"), ("length_mm", "6"), ("width_mm", "6"), ("offset_x_mm", "1"),
                      ("offset_y_mm", "-0.5")):
        ed.set_block_cell(1, key, text)
    ed.set_cell(0, 1, "top_emc")
    _settle(pump)
    assert mp._pkg_step()[:2] == (REDO, "미저장")   # noqa: SLF001
    assert mp.save_package(), mp.pkg_message.text()
    assert "다시" in mp.pkg_message.text()                               # 확정 조합과 형상이 달라짐 → 재확정
    assert mp.chit.matrix.cell("pop_rear", "pkg_pop").state == "재확정 필요"
    saved = app.project_service.load().package("pkg_pop")
    assert [b.name for b in saved.blocks] == ["block1", "top"] and saved.blocks[1] == Block("top", 6, 6, 0, 1, -0.5)
    assert pkg_state() == DONE
    mp.reload_project()
    _settle(pump)
    assert ed.package() == saved and not mp.unsaved
    ed.set_block_cell(1, "offset_x_mm", "0.5")                           # dx 편집 → ① 미저장
    _settle(pump)
    assert pkg_state() == REDO
    assert mp.save_package(), mp.pkg_message.text()
    assert pkg_state() == DONE
    assert app.project_service.load().package("pkg_pop").blocks[1].offset_x_mm == 0.5


# ================================================================ 9. 2→1 저장, 줄였다 다시 늘리면 복원

def test_shrink_restore_and_save_single_block(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, BEND_BLOCKS)
    _win, mp, ed = _model(make_window, app)
    ed.select_block(1)
    ed.set_cell(0, 2, "0.15")
    ed.blocks_spin.setValue(1)
    _settle(pump)
    assert not ed.block_mode and ed.layers() == [Layer("sub", 0.2, "die")]
    assert ed.length_spin.isVisibleTo(mp) and mp.pkg_preview.isVisibleTo(mp)      # 1블록도 미리보기는 그대로
    assert mp.material_table.bounds_title.wordWrap()          # 블록 → 1블록으로 돌아와도 main 화면 그대로
    ed.blocks_spin.setValue(2)                                           # 저장 전 다시 늘리면 지운 값을 되살린다
    _settle(pump)
    pkg = ed.package()
    assert pkg.blocks == BEND_BLOCKS.blocks
    assert [la.thickness_mm for la in pkg.layers] == [0.2, 0.15, 0.2]
    ed.blocks_spin.setValue(1)
    _settle(pump)
    assert mp.pkg_save_btn.isEnabled() and mp.save_package(), mp.pkg_message.text()
    raw = json.loads((app.project_root / "project.json").read_bytes())["packages"][0]
    assert "blocks" not in raw and [la["name"] for la in raw["layers"]] == ["sub"]
    assert all("block" not in la for la in raw["layers"])


def test_single_block_package_reads_as_one_block(make_window, tmp_path, pump):
    one = PackageSpec("pkg_a", 14.0, 4.0, (Layer("sub", 0.2, "die"),), blocks=(Block("base", 14.0, 4.0),))
    app = _bend_app(tmp_path, one)
    _win, mp, ed = _model(make_window, app)
    assert not ed.block_mode and ed.load_changed and mp.unsaved          # 저장하면 blocks 키를 뺀다 → 미저장
    assert mp.save_package(), mp.pkg_message.text()
    raw = json.loads((app.project_root / "project.json").read_bytes())["packages"][0]
    assert "blocks" not in raw


def test_service_guard_keeps_blocks_unless_editor(tmp_path):
    app = _bend_app(tmp_path, BEND_BLOCKS)
    ps = app.project_service
    flat = replace(BEND_BLOCKS, blocks=(), layers=(Layer("sub", 0.2, "die"),))
    with pytest.raises(MatfitError) as e:
        ps.update_package(flat)
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert ps.update_package(flat, allow_drop_blocks=True).package("pkg_a") == flat
    with pytest.raises(MatfitError):                                     # 새 PKG ID는 21자 이하
        ps.update_package(replace(flat, package_id="p" * 22))
    assert ps.update_package(replace(flat, package_id="p" * 21)).package("p" * 21) is not None


# ================================================================ 10. 굽힘 단면 블록 경로·검사 라벨·안내

def _block_summary() -> dict:
    lay = [{"name": "sub", "thickness_mm": 0.2, "material": "die"}]
    top = [{"name": "top_die", "thickness_mm": 0.1, "material": "die", "block": 1},
           {"name": "top_emc", "thickness_mm": 0.2, "material": "emc", "block": 1}]
    return {
        "case": {"case_id": "bend_front"}, "package": {"length_mm": 14.0, "layers": lay + top},
        "layer_z": [0.0, 0.2], "mesh_spec": {"target_size_x_mm": 0.5, "max_size_z_mm": 0.1},
        "jigs": [{"role": "support", "center_x": -5.0, "center_z": -1.0, "radius": 1.0},
                 {"role": "support", "center_x": 5.0, "center_z": -1.0, "radius": 1.0},
                 {"role": "punch", "center_x": 0.0, "center_z": 1.51, "radius": 1.0}],
        "blocks": [{"name": "base", "index": 0, "on_block": -1, "x0": -7.0, "x1": 7.0, "y0": 0.0, "y1": 4.0,
                    "layers": lay, "layer_z": [0.0, 0.2]},
                   {"name": "top", "index": 1, "on_block": 0, "x0": -2.5, "x1": 3.5, "y0": 1.5, "y1": 3.5,
                    "layers": top, "layer_z": [0.2, 0.3, 0.5]}],
    }


def test_draw_section_block_path_and_labels(qapp):
    from matplotlib.figure import Figure
    from matplotlib.patches import Circle, Rectangle

    from ap_pkg_matfit.ui import chit_model as cm
    from ap_pkg_matfit.ui.pages.jig_panel import CHECK_LABELS, FIXES, draw_section

    fig = Figure()
    s = _block_summary()
    draw_section(fig, s)
    ax = fig.axes[0]
    assert len([p for p in ax.patches if isinstance(p, Rectangle)]) == 3     # 블록 층 사각형 1 + 2
    assert len([p for p in ax.patches if isinstance(p, Circle)]) == 3
    red = [ln for ln in ax.lines if ln.get_color() == "#DC2626"]
    assert len(red) == 1 and list(red[0].get_ydata()) == [0.2, 0.2]          # TIED = 블록 2 밑면
    texts = " ".join(t.get_text() for t in ax.texts)
    assert "t = 0.5 mm" in texts and "가압선 아래 최고 윗면 기준" in texts
    assert "간극 0.01 mm" in texts
    legacy = {k: v for k, v in s.items() if k != "blocks"}
    fig2 = Figure()
    draw_section(fig2, legacy)                                               # blocks 없으면 지금 경로
    assert len([p for p in fig2.axes[0].patches if isinstance(p, Rectangle)]) == 1
    assert CHECK_LABELS["tied_interface"] == "블록 TIED 면"
    assert CHECK_LABELS["min_inplane_size"] == "면내 최소 요소 폭"
    assert cm.CHECK_LABELS["tied_interface"] == "블록 TIED 면"
    assert cm.CHECK_LABELS["min_inplane_size"] == "면내 최소 요소 폭"
    assert FIXES["tied_interface"][0] == "pkg" and "시편 설계 탭 블록 크기·dx·dy" in FIXES["tied_interface"][2]
    assert FIXES["min_inplane_size"][0] == "conditions" and "스팬 이동" in FIXES["min_inplane_size"][2]


# ================================================================ 11. Mock 블록 굽힘 미리보기·CHIT 블록 생성

def test_bend_block_preview_rows_and_warning(make_window, tmp_path, pump):
    """블록 PKG 굽힘 미리보기(시험 레시피 × PKG, 메쉬·검사만): 검사 행에 블록 검사, 경고 줄에 보 이론 근사."""
    app = _bend_app(tmp_path, BEND_BLOCKS)
    win, mp, _ed = _model(make_window, app)
    bend = mp.bend
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    assert bend.new_method(), bend.message.text()
    assert BLOCK_BEND_WARNING in bend.warn_label.text() and bend.warn_label.isVisibleTo(bend)
    assert bend.apply_and_generate(), bend.message.text()
    assert pump(lambda: not bend.task_busy(), 120), bend.message.text()
    _settle(pump)
    rows = [bend.check_table.item(r, 0).text() for r in range(bend.check_table.rowCount())]
    assert "블록 TIED 면" in rows and "면내 최소 요소 폭" in rows
    assert "blocks" in bend._shown[0].summary                                      # noqa: SLF001
    assert bend.warn_label.isVisibleTo(bend) and BLOCK_BEND_WARNING in bend.warn_label.text()


def test_bend_preview_without_blocks_has_no_warning(make_window, tmp_path, pump):
    app = _bend_app(tmp_path)
    _win, mp, _ed = _model(make_window, app)
    assert mp.bend.new_method(), mp.bend.message.text()
    assert mp.bend.apply_and_generate(), mp.bend.message.text()
    assert pump(lambda: not mp.bend.task_busy(), 120)
    assert not mp.bend.warn_label.isVisibleTo(mp.bend) and mp.bend.warn_label.text() == ""


def test_chit_block_generate_labels_and_warning(make_window, tmp_path, pump):
    app = make_chit_project(tmp_path / "c", datasets=False).app()
    app.project_service.update_package(CHIT_BLOCKS)
    win, mp, _ed = _model(make_window, app)
    ch = mp.chit
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    ch.show_tab("jig")
    ch.set_load("compression", "front")
    ch.new_id_edit.setText("blk_front")
    assert ch.new_method() == "blk_front", ch.message.text()
    assert app.rig_recipes.method("blk_front").applies_to == ("pkg_pop",)
    ch.set_value("tip.offset_a_mm", 5.0)           # 팁 축이 윗 블록(a −2 ~ 4) 밖: 모서리에 먼저 닿음(경고)
    assert ch.generate(), ch.message.text()
    assert pump(lambda: not ch.busy, 120)
    _settle(pump)
    rows = [ch.check_table.item(r, 0).text() for r in range(ch.check_table.rowCount())]
    assert "블록 TIED 면" in rows and "면내 최소 요소 폭" in rows
    assert "모서리에 먼저 닿는다" in ch.warn_label.text() and ch.warn_label.isVisibleTo(ch)
    ch.set_value("tip.offset_a_mm", 1.0)
    assert ch.generate()
    assert not ch.warn_label.isVisibleTo(ch)                    # 새 미리보기 때 지운다
    assert pump(lambda: not ch.busy, 120)
    _settle(pump)
    assert not ch.warn_label.isVisibleTo(ch)


# ================================================================ 1블록 미리보기(2026-12-15 사용자 요청: 블록 모드와 같은 카드)

def _drawn(prev):  # noqa: ANN001, ANN202
    """미리보기에 그려진 블록 1 평면 사각형 (L, W)과 단면 층 높이(아래→위)."""
    from matplotlib.patches import Rectangle

    plan, sec = prev.fig.axes[:2]
    box = next(p for p in plan.patches if isinstance(p, Rectangle))
    return ((round(box.get_width(), 6), round(box.get_height(), 6)),
            [round(p.get_height(), 6) for p in sec.patches if isinstance(p, Rectangle)])


def _redrawn(pump, prev, n: int) -> None:  # noqa: ANN001
    """150 ms 모아 다시 그리기가 n번째 뒤로 한 번 더 돌 때까지."""
    assert pump(lambda: prev.draw_count > n and not prev._timer.isActive(), 5)    # noqa: SLF001


def _type_spin(pump, spin, text: str) -> None:  # noqa: ANN001
    """실제 키 입력: 스핀 글 전체 선택(Ctrl+A) → 숫자 → Return."""
    le = spin.lineEdit()
    spin.setFocus()
    QTest.keyClick(le, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClicks(le, text)
    QTest.keyClick(le, Qt.Key_Return)
    _settle(pump)


def test_single_block_preview_follows_typed_edits(make_window, project, pump):
    """1블록: 오른쪽 미리보기·배치 검사 카드가 보이고, 길이·폭·두께·층 이름 키 입력을 따라 다시 그린다.
    블록 사이 검사는 '해당 없음'(통과), 층 검사는 실제로 본다. 1블록 폼·[PKG 저장] 동작은 그대로."""
    app = project.app()
    win, mp, ed = _model(make_window, app)
    win.resize(1280, 720)
    prev = mp.pkg_preview
    _redrawn(pump, prev, 0)
    assert prev.isVisible() and prev.check_card.isVisible() and not ed.block_mode
    assert prev.title.text() == "PKG 미리보기" and prev.status.text() == "· pkg_a · 저장됨"
    assert prev.hint.text().startswith("1블록 = PKG 외곽")
    (L, W), layers = _drawn(prev)
    assert (L, W) == (ed.length_spin.value(), ed.width_spin.value())
    assert layers == [la.thickness_mm for la in ed.layers()]
    assert prev.chips() == [("✓ 블록 엣지 ⊂ 놓이는 블록 윗면 · 해당 없음", True),
                            ("✓ 블록 크기 ≤ 놓이는 블록 · 해당 없음", True), ("✓ 같은 윗면 겹침 없음 · 해당 없음", True),
                            ("✓ 층 이름 유일", True), ("✓ 같은 재료 이름 = 같은 재료 모델", True)]
    assert [lab.property("badge") for lab in prev.chip_labels] == ["neutral"] * 3 + ["success"] * 2
    legend = [t.get_text() for t in prev.fig.axes[0].get_legend().get_texts()]
    assert not any("TIED" in t for t in legend)                          # 1블록은 블록 사이 TIED 없음
    # 길이: 키 입력 + Return
    n = prev.draw_count
    _type_spin(pump, ed.length_spin, "12")
    _redrawn(pump, prev, n)
    assert _drawn(prev)[0] == (12.0, W) and prev.status.text() == "· pkg_a · 저장 안 됨"
    # 폭: ↑ 화살표(한 칸 = 1 mm)
    n = prev.draw_count
    ed.width_spin.setFocus()
    QTest.keyClick(ed.width_spin, Qt.Key_Up)
    _redrawn(pump, prev, n)
    assert _drawn(prev)[0] == (12.0, W + 1.0)
    # 두께: 층 표 칸 키 입력
    n = prev.draw_count
    _type(pump, ed.table, 0, 2, "0.45")
    _redrawn(pump, prev, n)
    assert _drawn(prev)[1] == [0.45] + layers[1:]
    # 3D 탭도 지금 값으로(보일 때만 다시 그림)
    n3 = prev.draw3d_count
    prev.tabs.setCurrentIndex(1)
    assert pump(lambda: prev.draw3d_count > n3, 3)
    prev.tabs.setCurrentIndex(0)
    # 층 이름 중복: 칩만 ✕·제목 '오류'(1블록 폼·저장 버튼·빨간 칸은 그대로)
    names = [la.name for la in ed.layers()]
    _type(pump, ed.table, 1, 1, names[0])
    _settle(pump)
    assert dict(prev.chips())["✕ 층 이름 유일"] is False and prev.status.text().endswith("오류 — 저장 불가")
    assert ed.issues == () and mp.pkg_save_btn.isEnabled() and not _red(ed.table.item(1, 1))
    _type(pump, ed.table, 1, 1, names[1])
    _settle(pump)
    assert dict(prev.chips())["✓ 층 이름 유일"] is True and prev.status.text() == "· pkg_a · 저장 안 됨"
    assert mp.save_package(), mp.pkg_message.text()
    _settle(pump)
    assert prev.isVisible() and prev.status.text() == "· pkg_a · 저장됨"
    saved = app.project_service.load().package("pkg_a")
    assert (saved.length_mm, saved.width_mm, saved.layers[0].thickness_mm) == (12.0, W + 1.0, 0.45)


class _HideCounter(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.hides = 0

    def eventFilter(self, _obj, event) -> bool:  # noqa: ANN001, N802 (Qt 이름)
        if event.type() == QEvent.Hide:
            self.hides += 1
        return False


def test_preview_stays_through_block_count_switch_1280x720(make_window, project, pump):
    """복합재 수 1 ↔ 2(키 ↑·↓): 미리보기가 한 번도 숨지 않고 나눔 비율(왼쪽 60 %)도 그대로. 1블록 화면도 1280×720에
    가로 스크롤 없이. 가져오기 화면(.k)은 지금처럼 미리보기 없음."""
    app = project.app()
    path = app.project_root / "project.json"
    before = path.read_bytes()
    win, mp, ed = _model(make_window, app)
    win.resize(1280, 720)
    _settle(pump)
    prev = mp.pkg_preview
    assert prev.isVisible() and not ed.block_mode
    assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
    page = mp.sub_tabs.widget(mp.pkg_tab_index)
    assert page.minimumSizeHint().width() <= 1280 - 40                   # 가로 스크롤 없이 폼·미리보기
    sizes = mp.pkg_split.sizes()
    assert abs(sizes[0] / sum(sizes) - 0.6) < 0.02, sizes
    counter = _HideCounter()
    prev.installEventFilter(counter)
    ed.blocks_spin.setFocus()
    QTest.keyClick(ed.blocks_spin, Qt.Key_Up)
    _settle(pump)
    assert ed.block_mode and prev.isVisible() and mp.pkg_split.sizes() == sizes
    assert prev.hint.text().startswith("회색 화살표") and len(prev.pkg.blocks) == 2
    n = prev.draw_count
    QTest.keyClick(ed.blocks_spin, Qt.Key_Down)
    _redrawn(pump, prev, n)
    assert not ed.block_mode and prev.isVisible() and mp.pkg_split.sizes() == sizes
    assert counter.hides == 0
    assert prev.pkg.blocks == () and prev.chips()[0] == ("✓ 블록 엣지 ⊂ 놓이는 블록 윗면 · 해당 없음", True)
    assert _drawn(prev)[0] == (ed.length_spin.value(), ed.width_spin.value())     # 다시 PKG 외곽 한 블록
    prev.removeEventFilter(counter)
    assert mp.save_package(), mp.pkg_message.text()                      # 1 → 2 → 1 뒤 저장도 바이트 불변
    assert path.read_bytes() == before
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("imported"))      # 가져오기 화면: 그대로(미리보기 없음)
    _settle(pump)
    assert not prev.isVisibleTo(mp)
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("layered"))
    _settle(pump)
    assert prev.isVisibleTo(mp)


def test_single_block_rects_and_chips():
    one = PackageSpec("p", 12.0, 8.0, (Layer("a", 0.3, "sub"), Layer("b", 0.2, "emc")))
    (r,) = block_rects(one)
    assert (r.x0, r.x1, r.y0, r.y1) == (-6.0, 6.0, -4.0, 4.0) and r.ok and r.on_block == -1 and r.allow is None
    assert r.layers == (("a", "sub", 0.0, 0.3), ("b", "emc", 0.3, 0.5))
    chips = chip_states(one, validate_package(one))
    assert [c.label for c in chips] == ["블록 엣지 ⊂ 놓이는 블록 윗면", "블록 크기 ≤ 놓이는 블록", "같은 윗면 겹침 없음",
                                        "층 이름 유일", "같은 재료 이름 = 같은 재료 모델"]
    assert [c.na for c in chips] == [True, True, True, False, False] and all(c.ok for c in chips)
    dup = replace(one, layers=(one.layers[0], replace(one.layers[1], name="a")))
    assert not {c.label: c for c in chip_states(dup, validate_package(dup))}["층 이름 유일"].ok
    mode = Issue(ErrorCode.INVALID_INPUT, "package.layers[1].material_model", "아무 글")
    assert not {c.label: c for c in chip_states(one, (mode,))}["같은 재료 이름 = 같은 재료 모델"].ok


# ================================================================ 12. 1280×720, 순수 함수

def test_block_mode_fits_1280x720(make_window, tmp_path, pump, qapp):
    app = _bend_app(tmp_path, BEND_BLOCKS)
    win, mp, ed = _model(make_window, app)
    win.resize(1280, 720)
    _settle(pump)
    assert ed.block_mode and mp.pkg_preview.isVisibleTo(mp)
    assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
    page = mp.sub_tabs.widget(mp.pkg_tab_index)
    assert page.minimumSizeHint().width() <= 1280 - 40                   # 가로 스크롤 없이 블록 표·미리보기
    assert ed.block_box.height() >= ed.block_box.minimumSizeHint().height()   # 표가 겹쳐 눌리지 않음
    for c in range(9):
        assert ed.block_table.columnWidth(c) > 0
    left, right = mp.pkg_split.sizes()                                    # 첫 배치 뒤에도 왼쪽 60 %
    assert abs(left / (left + right) - 0.6) < 0.02, (left, right)
    assert not ed.block_table.horizontalScrollBar().isVisible()           # 블록 표 열이 다 보임(허용 범위까지)


def test_block_rects_and_pick():
    pkg = PackageSpec("p", 20.0, 20.0, (Layer("a", 0.3, "sub"), Layer("b", 0.2, "emc", block=1),
                                        Layer("c", 0.1, "die", block=2)),
                      blocks=(Block("base", 20, 20), Block("top", 10, 10, 0, 3.0, -2.0),
                              Block("chip", 4, 4, 1, 1.0, 1.0)))
    r = block_rects(pkg)
    assert [x.name for x in r] == ["base", "top", "chip"]
    assert (r[1].x0, r[1].x1, r[1].y0, r[1].y1) == (-2.0, 8.0, -7.0, 3.0)
    assert (r[2].cx, r[2].cy) == (4.0, -1.0)                              # 누적 dx·dy
    assert (r[1].z0, r[1].z1) == (0.3, 0.5) and r[2].z0 == pytest.approx(0.5)
    assert r[1].allow == (5.0, 5.0) and r[2].allow == (3.0, 3.0) and r[0].allow is None
    assert r[1].layers == (("b", "emc", 0.3, 0.5),)
    assert all(x.ok for x in r)
    assert pick_block(r, 4.0, -1.0) == 2 and pick_block(r, 0.0, 0.0) == 1 and pick_block(r, -9, 9) == 0
    assert pick_block(r, 30, 30) == -1
    bad = replace(pkg, blocks=(pkg.blocks[0], replace(pkg.blocks[1], offset_x_mm=float("nan")), pkg.blocks[2]))
    rb = block_rects(bad)
    assert rb[0].ok and not rb[1].ok and not rb[2].ok                    # NaN 블록(과 그 위 블록)은 건너뛴다
    nodes, faces, colors, legend = box_faces(r, 10.0)
    assert faces.shape == (18, 4) and nodes.shape == (24, 3) and len(colors) == 18
    assert nodes[:, 2].max() == pytest.approx(6.0) and [m for m, _c in legend] == ["sub", "emc", "die"]
    assert box_faces(rb, 1.0)[1].shape == (6, 4)


def test_chip_states_from_paths():
    ok = PackageSpec("p", 20.0, 20.0, (Layer("a", 0.3, "sub"), Layer("b", 0.2, "emc", block=1),
                                       Layer("c", 0.1, "die", block=2)),
                     blocks=(Block("base", 20, 20), Block("left", 6, 6, 0, -4.0), Block("right", 6, 6, 0, 2.0)))
    chips = chip_states(ok, validate_package(ok))
    assert [c.label for c in chips] == ["블록 2 엣지 ⊂ 블록 1 윗면", "블록 3 엣지 ⊂ 블록 1 윗면",
                                        "블록 크기 ≤ 놓이는 블록", "같은 윗면 겹침 없음", "층 이름 유일",
                                        "같은 재료 이름 = 같은 재료 모델"]
    assert all(c.ok for c in chips)
    over = replace(ok, blocks=(ok.blocks[0], replace(ok.blocks[1], offset_x_mm=-8.5), ok.blocks[2]))
    c = {x.label: x for x in chip_states(over, validate_package(over))}
    assert not c["블록 2 엣지 ⊂ 블록 1 윗면 (x −1.5 mm 넘침)"].ok
    lap = replace(ok, blocks=(ok.blocks[0], ok.blocks[1], replace(ok.blocks[2], offset_x_mm=1.0)))
    c = {x.label: x for x in chip_states(lap, validate_package(lap))}
    assert not c["같은 윗면 겹침 없음"].ok and c["블록 3 엣지 ⊂ 블록 1 윗면"].ok
    big = replace(ok, blocks=(ok.blocks[0], replace(ok.blocks[1], length_mm=30.0), ok.blocks[2]))
    assert not {x.label: x for x in chip_states(big, validate_package(big))}["블록 크기 ≤ 놓이는 블록"].ok
    stack = replace(ok, blocks=(ok.blocks[0], ok.blocks[1], replace(ok.blocks[2], on_block=1, length_mm=4,
                                                                      width_mm=4, offset_x_mm=0.0)))
    assert "같은 윗면 겹침 없음" not in [x.label for x in chip_states(stack, ())]   # 형제가 없으면 칩 없음
    # 검사 문구가 아니라 경로로 판정한다: 같은 재료 키 다른 모델
    mode = Issue(ErrorCode.INVALID_INPUT, "package.layers[2].material_model", "아무 글")
    assert not {x.label: x for x in chip_states(ok, (mode,))}["같은 재료 이름 = 같은 재료 모델"].ok
    dup = replace(ok, layers=(ok.layers[0], replace(ok.layers[1], name="a"), ok.layers[2]))
    assert not {x.label: x for x in chip_states(dup, ())}["층 이름 유일"].ok


# ================================================================ 검증 결함 보완(칸 위젯·새 블록 층·1블록 줄·평면 글·검사 줄)

def _in_cell(table, row: int, col: int, w) -> bool:  # noqa: ANN001
    """칸 위젯 `w`가 칸(visualRect) 안에 다 들어가는가(뷰포트 좌표)."""
    cell = table.visualRect(table.model().index(row, col))
    r = QRect(w.mapTo(table.viewport(), QPoint(0, 0)), w.size())
    return cell.contains(r)


def test_block_cell_widgets_fit_cells_1280x720(make_window, project, pump):
    """놓이는 곳 콤보·층 수 스핀이 칸 안에 다 보인다(테마 칸 안쪽 여백에 잘리거나 눌리지 않음). 다른 표는 그대로."""
    app = project.app()
    win, mp, ed = _model(make_window, app)
    win.resize(1280, 720)
    ed.blocks_spin.setValue(3)
    _settle(pump)
    t = ed.block_table
    for k in range(3):
        sp = ed.count_spin(k)
        assert _in_cell(t, k, C_N, sp), (k, sp.geometry())
        assert sp.height() >= sp.sizeHint().height() and sp.width() >= sp.minimumSizeHint().width()
        if k == 0:
            assert ed.on_combo(0) is None
            continue
        combo = ed.on_combo(k)
        assert _in_cell(t, k, C_ON, combo), (k, combo.geometry())
        assert combo.height() >= combo.sizeHint().height() and combo.width() >= combo.minimumSizeHint().width()
        top = combo.mapTo(t.viewport(), QPoint(0, 0)).y()
        assert top + combo.height() <= t.viewport().height()                # 표 높이 안(세로 스크롤 없음)
    # 층 표(다른 표)는 테마 대리자 그대로
    assert type(ed.table.itemDelegate()) is not type(t.itemDelegate())


def test_new_block_first_layer_copies_placed_on_block(make_window, project, pump):
    """새 블록 첫 층 = 놓이는 블록(바로 앞 블록)의 마지막 층 두께·재료·모델(블록 3은 블록 2에서)."""
    app = project.app()
    _win, _mp, ed = _model(make_window, app)
    ed.blocks_spin.setValue(2)
    _settle(pump)
    ed.set_cell(0, 2, "0.07")
    ed.set_cell(0, 3, "cu")
    ed.set_mode(0, "elastic")
    _settle(pump)
    ed.blocks_spin.setValue(3)
    _settle(pump)
    assert ed.on_combo(2).currentData() == 1
    assert ed.layers()[-1] == Layer("b3_layer1", 0.07, "cu", True, "elastic", 2)
    assert ed.issues == ()


def test_single_block_layer_order_row_unchanged(make_window, project, pump):
    """1블록: '층 순서' 줄은 예전처럼 왼쪽 끝에서 시작(숨긴 블록 제목의 여백이 남지 않음). 블록 모드는 제목 뒤 여백."""
    app = project.app()
    win, _mp, ed = _model(make_window, app)
    win.resize(1280, 720)
    _settle(pump)
    order = next(w for w in ed.findChildren(QLabel) if w.text() == "층 순서")
    assert not ed.layer_title.isVisible()
    assert order.geometry().x() == ed.table.geometry().x() == 0
    assert ed.up_btn.geometry().x() > order.geometry().right()
    ed.blocks_spin.setValue(2)
    _settle(pump)
    assert ed.layer_title.isVisible()
    assert order.geometry().x() >= ed.layer_title.geometry().x() + ed.layer_title.sizeHint().width()
    assert order.geometry().x() - (ed.layer_title.geometry().x() + ed.layer_title.fontMetrics().horizontalAdvance(
        ed.layer_title.text())) >= 8
    ed.blocks_spin.setValue(1)
    _settle(pump)
    assert order.geometry().x() == 0


def test_live_issue_line_under_block_table(make_window, project, pump):
    """검사 한 줄(첫 문구 + " 외 N건")이 블록 표 바로 밑(1280×720 첫 화면)에 보인다. dx가 숫자가 아니면 허용 범위 칸 '숫자가 아님'."""
    app = project.app()
    win, mp, ed = _model(make_window, app)
    win.resize(1280, 720)
    ed.blocks_spin.setValue(2)
    _settle(pump)
    assert not ed.issue_label.isVisibleTo(mp)
    t = ed.block_table
    _type(pump, t, 1, C_DX, "6.5")
    lab = ed.issue_label
    assert lab.isVisibleTo(mp) and lab.text() == mp.pkg_message.text() and "dx 6.5 mm" in lab.text()
    assert lab.property("tone") == "danger"
    y = _steady_y(pump, lab, win)
    assert 0 < y and y + lab.height() <= 720 - win.statusBar().height()     # 스크롤 없이 보임
    assert lab.mapTo(ed, QPoint(0, 0)).y() >= t.mapTo(ed, QPoint(0, 0)).y() + t.height()
    _type(pump, t, 1, C_DX, "abc")
    assert _red(t.item(1, C_DX)) and t.item(1, C_RANGE).text() == "dx 숫자가 아님"
    _type(pump, t, 1, C_DY, "x")
    assert t.item(1, C_RANGE).text() == "dx 숫자가 아님 · dy 숫자가 아님"
    assert len(ed.issues) >= 2 and lab.text().endswith(f" 외 {len(ed.issues) - 1}건")
    assert lab.text() == mp.pkg_message.text()
    _type(pump, t, 1, C_DX, "3")
    _type(pump, t, 1, C_DY, "0")
    assert ed.issues == () and not lab.isVisibleTo(mp) and lab.text() == ""
    assert t.item(1, C_RANGE).text() == "±3.5 · ±0.5"


def _plan_text_boxes(pkg: PackageSpec, sel: int):  # noqa: ANN202
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(4.4, 4.3), dpi=100, layout="constrained")
    canvas = FigureCanvasAgg(fig)
    ax = draw_plan_section(fig, pkg, sel, validate_package(pkg))
    canvas.draw()
    r = canvas.get_renderer()
    texts = [t for t in ax.texts if t.get_visible() and t.get_text()]
    return ax, r, texts


def _overlap_px(a, b) -> float:  # noqa: ANN001
    w = min(a.x1, b.x1) - max(a.x0, b.x0) - 1.0
    h = min(a.y1, b.y1) - max(a.y0, b.y0) - 1.0
    return w * h if w > 0 and h > 0 else 0.0


@pytest.mark.parametrize("case", ["side_by_side", "out_of_range", "bend_like"])
def test_plan_labels_do_not_overlap(qapp, case):
    """평면 글(블록 이름·중심·dx·dy·엣지 여유·A)이 서로 겹치지 않고, 위 블록 이름은 자기 사각형 안. 허용 범위 글은 범례로."""
    base = (Layer("s", 0.3, "sub"), Layer("m", 0.2, "emc"))
    if case == "side_by_side":
        pkg = PackageSpec("p", 20.0, 20.0, base + (Layer("a1", 0.2, "die", block=1), Layer("b1", 0.2, "die", block=2),
                                                   Layer("c1", 0.2, "die", block=3)),
                          blocks=(Block("base", 20, 20), Block("chip_a", 8, 8, 0, -4.5, 4.5),
                                  Block("chip_b", 7, 7, 0, 5.0, -5.0), Block("chip_c", 5, 5, 0, -6.0, -6.0)))
        sel = 2
    elif case == "out_of_range":
        pkg = PackageSpec("p", 20.0, 20.0, base + (Layer("t", 0.2, "die", block=1),),
                          blocks=(Block("base", 20, 20), Block("top", 10, 10, 0, 6.5, -2.0)))
        sel = 1
    else:
        pkg = BEND_BLOCKS
        sel = 1
    ax, r, texts = _plan_text_boxes(pkg, sel)
    boxes = [(t.get_text(), t.get_window_extent(r)) for t in texts]
    assert len(boxes) >= 5
    for i, (ta, a) in enumerate(boxes):
        for tb, b in boxes[i + 1:]:
            assert _overlap_px(a, b) == 0, (ta, tb, a, b)
    names = {t.get_text(): t for t in texts if t.get_text().startswith("블록 ") and "중심" not in t.get_text()}
    rects = block_rects(pkg)
    for text, t in names.items():
        k = int(text.split()[1]) - 1
        if k == 0:
            continue
        bb = t.get_window_extent(r)
        disp = ax.transData.transform([(rects[k].x0, rects[k].y0), (rects[k].x1, rects[k].y1)])
        assert disp[0][0] - 1 <= bb.x0 and bb.x1 <= disp[1][0] + 1, (text, bb, disp)
        assert disp[0][1] - 1 <= bb.y0 and bb.y1 <= disp[1][1] + 1, (text, bb, disp)
    assert not any("허용" in t.get_text() for t in texts)
    legend = [x.get_text() for x in ax.get_legend().get_texts()]
    assert any(x.startswith(f"블록 {sel + 1} 중심 허용") for x in legend)


@pytest.mark.parametrize("sel", [1, 2, 3])
def test_section_tied_text_stays_beside_selected_block(qapp, sel):
    """단면 TIED 글은 선택 블록 옆 빈 칸(놓이는 블록 윗면, 나란한 형제 사이) 안에만: 형제 블록 층 위로 겹치지 않는다."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    pkg = PackageSpec("p", 20.0, 20.0, (Layer("s", 0.3, "sub"), Layer("m", 0.2, "emc"),
                                        Layer("a1", 0.15, "die", block=1), Layer("b1", 0.15, "die", block=2),
                                        Layer("c1", 0.2, "die", block=3)),
                      blocks=(Block("base", 20, 20), Block("chip_a", 5, 6, 0, -6.5, 0.0), Block("chip_b", 5, 6, 0, 0.0, 0.0),
                              Block("chip_c", 5, 6, 0, 6.5, 1.0)))
    fig = Figure(figsize=(4.4, 4.3), dpi=100, layout="constrained")
    canvas = FigureCanvasAgg(fig)
    draw_plan_section(fig, pkg, sel, validate_package(pkg))
    canvas.draw()
    r = canvas.get_renderer()
    sx = fig.axes[1]
    tied = [t for t in sx.texts if t.get_text().startswith("TIED")]
    rects = block_rects(pkg)
    s = rects[sel]
    sibs = [x for x in rects[1:] if x.index != sel]
    lo = max([rects[0].x0] + [x.x1 for x in sibs if x.x1 <= s.x0])
    hi = min([rects[0].x1] + [x.x0 for x in sibs if x.x0 >= s.x1])
    (dlo, _), (dhi, _) = sx.transData.transform([(lo, 0.0), (hi, 0.0)])
    for t in tied:
        bb = t.get_window_extent(r)
        assert dlo - 1 <= bb.x0 and bb.x1 <= dhi + 1, (t.get_text(), bb, dlo, dhi)

"""단계 34 오버몰드 화면: 블록 표 아래 체크박스(켜기·끄기·되돌리기), 저장, 검사 표시, 미리보기(계약 stage34 §6)."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from matplotlib.patches import Rectangle
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.ui.test_pkg_blocks_ui import _bend_app, _model, _red, _settle

from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec, validate_package
from ap_pkg_matfit.ui.pages.jig_panel import draw_section
from ap_pkg_matfit.ui.pages.model_editors import C_L, C_RANGE, C_W
from ap_pkg_matfit.ui.pkg_preview import block_rects, box_faces, chip_states, draw_plan_section, pick_block

# 기판, 그 위 다이, 다이 위에 얹힌 몰딩(체크박스를 켜기 전에 흔히 만드는 모양)
STACKED = PackageSpec("pkg_a", 14.0, 4.0, (
    Layer("sub", 0.2, "die"), Layer("die", 0.15, "die", block=1), Layer("mold", 0.3, "emc", block=2)),
    blocks=(Block("sub", 14.0, 4.0), Block("die", 6.0, 2.0, 0, 0.5, 0.25), Block("mold", 3.0, 1.0, 1, 0.1)))
MOLDED = replace(STACKED, layers=(*STACKED.layers[:2], Layer("mold", 0.45, "emc", block=2)),
                 blocks=(*STACKED.blocks[:2], Block("mold", 14.0, 4.0, 0, overmold=True)))


def _click(ed, pump) -> None:  # noqa: ANN001
    QTest.mouseClick(ed.overmold_check, Qt.LeftButton, pos=ed.overmold_check.rect().center() / 4)
    _settle(pump)


def test_click_wraps_die_saves_and_reloads(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, STACKED)
    _win, mp, ed = _model(make_window, app)
    ed.select_block(2)
    assert ed.overmold_check.isVisibleTo(mp) and ed.overmold_check.isEnabled() and not ed.overmold_check.isChecked()
    _click(ed, pump)
    assert ed.overmold_check.isChecked()
    assert ed.package() == MOLDED                       # 기판 위로 내려오고, 전체 높이는 그대로, 크기는 기판과 같게
    assert ed.issues == () and mp.pkg_save_btn.isEnabled()
    assert ed.overmold_note.text() == "감싸는 블록: 2 · 몰딩 두께 0.45 mm(블록 1 윗면부터) · 다이 위 0.3 mm"
    assert mp.save_package(), mp.pkg_message.text()
    assert app.project_service.load().package("pkg_a") == MOLDED
    mp.reload_project()
    assert ed.package() == MOLDED
    ed.select_block(2)
    assert ed.overmold_check.isChecked()


def _five(second: Block) -> PackageSpec:
    """솔더 볼층 위 기판, 그 위 다이 둘, 맨 위 다이에 얹은 몰딩(체크박스를 켜기 전)."""
    return PackageSpec("pkg_a", 14.0, 4.0, (
        Layer("ball", 0.2, "emc"), Layer("sub", 0.2, "die", block=1), Layer("d1", 0.15, "die", block=2),
        Layer("d2", 0.1, "die", block=3), Layer("mold", 0.3, "emc", block=4)),
        blocks=(Block("ball", 14.0, 4.0), Block("sub", 14.0, 4.0, 0), Block("d1", 5.0, 2.0, 1, -3.0), second,
                Block("mold", 2.0, 1.0, 3)))


@pytest.mark.parametrize("second, thick, above", [
    (Block("d2", 3.0, 1.0, 2, 0.5), 0.55, "0.3"),               # 쌓은 다이: 0.15 + 0.1 + 0.3
    (Block("d2", 5.0, 2.0, 1, 3.0), 0.4, "0.25")])              # 나란한 다이: 0.1 + 0.3, 높은 다이(0.15) 위 0.25
def test_click_wraps_two_dies_down_to_substrate_not_balls(make_window, tmp_path, pump, second, thick, above):
    before = _five(second)
    app = _bend_app(tmp_path, STACKED)
    _win, mp, ed = _model(make_window, app)
    assert ed.blocks_spin.maximum() == 5
    ed.blocks_spin.setValue(5)                                  # 화면에서 5개까지 늘어난다
    _settle(pump)
    assert ed.block_table.rowCount() == 5 and len(ed.package().blocks) == 5
    ed.load(before)
    ed.select_block(4)
    _click(ed, pump)
    after = replace(before, layers=(*before.layers[:4], replace(before.layers[4], thickness_mm=thick)),
                    blocks=(*before.blocks[:4], Block("mold", 14.0, 4.0, 1, overmold=True)))
    assert ed.package() == after and ed.issues == ()            # 볼층(블록 1)이 아니라 기판(블록 2) 위로 내려온다
    assert ed.overmold_note.text() == f"감싸는 블록: 3, 4 · 몰딩 두께 {thick:g} mm(블록 2 윗면부터) · 다이 위 {above} mm"
    assert "놓이는 곳" in ed.overmold_check.toolTip()
    assert dict(mp.pkg_preview.chips())["✓ 블록 5 몰딩 안에 블록 3 · 블록 4"] is True
    _click(ed, pump)
    assert ed.package() == before                               # 고치지 않고 끄면 켜기 전 값
    _click(ed, pump)
    assert mp.save_package(), mp.pkg_message.text()
    assert app.project_service.load().package("pkg_a") == after


def test_turning_off_restores_untouched_values(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, STACKED)
    _win, _mp, ed = _model(make_window, app)
    ed.select_block(2)
    _click(ed, pump)
    ed.select_block(0)                                  # 다른 블록을 보고 와도 기억한다
    ed.select_block(2)
    _click(ed, pump)
    assert ed.package() == STACKED and not ed.overmold_check.isChecked()
    # 켠 뒤 고친 값이 있으면 그 값을 두고 표시만 끈다
    _click(ed, pump)
    ed.set_block_cell(2, "length_mm", "10")
    _click(ed, pump)
    b = ed.package().blocks[2]
    assert (b.length_mm, b.width_mm, b.on_block, b.overmold) == (10.0, 4.0, 0, False)


def test_block_count_shrink_and_grow_keeps_overmold(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, MOLDED)
    _win, _mp, ed = _model(make_window, app)
    ed.blocks_spin.setValue(2)
    _settle(pump)
    assert all(not b.overmold for b in ed.package().blocks)
    ed.blocks_spin.setValue(3)
    _settle(pump)
    assert ed.package() == MOLDED


def test_already_wrapping_placement_is_kept(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, MOLDED)
    _win, _mp, ed = _model(make_window, app)
    ed.set_block_cell(2, "length_mm", "9")
    ed.set_block_cell(2, "offset_x_mm", "0.4")
    before = ed.package()
    ed.set_overmold(2, False)
    ed.set_overmold(2, True)
    assert ed.package() == before


def test_thin_mold_means_thickness_above_die(make_window, tmp_path, pump):
    """다이와 같은 기판 위에 두고 다이보다 얇게 적은 몰딩: 켜면 다이 위 두께로 본다."""
    app = _bend_app(tmp_path, MOLDED)
    _win, _mp, ed = _model(make_window, app)
    ed.select_block(2)
    ed.set_overmold(2, False)
    ed.set_cell(0, 2, "0.1")
    ed.set_overmold(2, True)
    assert ed.package().layers[2].thickness_mm == pytest.approx(0.25) and ed.check_now() == ()


def test_states_for_base_and_die_and_marks(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, MOLDED)
    _win, mp, ed = _model(make_window, app)
    ed.select_block(0)
    assert not ed.overmold_check.isEnabled() and "기판" in ed.overmold_check.toolTip()
    ed.select_block(1)
    assert not ed.overmold_check.isEnabled() and "블록 3 몰딩 안" in ed.overmold_note.text()
    # 다이가 몰딩 밖으로 나감: 몰딩의 L·W·허용 범위 칸
    ed.set_block_cell(2, "length_mm", "6.5")
    ed.check_now()
    t = ed.block_table
    assert _red(t.item(2, C_L)) and _red(t.item(2, C_W)) and t.item(2, C_RANGE).text() == "다이가 밖으로 나감"
    assert not mp.pkg_save_btn.isEnabled()
    assert dict(mp.pkg_preview.chips())["✕ 블록 3 몰딩 안에 블록 2"] is False
    # 몰딩이 다이보다 낮음: 몰딩 층 두께 칸
    ed.set_block_cell(2, "length_mm", "14")
    ed.select_block(2)
    ed.set_cell(0, 2, "0.1")
    ed.check_now()
    assert _red(ed.table.item(0, 2)) and not mp.pkg_save_btn.isEnabled()
    ed.set_cell(0, 2, "0.15")                           # 다이 높이와 같게: 드러난 다이
    assert ed.check_now() == () and ed.overmold_note.text().endswith("다이 윗면이 드러남")
    assert mp.pkg_save_btn.isEnabled()


def test_bend_preview_names_the_two_dies_that_make_thin_elements(make_window, tmp_path, pump):
    pkg = _five(Block("d2", 5.0, 2.0, 1, 3.0))
    pkg = replace(pkg, layers=(*pkg.layers[:3], replace(pkg.layers[3], thickness_mm=0.16), replace(pkg.layers[4], thickness_mm=0.45)),
                  blocks=(*pkg.blocks[:4], Block("mold", 14.0, 4.0, 1, overmold=True)))
    _win, mp, _ed = _model(make_window, _bend_app(tmp_path, pkg))
    bend = mp.bend
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    assert bend.new_method(), bend.message.text()
    assert bend.apply_and_generate(), bend.message.text()
    assert pump(lambda: not bend.task_busy(), 120), bend.message.text()
    _settle(pump)
    assert "블록 d1 · d2의 두께 방향 층 경계가 0.01 mm만 달라" in bend.issue_guide.text()     # 일반 안내 대신 원인
    assert bend.goto_issue_field() and mp.sub_tabs.currentIndex() == mp.pkg_tab_index


def test_overmold_only_change_marks_geometry_changed():
    from ap_pkg_matfit.ui.pages.model_page import _same_geometry

    off = replace(MOLDED, blocks=(*MOLDED.blocks[:2], replace(MOLDED.blocks[2], overmold=False)))
    assert _same_geometry(MOLDED, MOLDED) and not _same_geometry(MOLDED, off)


# ================================================================ 미리보기(순수 함수·그림)

def test_chips_rects_and_pick():
    r = block_rects(MOLDED)
    assert [x.mold for x in r] == [-1, 2, -1] and [x.overmold for x in r] == [False, False, True]
    labels = {c.label: c.ok for c in chip_states(MOLDED, validate_package(MOLDED))}
    assert labels["블록 3 몰딩 안에 블록 2"] is True and "같은 윗면 겹침 없음" not in labels
    assert pick_block(r, 0.5, 0.25) == 1 and pick_block(r, 6.0, 0.0) == 2      # 다이 자리를 누르면 다이


def _facecolors(ax, x: float, y: float) -> list[tuple]:  # noqa: ANN001
    """(x, y)를 덮는 사각형의 색을 뒤 → 앞 순서로."""
    hit = [p for p in ax.patches if isinstance(p, Rectangle) and p.get_x() < x < p.get_x() + p.get_width()
           and p.get_y() < y < p.get_y() + p.get_height()]
    return [p.get_facecolor() for p in sorted(hit, key=lambda p: p.get_zorder())]


def test_section_shows_n_shape():
    from matplotlib.figure import Figure

    fig = Figure()
    draw_plan_section(fig, MOLDED, 2)
    sx = fig.axes[1]
    side, die, above = (_facecolors(sx, x, z)[-1] for x, z in ((5.0, 0.25), (0.5, 0.25), (0.5, 0.5)))
    assert side == above != die                         # 다이 옆과 위는 몰딩, 가운데는 다이
    tied = [ln for ln in sx.lines if ln.get_color() == "#DC2626"]
    assert len(tied) == 1 and list(tied[0].get_xdata()) == [-7.0, 7.0]


def test_3d_faces_cut_front_of_mold():
    nodes, faces, colors, legend = box_faces(block_rects(MOLDED), 1.0, {"die": "#111111", "emc": "#222222"})
    assert dict(legend) == {"die": "#111111", "emc": "#222222"} and len(faces) == len(colors)
    quad = nodes[faces]
    emc = np.array([c == "#222222" for c in colors])
    assert quad[emc][:, :, 1].min() == pytest.approx(0.25)                      # 몰딩은 다이 중심 y부터 뒤쪽만
    top = np.ptp(quad[:, :, 2], axis=1) < 1e-12
    area = np.ptp(quad[:, :, 0], axis=1) * np.ptp(quad[:, :, 1], axis=1)
    high = np.isclose(quad[:, :, 2].max(axis=1), 0.65)
    assert area[top & high].sum() == pytest.approx(14.0 * 1.75)                 # 몰딩 윗면(뒤쪽 절반)
    die_top = np.isclose(quad[:, :, 2].max(axis=1), 0.35) & top & ~emc
    assert area[die_top].sum() == pytest.approx(6.0 * 1.0)                      # 보이는 다이 윗면(앞쪽 절반)


def test_preview_shows_both_dies_placed_front_and_back():
    from matplotlib.figure import Figure

    pkg = PackageSpec("pkg_a", 14.0, 14.0, (
        Layer("sub", 0.2, "die"), Layer("d1", 0.1, "die", block=1), Layer("d2", 0.2, "die", block=2),
        Layer("mold", 0.4, "emc", block=3)),
        blocks=(Block("sub", 14.0, 14.0), Block("d1", 5.0, 4.0, 0, 0.0, 3.0), Block("d2", 5.0, 4.0, 0, 0.0, -3.0),
                Block("mold", 14.0, 14.0, 0, overmold=True)))
    nodes, faces, colors, _legend = box_faces(block_rects(pkg), 1.0, {"die": "#111111", "emc": "#222222"})
    emc = np.array([c == "#222222" for c in colors])
    assert nodes[faces][emc][:, :, 1].min() == pytest.approx(3.0)              # 뒤쪽 다이 중심까지 몰딩을 잘라 둘 다 보인다
    fig = Figure()
    draw_plan_section(fig, pkg, 3)                                             # 몰딩 중심 y = 0에는 다이가 없다
    sx = fig.axes[1]
    assert "y = 블록 2 중심" in sx.get_xlabel()
    assert _facecolors(sx, 0.0, 0.25)[-1] != _facecolors(sx, 5.0, 0.25)[-1]
    draw_plan_section(fig, pkg, 2)
    assert "y = 블록 3 중심" in fig.axes[1].get_xlabel()


def test_bend_section_draws_die_over_mold():
    from matplotlib.figure import Figure

    blocks = [{"index": 0, "on_block": -1, "x0": -7, "x1": 7, "layer_z": [0, 0.2], "layers": [{"material": "die"}]},
              {"index": 1, "on_block": 0, "x0": -3, "x1": 3, "layer_z": [0.2, 0.4], "layers": [{"material": "die"}], "mold": 2},
              {"index": 2, "on_block": 0, "x0": -7, "x1": 7, "layer_z": [0.2, 0.65], "layers": [{"material": "emc"}]}]
    fig = Figure()
    draw_section(fig, {"blocks": blocks, "jigs": []})
    ax = fig.axes[0]
    assert _facecolors(ax, 0.0, 0.3)[-1] != _facecolors(ax, 5.0, 0.3)[-1] == _facecolors(ax, 0.0, 0.5)[-1]
    assert len([ln for ln in ax.lines if ln.get_color() == "#DC2626"]) == 1

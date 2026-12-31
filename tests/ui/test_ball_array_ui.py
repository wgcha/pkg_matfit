"""볼 배열 화면: 층 표 아래 체크칸, 볼 지름·간격, 마스킹 표, 저장, 미리보기, 굽힘 단면(계약 ball-array §6)."""
from __future__ import annotations

import os
from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.ui.test_pkg_blocks_ui import _bend_app, _model, _red, _redrawn, _settle, _type, _type_spin

from ap_pkg_matfit.domain.ball_array import BallArray, BallMask
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.ui.pkg_preview import block_rects, box_faces, chip_states, draw_plan_section

FLAT = PackageSpec("pkg_a", 14.0, 6.0, (Layer("ball", 0.2, "die"), Layer("sub", 0.3, "emc"), Layer("mold", 0.4, "emc")))
BALLS = replace(FLAT, balls=BallArray(0.3, 0.8, (BallMask(4.0, 2.0), BallMask(1.0, 6.0, -6.0, 0.0))))


def _shot(win, name: str) -> None:  # noqa: ANN001
    """`MATFIT_SHOTS`가 있으면 창을 그림으로 남긴다(개발용)."""
    if out := os.environ.get("MATFIT_SHOTS"):
        win.grab().save(f"{out}/{name}.png")


def _click(w, pump) -> None:  # noqa: ANN001
    QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center() / 4)
    _settle(pump)


def test_turn_on_type_sizes_mask_save_and_reload(make_window, tmp_path, pump):
    app = _bend_app(tmp_path, FLAT)
    win, mp, ed = _model(make_window, app)
    win.resize(1500, 1100)
    box = ed.ball_box
    assert box.check.isVisibleTo(mp) and not box.check.isChecked() and not box.body.isVisibleTo(mp)
    assert ed.package() == FLAT
    _click(box.check, pump)
    assert box.body.isVisibleTo(mp) and "볼 지름은 0보다 커야" in box.error.text()       # 치수는 사람이 넣어야 한다
    assert not mp.save_package()
    _type_spin(pump, box.diameter, "0.3")
    _type_spin(pump, box.pitch, "0.8")
    assert not box.error.isVisibleTo(mp) and box.summary.text().startswith("볼 144개(18 × 8) ·")
    _click(box.add_btn, pump)
    assert box.table.isVisibleTo(mp) and box.masks() == (BallMask(4.7, 2.0),)       # 처음 = 가운데, 길이·폭의 1/3
    _type(pump, box.table, 0, 1, "4")
    _click(box.add_btn, pump)
    for col, text in ((1, "1"), (2, "6"), (3, "-6")):
        _type(pump, box.table, 1, col, text)
    assert ed.package() == BALLS
    assert box.summary.text().startswith("볼 124개(18 × 8에서 20개 뺌)"), box.summary.text()
    n = mp.pkg_preview.draw_count
    _redrawn(pump, mp.pkg_preview, n - 1)
    _shot(win, "1-pkg")
    assert mp.save_package(), mp.pkg_message.text()
    assert app.project_service.load().package("pkg_a") == BALLS
    mp.reload_project()
    assert ed.package() == BALLS and box.table.rowCount() == 2
    # 고른 마스킹 삭제, 끄면 원래 PKG로 저장된다
    box.table.selectRow(0)
    _click(box.del_btn, pump)
    assert box.masks() == BALLS.balls.masks[1:]
    _click(box.check, pump)
    assert ed.package() == FLAT and mp.save_package()
    assert "balls" not in (app.project_root / "project.json").read_text(encoding="utf-8")


def test_errors_show_in_box_and_cells(make_window, tmp_path, pump):
    _win, mp, ed = _model(make_window, _bend_app(tmp_path, BALLS))
    box = ed.ball_box
    _type(pump, box.table, 0, 3, "50")
    assert _red(box.table.item(0, 3)) and not _red(box.table.item(1, 3))
    assert "마스킹 1이 길이 방향으로 PKG 밑면 밖에" in box.error.text() and not mp.save_package()
    _type(pump, box.table, 0, 3, "0")
    assert not _red(box.table.item(0, 3)) and not box.error.isVisibleTo(mp)
    ed.set_mode(0, BALL_LAYER)                          # 볼을 만들면서 등가로도 낮추면 두 번 약해진다
    _settle(pump)
    assert "두 번 약해집니다" in box.error.text()


def test_box_belongs_to_block_one(make_window, tmp_path, pump):
    pkg = PackageSpec("pkg_a", 14.0, 6.0, (Layer("ball", 0.2, "die"), Layer("sub", 0.3, "emc"), Layer("die", 0.4, "die", block=1)),
                      blocks=(Block("sub", 14.0, 6.0), Block("die", 8.0, 4.0, 0)), balls=BallArray(0.3, 0.8))
    _win, mp, ed = _model(make_window, _bend_app(tmp_path, pkg))
    assert ed.package() == pkg and ed.ball_box.isVisibleTo(mp)
    ed.select_block(1)
    assert not ed.ball_box.isVisibleTo(mp) and ed.package() == pkg
    ed.select_block(0)
    assert ed.ball_box.isVisibleTo(mp) and ed.issues == ()


def test_bend_preview_draws_balls(make_window, tmp_path, pump):
    win, mp, _ed = _model(make_window, _bend_app(tmp_path, BALLS))
    win.resize(1500, 1100)
    bend = mp.bend
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    assert bend.new_method(), bend.message.text()
    assert bend.apply_and_generate(), bend.message.text()
    assert pump(lambda: not bend.task_busy(), 120), bend.message.text()
    _settle(pump)
    ax = bend.section_fig.axes[0]
    assert "볼 124개" in ax.get_title(loc="left") and "블록" not in ax.get_title(loc="left")
    assert any("볼 높이까지 두께로 세어" in w for w in bend.package_warnings("pkg_a"))
    _shot(win, "2-bend")


def test_plan_section_chip_and_3d():
    from matplotlib.collections import PolyCollection
    from matplotlib.figure import Figure
    from matplotlib.patches import Rectangle

    base = block_rects(BALLS)[0]
    assert base.balls.count == 124 and block_rects(FLAT)[0].balls is None
    assert block_rects(replace(BALLS, balls=BallArray(0.0, 0.8)))[0].balls is None       # 값이 틀리면 층 상자로
    assert [c.text for c in chip_states(BALLS, ()) if "볼" in c.label] == ["✓ 볼 배열"]
    fig = Figure()
    ax = draw_plan_section(fig, BALLS, 0)
    polys = [c for c in ax.collections if isinstance(c, PolyCollection)]
    assert len(polys) == 1 and len(polys[0].get_paths()) == 124
    side = base.balls.side_mm
    cut = [p for p in fig.axes[1].patches if isinstance(p, Rectangle) and np.isclose(p.get_width(), side)]
    assert len(cut) == 18 - 1 - 6                       # 가운데 줄: 왼쪽 마스킹 한 자리와 가운데 마스킹 여섯 자리가 빈다
    nodes, faces, _colors, _legend = box_faces(block_rects(BALLS), 1.0)
    low = nodes[faces][np.isclose(nodes[faces][:, :, 2], 0.0).all(axis=1)]
    area = sum(np.ptp(q[:, 0]) * np.ptp(q[:, 1]) for q in low)
    assert np.isclose(area, 124 * side**2)

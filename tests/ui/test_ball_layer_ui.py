"""볼층 등가 재료 화면(계약 docs/contracts/ball-layer.md §5): 층 표에서 고르기, 재료 표의 열과 단추, 볼 치수 창, 저장. 값은 모두 지어낸 값."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, BALL_ONLY, fill_ratio
from ap_pkg_matfit.ui.pages.ball_layer_dialog import EMPTY, BallLayerDialog
from ap_pkg_matfit.ui.pages.material_table import COLUMN_OF
from ap_pkg_matfit.ui.pages.model_editors import MODE_LABELS

LOCKED = ("sigma_y", "etan", "tens_stress", "tens_strain", "dynamic_e", "swift_k")


@pytest.fixture
def page(make_window, project):
    p = make_window(project.app()).pages["model"]
    p.app = project.app
    return p


def _to_balls(page, material: str = "emc", mode: str = BALL_LAYER) -> None:
    ed = page.package_editor
    ed.set_mode(next(i for i, la in enumerate(ed.layers()) if la.material == material), mode)


def _shown(mt) -> list[bool]:
    return [not mt.table.isColumnHidden(COLUMN_OF[p]) for p in BALL_ONLY] + [not mt.ball_btn.isHidden()]


def test_columns_and_button_appear_only_with_a_ball_layer(page) -> None:
    mt = page.material_table
    assert list(MODE_LABELS)[-1] == BALL_LAYER and MODE_LABELS[BALL_LAYER] == "볼층 등가(방향별)"
    assert _shown(mt) == [False] * 3 and mt.ball_material() == ""
    _to_balls(page)
    assert _shown(mt) == [True] * 3 and mt.ball_material() == "emc"
    row = mt.materials().index("emc")
    assert not [p for p in LOCKED if mt.table.item(row, COLUMN_OF[p]).flags() & Qt.ItemIsEnabled]
    assert mt.cell_text("emc", "ball_eta") == "0.9" and mt.cell_text("emc", "ball_fill") == ""
    die = mt.materials().index("die")
    assert not mt.table.item(die, COLUMN_OF["ball_fill"]).flags() & Qt.ItemIsEnabled
    _to_balls(page, mode="auto")
    assert _shown(mt) == [False] * 3


def test_ball_sizes_fill_the_ratio_and_save(page) -> None:
    mt = page.material_table
    _to_balls(page)
    assert not page.save_package() and "채움 비율" in page.pkg_message.text()
    mt.set_value("emc", "static_e", "48000")
    mt.set_value("emc", "rho", "7")
    seen: list[BallLayerDialog] = []

    def fill(dlg) -> int:
        seen.append(dlg)
        assert dlg.result.text() == EMPTY and not dlg.apply_btn.isEnabled()
        assert dlg.spins["height"].value() == pytest.approx(0.3)                              # 층 표의 두께
        dlg.spins["diameter"].setValue(0.4)
        dlg.spins["pitch"].setValue(0.3)
        assert "겹칩니다" in dlg.result.text() and dlg.fill is None and not dlg.apply_btn.isEnabled()
        dlg.spins["pitch"].setValue(0.6)
        assert dlg.apply_btn.isEnabled() and "두께 방향 E" in dlg.result.text()
        return 1
    page.run_propose = fill
    mt.ball_btn.click()
    f = float(f"{fill_ratio(0.4, 0.6, 0.3):.4g}")
    assert seen and float(mt.cell_text("emc", "ball_fill")) == f and not mt.is_default("emc", "ball_fill")
    assert "옆 방향 E" in mt.table.item(mt.materials().index("emc"), COLUMN_OF["ball_fill"]).toolTip()
    bounds = {k for k in mt.key_bounds() if k.startswith("emc.")}
    assert bounds == {"emc.ball_eta"}                                                         # E는 솔더 본래 값이라 찾지 않는다
    assert page.save_package(), page.pkg_message.text()
    m = page.app().project_service.load()
    assert next(la for la in m.packages[0].layers if la.material == "emc").material_model == BALL_LAYER
    base = m.baseline.as_dict()
    assert (base["emc.ball_fill"], base["emc.ball_eta"], base["emc.static_e"]) == (f, 0.9, 48000.0)
    sizes: list[float] = []
    page.run_propose = lambda dlg: sizes.append(dlg.spins["pitch"].value()) or 0              # 닫으면 그대로, 다시 열면 넣었던 치수
    mt.ball_btn.click()
    assert sizes == [pytest.approx(0.6)] and float(mt.cell_text("emc", "ball_fill")) == f


def test_starting_values_are_solder_whatever_the_name(make_window, tmp_path) -> None:
    from ap_pkg_matfit.ui.pages.material_table import default_props
    assert default_props("solder_resist", BALL_LAYER)["static_e"] == 5.0e4 != default_props("solder_resist")["static_e"]

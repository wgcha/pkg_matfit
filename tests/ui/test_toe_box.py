"""3번 탭 '처음 휜 구간 보정'(계약 docs/contracts/toe-compensation.md §3): 미리보기·등록·등록 뒤 표시."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from tests.fixtures.toe_table import toe_csv


@pytest.fixture
def page(make_window, project):
    app = project.app()
    win = make_window(app)
    p = win.pages["data"]
    win.tabs.setCurrentWidget(p)
    p.select_case("bend_a_front")
    p._confirm_replace = lambda *_a: True                      # noqa: SLF001 - 교체 확인 창 대신
    return p


def _line(page, style: str):
    return next(ln for ln in page.figure.axes[0].lines if ln.get_linestyle() == style)


def test_box_is_off_at_first_and_shows_the_corrected_curve_over_the_original(page, tmp_path):
    assert not page.toe_box.isVisibleTo(page)                  # 파일을 고르기 전에는 없다
    assert page.set_source(str(toe_csv(tmp_path / "toe.csv"))), page.message.text()
    assert page.toe_box.isVisibleTo(page) and not page.toe_box.isChecked()
    np.testing.assert_allclose(_line(page, "--").get_xdata(), page.preview.axis.x)
    zero = page._toe.zero                                      # noqa: SLF001
    assert f"켜면 0점을 {zero:.3g} mm 옮김" in page.toe_label.text()          # 꺼져 있어도 휜 구간이 있다고 알린다
    page.toe_box.setChecked(True)
    assert zero == pytest.approx(0.06, abs=0.003) and f"· 0점을 {zero:.3g} mm 옮김" in page.toe_label.text()
    used, whole = _line(page, "--"), _line(page, ":")
    x, y = used.get_xdata(), used.get_ydata()
    assert (x[0], y[0]) == (0.0, 0.0) and y[100] / x[100] == pytest.approx(200.0, rel=0.02)
    assert len(whole.get_xdata()) == page.preview.trim.n_raw   # 원본 전체를 원래 자리에
    end = page.end_spin.value()
    ax = page.figure.axes[0]
    page._canvas_clicked(SimpleNamespace(inaxes=ax, xdata=float(x[-40])))       # noqa: SLF001 - 옮겨 그린 곡선의 점을 누른다
    assert end - page.end_spin.value() == 39
    page.set_end(end)
    page.toe_box.setChecked(False)
    np.testing.assert_allclose(_line(page, "--").get_xdata(), page.preview.axis.x)
    assert "켜면" in page.toe_label.text()


def test_registering_corrects_only_when_turned_on(page, tmp_path):
    ps = page._app.project_service                             # noqa: SLF001
    src = str(toe_csv(tmp_path / "toe.csv"))
    page.set_source(src)
    page.replace_btn.click()
    assert ps.toe_shifts("bend_a_front") == () and "처음 휜 구간" not in page.message.text()
    page.set_source(src)
    page.toe_box.setChecked(True)
    page.replace_btn.click()
    assert ps.toe_shifts("bend_a_front") == pytest.approx((0.06,), abs=0.003)
    assert "처음 휜 구간 보정 0.0" in page.message.text()
    assert not page.toe_box.isVisibleTo(page)                  # 등록된 곡선을 볼 때는 고를 것이 없다
    page.select_case("bend_a_front")
    assert "처음 휜 구간 보정 0.0" in page.message.text()


def test_many_files_and_other_tests(page, tmp_path):
    files = [toe_csv(tmp_path / f"{n}.csv", t) for n, t in (("a", 0.12), ("b", 0.08), ("c", 0.1))]
    page.set_sources(files)
    assert page.toe_label.text().startswith("첫 파일: ") and "파일마다 따로" not in page.toe_label.text()
    page.toe_box.setChecked(True)
    assert page.toe_label.text().startswith("첫 파일: ") and "파일마다 따로" in page.toe_label.text() and page.toe_box.isEnabled()
    page.replace_btn.click()
    assert "처음 휜 구간 보정 0.0" in page.message.text() and "(곡선 3개)" in page.message.text()

    page.set_source(str(toe_csv(tmp_path / "straight.csv", 0.0)))
    assert "보정할 것이 없습니다" in page.toe_label.text()
    page.select_case("impact_a_30")                            # 굽힘이 아닌 시험의 미리보기에는 없다
    assert page.preview is not None and not page.toe_box.isVisibleTo(page)

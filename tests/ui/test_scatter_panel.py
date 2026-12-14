"""3번 탭: 여러 파일 한 번에 등록 → [산포 분석] 탭 미리보기 → [대표 케이스 만들기] (계약 stage10-scatter.md)."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.ui.pages.scatter_panel import parse_quantiles


def _files(tmp_path, n=25, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        F = 1000.0 * rng.weibull(15) * (1.6 if i == 3 else 1.0)       # 시편 4 = 이상치
        xp = 0.3 * rng.lognormal(0, 0.05)
        x = np.linspace(0.0, 1.25 * xp, 60)
        y = np.where(x <= xp, F * np.sin(np.pi / 2 * x / xp), F * (1 - 0.6 * (x - xp) / (0.25 * xp)))
        p = tmp_path / f"t{i + 1:03d}.csv"
        p.write_text("변위(mm),하중(N)\n" + "".join(f"{a},{b}\n" for a, b in zip(x, y)), encoding="utf-8")
        out.append(str(p))
    return out


def test_parse_quantiles():
    assert parse_quantiles("5, 50, 95") == (0.05, 0.5, 0.95)
    assert parse_quantiles("P10;0.5;90") == (0.1, 0.5, 0.9)


def test_multi_file_import_scatter_and_make_cases(make_window, project, tmp_path):
    app = project.app()
    win = make_window(app)
    page = win.pages["data"]
    win.tabs.setCurrentWidget(page)
    page.select_case("bend_a_front")
    assert page.set_sources(_files(tmp_path)), page.message.text()
    assert "파일 25개" in page.files_label.text() and not page.end_spin.isEnabled()
    page._confirm_replace = lambda *_a: True                   # noqa: SLF001 - 데모 데이터를 교체
    page.replace_btn.click()
    assert len(app.project_service.dataset_curves("bend_a_front")) == 25, page.message.text()

    page.show_scatter()
    sp = page.scatter
    assert sp.result is not None and len(sp.result.replicates) == 25, sp.message.text()
    assert sp.table.rowCount() >= 4 and len(page.scatter.figure.axes) == 2
    reps = [ln for ln in sp.figure.axes[0].lines if ln.get_linewidth() >= 2.0]
    assert len(reps) == 3
    assert "r04" in sp.table.item(0, 6).text()                 # 최대하중 이상치 표시

    sp.exclude_outliers.setChecked(True)                       # 이상치 제외 → 다시 분석
    assert sp.result.excluded == ("r04",) and len(sp.result.replicates) == 24

    sp.quantiles.setText("10, 50, 90")
    sp.quantiles.editingFinished.emit()
    assert [r.curve.label for r in sp.result.representatives] == ["p10", "p50", "p90"]
    sp.make_btn.click()
    ids = [c.case_id for c in app.project_service.load().cases]
    assert {"bend_a_front_p10", "bend_a_front_p50", "bend_a_front_p90"} <= set(ids), sp.message.text()
    assert app.scatter.source_of("bend_a_front_p90") == "bend_a_front"
    table_ids = [page.case_table.item(r, 0).text() for r in range(page.case_table.rowCount())]
    assert "bend_a_front_p50" in table_ids


def test_scatter_tab_needs_three_curves(make_window, project):
    win = make_window(project.app())
    page = win.pages["data"]
    page.select_case("bend_a_front")
    page.show_scatter()
    assert page.scatter.result is None and not page.scatter.make_btn.isEnabled()
    assert "3개 이상" in page.scatter.message.text() or "데이터셋" in page.scatter.message.text()

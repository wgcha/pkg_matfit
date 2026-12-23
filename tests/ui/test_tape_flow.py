"""테이프 정적 시험의 화면 흐름에서 빠지기 쉬운 자리: 하중을 맞추지 못한 데이터 등록, 파일이 바뀐 뒤의 하중 표, PKG 시험과 섞은 계획,
케이스 이름, 복사할 때 함께 저장한 칸, 고친 뒤에 남는 오류 글. 치수·재료 값은 예시 값이고 솔버는 Mock이다."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.chit_project import make_chit_project
from tests.fixtures.tape_static import make_tape_project, measured, write_tape_recipe


def _go(win, key: str):  # noqa: ANN001, ANN202
    page = win.pages[key]
    win.tabs.setCurrentWidget(page)
    return page


def _tape(win):  # noqa: ANN001, ANN202
    mp = _go(win, "model")
    mp.sub_tabs.setCurrentIndex(mp.tab_index["tape"])
    return mp.test_panels["tape"]


def _baseline(app, **values: float | None) -> None:  # noqa: ANN001
    """재료 값을 저장한다(None = 비움). 키의 점은 밑줄 둘로 쓴다: arm__static_e."""
    ps = app.project_service
    m = ps.load()
    new = m.baseline.as_dict()
    for key, v in values.items():
        name = key.replace("__", ".")
        new.pop(name, None)
        if v is not None:
            new[name] = v
    ps.save(replace(m, baseline=ParameterSet.of(new)))


def _csv(path: Path, kind: str, end_mm: float) -> Path:
    x, y = measured(kind, end_mm)
    path.write_text("displacement (mm),force (N)\n" + "\n".join(f"{a:.6g},{b:.6g}" for a, b in zip(x, y)), encoding="utf-8")
    return path


def _import(win, case_id: str, src: Path):  # noqa: ANN001, ANN202
    data = _go(win, "data")
    data.select_case(case_id)
    data.path_edit.setText(str(src))
    data.path_edit.editingFinished.emit()
    data.import_btn.click()
    return data


# ---------------------------------------------------------------- 데이터 등록
def test_import_without_arm_values_registers_and_says_why_the_load_stayed(make_window, tmp_path, qapp):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    _baseline(app, arm__static_e=None, arm__nu=None, arm__rho=None)
    win = make_window(app)
    changed: list[int] = []
    win.pages["data"].project_changed.connect(lambda: changed.append(1))
    before = dict(app.project_service.load().case("dcb_1").load)

    data = _import(win, "dcb_1", _csv(tmp_path / "dcb.csv", "dcb", 10.0))

    case = app.project_service.load().case("dcb_1")
    assert case.dataset_id and dict(case.load) == before
    text = data.message.text()
    assert text.startswith("등록 완료: dcb_1") and "INVALID_INPUT" not in text and "입력 오류" not in text
    assert "예전 값 그대로" in text and "탄성계수·푸아송비·밀도" in text and "해석 종료 시간" not in text
    assert data.message.property("tone") == "warning"
    assert data.view_badge.text().startswith("등록됨") and not data.import_btn.isEnabled()
    assert data.case_table.item(0, 3).text() == case.dataset_id[:16]
    assert changed == [1]

    # 2번에서 값을 넣고 돌아오면 이유는 사라진다
    _go(win, "model")
    _baseline(app, arm__static_e=7.0e4, arm__nu=0.33, arm__rho=2.7e-9)
    _go(win, "data")
    qapp.processEvents()
    assert "예전 값 그대로" not in data.message.text() and data.message.text().startswith("등록 완료")


# ---------------------------------------------------------------- 하중 표와 파일
def _tape_plan(tmp_path):  # noqa: ANN001, ANN202
    fx, app = make_tape_project(tmp_path)
    return app, "tape", write_tape_recipe(fx.root), ("dcb_1", "enf_1")


def _chit_plan(tmp_path):  # noqa: ANN001, ANN202
    app = make_chit_project(tmp_path).app()
    return app, "impact", "recipes/chit_impact.yaml", ("chit_25", "chit_32")


def _bend_plan(tmp_path):  # noqa: ANN001, ANN202
    from tests.fixtures.make_project import make_project
    fx = make_project(tmp_path / "bend", budgets=(4, 4), validation=False)
    return fx.app(), "bending", fx.recipe_path, ("bend_a_front", "bend_a_rear")


@pytest.mark.parametrize("plan", [_tape_plan, _bend_plan, _chit_plan])
def test_load_table_follows_the_end_time_recalculated_by_the_plan(make_window, tmp_path, plan):
    app, tab, recipe, (one, two) = plan(tmp_path)
    ps = app.project_service
    for cid in (one, two):                                  # 예전에 계산한 종료 시간이 남아 있는 케이스
        case = ps.load().case(cid)
        ps.update_case(replace(case, load=tuple(sorted({**dict(case.load), "end_time": 0.5}.items()))))
    win = make_window(app)
    panel = win.pages["model"].test_panels[tab]
    table, col = panel.loads.table, panel.loads.col["end_time"]
    row = {c.case_id: r for r, c in enumerate(panel.loads.cases)}
    old = table.item(row[one], col).text()

    st = _go(win, "stage")
    st.picker.choose(recipe)
    st.save_btn.click()

    new = dict(ps.load().case(one).load)["end_time"]
    assert new != 0.5
    assert table.item(row[one], col).text() != old
    shown = table.item(row[one], col).text()
    panel.loads.load(ps.load().cases)                       # 파일을 새로 읽은 글과 같다
    assert table.item(row[one], col).text() == shown


def test_load_cell_being_edited_survives_the_refresh(make_window, tmp_path):
    app, tab, recipe, (one, two) = _tape_plan(tmp_path)
    ps = app.project_service
    for cid in (one, two):
        case = ps.load().case(cid)
        ps.update_case(replace(case, load=tuple(sorted({**dict(case.load), "end_time": 0.5}.items()))))
    win = make_window(app)
    panel = win.pages["model"].test_panels[tab]
    panel.loads.set_cell(two, "end_time", "0.77")
    st = _go(win, "stage")
    st.picker.choose(recipe)
    st.save_btn.click()
    r = next(i for i, c in enumerate(panel.loads.cases) if c.case_id == two)
    assert panel.loads.table.item(r, panel.loads.col["end_time"]).text() == "0.77"
    assert panel.load_save_btn.isEnabled() and [c.case_id for c in panel.loads.changed_cases()] == [two]

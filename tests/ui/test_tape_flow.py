"""테이프 정적 시험의 화면 흐름에서 빠지기 쉬운 자리: 하중을 맞추지 못한 데이터 등록, 파일이 바뀐 뒤의 하중 표, PKG 시험과 섞은 계획,
케이스 이름, 복사할 때 함께 저장한 칸, 고친 뒤에 남는 오류 글. 치수·재료 값은 예시 값이고 솔버는 Mock이다."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.tape_static import BASELINE, make_tape_project, measured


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

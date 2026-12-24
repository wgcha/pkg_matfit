"""압축 시험을 화면으로 처음부터 끝까지(계약 stage29-compression §13 C3 완료 기준): 1번 템플릿 → 2번 압축 탭 미리보기·확정 →
준정적 케이스 추가 → 3번 CSV 등록 → 4번 계획에 넣기 → Mock 실행 → 합격 → 6번 승인·물성 카드.

치수·재료 값은 교과서 예시값(알루미늄)이고 측정 데이터는 Mock 해석식으로 만든 가상 데이터다. 솔버는 Mock."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.compression_case import CompressionLaw, curve_of, load_of
from ap_pkg_matfit.domain.compression_spec import CompressionJig, build_assembly
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_STATIC
from ap_pkg_matfit.ui.pages.recipe_steps import DONE
from tests.fixtures.make_project import FakeClock, Sleeper

ANSWER = pt.COMPRESSION_EXAMPLE_VALUES        # 예시 곡선을 만든 값(σy 250, Etan 700 MPa)
KEYS = ("al.sigma_y", "al.etan")


def _open(root: Path):  # noqa: ANN202
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


def _go(win, key: str):  # noqa: ANN001, ANN202
    page = win.pages[key]
    win.tabs.setCurrentWidget(page)
    return page


def _press(button, cp, pump) -> None:  # noqa: ANN001
    assert button.isEnabled(), button.toolTip()
    button.click()
    assert pump(lambda: not cp.task_busy(), 60), cp.message.text()


def _measured(app, end_mm: float) -> tuple:  # noqa: ANN001
    """템플릿 시편을 예시 값으로 누른 가상 하중–변위(속도 100 mm/s, 끝 변위 end_mm)."""
    spec = app.project_service.load().package("cyl_demo").compression
    law = CompressionLaw(7.0e4, 0.33, 2.7e-9, ANSWER["sigma_y"], ANSWER["etan"])
    return curve_of(build_assembly(spec, CompressionJig()), law, load_of(100.0, end_mm / 100.0))


def test_template_to_published_card(make_window, tmp_path, pump):
    # 1번: 템플릿으로 새 프로젝트
    from ap_pkg_matfit.ui.main_window import MainWindow
    first = MainWindow(_open(tmp_path / "start"), poll_interval_ms=50, app_factory=_open)
    env = first.pages["env"]
    env.new_location.setText(str(tmp_path / "work"))
    env.new_id.setText("comp_demo")
    i = env.template_combo.findData("compression_static")
    assert i >= 0 and env.template_combo.itemText(i).startswith("압축 경화 곡선 피팅(준정적)")
    env.template_combo.setCurrentIndex(i)
    root = env.create_from_template()
    first.close()
    assert root, env.template_message.text()
    app = _open(Path(root))
    win = make_window(app)
    win.resize(1280, 720)

    # 2번: 압축 탭 미리보기 → 확정(템플릿이 이미 확정해 두었다), 준정적 케이스 하나 더
    mp = _go(win, "model")
    mp.sub_tabs.setCurrentIndex(mp.tab_index["compression"])
    cp = mp.test_panels["compression"]
    _press(cp.generate_btn, cp, pump)
    assert cp.message.text().startswith("미리보기 완료 · 통과 1/1"), cp.message.text()
    assert cp.steps.states == [DONE, DONE, DONE]
    cp.show_tab("loads")
    cp.loads.select_case("cyl_1")
    assert cp.loads.new_test.currentData() == COMPRESSION_STATIC.test_id
    cid = cp.loads.add_load_case()
    assert cid and app.project_service.load().case(cid).test_recipe_id == "comp_std--cyl_demo"

    # 3번: 새 케이스에 하중–변위 CSV(끝 변위 0.4 mm)를 등록 → 종료 시간이 데이터를 따라간다
    x, y = _measured(app, 0.4)
    src = tmp_path / "cyl_2.csv"
    src.write_text("displacement (mm),force (N)\n" + "\n".join(f"{a:.6g},{b:.6g}" for a, b in zip(x, y)), encoding="utf-8")
    data = _go(win, "data")
    data.select_case(cid)
    assert "아래 평판(로드셀)" in data.note_label.text()
    data.path_edit.setText(str(src))
    data.path_edit.editingFinished.emit()
    data.import_btn.click()
    obs = app.project_service.observation(cid)
    assert obs.target.x[-1] == pytest.approx(0.4, rel=1e-3)
    load = dict(app.project_service.load().case(cid).load)
    assert load["velocity"] * load["end_time"] == pytest.approx(0.4, rel=0.02)          # 끝 변위 / 속도

    # 4번: 템플릿 계획에 새 케이스를 더해 저장 → 실행
    st = _go(win, "stage")
    st.picker.choose("recipes/compression_static.yaml")
    dlg = st.picker_dialog(0)
    assert pump(lambda: not dlg._judging, 60)                                           # noqa: SLF001
    assert set(dlg.checked_keys()) == set(KEYS)
    assert st.apply_pick(0, ("cyl_1", cid), KEYS)
    dlg.reject()
    st.save_btn.click()
    assert st.verdict.text() == "검사 통과", [st.issue_table.item(r, 1).text() for r in range(st.issue_table.rowCount())]
    st.run_btn.click()
    rid = win.pages["auto"].panel.run_id
    assert rid, st.message.text() + st.result_label.text()

    # 5·6번: 합격 → 승인 → 물성 카드
    worker = threading.Thread(target=app.worker.run_once, daemon=True)
    worker.start()
    assert pump(lambda: not worker.is_alive(), 120)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    stage = Path(root) / "runs" / rid / "results" / "stage1"
    assert json.loads((stage / "gate.json").read_text(encoding="utf-8"))["outcome"] == "passed"
    best = dict(json.loads((stage / "stage_result.json").read_text(encoding="utf-8"))["best_parameters"]["values"])
    assert best["al.sigma_y"] == pytest.approx(ANSWER["sigma_y"], rel=0.05)
    assert best["al.etan"] == pytest.approx(ANSWER["etan"], rel=0.30)           # 변형률 4~5 %에서는 약하게만 정해진다
    rep = _go(win, "report")
    rep.set_run(rid)
    rep.reviewer_edit.setText("eng.kim")
    rep.reason_edit.setPlainText("예시 데이터로 확인")
    assert rep.approve_btn.isEnabled()
    rep.approve_btn.click()
    rep.publish_btn.click()
    assert rep.message.text().startswith("물성 카드 내보내기 완료(승인"), rep.message.text()
    assert "*MAT_PIECEWISE_LINEAR_PLASTICITY" in (Path(root) / "runs" / rid / "publish" / "material.k").read_text(encoding="utf-8")

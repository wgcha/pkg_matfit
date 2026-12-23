"""단계 19 B V2a 화면(계약 stage19b-verify-ui.md §9.1, offscreen, Mock 솔버, 합성 카드·데이터):
'4. 해석 계획'과 4·5·6번 하위 탭 [최적화 | 가상검증] 연동, [선택 Stage만 실행], 4 › 가상검증(설계안·재료 덮어쓰기·케이스·
조합 표시·자동 저장·실행), 5 › 가상검증(격자·로그·취소·재개), 6 › 가상검증(표·곡선), 목록 거름, 1번 가상검증 열·칩·쓰임,
옛 6번 하위 탭 삭제, 1280×720, 카드 고르기 창 두 문맥."""
from __future__ import annotations

import importlib
import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QPushButton, QScrollArea, QTabWidget

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant, normalized
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from ap_pkg_matfit.ui import verify_model as vm
from ap_pkg_matfit.ui.pages.material_cards_page import VERIFY_RAW_USE, VERIFY_VALUE_USE, CardPickDialog
from ap_pkg_matfit.ui.pages.verify_plan import C_CHECK, C_COMBO, COMBO_LINK, V_LABEL, V_PKG
from ap_pkg_matfit.ui.pages.verify_result import T_STATUS
from tests.fixtures.chit_project import register_truth
from tests.fixtures.verify_project import A, B, copy_env, verify_template

TITLES = ("1. 환경", "2. 모델(PKG·시험)", "3. 시험 케이스·데이터", "4. 해석 계획", "5. 실행·진행 상황", "6. 결과·리포트")
MODE_TITLES = ["최적화", "가상검증"]
MODE_KEYS = ("stage", "monitor", "report")
DEFAULT_CASES = ("chit_25", "chit_32", "b_front", "b_rear", "c_new")
DONE = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.FAILED, RunStatus.CANCELLED)


# ---------------------------------------------------------------- 고정 자료

@pytest.fixture(scope="module")
def template(tmp_path_factory):
    return verify_template(tmp_path_factory.mktemp("verify_ui_tpl"))


@pytest.fixture()
def env(template, tmp_path, monkeypatch):
    return copy_env(template, tmp_path, monkeypatch)


@pytest.fixture()
def window(qapp):
    """가상검증 프로젝트 창(conftest `make_window`와 같은 정리)."""
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent

    from ap_pkg_matfit.ui.main_window import MainWindow

    made = []

    def _make(app, size=(1280, 820)):  # noqa: ANN001, ANN202
        w = MainWindow(app, poll_interval_ms=50)
        made.append(w)
        w.resize(*size)
        w.show()
        return w

    yield _make
    qapp.processEvents()
    for w in made:
        if shiboken6.isValid(w):
            w.close()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _settle(pump) -> None:  # noqa: ANN001
    pump(lambda: False, 0.05)


def _open_verify_plan(win, pump):  # noqa: ANN001, ANN202
    win.tabs.setCurrentWidget(win.pages["stage"])
    win.pages["stage"].mode_tabs.setCurrentIndex(1)
    vp = win.pages["verify_plan"]
    assert vp.study() is not None and vp.wait_preview()
    _settle(pump)
    return vp


def _run_worker(app) -> threading.Thread:  # noqa: ANN001
    t = threading.Thread(target=app.worker.run_once, daemon=True)
    t.start()
    return t


def _row_of(table, case_id: str) -> int:  # noqa: ANN001
    return next(r for r in range(table.rowCount()) if table.item(r, C_CHECK).data(Qt.UserRole) == case_id)


def _variant_row(vp, vid: str) -> int:  # noqa: ANN001
    t = vp.variant_table
    return next(r for r in range(t.rowCount()) if t.item(r, V_LABEL).data(Qt.UserRole) == vid)


class _Pick:
    """카드 고르기 창 대신(창을 띄우지 않음): 정한 동작·카드로 닫는다."""

    def __init__(self, action: str, card_id: str = "") -> None:
        self.action, self.card_id, self.seen = action, card_id, []

    def __call__(self, dlg) -> None:  # noqa: ANN001
        self.seen.append(dlg)
        if self.action == "apply":
            assert dlg.select(self.card_id)
            dlg.choose_apply()
        elif self.action == "clear":
            dlg.choose_clear()
        else:
            dlg.open_library()


# ---------------------------------------------------------------- 1·11. 구조·연동·옛 탭

def test_tabs_mode_tabs_linked_and_old_tabs_gone(window, env):
    win = window(env.app())
    assert tuple(win.tabs.tabText(i) for i in range(win.tabs.count())) == TITLES
    for key in ("stage", "monitor", "report"):
        page = win.pages[key]
        tabs = page.mode_tabs
        assert [tabs.tabText(i) for i in range(tabs.count())] == MODE_TITLES
        assert "4·5·6" in tabs.tabBar().toolTip()                      # 연동 안내는 툴팁에만
        assert [t for t in page.findChildren(QTabWidget) if t is not tabs] == []
    assert "fit" not in win.pages and not hasattr(win.pages["stage"], "fit")
    assert win.mode == "optimize"
    win.pages["stage"].mode_tabs.setCurrentIndex(1)                     # 4번에서 가상검증
    assert win.mode == "verify"
    assert all(win.pages[k].mode_tabs.mode() == "verify" for k in ("stage", "monitor", "report"))
    win.pages["report"].mode_tabs.setCurrentIndex(0)                    # 6번에서 되돌림
    assert win.mode == "optimize"
    assert all(win.pages[k].mode_tabs.mode() == "optimize" for k in ("stage", "monitor", "report"))
    win.pages["monitor"].mode_tabs.setCurrentIndex(1)                   # 5번에서도 셋이 함께
    assert win.mode == "verify" and all(win.pages[k].mode_tabs.mode() == "verify" for k in MODE_KEYS)
    seen: list[str] = []
    win.pages["stage"].mode_tabs.mode_changed.connect(seen.append)
    win.set_mode("optimize")                                            # 코드로 바꾼 것은 신호를 내지 않는다
    assert seen == [] and all(win.pages[k].mode_tabs.mode() == "optimize" for k in MODE_KEYS)
    with pytest.raises(ValueError):
        win.set_mode("study")
    rep = win.pages["report"]
    assert not hasattr(rep, "library") and not hasattr(rep, "study")
    with pytest.raises(ImportError):
        importlib.import_module("ap_pkg_matfit.ui.pages.library_page")
    with pytest.raises(ImportError):
        importlib.import_module("ap_pkg_matfit.ui.pages.fit_page")


# ---------------------------------------------------------------- 2. [선택 Stage만 실행]

def test_run_selected_stage(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(project.recipe_path)
    assert not st.run_stage_btn.isEnabled()                             # 행을 고르기 전
    st.table.selectRow(1)                                               # impact_fit: 앞 Stage Lock 참조
    assert not st.run_stage_btn.isEnabled() and "확정값" in st.run_stage_btn.toolTip()
    st.table.selectRow(0)                                               # static_fit
    assert st.run_stage_btn.isEnabled()
    st.run_stage_btn.click()
    rid = win.pages["auto"].panel.run_id
    assert rid, st.message.text()
    text = (project.root / "recipes" / "_fit_static_fit.yaml").read_text(encoding="utf-8")
    assert "static_fit" in text and "impact_fit" not in text and "validation" not in text
    assert win.tabs.currentWidget() is win.pages["monitor"] and win.mode == "optimize"
    assert win.pages["monitor"].mode_tabs.mode() == "optimize" and rid in win.pages["auto"].run_ids()
    assert win.pages["auto"].panel.run_id == rid and win.event_bridge.run_id == rid
    # 단독 레시피 검증 오류(케이스 비움): 검사 카드에 나오고 실행은 없다
    win.tabs.setCurrentWidget(st)
    before = list(app.run_service.list_runs())
    st.table.selectRow(0)
    st.table.item(0, 2).setText("")
    assert st.run_selected_stage() is None
    assert "오류" in st.verdict.text() and st.issue_table.rowCount() > 0, st.result_label.text()
    assert "검사 오류" in st.message.text() and win.tabs.currentWidget() is st
    assert list(app.run_service.list_runs()) == before


# ---------------------------------------------------------------- 3. 불러오기

def test_verify_plan_loads_default_study(window, env, pump):
    app = env.app()
    app.project_service.apply_material_card("die", env.cards["elastic"])        # PKG 기본 카드 1개
    win = window(app)
    vp = _open_verify_plan(win, pump)
    st = vp.study()
    assert st.variants == (VerifyVariant("base", "기본", A),) and st.case_ids == DEFAULT_CASES
    ct = vp.case_table
    assert [ct.item(r, C_CHECK).data(Qt.UserRole) for r in range(ct.rowCount())
            if ct.item(r, C_CHECK).checkState() == Qt.Checked] == list(DEFAULT_CASES)
    names = {e.card_id: e.name for e in app.material_cards.list()}
    mats = vp.material_texts()
    assert [m for m, _d, _v in mats] == ["die", "emc"]
    assert dict((m, d) for m, d, _v in mats) == {"die": names[env.cards["elastic"]], "emc": "직접 입력"}
    assert all(v == "기본과 같음 ▸" for _m, _d, v in mats)
    pv = app.verify.preview(st)
    assert vp.count_label.text() == vm.count_text(pv) and f"해석 {pv.runnable}회" in vp.count_label.text()
    assert vp.variant_runs_text("base") == vm.runs_text(pv.cells, "base")[0]
    assert vp.run_btn.isEnabled() and vp.issues_label.text() == ""
    assert not (env.root / "verify" / "study.json").exists()              # 고치기 전에는 쓰지 않는다


# ---------------------------------------------------------------- 4. 설계안 편집

def test_variant_edit_override_label_and_library(window, env, pump):
    app = env.app()
    app.project_service.update_package(PackageSpec("pkg_mini", 10.0, 10.0,
                                                   (Layer("die", 0.2, "die"), Layer("sub", 0.3, "sub"))))
    win = window(app)
    vp = _open_verify_plan(win, pump)
    vp.add_variant_btn.click()
    st = vp.study()
    assert st.variants[-1] == VerifyVariant("v2", "설계안 2", A) and vp.current_variant() == "v2"
    # emc를 값 카드로 덮어쓰기(가짜 고르기 창)
    name = {e.card_id: e.name for e in app.material_cards.list()}[env.cards["eroding"]]
    vp.run_pick = pick = _Pick("apply", env.cards["eroding"])
    vp.pick_card("emc")
    dlg = pick.seen[0]
    assert dlg.context == "verify" and dlg.clear_btn.text() == "기본과 같음" and not dlg.clear_btn.isEnabled()
    assert dict((m, v) for m, _d, v in vp.material_texts())["emc"] == f"{name} ▸"
    row = vp.materials_table.cellWidget(1, 2)
    assert any(c.text() == "값" for c in row.findChildren(type(vp.count_label)))          # 값 칩
    assert vp.variant_table.item(_variant_row(vp, "v2"), 2).text() == f"emc ← {name}"
    # PKG를 B로(같은 재료 키: 덮어쓰기 유지), 재료 키가 다른 PKG로(덮어쓰기 정리 메시지)
    combo = vp.variant_table.cellWidget(_variant_row(vp, "v2"), V_PKG)
    combo.setCurrentIndex(combo.findData(B))
    assert vp.study().variants[-1].package_id == B and vp.study().variants[-1].overrides
    combo = vp.variant_table.cellWidget(_variant_row(vp, "v2"), V_PKG)
    combo.setCurrentIndex(combo.findData("pkg_mini"))
    assert "PKG에 없는 재료 이름의 덮어쓰기를 뺐습니다: emc" in vp.message.text()
    assert vp.study().variants[-1].overrides == ()
    combo = vp.variant_table.cellWidget(_variant_row(vp, "v2"), V_PKG)
    combo.setCurrentIndex(combo.findData(A))
    vp.pick_card("emc")
    # clear → 기본과 같음, library → 1. 환경 › 재료카드 라이브러리
    vp.run_pick = _Pick("clear")
    vp.pick_card("emc")
    assert dict((m, v) for m, _d, v in vp.material_texts())["emc"] == "기본과 같음 ▸"
    vp.run_pick = _Pick("library")
    vp.pick_card("emc")
    env_page = win.pages["env"]
    assert win.tabs.currentWidget() is env_page
    assert env_page.sub_tabs.currentIndex() == env_page.cards_tab_index
    win.tabs.setCurrentWidget(win.pages["stage"])
    # 이름: 키 입력(F2). 중복이면 되돌림 + 사유, 정상이면 저장
    t = vp.variant_table
    assert t.editTriggers() & QAbstractItemView.EditKeyPressed

    def type_label(vid: str, text: str) -> None:
        r = _variant_row(vp, vid)
        t.setFocus()
        t.setCurrentCell(r, V_LABEL)
        QTest.keyClick(t, Qt.Key_F2)
        assert t.state() == QAbstractItemView.EditingState
        ed = t.focusWidget()
        QTest.keyClick(ed, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(ed, text)
        QTest.keyClick(ed, Qt.Key_Return)
        _settle(pump)

    type_label("v2", "EMC C")                                          # (QTest 키 입력은 ASCII만)
    assert vp.study().variants[-1].label == "EMC C" and vp.issues_label.text() == ""
    type_label("base", "EMC C")                                        # 중복 → 되돌림 + 사유
    assert vp.study().variants[0].label == "기본" and "중복" in vp.issues_label.text()
    assert t.item(_variant_row(vp, "base"), V_LABEL).text() == "기본"
    assert vp.wait_preview()
    saved = app.verify.load_study()
    assert [v.label for v in saved.variants] == ["기본", "EMC C"]


# ---------------------------------------------------------------- 5·6. 조합 표시·자동 저장·오류

def test_combo_marks_link_autosave_and_errors(window, env, pump):
    app = env.app()
    manifest = (env.root / "project.json").read_bytes()
    win = window(app)
    vp = _open_verify_plan(win, pump)
    vid = vp.add_variant()
    combo = vp.variant_table.cellWidget(_variant_row(vp, vid), V_PKG)
    combo.setCurrentIndex(combo.findData(B))
    for cid in ("chit_25", "chit_32"):
        vp.case_table.item(_row_of(vp.case_table, cid), C_CHECK).setCheckState(Qt.Unchecked)   # 체크 = 화면 동작
    assert vp.wait_preview()
    assert vp.study().case_ids == ("b_front", "b_rear", "c_new")
    text = vp.combo_text("c_new")
    assert text.startswith("✓ · ⚠ 미확정") and COMBO_LINK in text
    assert COMBO_LINK not in vp.combo_text("b_front")
    assert vp.variant_runs_text(vid) == "2 (1 제외)" and vp.variant_runs_text("base") == "3"
    assert vp.count_label.text() == "해석 5회 = 설계안 2 × 케이스 3 − 제외 1"
    # 자동 저장 = normalized(화면 설정), project.json 바이트 그대로
    assert app.verify.load_study() == normalized(vp.study())
    assert (env.root / "project.json").read_bytes() == manifest
    # 링크 → 2. 모델 › 소형충격 › 조합 현황 (chit_m, B) 칸
    lab = vp.case_table.cellWidget(_row_of(vp.case_table, "c_new"), C_COMBO)
    lab.linkActivated.emit("combo")
    mp = win.pages["model"]
    assert win.tabs.currentWidget() is mp
    m = mp.chit.matrix
    assert (m.table.currentRow(), m.table.currentColumn()) == (m.packages.index(B), m.methods.index("chit_m") + 1)
    win.tabs.setCurrentWidget(win.pages["stage"])
    # 케이스를 모두 끄면 저장하지 않고 사유, 실행 꺼짐
    saved = (env.root / "verify" / "study.json").read_bytes()
    for cid in ("b_front", "b_rear", "c_new"):
        assert vp.set_case_checked(cid, False)
    assert vp.wait_preview()
    assert vp.issues_label.text().startswith("설정 오류") and not vp.run_btn.isEnabled()
    assert (env.root / "verify" / "study.json").read_bytes() == saved
    assert (env.root / "project.json").read_bytes() == manifest


# ---------------------------------------------------------------- §13-2 닫기·전환·다시 읽기 전 대기 중 편집 저장

def _count_saves(app, monkeypatch) -> list[object]:  # noqa: ANN001
    calls: list[object] = []
    real = app.verify.save_study

    def save(study):  # noqa: ANN001, ANN202
        calls.append(study)
        return real(study)

    monkeypatch.setattr(app.verify, "save_study", save)
    return calls


def _release(win, pump) -> None:  # noqa: ANN001
    """닫은 창의 배경 미리보기가 끝나 창이 지워질 때까지 이벤트를 돌린다(늦은 결과가 오는 구간)."""
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent

    pump(lambda: not shiboken6.isValid(win) or not win.background_threads(), 10)
    pump(lambda: False, 0.5)
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_pending_edit_saved_on_close_without_late_write(window, env, pump, monkeypatch):
    app = env.app()
    win = window(app)
    vp = _open_verify_plan(win, pump)
    path = env.root / "verify" / "study.json"
    assert not path.exists() and not vp.pending_save()          # 기본 설정은 편집 전까지 쓰지 않는다
    saves = _count_saves(app, monkeypatch)
    vid = vp.add_variant()
    vp.refresh_preview()                    # 배경 미리보기가 도는 중에 닫는다(디바운스 400 ms 안)
    assert vp.busy() and vp.pending_save() and not path.exists()
    win.close()
    assert len(saves) == 1 and path.exists()        # 미리보기를 기다리지 않고 바로 저장
    stored = app.verify.load_study()
    assert vid in [v.variant_id for v in stored.variants] and len(stored.variants) == 2
    assert stored == normalized(vp.study()) and not vp.pending_save()
    data = path.read_bytes()
    # 닫은 뒤에는 늦게 온 미리보기·편집이 쓰지 않는다
    assert vp.set_label(vid, "late")
    vp.refresh_preview(sync=True)
    _release(win, pump)
    assert path.read_bytes() == data and len(saves) == 1


def test_pending_edit_saved_on_project_switch(window, env, pump, tmp_path):
    from ap_pkg_matfit.ui import __main__ as gui
    from tests.fixtures.make_project import make_project

    app = env.app()
    win = window(app)
    vp = _open_verify_plan(win, pump)
    vid = vp.add_variant()
    assert vp.pending_save()
    other = make_project(tmp_path / "other", budgets=(4, 3)).root
    op = gui.ProjectOpener(profile="mock_test", no_worker=True, library_root=tmp_path / "lib")
    op.window = win
    try:
        assert op.open_project(str(other))              # 새 창을 열고 옛 창을 닫는다(`_open_v2`)
        assert op.window is not win
        stored = app.verify.load_study()
        assert [v.variant_id for v in stored.variants] == ["base", vid]
        _release(win, pump)
        assert app.verify.load_study() == stored
    finally:
        op.window.close()
        op.stop()


def test_pending_edit_flushed_on_reload_and_invalid_edit_never_written(window, env, pump):
    app = env.app()
    win = window(app)
    vp = _open_verify_plan(win, pump)
    path = env.root / "verify" / "study.json"
    vid = vp.add_variant()
    vp.reload()                                          # 다시 읽기 전 대기 중 편집을 저장 → 편집이 남는다
    assert [v.variant_id for v in vp.study().variants] == ["base", vid] and path.exists()
    assert vp.wait_preview()
    data = path.read_bytes()
    # 오류 설정(케이스 모두 끔)은 다시 읽기 전에도, 닫을 때도 쓰지 않는다
    for cid in vp.study().case_ids:
        assert vp.set_case_checked(cid, False)
    assert vp.pending_save()
    vp.reload()
    assert path.read_bytes() == data and vp.study() == app.verify.load_study() and vp.study().case_ids
    for cid in vp.study().case_ids:
        assert vp.set_case_checked(cid, False)
    assert vp.pending_save()
    win.close()
    _release(win, pump)
    assert path.read_bytes() == data


# ---------------------------------------------------------------- 7·8. 실행 흐름·목록 거름

def test_verify_run_flow_grid_log_result_and_list_filtering(window, env, pump):
    app = env.app()
    win = window(app)
    vp = _open_verify_plan(win, pump)
    vid = vp.add_variant()
    combo = vp.variant_table.cellWidget(_variant_row(vp, vid), V_PKG)
    combo.setCurrentIndex(combo.findData(B))
    for cid in ("chit_25", "chit_32"):
        vp.set_case_checked(cid, False)
    assert vp.wait_preview() and vp.run_btn.isEnabled()
    vp.run_btn.click()
    runs = win.pages["verify_runs"]
    rid = runs.run_id
    assert rid and app.run_service.run_mode(rid) == "verify", vp.message.text()
    assert win.mode == "verify" and win.tabs.currentWidget() is win.pages["monitor"]
    assert runs.run_ids() == [rid] and runs.run_table.item(0, 0).isSelected()
    assert win.event_bridge.run_id == rid
    _run_worker(app).join(120)
    assert pump(lambda: app.run_service.status(rid).status in DONE, 30)
    assert pump(lambda: runs.status is not None and runs.cell_text(vid, "b_front").startswith("✓"), 15)
    assert runs.cell_text("base", "b_front").startswith("✓ 완료\n최대 ")
    assert runs.cell_text(vid, "c_new") == "— 제외\nPKG 미확정"
    states = {(c.variant_id, c.case_id): c.state for c in app.verify.grid(rid).cells}
    assert sorted(set(states.values())) == ["excluded", "ok"]
    assert runs.select_cell("base", "b_rear")
    first = runs.log_text().splitlines()[0]
    assert "재료" in first and "직접 입력" in first
    assert not runs.cancel_btn.isEnabled() and not runs.resume_btn.isEnabled()
    # 6 › 가상검증
    res = win.pages["verify_result"]
    win.tabs.setCurrentWidget(win.pages["report"])
    assert win.pages["report"].mode_tabs.mode() == "verify"
    assert pump(lambda: res.run_id == rid and res.rows(), 10)
    rows = res.rows()
    assert [(r.case_id, r.variant_id) for r in rows] == [(c, v) for c in ("b_front", "b_rear", "c_new")
                                                         for v in ("base", vid)]
    by = {(r.case_id, r.variant_id): r for r in rows}
    assert by[(("c_new"), vid)].status_text == "제외(미확정)"
    assert by[("b_front", "base")].obs_text != "—" and by[("b_front", "base")].diff_text.endswith("%")
    assert by[("b_rear", "base")].obs_text == "—"                       # 데이터 없는 케이스
    assert by[("b_front", "base")].stiff_text != "—" and by[("c_new", "base")].stiff_text == "—"
    assert res.select_case("b_front")
    plotted = res.plotted()
    assert [t for _n, t in plotted].count(True) == 1 and len(plotted) == 3     # ok 설계안 2 + 시험 1
    assert dict(plotted)["시험"] is True
    test_line = next(ln for ln in res.figure.axes[0].lines if ln.get_label() == "시험")
    assert test_line.get_linestyle() == "--"
    # 8. 목록 거름: 최적화 실행은 5·6 › 최적화에만, 가상검증 실행은 5 › 가상검증에만
    register_truth(app)                                                  # 최적화 레시피 컴파일용 CHIT 데이터(합성)
    opt = str(app.run_service.submit(RunRequest("model_only", env.fx.recipe_path)))
    rec = str(app.run_service.submit(RunRequest("recipe", env.fx.recipe_path)))
    auto, rep = win.pages["auto"], win.pages["report"]
    auto.refresh_runs()
    rep.refresh_runs()
    runs.refresh_runs()
    assert rid not in auto.run_ids() and {opt, rec} <= set(auto.run_ids())
    assert rep.run_combo.findData(rid) < 0
    assert runs.run_ids() == [rid]


def test_grid_cell_second_line_is_muted_grey(qapp):
    """Qt는 항목 글의 줄바꿈을 U+2028로 넘긴다: 첫 줄(상태)만 상태색·굵게, 둘째 줄은 회색 보통 글(§4.2, 목업 45g)."""
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QStyleOptionViewItem, QTableWidget, QTableWidgetItem

    from ap_pkg_matfit.ui import theme
    from ap_pkg_matfit.ui.pages.verify_runs import TONE_ROLE, TwoLineDelegate, split_lines

    assert split_lines("✓ 완료\u2028최대 284 N") == split_lines("✓ 완료\n최대 284 N") == ("✓ 완료", "최대 284 N")
    assert split_lines("✕ 실패\u2029E_SOLVER") == ("✕ 실패", "E_SOLVER") and split_lines("○ 대기") == ("○ 대기", "")
    t = QTableWidget(1, 1)
    t.setItemDelegate(TwoLineDelegate(t))
    t.verticalHeader().setDefaultSectionSize(50)
    t.setColumnWidth(0, 220)
    it = QTableWidgetItem("✓ 완료\n최대 284 N")
    it.setData(TONE_ROLE, "success")
    t.setItem(0, 0, it)
    opt = QStyleOptionViewItem()
    t.itemDelegate().initStyleOption(opt, t.model().index(0, 0))
    assert "\u2028" in opt.text                          # 실제 Qt 동작(이것 때문에 나누지 못했다)
    assert t.itemDelegate().line_styles(QStyleOptionViewItem(), t.model().index(0, 0)) == [
        ("✓ 완료", True, theme.SUCCESS), ("최대 284 N", False, theme.TEXT_MUTED)]
    # 그린 그림: 위 절반엔 녹색 글자, 아래 절반엔 녹색 없이 회색 글자
    t.resize(300, 120)
    t.show()
    qapp.processEvents()
    img = t.viewport().grab().toImage()
    rect = t.visualItemRect(it).adjusted(10, 4, -6, -4)
    mid = rect.top() + rect.height() // 2

    def inks(y0: int, y1: int) -> list[QColor]:
        out = []
        for y in range(y0, y1):
            for x in range(rect.left(), rect.right()):
                c = img.pixelColor(x, y)
                if c.lightness() < 200:
                    out.append(c)
        return out

    def green(c: QColor) -> bool:
        return c.green() - c.red() > 30 and c.green() - c.blue() > 20

    top, bottom = inks(rect.top(), mid), inks(mid, rect.bottom())
    assert any(green(c) for c in top)
    assert bottom and not any(green(c) for c in bottom)
    assert all(abs(c.red() - c.green()) < 25 and abs(c.green() - c.blue()) < 30 for c in bottom)
    t.close()


# ---------------------------------------------------------------- 1·7. 제출 → 5번 같은 모드, 감시는 모드를 따른다

def test_submit_opens_tab5_in_run_mode_and_watch_follows_mode(window, env, pump):
    app = env.app()
    register_truth(app)                                                  # 최적화 레시피 검증용 CHIT 데이터(합성)
    win = window(app)
    vp = _open_verify_plan(win, pump)
    vrid = vp.run_verify()
    auto, runs = win.pages["auto"], win.pages["verify_runs"]
    assert vrid and win.mode == "verify" and runs.run_id == vrid and win.event_bridge.run_id == vrid
    assert auto.panel.run_id is None and vrid not in auto.run_ids()       # RunPanel은 가상검증 계획을 읽지 않는다
    assert pump(lambda: "가상검증" in win.statusBar().currentMessage(), 10)
    msg = win.statusBar().currentMessage()                              # 상태 표시줄: 실행 이름 + 설계안(단계 아님)
    assert msg.startswith(runs.label_of(vrid)) and "단계" not in msg, msg
    # 가상검증 모드인 채로 4 › 최적화 [이 계획으로 실행] → 5 › 최적화에서 그 실행
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(env.fx.recipe_path)
    assert win.mode == "verify"
    orid = st.run_plan()
    assert orid, st.message.text() + st.result_label.text()
    assert win.mode == "optimize" and all(win.pages[k].mode_tabs.mode() == "optimize" for k in MODE_KEYS)
    assert win.tabs.currentWidget() is win.pages["monitor"] and "› 최적화" in st.message.text()
    assert auto.panel.run_id == orid and auto.run_ids()[0] == orid and auto.run_table.item(0, 0).isSelected()
    assert win.event_bridge.run_id == orid and runs.run_id == vrid       # 가상검증 쪽 선택은 그대로
    assert win.pages["report"].run_id == orid and win.pages["report"].run_combo.findData(vrid) < 0
    # 모드를 바꾸면 이벤트 감시가 그 모드에서 고른 실행으로 옮겨 간다
    win.pages["monitor"].mode_tabs.setCurrentIndex(1)
    assert win.mode == "verify" and win.event_bridge.run_id == vrid
    win.pages["report"].mode_tabs.setCurrentIndex(0)
    assert win.mode == "optimize" and win.event_bridge.run_id == orid
    # 다른 모드의 실행을 보여 주면(show_run) 그 실행의 모드로 바뀐다
    win.show_run(vrid)
    assert win.mode == "verify" and win.tabs.currentWidget() is win.pages["monitor"]
    assert runs.run_id == vrid and auto.panel.run_id == orid and win.pages["verify_result"].run_id == vrid


# ---------------------------------------------------------------- 3·6. 미리보기 오류: 창 안 글, "—", 저장 없음

def test_preview_error_is_inline_and_resets_counts(window, env, pump, monkeypatch):
    app = env.app()
    win = window(app)
    vp = _open_verify_plan(win, pump)
    assert vp.variant_runs_text("base") not in ("", "—") and vp.combo_text("b_front").startswith("✓")

    def boom(_study):  # noqa: ANN001, ANN202
        raise MatfitError(ErrorCode.INVALID_INPUT, "미리보기 실패(시험)")

    monkeypatch.setattr(app.verify, "preview", boom)
    vid = vp.add_variant()
    assert vp.wait_preview()
    assert vp.preview() is None and vp.count_label.text() == "해석 —"
    assert vp.variant_runs_text("base") == "—" and vp.variant_runs_text(vid) == "—"
    assert vp.combo_text("b_front") == "—"
    assert "미리보기 실패(시험)" in vp.issues_label.text() and not vp.run_btn.isEnabled()
    assert not (env.root / "verify" / "study.json").exists()               # 오류면 자동 저장하지 않는다
    monkeypatch.undo()
    vp.set_label(vid, "다시")                                            # 고치면 다시 계산·저장
    assert vp.wait_preview() and vp.variant_runs_text(vid) not in ("", "—") and vp.issues_label.text() == ""
    assert app.verify.load_study() == normalized(vp.study())


# ---------------------------------------------------------------- 9. 취소·재개

def test_cancel_and_resume_from_grid(window, env, pump):
    seen: dict = {"n": 0}

    def hook(_jid: str) -> None:
        seen["n"] += 1
        if seen["n"] == 1:
            seen["app"].run_service.cancel(seen["rid"])

    app = env.app(MockOptions(on_submit=hook))
    seen["app"] = app
    app.verify.save_study(VerifyStudy((VerifyVariant("base", "기본", A),), ("b_front", "b_rear")))
    win = window(app)
    vp = _open_verify_plan(win, pump)
    rid = seen["rid"] = vp.run_verify()
    assert rid
    runs = win.pages["verify_runs"]
    assert runs.cancel_btn.isEnabled() and not runs.resume_btn.isEnabled()
    _run_worker(app).join(120)
    assert pump(lambda: app.run_service.status(rid).status == RunStatus.CANCELLED, 30)
    assert pump(lambda: runs.resume_btn.isEnabled(), 15)
    assert not runs.cancel_btn.isEnabled()
    runs.resume_btn.click()
    assert "이어서 실행" in runs.message.text() and app.run_service.status(rid).status == RunStatus.QUEUED
    _run_worker(app).join(120)
    assert pump(lambda: app.run_service.status(rid).status == RunStatus.SUCCEEDED, 30)
    assert pump(lambda: runs.cell_text("base", "b_rear").startswith("✓"), 15)
    assert {c.state for c in app.verify.grid(rid).cells} == {"ok"}
    assert all(runs.cell_text("base", c).startswith("✓ 완료") for c in ("b_front", "b_rear"))


# ---------------------------------------------------------------- 10. 1번 라이브러리 가상검증 열·칩·쓰임

def test_library_verify_column_chip_and_usage(window, env, pump):
    app = env.app()
    win = window(app)
    vp = _open_verify_plan(win, pump)
    vid = vp.add_variant()
    vp.set_label(vid, "EMC 교체")
    vp.set_override("emc", env.cards["eroding"])
    assert vp.wait_preview() and app.verify.card_usage() == {env.cards["eroding"]: ("EMC 교체",)}
    page = win.pages["env"]
    win.tabs.setCurrentWidget(page)
    page.sub_tabs.setCurrentIndex(page.cards_tab_index)
    lib = page.material_cards
    kt = lib.kinds_table
    assert kt.horizontalHeaderItem(4).text() == "가상검증"
    assert (kt.item(0, 4).text(), kt.item(1, 4).text()) == ("✓", "✓ 원본 그대로")
    assert lib.select(env.cards["eroding"])
    r = next(i for i, e in enumerate(lib.rows) if e.card_id == env.cards["eroding"])
    assert lib.table.item(r, 5).text() == "가상검증: EMC 교체로"
    assert lib.verify_chip.text() == VERIFY_VALUE_USE and lib.verify_chip.isVisible()
    assert lib.select(env.cards["soil"])
    assert lib.verify_chip.text() == VERIFY_RAW_USE
    assert lib.usage_text(["emc"], ("EMC 교체",)) == "emc · 가상검증: EMC 교체로"


# ---------------------------------------------------------------- 12. 1280×720

def _page_scroll(win, page) -> QScrollArea:  # noqa: ANN001
    return next(a for a in win.findChildren(QScrollArea, "pageScroll") if a.widget() is page)


def _fits(win, page, buttons: list[QPushButton], pump) -> None:  # noqa: ANN001
    _settle(pump)
    sa = _page_scroll(win, page)
    assert sa.horizontalScrollBar().maximum() == 0 and not sa.horizontalScrollBar().isVisible()
    for b in buttons:
        assert b.width() >= b.sizeHint().width(), (b.text(), b.width(), b.sizeHint().width())


def test_laptop_1280x720_no_clipping(window, env, pump):
    app = env.app(MockOptions(fail_jobs=((".v2.b_rear", ErrorCode.NUMERICAL_FAILURE),)))     # 6번 상태 칸 "실패 <code>"
    app.verify.save_study(VerifyStudy((VerifyVariant("base", "기본", A), VerifyVariant("v2", "PKG B", B)),
                                      ("b_front", "b_rear", "c_new")))
    win = window(app, (1280, 720))
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(env.fx.recipe_path)
    st.table.selectRow(0)
    _fits(win, st, [st.run_stage_btn, st.run_btn, st.save_btn], pump)
    vp = _open_verify_plan(win, pump)
    _fits(win, st, [vp.run_btn, vp.add_variant_btn, vp.remove_variant_btn], pump)
    sa = _page_scroll(win, st)
    sa.ensureWidgetVisible(vp.run_btn)
    _settle(pump)
    assert not vp.run_btn.visibleRegion().isEmpty()
    rid = vp.run_verify()
    assert rid and win.tabs.currentWidget() is win.pages["monitor"]
    _run_worker(app).join(120)
    assert pump(lambda: app.run_service.status(rid).status in DONE, 30)
    runs = win.pages["verify_runs"]
    assert pump(lambda: runs.cell_text("base", "b_front").startswith("✓"), 15)
    _fits(win, win.pages["monitor"], [runs.cancel_btn, runs.resume_btn], pump)
    assert runs.run_table.horizontalScrollBar().maximum() == 0 and runs.grid.horizontalScrollBar().maximum() == 0
    win.tabs.setCurrentWidget(win.pages["report"])
    res = win.pages["verify_result"]
    assert pump(lambda: res.run_id == rid and res.rows(), 10)
    _fits(win, win.pages["report"], [], pump)
    assert res.table.horizontalScrollBar().maximum() == 0
    fm = res.table.fontMetrics()
    assert any(r.status_text == "실패 NUMERICAL_FAILURE" for r in res.rows())
    longest = "실패 LICENSE_UNAVAILABLE"                                  # 가장 긴 칸 오류 코드
    for text in [r.status_text for r in res.rows()] + [longest]:        # 상태 칸은 줄임표 없이(칸 안쪽 여백 8 + 8)
        assert fm.horizontalAdvance(text) + 16 <= res.table.columnWidth(T_STATUS), text


# ---------------------------------------------------------------- 13. 카드 고르기 창 두 문맥

def test_card_pick_dialog_contexts(qapp, env):
    lib = env.app().material_cards
    pkg = CardPickDialog(lib, "emc", "")
    ver = CardPickDialog(lib, "emc", env.cards["eroding"], clear_text="기본과 같음", context="verify")
    for dlg in (pkg, ver):
        assert not [b.text() for b in dlg.findChildren(QPushButton) if "가져오기" in b.text()]
    assert pkg.clear_btn.text() == "직접 입력으로" and not pkg.clear_btn.isEnabled() and pkg.context == "pkg"
    assert ver.clear_btn.text() == "기본과 같음" and ver.clear_btn.isEnabled() and ver.context == "verify"
    assert "PKG는 그대로" not in pkg.clear_btn.toolTip() and "덮어쓰기" in ver.clear_btn.toolTip()
    for dlg in (pkg, ver):
        dlg.close()
